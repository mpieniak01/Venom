from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from venom_core.api.routes import feedback as feedback_routes


def _make_step(component: str, action: str, details: str | None = None):
    return SimpleNamespace(component=component, action=action, details=details)


def test_validate_feedback_payload_errors_and_success():
    task_id = uuid4()
    prepared_argument = feedback_routes.FeedbackRequest(task_id=task_id, rating="meh")
    with pytest.raises(HTTPException) as exc_rating:
        feedback_routes._validate_feedback_payload(prepared_argument)
    assert exc_rating.value.status_code == 400

    prepared_argument_2 = feedback_routes.FeedbackRequest(
        task_id=task_id, rating="down", comment="  "
    )
    with pytest.raises(HTTPException) as exc_comment:
        feedback_routes._validate_feedback_payload(prepared_argument_2)
    assert exc_comment.value.status_code == 400

    assert (
        feedback_routes._validate_feedback_payload(
            feedback_routes.FeedbackRequest(task_id=task_id, rating="up", comment=None)
        )
        == ""
    )


def test_extract_result_from_trace_parses_last_simple_mode_response():
    trace = SimpleNamespace(
        steps=[
            _make_step("Other", "response", details='{"response":"ignored"}'),
            _make_step("SimpleMode", "response", details="{bad json"),
            _make_step(
                "SimpleMode", "response", details=json.dumps({"response": "final"})
            ),
        ]
    )

    assert feedback_routes._extract_result_from_trace(trace) == "final"
    assert feedback_routes._extract_result_from_trace(None) == ""


def test_extract_result_from_trace_invalid_json_returns_empty():
    trace = SimpleNamespace(
        steps=[_make_step("SimpleMode", "response", details="{broken-json}")]
    )
    assert feedback_routes._extract_result_from_trace(trace) == ""


def test_resolve_feedback_context_from_task():
    task_id = uuid4()
    task = SimpleNamespace(
        content="prompt",
        result="result",
        context_history={
            "intent_debug": {"intent": "CHAT"},
            "tool_requirement": {"required": True},
        },
    )
    state = SimpleNamespace(get_task=lambda _task_id: task)

    prompt, result, intent, tool_required = feedback_routes._resolve_feedback_context(
        task_id, state
    )
    assert prompt == "prompt"
    assert result == "result"
    assert intent == "CHAT"
    assert tool_required is True


def test_resolve_feedback_context_from_trace_and_404(monkeypatch):
    task_id = uuid4()
    state = SimpleNamespace(get_task=lambda _task_id: None)

    trace = SimpleNamespace(prompt="trace prompt", steps=[])
    tracer = SimpleNamespace(get_trace=lambda _task_id: trace)
    monkeypatch.setattr(feedback_routes, "_request_tracer", tracer)

    prompt, result, intent, tool_required = feedback_routes._resolve_feedback_context(
        task_id, state
    )
    assert prompt == "trace prompt"
    assert result == ""
    assert intent is None
    assert tool_required is None

    monkeypatch.setattr(feedback_routes, "_request_tracer", None)
    with pytest.raises(HTTPException) as exc:
        feedback_routes._resolve_feedback_context(task_id, state)
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_submit_feedback_state_manager_missing():
    feedback_routes.set_dependencies(orchestrator=None, state_manager=None)
    payload = feedback_routes.FeedbackRequest(task_id=uuid4(), rating="up")

    with pytest.raises(HTTPException) as exc:
        await feedback_routes.submit_feedback(payload)
    assert exc.value.status_code == 503


@pytest.mark.asyncio
async def test_submit_feedback_save_error_returns_500(monkeypatch):
    task_id = uuid4()
    task = SimpleNamespace(
        id=task_id,
        content="prompt",
        result="result",
        context_history={},
    )
    state = SimpleNamespace(get_task=lambda _task_id: task)
    feedback_routes.set_dependencies(orchestrator=None, state_manager=state)

    def failing_save(*_args, **_kwargs):
        raise RuntimeError("disk error")

    monkeypatch.setattr(
        feedback_routes, "_save_jsonl_entry", AsyncMock(side_effect=failing_save)
    )

    payload = feedback_routes.FeedbackRequest(task_id=task_id, rating="up")
    with pytest.raises(HTTPException) as exc:
        await feedback_routes.submit_feedback(payload)
    assert exc.value.status_code == 500


@pytest.mark.asyncio
async def test_get_feedback_logs_limits_and_invalid_lines(tmp_path, monkeypatch):
    feedback_path = tmp_path / "feedback.jsonl"
    monkeypatch.setattr(feedback_routes, "FEEDBACK_LOG_PATH", feedback_path)

    feedback_path.write_text(
        "\n".join(
            [
                json.dumps({"task_id": "1", "rating": "up"}),
                "{invalid",
                json.dumps({"task_id": "2", "rating": "down"}),
            ]
        ),
        encoding="utf-8",
    )

    with pytest.raises(HTTPException) as exc:
        await feedback_routes.get_feedback_logs(limit=5, rating="bad")
    assert exc.value.status_code == 400

    up_only = await feedback_routes.get_feedback_logs(limit=999, rating="up")
    assert up_only.count == 1
    assert up_only.items[0]["rating"] == "up"

    none = await feedback_routes.get_feedback_logs(limit=0)
    assert hasattr(none, "count")


@pytest.mark.asyncio
async def test_submit_feedback_down_with_followup_error_and_metrics(monkeypatch):
    task_id = uuid4()
    task = SimpleNamespace(
        id=task_id, content="prompt", result="result", context_history={}
    )
    state = SimpleNamespace(get_task=lambda _task_id: task)

    class DummyOrchestrator:
        def submit_task(self, _request):
            raise RuntimeError("submit failed")

    class DummyCollector:
        def __init__(self):
            self.up = 0
            self.down = 0

        def increment_feedback_up(self):
            self.up += 1

        def increment_feedback_down(self):
            self.down += 1

    saved = []

    def fake_save(path, entry, _msg):
        saved.append((path, entry))

    monkeypatch.setattr(
        feedback_routes, "_save_jsonl_entry", AsyncMock(side_effect=fake_save)
    )
    collector = DummyCollector()
    monkeypatch.setattr(
        feedback_routes.metrics_module, "metrics_collector", collector, raising=False
    )
    feedback_routes.set_dependencies(
        orchestrator=DummyOrchestrator(), state_manager=state, request_tracer=None
    )

    payload = feedback_routes.FeedbackRequest(
        task_id=task_id, rating="down", comment="needs fix"
    )
    response = await feedback_routes.submit_feedback(payload)
    assert response.status == "ok"
    assert response.follow_up_task_id is None
    assert collector.down == 1
    assert saved


@pytest.mark.asyncio
async def test_submit_feedback_up_hidden_prompt_save_error(monkeypatch):
    task_id = uuid4()
    task = SimpleNamespace(
        id=task_id,
        content="prompt",
        result="result",
        context_history={"intent_debug": {"intent": "CHAT"}},
    )
    state = SimpleNamespace(get_task=lambda _task_id: task)
    calls = {"count": 0}

    def fake_save(path, entry, _msg):
        calls["count"] += 1
        if calls["count"] == 2:
            raise RuntimeError("hidden save failed")

    monkeypatch.setattr(
        feedback_routes, "_save_jsonl_entry", AsyncMock(side_effect=fake_save)
    )
    monkeypatch.setattr(
        feedback_routes.metrics_module, "metrics_collector", None, raising=False
    )
    feedback_routes.set_dependencies(
        orchestrator=None, state_manager=state, request_tracer=None
    )

    payload = feedback_routes.FeedbackRequest(task_id=task_id, rating="up")
    response = await feedback_routes.submit_feedback(payload)
    assert response.status == "ok"
    assert calls["count"] == 2


@pytest.mark.asyncio
async def test_private_provider_feedback_does_not_enter_learning_or_public_logs(
    tmp_path, monkeypatch
):
    from venom_core.core.models import VenomTask
    from venom_core.core.tracer import RequestTracer

    pending = VenomTask(
        content="pending question",
        context_history={"operator_visibility": "pending"},
    )
    legacy = VenomTask(
        content="legacy private",
        context_history={
            "response_source": "conversation_provider",
            "operator_response": True,
        },
    )
    tracer = RequestTracer()
    orphan = tracer.create_trace(uuid4(), "private trace", operator_only=True)
    state = SimpleNamespace(get_task={pending.id: pending, legacy.id: legacy}.get)
    orchestrator = SimpleNamespace(submit_task=AsyncMock())
    path = tmp_path / "feedback.jsonl"
    hidden = tmp_path / "hidden.jsonl"
    monkeypatch.setattr(feedback_routes, "_state_manager", state)
    monkeypatch.setattr(feedback_routes, "_request_tracer", tracer)
    monkeypatch.setattr(feedback_routes, "_orchestrator", orchestrator)
    monkeypatch.setattr(feedback_routes, "FEEDBACK_LOG_PATH", path)
    monkeypatch.setattr(feedback_routes, "HIDDEN_PROMPT_LOG_PATH", hidden)

    task_ids = (pending.id, legacy.id, orphan.request_id)
    for task_id in task_ids:
        for rating in ("up", "down"):
            payload = feedback_routes.FeedbackRequest(
                task_id=task_id, rating=rating, comment="review"
            )
            with pytest.raises(HTTPException) as exc:
                await feedback_routes.submit_feedback(payload)
            assert exc.value.status_code == 404

    orchestrator.submit_task.assert_not_awaited()
    assert not path.exists()
    assert not hidden.exists()
    public_id = uuid4()
    path.write_text(
        "\n".join(
            json.dumps({"task_id": str(task_id), "rating": "up"})
            for task_id in (public_id, *task_ids)
        )
    )
    logs = await feedback_routes.get_feedback_logs(limit=1)
    assert logs.count == 1
    assert logs.items[0]["task_id"] == str(public_id)
