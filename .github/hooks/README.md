# Coding Agent Hooks

This directory contains optional GitHub Coding Agent hooks.

- Config: `.github/hooks/hard-gate.json`
- Config: `.github/hooks/repo-truth-policy.json`
- Commands:
  - `scripts/agent_hard_gate.sh`
  - `scripts/agent_pr_summary_hint.sh`
  - `scripts/agent_repo_truth_policy_gate.sh`

## Purpose

1. Enforce hard quality gates at session end.
2. Remind the agent to include the PR validation report format.
3. Enforce repo-truth and decision-evidence gates for agent workflows.

## Notes

- Hooks are an additional enforcement layer.
- The session-end quality hook checks branch commits from the merge base with `PR_BASE_REF` (default `origin/main`), staged and unstaged changes, and untracked files that Git does not ignore.
- It skips the quality gate when that full scope is empty or limited to Markdown. It runs the gate if the merge base is unavailable.
- It runs `make pr-fast ENV_FILE=/dev/null` by default. Set `ENV_FILE` in the hook process environment to select an alternate test configuration.
- Primary enforcement still comes from repository instructions and required CI checks.
- Access/MCP governance:
  - `.github/CODING_AGENT_ACCESS_MANAGEMENT.md`
  - `.github/CODING_AGENT_MCP_POLICY.md`
