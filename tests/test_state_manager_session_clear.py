from uuid import UUID

import pytest

from venom_core.core.models import TaskStatus
from venom_core.core.state_manager import StateManager
from venom_core.core.tracer import RequestTracer, TraceStatus


def test_clear_session_context_resets_only_matching_session():
    state_manager = StateManager()

    task_a = state_manager.create_task("foo")
    task_b = state_manager.create_task("bar")

    task_a.context_history = {
        "session": {"session_id": "s1"},
        "session_history": ["u1", "a1"],
        "session_history_full": ["u1", "a1"],
        "session_summary": "sum-1",
    }
    task_b.context_history = {
        "session": {"session_id": "s2"},
        "session_history": ["u2"],
        "session_history_full": ["u2"],
        "session_summary": "sum-2",
    }

    updated = state_manager.clear_session_context("s1")
    assert updated == 1

    ctx_a = state_manager.get_task(UUID(str(task_a.id))).context_history
    assert ctx_a["session"] == {"session_id": "s1"}
    assert ctx_a["session_history"] == []
    assert ctx_a["session_history_full"] == []
    assert ctx_a["session_summary"] is None

    ctx_b = state_manager.get_task(UUID(str(task_b.id))).context_history
    assert ctx_b["session_history"] == ["u2"]
    assert ctx_b["session_summary"] == "sum-2"


def test_update_context_merges_nested_dict_and_removes_none_values():
    state_manager = StateManager()
    task = state_manager.create_task("ctx")
    task.context_history = {"meta": {"a": 1, "b": 2}, "flag": True}

    state_manager.update_context(
        UUID(str(task.id)),
        {"meta": {"b": None, "c": 3}, "flag": None, "new": "x"},
    )

    ctx = state_manager.get_task(UUID(str(task.id))).context_history
    assert ctx["meta"] == {"a": 1, "c": 3}
    assert "flag" not in ctx
    assert ctx["new"] == "x"


@pytest.mark.asyncio
async def test_restart_recovers_interrupted_tasks_and_preserves_completed(tmp_path):
    path = str(tmp_path / "state.json")
    state = StateManager(path)
    trace_path = str(tmp_path / "traces.json")
    tracer = RequestTracer(trace_file_path=trace_path)
    pending = state.create_task("pending")
    processing = state.create_task("processing")
    completed = state.create_task("completed")
    for task in (pending, processing, completed):
        tracer.create_trace(task.id, task.content)
    tracer.update_status(processing.id, TraceStatus.PROCESSING)
    tracer.update_status(completed.id, TraceStatus.COMPLETED)
    state.update_context(
        processing.id, {"llm_runtime": {"status": "processing", "model": "gemma"}}
    )
    await state.update_status(processing.id, TaskStatus.PROCESSING, result="partial")
    await state.update_status(completed.id, TaskStatus.COMPLETED, result="answer")
    await state.shutdown()
    await tracer.shutdown()

    recovered = StateManager(path)
    recovered_tracer = RequestTracer(trace_file_path=trace_path)
    assert await recovered.recover_interrupted_tasks() == 2
    # Trace reconciliation also works if a restart interrupted the prior recovery.
    assert await recovered.recover_interrupted_tasks(recovered_tracer) == 0
    assert await recovered.recover_interrupted_tasks(recovered_tracer) == 0
    await recovered_tracer.shutdown()
    restored_tracer = RequestTracer(trace_file_path=trace_path)
    for task in (pending, processing):
        trace = restored_tracer.get_trace(task.id)
        assert trace.status == TraceStatus.FAILED
        assert trace.termination_reason == "backend_restarted"
    assert restored_tracer.get_trace(completed.id).status == TraceStatus.COMPLETED
    restored = StateManager(path)
    for task in (pending, processing):
        actual = restored.get_task(task.id)
        assert actual.status == TaskStatus.FAILED
        assert actual.termination_reason == "backend_restarted"
    assert restored.get_task(processing.id).result == "partial"
    assert restored.get_task(processing.id).context_history["llm_runtime"] == {
        "status": "error",
        "model": "gemma",
        "error": "backend_restarted",
    }
    assert restored.get_task(completed.id).status == TaskStatus.COMPLETED
    assert restored.get_task(completed.id).result == "answer"
