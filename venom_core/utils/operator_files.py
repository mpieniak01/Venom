"""Read operator-provisioned files within approved local roots."""

from __future__ import annotations

import hashlib
import json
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
