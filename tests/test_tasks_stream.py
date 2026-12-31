"""Testy integracyjne dla strumienia `/api/v1/tasks/{id}/stream`."""

import json
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from venom_core.api import dependencies as api_deps
from venom_core.core.models import TaskStatus, VenomTask
from venom_core.main import app


class DummyStateManager:
    """Minimalny StateManager na potrzeby testów SSE."""

    def __init__(self, tasks):
        self._tasks = tasks

    def get_task(self, task_id):
        return self._tasks.get(task_id)

    def get_all_tasks(self):
        return list(self._tasks.values())


@pytest.fixture
def streaming_client():
    """Konfiguruje FastAPI TestClient z podstawionym StateManagerem."""

    task_id = uuid4()
    task = VenomTask(
        id=task_id,
        content="Diagnostyka SSE",
        status=TaskStatus.COMPLETED,
        logs=["Plan wykonany", "Raport wygenerowany"],
        result="Gotowe",
    )
    state_manager = DummyStateManager({task_id: task})

    api_deps.set_state_manager(state_manager)
    client = TestClient(app)

    try:
        yield client, task_id
    finally:
        api_deps.set_state_manager(DummyStateManager({}))


def test_task_stream_emits_update_and_finished(streaming_client):
    client, task_id = streaming_client

    with client.stream("GET", f"/api/v1/tasks/{task_id}/stream") as response:
        assert response.status_code == 200
        payload = "".join(list(response.iter_text()))

    lines = [line for line in payload.splitlines() if line.strip()]
    assert lines[0] == "event:task_update"
    update_payload = json.loads(lines[1].removeprefix("data:"))
    assert update_payload["status"] == TaskStatus.COMPLETED.value
    assert update_payload["logs"] == ["Plan wykonany", "Raport wygenerowany"]
    assert update_payload["result"] == "Gotowe"

    assert lines[2] == "event:task_finished"
    finished_payload = json.loads(lines[3].removeprefix("data:"))
    assert finished_payload["status"] == TaskStatus.COMPLETED.value
    assert finished_payload["result"] == "Gotowe"


@pytest.mark.parametrize("forced_intent", [None, "COMPLEX_PLANNING"])
def test_onnx_task_submission_preserves_orchestrator_contract(
    monkeypatch, forced_intent
):
    """Normal/Complex must not enter a provider-specific native generation pool."""
    from unittest.mock import AsyncMock

    from fastapi import FastAPI

    from venom_core.api.routes import tasks as routes
    from venom_core.api.schemas.tasks import TaskResponse
    from venom_core.config import SETTINGS
    from venom_core.services.llm_runtime_selection import get_active_llm_runtime

    monkeypatch.setattr(SETTINGS, "LLM_SERVICE_TYPE", "onnx")
    monkeypatch.setattr(SETTINGS, "ACTIVE_LLM_SERVER", "onnx")
    monkeypatch.setattr(SETTINGS, "ONNX_LLM_ENABLED", True)
    monkeypatch.setattr(SETTINGS, "ONNX_LLM_ENDPOINT", "http://127.0.0.1:8068/v1")
    assert get_active_llm_runtime().provider == "onnx"
    expected = TaskResponse(task_id=uuid4(), status=TaskStatus.PENDING.value)
    orchestrator = type("OrchestratorFixture", (), {})()
    orchestrator.submit_task = AsyncMock(return_value=expected)
    isolated_app = FastAPI()
    isolated_app.include_router(routes.router)
    isolated_app.dependency_overrides[api_deps.get_orchestrator] = lambda: orchestrator
    payload = {
        "content": "Explain one byte",
        "session_id": "onnx-session",
        "store_knowledge": False,
    }
    if forced_intent:
        payload["forced_intent"] = forced_intent
    with TestClient(isolated_app) as client:
        response = client.post("/api/v1/tasks", json=payload)
    assert response.status_code == 201, response.text
    assert response.json()["task_id"] == str(expected.task_id)
    orchestrator.submit_task.assert_awaited_once()
    submitted = orchestrator.submit_task.await_args.args[0]
    assert submitted.forced_intent == forced_intent
    assert submitted.session_id == "onnx-session"
    assert submitted.store_knowledge is False


def test_private_provider_task_requires_operator_transport(monkeypatch):
    from fastapi import FastAPI

    from venom_core.api.routes import tasks as routes

    private = VenomTask(
        content="Gdzie jest laptop?",
        result="Salon",
        status=TaskStatus.COMPLETED,
        context_history={
            "response_source": "conversation_provider",
            "operator_response": True,
        },
    )
    ordinary = VenomTask(content="public", status=TaskStatus.COMPLETED)
    state = DummyStateManager({private.id: private, ordinary.id: ordinary})
    isolated = FastAPI()
    isolated.include_router(routes.router)
    isolated.dependency_overrides[api_deps.get_state_manager] = lambda: state
    client = TestClient(isolated)
    monkeypatch.setattr(routes, "allows_operator_conversation", lambda _: False)
    assert client.get(f"/api/v1/tasks/{private.id}").status_code == 404
    assert client.get(f"/api/v1/tasks/{private.id}/stream").status_code == 404
    assert [row["id"] for row in client.get("/api/v1/tasks").json()] == [
        str(ordinary.id)
    ]
    monkeypatch.setattr(routes, "allows_operator_conversation", lambda _: True)
    assert client.get(f"/api/v1/tasks/{private.id}").json()["result"] == "Salon"
    assert "Salon" in client.get(f"/api/v1/tasks/{private.id}/stream").text
    assert len(client.get("/api/v1/tasks").json()) == 2


def test_private_trace_history_filters_before_pagination(monkeypatch):
    from fastapi import FastAPI

    from venom_core.api.routes import flow
    from venom_core.api.routes import tasks as routes
    from venom_core.core.tracer import RequestTracer, TraceStatus

    tracer = RequestTracer()
    older = tracer.create_trace(uuid4(), "older public")
    legacy = tracer.create_trace(uuid4(), "legacy private")
    latest = tracer.create_trace(uuid4(), "latest public")
    pending = tracer.create_trace(uuid4(), "pending private", operator_only=True)
    orphan = tracer.create_trace(uuid4(), "orphan private", operator_only=True)
    for trace in (older, legacy, latest, orphan):
        tracer.update_status(trace.request_id, TraceStatus.COMPLETED)
    legacy_task = VenomTask(
        id=legacy.request_id,
        content=legacy.prompt,
        context_history={
            "response_source": "conversation_provider",
            "operator_response": True,
        },
    )
    pending_task = VenomTask(
        id=pending.request_id,
        content=pending.prompt,
        context_history={"operator_visibility": "pending"},
    )
    state = DummyStateManager(
        {legacy_task.id: legacy_task, pending_task.id: pending_task}
    )
    isolated = FastAPI()
    isolated.include_router(routes.router)
    isolated.include_router(flow.router)
    isolated.dependency_overrides[api_deps.get_state_manager] = lambda: state
    isolated.dependency_overrides[api_deps.get_request_tracer] = lambda: tracer
    monkeypatch.setattr(flow, "_get_request_tracer", lambda: tracer)
    monkeypatch.setattr(flow.system_deps, "get_state_manager", lambda: state)
    monkeypatch.setattr(routes, "allows_operator_conversation", lambda _: False)
    monkeypatch.setattr(flow, "allows_operator_conversation", lambda _: False)
    client = TestClient(isolated)

    for offset, expected in enumerate((latest, older)):
        payload = client.get(
            "/api/v1/history/requests", params={"limit": 1, "offset": offset}
        )
        assert payload.status_code == 200
        assert [row["request_id"] for row in payload.json()] == [
            str(expected.request_id)
        ]
    assert (
        client.get("/api/v1/history/requests", params={"status": "PENDING"}).json()
        == []
    )
    for trace in (legacy, pending, orphan):
        assert (
            client.get(f"/api/v1/history/requests/{trace.request_id}").status_code
            == 404
        )
        assert client.get(f"/api/v1/flow/{trace.request_id}").status_code == 404
    assert client.get(f"/api/v1/tasks/{pending_task.id}").status_code == 404
    assert client.get(f"/api/v1/tasks/{pending_task.id}/stream").status_code == 404

    monkeypatch.setattr(routes, "allows_operator_conversation", lambda _: True)
    monkeypatch.setattr(flow, "allows_operator_conversation", lambda _: True)
    assert len(client.get("/api/v1/history/requests").json()) == 5
    assert (
        client.get(f"/api/v1/history/requests/{orphan.request_id}").status_code == 200
    )
    assert client.get(f"/api/v1/flow/{orphan.request_id}").status_code == 200


@pytest.mark.asyncio
async def test_operator_pending_task_is_private_during_provider_call(
    tmp_path, monkeypatch
):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    from venom_core.core.models import TaskRequest
    from venom_core.core.orchestrator import orchestrator_dispatch as dispatch
    from venom_core.core.orchestrator.orchestrator_events import broadcast_event
    from venom_core.core.orchestrator.orchestrator_submit import _init_request_trace
    from venom_core.core.orchestrator.session_handler import SessionHandler
    from venom_core.core.state_manager import StateManager
    from venom_core.core.tracer import RequestTracer
    from venom_core.services import conversation_providers
    from venom_core.services.private_conversation import public_history
    from venom_core.services.session_store import SessionStore
    from venom_core.services.task_visibility import is_private_task

    state = StateManager(str(tmp_path / "state.json"))
    trace_file = tmp_path / "trace.json"
    tracer = RequestTracer(trace_file_path=str(trace_file))
    store = SessionStore(str(tmp_path / "sessions.json"))
    session_handler = SessionHandler(state, Mock(), session_store=store)
    request = TaskRequest(content="Gdzie jest laptop?", session_id="room")
    request._conversation_operator_access = True
    task = state.create_task(request.content, operator_pending=True)
    entered, finish = asyncio.Event(), asyncio.Event()

    async def provider(*args):
        entered.set()
        await finish.wait()
        return "Laptop jest w salonie"

    monkeypatch.setattr(dispatch, "_conversation_provider_response", provider)
    monkeypatch.setattr(
        dispatch,
        "get_active_llm_runtime",
        lambda: SimpleNamespace(provider="multi_runtime"),
    )
    event_client = SimpleNamespace(broadcast=AsyncMock())
    orch = SimpleNamespace(
        state_manager=state,
        request_tracer=tracer,
        event_client=event_client,
        streaming_handler=SimpleNamespace(create_stream_callback=lambda _: Mock()),
        _append_session_history=session_handler.append_session_history,
    )
    _init_request_trace(orch, task, request, {})
    turn = conversation_providers.create_conversation_context(
        "chat", operator_access=True
    )
    with conversation_providers.conversation_turn(turn):
        running = asyncio.create_task(
            dispatch._execute_with_stream_callback(
                orch, task.id, "GENERAL_CHAT", request.content, request
            )
        )
        await asyncio.wait_for(entered.wait(), 1)
        assert is_private_task(state.get_task(task.id))
        assert tracer.get_trace(task.id).operator_only is True
        assert store.get_history("room") == []
        await broadcast_event(
            orch, "TASK_CREATED", request.content, data={"task_id": str(task.id)}
        )
        event_client.broadcast.assert_not_awaited()
        finish.set()
        assert await running == "Laptop jest w salonie"
    assert is_private_task(state.get_task(task.id))
    assert store.get_history("room")[0]["response_source"] == "conversation_provider"
    assert public_history(store.get_history("room")) == []
    await state.shutdown()
    await tracer.shutdown()
    reloaded = RequestTracer(trace_file_path=str(trace_file))
    assert reloaded.get_trace(task.id).operator_only is True
    assert reloaded.get_all_traces(public_only=True) == []


@pytest.mark.asyncio
async def test_pending_ordinary_operator_task_releases_before_model(
    tmp_path, monkeypatch
):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    from venom_core.core.models import TaskRequest
    from venom_core.core.orchestrator import orchestrator_dispatch as dispatch
    from venom_core.core.orchestrator.session_handler import SessionHandler
    from venom_core.core.state_manager import StateManager
    from venom_core.core.tracer import RequestTracer
    from venom_core.services.session_store import SessionStore
    from venom_core.services.task_visibility import is_private_task

    state = StateManager(str(tmp_path / "state.json"))
    tracer = RequestTracer()
    store = SessionStore(str(tmp_path / "sessions.json"))
    session_handler = SessionHandler(state, Mock(), session_store=store)
    request = TaskRequest(content="Ordinary chat", session_id="public")
    request._conversation_operator_access = True
    task = state.create_task(request.content, operator_pending=True)
    tracer.create_trace(task.id, request.content, operator_only=True)

    async def execute(*args, **kwargs):
        assert not is_private_task(state.get_task(task.id))
        assert trace.operator_only is False
        assert store.get_history("public")[0]["content"] == request.content
        assert "response_source" not in store.get_history("public")[0]
        return "answer"

    trace = tracer.get_trace(task.id)
    monkeypatch.setattr(
        dispatch, "_conversation_provider_response", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(
        dispatch, "ExecutionStrategy", lambda _: SimpleNamespace(execute=execute)
    )
    monkeypatch.setattr(
        dispatch,
        "get_active_llm_runtime",
        lambda: SimpleNamespace(provider="multi_runtime"),
    )
    orch = SimpleNamespace(
        state_manager=state,
        request_tracer=tracer,
        _broadcast_event=AsyncMock(),
        _append_session_history=session_handler.append_session_history,
    )
    result = await dispatch._execute_with_stream_callback(
        orch,
        task.id,
        "GENERAL_CHAT",
        request.content,
        request,
    )
    assert result == "answer"
    orch._broadcast_event.assert_awaited_once()
    assert orch._broadcast_event.await_args.kwargs["event_type"] == "TASK_CREATED"
    await state.shutdown()
