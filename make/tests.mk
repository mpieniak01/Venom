# Test Artifact Strategy (docs/TEST_ARTIFACTS_POLICY.md)
# Domyślnie: CLEAN (artefakty testowe są usuwane)
# Opcjonalnie: PRESERVE (artefakty zachowane do debugowania)
TEST_ARTIFACT_MODE ?= clean
TEST_ARTIFACT_CLEANUP_DAYS ?= 7

test:
	@echo "🧪 Uruchamiam testy w trybie CLEAN (artefakty usuwane po sesji)..."
	@set +e; \
	VENOM_TEST_ARTIFACT_MODE=clean bash scripts/run-pytest-optimal.sh; \
	rc=$$?; \
	$(call handle_pytest_no_tests,test) \
	if [ $$rc -ne 0 ]; then \
		echo ""; \
		echo "❌ make test: testy nie przeszły (exit=$$rc)."; \
		echo "   Sprawdź sekcję 'short test summary info' powyżej."; \
		exit $$rc; \
	fi

test-data:
	@echo "🧪 Uruchamiam testy w trybie PRESERVE (artefakty zachowane)..."
	@set +e; \
	VENOM_TEST_ARTIFACT_MODE=preserve bash scripts/run-pytest-optimal.sh; \
	rc=$$?; \
	$(call handle_pytest_no_tests,test-data) \
	if [ $$rc -ne 0 ]; then \
		echo ""; \
		echo "❌ make test-data: testy nie przeszły (exit=$$rc)."; \
		echo "   Sprawdź sekcję 'short test summary info' powyżej."; \
		exit $$rc; \
	fi

# Reports include elapsed wall time and per-group JUnit counts. Physical tests
# remain a separate, explicitly qualified profile.
test-group-plan:
	bash scripts/run-pytest-optimal.sh --plan

test-group-fast:
	bash scripts/run-pytest-optimal.sh --group fast

test-group-long:
	bash scripts/run-pytest-optimal.sh --group long

test-group-heavy:
	bash scripts/run-pytest-optimal.sh --group heavy

test-artifacts-cleanup:
	@echo "🗑️  Czyszczenie starych artefaktów testowych..."
	@if [ "$(CLEANUP_ALL)" = "1" ]; then \
		echo "Usuwanie wszystkich artefaktów z test-results/tmp/..."; \
		rm -rf test-results/tmp/*; \
		echo "✅ Usunięto wszystkie artefakty testowe"; \
	else \
		days="$${TEST_ARTIFACT_CLEANUP_DAYS:-7}"; \
		if ! printf '%s' "$$days" | grep -Eq '^[0-9]+$$'; then \
			echo "❌ Nieprawidłowe TEST_ARTIFACT_CLEANUP_DAYS='$$days' (oczekiwano liczby całkowitej)."; \
			exit 2; \
		fi; \
		echo "Usuwanie artefaktów starszych niż $$days dni..."; \
		find test-results/tmp -type d -name "session-*" -mtime +"$$days" -exec rm -rf {} + 2>/dev/null || true; \
		echo "✅ Usunięto stare artefakty testowe"; \
	fi

test-unit:
	bash scripts/dev/wsl_memory_scope.sh test pytest -k "not performance and not smoke" -m "not (manual_llm or live_model or unsafe_direct_runtime)"

test-smoke:
	bash scripts/dev/wsl_memory_scope.sh test pytest -m smoke

test-preprod-readonly-smoke:
	$(PREPROD_ENV_READONLY) \
		$(PYTEST_BIN) -q tests/test_preprod_readonly_smoke.py tests/test_preprod_optional_modules_smoke.py -m smoke

test-perf:
	pytest -m performance

TEST_202B_GROUP ?= config/pytest-groups/202b-hotpaths.txt
TEST_202C_PROMPTS ?= tests/data/202c/gemma3_eval_prompts.jsonl
TEST_202C1_PROMPTS ?= $(TEST_202C_PROMPTS)
TEST_202C2_PROMPTS ?= $(TEST_202C_PROMPTS)
TEST_202C3_PROMPTS ?= $(TEST_202C_PROMPTS)
TEST_202C4_PROMPTS ?= $(TEST_202C_PROMPTS)

test-202b-gate:
	@echo "🧪 Uruchamiam quality gate 202B (hot paths + performance regressions)..."
	@TESTS=$$(grep -vE '^[[:space:]]*(#|$$)' "$(TEST_202B_GROUP)"); \
	if [ -z "$$TESTS" ]; then \
		echo "❌ Brak testów w $(TEST_202B_GROUP)"; \
		exit 1; \
	fi; \
	$(PYTEST_BIN) -q $$TESTS

test-202b-web-gate:
	@echo "🧪 Uruchamiam frontend gate 202B (runtime selection hot path)..."
	@cd $(WEB_DIR) && node --import tsx --test \
		tests/app-meta-bootstrap.test.ts \
		tests/cockpit-runtime-selection.test.ts \
		tests/cockpit-chat-send-model-selection.test.ts \
		tests/cockpit-model-option-labels.test.ts

test-202b-web-perf:
	@echo "🧪 Uruchamiam frontend perf 202B (runtime selection micro-benchmark, opt-in)..."
	@cd $(WEB_DIR) && VENOM_ENABLE_WEB_RUNTIME_PERF_ASSERT=1 node --import tsx --test \
		tests/cockpit-runtime-selection.test.ts

test-202b-global-p95:
	@echo "🧪 Uruchamiam globalny pomiar p95 dla ścieżki 202B..."
	@$(PYTEST_BIN) -q tests/test_202b_global_latency_hotpath.py

test-202c-diagnostics-contract:
	@echo "🧪 202C: kontrakt runtime + LoRA audit..."
	@$(PYTHON_BIN) scripts/dev/202c_runtime_inventory.py
	@$(PYTHON_BIN) scripts/dev/202c_lora_contract_audit.py

test-202c-diagnostics-runtime:
	@echo "🧪 202C: funkcjonalna parity + switch soak..."
	@$(PYTHON_BIN) scripts/dev/202c_gemma3_functional_parity.py --prompts "$(TEST_202C_PROMPTS)"
	@$(PYTHON_BIN) scripts/dev/202c_runtime_switch_soak.py

test-202c-diagnostics-perf:
	@echo "🧪 202C: benchmark latency/memory..."
	@$(PYTHON_BIN) scripts/dev/202c_latency_memory_benchmark.py --prompts "$(TEST_202C_PROMPTS)"

test-202c-diagnostics-report:
	@echo "🧪 202C: agregacja raportu decyzyjnego..."
	@$(PYTHON_BIN) scripts/dev/202c_decision_report.py

test-202c-diagnostics-all:
	@echo "🧪 202C: pełny pakiet diagnostyczny..."
	@$(MAKE) --no-print-directory test-202c-diagnostics-contract
	@$(MAKE) --no-print-directory test-202c-diagnostics-runtime
	@$(MAKE) --no-print-directory test-202c-diagnostics-perf
	@$(MAKE) --no-print-directory test-202c-diagnostics-report

test-202c1-parity-semantic:
	@echo "🧪 202C.1: semantic parity..."
	@$(PYTHON_BIN) scripts/dev/202c_gemma3_functional_parity.py \
		--prompts "$(TEST_202C1_PROMPTS)" \
		--json-output test-results/202c1/functional_semantic_parity.json \
		--semantic-match-threshold 0.55 \
		--hard-semantic-kpi 0.90

test-202c1-perf-warm:
	@echo "🧪 202C.1: warm-vs-cold performance..."
	@$(PYTHON_BIN) scripts/dev/202c_latency_memory_benchmark.py \
		--prompts "$(TEST_202C1_PROMPTS)" \
		--json-output test-results/202c1/perf_warm_vs_cold.json \
		--md-output test-results/202c1/perf_warm_vs_cold.md \
		--warmup 5

test-202c1-model-selection:
	@echo "🧪 202C.1: ONNX model selection audit..."
	@$(PYTHON_BIN) scripts/dev/202c_onnx_model_selection_audit.py

test-202c1-lora-path:
	@echo "🧪 202C.1: LoRA->ONNX path PoC..."
	@$(PYTHON_BIN) scripts/dev/202c_lora_to_onnx_path_poc.py

test-202c1-all:
	@echo "🧪 202C.1: pełny pakiet..."
	@$(MAKE) --no-print-directory test-202c1-model-selection
	@$(MAKE) --no-print-directory test-202c1-parity-semantic
	@$(MAKE) --no-print-directory test-202c1-perf-warm
	@$(MAKE) --no-print-directory test-202c1-lora-path

test-202c2-parity-judge:
	@echo "🧪 202C.2: parity z LLM-as-judge..."
	@$(PYTHON_BIN) scripts/dev/202c_gemma3_functional_parity.py \
		--prompts "$(TEST_202C2_PROMPTS)" \
		--json-output test-results/202c2/functional_semantic_parity_judge.json \
		--semantic-match-threshold 0.50 \
		--hard-semantic-kpi 0.90 \
		--judge-runtime ollama \
		--judge-max-samples 12

test-202c2-perf-tuning:
	@echo "🧪 202C.2: tuning perf (krótsza generacja)..."
	@$(PYTHON_BIN) scripts/dev/202c_latency_memory_benchmark.py \
		--prompts "$(TEST_202C2_PROMPTS)" \
		--json-output test-results/202c2/perf_warm_vs_cold_tuned.json \
		--md-output test-results/202c2/perf_warm_vs_cold_tuned.md \
		--max-tokens 128 \
		--temperature 0.1 \
		--warmup 5

test-202c2-all:
	@echo "🧪 202C.2: pakiet kalibracyjny..."
	@$(MAKE) --no-print-directory test-202c2-parity-judge
	@$(MAKE) --no-print-directory test-202c2-perf-tuning

test-202c3-perf-profile:
	@echo "🧪 202C.3: profilowanie perf per kategoria..."
	@$(PYTHON_BIN) scripts/dev/202c_latency_memory_benchmark.py \
		--prompts "$(TEST_202C3_PROMPTS)" \
		--categories chat \
		--repetitions 20 \
		--warmup 3 \
		--max-tokens 160 \
		--temperature 0.1 \
		--json-output test-results/202c3/perf_profile_chat.json \
		--md-output test-results/202c3/perf_profile_chat.md
	@$(PYTHON_BIN) scripts/dev/202c_latency_memory_benchmark.py \
		--prompts "$(TEST_202C3_PROMPTS)" \
		--categories automation \
		--repetitions 20 \
		--warmup 3 \
		--max-tokens 96 \
		--temperature 0.1 \
		--json-output test-results/202c3/perf_profile_automation.json \
		--md-output test-results/202c3/perf_profile_automation.md
	@$(PYTHON_BIN) scripts/dev/202c_latency_memory_benchmark.py \
		--prompts "$(TEST_202C3_PROMPTS)" \
		--categories coding \
		--repetitions 20 \
		--warmup 3 \
		--max-tokens 192 \
		--temperature 0.1 \
		--json-output test-results/202c3/perf_profile_coding.json \
		--md-output test-results/202c3/perf_profile_coding.md

test-202c3-all:
	@echo "🧪 202C.3: pakiet workload-profile..."
	@$(MAKE) --no-print-directory test-202c2-parity-judge
	@$(MAKE) --no-print-directory test-202c3-perf-profile

test-202c4-automation-matrix:
	@echo "🧪 202C.4: macierz stabilizacji automation..."
	@$(PYTHON_BIN) scripts/dev/202c_automation_perf_matrix.py \
		--prompts "$(TEST_202C4_PROMPTS)" \
		--category automation \
		--repetitions 12 \
		--warmup 3 \
		--max-tokens-list 48,64,80,96 \
		--temperature-list 0.0,0.1

test-202c4-all:
	@echo "🧪 202C.4: dalsza optymalizacja i stabilizacja..."
	@$(MAKE) --no-print-directory test-202c2-parity-judge
	@$(MAKE) --no-print-directory test-202c4-automation-matrix

test-202c4-decision-refined:
	@echo "🧪 202C.4: zrefinowany raport decyzyjny..."
	@$(PYTHON_BIN) scripts/dev/202c_decision_report.py \
		--functional-json test-results/202c1/functional_semantic_parity.json \
		--functional-judge-json test-results/202c2/functional_semantic_parity_judge.json \
		--perf-json test-results/202c1/perf_warm_vs_cold.json \
		--automation-matrix-json test-results/202c4/automation_perf_matrix.json \
		--json-output test-results/202c4/decision_report_refined.json \
		--md-output test-results/202c4/decision_report_refined.md

test-202c5-lora-runtime-gap:
	@echo "🧪 202C.5/P0: baseline gap LoRA runtime ONNX (live probe)..."
	@$(PYTHON_BIN) scripts/dev/202c_lora_contract_audit.py \
		--probe-deploy \
		--json-output test-results/202c5/lora_runtime_gap_baseline.json

test-202c6-signature-contract-smoke:
	@echo "🧪 202C.6: smoke kontraktu podpisu adaptera (live backend)..."
	@$(PYTHON_BIN) scripts/dev/202c_signature_contract_smoke.py

test-202c7-signed-activation-success:
	@echo "🧪 202C.7: smoke pelnej aktywacji podpisanego adaptera (live backend)..."
	@$(PYTHON_BIN) scripts/dev/202c_signed_activation_success_smoke.py

test-202d-lora-onnx-deploy:
	@echo "🧪 202D: unit tests — LoRA direct deploy do ONNX runtime (P0)"
	@$(PYTHON_BIN) -m pytest tests/test_adapter_202d_lora_onnx_deploy.py -v

test-202d-lora-onnx-smoke:
	@echo "🧪 202D: smoke P0 — direct_deploy + rollback + shared adapter catalog"
	@$(PYTHON_BIN) scripts/dev/202d_lora_onnx_direct_deploy_smoke.py

test-202d-all: test-202d-lora-onnx-deploy test-202d-lora-onnx-smoke
	@echo "✅ 202D complete"

test-llm-manual:
	@echo "🧪 Manual LLM/runtime tests (operator-triggered only)"
	$(PYTEST_BIN) -n 0 --run-live-tests -m "manual_llm or live_model"

test-duration-audit:
	@echo "🕒 Duration audit (>120s) for long/heavy groups"
	@echo "Long group:"
	@pytest -q -n 1 $$(grep -vE '^[[:space:]]*(#|$$)' config/pytest-groups/long.txt) --durations=0 --durations-min=120 || true
	@echo ""
	@echo "Heavy group:"
	@pytest -q -n 1 $$(grep -vE '^[[:space:]]*(#|$$)' config/pytest-groups/heavy.txt) --durations=0 --durations-min=120 || true
	@echo ""
	@echo "Manual exclusion list: config/pytest-groups/manual-long-running.txt"

test-web-unit:
	bash scripts/dev/wsl_memory_scope.sh test $(NPM) --prefix $(WEB_DIR) run test:unit

test-web-voice-runtime-contracts:
	bash scripts/dev/wsl_memory_scope.sh test $(NPM) --prefix $(WEB_DIR) run test:unit:voice-runtime-contracts

test-web-e2e:
	bash scripts/dev/wsl_memory_scope.sh test $(NPM) --prefix $(WEB_DIR) run test:e2e

test-web-turbo-smoke:
	bash scripts/dev/wsl_memory_scope.sh test $(NPM) --prefix $(WEB_DIR) run test:dev:turbo:smoke

test-web-turbo-smoke-clean:
	bash scripts/dev/wsl_memory_scope.sh test $(NPM) --prefix $(WEB_DIR) run test:dev:turbo:smoke:clean

test-all:
	@overall_start=$$(date +%s); \
	overall_rc=0; \
	\
	run_phase() { \
		local phase_name="$$1"; \
		local phase_target="$$2"; \
		local start_ts end_ts duration duration_min rc status; \
		echo ""; \
		echo "▶️  Faza: $$phase_name"; \
		start_ts=$$(date +%s); \
		set +e; \
		$(MAKE) --no-print-directory "$$phase_target"; \
		rc=$$?; \
		set -e; \
		end_ts=$$(date +%s); \
		duration=$$((end_ts - start_ts)); \
		duration_min=$$(awk "BEGIN {printf \"%.2f\", $$duration/60}"); \
		if [ $$rc -eq 0 ]; then \
			status="OK"; \
		else \
			status="FAIL($$rc)"; \
			overall_rc=1; \
		fi; \
		phase_durations+=("$$duration"); \
		phase_durations_min+=("$$duration_min"); \
		phase_statuses+=("$$status"); \
		echo "⏱️  $$phase_name: $${duration}s ($${duration_min} min) [$${status}]"; \
	}; \
	\
	phase_names=("Backend tests" "Web unit tests" "Web e2e tests"); \
	phase_targets=("test" "test-web-unit" "test-web-e2e"); \
	phase_durations=(); \
	phase_durations_min=(); \
	phase_statuses=(); \
	\
	for i in "$${!phase_names[@]}"; do \
		run_phase "$${phase_names[$$i]}" "$${phase_targets[$$i]}"; \
	done; \
	\
	overall_end=$$(date +%s); \
	overall_duration=$$((overall_end - overall_start)); \
	overall_duration_min=$$(awk "BEGIN {printf \"%.2f\", $$overall_duration/60}"); \
	echo ""; \
	echo "========================================"; \
	echo "📊 Podsumowanie make test-all"; \
	echo "========================================"; \
	for i in "$${!phase_names[@]}"; do \
		printf " - %-18s : %6ss (%6s min)  [%s]\n" "$${phase_names[$$i]}" "$${phase_durations[$$i]}" "$${phase_durations_min[$$i]}" "$${phase_statuses[$$i]}"; \
	done; \
	echo "----------------------------------------"; \
	printf " Σ Czas całkowity      : %6ss (%6s min)\n" "$$overall_duration" "$$overall_duration_min"; \
	if [ $$overall_rc -eq 0 ]; then \
		echo "✅ Status końcowy: OK"; \
	else \
		echo "❌ Status końcowy: FAIL"; \
	fi; \
	echo "========================================"; \
	\
	exit $$overall_rc

test-unit sonar-reports-backend test-fast-coverage test-ci-lite: export VENOM_CODE_QUALITY_GATE = 1

sonar-reports-backend:
	@mkdir -p test-results/sonar
	pytest -n "$(SONAR_BACKEND_PYTEST_WORKERS)" -m "not (performance or smoke or manual_llm or live_model or unsafe_direct_runtime)" -o junit_family=xunit1 --cov=venom_core --cov-report=xml:test-results/sonar/python-coverage.xml --junitxml=test-results/sonar/python-junit.xml

NEW_CODE_COVERAGE_MIN ?= 0
NEW_CODE_PYTEST_WORKERS ?= 4
SONAR_BACKEND_PYTEST_WORKERS ?= 1
NEW_CODE_TEST_GROUP ?= config/pytest-groups/sonar-new-code.txt
NEW_CODE_BASELINE_GROUP ?= config/pytest-groups/ci-lite.txt
NEW_CODE_INCLUDE_BASELINE ?= 1
NEW_CODE_COV_TARGET ?= venom_core
NEW_CODE_COVERAGE_XML ?= test-results/sonar/python-coverage.xml
NEW_CODE_JUNIT_XML ?= test-results/sonar/python-junit.xml
NEW_CODE_COVERAGE_HTML ?= test-results/sonar/htmlcov-new-code
NEW_CODE_PYTEST_MARK_EXPR ?= not (requires_docker or requires_docker_compose or performance or smoke or manual_llm or live_model or unsafe_direct_runtime)
NEW_CODE_CHANGED_LINES_MIN ?= 80
NEW_CODE_DIFF_BASE ?= origin/main
NEW_CODE_AUTO_INCLUDE_CHANGED ?= 1
NEW_CODE_TIME_BUDGET_SEC ?= 90
NEW_CODE_FALLBACK_COVERAGE ?= 1
NEW_CODE_MAX_FALLBACK_TESTS ?= 20
NEW_CODE_MAX_TESTS ?= 0
NEW_CODE_EXCLUDE_SLOW_FASTLANE ?= 1
NEW_CODE_TEST_CATALOG ?= config/testing/test_catalog.json
TEST_INTEL_SLOW_THRESHOLD ?= 1.8
TEST_INTEL_FAST_THRESHOLD ?= 0.1
TEST_INTEL_MIN_TESTS_PROMOTION ?= 3
TEST_INTEL_TOP_N ?= 15
TEST_INTEL_APPEND_HISTORY ?= 1
TEST_INTEL_HISTORY_FILE ?= test-results/sonar/test-intelligence-history.jsonl

test-fast-coverage:
	@mkdir -p "$$(dirname "$(NEW_CODE_COVERAGE_XML)")"
	@if [ -n "$(NEW_CODE_JUNIT_XML)" ]; then mkdir -p "$$(dirname "$(NEW_CODE_JUNIT_XML)")"; fi
	@if [ -n "$(NEW_CODE_COVERAGE_HTML)" ]; then mkdir -p "$(NEW_CODE_COVERAGE_HTML)"; fi
	@$(PYTHON_BIN) scripts/run_new_code_coverage_gate.py \
		--pytest-bin "$(PYTEST_BIN)" \
		--baseline-group "$(NEW_CODE_BASELINE_GROUP)" \
		--new-code-group "$(NEW_CODE_TEST_GROUP)" \
		--include-baseline "$(NEW_CODE_INCLUDE_BASELINE)" \
		--diff-base "$(NEW_CODE_DIFF_BASE)" \
		--time-budget-sec "$(NEW_CODE_TIME_BUDGET_SEC)" \
		--timings-junit-xml "$(NEW_CODE_JUNIT_XML)" \
		--exclude-slow-fastlane "$(NEW_CODE_EXCLUDE_SLOW_FASTLANE)" \
		--max-tests "$(NEW_CODE_MAX_TESTS)" \
		--catalog "$(NEW_CODE_TEST_CATALOG)" \
		--fallback-coverage "$(NEW_CODE_FALLBACK_COVERAGE)" \
		--max-fallback-tests "$(NEW_CODE_MAX_FALLBACK_TESTS)" \
		--mark-expr "$(NEW_CODE_PYTEST_MARK_EXPR)" \
		--cov-target "$(NEW_CODE_COV_TARGET)" \
		--coverage-xml "$(NEW_CODE_COVERAGE_XML)" \
		--coverage-html "$(NEW_CODE_COVERAGE_HTML)" \
		--junit-xml "$(NEW_CODE_JUNIT_XML)" \
		--cov-fail-under "$(NEW_CODE_COVERAGE_MIN)" \
		--workers "$(NEW_CODE_PYTEST_WORKERS)" \
		--min-coverage "$(NEW_CODE_CHANGED_LINES_MIN)" \
		--sonar-config "sonar-project.properties"

test-light-coverage:
	@echo "⚠️  test-light-coverage jest aliasem kompatybilności. Użyj: make test-fast-coverage"
	@$(MAKE) --no-print-directory test-fast-coverage

check-new-code-coverage: test-fast-coverage
	@$(MAKE) --no-print-directory check-file-coverage-floor \
		COVERAGE_XML="$(NEW_CODE_COVERAGE_XML)" \
		COVERAGE_FLOOR_FILE="config/coverage-file-floor.txt"

check-new-code-coverage-diagnostics:
	@$(PYTHON_BIN) scripts/check_new_code_coverage.py \
		--coverage-xml "$(NEW_CODE_COVERAGE_XML)" \
		--sonar-config "sonar-project.properties" \
		--diff-base "$(NEW_CODE_DIFF_BASE)" \
		--scope "$(NEW_CODE_COV_TARGET)" \
		--min-coverage "$(NEW_CODE_CHANGED_LINES_MIN)"

check-file-coverage-floor:
	@$(PYTHON_BIN) scripts/check_file_coverage_floor.py \
		--coverage-xml "$(COVERAGE_XML)" \
		--thresholds "$(COVERAGE_FLOOR_FILE)"

# Szybki tryb lokalny: krótsza pętla developerska bez zmiany gate'ów CI.
check-new-code-coverage-local:
	@$(MAKE) check-new-code-coverage \
		NEW_CODE_INCLUDE_BASELINE=0 \
		NEW_CODE_FALLBACK_COVERAGE=0 \
		NEW_CODE_TIME_BUDGET_SEC=45 \
		NEW_CODE_COVERAGE_XML=test-results/local-fast/python-coverage.xml \
		NEW_CODE_JUNIT_XML=test-results/local-fast/python-junit.xml \
		NEW_CODE_COVERAGE_HTML=

# Simulated checks use settings defaults unless ENV_FILE was explicitly supplied.
ifeq ($(origin ENV_FILE),file)
pr-fast agent-pr-fast pr-fast-local: ENV_FILE := /dev/null
endif

pr-fast:
	@bash scripts/pr_fast_check.sh

# Agent-friendly wrapper: best-effort refresh of origin/main, then runs pr-fast.
agent-pr-fast:
	@# Best-effort refresh of origin/main: skip or warn if remote is missing/unreachable.
	@if git remote get-url origin >/dev/null 2>&1; then \
		git fetch --no-tags origin +refs/heads/main:refs/remotes/origin/main || \
		echo "Warning: git fetch origin/main failed; continuing without refreshed base ref."; \
	else \
		echo "Warning: remote 'origin' not found; skipping git fetch for agent-pr-fast."; \
	fi
	@PR_BASE_REF=origin/main $(MAKE) --no-print-directory pr-fast

# Lokalny skrót zamiast pełnego pr-fast + osobnego check-new-code-coverage.
pr-fast-local:
	@$(MAKE) check-new-code-coverage-local

sonar-reports-backend-new-code: test-fast-coverage

sonar-reports-frontend:
	bash scripts/dev/wsl_memory_scope.sh test $(NPM) --prefix $(WEB_DIR) run test:unit:coverage

sonar-reports: sonar-reports-backend sonar-reports-frontend

openapi-export:
	@$(PYTHON_BIN) scripts/export_openapi.py --output openapi/openapi.json

openapi-codegen-types:
	@$(PYTHON_BIN) scripts/check_openapi_contract.py --update

openapi-check:
	@$(PYTHON_BIN) scripts/check_openapi_contract.py

pytest:
	@set +e; \
	bash scripts/run-pytest-optimal.sh; \
	rc=$$?; \
	$(call handle_pytest_no_tests,pytest) \
	if [ $$rc -ne 0 ]; then \
		echo ""; \
		echo "❌ make pytest: testy nie przeszły (exit=$$rc)."; \
		echo "   Sprawdź sekcję 'short test summary info' powyżej."; \
		exit $$rc; \
	fi

e2e:
	bash scripts/run-e2e-optimal.sh

test-optimal: pytest e2e

test-ci-lite:
	TESTS=$$(grep -vE '^[[:space:]]*(#|$$)' config/pytest-groups/ci-lite.txt); \
	if [ -z "$$TESTS" ]; then \
		echo "❌ Brak testów w config/pytest-groups/ci-lite.txt"; \
		exit 1; \
	fi; \
	$(PYTEST_BIN) -q -m "not (manual_llm or live_model or unsafe_direct_runtime)" $$TESTS

audit-ci-lite:
	@$(MAKE) --no-print-directory ci-lite-preflight
	@echo "🔍 Audyt zależności w testach CI Lite..."
	@$(PYTHON_BIN) scripts/audit_lite_deps.py --import-smoke
	@echo "🔍 Lekka walidacja polityki zależności..."
	@$(PYTHON_BIN) scripts/dev/env_audit.py --ci-check

test-intelligence-report:
	@$(PYTHON_BIN) scripts/test_intelligence_report.py \
		--junit-xml test-results/sonar/python-junit.xml \
		--ci-lite-group config/pytest-groups/ci-lite.txt \
		--new-code-group config/pytest-groups/sonar-new-code.txt \
		--catalog config/testing/test_catalog.json \
		--slow-threshold "$(TEST_INTEL_SLOW_THRESHOLD)" \
		--fast-threshold "$(TEST_INTEL_FAST_THRESHOLD)" \
		--min-tests-for-promotion "$(TEST_INTEL_MIN_TESTS_PROMOTION)" \
		--top-n "$(TEST_INTEL_TOP_N)" \
		--history-file "$(TEST_INTEL_HISTORY_FILE)" \
		--append-history "$(TEST_INTEL_APPEND_HISTORY)" \
		--output text

architecture-drift-check:
	@$(PYTHON_BIN) scripts/check_github_actions_node_runtime.py
	@$(PYTHON_BIN) scripts/check_architecture_contracts.py \
		--contracts config/architecture/contracts.yaml \
		--source-root venom_core
	@$(PYTHON_BIN) scripts/validate_sonar_architecture.py \
		--config config/architecture/sonar-architecture.yaml

architecture-sonar-export:
	@$(PYTHON_BIN) scripts/export_sonar_intended_architecture_payload.py \
		--config config/architecture/sonar-architecture.yaml \
		--output test-results/sonar/architecture-summary.json

optional-modules-contracts-check:
	@$(PYTHON_BIN) scripts/check_optional_modules_contracts.py --repo-root .

test-lane-contracts-check:
	@$(PYTHON_BIN) scripts/check_test_lane_contracts.py \
		--contracts config/testing/lane_contracts.yaml \
		--assignments config/testing/lane_assignments.yaml \
		--repo-root .

test-catalog-sync:
	@$(PYTHON_BIN) scripts/generate_test_catalog.py \
		--repo-root . \
		--output config/testing/test_catalog.json \
		--write 1

test-catalog-check:
	@ENFORCE_CHANGED_TEST_NEW_CODE=1; \
	if [ "$${CI:-}" = "true" ] || [ "$${CI:-}" = "1" ]; then \
		ENFORCE_CHANGED_TEST_NEW_CODE=0; \
	fi; \
	$(PYTHON_BIN) scripts/check_test_catalog.py \
		--catalog config/testing/test_catalog.json \
		--repo-root . \
		--ci-lite-group config/pytest-groups/ci-lite.txt \
		--new-code-group config/pytest-groups/sonar-new-code.txt \
		--fast-group config/pytest-groups/fast.txt \
		--long-group config/pytest-groups/long.txt \
		--heavy-group config/pytest-groups/heavy.txt \
		--enforce-changed-test-new-code "$$ENFORCE_CHANGED_TEST_NEW_CODE" \
		--diff-base "$(NEW_CODE_DIFF_BASE)"

test-groups-sync:
	@$(PYTHON_BIN) scripts/sync_pytest_groups_from_catalog.py \
		--repo-root . \
		--catalog config/testing/test_catalog.json \
		--write 1

test-groups-check:
	@$(PYTHON_BIN) scripts/sync_pytest_groups_from_catalog.py \
		--repo-root . \
		--catalog config/testing/test_catalog.json \
		--check

test-dynamic-preview:
	@mkdir -p test-results/sonar
	@$(PYTHON_BIN) scripts/resolve_sonar_new_code_tests.py \
		--baseline-group config/pytest-groups/ci-lite.txt \
		--new-code-group config/pytest-groups/sonar-new-code.txt \
		--include-baseline 1 \
		--diff-base "$(NEW_CODE_DIFF_BASE)" \
		--exclude-slow-fastlane 1 \
		--catalog config/testing/test_catalog.json \
		--debug-json test-results/sonar/dynamic-selection-preview.json >/dev/null
	@echo "✅ Dynamic preview saved: test-results/sonar/dynamic-selection-preview.json"

test-env-contracts-ollama:
	@ENV_CONTRACT_PROFILE=ollama \
	ENV_CONTRACT_ACTIVE_LLM_SERVER=ollama \
	ENV_CONTRACT_LLM_LOCAL_ENDPOINT=http://localhost:11434/v1 \
	$(PYTEST_BIN) -q tests/test_env_contracts.py::test_runtime_profile_endpoint_contracts[ollama]

test-env-contracts-vllm:
	@ENV_CONTRACT_PROFILE=vllm \
	ENV_CONTRACT_VLLM_ENDPOINT=http://localhost:8001/v1 \
	$(PYTEST_BIN) -q tests/test_env_contracts.py::test_runtime_profile_endpoint_contracts[vllm]

test-env-contracts-multi-runtime:
	@ENV_CONTRACT_PROFILE=multi_runtime \
	ENV_CONTRACT_ACTIVE_LLM_SERVER=multi_runtime \
	ENV_CONTRACT_LLM_LOCAL_ENDPOINT=http://localhost:8014/v1 \
	ENV_CONTRACT_GEMMA4_AUDIO_ENDPOINT=http://localhost:8014/v1 \
	$(PYTEST_BIN) -q tests/test_env_contracts.py::test_runtime_profile_endpoint_contracts[multi_runtime]

test-223e-slo-gate:
	@echo "🧪 223E: quality gate SLO (probe success, fallback rate, p95 first chunk)..."
	@$(PYTEST_BIN) -q tests/test_model_introspection_operator_trends_service.py

test-223e-slo-consecutive:
	@echo "🧪 223E: SLO gate on persisted trends (3 consecutive windows)..."
	@$(PYTHON_BIN) -c "from venom_core.services import model_introspection_operator_trends_service as s; r=s.evaluate_persisted_slo_windows(window=20, required_consecutive=3); print(r); import sys; sys.exit(0 if r.get('ok') else 1)"

ci-lite-preflight:
	@if ! command -v "$(PYTHON_BIN)" >/dev/null 2>&1; then \
		echo "❌ Nie znaleziono interpretera Pythona: $(PYTHON_BIN)"; \
		echo "   Skonfiguruj środowisko (np. make ci-lite-bootstrap) i spróbuj ponownie."; \
		exit 2; \
	fi
	@if [ ! -x "$(VENV)/bin/python" ]; then \
		if [ "$${CI:-}" = "true" ]; then \
			echo "ℹ️ CI mode: brak $(VENV), używam $(PYTHON_BIN)"; \
		else \
			echo "❌ Brak środowiska $(VENV)."; \
			echo "   Uruchom: make ci-lite-bootstrap"; \
			exit 2; \
		fi; \
	fi
	@$(PYTHON_BIN) scripts/ci_lite_preflight.py

ci-lite-bootstrap:
	@update_flag=""; if [ -d "$(VENV)" ]; then update_flag="--update"; fi; \
		python3 scripts/bootstrap_dependency_profile.py --profile ci --venv "$(abspath $(VENV))" $$update_flag

install-hooks:
	pre-commit install
	pre-commit install --hook-type pre-push

sync-sonar-new-code-group:
	pre-commit run --hook-stage manual update-sonar-new-code-group

agent-prep:
	@$(PYTHON_BIN) scripts/generate_agent_context_brief.py --mode preflight --repo-root .
	@echo "✅ Preflight brief generated:"
	@echo "   - test-results/agent-context/preflight-brief.json"
	@echo "   - test-results/agent-context/preflight-brief.md"
