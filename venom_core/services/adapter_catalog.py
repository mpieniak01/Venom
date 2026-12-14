"""Read the shared adapter catalog directly from local model storage."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal

from venom_core.api.schemas.adapters import AdapterInfo
from venom_core.utils.logger import get_logger

logger = get_logger(__name__)

ADAPTER_METADATA_INCOMPLETE = "ADAPTER_METADATA_INCOMPLETE"
CANONICAL_ADAPTER_METADATA_VERSION = 2


def resolve_repo_root(*, settings_obj: Any) -> Path:
    fallback_root = Path(__file__).resolve().parents[2]
    configured = Path(str(getattr(settings_obj, "REPO_ROOT", "") or "")).expanduser()
    if not str(configured).strip():
        return fallback_root
    if configured.is_absolute():
        return configured.resolve()
    return (fallback_root / configured).resolve()


def resolve_models_dir(*, settings_obj: Any) -> Path:
    configured = Path(str(getattr(settings_obj, "ACADEMY_MODELS_DIR", "data/models")))
    if configured.is_absolute():
        return configured.resolve()
    return (resolve_repo_root(settings_obj=settings_obj) / configured).resolve()


def load_adapter_metadata(adapter_dir: Path) -> dict[str, Any]:
    metadata_file = adapter_dir / "metadata.json"
    if not metadata_file.exists():
        return {}
    try:
        payload = json.loads(metadata_file.read_text(encoding="utf-8"))
        if isinstance(payload, dict):
            return payload
    except Exception as exc:
        logger.warning("Failed to read adapter metadata for %s: %s", adapter_dir, exc)
    return {}


def _is_canonical_adapter_metadata(metadata: dict[str, Any]) -> bool:
    metadata_version = metadata.get("metadata_version")
    required_fields = (
        metadata.get("effective_base_model") or metadata.get("base_model") or "",
        metadata.get("created_at") or "",
        metadata.get("source_flow") or "",
    )
    return bool(
        metadata_version == CANONICAL_ADAPTER_METADATA_VERSION
        and all(str(field).strip() for field in required_fields)
    )


def _build_incomplete_metadata_display_info() -> dict[str, Any]:
    return {
        "base_model": "unknown",
        "created_at": "unknown",
        "training_params": {},
        "target_runtime": "",
        "source_flow": "",
        "metadata_status": "metadata_incomplete",
        "metadata_reason_code": ADAPTER_METADATA_INCOMPLETE,
    }


def _coerce_metadata_status(value: Any) -> Literal["canonical", "metadata_incomplete"]:
    normalized = str(value or "").strip().lower()
    if normalized == "canonical":
        return "canonical"
    return "metadata_incomplete"


def _resolve_adapter_display_info(
    *,
    training_dir: Path,
) -> dict[str, Any]:
    metadata = load_adapter_metadata(training_dir)
    if not _is_canonical_adapter_metadata(metadata):
        return _build_incomplete_metadata_display_info()

    target_runtime = (
        str(metadata.get("effective_runtime_id") or "").strip()
        or str(metadata.get("requested_runtime_id") or "").strip()
    )
    return {
        "base_model": str(
            metadata.get("effective_base_model") or metadata.get("base_model") or ""
        ).strip(),
        "created_at": str(metadata.get("created_at") or "").strip() or "unknown",
        "training_params": (
            dict(metadata.get("parameters") or {})
            if isinstance(metadata.get("parameters"), dict)
            else {}
        ),
        "target_runtime": target_runtime,
        "source_flow": str(metadata.get("source_flow") or "").strip() or None,
        "metadata_status": "canonical",
        "metadata_reason_code": None,
    }


def is_canonical_adapter_metadata_complete(training_dir: Path) -> bool:
    metadata = load_adapter_metadata(training_dir)
    return _is_canonical_adapter_metadata(metadata)


def list_adapters(
    *,
    mgr: Any,
    settings_obj: Any,
) -> list[AdapterInfo]:
    """List available adapters with display metadata resolved from stable sources."""
    models_dir = resolve_models_dir(settings_obj=settings_obj)
    if not models_dir.exists():
        return []

    active_adapter_id = resolve_active_adapter_id(mgr)
    adapters: list[AdapterInfo] = []
    for training_dir in models_dir.iterdir():
        if not training_dir.is_dir():
            continue
        adapter_path = training_dir / "adapter"
        if not adapter_path.exists():
            continue
        adapters.append(
            _build_adapter_info(
                training_dir=training_dir,
                adapter_path=adapter_path,
                active_adapter_id=active_adapter_id,
            )
        )

    return adapters


def resolve_active_adapter_id(mgr: Any) -> str | None:
    if not mgr:
        return None
    active_info = mgr.get_active_adapter_info()
    if not active_info:
        return None
    return active_info.get("adapter_id")


def _build_adapter_info(
    *,
    training_dir: Path,
    adapter_path: Path,
    active_adapter_id: str | None,
) -> AdapterInfo:
    display_info = _resolve_adapter_display_info(training_dir=training_dir)
    return AdapterInfo(
        adapter_id=training_dir.name,
        adapter_path=str(adapter_path),
        base_model=str(display_info.get("base_model") or ""),
        created_at=str(display_info.get("created_at") or "unknown"),
        training_params=dict(display_info.get("training_params") or {}),
        target_runtime=str(display_info.get("target_runtime") or "") or None,
        source_flow=str(display_info.get("source_flow") or "") or None,
        metadata_status=_coerce_metadata_status(display_info.get("metadata_status")),
        metadata_reason_code=str(display_info.get("metadata_reason_code") or "")
        or None,
        is_active=(training_dir.name == active_adapter_id),
    )
