"""Adapter listing, activation and cleanup management service for Academy."""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from venom_core.services import adapter_catalog
from venom_core.services.academy import adapter_metadata_service as _metadata_service
from venom_core.services.academy import adapter_runtime_service as _runtime_service
from venom_core.services.adapter_catalog import list_adapters as list_adapters
from venom_core.utils.logger import get_logger

logger = get_logger(__name__)


@dataclass(frozen=True)
class RuntimeDeployDependencies:
    canonical_runtime_model_id_fn: Any
    require_trusted_adapter_base_model_fn: Any
    settings_obj: Any
    config_manager_obj: Any
    compute_llm_config_hash_fn: Any
    resolve_runtime_for_adapter_deploy_fn: Any
    runtime_endpoint_for_hash_fn: Any
    build_vllm_runtime_model_from_adapter_fn: Any
    is_runtime_model_dir_fn: Any
    restart_vllm_runtime_fn: Any
    get_active_llm_runtime_fn: Any
    deploy_adapter_to_vllm_runtime_fn: Any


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
    models_dir = _runtime_service._resolve_academy_models_dir(settings_obj=settings_obj)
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


def activate_adapter(
    *,
    mgr: Any,
    adapter_id: str,
    runtime_id: str | None,
    model_id: str | None,
    deploy_to_chat_runtime: bool,
    settings_obj: Any,
    runtime_deploy_deps: RuntimeDeployDependencies,
) -> dict[str, Any]:
    """Activate adapter in model manager and optionally deploy it to chat runtime."""
    models_dir = _runtime_service._resolve_academy_models_dir(settings_obj=settings_obj)
    adapter_dir = _runtime_service._resolve_adapter_dir(
        models_dir=models_dir,
        adapter_id=adapter_id,
    )
    adapter_path = (adapter_dir / "adapter").resolve()
    if not adapter_path.exists():
        raise FileNotFoundError(_metadata_service.ADAPTER_NOT_FOUND_DETAIL)
    _validate_adapter_runtime_deploy_request(
        deploy_to_chat_runtime=deploy_to_chat_runtime,
        runtime_id=runtime_id,
        model_id=model_id,
    )

    success = mgr.activate_adapter(
        adapter_id=adapter_id, adapter_path=str(adapter_path)
    )
    if not success:
        raise RuntimeError(f"Failed to activate adapter {adapter_id}")

    payload: dict[str, Any] = {
        "success": True,
        "message": f"Adapter {adapter_id} activated successfully",
        "adapter_id": adapter_id,
        "adapter_path": str(adapter_path),
    }

    if deploy_to_chat_runtime:
        runtime_deploy_ctx = _build_runtime_deploy_ctx(
            runtime_deploy_deps=runtime_deploy_deps,
        )
        deploy_payload = _deploy_adapter_to_chat_runtime_with_rollback(
            mgr=mgr,
            adapter_id=adapter_id,
            runtime_id=runtime_id,
            model_id=model_id,
            runtime_deploy_ctx=runtime_deploy_ctx,
        )
        payload.update(deploy_payload)
        payload["message"] = _deploy_status_message(
            adapter_id=adapter_id,
            deploy_payload=deploy_payload,
        )

    logger.info("Activated adapter: %s", adapter_id)
    return payload


def _validate_adapter_runtime_deploy_request(
    *,
    deploy_to_chat_runtime: bool,
    runtime_id: str | None,
    model_id: str | None,
) -> None:
    if not deploy_to_chat_runtime:
        return
    requested_runtime = str(runtime_id or "").strip()
    requested_model = str(model_id or "").strip()
    if not requested_runtime:
        raise ValueError(
            "ADAPTER_RUNTIME_REQUIRED: Select target runtime before adapter activation."
        )
    if not requested_model:
        raise ValueError(
            "ADAPTER_RUNTIME_MODEL_REQUIRED: Select runtime model before adapter activation."
        )


def _deploy_adapter_to_chat_runtime_with_rollback(
    *,
    mgr: Any,
    adapter_id: str,
    runtime_id: str | None,
    model_id: str | None,
    runtime_deploy_ctx: dict[str, Any],
) -> dict[str, Any]:
    try:
        return _runtime_service._deploy_adapter_to_chat_runtime(
            mgr=mgr,
            adapter_id=adapter_id,
            runtime_id=runtime_id,
            model_id=model_id,
            **runtime_deploy_ctx,
        )
    except Exception as exc:
        _rollback_active_adapter(mgr=mgr, adapter_id=adapter_id)
        if isinstance(exc, (ValueError, FileNotFoundError, RuntimeError)):
            raise
        raise RuntimeError(f"ADAPTER_RUNTIME_DEPLOY_FAILED: {exc}") from exc


def _build_runtime_deploy_ctx(
    *,
    runtime_deploy_deps: RuntimeDeployDependencies,
) -> dict[str, Any]:
    return {
        "canonical_runtime_model_id_fn": runtime_deploy_deps.canonical_runtime_model_id_fn,
        "require_trusted_adapter_base_model_fn": runtime_deploy_deps.require_trusted_adapter_base_model_fn,
        "settings_obj": runtime_deploy_deps.settings_obj,
        "config_manager_obj": runtime_deploy_deps.config_manager_obj,
        "compute_llm_config_hash_fn": runtime_deploy_deps.compute_llm_config_hash_fn,
        "resolve_runtime_for_adapter_deploy_fn": runtime_deploy_deps.resolve_runtime_for_adapter_deploy_fn,
        "runtime_endpoint_for_hash_fn": runtime_deploy_deps.runtime_endpoint_for_hash_fn,
        "build_vllm_runtime_model_from_adapter_fn": runtime_deploy_deps.build_vllm_runtime_model_from_adapter_fn,
        "is_runtime_model_dir_fn": runtime_deploy_deps.is_runtime_model_dir_fn,
        "restart_vllm_runtime_fn": runtime_deploy_deps.restart_vllm_runtime_fn,
        "get_active_llm_runtime_fn": runtime_deploy_deps.get_active_llm_runtime_fn,
        "deploy_adapter_to_vllm_runtime_fn": runtime_deploy_deps.deploy_adapter_to_vllm_runtime_fn,
    }


def _rollback_active_adapter(*, mgr: Any, adapter_id: str) -> None:
    try:
        mgr.deactivate_adapter()
    except Exception as rollback_exc:
        logger.warning(
            "Failed to rollback adapter activation after deploy error "
            "(adapter_id=%s): %s",
            adapter_id,
            rollback_exc,
        )


def sign_adapter_for_chat(
    *,
    mgr: Any,
    adapter_id: str,
    runtime_id: str,
    model_id: str | None,
    signer: str | None,
    conversion_mode: str,
    settings_obj: Any,
) -> dict[str, Any]:
    _ = mgr
    models_dir = _runtime_service._resolve_academy_models_dir(settings_obj=settings_obj)
    adapter_dir = _runtime_service._resolve_adapter_dir(
        models_dir=models_dir,
        adapter_id=adapter_id,
    )
    adapter_path = (adapter_dir / "adapter").resolve()
    if not adapter_path.exists():
        raise FileNotFoundError(_metadata_service.ADAPTER_NOT_FOUND_DETAIL)

    signature = _metadata_service.write_adapter_chat_signature(
        adapter_dir=adapter_dir,
        runtime_id=runtime_id,
        model_id=model_id,
        signer=signer,
        conversion_mode=conversion_mode,
    )
    return {
        "success": True,
        "adapter_id": adapter_id,
        "signature": signature,
    }


def ensure_adapter_signed_for_chat(
    *,
    settings_obj: Any,
    adapter_id: str,
    runtime_id: str,
    model_id: str | None,
) -> dict[str, Any]:
    models_dir = _runtime_service._resolve_academy_models_dir(settings_obj=settings_obj)
    adapter_dir = _runtime_service._resolve_adapter_dir(
        models_dir=models_dir,
        adapter_id=adapter_id,
    )
    adapter_path = (adapter_dir / "adapter").resolve()
    if not adapter_path.exists():
        raise FileNotFoundError(_metadata_service.ADAPTER_NOT_FOUND_DETAIL)
    signature = _metadata_service.ensure_adapter_chat_signature(
        adapter_dir=adapter_dir,
        runtime_id=runtime_id,
        model_id=model_id,
    )
    return signature


def _deploy_status_message(*, adapter_id: str, deploy_payload: dict[str, Any]) -> str:
    if deploy_payload.get("deployed"):
        return (
            f"Adapter {adapter_id} activated and deployed to chat runtime "
            f"({deploy_payload.get('runtime_id')}:{deploy_payload.get('chat_model')})"
        )
    return (
        f"Adapter {adapter_id} activated, chat runtime deploy skipped "
        f"({deploy_payload.get('reason', 'unknown')})"
    )


def deactivate_adapter(
    *,
    mgr: Any,
    deploy_to_chat_runtime: bool,
    rollback_chat_runtime_after_adapter_deactivation_fn: Any,
) -> dict[str, Any]:
    """Deactivate active adapter and optionally roll back chat runtime."""
    success = mgr.deactivate_adapter()
    if not success:
        return {
            "success": False,
            "message": "No active adapter to deactivate",
        }

    payload: dict[str, Any] = {
        "success": True,
        "message": "Adapter deactivated successfully - using base model",
    }
    if deploy_to_chat_runtime:
        rollback_payload = rollback_chat_runtime_after_adapter_deactivation_fn(mgr=mgr)
        payload.update(rollback_payload)
        if rollback_payload.get("rolled_back"):
            payload["message"] = (
                "Adapter deactivated and chat runtime rolled back "
                f"to {rollback_payload.get('chat_model')}"
            )
        else:
            payload["message"] = (
                "Adapter deactivated, chat runtime rollback skipped "
                f"({rollback_payload.get('reason', 'unknown')})"
            )

    logger.info("Adapter deactivated - rolled back to base model")
    return payload
