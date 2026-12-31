"""Moduł: routes/tasks - Endpointy API dla zadań i historii."""

import asyncio
import json
from typing import Annotated, Any, AsyncGenerator, Optional, cast
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from venom_core.api.dependencies import (
    get_orchestrator,
    get_request_tracer,
    get_state_manager,
)
from venom_core.api.operator_origin import require_operator_origin
from venom_core.api.schemas.tasks import (
    HistoryRequestDetail,
    HistoryRequestSummary,
    TaskRequest,
    TaskResponse,
)
from venom_core.api.transport_access import (
    allows_operator_conversation,
    is_localhost_request,
    require_operator_request,
)
from venom_core.contracts.operator_tasks import (
    AuthorizedOperatorTask,
    OperatorTaskReservation,
    reserved_operator_task,
)
from venom_core.services import tasks_service
from venom_core.services.operator_diagnostics import (
    DIAGNOSTICS_INTENT,
    is_workspace_listing_task,
    parse_diagnostic_task,
)
from venom_core.services.task_visibility import is_private_task, is_private_trace
from venom_core.services.tasks_stream_service import (
    build_missing_task_payload as _build_missing_task_payload,
)
from venom_core.services.tasks_stream_service import (
    build_stream_payload as _build_stream_payload,
)
from venom_core.services.tasks_stream_service import (
    build_task_finished_payload as _build_task_finished_payload,
)
from venom_core.services.tasks_stream_service import (
    extract_task_context as _extract_task_context,
)
from venom_core.services.tasks_stream_service import (
    is_terminal_status as _is_terminal_status,
)
from venom_core.services.tasks_stream_service import (
    resolve_poll_interval as _resolve_poll_interval,
)
from venom_core.services.tasks_stream_service import (
    resolve_stream_event_name as _resolve_stream_event_name,
)
from venom_core.services.tasks_stream_service import (
    serialize_context_used as _serialize_context_used,
)
from venom_core.services.tasks_stream_service import (
    should_emit_stream_event as _should_emit_stream_event,
)
from venom_core.utils.logger import get_logger

TaskStatus = tasks_service.TaskStatus
VenomTask = tasks_service.VenomTask
Orchestrator = tasks_service.Orchestrator
StateManager = tasks_service.StateManager
RequestTracer = tasks_service.RequestTracer
TraceStatus = tasks_service.TraceStatus

logger = get_logger(__name__)

router = APIRouter(prefix="/api/v1", tags=["tasks"])
ORCHESTRATOR_UNAVAILABLE = "Orchestrator nie jest dostępny"
STATE_MANAGER_UNAVAILABLE = "StateManager nie jest dostępny"
REQUEST_TRACER_UNAVAILABLE = "RequestTracer nie jest dostępny"

TASK_CREATE_RESPONSES: dict[int | str, dict[str, Any]] = {
    503: {"description": ORCHESTRATOR_UNAVAILABLE},
    500: {"description": "Błąd wewnętrzny podczas tworzenia zadania"},
}
TASK_GET_RESPONSES: dict[int | str, dict[str, Any]] = {
    503: {"description": STATE_MANAGER_UNAVAILABLE},
    404: {"description": "Zadanie o podanym ID nie istnieje"},
}
TASK_STREAM_RESPONSES: dict[int | str, dict[str, Any]] = {
    503: {"description": STATE_MANAGER_UNAVAILABLE},
    404: {"description": "Zadanie o podanym ID nie istnieje"},
}
TASKS_LIST_RESPONSES: dict[int | str, dict[str, Any]] = {
    503: {"description": STATE_MANAGER_UNAVAILABLE},
}
HISTORY_LIST_RESPONSES: dict[int | str, dict[str, Any]] = {
    400: {"description": "Nieprawidłowy filtr statusu"},
    503: {"description": REQUEST_TRACER_UNAVAILABLE},
}
HISTORY_DETAIL_RESPONSES: dict[int | str, dict[str, Any]] = {
    503: {"description": REQUEST_TRACER_UNAVAILABLE},
    404: {"description": "Request o podanym ID nie istnieje"},
}


def release_onnx_task_runtime(*, wait: bool = False) -> None:
    """Compatibility hook: tasks no longer own an in-process ONNX model/pool.

    The isolated component controller owns worker shutdown. Calling this hook
    does not confirm that a separate worker's GPU memory has been released.
    """


def _extract_context_preview(steps: list) -> Optional[dict]:
    """
    Wyszukuje krok `context_preview` w TraceStep i zwraca zdekodowane detale (json).
    """
    for step in steps or []:
        try:
            if getattr(step, "action", None) == "context_preview" and step.details:
                return json.loads(step.details)
        except Exception:
            continue
    return None


def _build_history_summary(trace) -> HistoryRequestSummary:
    duration = (
        (trace.finished_at - trace.created_at).total_seconds()
        if trace.finished_at
        else None
    )
    return HistoryRequestSummary(
        request_id=trace.request_id,
        mode=(
            "direct"
            if any(step.component == "SimpleMode" for step in trace.steps)
            else None
        ),
        prompt=trace.prompt,
        status=trace.status,
        session_id=trace.session_id,
        created_at=trace.created_at.isoformat(),
        finished_at=(trace.finished_at.isoformat() if trace.finished_at else None),
        duration_seconds=duration,
        llm_provider=trace.llm_provider,
        llm_model=trace.llm_model,
        llm_endpoint=trace.llm_endpoint,
        llm_config_hash=trace.llm_config_hash,
        llm_runtime_id=trace.llm_runtime_id,
        adapter_applied=trace.adapter_applied,
        adapter_id=trace.adapter_id,
        forced_tool=trace.forced_tool,
        forced_provider=trace.forced_provider,
        forced_intent=trace.forced_intent,
        error_code=trace.error_code,
        error_class=trace.error_class,
        error_message=trace.error_message,
        error_details=trace.error_details,
        error_stage=trace.error_stage,
        error_retryable=trace.error_retryable,
        feedback=trace.feedback,
    )


def _validate_trace_status(status: Optional[str]) -> None:
    if status is None:
        return
    valid_statuses = tasks_service.trace_status_values()
    if status in valid_statuses:
        return
    raise HTTPException(
        status_code=400,
        detail=f"Nieprawidłowy status. Dozwolone wartości: {', '.join(valid_statuses)}",
    )


def _serialize_trace_steps(trace) -> list[dict[str, Any]]:
    return [
        {
            "component": step.component,
            "action": step.action,
            "timestamp": step.timestamp.isoformat(),
            "status": step.status,
            "details": step.details,
        }
        for step in trace.steps
    ]


def _assert_task_available_for_stream(
    task_id: UUID, state_manager: StateManager, operator_access: bool = True
) -> None:
    task = state_manager.get_task(task_id)
    if task is None or (is_private_task(task) and not operator_access):
        raise HTTPException(status_code=404, detail=f"Zadanie {task_id} nie istnieje")


async def _task_stream_generator(
    task_id: UUID, state_manager: StateManager, operator_access: bool = True
) -> AsyncGenerator[str, None]:
    poll_interval_seconds = 0.25
    fast_poll_interval_seconds = 0.05
    heartbeat_every_ticks = 10
    previous_status: Optional[TaskStatus] = None
    previous_log_index = 0
    previous_result: Optional[str] = None
    ticks_since_emit = 0

    while True:
        task: Optional[VenomTask] = state_manager.get_task(task_id)
        if task is None or (is_private_task(task) and not operator_access):
            payload = _build_missing_task_payload(task_id)
            yield f"event:task_missing\ndata:{json.dumps(payload)}\n\n"
            break

        logs_delta = task.logs[previous_log_index:]
        status_changed = task.status != previous_status
        result_changed = task.result != previous_result
        should_emit = _should_emit_stream_event(
            status_changed=status_changed,
            logs_delta=logs_delta,
            result_changed=result_changed,
            ticks_since_emit=ticks_since_emit,
            heartbeat_every_ticks=heartbeat_every_ticks,
        )

        if should_emit:
            payload = _build_stream_payload(task, logs_delta)
            event_name = _resolve_stream_event_name(
                status_changed=status_changed,
                logs_delta=logs_delta,
                result_changed=result_changed,
            )
            yield "event:{event}\ndata:{data}\n\n".format(
                event=event_name,
                data=json.dumps(payload, default=str),
            )
            previous_status = task.status
            previous_log_index = len(task.logs)
            previous_result = task.result
            ticks_since_emit = 0
        else:
            ticks_since_emit += 1

        if _is_terminal_status(task.status):
            complete_payload = _build_task_finished_payload(task)
            yield "event:task_finished\ndata:{data}\n\n".format(
                data=json.dumps(complete_payload, default=str),
            )
            break

        try:
            interval = _resolve_poll_interval(
                previous_result=previous_result,
                status=task.status,
                fast_poll_interval_seconds=fast_poll_interval_seconds,
                poll_interval_seconds=poll_interval_seconds,
            )
            await asyncio.sleep(interval)
        except asyncio.CancelledError:
            logger.debug("Zamknięto stream SSE dla zadania %s", task_id)
            raise


def _authorize_reserved_operator_task(
    content: str, http_request: Request, reservation: OperatorTaskReservation
) -> AuthorizedOperatorTask:
    state = http_request.app.state
    if getattr(state, "studio_runtime", None) is not None:
        raise HTTPException(409, reservation.full_required)
    if not is_localhost_request(http_request):
        raise HTTPException(403, {"code": reservation.local_required})
    provider = getattr(state, "operator_task_providers", {}).get(reservation.command)
    if provider is None or not provider.available():
        raise HTTPException(503, {"code": reservation.unavailable})
    require_operator_origin(http_request, reservation.origin_denied)
    required_skill = provider.required_skill(content)
    if required_skill is not None and not tasks_service.operator_skill_allowed(
        required_skill
    ):
        raise HTTPException(403, {"code": reservation.permission_denied})
    return AuthorizedOperatorTask(reservation, provider, content)


def _authorize_operator_task(
    request: TaskRequest, http_request: Request
) -> TaskRequest:
    """Check operator access before resolving the potentially lazy orchestrator."""
    request._conversation_operator_access = allows_operator_conversation(http_request)
    reservation = reserved_operator_task(request.content)
    if reservation is not None:
        request._authorized_operator_task = _authorize_reserved_operator_task(
            request.content, http_request, reservation
        )
        return request
    diagnostic = parse_diagnostic_task(request.content)
    if (
        diagnostic is not None
        or is_workspace_listing_task(request)
        or request.forced_intent == DIAGNOSTICS_INTENT
    ):
        if getattr(http_request.app.state, "studio_runtime", None) is not None:
            raise HTTPException(409, "diagnostics_requires_full")
        if diagnostic is None or not diagnostic.guide:
            require_operator_request(http_request)
            if is_localhost_request(http_request):
                require_operator_origin(http_request, "diagnostics_origin_denied")
    return request


@router.post(
    "/tasks",
    response_model=TaskResponse,
    status_code=201,
    responses=TASK_CREATE_RESPONSES,
)
async def create_task(
    request: Annotated[TaskRequest, Depends(_authorize_operator_task)],
    orchestrator: Annotated[Orchestrator, Depends(get_orchestrator)],
):
    """
    Tworzy nowe zadanie i uruchamia je w tle.

    Args:
        request: Żądanie z treścią zadania
        orchestrator: Orchestrator injected via Depends

    Returns:
        Odpowiedź z ID zadania i statusem

    Raises:
        HTTPException: 400 przy błędnym body, 500 przy błędzie wewnętrznym
    """
    try:
        # Inkrementuj licznik zadań
        collector = tasks_service.get_metrics_collector()
        if collector:
            collector.increment_task_created()

        # Normal/Complex keep orchestration, policy and history for every provider.
        response = await orchestrator.submit_task(request)
        return response
    except Exception as e:
        logger.exception("Błąd podczas tworzenia zadania")
        raise HTTPException(
            status_code=500, detail="Błąd wewnętrzny podczas tworzenia zadania"
        ) from e


@router.get("/tasks/{task_id}", response_model=VenomTask, responses=TASK_GET_RESPONSES)
def get_task(
    task_id: UUID,
    state_manager: Annotated[StateManager, Depends(get_state_manager)],
    req: Request = cast(Request, None),
):
    """
    Pobiera szczegóły zadania po ID.

    Args:
        task_id: UUID zadania
        state_manager: StateManager injected via Depends

    Returns:
        Szczegóły zadania

    Raises:
        HTTPException: 404 jeśli zadanie nie istnieje
    """
    task = state_manager.get_task(task_id)
    if task is None or (
        is_private_task(task) and not (req and allows_operator_conversation(req))
    ):
        raise HTTPException(status_code=404, detail=f"Zadanie {task_id} nie istnieje")
    return task


@router.get("/tasks/{task_id}/stream", responses=TASK_STREAM_RESPONSES)
def stream_task(
    task_id: UUID,
    state_manager: Annotated[StateManager, Depends(get_state_manager)],
    req: Request = cast(Request, None),
):
    """
    Strumieniuje zmiany zadania jako Server-Sent Events (SSE).

    Args:
        task_id: UUID zadania
        state_manager: StateManager injected via Depends

    Returns:
        StreamingResponse z wydarzeniami `task_update`/`heartbeat`
    """

    operator_access = req is not None and allows_operator_conversation(req)
    _assert_task_available_for_stream(task_id, state_manager, operator_access)
    return StreamingResponse(
        _task_stream_generator(task_id, state_manager, operator_access),
        media_type="text/event-stream",
    )


@router.get("/tasks", response_model=list[VenomTask], responses=TASKS_LIST_RESPONSES)
def get_all_tasks(
    state_manager: Annotated[StateManager, Depends(get_state_manager)],
    req: Request = cast(Request, None),
):
    """
    Pobiera listę wszystkich zadań.

    Args:
        state_manager: StateManager injected via Depends

    Returns:
        Lista wszystkich zadań w systemie
    """
    tasks = state_manager.get_all_tasks()
    if req and allows_operator_conversation(req):
        return tasks
    return [task for task in tasks if not is_private_task(task)]


@router.get(
    "/history/requests",
    response_model=list[HistoryRequestSummary],
    responses=HISTORY_LIST_RESPONSES,
)
def get_request_history(
    request_tracer: Annotated[RequestTracer, Depends(get_request_tracer)],
    limit: Annotated[
        int, Query(ge=1, le=1000, description="Maksymalna liczba wyników")
    ] = 50,
    offset: Annotated[int, Query(ge=0, description="Offset dla paginacji")] = 0,
    status: Annotated[
        Optional[str],
        Query(
            description="Filtr po statusie (PENDING, PROCESSING, COMPLETED, FAILED, LOST)"
        ),
    ] = None,
    state_manager: Annotated[StateManager | None, Depends(get_state_manager)] = None,
    req: Request = cast(Request, None),
):
    """
    Pobiera listę requestów z historii (paginowana).

    Args:
        limit: Maksymalna liczba wyników (1-1000, domyślnie 50)
        offset: Offset dla paginacji (>=0, domyślnie 0)
        status: Opcjonalny filtr po statusie (PENDING, PROCESSING, COMPLETED, FAILED, LOST)

    Returns:
        Lista requestów z podstawowymi informacjami

    Raises:
        HTTPException: 400 jeśli podano nieprawidłowy status
        HTTPException: 503 jeśli RequestTracer nie jest dostępny
    """
    _validate_trace_status(status)

    operator_access = req is not None and allows_operator_conversation(req)
    excluded_request_ids = (
        {task.id for task in state_manager.get_all_tasks() if is_private_task(task)}
        if not operator_access and state_manager is not None
        else set()
    )
    traces = request_tracer.get_all_traces(
        limit=limit,
        offset=offset,
        status_filter=status,
        public_only=not operator_access,
        excluded_request_ids=excluded_request_ids,
    )
    return [_build_history_summary(trace) for trace in traces]


@router.get(
    "/history/requests/{request_id}",
    response_model=HistoryRequestDetail,
    responses=HISTORY_DETAIL_RESPONSES,
)
def get_request_detail(
    request_id: UUID,
    request_tracer: Annotated[RequestTracer, Depends(get_request_tracer)],
    state_manager: Annotated[StateManager, Depends(get_state_manager)],
    req: Request = cast(Request, None),
):
    """
    Pobiera szczegóły requestu z pełną listą kroków.

    Args:
        request_id: UUID requestu
        request_tracer: RequestTracer injected via Depends

    Returns:
        Szczegółowe informacje o requestie wraz z timeline kroków

    Raises:
        HTTPException: 404 jeśli request nie istnieje
    """
    trace = request_tracer.get_trace(request_id)
    if trace is None:
        raise HTTPException(
            status_code=404, detail=f"Request {request_id} nie istnieje w historii"
        )

    duration = (
        (trace.finished_at - trace.created_at).total_seconds()
        if trace.finished_at
        else None
    )
    task = state_manager.get_task(request_id)
    if is_private_trace(trace, task) and not (
        req and allows_operator_conversation(req)
    ):
        raise HTTPException(404, "Request nie istnieje w historii")
    context = _extract_task_context(task)
    context_preview = _extract_context_preview(trace.steps)

    return HistoryRequestDetail(
        request_id=trace.request_id,
        prompt=trace.prompt,
        status=trace.status,
        session_id=trace.session_id,
        created_at=trace.created_at.isoformat(),
        finished_at=trace.finished_at.isoformat() if trace.finished_at else None,
        duration_seconds=duration,
        steps=_serialize_trace_steps(trace),
        llm_provider=trace.llm_provider,
        llm_model=trace.llm_model,
        llm_endpoint=trace.llm_endpoint,
        llm_config_hash=trace.llm_config_hash,
        llm_runtime_id=trace.llm_runtime_id,
        adapter_applied=trace.adapter_applied,
        adapter_id=trace.adapter_id,
        forced_tool=trace.forced_tool,
        forced_provider=trace.forced_provider,
        forced_intent=trace.forced_intent,
        first_token=context.get("first_token"),
        streaming=context.get("streaming"),
        context_preview=context_preview,
        generation_params=context.get("generation_params"),
        llm_runtime=context.get("llm_runtime"),
        routing_decision=context.get("routing_decision"),
        context_used=_serialize_context_used(task),
        error_code=trace.error_code,
        error_class=trace.error_class,
        error_message=trace.error_message,
        error_details=trace.error_details,
        error_stage=trace.error_stage,
        error_retryable=trace.error_retryable,
        result=task.result if task else None,
        feedback=trace.feedback,
    )
