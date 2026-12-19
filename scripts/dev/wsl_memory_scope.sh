#!/usr/bin/env bash
# Keep the original PID and process group for stack ownership and rollback.
set -euo pipefail
role="${1:?expected api, web or test followed by a command}"
shift
case "$role" in
  api) limit=5G ;;
  web|test) limit=4G ;;
  *) echo "Invalid memory scope role: $role" >&2; exit 2 ;;
esac
if (($# == 0)); then echo 'Missing command' >&2; exit 2; fi

# Never move a worker out of a bounded test scope (including make pr-fast).
if [[ -z "${WSL_DISTRO_NAME:-}" ]] ||
   grep -Eq '/venom-(pr-fast|test)-[0-9]+\.scope(/|$)' /proc/self/cgroup; then
  exec "$@"
fi
if ! command -v systemd-run >/dev/null || ! systemctl --user show-environment >/dev/null 2>&1; then
  echo "[memory] WARNING: user systemd unavailable, running without a memory scope" >&2
  exec "$@"
fi
# Probe the same scope properties without ever retrying the actual command.
limits=(-p MemoryMax="$limit" -p MemorySwapMax=0 -p OOMPolicy=kill)
if ! systemd-run --user --scope --quiet --collect "${limits[@]}" -- /usr/bin/true >/dev/null; then
  echo "[memory] WARNING: scope properties unavailable, running without a memory scope" >&2
  exec "$@"
fi
unit="venom-$role-$$.scope"
echo "[memory] $unit: RAM=$limit swap=0" >&2
exec systemd-run --user --scope --quiet --collect --unit="$unit" \
  "${limits[@]}" -- "$@"
