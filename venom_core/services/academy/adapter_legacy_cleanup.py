"""Explicit legacy cleanup for the Academy administrative workflow."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from venom_core.services import adapter_catalog
from venom_core.utils.logger import get_logger

logger = get_logger(__name__)


def _purge_legacy_result(*, apply: bool) -> dict[str, Any]:
    return {
        "mode": "apply" if apply else "dry-run",
        "removed": [],
        "candidates": [],
        "skipped_active": [],
    }


def _is_legacy_adapter_training_dir(training_dir: Path) -> bool:
    if not training_dir.is_dir():
        return False
    adapter_path = training_dir / "adapter"
    if not adapter_path.exists():
        return False
    return not adapter_catalog.is_canonical_adapter_metadata_complete(training_dir)


def _try_remove_legacy_training_dir(*, training_dir: Path, adapter_id: str) -> bool:
    try:
        shutil.rmtree(training_dir)
        return True
    except Exception as exc:
        logger.warning("Failed to remove legacy adapter '%s': %s", adapter_id, exc)
        return False


def purge_legacy_adapters(
    *,
    mgr: Any,
    settings_obj: Any,
    apply: bool = False,
    include_active: bool = False,
) -> dict[str, Any]:
    """Remove legacy adapter directories without canonical metadata."""
    models_dir = adapter_catalog.resolve_models_dir(settings_obj=settings_obj)
    if not models_dir.exists():
        return _purge_legacy_result(apply=apply)

    active_adapter_id = adapter_catalog.resolve_active_adapter_id(mgr)
    removed: list[str] = []
    candidates: list[str] = []
    skipped_active: list[str] = []

    for training_dir in models_dir.iterdir():
        if not _is_legacy_adapter_training_dir(training_dir):
            continue
        adapter_id = training_dir.name
        if active_adapter_id and adapter_id == active_adapter_id and not include_active:
            skipped_active.append(adapter_id)
            continue
        candidates.append(adapter_id)
        if apply and _try_remove_legacy_training_dir(
            training_dir=training_dir,
            adapter_id=adapter_id,
        ):
            removed.append(adapter_id)

    return {
        "mode": "apply" if apply else "dry-run",
        "removed": sorted(removed),
        "candidates": sorted(candidates),
        "skipped_active": sorted(skipped_active),
    }
