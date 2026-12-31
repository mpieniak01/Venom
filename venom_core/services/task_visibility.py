"""Visibility of task and trace data originating from an operator conversation."""

from __future__ import annotations

from typing import TYPE_CHECKING

from venom_core.services.private_conversation import PRIVATE_SOURCE

if TYPE_CHECKING:
    from venom_core.core.models import VenomTask
    from venom_core.core.tracer import RequestTrace


def is_pending_operator_task(task: VenomTask | None) -> bool:
    return (getattr(task, "context_history", {}) or {}).get(
        "operator_visibility"
    ) == "pending"


def is_private_task(task: VenomTask | None) -> bool:
    if task is None:
        return False
    context = getattr(task, "context_history", {}) or {}
    return context.get("operator_visibility") in ("pending", "private") or (
        context.get("response_source") == PRIVATE_SOURCE
        and context.get("operator_response") is True
    )


def is_private_trace(trace: RequestTrace | None, task: VenomTask | None = None) -> bool:
    return getattr(trace, "operator_only", False) is True or is_private_task(task)
