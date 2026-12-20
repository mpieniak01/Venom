# Testing Policy

This document is the single source of truth for daily local testing, PR readiness checks, and release-oriented validation.

Security baseline and required controls are described in `docs/SECURITY_POLICY.md`.

## Testing Ladder (from fastest to strictest)

### Level 1: Daily local work (every day)

Goal: very fast feedback while coding.

Before adding new tests, verify required dependencies are available in the current environment and that they are allowed by the CI-lite dependency policy.

From the root of your current worktree, use its existing environment and run the test for the changed behavior. Replace the example path with the relevant test file or node ID.

```bash
.venv/bin/python -m pytest -q tests/test_example.py
```

When frontend code changes, add:

```bash
npm --prefix web-next run lint
```

### Level 2: Branch ready for PR (mandatory before push)

Goal: verify the branch with lightweight PR-equivalent gates.

Run one command:

```bash
make pr-fast
```

Standalone architecture contract check (also executed inside `pr-fast`):

```bash
make architecture-drift-check
```

Standalone test-lane contract check (also executed inside `pr-fast`):

```bash
make test-lane-contracts-check
```

Canonical test taxonomy check (also executed inside `pr-fast`):

```bash
make test-catalog-check
```

Regenerate canonical catalog after larger test refactors/renames:

```bash
make test-catalog-sync
```

Sync pytest group files from catalog:

```bash
make test-groups-sync
```

Verify group files are synchronized (no manual drift):

```bash
make test-groups-check
```

Ensure hooks are installed for both `pre-commit` and `pre-push`:

```bash
make install-hooks
```

What it includes:

- changed-file scope detection against `origin/main` (or `PR_BASE_REF`)
- backend fast lane: compile check + architecture drift guard + test-lane contracts guard + test-catalog guard + CI-lite audit + changed-lines coverage gate
- frontend fast lane (only when `web-next/**` changed): lint + unit CI-lite

Lane/group naming contract:

- `config/pytest-groups/fast.txt` is the canonical fast-scope backend list.
- Use `fast` naming in commands/groups. `config/pytest-groups/light.txt` remains a deprecated compatibility alias of `fast.txt` and should not be edited independently.

Test taxonomy model (canonical source: `config/testing/test_catalog.json`):

- `domain`: business/system scope (for example `academy`, `workflow`, `providers`, `runtime`)
- `test_type`: `unit`, `route_contract`, `service_contract`, `integration`, `perf`, `gate`
- `intent`: regression/contract/gate/security/performance
- `legacy_targeted`: historical PR-gate/coverage-wave style tests; must be domain-assigned

Single source of truth contract:

- `config/testing/test_catalog.json` is canonical for test metadata and lane eligibility.
- `config/testing/test_catalog.yaml` is kept as a compatibility symlink to `test_catalog.json` for legacy tooling.
- Pytest group files are generated/synchronized from catalog (`make test-groups-sync`).
- Manual edits in generated group files are not supported; use sync command instead.

When adding a new test (`tests/**/test_*.py`), run:

```bash
make test-catalog-sync
make test-groups-sync
make test-catalog-check
make pr-fast
```

The Academy repository runs its route contracts and UI tests in its own CI.

- backend: `tests/academy_rest/test_academy_models_module.py` keeps `model_catalog.trainable_models` classification, runtime family gating, and canonical adapter metadata rules,
- backend: `tests/academy_rest/test_academy_api_contracts.py` keeps end-to-end Academy route contracts (`training`, `self-learning`, adapter activation/deactivation, structured errors),
- backend: `tests/academy_rest/test_academy_self_learning_routes.py` keeps structured `reason_code` error mapping for self-learning routes,
- frontend: `web-next/tests/academy-training-picker.test.ts` and `web-next/tests/self-learning-ui.component.test.tsx` keep explicit `server + model + base_model` selection semantics,
- frontend: `web-next/tests/self-learning-panel-error.test.tsx` and `web-next/tests/academy-api.test.ts` keep structured error presentation in UI,
- frontend/browser: [Academy Playwright smoke](https://github.com/mpieniak01/venom-module-academy/blob/codex/academy-extraction-pr2/web-next/tests/academy-smoke.spec.ts) keeps the canonical flow `repo_readmes -> adapter canonical metadata -> activate -> chat`.

Rules:

- tests must not encode fallback to `ACADEMY_DEFAULT_BASE_MODEL`, `LAST_MODEL_*`, or `LLM_MODEL_NAME` as valid Academy behavior,
- adapters without canonical `metadata.json` are invalid artifacts and should be represented in tests as blocked/removed state, not repairable state,
- Chat, Training, and Self-learning must all derive runtime/model selection from `/api/v1/system/llm-runtime/options`, not from separate hardcoded fixtures.

Environment precondition skip contract (197B):

- Test suites that require running services must classify environment state using reason codes:
  - `stack_not_started`
  - `stack_degraded`
  - `runtime_model_unavailable`
  - `runtime_busy`
  - `proxy_identity_unverified`
  - `runtime_not_local`
- For live generation, the read-only preflight requires an available local model runtime and the same API boot ID from `/api/v1/system/status` directly and through the panel. Run `E2E_REQUIRE_MODEL=1 npm --prefix web-next run test:e2e:preflight` against the running stack.
- `stack_not_started` and `stack_degraded` are precondition failures, not product regressions:
  - E2E preflight must return skip-path (non-zero diagnostic state mapped to skip),
  - functional E2E tests must skip when runtime/model is not ready,
  - backend tests that require live stack must use `@pytest.mark.requires_stack` and skip when precondition is not met.
- A red test (`fail`) is reserved for functional regression when preconditions are satisfied (`ready`).

### Level 3: PR quality gates (mandatory before merge)

Goal: align with CI and Sonar expectations.

Minimum PR-ready set (copy 1:1):

```bash
pre-commit run --all-files
mypy venom_core
make check-new-code-coverage
```

Gate vs telemetry contract:

- `make check-new-code-coverage` is a merge-blocking gate.
- `make test-intelligence-report` is telemetry/trend and does not block merge.
- `make check-new-code-coverage-diagnostics` is optional manual diagnostics (non-gate helper output).

Coverage gate defaults:

- diff base: `origin/main`
- minimum changed-lines coverage: `80%`

Useful overrides:

```bash
NEW_CODE_CHANGED_LINES_MIN=80 make check-new-code-coverage
NEW_CODE_DIFF_BASE=origin/main make check-new-code-coverage
NEW_CODE_AUTO_INCLUDE_CHANGED=1 make check-new-code-coverage
```

Optional lightweight intelligence report (runtime impact + flaky candidates):

```bash
make test-intelligence-report
```

The report appends a trend snapshot to `test-results/sonar/test-intelligence-history.jsonl`.
Calibrated defaults (task 179 threshold calibration):
- `TEST_INTEL_SLOW_THRESHOLD=1.8` (ci-lite demotion candidate threshold)
- `TEST_INTEL_FAST_THRESHOLD=0.1` (new-code promotion candidate threshold)
- `TEST_INTEL_MIN_TESTS_PROMOTION=3` (avoid promotion noise for tiny files)

Manual override example:

```bash
TEST_INTEL_SLOW_THRESHOLD=2.0 TEST_INTEL_FAST_THRESHOLD=0.08 make test-intelligence-report
```

New-code coverage run behavior:

- baseline test groups: `config/pytest-groups/ci-lite.txt` + `config/pytest-groups/sonar-new-code.txt`
- automatic include of changed tests/modules is enabled by default (`NEW_CODE_AUTO_INCLUDE_CHANGED=1`)
- changed test auto-include pattern: `tests/**/test_*.py`
- resolver script: `scripts/resolve_sonar_new_code_tests.py` (catalog-aware selection with metadata: `selection_reason`, `domain`, `legacy_targeted`)
- group sync source: `scripts/sync_pytest_groups_from_catalog.py` (`test_catalog.json` -> `ci-lite/new-code/fast/long/heavy`)
- if `ripgrep` (`rg`) is unavailable locally, resolver falls back to pure Python scanning
- CI backend-lite installs `ripgrep` for faster selection and deterministic logs

Determinism contract (why this does not flake):

- PRs to `main` use `NEW_CODE_TIME_BUDGET_SEC=90` as a soft estimated-cost budget for optional tests; mandatory tests remain selected. Main uses the full backend Sonar report.
- `config/coverage-file-floor.txt`: floor anchor tests are always included.
- `ripgrep` (`rg`) in CI: stable, fast resolver with readable logs.
- `scripts/check_test_catalog.py` also validates release groups (`fast/long/heavy`) against catalog lane eligibility.

How to verify coverage locally before push:

```bash
make check-new-code-coverage
```

Read these outputs:

- changed-lines verdict (`changed-lines coverage`)
- per-file floor verdict (`OK: coverage floors passed for ... files`)
- artifacts: `test-results/sonar/python-coverage.xml`, `test-results/sonar/python-junit.xml`

Quick triage hints (when gate fails):

- changed-lines coverage fail: add missing tests or enable `NEW_CODE_AUTO_INCLUDE_CHANGED=1`.
- coverage floors fail: missing anchor tests for a module listed in `config/coverage-file-floor.txt`.
- missing local `rg`: logs show Python fallback; install `ripgrep` when local/CI diverges.

Quality snapshot (reference, 2026-02-28):

- Sonar new-code coverage: `90.22%` (gate target: `>=80%`)
- Sonar overall coverage: `86.9%`
- Quality Gate: `Passed`

### Level 4: Release-oriented validation (when needed)

Goal: higher confidence for larger changes or pre-release checks.

Backend:

```bash
make pytest
```

`make pytest` runs backend groups in order: `fast` -> `long` -> `heavy`, with
4, 2 and 1 workers by default. These values are not yet qualified as optimal
for every host workload.

- `fast` and `long` exclude `performance` and `manual_llm`; `heavy` includes
  simulated performance cases. All groups exclude marked live, direct runtime
  and Docker tests and honor `manual-long-running.txt`.
- `make test-group-plan` shows files, filters and workers without executing tests.
  Run one group with `make test-group-fast`, `make test-group-long` or
  `make test-group-heavy`. Wall time, JUnit and `summary.json` are stored under
  `test-results/test-groups/run-*`.
- Reports count selected/executed cases and pytest skips; xdist JUnit does not
  count selector-deselected cases. An `unknown` inventory result is not proof
  that a test avoids hardware or child processes.
- `PYTEST_FAST_WORKERS`, `PYTEST_LONG_WORKERS`, `PYTEST_HEAVY_WORKERS`,
  `PYTEST_TEST_TIMEOUT_SECONDS` and `PYTEST_GROUP_TIMEOUT_SECONDS` accept
  positive integers. External `PYTEST_ADDOPTS` is preserved.

For GitHub PRs targeting `main`, backend `check-new-code-coverage` uses a soft
90-second test-selection budget based on estimated file costs. The baseline,
eligible changed and direct tests, and coverage-floor anchors remain mandatory
when their cost exceeds that budget. The budget is not a wall-clock limit or a
10-minute guarantee. The 80% changed-line threshold and per-file floors are
unchanged; fallback may select additional tests. A push to `main` or a manual CI
run on `main` generates the full backend Sonar report. A separate simulated
regression covers the main groups after pushes to `main` and on a schedule.

Live tests are skipped by default. Explicit execution requires the existing
local Venom, readiness of the required resources, and at most one worker;
direct-model tests without host admission remain blocked. Physical browser E2E
is skipped until the UI-to-API binding can be verified. Report skips separately
from passing cases. A skipped or partial E2E profile returns exit code 2; a
complete pass returns 0.

Manual/operator-only LLM checks:

```bash
make test-llm-manual
```

Manual performance checks:

```bash
make test-perf
```

Duration audit for long/heavy (>120s):

```bash
make test-duration-audit
```

Frontend:

```bash
npm --prefix web-next run build
npm --prefix web-next run test:e2e
```

Sonar report bundle:

```bash
make sonar-reports
```

Artifacts:

- `test-results/sonar/python-coverage.xml`
- `test-results/sonar/python-junit.xml`
- `web-next/coverage/lcov.info` (`npm --prefix web-next run test:unit:coverage`)

Performance/latency scenarios:

- `docs/TESTING_CHAT_LATENCY.md`
- `npm --prefix web-next run test:perf`
- `pytest tests/perf/test_chat_pipeline.py -m performance`
- `./scripts/run-locust.sh`

Notes:
- Environment-configuration and LLM runtime stress/latency verification are manual by policy.
- Regression gates should validate deterministic product behavior, not benchmark throughput.

## CI and Sonar Gates (reference)

Required PR gates:

- Forbidden Paths Guard (`forbidden-paths` job in CI)
- Architecture drift guard (`architecture-drift-guard` job in CI)
- Backend lite (pytest): lane contracts + catalog/groups guard + preprod readonly smoke + changed-lines coverage gate
- Frontend lite (lint): lint + unit CI-lite
- OpenAPI Contract (export + TS codegen)
- Quick validator (syntax + CI-lite deps)
- SonarCloud Scan (bugs, vulnerabilities, maintainability, duplication)
- Sonar imports LCOV from core unit and component tests. See `web-next/.c8rc.json` for the scope. Optional modules are outside this measurement.

## Quality Criteria and Typical Failure Areas

These are the recurring quality risks in this repository and how we measure them.

### 1) Security issues

Typical failures:

- logging user-controlled data in backend routes
- regex patterns vulnerable to catastrophic backtracking
- incomplete Security Hotspot review in Sonar

Indicators:

- Sonar `Security Hotspots Reviewed`: target `100%` for PR scope
- Sonar `Vulnerabilities` and `Bugs`: no new `Critical/High`

### 2) Spaghetti / overly complex code paths

Typical failures:

- high cognitive complexity (`brain-overload`)
- long condition trees in route handlers and orchestration code
- hard-to-read control flow with mixed responsibilities

Indicators:

- Python complexity check: `ruff check venom_core --select C901`
- dead-code heuristic audit (Python): `make audit-dead-code`
- Sonar Cognitive Complexity rule threshold per function: `<= 15`
- no new `Critical` maintainability issues in PR scope

### 3) Excessive nesting

Typical failures:

- deeply nested blocks/callbacks reducing readability and testability

Indicators:

- Sonar code smell on deep nesting: no new open issue in PR scope
- prefer guard clauses / early returns during refactor

### 4) Weak new-code coverage

Typical failures:

- PR passes unit tests, but changed lines remain uncovered
- tests not included in the lightweight Sonar group

Indicators:

- local changed-lines gate: `make check-new-code-coverage`
- enforced minimum: `NEW_CODE_CHANGED_LINES_MIN=80` (default)
- recommended safety target before push: `>= 80%`
- Sonar new-code reference branch: `main` (`sonar.newCode.referenceBranch=main`)
- anomaly triage policy: `docs/QUALITY_FALSE_GREEN_TRIAGE.md`

### 5) Optional dependency drift in CI-lite

Typical failures:

- test imports optional package not present in CI-lite environment
- optional package missing turns into test `ERROR`/`FAILED` instead of explicit skip
- new test added but dependency behavior not documented

Indicators:

- optional library tests use `pytest.importorskip(...)` when dependency is not mandatory for CI-lite
- lightweight/system helper dependencies (for core parsing or test selection), e.g. `ripgrep`, are installed in CI-lite job
- backend-lite run shows explicit `skipped` (not import error) for optional-dependency tests

## Dead-Code Triage Procedure (heuristic audit)

Use when `make audit-dead-code` or `make audit-dead-code-full` reports findings.

Runtime contract for tools:
- run from repository virtualenv only: `source .venv/bin/activate`
- vulture path is manual-only (not CI gate): `make audit-dead-code-vulture-install`
- do not install global Python packages outside `.venv`

1. Confirm if the symbol is truly unused:
- search references in repo (`rg "<symbol_name>"`)
- verify dynamic dispatch/registration paths (decorators, string lookups, plugin maps)
2. If truly unused, remove the symbol in the same PR.
3. If intentionally retained, add a narrow exception to `config/dead_code_allowlist.txt`:
- prefer exact rule `path/to/file.py:symbol`
- use wildcard rule `dir/*:symbol` only when many equivalent cases exist
4. Every allowlist entry must include a short rationale in PR description (owner + expected removal condition).
5. Do not treat this audit as a release blocker by itself; it is a review signal. Block only on confirmed defects or policy violations.
6. For vulture-specific exceptions use `config/dead_code_vulture_allowlist.txt` (`path.py:symbol`, `dir/*:symbol`, or `path.py:line`).
7. `make audit-dead-code-full` is an operator manual tool; it is not a default CI hard gate.

### Dead-Code Audit Command Matrix

Use this matrix to avoid ambiguity between heuristic and vulture paths.

| Command | Script path | Heuristic findings | Vulture findings | CI hard gate |
| --- | --- | --- | --- | --- |
| `make audit-dead-code` | `scripts/dev/dead_code_audit.py` | Yes | No | No |
| `make audit-dead-code-vulture-install` | `.venv` pip install (`vulture==2.14`) | No | No | No |
| `make audit-dead-code-full` | `scripts/dev/dead_code_audit.py --with-vulture` | Yes | Yes | No |

Additional notes:
- run from repo virtualenv: `source .venv/bin/activate`
- no global Python package installation
- allowlists:
  - heuristic: `config/dead_code_allowlist.txt`
  - vulture: `config/dead_code_vulture_allowlist.txt`

## Test Artifacts Policy

Do not commit test output artifacts.

Ignored by policy:

- `**/test-results/`
- `perf-artifacts/`
- `playwright-report/`
- Sonar local artifacts generated by `make sonar-reports`

## Definition of Done (Quality Gates)

A change is `Done` only when all gates below are green for the PR scope:

1. Fast local PR gate passed: `make pr-fast`
2. Static quality passed:
   - `pre-commit run --all-files`
   - `mypy venom_core`
   - `ruff check venom_core --select C901` (no remaining complexity violations in changed scope)
3. New-code coverage gate passed:
   - `make check-new-code-coverage`
   - changed-lines coverage `>= 80%`
4. SonarCloud PR gate passed:
   - no new `Critical/High` bugs/vulnerabilities
   - no new open maintainability blocker in PR scope
   - Security Hotspots in PR scope reviewed (`100%`)
5. If frontend changed:
   - `npm --prefix web-next run lint`
   - `npm --prefix web-next run test:unit:ci-lite`

## Optional Dependency Policy (CI-lite)

Use this rule for tests executed by `make check-new-code-coverage`:

1. Install in CI-lite when dependency is lightweight and broadly useful for fast gates.
2. Use `pytest.importorskip("package")` when dependency is heavy, environment-specific, or optional by design.
3. Never allow optional dependency absence to fail backend-lite with raw import errors.

Examples currently enforced:

- `tests/test_mcp_manager.py` uses `pytest.importorskip("mcp")`
- `tests/test_model_discovery.py` uses `pytest.importorskip("bs4")` in scraping-specific path
- backend-lite job installs `ripgrep` for `scripts/resolve_sonar_new_code_tests.py`

## Integrated remediation before publication

For a remediation spanning runtime code, existing tests and the UI, assign disjoint file ownership to parallel workers. One coordinator owns shared test metadata and Git integration. Pause all tracked writes before commits: pre-commit may temporarily stash every unstaged tracked change, including another worker's files.

Validate each coherent change locally, then run the complete integrated regression on a recorded commit before publishing release branches:

- `make pr-fast`, `mypy venom_core`, catalog/group checks and the main-equivalent backend suite (`make sonar-reports-backend`). Record skipped environment-dependent tests separately from passing tests.
- Frontend lint, TypeScript, all unit and component tests, build and applicable Playwright scenarios. Test CSS changes in a real browser with dark/light themes, narrow/wide viewports and keyboard focus; class-string assertions alone do not establish visual compatibility.
- Review public aliases, callback Promise/error behavior, SSE event order, timeout budgets and state snapshots across `await`. Keep retry/backoff sequential where the next operation depends on the previous result.

Preserve every original assertion when splitting composite checks. In exception tests, prepare unrelated inputs before `pytest.raises` so only the intended operation can satisfy it. Use fixtures or `monkeypatch` to restore global state; an intentionally added attribute must also disappear during teardown.

Record the tested revision, commands, actual exit codes and environmental omissions. Verify that the final release tree matches the integrated tree. Hosted quality gates still require their supported PR context; a local upload, unavailable gate or skipped suite is not a passing result. Rule findings that protect a real contract require individual evidence rather than broad suppressions or relaxed thresholds.
