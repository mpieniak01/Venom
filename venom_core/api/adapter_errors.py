"""HTTP error contract shared by adapter routes."""

from collections.abc import Callable
from typing import NoReturn

from fastapi import HTTPException

from venom_core.services.adapter_metadata_service import ADAPTER_NOT_FOUND_DETAIL
from venom_core.utils.logger import get_logger

logger = get_logger(__name__)

RUNTIME_UNAVAILABLE_REASON_CODES = {"ADAPTER_RUNTIME_SERVICE_UNAVAILABLE"}


def value_error_detail_with_reason_code(
    exc: ValueError,
    **context: str | None,
) -> str | dict[str, str]:
    raw_detail = str(exc).strip()
    if ":" not in raw_detail:
        return raw_detail
    reason_code, message = raw_detail.split(":", 1)
    normalized_reason = reason_code.strip()
    normalized_message = message.strip()
    if not normalized_reason or not normalized_message:
        return raw_detail
    if not normalized_reason.replace("_", "").isalnum():
        return raw_detail
    detail: dict[str, str] = {
        "error": normalized_reason,
        "message": normalized_message,
        "reason_code": normalized_reason,
    }
    for key, value in context.items():
        normalized_value = str(value or "").strip()
        if normalized_value:
            detail[key] = normalized_value
    return detail


def error_detail_with_reason_code(
    *,
    reason_code: str,
    message: str,
    **context: str | None,
) -> dict[str, str]:
    detail: dict[str, str] = {
        "error": reason_code,
        "message": message,
        "reason_code": reason_code,
    }
    for key, value in context.items():
        normalized_value = str(value or "").strip()
        if normalized_value:
            detail[key] = normalized_value
    return detail


def runtime_error_detail_with_reason_code(
    exc: RuntimeError,
    **context: str | None,
) -> dict[str, str]:
    raw_detail = str(exc).strip()
    if ":" not in raw_detail:
        return error_detail_with_reason_code(
            reason_code="ADAPTER_ACTIVATION_FAILED",
            message=raw_detail,
            **context,
        )
    reason_code, message = raw_detail.split(":", 1)
    normalized_reason = reason_code.strip()
    normalized_message = message.strip()
    if (
        not normalized_reason
        or not normalized_message
        or not normalized_reason.replace("_", "").isalnum()
    ):
        return error_detail_with_reason_code(
            reason_code="ADAPTER_ACTIVATION_FAILED",
            message=raw_detail,
            **context,
        )
    return error_detail_with_reason_code(
        reason_code=normalized_reason,
        message=normalized_message,
        **context,
    )


def raise_adapter_activation_error(
    exc: Exception,
    *,
    log_error: Callable[..., None] = logger.error,
    **context: str | None,
) -> NoReturn:
    if isinstance(exc, ValueError):
        raise HTTPException(
            status_code=400,
            detail=value_error_detail_with_reason_code(exc, **context),
        ) from exc
    if isinstance(exc, FileNotFoundError):
        message = str(exc).strip() or ADAPTER_NOT_FOUND_DETAIL
        if message == ADAPTER_NOT_FOUND_DETAIL:
            raise HTTPException(
                status_code=404, detail=ADAPTER_NOT_FOUND_DETAIL
            ) from None
        raise HTTPException(
            status_code=500,
            detail=error_detail_with_reason_code(
                reason_code="ADAPTER_RUNTIME_DEPLOY_ARTIFACT_MISSING",
                message=message,
                **context,
            ),
        ) from exc
    if isinstance(exc, RuntimeError):
        runtime_detail = runtime_error_detail_with_reason_code(exc, **context)
        reason_code = str(runtime_detail.get("reason_code") or "").strip()
        status_code = 503 if reason_code in RUNTIME_UNAVAILABLE_REASON_CODES else 500
        raise HTTPException(
            status_code=status_code,
            detail=runtime_detail,
        ) from exc
    if isinstance(exc, HTTPException):
        raise exc
    log_error(f"Failed to activate adapter: {exc}", exc_info=True)
    raise HTTPException(
        status_code=500,
        detail=error_detail_with_reason_code(
            reason_code="ADAPTER_ACTIVATION_FAILED",
            message=f"Failed to activate adapter: {str(exc)}",
            **context,
        ),
    ) from exc
