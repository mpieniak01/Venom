"""Flows uses the same visibility boundary as history, plus strict keyset reads."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from urllib.parse import quote
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from venom_core.api.routes import queue, system_deps, workflow_executions
from venom_core.core.models import VenomTask
from venom_core.core.tracer import RequestTracer, TraceStatus, TraceStep

ROOT = "/api/v1/workflow/executions"
OPERATOR = {"sec-fetch-site": "same-origin"}
MIDNIGHT = datetime(2026, 12, 30, 23, tzinfo=timezone.utc)


@pytest.fixture
def flows(monkeypatch):
    tracer = RequestTracer()
    tasks = {}
    handles = {}
    state = SimpleNamespace(get_all_tasks=tasks.values, get_task=tasks.get)
    monkeypatch.setattr(system_deps, "get_state_manager", lambda: state)
    monkeypatch.setattr(system_deps, "get_request_tracer", lambda: tracer)
    monkeypatch.setattr(
        queue,
        "_orchestrator",
        SimpleNamespace(active_tasks=handles, state_manager=state),
    )
    monkeypatch.setattr(queue, "ensure_data_mutation_allowed", lambda _: None)
    app = FastAPI()
    app.include_router(workflow_executions.router)
    with TestClient(
        app, base_url="http://localhost", client=("127.0.0.1", 1)
    ) as client:
        yield client, tracer, tasks, handles


def test_visible_rows_only_before_paging_search_and_counts(flows):
    client, tracer, tasks, _ = flows
    public = tracer.create_trace(uuid4(), "Public")
    hidden = [tracer.create_trace(uuid4(), "Private", operator_only=True)]
    for visibility in ("private", "pending"):
        trace = tracer.create_trace(uuid4(), "Private")
        tasks[trace.request_id] = VenomTask(
            id=trace.request_id,
            content="Private",
            context_history={"operator_visibility": visibility},
        )
        hidden.append(trace)

    row = client.get(ROOT, params={"limit": 1})
    assert "no-store" in row.headers["cache-control"]
    assert row.json()["total"] == 1
    assert row.json()["counts"]["PENDING"] == 1
    assert row.json()["next_cursor"] is None
    assert row.json()["items"][0]["request_id"] == str(public.request_id)
    assert client.get(ROOT, headers={"X-Flow-Search": "Private"}).json()["total"] == 0
    assert client.get(ROOT, headers=OPERATOR).json()["total"] == 4

    missing = client.get(f"{ROOT}/{uuid4()}")
    assert missing.status_code == 404
    assert "no-store" in missing.headers["cache-control"]
    for trace in hidden:
        url = f"{ROOT}/{trace.request_id}"
        denied = client.get(url)
        assert denied.status_code == 404
        assert denied.json() == missing.json()
        assert client.get(url, headers=OPERATOR).json()["request_id"] == str(
            trace.request_id
        )
    assert client.get(f"{ROOT}/typo").status_code == 422


def test_full_range_ties_new_insert_search_and_cursor(flows):
    client, tracer, _, _ = flows
    for i in range(1, 1003):
        trace = tracer.create_trace(UUID(int=i), "Źródło danych" if i == 1 else "Flow")
        trace.created_at = MIDNIGHT
    latest = tracer.create_trace(uuid4(), "Done")
    latest.created_at = MIDNIGHT + timedelta(minutes=1)
    latest.status = TraceStatus.COMPLETED
    params = {"limit": 2, "status": "PENDING"}
    page = client.get(ROOT, params=params).json()
    assert page["total"] == 1002
    assert page["counts"]["COMPLETED"] == 1
    assert page["counts"]["PENDING"] == 1002
    assert [UUID(row["request_id"]).int for row in page["items"]] == [1002, 1001]
    tracer.create_trace(uuid4(), "Inserted").created_at = MIDNIGHT + timedelta(hours=1)
    page2 = client.get(ROOT, params={**params, "cursor": page["next_cursor"]}).json()
    assert [UUID(row["request_id"]).int for row in page2["items"]] == [1000, 999]
    for term in ("ŹRÓDŁO", str(UUID(int=1)).upper()):
        found = client.get(ROOT, headers={"X-Flow-Search": quote(term)}).json()
        assert found["total"] == 1
        assert found["items"][0]["request_id"] == str(UUID(int=1))


def test_half_open_range_and_outside_active_respect_visibility(flows):
    client, tracer, _, _ = flows
    before = tracer.create_trace(uuid4(), "before")
    before.created_at = MIDNIGHT - timedelta(seconds=1)
    private = tracer.create_trace(uuid4(), "private", operator_only=True)
    private.created_at = before.created_at
    tracer.create_trace(uuid4(), "inside").created_at = MIDNIGHT
    tracer.create_trace(uuid4(), "next day").created_at = MIDNIGHT + timedelta(days=1)
    params = {"from": "2026-12-31T00:00:00+01:00", "to": "2026-12-31T23:00:00Z"}
    data = client.get(ROOT, params=params).json()
    assert data["active_outside_range"] == 2
    assert data["total"] == 1
    assert data["items"][0]["title"] == "inside"
    assert (
        client.get(ROOT, params=params, headers=OPERATOR).json()["active_outside_range"]
        == 3
    )


@pytest.mark.parametrize(
    ("params", "header"),
    [
        ({"from": "2026-12-31T00:00:00"}, ""),
        ({"from": MIDNIGHT.isoformat(), "to": MIDNIGHT.isoformat()}, ""),
        ({"limit": 101}, ""),
        ({"status": "not-a-status"}, ""),
        ({"cursor": "bad"}, ""),
        ({"cursor": f"2026-12-31|{uuid4()}"}, ""),
        ({"cursor": f"{MIDNIGHT.isoformat()}|typo"}, ""),
        ({}, quote("ą" * 129)),
        ({}, "%ff"),
    ],
)
def test_invalid_filters(flows, params, header):
    client, *_ = flows
    assert (
        client.get(ROOT, params=params, headers={"X-Flow-Search": header}).status_code
        == 422
    )


@pytest.mark.parametrize(
    ("trace_status", "task_status", "reason", "expected", "stale"),
    [
        ("COMPLETED", None, None, "COMPLETED", False),
        ("LOST", None, None, "LOST", False),
        ("FUTURE", None, None, "UNKNOWN", False),
        ("PENDING", "PROCESSING", None, "PROCESSING", False),
        ("COMPLETED", "PROCESSING", None, "CONFLICT", False),
        ("FAILED", "COMPLETED", None, "CONFLICT", True),
        ("PROCESSING", "FAILED", "operator_abort", "ABORTED", True),
        ("FAILED", "FAILED", "session_cancel", "ABORTED", True),
        ("FAILED", None, "operator_abort", "ABORTED", False),
        ("FAILED", None, None, "FAILED", False),
    ],
)
def test_status_is_identical_in_list_and_detail(
    flows, trace_status, task_status, reason, expected, stale
):
    client, tracer, tasks, _ = flows
    request_id = uuid4()
    trace = tracer.create_trace(request_id, "operator_abort")
    trace.status = trace_status
    if task_status:
        tasks[request_id] = VenomTask(
            id=request_id, content="", status=task_status, termination_reason=reason
        )
    else:
        trace.termination_reason = reason
    data = client.get(ROOT, headers=OPERATOR).json()
    assert data["counts"][expected] == 1
    detail = client.get(f"{ROOT}/{request_id}", headers=OPERATOR).json()
    assert detail["display_status"] == data["items"][0]["display_status"] == expected
    assert detail["task_status"] == task_status
    assert detail["trace_status"] == trace_status
    assert detail["can_abort"] is False
    assert detail["trace_stale"] is stale


def test_abort_preview_tracks_live_handle_and_transport(flows, monkeypatch):
    client, tracer, tasks, handles = flows
    request_id = uuid4()
    url = f"{ROOT}/{request_id}"
    trace = tracer.create_trace(request_id, "Test")
    assert (
        client.get(url, headers=OPERATOR).json()["abort_block_reason"] == "missing_task"
    )
    tasks[request_id] = task = VenomTask(id=request_id, content="Test")
    assert client.get(url).json()["abort_block_reason"] == "access_denied"
    assert client.get(url, headers=OPERATOR).json()["can_abort"] is True
    task.status = "PROCESSING"
    assert client.get(url, headers=OPERATOR).json()["abort_block_reason"] == "no_handle"
    handles[request_id] = SimpleNamespace(done=lambda: False, cancelling=lambda: 0)
    active = client.get(url, headers=OPERATOR).json()
    assert active["can_abort"] is True
    assert active["task_id"] == str(request_id)
    trace.status = TraceStatus.COMPLETED
    assert client.get(url, headers=OPERATOR).json()["abort_block_reason"] == "conflict"
    trace.status = TraceStatus.PROCESSING
    monkeypatch.setattr(queue, "_orchestrator", None)
    assert (
        client.get(url, headers=OPERATOR).json()["abort_block_reason"]
        == "queue_unavailable"
    )


def test_projection_has_no_raw_context_results_credentials_or_endpoint(flows):
    client, tracer, _, _ = flows
    request_id = uuid4()
    trace = tracer.create_trace(request_id, "password=NEVER")
    trace.created_at = MIDNIGHT
    trace.finished_at = MIDNIGHT + timedelta(seconds=3)
    trace.error_details = {"stack": "NEVER"}
    trace.error_message = "Authorization: Bearer NEVER"
    trace.llm_runtime_id = "ollama@http://NEVER:1234"
    trace.llm_model = "model:3b"
    for action, details in (
        ("context_preview", "NEVER"),
        ("test", "token=NEVER"),
        ("route", '{"context": "NEVER"}'),
        ("future", "x" * 1000),
    ):
        trace.steps.append(
            TraceStep(
                component="Router", action=action, details=details, timestamp=MIDNIGHT
            )
        )
    assert client.get(ROOT, headers={"X-Flow-Search": "NEVER"}).json()["total"] == 0
    listing = client.get(ROOT)
    assert "NEVER" not in listing.text
    assert "steps" not in listing.json()["items"][0]
    detail = client.get(f"{ROOT}/{request_id}")
    assert "NEVER" not in detail.text
    assert "no-store" in detail.headers["cache-control"]
    data = detail.json()
    assert data["title"] == f"#{str(request_id)[:8]}"
    assert data["duration_seconds"] == 3
    assert data["llm_model"] == "model:3b"
    assert data["llm_runtime_id"].startswith("runtime-")
    assert [step["index"] for step in data["steps"]] == [0, 1, 2, 3]
    assert data["steps"][3]["action"] == "future"
    assert len(data["steps"][3]["details"]) == 320


def test_missing_sources_fail_closed(flows, monkeypatch):
    client, tracer, *_ = flows
    request_id = uuid4()
    tracer.create_trace(request_id, "Trace")
    url = f"{ROOT}/{request_id}"
    monkeypatch.setattr(system_deps, "get_state_manager", lambda: None)
    assert client.get(ROOT).status_code == 503
    assert client.get(url).status_code == 503
    assert (
        client.get(url, headers=OPERATOR).json()["abort_block_reason"]
        == "queue_unavailable"
    )
    assert client.get(ROOT, headers=OPERATOR).json()["total"] == 1
    monkeypatch.setattr(system_deps, "get_request_tracer", lambda: None)
    for endpoint in (ROOT, url):
        assert client.get(endpoint, headers=OPERATOR).status_code == 503
