"""Narrow, read-only projections for the Flows panel."""

from datetime import datetime
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel


class ExecutionDisplayStatus(StrEnum):
    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    ABORTED = "ABORTED"
    LOST = "LOST"
    UNKNOWN = "UNKNOWN"
    CONFLICT = "CONFLICT"


class ExecutionItem(BaseModel):
    request_id: UUID
    title: str
    created_at: datetime
    finished_at: datetime | None
    duration_seconds: float | None
    trace_status: str
    task_status: str | None
    display_status: ExecutionDisplayStatus
    termination_reason: str | None


class ExecutionListResponse(BaseModel):
    items: list[ExecutionItem]
    counts: dict[ExecutionDisplayStatus, int]
    total: int
    next_cursor: str | None
    as_of: datetime
    active_outside_range: int


class ExecutionStepView(BaseModel):
    index: int
    component: str
    action: str
    timestamp: datetime
    status: str
    details: str | None


class ExecutionDetail(ExecutionItem):
    task_id: UUID | None
    can_abort: bool
    abort_block_reason: str | None
    trace_stale: bool
    steps: list[ExecutionStepView]
    llm_provider: str | None
    llm_model: str | None
    llm_runtime_id: str | None
    error_code: str | None
    error_stage: str | None
    error_message: str | None
