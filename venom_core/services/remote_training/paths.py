"""Constrain operator paths before filesystem access or subprocess execution."""

from __future__ import annotations

import contextlib
import os
import re
import sys
from pathlib import Path

from venom_core.utils.operator_files import lexical_operator_path as _lexical_path
from venom_core.utils.operator_files import operator_path as _operator_path
from venom_core.utils.operator_files import operator_roots as _data_roots


def operator_path(value: str | Path, *, allow_symlinks: bool = False) -> Path:
    return _operator_path(value, allow_symlinks=allow_symlinks, roots=_data_roots())


def python_path(value: str | Path) -> Path:
    """Accept a Python executable in approved environments, never arbitrary commands."""
    path = _lexical_path(value)
    if re.fullmatch(r"python(?:3(?:[.]14(?:[.]8)?)?)?", path.name) is None:
        raise ValueError("remote_training_python_path_invalid")
    resolved = path.resolve()
    runtimes = (
        Path(sys.base_prefix).resolve(),
        Path.home() / ".local/share/venom-python",
        Path.home() / ".local/share/uv/python",
        Path.home() / ".pyenv/versions",
        Path("/opt/hostedtoolcache/Python"),
    )
    if not any(resolved.is_relative_to(root) for root in runtimes if root != Path("/")):
        raise ValueError("remote_training_python_runtime_untrusted")
    if resolved.parent.name != "bin" or not resolved.is_file():
        raise ValueError("remote_training_python_runtime_invalid")
    if re.fullmatch(r"python(?:3(?:[.]14(?:[.]8)?)?)?", resolved.name) is None:
        raise ValueError("remote_training_python_runtime_invalid")
    # Preserve the virtualenv path so CPython finds the matching pyvenv.cfg.
    return path


@contextlib.contextmanager
def data_directory(path: Path):
    """Open an approved directory without following replaceable child symlinks."""
    directory = operator_path(path)
    root = next(
        root.resolve()
        for root in _data_roots()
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
