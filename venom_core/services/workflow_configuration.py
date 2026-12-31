"""Read the Flows configuration without applying changes or exposing endpoints."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from datetime import datetime, timezone
from typing import TypeVar

from venom_core.api.schemas.workflow_configuration import (
    AuditSummaryEntry,
    AuditSummaryParams,
    ConfigurationSection,
    ConfigurationWarning,
    FlowConfigurationResponse,
    FlowRuntime,
    FlowService,
    FlowSettings,
    ProviderSource,
)
from venom_core.services.config_manager import config_manager
from venom_core.services.control_plane_audit import ControlPlaneAuditEntry
from venom_core.services.llm_runtime_selection import (
    detect_runtime_drift,
    get_active_llm_runtime,
)
from venom_core.services.runtime_controller import ServiceType, runtime_controller
from venom_core.utils.logger import get_logger

logger = get_logger(__name__)
_T = TypeVar("_T")
_IDENTIFIER = re.compile(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,63}")
_CREDENTIAL = re.compile(
    r"sk-|gh[pousr]_|github_pat_|AKIA|AIza|eyJ|bearer[._-]|api[._-]?key", re.IGNORECASE
)
_MODEL = re.compile(r"[\w-][\w.:-]{0,127}(?:/[\w-][\w.:-]{0,127})?")


def safe_runtime_id(value: str | None) -> str | None:
    """Runtime IDs may include an endpoint, credentials, or remote host."""
    if not value:
        return None
    if _identifier(value):
        return value
    return "runtime-" + hashlib.sha256(value.encode()).hexdigest()[:16]


def _identifier(value: object) -> str | None:
    if (
        isinstance(value, str)
        and _IDENTIFIER.fullmatch(value.strip())
        and not _CREDENTIAL.match(value.strip())
    ):
        return value.strip()
    return None


def _runtime() -> FlowRuntime:
    active = get_active_llm_runtime()
    provider = _identifier(active.provider)
    if not provider:
        raise ValueError("provider unavailable")
    try:
        drift = detect_runtime_drift().get("drift_detected")
    except Exception:
        logger.warning("Flows runtime drift check unavailable")
        drift = None
    model = (active.model_name or "").strip()
    return FlowRuntime(
        provider=provider,
        model=model
        if _MODEL.fullmatch(model) and not _CREDENTIAL.match(model)
        else None,
        runtime_id=safe_runtime_id(active.runtime_id),
        drift_detected=drift if isinstance(drift, bool) else None,
    )


def _settings() -> FlowSettings:
    config, sources = config_manager.get_effective_config_with_sources(
        mask_secrets=True
    )
    mode = _identifier(config.get("AI_MODE"))
    mode = mode.upper() if mode else None
    source: ProviderSource | None = None
    active = _identifier(config.get("ACTIVE_PROVIDER"))
    service = _identifier(config.get("LLM_SERVICE_TYPE"))
    cloud = _identifier(config.get("HYBRID_CLOUD_PROVIDER"))
    if (
        active
        and active.lower() not in {"local", "hybrid", "cloud"}
        and sources.get("ACTIVE_PROVIDER") == "env"
    ):
        source = "ACTIVE_PROVIDER"
    elif service and service.lower() not in {"local", "hybrid", "cloud"}:
        source = "LLM_SERVICE_TYPE"
    elif cloud and mode in {"HYBRID", "CLOUD"}:
        source = "HYBRID_CLOUD_PROVIDER"
    return FlowSettings(
        ai_mode=mode,
        provider=config[source].strip().lower() if source else None,
        provider_source=source,
    )


def _services() -> list[FlowService]:
    return [
        FlowService(
            id=info.service_type.value,
            name=info.name
            if re.fullmatch(r"[\w .()-]{1,64}", info.name)
            else info.service_type.value,
            status=info.status.value,
        )
        for info in runtime_controller.get_all_services_status()
        if isinstance(info.service_type, ServiceType)
    ]


def _provider_id(value: str) -> str:
    aliases = {"google-gemini": "google", "azure-openai": "azure"}
    return aliases.get(value.lower(), value.lower())


def _warnings(
    runtime: FlowRuntime | None, settings: FlowSettings | None
) -> list[ConfigurationWarning]:
    warnings: list[ConfigurationWarning] = []
    if not runtime:
        return warnings
    if runtime.drift_detected:
        warnings.append("runtime_drift")
    if (
        settings
        and settings.provider
        and settings.provider_source != "HYBRID_CLOUD_PROVIDER"
        and _provider_id(settings.provider) != _provider_id(runtime.provider)
    ):
        warnings.append("provider_mismatch")
    return warnings


def _read(
    section: ConfigurationSection,
    reader: Callable[[], _T],
    errors: list[ConfigurationSection],
) -> _T | None:
    try:
        return reader()
    except Exception:
        logger.warning("Flows section unavailable: %s", section)
        errors.append(section)
        return None


def read_flow_configuration() -> FlowConfigurationResponse:
    errors: list[ConfigurationSection] = []
    runtime = _read("runtime", _runtime, errors)
    settings = _read("settings", _settings, errors)
    services = _read("services", _services, errors)
    return FlowConfigurationResponse(
        as_of=datetime.now(timezone.utc),
        active_runtime=runtime,
        settings=settings,
        services=services or [],
        warnings=_warnings(runtime, settings),
        section_errors=errors,
    )


def summarize_audit_entry(entry: ControlPlaneAuditEntry) -> AuditSummaryEntry:
    """Only copy typed counters and booleans. Never echo headers or exceptions."""
    params = AuditSummaryParams()
    count = entry.params.get("changes_count")
    dry_run = entry.params.get("dry_run")
    restart = entry.params.get("confirm_restart")
    if isinstance(count, int) and not isinstance(count, bool) and count >= 0:
        params["changes_count"] = count
    if isinstance(dry_run, bool):
        params["dry_run"] = dry_run
    if isinstance(restart, bool):
        params["confirm_restart"] = restart
    return AuditSummaryEntry(
        operation_id=entry.operation_id,
        timestamp=entry.timestamp,
        triggered_by=_identifier(entry.triggered_by) or "unknown",
        operation_type=_identifier(entry.operation_type) or "unknown",
        resource_type=entry.resource_type,
        resource_id=_identifier(entry.resource_id) or "unknown",
        params=params,
        result=_identifier(entry.result) or "unknown",
        reason_code=entry.reason_code,
        duration_ms=entry.duration_ms,
    )
