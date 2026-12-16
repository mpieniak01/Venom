"""One FIFO for the single API host. SQLite remains the cross-process authority."""

from __future__ import annotations

import asyncio
import threading
import time
from collections import deque
from contextlib import asynccontextmanager, contextmanager, suppress
from contextvars import ContextVar
from dataclasses import dataclass

from fastapi import HTTPException


class RuntimeAdmissionError(HTTPException):
    """Stable error code; presentation/translation belongs to the caller."""

    def __init__(self, code: str = "runtime_busy") -> None:
        self.code = code
        super().__init__(status_code=409, detail={"code": code})


@dataclass(eq=False)
class _Ticket:
    kind: str
    since: float
    users: int = 0


class RuntimeQueue:
    """Wait outside the ledger. Child transports share their caller's reservation."""

    def __init__(self, capacity: int = 32, wait_seconds: float = 60) -> None:
        self.capacity = capacity
        self.wait_seconds = wait_seconds
        self._lock = threading.Lock()
        self._pending: deque[_Ticket] = deque()
        self._owner: _Ticket | None = None
        self._current: ContextVar[_Ticket | None] = ContextVar(
            "runtime_ticket", default=None
        )
        self._paused = False
        self._timeouts = 0

    def snapshot(self):
        with self._lock:
            now = time.monotonic()
            return {
                "active": self._owner.kind if self._owner else None,
                "running_seconds": round(now - self._owner.since, 2)
                if self._owner
                else 0,
                "waiting": len(self._pending),
                "oldest_wait_seconds": round(now - self._pending[0].since, 2)
                if self._pending
                else 0,
                "capacity": self.capacity,
                "wait_limit_seconds": self.wait_seconds,
                "timeouts": self._timeouts,
                "paused": self._paused,
            }

    @contextmanager
    def pause(self):
        """Operator release invalidates queued requests before cancelling active work."""
        with self._lock:
            if self._paused:
                raise RuntimeAdmissionError("model_resources_releasing")
            self._paused = True
            self._pending.clear()
        try:
            yield
        finally:
            with self._lock:
                self._paused = False

    def _enqueue(self, kind: str) -> _Ticket:
        with self._lock:
            if self._paused:
                raise RuntimeAdmissionError("model_resources_releasing")
            if self._owner is not None and self._current.get() is self._owner:
                self._owner.users += 1
                return self._owner
            if len(self._pending) >= self.capacity:
                raise RuntimeAdmissionError("runtime_queue_full")
            ticket = _Ticket(kind, time.monotonic())
            self._pending.append(ticket)
            return ticket

    def _ready(self, ticket: _Ticket) -> bool:
        with self._lock:
            if self._owner is ticket:
                return True
            if ticket not in self._pending:
                raise RuntimeAdmissionError("runtime_queue_cancelled")
            now = time.monotonic()
            if now - ticket.since >= self.wait_seconds:
                self._timeouts += 1
                raise RuntimeAdmissionError("runtime_queue_timeout")
            if self._owner or self._pending[0] is not ticket:
                return False
            self._owner = self._pending.popleft()
            ticket.since = now
            ticket.users = 1
            return True

    @contextmanager
    def _reservation(self, kind: str):
        ticket = self._enqueue(kind)
        token = self._current.set(ticket)
        try:
            yield ticket
        finally:
            # Streaming responses may be closed by a different ASGI task.
            # Its context cannot reset the original token, but the ticket must exit.
            with suppress(ValueError):
                self._current.reset(token)
            with self._lock:
                if ticket is self._owner:
                    ticket.users -= 1
                    if not ticket.users:
                        self._owner = None
                elif ticket in self._pending:
                    self._pending.remove(ticket)

    @asynccontextmanager
    async def slot(self, kind: str):
        with self._reservation(kind) as ticket:
            while not self._ready(ticket):
                await asyncio.sleep(0.05)
            yield ticket.users == 1

    @contextmanager
    def sync_slot(self, kind: str):
        with self._reservation(kind) as ticket:
            while not self._ready(ticket):
                try:
                    asyncio.get_running_loop()
                except RuntimeError:
                    time.sleep(0.05)
                else:
                    # Never block the event loop waiting for its own tasks.
                    raise RuntimeAdmissionError()
            yield ticket.users == 1
