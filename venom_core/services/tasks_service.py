"""Route-facing adapters for tasks endpoints (core type aggregation)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from venom_core.core import metrics as metrics_module
from venom_core.core.models import TaskStatus, VenomTask
from venom_core.core.orchestrator import Orchestrator
from venom_core.core.permission_guard import AutonomyViolation, permission_guard
from venom_core.core.queue_manager import abort_block_reason
from venom_core.core.state_manager import StateManager
from venom_core.core.tracer import RequestTrace, RequestTracer, TraceStatus

if TYPE_CHECKING:
    from venom_core.core.metrics import MetricsCollector


def get_metrics_collector() -> MetricsCollector | None:
    return metrics_module.metrics_collector


def trace_status_values() -> list[str]:
    return [status.value for status in TraceStatus]


def operator_skill_allowed(skill_name: str) -> bool:
    try:
        return permission_guard.check_permission(skill_name)
    except AutonomyViolation:
        return False


__all__ = [
    "TaskStatus",
    "VenomTask",
    "Orchestrator",
    "StateManager",
    "RequestTrace",
    "RequestTracer",
    "abort_block_reason",
    "TraceStatus",
    "get_metrics_collector",
    "operator_skill_allowed",
    "trace_status_values",
]
