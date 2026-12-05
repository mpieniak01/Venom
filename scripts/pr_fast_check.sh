#!/usr/bin/env bash
set -euo pipefail
export VENOM_CODE_QUALITY_GATE=1

# A surviving WSL VM can replay an old OOM after a distro restart.
# When systemd stops init.scope, WSL interrupts sessions even in user scopes.
if [[ -n "${WSL_DISTRO_NAME:-}" ]] && command -v systemctl >/dev/null 2>&1; then
  init_scope_status="$(systemctl show init.scope -p ActiveState -p SubState -p Result 2>/dev/null || true)"
  if grep -Eq '^ActiveState=(deactivating|failed)$' <<<"$init_scope_status"; then
    echo "ERROR: WSL init.scope is shutting down; quality gates cannot finish." >&2
    echo "$init_scope_status" >&2
    echo "Save work in all WSL distributions, run 'wsl --shutdown' from Windows, then reopen WSL and rerun make pr-fast." >&2
    exit 2
  fi
fi

# Keep test workers, compiler processes and their children inside one WSL budget.
if [[ -n "${WSL_DISTRO_NAME:-}" ]]; then
  if [[ -z "${VENOM_PR_FAST_SCOPE:-}" ]]; then
    lock="${XDG_RUNTIME_DIR:-/run/user/$UID}/venom-pr-fast.lock"
    exec 9>"$lock"
    if ! flock -n 9; then
      echo "ERROR: A local pr-fast gate is already running." >&2
      exit 2
    fi

    mkdir -p test-results/local-fast
    log="$(mktemp "$PWD/test-results/local-fast/pr-fast-XXXXXXXX.log")"
    scope="venom-pr-fast-$BASHPID.scope"
    cleanup_scope() {
      systemctl --user stop "$scope" >/dev/null 2>&1 || true
      systemctl --user reset-failed "$scope" >/dev/null 2>&1 || true
    }
    trap cleanup_scope EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
    trap 'exit 129' HUP

    printf 'pr-fast WSL: 4 GiB RAM, no swap, 2 CPUs, 15 min\nLog: %s\n' "$log" | tee "$log"
    if systemd-run --user --scope --quiet --unit="$scope" \
      -p MemoryMax=4G -p MemorySwapMax=0 -p OOMPolicy=kill \
      -p CPUQuota=200% -p RuntimeMaxSec=15min -p TimeoutStopSec=5s \
      -- env VENOM_PR_FAST_SCOPE="$scope" bash "$0" 2>&1 | tee -a "$log"; then
      exit 0
    else
      status=$?
    fi
    result="$(systemctl --user show "$scope" -p Result --value 2>/dev/null || true)"
    case "$result" in
      oom-kill)
        printf 'ERROR: pr-fast exceeded 4 GiB RAM. See %s\n' "$log" | tee -a "$log" >&2
        exit 137
        ;;
      timeout)
        printf 'ERROR: pr-fast exceeded 15 minutes. See %s\n' "$log" | tee -a "$log" >&2
        exit 124
        ;;
    esac
    exit "$status"
  fi

  group="$(awk -F: '$1 == "0" {print $3}' /proc/self/cgroup)"
  cgroup="/sys/fs/cgroup$group"
  if [[ "$group" != */"$VENOM_PR_FAST_SCOPE" ]] ||
    ! { read -r memory < "$cgroup/memory.max" &&
        read -r swap < "$cgroup/memory.swap.max" &&
        read -r oom_group < "$cgroup/memory.oom.group"; } ||
    [[ "$memory" != 4294967296 || "$swap" != 0 || "$oom_group" != 1 ]]; then
    echo "ERROR: pr-fast could not verify its WSL resource limits." >&2
    exit 2
  fi
  export NEW_CODE_PYTEST_WORKERS="${NEW_CODE_PYTEST_WORKERS:-2}"
  export PYTHONUNBUFFERED=1
fi

BASE_REF="${PR_BASE_REF:-origin/main}"
VENV="${VENV:-.venv}"
DIFF_BASE="$BASE_REF"
DIFF_BASE_REASON="explicit base ref"

backend_changed=0
frontend_changed=0
contract_changed=0

EMPTY_TREE_HASH="$(git hash-object -t tree /dev/null)"

refresh_base_ref_if_missing() {
  if git rev-parse --verify "$BASE_REF" >/dev/null 2>&1; then
    return 0
  fi

  # Keep the command deterministic for CI and agent runs where origin/main
  # may not be present in a shallow checkout.
  if [[ "$BASE_REF" == "origin/main" ]]; then
    echo "ℹ️ Base ref '$BASE_REF' missing; fetching origin/main..."
    git fetch --no-tags origin +refs/heads/main:refs/remotes/origin/main >/dev/null 2>&1 || true
  fi
}

resolve_head_fallback() {
  if git rev-parse --verify HEAD~1 >/dev/null 2>&1; then
    DIFF_BASE="HEAD~1"
    CHANGED_FILES="$(git diff --name-only HEAD~1..HEAD)"
  else
    echo "⚠️ No parent commit for HEAD. Falling back to root diff against empty tree."
    DIFF_BASE="${EMPTY_TREE_HASH}"
    CHANGED_FILES="$(git diff --name-only "${EMPTY_TREE_HASH}..HEAD")"
  fi
}

refresh_base_ref_if_missing

if git rev-parse --verify "$BASE_REF" >/dev/null 2>&1; then
  if MERGE_BASE="$(git merge-base HEAD "$BASE_REF" 2>/dev/null)"; then
    DIFF_BASE="$MERGE_BASE"
    DIFF_BASE_REASON="merge-base with ${BASE_REF}"
    CHANGED_FILES="$(git diff --name-only "${MERGE_BASE}...HEAD")"
  else
    echo "⚠️ Cannot resolve merge-base with '$BASE_REF' (shallow/grafted history)."
    DIFF_BASE_REASON="fallback because merge-base is unavailable"
    resolve_head_fallback
  fi
else
  echo "⚠️ Base ref '$BASE_REF' not found."
  DIFF_BASE_REASON="fallback because base ref is unavailable"
  resolve_head_fallback
fi

if [[ -z "${CHANGED_FILES}" ]]; then
  echo "ℹ️ No changes detected against base. Running minimal backend gate."
  backend_changed=1
fi

while IFS= read -r file; do
  [[ -z "$file" ]] && continue

  case "$file" in
    venom_core/*|scripts/*|openapi/*|web-next/lib/generated/api-types.d.ts|web-next/package*.json|requirements*|Makefile|make/*.mk|.github/workflows/ci.yml)
      contract_changed=1
      ;;
  esac

  case "$file" in
    web-next/*|web-studio/*|modules/*)
      frontend_changed=1
      ;;
    *)
      ;;
  esac

  case "$file" in
    venom_core/*|tests/*|scripts/*|config/architecture/*|config/dependency-profiles.json|config/pytest-groups/*|config/testing/*|modules/*|Makefile|make/*.mk|pytest.ini|sonar-project.properties|requirements*.txt|requirements/locks/*)
      backend_changed=1
      ;;
    *)
      ;;
  esac
done <<< "$CHANGED_FILES"

echo "🔎 PR fast check scope:"
echo "  - backend_changed=${backend_changed}"
echo "  - contract_changed=${contract_changed}"
echo "  - frontend_changed=${frontend_changed}"
echo "  - base_ref=${BASE_REF}"
echo "  - diff_base=${DIFF_BASE}"
echo "  - diff_base_reason=${DIFF_BASE_REASON}"

PYTHON_BIN="python3"
if [[ -x "${VENV}/bin/python" ]]; then
  PYTHON_BIN="${VENV}/bin/python"
  # Subprocesses that call python by name must use the same test environment.
  export PATH="$(cd -- "${VENV}/bin" && pwd):$PATH"
fi

if [[ "$contract_changed" -eq 1 ]]; then
  echo "▶ OpenAPI contract: core/types drift + Studio parity"
  make openapi-check
fi

if [[ "$backend_changed" -eq 1 ]]; then
  echo "▶ Backend fast lane: compile + architecture/lane guards + ci-lite audit + changed-lines coverage gate"
  "${PYTHON_BIN}" -m compileall -q venom_core scripts tests
  make architecture-drift-check
  "${PYTHON_BIN}" -m pytest -q tests/test_api_routes_import_guard.py
  make optional-modules-contracts-check
  make test-lane-contracts-check
  make test-catalog-check
  make test-groups-check
  make audit-ci-lite
  make check-new-code-coverage \
    NEW_CODE_INCLUDE_BASELINE=1 \
    NEW_CODE_BASELINE_GROUP=config/pytest-groups/ci-lite.txt \
    NEW_CODE_TEST_GROUP=config/pytest-groups/sonar-new-code.txt \
    NEW_CODE_COV_TARGET=venom_core \
    NEW_CODE_COVERAGE_MIN=0 \
    NEW_CODE_DIFF_BASE="${DIFF_BASE}"
fi

if [[ "$frontend_changed" -eq 1 ]]; then
  echo "▶ Frontend fast lane: lint + ci-lite unit tests"
  npm --prefix web-next run lint
  npm --prefix web-next run test:unit:ci-lite
  if [[ -f web-studio/package.json ]]; then
    npm --prefix web-studio run prepare
    npm --prefix web-studio run lint
    npm --prefix web-studio run typecheck
    npm --prefix web-studio run test:unit
  fi
fi

if [[ "$backend_changed" -eq 0 ]] && [[ "$frontend_changed" -eq 0 ]] && [[ "$contract_changed" -eq 0 ]]; then
  echo "ℹ️ Only docs/meta changes detected. No test lane required."
fi

echo "✅ PR fast check passed."
