"""List and select adapters available to Venom's model runtimes."""

from functools import partial
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from venom_core.api.adapter_errors import (
    error_detail_with_reason_code,
    raise_adapter_activation_error,
)
from venom_core.api.routes.models_dependencies import get_model_manager
from venom_core.api.routes.permission_denied_contract import (
    raise_permission_denied_http,
    resolve_actor_from_request,
)
from venom_core.api.schemas.adapters import ActivateAdapterRequest, AdapterInfo
from venom_core.api.transport_access import is_localhost_request
from venom_core.config import SETTINGS
from venom_core.services import (
    adapter_audit_service,
    adapter_catalog,
    adapter_management_service,
    adapter_runtime_service,
)
from venom_core.services.llm_runtime_selection import get_active_llm_runtime
from venom_core.utils.logger import get_logger

logger = get_logger(__name__)
router = APIRouter(prefix="/api/v1/models/adapters", tags=["models"])

INTERNAL_ERROR: dict[int | str, dict[str, Any]] = {
    500: {"description": "Internal server error."}
}
ADMIN_ERRORS: dict[int | str, dict[str, Any]] = {
    **INTERNAL_ERROR,
    403: {"description": "Access denied for non-localhost administrative operation."},
}
ADAPTER_UNAVAILABLE = {"description": "The model manager or runtime is unavailable."}


def _require_adapter_admin(req: Request) -> None:
    if not is_localhost_request(req):
        raise_permission_denied_http(
            PermissionError("Access denied"),
            operation="models.adapters.localhost_guard",
            actor=resolve_actor_from_request(req),
        )


@router.get("", responses=INTERNAL_ERROR)
def list_model_adapters() -> list[AdapterInfo]:
    try:
        return adapter_catalog.list_adapters(
            mgr=get_model_manager(), settings_obj=SETTINGS
        )
    except Exception as exc:
        logger.exception("Failed to list adapters")
        raise HTTPException(
            status_code=500,
            detail=error_detail_with_reason_code(
                reason_code="ADAPTERS_LIST_FAILED",
                message=f"Failed to list adapters: {exc}",
            ),
        ) from exc


@router.get("/audit", responses=INTERNAL_ERROR)
def audit_model_adapters(
    runtime_id: str | None = None, model_id: str | None = None
) -> dict[str, Any]:
    try:
        return adapter_audit_service.audit_adapters(
            mgr=get_model_manager(),
            settings_obj=SETTINGS,
            runtime_id=runtime_id,
            model_id=model_id,
        )
    except Exception as exc:
        logger.exception("Failed to audit adapters")
        raise HTTPException(
            status_code=500,
            detail=error_detail_with_reason_code(
                reason_code="ADAPTERS_AUDIT_FAILED",
                message=f"Failed to audit adapters: {exc}",
                requested_runtime_id=runtime_id,
                requested_model_id=model_id,
            ),
        ) from exc


@router.post(
    "/activate",
    responses={
        **ADMIN_ERRORS,
        400: {"description": "Invalid request payload or incompatible adapter."},
        404: {"description": "Adapter not found."},
        503: ADAPTER_UNAVAILABLE,
    },
)
async def activate_model_adapter(
    request: ActivateAdapterRequest, req: Request
) -> dict[str, Any]:
    _require_adapter_admin(req)
    manager = get_model_manager()
    if manager is None:
        raise HTTPException(
            status_code=503, detail="ModelManager not available for adapter activation"
        )

    adapter_id = request.adapter_id.strip()
    runtime_id = (request.runtime_id or "").strip()
    model_id = (request.model_id or "").strip()
    try:
        if not (runtime_id or request.deploy_to_chat_runtime):
            runtime_id = get_active_llm_runtime().provider or ""
        adapter_management_service.validate_adapter_runtime_deploy_request(
            deploy_to_chat_runtime=request.deploy_to_chat_runtime,
            runtime_id=runtime_id,
            model_id=model_id,
        )
        await adapter_audit_service.validate_adapter_runtime_compatibility(
            mgr=manager,
            adapter_id=adapter_id,
            runtime_id=runtime_id,
            model_id=model_id,
            settings_obj=SETTINGS,
        )
        if request.deploy_to_chat_runtime and request.require_chat_signature:
            adapter_management_service.ensure_adapter_signed_for_chat(
                settings_obj=SETTINGS,
                adapter_id=adapter_id,
                runtime_id=runtime_id,
                model_id=model_id or None,
            )
        return await run_in_threadpool(
            adapter_management_service.activate_adapter,
            mgr=manager,
            adapter_id=adapter_id,
            runtime_id=runtime_id or None,
            model_id=model_id or None,
            deploy_to_chat_runtime=request.deploy_to_chat_runtime,
            settings_obj=SETTINGS,
        )
    except Exception as exc:
        raise_adapter_activation_error(
            exc,
            adapter_id=adapter_id or None,
            requested_runtime_id=runtime_id or None,
            requested_model_id=model_id or None,
        )


@router.post("/deactivate", responses={**ADMIN_ERRORS, 503: ADAPTER_UNAVAILABLE})
def deactivate_model_adapter(req: Request) -> dict[str, Any]:
    _require_adapter_admin(req)
    manager = get_model_manager()
    if manager is None:
        raise HTTPException(
            status_code=503,
            detail="ModelManager not available for adapter deactivation",
        )
    deploy = str(req.query_params.get("deploy_to_chat_runtime", "true")).strip().lower()
    try:
        return adapter_management_service.deactivate_adapter(
            mgr=manager,
            deploy_to_chat_runtime=deploy not in {"0", "false", "no", "off"},
            rollback_chat_runtime_after_adapter_deactivation_fn=partial(
                adapter_runtime_service._rollback_chat_runtime_after_adapter_deactivation,
                settings_obj=SETTINGS,
                config_manager_obj=adapter_runtime_service.config_manager,
                get_active_llm_runtime_fn=adapter_runtime_service.get_active_llm_runtime,
            ),
        )
    except Exception as exc:
        logger.exception("Failed to deactivate adapter")
        raise HTTPException(
            status_code=500,
            detail=error_detail_with_reason_code(
                reason_code="ADAPTER_DEACTIVATION_FAILED",
                message=f"Failed to deactivate adapter: {exc}",
            ),
        ) from exc
