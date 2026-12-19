# Coding Agent Guide

This is the canonical guide for coding agents working in Venom. Start with the repository [AGENTS.md](../AGENTS.md), then read the sections relevant to the task. The [Polish translation](PL/CODING_AGENT_GUIDE.md) covers the same workflow. The [system agent catalog](SYSTEM_AGENTS_CATALOG.md) describes agents that run inside the application.

## Core Rules

- Keep changes small, testable, and easy to review. Make error paths explicit and cover them where practical.
- Preserve typing quality (`mypy venom_core`). Address relevant Sonar and Snyk findings.
- Identify the branch, task document, and affected components before editing. Check actual data paths before changing UI text or documentation.
- Run commands from the current Git worktree. Use the existing environment selected for that worktree.
- Use Polish for workspace responses by default, unless the user or deliverable specifies another language.

## Worktree and Dependencies

Check `git rev-parse --show-toplevel` and `git status --short --branch`. Run the following commands from that worktree's root.

```bash
.venv/bin/python --version
.venv/bin/python -m pytest --version
```

The explicit executable works across separate shell calls. A worktree may link `.venv` to a shared environment. Check the link before installing or upgrading dependencies. Use the repository's [Linux or WSL2 setup](../README.md#quick-start-on-linux-or-wsl2) for the application profile or `make ci-lite-bootstrap` for a fresh CI-lite environment. For frontend work, run `npm --prefix web-next ci` when dependencies are absent or the lockfile has changed, and follow any additional install requirement in CI.

### WSL memory isolation

On WSL with systemd the stack runs the API and Web in separate scopes with 5 GiB and 4 GiB RAM limits respectively and no swap. Use `make test-unit` for Python or `make test-web-unit` for the frontend. Each independent test scope gets 4 GiB. Keep parallel runs within the available memory budget.

If startup reports an OOM in `init.scope`, inspect `systemctl status init.scope`, `cat /sys/fs/cgroup/init.scope/memory.events` and `journalctl -k -g 'Out of memory'`. A stopping scope can kill newly started processes. Before restarting WSL, save work in every distribution and check `wsl.exe --list --running` in PowerShell. In the Venom distribution, as the stack owner, run `venom-full status`, `venom-full stack-plan` and `venom-full stack-stop-check STOP_SCOPE=all`. Resolve any ownership or profile mismatch first. After successful checks run `venom-full stop`, stop other workloads and close WSL clients. PowerShell's `wsl.exe --shutdown` stops all distributions including Docker Desktop's backend. Restore the previously active services and profile, then verify stack status and API health. For React tests compare primitive values or use boolean assertions so failure messages do not format entire DOM trees.

## Validation Workflow

Follow the [testing policy](TESTING_POLICY.md) for daily, PR, and release validation.

1. Run the smallest test for the changed behavior. For Python, use `.venv/bin/python -m pytest -q` with the actual test file or node ID. For frontend changes, use `make test-web-unit`, or `make test-web-e2e` when the scope includes end-to-end behavior.
2. For Python code or tests, run `make test-catalog-check`, `make test-groups-check`, and `make check-new-code-coverage-diagnostics` as relevant. When adding tests, follow the registration protocol below.
3. Run `make pr-fast` before completing changes that include any non-Markdown file. Run broader checks for the PR or release when the [testing policy](TESTING_POLICY.md) calls for them.

Read-only tasks and changes limited to `*.md` may skip the gate. The GitHub session-end hook checks committed changes from the merge base with `PR_BASE_REF` (default `origin/main`), staged changes, unstaged changes, and untracked files that Git does not ignore. If Git cannot resolve the merge base, the hook runs the gate because it cannot confirm the exception.

## Gate Failures

Fix failures in the task scope, rerun the relevant test, then repeat `make pr-fast`. The gate includes changed-lines coverage. Run `make check-new-code-coverage` separately when diagnosing coverage.

The fast PR gate and session-end hook default to `ENV_FILE=/dev/null` so simulated tests use the code defaults. Set `ENV_FILE` explicitly to choose another test configuration. For environment-dependent smoke tests, select the intended profile explicitly.

For a confirmed environment blocker in the GitHub session-end hook, follow its documented `HARD_GATE_ENV_BLOCKER=1` path. Record the failed command, blocker, and impact in the PR risks or limitations. Report a nonpassing gate as blocked.

## Completion Report

Include the commands and their results, changed-lines coverage from `make pr-fast`, and known risks or skipped checks with reasons. Use `N/A` for coverage when the gate is skipped. Use the [PR template](../.github/pull_request_template.md) for a PR description.

## Coverage Gate: Why "Tests Passed" Can Still Fail

`make pr-fast` enforces changed-lines coverage against diff (`origin/main` by default), not only raw test pass rate.

If gate fails after adding tests:

1. run `make check-new-code-coverage-diagnostics`,
2. verify test catalog/groups consistency:
   - `make test-catalog-check`
   - `make test-groups-check`
3. sync when needed:
   - `make test-catalog-sync`
   - `make test-groups-sync`

`check-file-coverage-floor` failures are blocking. Do not classify as "pre-existing" without explicit reproduction on clean `origin/main`.

Coverage-floor triage (required, minimal):

1. run full `make pr-fast` (no `grep/head`-only decision path),
2. confirm threshold in `config/coverage-file-floor.txt`,
3. reproduce on clean `origin/main`,
4. if `origin/main` passes, treat current PR diff as regression and fix it.

Anti-patterns:

1. `git stash && make ... | grep ... | head ...` as evidence,
2. "pre-existing issue" claim without clean-main reproduction.

## New-Test Registration Protocol (Mandatory)

When adding new tests for changed code, complete all items below in the same PR:

1. add test file under `tests/`,
2. register the test in `config/testing/test_catalog.json`,
3. for changed-code coverage use lanes:
   - `primary_lane: "new-code"`
   - `allowed_lanes: ["new-code", "ci-lite", "release"]`
4. run `make test-groups-sync`,
5. verify presence in `config/pytest-groups/sonar-new-code.txt`,
6. run `make check-new-code-coverage-diagnostics`.

Known pitfall (critical):

1. `make pr-fast` runs new-code selection with `NEW_CODE_EXCLUDE_SLOW_FASTLANE=1`.
2. Files matching slow patterns from `scripts/resolve_sonar_new_code_tests.py` may be excluded from coverage selection.
3. Current slow path patterns include `integration` and `benchmark`.
4. For tests that must participate in changed-code coverage, avoid slow-pattern tokens in the test path/name.

Required naming convention for new-code tests:

1. Use neutral names, e.g. `tests/test_coding_run_service.py`.
2. Avoid slow-pattern tokens in filename/path:
   - `benchmark`
   - `integration`
3. If a new test was already created with a blocked token, rename it in the same PR.

Minimal verification checklist (run in order):

```bash
make test-groups-sync
make test-groups-check
rg "tests/test_<new_name>\\.py" config/pytest-groups/sonar-new-code.txt
make check-new-code-coverage-diagnostics
make pr-fast
```

Interpretation rule:

1. If the test is missing in `sonar-new-code.txt`, do not continue to `make pr-fast`.
2. Fix catalog/lane/naming first, then rerun the checklist.

## CI Stack Awareness Rule

- Before adding/updating tests for CI-lite, verify which dependencies and tools are available in the CI-lite stack.
- Use `requirements-ci-lite.txt`, `config/pytest-groups/ci-lite.txt`, and `scripts/audit_lite_deps.py` as the source of truth.
- If a test needs an optional dependency that is not guaranteed in CI-lite, use `pytest.importorskip(...)` or move that test out of the lite lane.

## User-Facing Messages i18n Rule (Mandatory)

- Any user-facing message (UI label, button, toast, modal, validation error, API error shown in UI, empty-state text) must be implemented via translation keys, not hardcoded strings.
- For new or changed user-facing messages, add/update translations in all supported locales: `pl`, `en`, `de`.
- Keep one key namespace and parity across locale files (no missing keys in one language).
- Do not merge changes with mixed-language UI caused by fallback hardcoded text.

## Environment Variables (Reliable Loading)

If tests depend on `.env.dev`, parse it as data in the child process:

```bash
.venv/bin/python -m dotenv -f .env.dev run --no-override -- \
  .venv/bin/python -m pytest -q tests/test_example.py
```

Do not shell-source `.env` files or examples. Command-valued settings may contain
unquoted spaces; a shell can execute those values instead of loading data.

For preprod smoke checks, prefer project make targets (they set required env contract), e.g.:

```bash
make test-preprod-readonly-smoke
```

## Shell Safety for Gates (Mandatory)

To avoid false-green reports:

1. never chain `cd` and `make` using `&` (use `&&`),
2. never infer gate status from truncated log output only,
3. when using pipelines (`| tail`), enable `pipefail` and validate `PIPESTATUS[0]`.

Recommended pattern:

```bash
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
make pr-fast
```

Pattern with log tail (still safe):

```bash
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
make pr-fast 2>&1 | tail -n 200
test ${PIPESTATUS[0]} -eq 0
```

Important:

1. `... | tail ...` returns tail's status by default, not the original command status.
2. Always use `set -o pipefail` and check `PIPESTATUS[0]` when command output is piped.

## Optional Context Brief

If present, read `test-results/agent-context/preflight-brief.json` (or `preflight-brief.md`), then `brief.json`, to find test lanes and gate commands. Use `make agent-prep` to generate a preflight brief when that would help. The current repository takes precedence if an artifact is stale.

## Common Failure Modes

- Keep feature work and unrelated remediation in separate scopes.
- Keep generated artifacts in the project's designated ignored paths.
- When a gate fails, fix the root cause and rerun the smallest relevant test before repeating the gate.
- If the same gate fails twice with no change to the code or environment, report the confirmed blocker and the available evidence.
- Keep documentation updates focused on the action that prevents the problem from recurring.

## GitHub Coding Agent and Merge Owner

In GitHub Coding Agent sessions, finish a coherent slice before the first commit and prefer one to three focused commits. Use progress checkpoints based on changes and validation. If using subagents, keep to one invocation per phase. Report a blocker when two iterations yield no code or test progress. Run the applicable validation before handoff and include the exact commands and results. The merge owner verifies `make pr-fast` on the final merge candidate and merges only after the required checks pass.

## Documentation for OpenAI and Codex

Use the official OpenAI Docs MCP when available. If it is unavailable in the session, consult the official OpenAI documentation directly. Use the repository for Venom-specific behavior. Report any difference between the documentation and the implementation before changing behavior.

## Training data knowledge

Before analyzing G01–G04, read the private local
`docs_dev/PL/DANE_TRENINGOWE.md` when available and the canonical host's
`data/training/README.md`. Reuse the dated
`data/training/catalog/analyses/` findings when actual file hashes and schema still
match the recorded identities. A new model requires its own serialization, mask
and protocol checks, not a new full profile of unchanged source data. Audit only
the changed scope when inputs differ, and preserve frozen data and historical
proofs. Dataset preparation status is separate from training/deployment status.

## Remote training operations

For Vast training plus evaluation, follow [the startup/recovery checklist](PL/VAST_START_I_ODZYSKIWANIE.md).
Select VM capability before showing offers; refresh availability before creation.
Use the prepared RPC interpreter for project operations. Qualify writable and
read-only sandboxes on the selected host before GPU comparison. Preserve frozen
input identities and sealed attempt evidence. Verify local artifacts before an
operator-requested destroy and record the confirmed closed state. Existing
Venom/Rider local-stack instructions do not select a cloud training runtime.

## Manual provider test zero (VAST / OpenRouter)

Real provider test zero is operator-request-only for each run. Never run it as part of automated tests, PR/CI/Sonar gates, startup, deployment or post-change checks. Credentials, a configured budget or completion of work do not imply authorization. Automated code tests must use fake transports/provider doubles; they do not count as a live test zero. See [provider test-zero policy](PROVIDER_TEST_ZERO_POLICY.md) and [Polish policy](PL/PROVIDER_TEST_ZERO_POLICY.md).

## Quality and Security References

- [Testing policy](TESTING_POLICY.md) and [security policy](SECURITY_POLICY.md) define local checks, CI, SonarCloud, and dependency scanning.
- [Branch protection](../.github/BRANCH_PROTECTION.md) lists the required GitHub checks.
- [GitHub hooks](../.github/hooks/README.md), [agent profiles](../.github/agents/), [Copilot environment setup](../.github/workflows/copilot-setup-steps.yml), and the [task template](../.github/coding-agent-task-template.md) describe the GitHub agent workflow.
- See [access management](../.github/CODING_AGENT_ACCESS_MANAGEMENT.md) and [MCP policy](../.github/CODING_AGENT_MCP_POLICY.md) for those integrations.
- See the [backend architecture](BACKEND_ARCHITECTURE.md) and [repository map](TREE.md) when choosing the component to change.

## Documentation Placement

Use `docs/` for current features, configuration, operations, architecture, and measured results. Keep PR scopes, review records, project roadmaps, and implementation plans in the local `docs_dev/` directory.
