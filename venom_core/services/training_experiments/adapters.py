"""Resolve immutable, operator-installed Omni LoRA inputs by catalog ID."""

from __future__ import annotations

from pathlib import Path

from scripts.academy.omni_pl_chat_adapter import HANDOFF_FIELDS, verify_initial_adapter
from venom_core.services.omni_adapter_catalog import AdapterEntry as AdapterEntry
from venom_core.services.omni_adapter_catalog import AdapterSource as AdapterSource
from venom_core.services.omni_adapter_catalog import list_adapters as list_adapters
from venom_core.services.omni_adapter_catalog import read_entry

_CHANGED = "experiment_initial_adapter_changed"
_INCOMPATIBLE = "experiment_initial_adapter_incompatible"


def resolve_adapter(root: Path, adapter_id: str, recipe: dict) -> tuple[Path, dict]:
    directory, entry = read_entry(root, adapter_id)
    try:
        verify_initial_adapter(directory, runner_identity(entry), recipe)
    except ValueError as exc:
        raise ValueError(_CHANGED if str(exc) == _CHANGED else _INCOMPATIBLE) from exc
    return directory, entry


def verify_adapter_entry(root: Path, expected: dict, recipe: dict) -> Path:
    directory, entry = resolve_adapter(root, expected["adapter_id"], recipe)
    if entry != expected:
        raise ValueError(_CHANGED)
    return directory


def runner_identity(entry: dict) -> dict:
    return {key: entry[key] for key in HANDOFF_FIELDS}
