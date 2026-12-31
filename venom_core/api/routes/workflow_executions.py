"""Execution queries for the Flows panel. No workflow registry side effects."""

from datetime import datetime
from typing import Annotated
from urllib.parse import unquote
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Query, Request, Response
from pydantic import AwareDatetime

from venom_core.api.routes import queue, system_deps
from venom_core.api.schemas.workflow_executions import (
    ExecutionDetail,
    ExecutionDisplayStatus,
    ExecutionListResponse,
)
from venom_core.api.transport_access import allows_operator_conversation
from venom_core.services.task_visibility import is_private_trace
from venom_core.services.tasks_service import RequestTracer, StateManager
from venom_core.services.workflow_executions import (
    ExecutionFilters,
    execution_detail,
    list_executions,
)

router = APIRouter(prefix="/api/v1/workflow", tags=["workflow-control"])

_PRIVATE = {"Cache-Control": "private, no-store"}
_UNAVAILABLE = {"description": "Trace or visibility source unavailable"}


def _sources(operator: bool) -> tuple[RequestTracer, StateManager | None]:
    tracer = system_deps.get_request_tracer()
    state = system_deps.get_state_manager()
    # Do not expose a potentially private task if its visibility cannot be checked.
    if tracer is None or (not operator and state is None):
        raise HTTPException(503, "EXECUTIONS_UNAVAILABLE", headers=_PRIVATE)
    return tracer, state


def _parse_cursor(cursor: str | None) -> tuple[datetime, UUID] | None:
    if cursor is None:
        return None
    try:
        timestamp, request_id = cursor.split("|")
        created_at = datetime.fromisoformat(timestamp)
        if created_at.tzinfo is None:
            raise ValueError
        return created_at, UUID(request_id)
    except ValueError as exc:
        raise HTTPException(422, "INVALID_CURSOR", headers=_PRIVATE) from exc


def _decode_search(encoded: str) -> str:
    # Percent-encoded UTF-8 keeps free text out of browser URLs and access logs.
    try:
        value = unquote(encoded, errors="strict")
    except UnicodeDecodeError as exc:
        raise HTTPException(422, "INVALID_SEARCH", headers=_PRIVATE) from exc
    if len(value) > 128:
        raise HTTPException(422, "INVALID_SEARCH", headers=_PRIVATE)
    return " ".join(value.split()).casefold()


@router.get("/executions", responses={503: _UNAVAILABLE})
def get_executions(
    request: Request,
    response: Response,
    start: Annotated[AwareDatetime | None, Query(alias="from")] = None,
    end: Annotated[AwareDatetime | None, Query(alias="to")] = None,
    search: Annotated[
        str,
        Header(
            alias="X-Flow-Search",
            description="Percent-encoded UTF-8, max 128 characters",
        ),
    ] = "",
    status: ExecutionDisplayStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    cursor: Annotated[str | None, Query(max_length=80)] = None,
) -> ExecutionListResponse:
    """Visible requests in [from, to), with counts before the status filter."""
    response.headers.update(_PRIVATE)
    if start and end and start >= end:
        raise HTTPException(422, "INVALID_TIME_RANGE", headers=_PRIVATE)
    filters = ExecutionFilters(
        start=start,
        end=end,
        search=_decode_search(search),
        status=status,
        limit=limit,
        cursor=_parse_cursor(cursor),
    )
    operator = allows_operator_conversation(request)
    tracer, state = _sources(operator)
    traces = tracer.snapshot_executions()
    tasks = (
        {task.id: task.model_copy() for task in state.get_all_tasks()} if state else {}
    )
    return list_executions(traces, tasks, filters, operator=operator)


@router.get(
    "/executions/{request_id}",
    responses={404: {"description": "Execution unavailable"}, 503: _UNAVAILABLE},
)
def get_execution(
    request_id: UUID, request: Request, response: Response
) -> ExecutionDetail:
    """Read exactly one trace. Hidden and absent IDs share a single response."""
    response.headers.update(_PRIVATE)
    operator = allows_operator_conversation(request)
    tracer, state = _sources(operator)
    traces = tracer.snapshot_executions(request_id)
    current = state.get_task(request_id) if state else None
    task = current.model_copy() if current else None
    if not traces or (not operator and is_private_trace(traces[0], task)):
        raise HTTPException(404, "EXECUTION_NOT_FOUND", headers=_PRIVATE)
    trace = traces[0]
    reason = (
        queue.get_abort_block_reason(request, trace, task)
        if state
        else "queue_unavailable"
    )
    return execution_detail(trace, task, reason)
