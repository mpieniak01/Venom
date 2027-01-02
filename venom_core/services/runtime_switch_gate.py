"""Global gate for runtime switch drain / request blocking.

The switch flow needs a single source of truth for whether new runtime-bound
requests may start. This module keeps a small in-memory gate that:

- rejects new requests while a switch is in progress,
- tracks active runtime-bound requests so switch can wait for drain,
- exposes a read-only status snapshot for diagnostics.
"""

from __future__ import annotations

import asyncio
import threading
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, AsyncIterator
from uuid import uuid4

from fastapi import HTTPException

from venom_core.services.runtime_admission import get_runtime_admission
from venom_core.utils.logger import get_logger

logger = get_logger(__name__)

_HTTP_409_RUNTIME_SWITCH_IN_PROGRESS = 409
_DRAIN_TIMEOUT_SECONDS = 30.0
_DRAIN_POLL_INTERVAL_SECONDS = 0.05
_STALE_SWITCH_SECONDS = 90.0


@dataclass(frozen=True)
class RuntimeSwitchGateSnapshot:
    in_progress: bool
    active_requests: int
    switch_id: str | None
    source: str | None
    from_runtime: str | None
    to_runtime: str | None
    started_at_utc: str | None
    reason: str | None


@dataclass
class _RuntimeSwitchGateState:
    in_progress: bool = False
    active_requests: int = 0
    switch_id: str | None = None
    source: str | None = None
    from_runtime: str | None = None
    to_runtime: str | None = None
    started_at_utc: str | None = None
    drain_completed_at_utc: str | None = None
    reason: str | None = None
    owner_task: asyncio.Task[Any] | None = None


_STATE_LOCK = threading.Lock()
_STATE = _RuntimeSwitchGateState()
_EVENT_TASKS: set[asyncio.Task[None]] = set()


def publish_runtime_state_change(phase: str) -> None:
    """Notify panels after the runtime state changes, without blocking the switch."""
    from venom_core.api.stream import EventType, connection_manager, event_broadcaster

    if not connection_manager.active_connections:
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return

    async def publish() -> None:
        try:
            await event_broadcaster.broadcast_event(
                EventType.RUNTIME_STATE_CHANGED,
                "Runtime state changed",
                data={"phase": phase},
            )
        except Exception:
            logger.exception("Could not publish runtime state change")

    task = loop.create_task(publish())
    _EVENT_TASKS.add(task)
    task.add_done_callback(_EVENT_TASKS.discard)


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _snapshot_unlocked() -> RuntimeSwitchGateSnapshot:
    return RuntimeSwitchGateSnapshot(
        in_progress=_STATE.in_progress,
        active_requests=_STATE.active_requests,
        switch_id=_STATE.switch_id,
        source=_STATE.source,
        from_runtime=_STATE.from_runtime,
        to_runtime=_STATE.to_runtime,
        started_at_utc=_STATE.started_at_utc,
        reason=_STATE.reason,
    )


def _parse_iso_utc(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _clear_gate_unlocked() -> None:
    _STATE.in_progress = False
    _STATE.switch_id = None
    _STATE.source = None
    _STATE.from_runtime = None
    _STATE.to_runtime = None
    _STATE.started_at_utc = None
    _STATE.drain_completed_at_utc = None
    _STATE.reason = None
    _STATE.owner_task = None


def _recover_stale_gate_unlocked() -> bool:
    if not _STATE.in_progress:
        return False
    if _STATE.active_requests > 0:
        return False
    # Loading a model can exceed the stale interval. Never admit a second
    # switch while the first request still owns and executes the operation.
    if _STATE.owner_task is not None and not _STATE.owner_task.done():
        return False
    drain_completed_at = _parse_iso_utc(_STATE.drain_completed_at_utc)
    if drain_completed_at is None:
        if _STATE.owner_task is None:
            return False
        # The switch task exited before recording drain. No live request remains.
        drain_completed_at = _parse_iso_utc(_STATE.started_at_utc)
        if drain_completed_at is None:
            return False
    started_at = _parse_iso_utc(_STATE.started_at_utc)
    if started_at is None:
        return False
    now = datetime.now(UTC)
    age_seconds = (now - started_at).total_seconds()
    if age_seconds < _STALE_SWITCH_SECONDS:
        return False
    drain_age_seconds = (now - drain_completed_at).total_seconds()
    if drain_age_seconds < _STALE_SWITCH_SECONDS:
        return False
    stale_switch_id = _STATE.switch_id
    stale_source = _STATE.source
    stale_from = _STATE.from_runtime
    stale_to = _STATE.to_runtime
    _clear_gate_unlocked()
    logger.warning(
        "runtime_switch_gate_stale_recovered switch_id={} source={} from={} to={} age_seconds={:.1f}",
        stale_switch_id,
        stale_source,
        stale_from,
        stale_to,
        age_seconds,
    )
    return True


def get_runtime_switch_gate_status() -> dict[str, Any]:
    snapshot = get_runtime_switch_gate_snapshot()
    return {
        "in_progress": snapshot.in_progress,
        "active_requests": snapshot.active_requests,
        "switch_id": snapshot.switch_id,
        "source": snapshot.source,
        "from_runtime": snapshot.from_runtime,
        "to_runtime": snapshot.to_runtime,
        "started_at_utc": snapshot.started_at_utc,
        "reason": snapshot.reason,
    }


def get_runtime_switch_gate_snapshot() -> RuntimeSwitchGateSnapshot:
    with _STATE_LOCK:
        _recover_stale_gate_unlocked()
        return _snapshot_unlocked()


def assert_runtime_request_allowed(*, request_kind: str) -> None:
    from venom_core.services.openrouter_runtime import selection as openrouter_selection

    if openrouter_selection() is not None and request_kind != "simple_chat":
        raise HTTPException(status_code=409, detail="openrouter_direct_only")
    from venom_core.services.llm_runtime_selection import get_active_llm_runtime
    from venom_core.services.remote_provider_control import assert_enabled

    provider = get_active_llm_runtime().provider
    if provider in {"openai", "google"}:
        assert_enabled(provider)
    get_runtime_admission().assert_host_available()
    with _STATE_LOCK:
        _recover_stale_gate_unlocked()
        if not _STATE.in_progress:
            return
        snapshot = _snapshot_unlocked()
    logger.info(
        "runtime_request_blocked kind={} switch_id={} source={} target={} active_requests={}",
        request_kind,
        snapshot.switch_id,
        snapshot.source,
        snapshot.to_runtime,
        snapshot.active_requests,
    )
    raise HTTPException(
        status_code=_HTTP_409_RUNTIME_SWITCH_IN_PROGRESS,
        detail={
            "code": "runtime_switch_in_progress",
            "message": "Przełączanie runtime w toku. Spróbuj ponownie za chwilę.",
            "request_kind": request_kind,
            "runtime_switch_gate": get_runtime_switch_gate_status(),
        },
    )


async def cancel_runtime_switch_for_release() -> None:
    """Let an operator interrupt activation, without interrupting another cleanup."""
    with _STATE_LOCK:
        if not _STATE.in_progress:
            return
        owner = _STATE.owner_task
        if _STATE.source == "models-release" or owner is asyncio.current_task():
            raise HTTPException(
                status_code=409, detail={"code": "model_resources_releasing"}
            )
        if owner is None or owner.done():
            _clear_gate_unlocked()
            return
    owner.cancel()
    _, pending = await asyncio.wait({owner}, timeout=30)
    if pending:
        raise HTTPException(
            status_code=409, detail={"code": "runtime_release_work_not_drained"}
        )


def begin_runtime_switch(
    *,
    source: str,
    from_runtime: str,
    to_runtime: str,
    reason: str | None = None,
) -> RuntimeSwitchGateSnapshot:
    try:
        owner_task = asyncio.current_task()
    except RuntimeError:
        owner_task = None
    with _STATE_LOCK:
        _recover_stale_gate_unlocked()
        if _STATE.in_progress:
            snapshot = _snapshot_unlocked()
            raise HTTPException(
                status_code=_HTTP_409_RUNTIME_SWITCH_IN_PROGRESS,
                detail={
                    "code": "runtime_switch_in_progress",
                    "message": "Przełączanie runtime już trwa.",
                    "runtime_switch_gate": {
                        "in_progress": snapshot.in_progress,
                        "active_requests": snapshot.active_requests,
                        "switch_id": snapshot.switch_id,
                        "source": snapshot.source,
                        "from_runtime": snapshot.from_runtime,
                        "to_runtime": snapshot.to_runtime,
                        "started_at_utc": snapshot.started_at_utc,
                        "reason": snapshot.reason,
                    },
                },
            )
        _STATE.in_progress = True
        _STATE.switch_id = uuid4().hex
        _STATE.source = str(source or "").strip() or "ui"
        _STATE.from_runtime = str(from_runtime or "").strip() or None
        _STATE.to_runtime = str(to_runtime or "").strip() or None
        _STATE.started_at_utc = _utc_now()
        _STATE.drain_completed_at_utc = None
        _STATE.reason = str(reason or "").strip() or None
        _STATE.owner_task = owner_task
        snapshot = _snapshot_unlocked()

    logger.info(
        "runtime_switch_gate_opened switch_id={} source={} from={} to={}",
        snapshot.switch_id,
        snapshot.source,
        snapshot.from_runtime,
        snapshot.to_runtime,
    )
    publish_runtime_state_change("switching")
    return snapshot


def finish_runtime_switch(*, switch_id: str | None) -> None:
    with _STATE_LOCK:
        if switch_id and _STATE.switch_id and _STATE.switch_id != switch_id:
            logger.warning(
                "runtime_switch_gate_finish_mismatch current={} requested={}",
                _STATE.switch_id,
                switch_id,
            )
            return
        _clear_gate_unlocked()
        _STATE.active_requests = max(0, _STATE.active_requests)

    logger.info("runtime_switch_gate_closed switch_id={}", switch_id)
    publish_runtime_state_change("settled")


async def wait_for_runtime_requests_to_drain(
    *, timeout_seconds: float = _DRAIN_TIMEOUT_SECONDS
) -> bool:
    deadline = time.monotonic() + max(0.0, timeout_seconds)
    while True:
        with _STATE_LOCK:
            active_requests = _STATE.active_requests
            if active_requests <= 0 and _STATE.in_progress:
                _STATE.drain_completed_at_utc = (
                    _STATE.drain_completed_at_utc or _utc_now()
                )
        if active_requests <= 0:
            return True
        if time.monotonic() >= deadline:
            logger.warning(
                "runtime_switch_gate_drain_timeout active_requests={} timeout_seconds={}",
                active_requests,
                timeout_seconds,
            )
            return False
        await asyncio.sleep(_DRAIN_POLL_INTERVAL_SECONDS)


@asynccontextmanager
async def runtime_request_guard(
    *,
    request_kind: str,
    provider: str | None = None,
    model: str | None = None,
    expected_runtime_id: str | None = None,
    expected_config_hash: str | None = None,
    runtime_identity: str | None = None,
) -> AsyncIterator[RuntimeSwitchGateSnapshot]:
    async with (
        get_runtime_admission().queued(request_kind),
        _active_request(
            request_kind,
            provider,
            model,
            expected_runtime_id,
            expected_config_hash,
            runtime_identity,
        ) as snapshot,
    ):
        yield snapshot


@asynccontextmanager
async def _active_request(
    request_kind,
    provider,
    model,
    expected_runtime_id,
    expected_config_hash,
    runtime_identity,
) -> AsyncIterator[RuntimeSwitchGateSnapshot]:
    with _STATE_LOCK:
        _recover_stale_gate_unlocked()
        if _STATE.in_progress:
            snapshot = _snapshot_unlocked()
            raise HTTPException(
                status_code=_HTTP_409_RUNTIME_SWITCH_IN_PROGRESS,
                detail={
                    "code": "runtime_switch_in_progress",
                    "message": "Przełączanie runtime już trwa.",
                    "runtime_switch_gate": {
                        "in_progress": snapshot.in_progress,
                        "active_requests": snapshot.active_requests,
                        "switch_id": snapshot.switch_id,
                        "source": snapshot.source,
                        "from_runtime": snapshot.from_runtime,
                        "to_runtime": snapshot.to_runtime,
                        "started_at_utc": snapshot.started_at_utc,
                        "reason": snapshot.reason,
                    },
                },
            )
        _STATE.active_requests += 1
        if _STATE.in_progress:
            _STATE.drain_completed_at_utc = None
        snapshot = _snapshot_unlocked()
    logger.info(
        "runtime_request_entered kind={} provider={} model={} active_requests={}",
        request_kind,
        provider or "",
        model or "",
        snapshot.active_requests,
    )
    work_started = False
    try:
        # Preflight only reads metadata. A rejection/cancellation before yielding
        # cannot leave a generation running; errors after yielding remain uncertain.
        with get_runtime_admission().operation(
            kind=request_kind,
            confirm_quiescent=lambda: not work_started,
            runtime_identity=runtime_identity,
        ):
            from venom_core.services.vast_chat_runtime import preflight

            # OpenRouter validates its own route, independent of global VAST selection.
            if provider != "openrouter":
                await preflight()
            if expected_runtime_id is not None or expected_config_hash is not None:
                from venom_core.services.llm_runtime_selection import (
                    get_active_llm_runtime,
                )
                from venom_core.services.vast_chat_runtime import assert_identity

                assert_identity(
                    get_active_llm_runtime(), expected_runtime_id, expected_config_hash
                )
            work_started = True
            yield snapshot
    finally:
        with _STATE_LOCK:
            _STATE.active_requests = max(0, _STATE.active_requests - 1)
            snapshot = _snapshot_unlocked()
        logger.info(
            "runtime_request_exited kind={} provider={} model={} active_requests={}",
            request_kind,
            provider or "",
            model or "",
            snapshot.active_requests,
        )
