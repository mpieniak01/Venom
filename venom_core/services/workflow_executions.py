"""Read the tracer without touching registry state or selecting a fallback request."""

import re
from dataclasses import dataclass
from datetime import datetime
from heapq import nlargest
from uuid import UUID

from venom_core.api.schemas.workflow_executions import (
    ExecutionDetail,
    ExecutionDisplayStatus,
    ExecutionItem,
    ExecutionListResponse,
    ExecutionStepView,
)
from venom_core.core.models import VenomTask
from venom_core.core.tracer import RequestTrace, TraceStep
from venom_core.services.task_visibility import is_private_trace
from venom_core.services.workflow_configuration import safe_runtime_id
from venom_core.utils.helpers import get_utc_now

_ACTIVE = {"PENDING", "PROCESSING"}
_TERMINAL = {"COMPLETED", "FAILED", "LOST"}
_TRACE_STATES = _ACTIVE | _TERMINAL
_TASK_STATES = _TRACE_STATES - {"LOST"}
_ABORT_REASONS = {"operator_abort", "session_cancel"}

# Reject whole fields. A truncated credential, structured payload or context
# preview is still sensitive. Search only text that passed the same checks.
_SENSITIVE = re.compile(
    r"authorization|bearer\s|cookie|api[ _-]?key|password|passwd|secret|"
    r"token(?:\s*[:=]|\s+\S+)|execution_ticket|private[ _-]key|sk-[a-z0-9_-]{10}|"
    r"system[ _-]?prompt|://|[{}]|(?:prompt|context|credentials?|hasło)\s*[:=]",
    re.IGNORECASE,
)
_PRIVATE_STEPS = {"context_preview", "hidden_prompts", "intent_debug"}


@dataclass(frozen=True)
class ExecutionFilters:
    start: datetime | None
    end: datetime | None
    search: str
    status: ExecutionDisplayStatus | None
    limit: int
    cursor: tuple[datetime, UUID] | None

    def includes_time(self, created_at: datetime) -> bool:
        return (self.start is None or self.start <= created_at) and (
            self.end is None or created_at < self.end
        )


def _safe_text(value: str | None, limit: int = 128) -> str | None:
    if not value or _SENSITIVE.search(value):
        return None
    text = " ".join(value.split())
    if len(text) > limit:
        return text[: limit - 1] + "…"
    return text or None


def _matches(trace: RequestTrace, search: str) -> bool:
    if not search or search in str(trace.request_id):
        return True
    return search in (_safe_text(trace.prompt, 512) or "").casefold()


def _reason(trace: RequestTrace, task: VenomTask | None) -> str | None:
    reason = (task and task.termination_reason) or trace.termination_reason
    return reason if reason in _ABORT_REASONS else None


def display_status(
    trace: RequestTrace, task: VenomTask | None
) -> ExecutionDisplayStatus:
    if trace.status not in _TRACE_STATES or (task and task.status not in _TASK_STATES):
        return ExecutionDisplayStatus.UNKNOWN
    if task and trace.status in _TERMINAL and task.status != trace.status:
        return ExecutionDisplayStatus.CONFLICT
    status = task.status if task else trace.status
    if status == "FAILED" and _reason(trace, task):
        return ExecutionDisplayStatus.ABORTED
    return ExecutionDisplayStatus(status)


def _item(trace: RequestTrace, task: VenomTask | None) -> ExecutionItem:
    duration = (
        (trace.finished_at - trace.created_at).total_seconds()
        if trace.finished_at
        else None
    )
    return ExecutionItem(
        request_id=trace.request_id,
        title=_safe_text(trace.prompt, 96) or f"#{str(trace.request_id)[:8]}",
        created_at=trace.created_at,
        finished_at=trace.finished_at,
        duration_seconds=duration,
        trace_status=trace.status,
        task_status=task.status if task else None,
        display_status=display_status(trace, task),
        termination_reason=_reason(trace, task),
    )


def list_executions(
    traces: list[RequestTrace],
    tasks: dict[UUID, VenomTask],
    filters: ExecutionFilters,
    *,
    operator: bool,
) -> ExecutionListResponse:
    counts = dict.fromkeys(ExecutionDisplayStatus, 0)
    outside = 0
    eligible: list[RequestTrace] = []
    for trace in traces:
        task = tasks.get(trace.request_id)
        if not operator and is_private_trace(trace, task):
            continue
        if not _matches(trace, filters.search):
            continue
        status = display_status(trace, task)
        if not filters.includes_time(trace.created_at):
            outside += int(status in _ACTIVE)
            continue
        counts[status] += 1
        if filters.status is not None and filters.status != status:
            continue
        if not filters.cursor or (trace.created_at, trace.request_id) < filters.cursor:
            eligible.append(trace)

    # Count the entire visible range, but project and sort only the requested page.
    page = nlargest(
        filters.limit, eligible, key=lambda row: (row.created_at, row.request_id)
    )
    next_cursor = None
    if len(eligible) > filters.limit:
        last = page[-1]
        next_cursor = f"{last.created_at.isoformat()}|{last.request_id}"
    return ExecutionListResponse(
        items=[_item(trace, tasks.get(trace.request_id)) for trace in page],
        counts=counts,
        total=counts[filters.status] if filters.status else sum(counts.values()),
        next_cursor=next_cursor,
        as_of=get_utc_now(),
        active_outside_range=outside,
    )


def _step(index: int, step: TraceStep) -> ExecutionStepView:
    details = None if step.action in _PRIVATE_STEPS else _safe_text(step.details, 320)
    return ExecutionStepView(
        index=index,
        timestamp=step.timestamp,
        component=_safe_text(step.component) or "—",
        action=_safe_text(step.action) or "—",
        status=_safe_text(step.status) or "unknown",
        details=details,
    )


def execution_detail(
    trace: RequestTrace, task: VenomTask | None, block_reason: str | None
) -> ExecutionDetail:
    item = _item(trace, task)
    if item.display_status == ExecutionDisplayStatus.CONFLICT:
        block_reason = "conflict"
    elif item.display_status == ExecutionDisplayStatus.UNKNOWN:
        block_reason = "unknown_status"

    return ExecutionDetail(
        **item.model_dump(),
        task_id=task.id if task else None,
        can_abort=block_reason is None,
        abort_block_reason=block_reason,
        trace_stale=bool(
            task
            and task.status in _TERMINAL
            and (
                trace.status != task.status
                or trace.termination_reason != task.termination_reason
            )
        ),
        steps=[_step(index, step) for index, step in enumerate(trace.steps)],
        llm_provider=_safe_text(trace.llm_provider),
        llm_model=_safe_text(trace.llm_model),
        llm_runtime_id=safe_runtime_id(trace.llm_runtime_id),
        error_code=_safe_text(trace.error_code),
        error_stage=_safe_text(trace.error_stage),
        error_message=_safe_text(trace.error_message, 320),
    )
