from __future__ import annotations

import asyncio

import pytest
from fastapi import HTTPException

from venom_core.services import runtime_switch_gate as gate


@pytest.fixture(autouse=True)
def reset_runtime_switch_gate():
    with gate._STATE_LOCK:  # noqa: SLF001
        gate._STATE = gate._RuntimeSwitchGateState()  # noqa: SLF001
    yield
    with gate._STATE_LOCK:  # noqa: SLF001
        gate._STATE = gate._RuntimeSwitchGateState()  # noqa: SLF001


def test_runtime_request_guard_blocks_when_switch_is_active():
    snapshot = gate.begin_runtime_switch(
        source="ui",
        from_runtime="ollama",
        to_runtime="multi_runtime",
        reason="test",
    )

    async def _blocked():
        async with gate.runtime_request_guard(request_kind="simple_chat"):
            return None

    blocked_request = _blocked()
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(blocked_request)

    assert exc_info.value.status_code == 409
    assert exc_info.value.detail["code"] == "runtime_switch_in_progress"

    gate.finish_runtime_switch(switch_id=snapshot.switch_id)


@pytest.mark.asyncio
async def test_runtime_switch_waits_for_active_requests_to_drain():
    entered = asyncio.Event()
    release = asyncio.Event()

    async def _active_request():
        async with gate.runtime_request_guard(
            request_kind="voice_chat",
            provider="ollama",
            model="qwen3.5:latest",
        ):
            entered.set()
            await release.wait()

    task = asyncio.create_task(_active_request())
    await entered.wait()

    snapshot = gate.begin_runtime_switch(
        source="ui",
        from_runtime="ollama",
        to_runtime="multi_runtime",
        reason="test",
    )

    drain_task = asyncio.create_task(gate.wait_for_runtime_requests_to_drain())
    await asyncio.sleep(0.05)
    assert not drain_task.done()

    release.set()
    assert await drain_task is True

    gate.finish_runtime_switch(switch_id=snapshot.switch_id)
    await task


def test_finish_runtime_switch_ignores_mismatched_switch_id():
    snapshot = gate.begin_runtime_switch(
        source="ui",
        from_runtime="ollama",
        to_runtime="multi_runtime",
        reason="test",
    )

    gate.finish_runtime_switch(switch_id="different-switch-id")
    current = gate.get_runtime_switch_gate_snapshot()
    assert current.in_progress is True
    assert current.switch_id == snapshot.switch_id

    gate.finish_runtime_switch(switch_id=snapshot.switch_id)
    closed = gate.get_runtime_switch_gate_snapshot()
    assert closed.in_progress is False
    assert closed.switch_id is None


def test_get_snapshot_recovers_stale_switch_gate_without_active_requests(monkeypatch):
    with gate._STATE_LOCK:  # noqa: SLF001
        monkeypatch.setattr(
            gate,
            "_STATE",
            gate._RuntimeSwitchGateState(  # noqa: SLF001
                in_progress=True,
                active_requests=0,
                switch_id="stale-switch",
                source="ui",
                from_runtime="ollama",
                to_runtime="multi_runtime",
                started_at_utc="2000-01-01T00:00:00+00:00",
                drain_completed_at_utc="2000-01-01T00:00:00+00:00",
                reason="set_active_llm_server",
            ),
        )

    snapshot = gate.get_runtime_switch_gate_snapshot()

    assert snapshot.in_progress is False
    assert snapshot.switch_id is None


def test_get_snapshot_does_not_recover_without_drain_marker(monkeypatch):
    with gate._STATE_LOCK:  # noqa: SLF001
        monkeypatch.setattr(
            gate,
            "_STATE",
            gate._RuntimeSwitchGateState(  # noqa: SLF001
                in_progress=True,
                active_requests=0,
                switch_id="stale-switch",
                source="ui",
                from_runtime="ollama",
                to_runtime="multi_runtime",
                started_at_utc="2000-01-01T00:00:00+00:00",
                drain_completed_at_utc=None,
                reason="set_active_llm_server",
            ),
        )

    snapshot = gate.get_runtime_switch_gate_snapshot()

    assert snapshot.in_progress is True
    assert snapshot.switch_id == "stale-switch"


def test_parse_iso_utc_handles_invalid_and_naive_values():
    assert gate._parse_iso_utc(None) is None  # noqa: SLF001
    assert gate._parse_iso_utc("") is None  # noqa: SLF001
    assert gate._parse_iso_utc("not-a-date") is None  # noqa: SLF001

    parsed = gate._parse_iso_utc("2026-05-24T10:00:00")  # noqa: SLF001
    assert parsed is not None
    assert parsed.tzinfo is not None


@pytest.mark.asyncio
async def test_live_async_switch_is_not_recovered_as_stale(monkeypatch):
    owner = gate.begin_runtime_switch(
        source="ui", from_runtime="ollama", to_runtime="onnx"
    )
    try:
        with gate._STATE_LOCK:
            monkeypatch.setattr(
                gate._STATE, "started_at_utc", "2000-01-01T00:00:00+00:00"
            )
            monkeypatch.setattr(
                gate._STATE, "drain_completed_at_utc", "2000-01-01T00:00:00+00:00"
            )
        snapshot = gate.get_runtime_switch_gate_snapshot()
        assert snapshot.in_progress
        assert snapshot.switch_id == owner.switch_id
        with pytest.raises(HTTPException) as exc_info:
            gate.begin_runtime_switch(
                source="ui", from_runtime="onnx", to_runtime="vllm"
            )
        assert exc_info.value.status_code == 409
    finally:
        gate.finish_runtime_switch(switch_id=owner.switch_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("drained", [True, False])
async def test_abandoned_finished_async_owner_can_still_be_recovered(
    monkeypatch, drained
):
    async def abandoned_switch():
        return gate.begin_runtime_switch(
            source="ui", from_runtime="ollama", to_runtime="onnx"
        )

    task = asyncio.create_task(abandoned_switch())
    owner = await task
    try:
        with gate._STATE_LOCK:
            monkeypatch.setattr(
                gate._STATE, "started_at_utc", "2000-01-01T00:00:00+00:00"
            )
            monkeypatch.setattr(
                gate._STATE,
                "drain_completed_at_utc",
                "2000-01-01T00:00:00+00:00" if drained else None,
            )
        assert not gate.get_runtime_switch_gate_snapshot().in_progress
    finally:
        gate.finish_runtime_switch(switch_id=owner.switch_id)


@pytest.mark.asyncio
async def test_runtime_state_events_follow_switch_gate(monkeypatch):
    from venom_core.api.stream import connection_manager, event_broadcaster

    events = []

    async def capture(event_type, message, *, data):
        events.append((event_type, data["phase"]))

    monkeypatch.setattr(connection_manager, "active_connections", [object()])
    monkeypatch.setattr(event_broadcaster, "broadcast_event", capture)
    snapshot = gate.begin_runtime_switch(
        source="ui", from_runtime="ollama", to_runtime="multi_runtime"
    )
    gate.finish_runtime_switch(switch_id=snapshot.switch_id)
    await asyncio.sleep(0)
    assert events == [
        ("RUNTIME_STATE_CHANGED", "switching"),
        ("RUNTIME_STATE_CHANGED", "settled"),
    ]
