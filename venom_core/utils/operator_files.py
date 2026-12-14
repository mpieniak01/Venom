"""Read operator-provisioned files within approved local roots."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any

_PRIVATE = {".ssh", ".aws", ".git", ".codex", "secrets", "credentials"}


def operator_roots() -> tuple[Path, ...]:
    candidates = (
        Path.cwd().absolute(),
        Path.home().absolute(),
        Path(tempfile.gettempdir()).absolute(),
        Path("/srv"),
        Path("/opt"),
        Path("/models"),
        Path("/mnt"),
        Path("/workspace"),
    )
    return tuple(root for root in candidates if len(root.parts) > 1)


def lexical_operator_path(value: str | Path) -> Path:
    raw = str(value)
    path = Path(raw).expanduser()
    if not raw or any(ord(char) < 32 for char in raw) or ".." in path.parts:
        raise ValueError("remote_training_operator_path_invalid")
    if any(
        part.lower() in _PRIVATE or part.lower().startswith(".env")
        for part in path.parts
    ):
        raise ValueError("remote_training_operator_path_sensitive")
    return path.absolute()


def operator_path(
    value: str | Path,
    *,
    allow_symlinks: bool = False,
    roots: tuple[Path, ...] | None = None,
) -> Path:
    """Constrain local operator data to approved roots, including after resolution."""
    path = lexical_operator_path(value)
    roots = operator_roots() if roots is None else roots
    if not any(path.is_relative_to(root) for root in roots):
        raise ValueError("remote_training_operator_path_outside_roots")
    if not allow_symlinks and any(item.is_symlink() for item in (path, *path.parents)):
        raise ValueError("remote_training_operator_path_symlink")
    resolved = path.resolve()
    lexical_operator_path(resolved)
    if not any(resolved.is_relative_to(root.resolve()) for root in roots):
        raise ValueError("remote_training_operator_path_outside_roots")
    return resolved


RECORD_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z")
MAX_JSON_BYTES = 8 * 1024 * 1024


def digest(path: Path) -> str:
    with operator_path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_json(path: Path) -> Any:
    path = operator_path(path)
    if path.stat().st_size > MAX_JSON_BYTES:
        raise ValueError("experiment_input_too_large")
    return json.loads(path.read_text(encoding="utf-8"))


def stable_hash(value: Any) -> str:
    data = json.dumps(value, sort_keys=True, allow_nan=False).encode()
    return hashlib.sha256(data).hexdigest()


def write_json(path: Path, data: Any) -> None:
    """Write JSON as data through an owned temporary stream, then replace atomically."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            prefix=path.name + ".",
            suffix=".tmp",
            dir=path.parent,
            delete=False,
        ) as stream:
            temporary = Path(stream.name)
            json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


@contextlib.contextmanager
def _data_directory(path: Path):
    """Open an approved directory without following replaceable child symlinks."""
    directory = operator_path(path)
    root = next(
        root.resolve()
        for root in operator_roots()
        if directory.is_relative_to(root.resolve())
    )
    descriptor = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for component in directory.relative_to(root).parts:
            if component in {".", ".."} or not re.fullmatch(r"[^/\\\x00]+", component):
                raise ValueError("remote_training_operator_path_invalid")
            child = os.open(
                component,
                os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                dir_fd=descriptor,
            )
            os.close(descriptor)
            descriptor = child
        yield descriptor
    finally:
        os.close(descriptor)


def write_operator_json(path: Path, value: Any) -> None:
    """Write a private state record without exposing intermediate JSON."""
    path = operator_path(path)
    with _data_directory(path.parent) as directory_fd:
        _write_json_at(directory_fd, path.name, value)


def _write_json_at(directory_fd: int, name: str, value: Any) -> None:
    """Atomically write a private record inside an already opened directory."""
    if not name or Path(name).name != name or name in {".", ".."}:
        raise ValueError("invalid_state_record_name")
    raw = json.dumps(value, sort_keys=True, allow_nan=False, indent=2) + "\n"
    temporary = name + ".tmp"
    descriptor = os.open(
        temporary,
        os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW,
        0o600,
        dir_fd=directory_fd,
    )
    with os.fdopen(descriptor, "w") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, name, src_dir_fd=directory_fd, dst_dir_fd=directory_fd)
    os.fsync(directory_fd)
