"""Queue and trace invariants for the single-task operator action."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from venom_core.api.routes import queue
from venom_core.api.schemas.tasks import TaskRequest
from venom_core.config import SETTINGS
from venom_core.core.models import TaskStatus
from venom_core.core.orchestrator.orchestrator_submit import (
    run_task_fastpath,
    run_task_with_queue,
)
from venom_core.core.queue_manager import QueueManager
from venom_core.core.state_manager import StateManager
from venom_core.core.tracer import RequestTracer, TraceStatus
from venom_core.services.chat_tasks import cancel_session_task


@pytest.fixture
def job(monkeypatch, tmp_path):
    state = StateManager(str(tmp_path / "state.json"))
    tracer = RequestTracer()
    monkeypatch.setattr(state, "_schedule_save", Mock())
    monkeypatch.setattr(tracer, "_schedule_save", Mock())
    task = state.create_task("test")
    trace = tracer.create_trace(task.id, task.content)
    manager = QueueManager(state, request_tracer=tracer)
    monkeypatch.setattr(queue, "_orchestrator", manager)
    monkeypatch.setattr(SETTINGS, "ENVIRONMENT_ROLE", "dev")
    return manager, task, trace


def preview(task, trace, *, origin="http://localhost"):
    req = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/",
            "client": ("127.0.0.1", 1),
            "headers": [(b"host", b"localhost"), (b"origin", origin.encode())],
        }
    )
    return queue.get_abort_block_reason(req, trace, task)


def test_private_task_access_policy_and_http_abort(job, monkeypatch):
    manager, task, trace = job
    app = FastAPI()
    app.include_router(queue.router)
    task.context_history["operator_visibility"] = "pending"
    trace.operator_only = True
    post = f"/api/v1/queue/task/{task.id}/abort"
    manager.event_broadcaster = AsyncMock()
    assert preview(task, trace, origin="http://foreign") == "access_denied"
    with TestClient(
        app, base_url="http://localhost", client=("192.0.2.1", 1)
    ) as remote:
        for path in (post, f"/api/v1/queue/task/{uuid4()}/abort"):
            assert (
                remote.post(path, headers={"origin": "http://localhost"}).status_code
                == 403
            )
    with TestClient(
        app, base_url="http://localhost", client=("127.0.0.1", 1)
    ) as client:
        assert client.post(post).status_code == 403
        assert (
            client.post(post, headers={"origin": "http://foreign"}).status_code == 403
        )
        client.headers["origin"] = "http://localhost"
        monkeypatch.setattr(SETTINGS, "ENVIRONMENT_ROLE", "preprod")
        monkeypatch.setattr(SETTINGS, "ALLOW_DATA_MUTATION", False)
        assert preview(task, trace) == "access_denied"
        assert client.post(post).status_code == 403
        assert task.status == TaskStatus.PENDING
        monkeypatch.setattr(SETTINGS, "ALLOW_DATA_MUTATION", True)
        assert preview(task, trace) is None
        assert client.post(post).json()["success"] is True
        assert client.post(post).status_code == 404
        assert preview(task, trace) == "not_active"
    assert trace.status == task.status == TaskStatus.FAILED
    assert trace.termination_reason == task.termination_reason == "operator_abort"
    assert trace.finished_at
    manager.event_broadcaster.broadcast_event.assert_not_awaited()


@pytest.mark.asyncio
async def test_live_handle_and_trace_required_for_processing(job, monkeypatch):
    manager, task, trace = job
    monkeypatch.setattr(queue, "_orchestrator", None)
    assert preview(task, trace) == "queue_unavailable"
    monkeypatch.setattr(queue, "_orchestrator", manager)
    assert preview(None, trace) == "missing_task"
    task.status = TaskStatus.PROCESSING
    assert preview(task, trace) == "no_handle"
    assert not (await manager.abort_task(task.id))["success"]
    handle = asyncio.create_task(asyncio.sleep(0))
    await handle
    manager.active_tasks[task.id] = handle
    assert preview(task, trace) == "no_handle"
    assert not (await manager.abort_task(task.id))["success"]
    for status in (TraceStatus.COMPLETED, TraceStatus.FAILED, TraceStatus.LOST):
        trace.status = status
        assert preview(task, trace) == "conflict"
        assert not (await manager.abort_task(task.id))["success"]
    assert task.status == TaskStatus.PROCESSING and task.termination_reason is None


@pytest.mark.asyncio
@pytest.mark.parametrize("runner", [run_task_fastpath, run_task_with_queue])
async def test_abort_while_running_is_final_and_leaves_other_work_untouched(
    job, runner
):
    manager, task, trace = job
    state = manager.state_manager
    other = state.create_task("other")
    started = asyncio.Event()
    manager.event_broadcaster = AsyncMock()

    async def work(task_id, request, **kwargs):
        task.status = TaskStatus.PROCESSING
        trace.status = TraceStatus.PROCESSING
        task.result = "partial"
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            # Even a late completion and stream fragment must not win.
            await state.update_status(task_id, TaskStatus.COMPLETED, "late")
            state.update_partial_result(task_id, "late")
            manager.request_tracer.update_status(task_id, TraceStatus.COMPLETED)
            manager.request_tracer.add_step(task_id, "System", "complete")

    orch = SimpleNamespace(state_manager=state, task_manager=manager, _run_task=work)
    active = asyncio.create_task(runner(orch, task.id, TaskRequest(content="test")))
    await asyncio.wait_for(started.wait(), timeout=2)
    assert preview(task, trace) is None
    results = await asyncio.gather(
        manager.abort_task(task.id), manager.abort_task(task.id)
    )
    assert sum(result["success"] for result in results) == 1
    with pytest.raises(asyncio.CancelledError):
        await active
    manager.request_tracer._check_lost_requests()
    assert trace.status == task.status == TaskStatus.FAILED
    assert trace.termination_reason == "operator_abort"
    assert task.result == "partial"
    assert not trace.steps
    assert other.status == TaskStatus.PENDING
    assert task.id not in manager.active_tasks
    manager.event_broadcaster.broadcast_event.assert_awaited_once()


@pytest.mark.asyncio
async def test_completed_while_waiting_for_abort_keeps_its_result(job):
    manager, task, trace = job
    async with manager._queue_lock:
        stop = asyncio.create_task(manager.abort_task(task.id))
        await asyncio.sleep(0)
        task.status = TaskStatus.COMPLETED
        task.result = "finished"
        manager.request_tracer.update_status(task.id, TraceStatus.COMPLETED)
    assert not (await stop)["success"]
    assert trace.status == task.status == TaskStatus.COMPLETED
    assert trace.termination_reason is None and task.termination_reason is None
    assert task.result == "finished"


@pytest.mark.asyncio
async def test_session_owner_rechecked_after_lock_and_kept_separate(job):
    manager, task, trace = job
    task.context_history["session"] = {"session_id": "one"}
    async with manager._queue_lock:
        stop = asyncio.create_task(manager.abort_task(task.id, session_id="one"))
        await asyncio.sleep(0)
        task.context_history["session"]["session_id"] = "two"
    assert not (await stop)["success"]
    assert task.status == TaskStatus.PENDING
    assert await cancel_session_task(task.id, "two", manager) == "cancelled"
    assert task.termination_reason == trace.termination_reason == "session_cancel"


@pytest.mark.asyncio
async def test_transient_trace_failure_retries_sync_only(job, monkeypatch):
    manager, task, trace = job
    tracer = manager.request_tracer
    record = tracer.record_termination
    calls = []

    def fail_once(task_id, reason):
        assert not manager._queue_lock.locked()
        calls.append(task_id)
        if len(calls) == 1:
            raise OSError("trace temporarily unavailable")
        record(task_id, reason)

    monkeypatch.setattr(tracer, "record_termination", fail_once)
    assert (await manager.abort_task(task.id))["success"]
    assert task.status == TaskStatus.FAILED
    assert trace.status == TraceStatus.PENDING
    await asyncio.sleep(0)
    assert calls == [task.id, task.id]
    assert len(task.logs) == 1
    assert trace.termination_reason == task.termination_reason == "operator_abort"


@pytest.mark.asyncio
async def test_termination_roundtrip_and_legacy_snapshot(tmp_path):
    state_file = str(tmp_path / "state.json")
    trace_file = str(tmp_path / "trace.json")
    state = StateManager(state_file)
    tracer = RequestTracer(trace_file_path=trace_file)
    task = state.create_task("pending")
    tracer._load_traces_from_data([{"request_id": str(task.id), "prompt": "legacy"}])
    assert tracer.get_trace(task.id).termination_reason is None
    tracer.add_step(task.id, "User", "submit")
    tracer.set_feedback(task.id, {"private": True})
    tracer.set_error_metadata(task.id, {"error_details": {"private": True}})
    assert not tracer.snapshot_executions()[0].steps
    assert not tracer.snapshot_executions(uuid4())
    detail = tracer.snapshot_executions(task.id)[0]
    tracer.add_step(task.id, "Router", "pick")
    assert len(detail.steps) == 1
    assert detail.feedback is None and detail.error_details is None
    manager = QueueManager(state, request_tracer=tracer)
    assert (await manager.abort_task(task.id))["success"]
    await asyncio.gather(tracer.shutdown(), state.shutdown())
    restored = RequestTracer(trace_file_path=trace_file).get_trace(task.id)
    assert restored.status == TraceStatus.FAILED
    assert restored.termination_reason == "operator_abort"
    assert (
        StateManager(state_file).get_task(task.id).termination_reason
        == "operator_abort"
    )
