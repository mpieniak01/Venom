"""Bounded read models for the Flows configuration and change history."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel
from typing_extensions import TypedDict

from venom_core.api.schemas.workflow_control import ReasonCode, ResourceType

ProviderSource = Literal["ACTIVE_PROVIDER", "LLM_SERVICE_TYPE", "HYBRID_CLOUD_PROVIDER"]
ConfigurationSection = Literal["runtime", "settings", "services"]
ConfigurationWarning = Literal["provider_mismatch", "runtime_drift"]


class FlowRuntime(BaseModel):
    provider: str
    model: str | None
    runtime_id: str | None
    drift_detected: bool | None


class FlowSettings(BaseModel):
    ai_mode: str | None
    provider: str | None
    provider_source: ProviderSource | None


class FlowService(BaseModel):
    id: str
    name: str
    status: Literal["running", "stopped", "unknown", "error"]


class FlowConfigurationResponse(BaseModel):
    as_of: datetime
    active_runtime: FlowRuntime | None
    settings: FlowSettings | None
    services: list[FlowService]
    warnings: list[ConfigurationWarning]
    section_errors: list[ConfigurationSection]


class AuditSummaryParams(TypedDict, total=False):
    changes_count: int
    dry_run: bool
    confirm_restart: bool


class AuditSummaryEntry(BaseModel):
    operation_id: str
    timestamp: datetime
    triggered_by: str
    operation_type: str
    resource_type: ResourceType
    resource_id: str
    params: AuditSummaryParams
    result: str
    reason_code: ReasonCode
    duration_ms: float | None


class ControlAuditSummaryResponse(BaseModel):
    entries: list[AuditSummaryEntry]
    total_count: int
    page: int
    page_size: int
