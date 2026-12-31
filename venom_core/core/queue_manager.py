"""Moduł: queue_manager - Zarządzanie kolejką zadań."""

import asyncio
from collections.abc import Mapping
from typing import Dict, Optional
from uuid import UUID

from venom_core.config import SETTINGS
from venom_core.core.flows.base import BaseFlow, EventBroadcaster
from venom_core.core.models import TaskStatus, VenomTask
from venom_core.core.state_manager import StateManager
from venom_core.core.tracer import RequestTrace, RequestTracer, TraceStatus
from venom_core.services.task_visibility import is_private_trace
from venom_core.utils.logger import get_logger

logger = get_logger(__name__)


def abort_block_reason(
    task: VenomTask | None,
    trace: RequestTrace | None,
    handles: Mapping[UUID, asyncio.Task],
) -> str | None:
    """Shared by the execution read model and queue, rechecked before cancelling."""
    if task is None:
        return "missing_task"
    if task.status not in {TaskStatus.PENDING, TaskStatus.PROCESSING}:
        return "not_active"
    if trace is not None and (
        trace.request_id != task.id
        or trace.status not in {TraceStatus.PENDING, TraceStatus.PROCESSING}
    ):
        return "conflict"
    handle = handles.get(task.id)
    if handle is None:
        return "no_handle" if task.status == TaskStatus.PROCESSING else None
    if handle.done() or handle.cancelling():
        return "no_handle"
    return None


class QueueManager(BaseFlow):
    """Menedżer kolejki zadań - zarządzanie pauzą, limitami współbieżności i operacjami."""

    def __init__(
        self,
        state_manager: StateManager,
        event_broadcaster: Optional[EventBroadcaster] = None,
        request_tracer: RequestTracer | None = None,
    ):
        """
        Inicjalizacja QueueManager.

        Args:
            state_manager: Menedżer stanu zadań
            event_broadcaster: Opcjonalny broadcaster zdarzeń
        """
        super().__init__(event_broadcaster)
        self.state_manager = state_manager
        self.request_tracer = request_tracer

        # Stan kolejki
        self.is_paused: bool = False
        self.active_tasks: Dict[UUID, asyncio.Task] = {}
        self._queue_lock = asyncio.Lock()

    async def pause(self) -> dict:
        """
        Wstrzymuje przyjmowanie nowych zadań do wykonania.

        Returns:
            Dict z wynikiem operacji
        """
        self.is_paused = True
        logger.warning("⏸️ Kolejka zadań wstrzymana (PAUSE)")

        await self._broadcast_event(
            event_type="QUEUE_PAUSED",
            message="Kolejka zadań wstrzymana - nowe zadania czekają",
            data={"active_tasks": len(self.active_tasks)},
        )

        return {
            "success": True,
            "paused": True,
            "active_tasks": len(self.active_tasks),
            "message": "Kolejka wstrzymana. Aktywne zadania kontynuują pracę.",
        }

    async def resume(self) -> dict:
        """
        Wznawia przyjmowanie zadań.

        Returns:
            Dict z wynikiem operacji
        """
        self.is_paused = False
        logger.info("▶️ Kolejka zadań wznowiona (RESUME)")

        # Policz pending tasks
        pending_count = sum(
            1
            for task in self.state_manager.get_all_tasks()
            if task.status == TaskStatus.PENDING
        )

        await self._broadcast_event(
            event_type="QUEUE_RESUMED",
            message="Kolejka zadań wznowiona - przetwarzanie kontynuowane",
            data={"pending_tasks": pending_count},
        )

        return {
            "success": True,
            "paused": False,
            "pending_tasks": pending_count,
            "message": "Kolejka wznowiona. Oczekujące zadania zostaną przetworzone.",
        }

    async def purge(self) -> dict:
        """
        Usuwa wszystkie zadania o statusie PENDING z kolejki.

        Returns:
            Dict z wynikiem operacji (liczba usuniętych zadań)
        """
        removed_count = 0
        all_tasks = self.state_manager.get_all_tasks()

        for task in all_tasks:
            if task.status == TaskStatus.PENDING:
                # Zmień status na FAILED z informacją o purge
                await self.state_manager.update_status(
                    task.id, TaskStatus.FAILED, result="🗑️ Zadanie usunięte przez Purge"
                )
                self.state_manager.add_log(
                    task.id, "Zadanie usunięte z kolejki (Queue Purge)"
                )
                removed_count += 1

        logger.warning(f"🗑️ Purge Queue: Usunięto {removed_count} oczekujących zadań")

        await self._broadcast_event(
            event_type="QUEUE_PURGED",
            message=f"Kolejka wyczyszczona - usunięto {removed_count} zadań",
            data={"removed": removed_count, "active": len(self.active_tasks)},
        )

        return {
            "success": True,
            "removed": removed_count,
            "active_tasks": len(self.active_tasks),
            "message": f"Usunięto {removed_count} oczekujących zadań. Aktywne zadania kontynuują pracę.",
        }

    def _sync_termination(self, task_id: UUID, reason: str, retry: bool = True) -> None:
        if self.request_tracer is None:
            return
        try:
            self.request_tracer.record_termination(task_id, reason)
        except Exception:
            logger.exception("Queue and trace out of sync after abort of %s", task_id)
            if retry:
                asyncio.get_running_loop().call_soon(
                    self._sync_termination, task_id, reason, False
                )

    async def abort_task(self, task_id: UUID, *, session_id: str | None = None) -> dict:
        """Commit exactly one terminal result before any asynchronous cleanup."""
        inactive = {
            "success": False,
            "message": f"Zadanie {task_id} nie jest już aktywne",
        }
        async with self._queue_lock:
            task = self.state_manager.get_task(task_id)
            if task is None or task.id != task_id:
                return {"success": False, "message": f"Zadanie {task_id} nie istnieje"}

            # Session Stop remains scoped to its owner and independent of tracing.
            trace = (
                self.request_tracer.get_trace(task_id) if self.request_tracer else None
            )
            if session_id is not None:
                session = task.context_history.get("session")
                if (
                    not isinstance(session, dict)
                    or session.get("session_id") != session_id
                ):
                    return inactive
            if abort_block_reason(
                task, trace if session_id is None else None, self.active_tasks
            ):
                return inactive

            # No await between the active-state check, cancellation and commit.
            # The running wrapper releases its runtime admission in its own cleanup.
            handle = self.active_tasks.get(task_id)
            if handle is not None and not handle.cancel():
                return inactive
            reason = "operator_abort" if session_id is None else "session_cancel"
            task.termination_reason = reason
            task.status = TaskStatus.FAILED
            task.result = task.result or "⛔ Zadanie przerwane przez użytkownika"
            self.active_tasks.pop(task_id, None)

        self._sync_termination(task_id, reason)
        # add_log schedules persistence of the complete task outside the queue lock.
        self.state_manager.add_log(task_id, f"Zadanie przerwane ({reason})")
        logger.warning("⛔ Zadanie %s przerwane przez użytkownika", task_id)

        if not is_private_trace(trace, task):
            await self._broadcast_event(
                event_type="TASK_ABORTED",
                message=f"Zadanie {task_id} zostało przerwane",
                data={"task_id": str(task_id)},
            )

        return {
            "success": True,
            "task_id": str(task_id),
            "message": "Zadanie zostało przerwane",
        }

    async def emergency_stop(self) -> dict:
        """
        Awaryjne zatrzymanie - przerywa wszystkie aktywne zadania i czyści kolejkę.

        Returns:
            Dict z wynikiem operacji
        """
        logger.error("🚨 EMERGENCY STOP - zatrzymuję wszystkie zadania!")

        # Wstrzymaj kolejkę
        self.is_paused = True

        # Anuluj wszystkie aktywne zadania
        tasks_cancelled = 0
        async with self._queue_lock:
            for task_id, task_handle in self.active_tasks.items():
                task_handle.cancel()
                await self.state_manager.update_status(
                    task_id,
                    TaskStatus.FAILED,
                    result="🚨 Zadanie przerwane przez Emergency Stop",
                )
                tasks_cancelled += 1
            self.active_tasks.clear()

        # Purge pending
        purge_result = await self.purge()

        await self._broadcast_event(
            event_type="EMERGENCY_STOP",
            message="🚨 Emergency Stop - wszystkie zadania zatrzymane",
            data={
                "cancelled": tasks_cancelled,
                "purged": purge_result.get("removed", 0),
            },
        )

        return {
            "success": True,
            "cancelled": tasks_cancelled,
            "purged": purge_result.get("removed", 0),
            "paused": True,
            "message": "Emergency Stop wykonany. System wstrzymany.",
        }

    def get_status(self) -> dict:
        """
        Zwraca aktualny status kolejki zadań.

        Returns:
            Dict ze statusem kolejki
        """
        all_tasks = self.state_manager.get_all_tasks()
        pending = sum(1 for t in all_tasks if t.status == TaskStatus.PENDING)
        processing = sum(1 for t in all_tasks if t.status == TaskStatus.PROCESSING)

        return {
            "paused": self.is_paused,
            "pending": pending,
            "active": len(self.active_tasks),
            "processing": processing,  # Z state managera (może się różnić)
            "limit": (
                SETTINGS.MAX_CONCURRENT_TASKS if SETTINGS.ENABLE_QUEUE_LIMITS else None
            ),
        }

    async def check_capacity(self) -> tuple[bool, int]:
        """
        Sprawdza czy kolejka ma dostępną pojemność.

        Returns:
            Tuple (ma_miejsce: bool, liczba_aktywnych: int)
        """
        async with self._queue_lock:
            active_count = len(self.active_tasks)
            has_capacity = (
                not SETTINGS.ENABLE_QUEUE_LIMITS
                or active_count < SETTINGS.MAX_CONCURRENT_TASKS
            )
            return has_capacity, active_count

    async def register_task(self, task_id: UUID, task_handle: asyncio.Task) -> None:
        """
        Rejestruje zadanie jako aktywne.

        Args:
            task_id: ID zadania
            task_handle: Handle asyncio.Task
        """
        async with self._queue_lock:
            self.active_tasks[task_id] = task_handle

    async def unregister_task(self, task_id: UUID) -> None:
        """
        Usuwa zadanie z listy aktywnych.

        Args:
            task_id: ID zadania
        """
        async with self._queue_lock:
            self.active_tasks.pop(task_id, None)
