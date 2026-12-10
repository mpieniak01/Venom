"""Testy jednostkowe dla FileSkill."""

import json
import tempfile
from pathlib import Path

import pytest

from venom_core.core.permission_guard import permission_guard
from venom_core.execution.operator_file_write import OperatorFileWrites
from venom_core.execution.skills.file_skill import FileSkill
from venom_core.services.audit_stream import get_audit_stream


@pytest.fixture
def temp_workspace():
    """Fixture dla tymczasowego workspace."""
    with tempfile.TemporaryDirectory() as tmpdir:
        yield tmpdir


@pytest.fixture(autouse=True)
def _allow_file_writes_for_tests():
    previous_level = permission_guard.get_current_level()
    permission_guard.set_level(30)
    try:
        yield
    finally:
        permission_guard.set_level(previous_level)


def _parse_report(raw: str) -> dict:
    return json.loads(raw)


def test_file_skill_initialization(temp_workspace):
    """Test inicjalizacji FileSkill."""
    skill = FileSkill(workspace_root=temp_workspace)
    assert skill.workspace_root == Path(temp_workspace).resolve()
    assert skill.workspace_root.exists()


@pytest.mark.asyncio
async def test_write_file_success(temp_workspace):
    """Test zapisu pliku."""
    skill = FileSkill(workspace_root=temp_workspace)
    content = "print('Hello World')"
    result = await skill.write_file("test.py", content)

    assert "pomyślnie zapisany" in result
    assert (Path(temp_workspace) / "test.py").exists()
    assert (Path(temp_workspace) / "test.py").read_text() == content


@pytest.mark.asyncio
async def test_write_file_with_subdirectory(temp_workspace):
    """Test zapisu pliku w podkatalogu."""
    skill = FileSkill(workspace_root=temp_workspace)
    content = "test content"
    result = await skill.write_file("subdir/nested/file.txt", content)

    assert "pomyślnie zapisany" in result
    file_path = Path(temp_workspace) / "subdir" / "nested" / "file.txt"
    assert file_path.exists()
    assert file_path.read_text() == content


@pytest.mark.asyncio
async def test_read_file_success(temp_workspace):
    """Test odczytu pliku."""
    skill = FileSkill(workspace_root=temp_workspace)
    content = "test content"

    # Najpierw zapisz plik
    await skill.write_file("test.txt", content)

    # Następnie odczytaj
    read_content = await skill.read_file("test.txt")
    assert read_content == content


@pytest.mark.asyncio
async def test_read_file_not_found(temp_workspace):
    """Test odczytu nieistniejącego pliku."""
    skill = FileSkill(workspace_root=temp_workspace)

    # Expect error string, not exception
    result = await skill.read_file("nonexistent.txt")
    assert "Wystąpił błąd" in result
    assert "nie istnieje" in result


def test_list_files_empty_directory(temp_workspace):
    """Test listowania pustego katalogu."""
    skill = FileSkill(workspace_root=temp_workspace)
    result = skill.list_files(".")

    assert "jest pusty" in result


@pytest.mark.asyncio
async def test_list_files_with_content(temp_workspace):
    """Test listowania katalogu z plikami."""
    skill = FileSkill(workspace_root=temp_workspace)

    # Utwórz kilka plików
    await skill.write_file("file1.txt", "content1")
    await skill.write_file("file2.py", "content2")
    await skill.write_file("subdir/file3.txt", "content3")

    result = skill.list_files(".")

    assert "file1.txt" in result
    assert "file2.py" in result
    assert "subdir" in result


@pytest.mark.asyncio
async def test_file_exists_true(temp_workspace):
    """Test sprawdzenia istnienia pliku - plik istnieje."""
    skill = FileSkill(workspace_root=temp_workspace)
    await skill.write_file("exists.txt", "content")

    result = skill.file_exists("exists.txt")
    assert result == "True"


def test_file_exists_false(temp_workspace):
    """Test sprawdzenia istnienia pliku - plik nie istnieje."""
    skill = FileSkill(workspace_root=temp_workspace)

    result = skill.file_exists("nonexistent.txt")
    assert result == "False"


@pytest.mark.asyncio
async def test_path_traversal_attack_parent(temp_workspace):
    """Test ochrony przed path traversal z ../"""
    skill = FileSkill(workspace_root=temp_workspace)

    # Expect error string
    result = await skill.write_file("../../etc/passwd", "malicious content")
    assert "Odmowa dostępu" in result or "Wystąpił błąd" in result


@pytest.mark.asyncio
async def test_path_traversal_attack_absolute(temp_workspace):
    """Test ochrony przed path traversal z absolutną ścieżką."""
    skill = FileSkill(workspace_root=temp_workspace)

    # Expect error string
    result = await skill.write_file("/etc/passwd", "malicious content")
    assert "Odmowa dostępu" in result or "Wystąpił błąd" in result


@pytest.mark.asyncio
async def test_path_traversal_attack_read(temp_workspace):
    """Test ochrony przed path traversal przy odczycie."""
    skill = FileSkill(workspace_root=temp_workspace)

    # Expect error string
    result = await skill.read_file("../../../etc/passwd")
    assert "Odmowa dostępu" in result or "Wystąpił błąd" in result


def test_path_traversal_attack_list(temp_workspace):
    """Test ochrony przed path traversal przy listowaniu."""
    skill = FileSkill(workspace_root=temp_workspace)

    # Expect error string
    result = skill.list_files("../../")
    assert "Odmowa dostępu" in result or "Wystąpił błąd" in result


def test_path_traversal_attack_exists(temp_workspace):
    """Test ochrony przed path traversal przy sprawdzaniu istnienia."""
    skill = FileSkill(workspace_root=temp_workspace)

    # Expect error string
    result = skill.file_exists("../../../etc/passwd")
    assert result.startswith("⛔ Odmowa dostępu")


def test_list_files_recursive_and_helper_branches(temp_workspace):
    skill = FileSkill(workspace_root=temp_workspace)
    root = Path(temp_workspace)
    (root / "a").mkdir()
    (root / "a" / "nested").mkdir()
    (root / "a" / "f.txt").write_text("ok")

    output = skill.list_files("a", recursive=True, max_depth=1)
    assert "rekurencyjnie" in output
    assert "[plik]" in output

    depth = skill._get_relative_depth(str(root / "a" / "nested"), root / "a")
    assert depth == 1
    assert skill._get_relative_depth("/outside/root", root / "a") == 0

    items: list[str] = []
    skill._append_recursive_dirs(
        items, ["nested"], str(root / "a"), depth=0, max_depth=1
    )
    assert any("nested/" in item for item in items)

    skipped = skill._append_recursive_files(items, ["missing.txt"], str(root / "a"), "")
    assert skipped == 1


@pytest.mark.parametrize("recursive", [False, True])
def test_list_files_reports_symlinks_without_target_metadata(tmp_path, recursive):
    """Report links without reading targets in either listing mode."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    target = outside / "private.txt"
    target.write_bytes(b"x" * 173)
    visible = workspace / "visible.txt"
    visible.write_bytes(b"local")
    try:
        (workspace / "file-link").symlink_to(target)
        (workspace / "dir-link").symlink_to(outside, target_is_directory=True)
        (workspace / "broken-link").symlink_to(outside / "missing.txt")
        (workspace / "local-link").symlink_to(visible)
    except (OSError, NotImplementedError):
        pytest.skip("Symlinks are unavailable in this environment")

    result = FileSkill(str(workspace)).list_files(".", recursive=recursive)

    assert "[plik] visible.txt (5 bajtów)" in result
    link_lines = {
        line.strip() for line in result.splitlines() if "[dowiązanie]" in line
    }
    assert link_lines == {
        "[dowiązanie] file-link",
        "[dowiązanie] dir-link",
        "[dowiązanie] broken-link",
        "[dowiązanie] local-link",
    }
    assert "173 bajtów" not in result
    assert "private.txt" not in result


def test_list_files_recursive_does_not_follow_directory_replaced_by_symlink(
    tmp_path, monkeypatch
):
    """Keep a replaced directory from exposing the target of a newly created link."""
    workspace = tmp_path / "workspace"
    child = workspace / "child"
    child.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "private.txt").write_text("outside")
    skill = FileSkill(str(workspace))
    append_dirs = skill._append_recursive_dirs

    def replace_after_listing(items, dirs, root, depth, max_depth):
        """Replace the child between discovery and recursive traversal."""
        append_dirs(items, dirs, root, depth, max_depth)
        if Path(root) == workspace:
            child.rmdir()
            try:
                child.symlink_to(outside, target_is_directory=True)
            except (OSError, NotImplementedError):
                pytest.skip("Symlinks are unavailable in this environment")

    monkeypatch.setattr(skill, "_append_recursive_dirs", replace_after_listing)

    result = skill.list_files(".", recursive=True)

    assert child.is_symlink()
    assert "private.txt" not in result


@pytest.mark.asyncio
async def test_overwrite_file(temp_workspace):
    """Test nadpisania istniejącego pliku."""
    skill = FileSkill(workspace_root=temp_workspace)

    # Zapisz plik
    await skill.write_file("test.txt", "original content")
    assert (Path(temp_workspace) / "test.txt").read_text() == "original content"

    # Nadpisz
    await skill.write_file("test.txt", "new content")
    assert (Path(temp_workspace) / "test.txt").read_text() == "new content"


@pytest.mark.asyncio
async def test_read_directory_as_file(temp_workspace):
    """Test próby odczytu katalogu jako pliku."""
    skill = FileSkill(workspace_root=temp_workspace)

    # Utwórz podkatalog
    (Path(temp_workspace) / "subdir").mkdir()

    # Expect error string
    result = await skill.read_file("subdir")
    assert "Wystąpił błąd" in result
    assert "nie jest plikiem" in result


@pytest.mark.asyncio
async def test_empty_path_validation(temp_workspace):
    """Test walidacji pustych ścieżek."""
    skill = FileSkill(workspace_root=temp_workspace)

    # Test pustego stringa
    # Expect error string
    result = await skill.write_file("", "content")
    assert "Wystąpił błąd" in result
    assert "nie może być pusta" in result

    # Test stringa ze spacjami
    result = await skill.write_file("   ", "content")
    assert "Wystąpił błąd" in result
    assert "nie może być pusta" in result


@pytest.mark.asyncio
async def test_symlink_security(temp_workspace):
    """Test ochrony przed symlinkami wskazującymi poza workspace."""
    import os

    skill = FileSkill(workspace_root=temp_workspace)

    # Utwórz symlink wskazujący poza workspace
    symlink_path = Path(temp_workspace) / "evil_link"
    try:
        os.symlink("/etc", str(symlink_path))

        # Próba zapisu przez symlink powinna być zablokowana
        # Expect error string
        result = await skill.write_file("evil_link/passwd", "malicious")

        assert "Odmowa dostępu" in result or "Wystąpił błąd" in result

    except OSError:
        # Jeśli nie można utworzyć symlinku (np. brak uprawnień), pomiń test
        pytest.skip("Nie można utworzyć symlinku w tym środowisku")


@pytest.mark.asyncio
async def test_rename_path_success(temp_workspace):
    skill = FileSkill(workspace_root=temp_workspace)
    await skill.write_file("old.txt", "data")

    raw = skill.rename_path("old.txt", "new.txt")
    report = _parse_report(raw)

    assert report["operation"] == "rename_path"
    assert report["status"] == "success"
    assert report["changed"] is True
    assert report["source_path"] == "old.txt"
    assert report["target_path"] == "new.txt"
    assert (Path(temp_workspace) / "new.txt").read_text() == "data"
    assert not (Path(temp_workspace) / "old.txt").exists()


@pytest.mark.asyncio
async def test_move_path_overwrite_policy_overwrite(temp_workspace):
    skill = FileSkill(workspace_root=temp_workspace)
    await skill.write_file("src.txt", "new-content")
    await skill.write_file("dst.txt", "old-content")

    raw = skill.move_path("src.txt", "dst.txt", overwrite_policy="overwrite")
    report = _parse_report(raw)

    assert report["status"] == "success"
    assert report["details"]["overwrite_policy"] == "overwrite"
    assert (Path(temp_workspace) / "dst.txt").read_text() == "new-content"
    assert not (Path(temp_workspace) / "src.txt").exists()


@pytest.mark.asyncio
async def test_move_path_dry_run_is_non_mutating(temp_workspace):
    skill = FileSkill(workspace_root=temp_workspace)
    await skill.write_file("from.txt", "payload")

    raw = skill.move_path("from.txt", "to.txt", dry_run=True)
    report = _parse_report(raw)

    assert report["status"] == "dry_run"
    assert report["changed"] is False
    assert report["details"]["would_change"] is True
    assert (Path(temp_workspace) / "from.txt").exists()
    assert not (Path(temp_workspace) / "to.txt").exists()


@pytest.mark.asyncio
async def test_copy_path_skip_when_target_exists(temp_workspace):
    skill = FileSkill(workspace_root=temp_workspace)
    await skill.write_file("a.txt", "A")
    await skill.write_file("b.txt", "B")

    raw = skill.copy_path("a.txt", "b.txt", overwrite_policy="skip")
    report = _parse_report(raw)

    assert report["status"] == "skipped"
    assert report["changed"] is False
    assert (Path(temp_workspace) / "b.txt").read_text() == "B"


@pytest.mark.asyncio
async def test_copy_path_directory_requires_recursive(temp_workspace):
    skill = FileSkill(workspace_root=temp_workspace)
    await skill.write_file("dir/nested.txt", "X")

    result = skill.copy_path("dir", "dir-copy")
    assert "Wystąpił błąd" in result
    assert "recursive=True" in result


@pytest.mark.asyncio
async def test_delete_path_directory_recursive_success(temp_workspace):
    skill = FileSkill(workspace_root=temp_workspace)
    await skill.write_file("dir/inner.txt", "X")

    raw = skill.delete_path("dir", recursive=True)
    report = _parse_report(raw)

    assert report["status"] == "success"
    assert report["changed"] is True
    assert report["details"]["recursive"] is True
    assert not (Path(temp_workspace) / "dir").exists()


def test_delete_path_workspace_root_is_blocked(temp_workspace):
    skill = FileSkill(workspace_root=temp_workspace)
    result = skill.delete_path(".", recursive=True)

    assert "Wystąpił błąd" in result
    assert "root workspace" in result


@pytest.mark.asyncio
async def test_batch_file_operations_continue_on_error(temp_workspace):
    skill = FileSkill(workspace_root=temp_workspace)
    await skill.write_file("a.txt", "A")

    operations = [
        {"action": "rename", "source_path": "a.txt", "target_path": "b.txt"},
        {"action": "copy", "source_path": "missing.txt", "target_path": "c.txt"},
        {"action": "delete", "file_path": "b.txt"},
    ]

    raw = skill.batch_file_operations(
        json.dumps(operations), continue_on_error=True, dry_run=False
    )
    report = _parse_report(raw)

    assert report["operation"] == "batch_file_operations"
    assert report["operations_total"] == 3
    assert report["operations_executed"] == 3
    assert report["operations_failed"] == 1
    assert report["operations_succeeded"] == 2
    assert report["results"][1]["status"] == "failed"
    assert not (Path(temp_workspace) / "a.txt").exists()
    assert not (Path(temp_workspace) / "b.txt").exists()


@pytest.mark.asyncio
async def test_batch_file_operations_stop_on_first_error(temp_workspace):
    skill = FileSkill(workspace_root=temp_workspace)
    await skill.write_file("ok.txt", "ok")

    operations = [
        {"action": "delete", "file_path": "missing.txt"},
        {"action": "rename", "source_path": "ok.txt", "target_path": "moved.txt"},
    ]

    raw = skill.batch_file_operations(json.dumps(operations))
    report = _parse_report(raw)

    assert report["operations_total"] == 2
    assert report["operations_executed"] == 1
    assert report["operations_failed"] == 1
    assert (Path(temp_workspace) / "ok.txt").exists()
    assert not (Path(temp_workspace) / "moved.txt").exists()


@pytest.mark.asyncio
async def test_batch_file_operations_blocks_path_traversal(temp_workspace):
    skill = FileSkill(workspace_root=temp_workspace)
    operations = [
        {"action": "delete", "file_path": "../../etc/passwd"},
    ]

    raw = skill.batch_file_operations(json.dumps(operations), continue_on_error=True)
    report = _parse_report(raw)

    assert report["operations_failed"] == 1
    assert report["results"][0]["status"] == "failed"
    assert "poza workspace" in report["results"][0]["message"].lower()


@pytest.mark.asyncio
async def test_batch_delete_requires_file_path_or_path(temp_workspace):
    skill = FileSkill(workspace_root=temp_workspace)
    await skill.write_file("to-delete.txt", "x")
    operations = [
        {"action": "delete", "source_path": "to-delete.txt"},
    ]

    raw = skill.batch_file_operations(json.dumps(operations), continue_on_error=True)
    report = _parse_report(raw)

    assert report["operations_failed"] == 1
    assert report["results"][0]["status"] == "failed"
    assert "wymaga file_path/path" in report["results"][0]["message"]
    assert (Path(temp_workspace) / "to-delete.txt").exists()


@pytest.mark.asyncio
async def test_batch_delete_accepts_path_alias(temp_workspace):
    skill = FileSkill(workspace_root=temp_workspace)
    await skill.write_file("to-delete.txt", "x")
    operations = [
        {"action": "delete", "path": "to-delete.txt"},
    ]

    raw = skill.batch_file_operations(json.dumps(operations), continue_on_error=True)
    report = _parse_report(raw)

    assert report["operations_failed"] == 0
    assert report["results"][0]["status"] == "success"
    assert not (Path(temp_workspace) / "to-delete.txt").exists()


@pytest.mark.asyncio
async def test_dry_run_report_is_deterministic(temp_workspace):
    skill = FileSkill(workspace_root=temp_workspace)
    await skill.write_file("input.txt", "payload")

    first = skill.copy_path("input.txt", "output.txt", dry_run=True)
    second = skill.copy_path("input.txt", "output.txt", dry_run=True)

    assert first == second


@pytest.mark.asyncio
async def test_rename_path_same_source_and_target_is_skipped(temp_workspace):
    skill = FileSkill(workspace_root=temp_workspace)
    await skill.write_file("same.txt", "x")

    raw = skill.rename_path("same.txt", "same.txt")
    report = _parse_report(raw)

    assert report["status"] == "skipped"
    assert report["changed"] is False
    assert "takie same" in report["message"]


@pytest.mark.asyncio
async def test_rename_path_missing_source_returns_error(temp_workspace):
    skill = FileSkill(workspace_root=temp_workspace)
    result = skill.rename_path("missing.txt", "new.txt")

    assert "Wystąpił błąd" in result
    assert "Źródło nie istnieje" in result


@pytest.mark.asyncio
async def test_rename_path_forbid_when_target_exists(temp_workspace):
    skill = FileSkill(workspace_root=temp_workspace)
    await skill.write_file("src.txt", "src")
    await skill.write_file("dst.txt", "dst")

    result = skill.rename_path("src.txt", "dst.txt", overwrite_policy="forbid")
    assert "Wystąpił błąd" in result
    assert "Cel już istnieje" in result


@pytest.mark.asyncio
async def test_rename_path_skip_when_target_exists(temp_workspace):
    skill = FileSkill(workspace_root=temp_workspace)
    await skill.write_file("src.txt", "src")
    await skill.write_file("dst.txt", "dst")

    raw = skill.rename_path("src.txt", "dst.txt", overwrite_policy="skip")
    report = _parse_report(raw)
    assert report["status"] == "skipped"
    assert report["changed"] is False
    assert (Path(temp_workspace) / "src.txt").exists()
    assert (Path(temp_workspace) / "dst.txt").read_text() == "dst"


@pytest.mark.asyncio
async def test_copy_path_forbid_when_target_exists(temp_workspace):
    skill = FileSkill(workspace_root=temp_workspace)
    await skill.write_file("src.txt", "src")
    await skill.write_file("dst.txt", "dst")

    result = skill.copy_path("src.txt", "dst.txt", overwrite_policy="forbid")
    assert "Wystąpił błąd" in result
    assert "Cel już istnieje" in result


@pytest.mark.asyncio
async def test_copy_path_directory_overwrite_existing_directory(temp_workspace):
    skill = FileSkill(workspace_root=temp_workspace)
    await skill.write_file("source_dir/new.txt", "new")
    await skill.write_file("target_dir/old.txt", "old")

    raw = skill.copy_path(
        "source_dir", "target_dir", recursive=True, overwrite_policy="overwrite"
    )
    report = _parse_report(raw)

    assert report["status"] == "success"
    assert not (Path(temp_workspace) / "target_dir" / "old.txt").exists()
    assert (Path(temp_workspace) / "target_dir" / "new.txt").read_text() == "new"


@pytest.mark.asyncio
async def test_delete_path_directory_requires_recursive(temp_workspace):
    skill = FileSkill(workspace_root=temp_workspace)
    await skill.write_file("dir/file.txt", "x")

    result = skill.delete_path("dir")
    assert "Wystąpił błąd" in result
    assert "recursive=True" in result


@pytest.mark.asyncio
async def test_delete_path_dry_run_does_not_mutate(temp_workspace):
    skill = FileSkill(workspace_root=temp_workspace)
    await skill.write_file("dir/file.txt", "x")

    raw = skill.delete_path("dir", dry_run=True, recursive=True)
    report = _parse_report(raw)
    assert report["status"] == "dry_run"
    assert report["changed"] is False
    assert report["details"]["rollback_supported"] is False
    assert (Path(temp_workspace) / "dir").exists()


def test_batch_file_operations_rejects_unknown_action(temp_workspace):
    skill = FileSkill(workspace_root=temp_workspace)
    operations = [{"action": "compress", "file_path": "a.txt"}]

    raw = skill.batch_file_operations(json.dumps(operations), continue_on_error=True)
    report = _parse_report(raw)
    assert report["operations_failed"] == 1
    assert "Nieobsługiwana akcja batch" in report["results"][0]["message"]


def test_batch_file_operations_sets_audit_status_and_context(temp_workspace):
    skill = FileSkill(workspace_root=temp_workspace)
    audit_stream = get_audit_stream()
    audit_stream.clear()
    operations = [{"action": "delete", "file_path": "missing.txt"}]

    raw = skill.batch_file_operations(json.dumps(operations), continue_on_error=True)
    report = _parse_report(raw)
    assert report["status"] == "failed"
    assert report["context"] == "batch:1"

    entries = audit_stream.get_entries(action="file.batch_file_operations", limit=1)
    assert entries
    assert entries[0].status == "failed"
    assert entries[0].context == "batch:1"


def test_batch_file_operations_audit_publish_is_best_effort(
    temp_workspace, monkeypatch
):
    skill = FileSkill(workspace_root=temp_workspace)

    class _BrokenAuditStream:
        def publish(self, **kwargs):
            raise RuntimeError("audit unavailable")

    monkeypatch.setattr(
        "venom_core.execution.skills.file_skill.get_audit_stream",
        lambda: _BrokenAuditStream(),
    )

    operations = [{"action": "delete", "file_path": "missing.txt"}]
    raw = skill.batch_file_operations(json.dumps(operations), continue_on_error=True)
    report = _parse_report(raw)
    assert report["operation"] == "batch_file_operations"
    assert report["operations_total"] == 1


def test_batch_file_operations_requires_list_payload(temp_workspace):
    skill = FileSkill(workspace_root=temp_workspace)
    result = skill.batch_file_operations('{"action":"delete","file_path":"x.txt"}')

    assert "Wystąpił błąd" in result
    assert "listę operacji JSON" in result


def test_batch_file_operations_requires_non_empty_list(temp_workspace):
    skill = FileSkill(workspace_root=temp_workspace)
    result = skill.batch_file_operations("[]")

    assert "Wystąpił błąd" in result
    assert "nie może być pusta" in result


def test_batch_file_operations_requires_object_items(temp_workspace):
    skill = FileSkill(workspace_root=temp_workspace)
    result = skill.batch_file_operations(json.dumps(["bad-item"]))

    assert "Wystąpił błąd" in result
    assert "nie jest obiektem" in result


def test_batch_copy_requires_source_and_target(temp_workspace):
    skill = FileSkill(workspace_root=temp_workspace)
    operations = [{"action": "copy", "source_path": "a.txt"}]

    raw = skill.batch_file_operations(json.dumps(operations), continue_on_error=True)
    report = _parse_report(raw)
    assert report["operations_failed"] == 1
    assert (
        "wymaga source_path/source i target_path/target"
        in report["results"][0]["message"]
    )


def test_batch_rejects_non_string_overwrite_policy(temp_workspace):
    skill = FileSkill(workspace_root=temp_workspace)
    operations = [{"action": "delete", "file_path": "a.txt", "overwrite_policy": 123}]

    raw = skill.batch_file_operations(json.dumps(operations), continue_on_error=True)
    report = _parse_report(raw)
    assert report["operations_failed"] == 1
    assert "overwrite_policy musi być stringiem" in report["results"][0]["message"]


@pytest.mark.asyncio
async def test_batch_accepts_string_flags_for_bool_fields(temp_workspace):
    skill = FileSkill(workspace_root=temp_workspace)
    await skill.write_file("a.txt", "x")
    operations = [{"action": "delete", "file_path": "a.txt", "dry_run": "true"}]

    raw = skill.batch_file_operations(json.dumps(operations), continue_on_error=True)
    report = _parse_report(raw)
    assert report["operations_failed"] == 0
    assert report["results"][0]["status"] == "dry_run"
    assert report["results"][0]["dry_run"] is True
    assert (Path(temp_workspace) / "a.txt").exists()


@pytest.mark.asyncio
async def test_list_files_returns_error_for_file_path(temp_workspace):
    skill = FileSkill(workspace_root=temp_workspace)
    await skill.write_file("single.txt", "x")

    result = skill.list_files("single.txt")
    assert "nie jest katalogiem" in result


def test_operator_write_requires_matching_single_use_approval(tmp_path, monkeypatch):
    """A valid approval writes once and emits a durable-log receipt without file content."""
    from types import SimpleNamespace

    from venom_core.execution import operator_file_write

    audit_records = []
    monkeypatch.setattr(
        operator_file_write,
        "logger",
        SimpleNamespace(
            info=lambda _, payload: audit_records.append(json.loads(payload))
        ),
    )
    writes = OperatorFileWrites(tmp_path)
    content = b'  line="ok"\r\n'
    token = writes.prepare("session-a", "report.txt", content)
    other_writes = OperatorFileWrites(tmp_path)
    with pytest.raises(PermissionError, match="approval_required"):
        other_writes.execute(token, "session-a", "report.txt", content)
    with pytest.raises(PermissionError, match="approval_required"):
        writes.execute(token, "session-b", "report.txt", content)
    assert list(tmp_path.iterdir()) == []
    writes.execute(token, "session-a", "report.txt", content)
    assert (tmp_path / "report.txt").read_bytes() == content
    assert len(audit_records) == 1
    assert audit_records[0]["status"] == "succeeded"
    assert audit_records[0]["session"] == "session-a"
    assert audit_records[0]["path"] == "report.txt"
    assert "content" not in audit_records[0]
    with pytest.raises(PermissionError, match="approval_required"):
        writes.execute(token, "session-a", "report.txt", content)


@pytest.mark.parametrize(
    ("proposed_path", "proposed_bytes", "overwrite"),
    [
        ("guessed.txt", b"approved", False),
        ("report.txt", b"superseded draft", False),
        ("report.txt", b"approved", True),
    ],
)
def test_operator_write_rejects_modified_model_proposal(
    tmp_path, proposed_path, proposed_bytes, overwrite
):
    """Reject changes to the reviewed path, content, or overwrite mode."""
    writes = OperatorFileWrites(tmp_path)
    approval = writes.prepare("operator", "report.txt", b"approved")
    with pytest.raises(PermissionError, match="approval_mismatch"):
        writes.execute(
            approval, "operator", proposed_path, proposed_bytes, overwrite=overwrite
        )
    assert list(tmp_path.iterdir()) == []
    with pytest.raises(PermissionError, match="approval_required"):
        writes.execute(approval, "operator", "report.txt", b"approved")


def test_operator_write_distinguishes_missing_empty_and_overwrite(tmp_path):
    """Distinguish an explicit empty file from omitted content and overwrite permission."""
    writes = OperatorFileWrites(tmp_path)
    with pytest.raises(ValueError, match="content_required"):
        writes.prepare("operator", "empty.txt", None)
    assert not (tmp_path / "empty.txt").exists()
    token = writes.prepare("operator", "empty.txt", b"")
    writes.execute(token, "operator", "empty.txt", b"")
    dest = tmp_path / "empty.txt"
    assert dest.read_bytes() == b""
    with pytest.raises(FileExistsError, match="overwrite_confirmation_required"):
        writes.prepare("operator", "empty.txt", b"replacement")
    token = writes.prepare("operator", "empty.txt", b"replacement", overwrite=True)
    writes.execute(token, "operator", "empty.txt", b"replacement", overwrite=True)
    assert dest.read_bytes() == b"replacement"


def test_operator_write_rejects_changed_target_and_revoked_permission(tmp_path):
    """Recheck the target and write permission at execution time."""
    writes = OperatorFileWrites(tmp_path)
    token = writes.prepare("operator", "report.txt", b"approved")
    dest = tmp_path / "report.txt"
    dest.write_bytes(b"concurrent content")
    with pytest.raises(PermissionError, match="target_changed"):
        writes.execute(token, "operator", "report.txt", b"approved")
    assert dest.read_bytes() == b"concurrent content"
    token = writes.prepare("operator", "report.txt", b"replacement", overwrite=True)
    permission_guard.set_level(0)
    with pytest.raises(PermissionError, match="permission_required"):
        writes.execute(token, "operator", "report.txt", b"replacement", overwrite=True)
    assert dest.read_bytes() == b"concurrent content"
    assert list(tmp_path.iterdir()) == [dest]


def test_operator_write_confines_paths_and_symlinks(tmp_path):
    """Reject path traversal and writes through symlinks outside the workspace."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_bytes(b"unchanged")
    (workspace / "link.txt").symlink_to(outside)
    (workspace / "outside").symlink_to(tmp_path, target_is_directory=True)
    writes = OperatorFileWrites(workspace)
    with pytest.raises(ValueError, match="relative_path_required"):
        writes.prepare("operator", "../outside.txt", b"blocked")
    with pytest.raises(PermissionError, match="regular_target_required"):
        writes.prepare("operator", "link.txt", b"blocked", overwrite=True)
    with pytest.raises(OSError):
        writes.prepare("operator", "outside/outside.txt", b"blocked", overwrite=True)
    assert outside.read_bytes() == b"unchanged"


def test_operator_write_expired_approval_does_not_create_file(tmp_path, monkeypatch):
    """Leave the workspace unchanged when the approval has expired."""
    from types import SimpleNamespace

    from venom_core.execution import operator_file_write

    now = [0.0]
    monkeypatch.setattr(
        operator_file_write, "time", SimpleNamespace(monotonic=lambda: now[0])
    )
    writes = OperatorFileWrites(tmp_path)
    token = writes.prepare("operator", "report.txt", b"approved")
    now[0] = 121.0
    with pytest.raises(PermissionError, match="approval_required"):
        writes.execute(token, "operator", "report.txt", b"approved")
    assert list(tmp_path.iterdir()) == []


def test_local_operator_command_rejects_model_proposal_without_mutation(
    tmp_path, monkeypatch
):
    """Reject a CLI proposal that differs from the operator request."""
    from scripts import operator_file_write as command

    content = tmp_path / "body"
    content.write_bytes(b"reviewed\n")
    proposal = tmp_path / "proposal.json"
    proposal.write_text('{"file_path":"approved.txt","content":"guessed"}')
    monkeypatch.setattr(command.SETTINGS, "WORKSPACE_ROOT", str(tmp_path))
    monkeypatch.setattr(command.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(command.sys.stdout, "isatty", lambda: True)
    monkeypatch.setattr(
        command.sys,
        "argv",
        [
            "operator_file_write",
            "--session",
            "local",
            "--path",
            "approved.txt",
            "--content-file",
            str(content),
            "--proposal",
            str(proposal),
        ],
    )
    assert command.main() == 1
    assert not (tmp_path / "approved.txt").exists()


@pytest.mark.parametrize("audit_failure", [False, True])
def test_local_operator_command_loads_policy_and_preserves_bytes(
    tmp_path, monkeypatch, capsys, audit_failure
):
    """Report the actual write state and recover it without a second write."""
    from scripts import operator_file_write as command
    from venom_core.execution import operator_file_write

    if audit_failure:

        def fail_receipt(**_):
            raise OSError("audit unavailable")

        monkeypatch.setattr(get_audit_stream(), "publish", fail_receipt)

    monkeypatch.setenv("VENOM_RUNTIME_STATE_ROOT", str(tmp_path / "runtime"))
    content = tmp_path / "body"
    content.write_bytes(b"exact\r\n")
    state_file = tmp_path / "state.json"
    state_file.write_text('{"autonomy_level":30}')
    monkeypatch.setattr(command.SETTINGS, "WORKSPACE_ROOT", str(tmp_path))
    monkeypatch.setattr(command.SETTINGS, "STATE_FILE_PATH", str(state_file))
    monkeypatch.setattr(command.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(command.sys.stdout, "isatty", lambda: True)
    monkeypatch.setattr(permission_guard, "_state_manager", None)
    monkeypatch.setattr(permission_guard, "_current_level", 0)
    monkeypatch.setattr("builtins.input", lambda _: "zapisz")
    monkeypatch.setattr(
        command.sys,
        "argv",
        [
            "operator_file_write",
            "--session",
            "local",
            "--path",
            "approved.txt",
            "--content-file",
            str(content),
        ],
    )
    assert command.main() == (3 if audit_failure else 0)
    output = capsys.readouterr()
    review, consumed = json.JSONDecoder().raw_decode(output.out)
    operation_id = review["operation_id"]
    assert review["path"] == "approved.txt"
    assert review["content"] == "exact\r\n"
    if audit_failure:
        assert not output.out[consumed:].strip()
        assert "Zapis wykonano, ale nie potwierdzono pokwitowania." in output.err
        assert operation_id in output.err
    else:
        assert output.out[consumed:].strip() == "Plik zapisany."
        audit = get_audit_stream().get_entries(
            source="execution.operator_file_write",
            action="operator_file_write",
            limit=1,
        )[0]
        assert audit.id == f"file-write-{operation_id}"

    target = tmp_path / "approved.txt"
    assert target.read_bytes() == b"exact\r\n"
    state_before = target.stat()
    monkeypatch.setattr(
        command.sys, "argv", ["operator_file_write", "--receipt", operation_id]
    )
    monkeypatch.setattr(command.sys.stdin, "isatty", lambda: False)
    monkeypatch.setattr(
        operator_file_write,
        "_publish",
        lambda *_: pytest.fail("A receipt lookup must never write the target"),
    )
    for _ in range(2):
        assert command.main() == 0
        receipt = json.loads(capsys.readouterr().out)
        assert receipt["operation_id"] == operation_id
        assert receipt["session"] == "local"
        assert receipt["path"] == "approved.txt"
        assert receipt["status"] == (
            "written_receipt_pending" if audit_failure else "confirmed"
        )
        assert "content" not in receipt
    assert target.stat().st_ino == state_before.st_ino
    assert target.stat().st_mtime_ns == state_before.st_mtime_ns


def test_operator_receipt_syncs_new_directory_entries_before_target_write(
    tmp_path, monkeypatch
):
    from venom_core.execution import operator_file_write

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    state = tmp_path / "new-runtime"
    receipt_root = state / "operator-receipts"
    writes = OperatorFileWrites(workspace, receipt_root=receipt_root)
    token = writes.prepare("local", "report.txt", b"reviewed")
    synced = []
    sync = operator_file_write._sync_directory
    publish = operator_file_write._publish

    def track_sync(path):
        sync(path)
        synced.append(path)

    def verify_before_publish(*args):
        assert synced[-4:] == [tmp_path, state, receipt_root, writes._receipt_dir]
        publish(*args)

    monkeypatch.setattr(operator_file_write, "_sync_directory", track_sync)
    monkeypatch.setattr(operator_file_write, "_publish", verify_before_publish)
    writes.execute(token, "local", "report.txt", b"reviewed")
    assert writes.read_receipt(writes.receipt_id(token))["status"] == "confirmed"


def test_operator_receipt_distinguishes_rejection_from_post_write_failure(
    tmp_path, monkeypatch
):
    from venom_core.execution import operator_file_write

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    writes = OperatorFileWrites(workspace, receipt_root=tmp_path / "receipts")
    token = writes.prepare("local", "report.txt", b"reviewed")

    def reject_publish(*_):
        raise OSError("write failed before publication")

    monkeypatch.setattr(operator_file_write, "_publish", reject_publish)
    with pytest.raises(OSError, match="write failed before publication"):
        writes.execute(token, "local", "report.txt", b"reviewed")
    assert not (workspace / "report.txt").exists()
    assert writes.read_receipt(writes.receipt_id(token))["status"] == "rejected"
    with pytest.raises(PermissionError, match="approval_required"):
        writes.execute(token, "local", "report.txt", b"reviewed")


def test_operator_receipt_keeps_uncertain_state_if_receipt_storage_fails_after_write(
    tmp_path, monkeypatch
):
    from venom_core.execution.operator_file_write import FileWriteReceiptPending

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    receipt_root = tmp_path / "receipts"
    writes = OperatorFileWrites(workspace, receipt_root=receipt_root)
    token = writes.prepare("local", "report.txt", b"reviewed")
    write_record = writes._record_receipt

    def fail_after_publish(operation_id, approval, status):
        if status == "written_receipt_pending":
            raise OSError("receipt storage unavailable")
        write_record(operation_id, approval, status)

    monkeypatch.setattr(writes, "_record_receipt", fail_after_publish)
    with pytest.raises(FileWriteReceiptPending) as error:
        writes.execute(token, "local", "report.txt", b"reviewed")
    assert error.value.operation_id == writes.receipt_id(token)
    assert (workspace / "report.txt").read_bytes() == b"reviewed"
    recovery = OperatorFileWrites(workspace, receipt_root=receipt_root)
    assert recovery.read_receipt(error.value.operation_id)["status"] == "write_pending"
    with pytest.raises(PermissionError, match="approval_required"):
        writes.execute(token, "local", "report.txt", b"reviewed")


def test_operator_write_preserves_target_when_directory_is_locked(tmp_path):
    """A competing operator lock cannot change the file or reuse the approval."""
    import os

    fcntl = pytest.importorskip("fcntl")
    target = tmp_path / "report.txt"
    target.write_bytes(b"existing")
    writes = OperatorFileWrites(tmp_path)
    token = writes.prepare("operator", "report.txt", b"replacement", overwrite=True)
    directory = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(PermissionError, match="target_busy"):
            writes.execute(
                token, "operator", "report.txt", b"replacement", overwrite=True
            )
    finally:
        os.close(directory)
    assert target.read_bytes() == b"existing"
    with pytest.raises(PermissionError, match="approval_required"):
        writes.execute(token, "operator", "report.txt", b"replacement", overwrite=True)
