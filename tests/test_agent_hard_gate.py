from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[1] / "scripts" / "agent_hard_gate.sh"

pytestmark = pytest.mark.skipif(
    os.name == "nt" or not shutil.which("bash") or not shutil.which("git"),
    reason="The session hook needs Git and Bash in a POSIX environment.",
)


@dataclass
class HookRepo:
    path: Path
    env: dict[str, str]

    def git(self, *args: str) -> None:
        subprocess.run(
            ["git", *args],
            cwd=self.path,
            env=self.env,
            check=True,
            capture_output=True,
        )

    def write(self, name: str) -> None:
        file = self.path / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("test change\n", encoding="utf-8")

    def commit(self, name: str) -> None:
        self.git("add", "--", name)
        self.git("commit", "-qm", "test change")

    def run(self, **overrides: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["bash", str(HOOK)],
            cwd=self.path,
            env={**self.env, **overrides},
            input='{"reason":"complete"}\n',
            text=True,
            capture_output=True,
            check=False,
            timeout=15,
        )


@pytest.fixture
def repo(tmp_path: Path) -> HookRepo:
    root = tmp_path / "repo"
    root.mkdir()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in ("make", "npm"):
        stub = bin_dir / name
        stub.write_text(
            "#!/bin/sh\n"
            'printf "RUN %s %s\\n" "${0##*/}" "$*"\n'
            'if [ "$1" = pr-fast ]; then exit "${TEST_PR_FAST_STATUS:-0}"; fi\n',
            encoding="utf-8",
        )
        stub.chmod(0o700)
    env = {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_SYSTEM": os.devnull,
        "GIT_AUTHOR_NAME": "Hook Test",
        "GIT_AUTHOR_EMAIL": "hook-test@example.invalid",
        "GIT_COMMITTER_NAME": "Hook Test",
        "GIT_COMMITTER_EMAIL": "hook-test@example.invalid",
        "HARD_GATE_ENV_BLOCKER": "0",
        "PR_BASE_REF": "origin/main",
    }
    env.pop("ENV_FILE", None)
    checkout = HookRepo(root, env)
    checkout.git("init", "-q")
    checkout.write("venom_core/base.py")
    checkout.commit("venom_core/base.py")
    checkout.git("update-ref", "refs/remotes/origin/main", "HEAD")
    return checkout


def test_clean_checkout_skips_gate(repo: HookRepo) -> None:
    result = repo.run()
    assert result.returncode == 0
    assert "skipped: no changes" in result.stderr
    assert "RUN " not in result.stdout


@pytest.mark.parametrize("state", ["untracked", "staged", "committed"])
def test_markdown_changes_skip_gate(repo: HookRepo, state: str) -> None:
    name = "docs/first\nsecond.md"
    repo.write(name)
    if state == "staged":
        repo.git("add", "--", name)
    if state == "committed":
        repo.commit(name)

    result = repo.run()
    assert result.returncode == 0
    assert "skipped: markdown-only" in result.stderr
    assert "RUN " not in result.stdout


def test_committed_code_and_pending_docs_run_gate(repo: HookRepo) -> None:
    repo.write("venom_core/change.py")
    repo.commit("venom_core/change.py")
    repo.write("docs/guide.md")
    repo.write("web-next/change.ts")
    repo.git("add", "--", "web-next/change.ts")

    result = repo.run()
    assert result.returncode == 0
    assert "RUN npm --prefix web-next ci" in result.stdout
    assert "RUN make test-catalog-check" in result.stdout
    assert "RUN make pr-fast ENV_FILE=/dev/null" in result.stdout


def test_rename_from_code_to_markdown_runs_gate(repo: HookRepo) -> None:
    repo.git("mv", "venom_core/base.py", "example.md")
    repo.commit("example.md")

    result = repo.run()
    assert result.returncode == 0
    assert "RUN make test-catalog-check" in result.stdout
    assert "RUN make pr-fast" in result.stdout


def test_unknown_base_runs_gate_even_for_pending_markdown(repo: HookRepo) -> None:
    repo.write("docs/guide.md")

    result = repo.run(PR_BASE_REF="unknown")
    assert result.returncode == 0
    assert "could not resolve base unknown" in result.stderr
    assert "RUN make pr-fast" in result.stdout


def test_gate_uses_explicit_base_and_propagates_failures(repo: HookRepo) -> None:
    repo.write("example.py")
    repo.commit("example.py")
    repo.git("branch", "docs-base")
    repo.write("docs/guide.md")

    docs_result = repo.run(PR_BASE_REF="docs-base")
    assert docs_result.returncode == 0
    assert "skipped: markdown-only" in docs_result.stderr

    code_result = repo.run(TEST_PR_FAST_STATUS="1", ENV_FILE="test-profile.env")
    assert code_result.returncode == 2
    assert "RUN make pr-fast ENV_FILE=test-profile.env" in code_result.stdout
