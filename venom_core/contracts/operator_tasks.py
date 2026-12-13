"""Contracts for reserved local operator tasks provided by optional modules."""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from venom_core.execution.skill_manager import SkillManager


@dataclass(frozen=True)
class OperatorTaskReservation:
    command: str
    operation: str
    full_required: str
    local_required: str
    unavailable: str
    origin_denied: str
    permission_denied: str
    unauthorized: str


@dataclass(frozen=True)
class OperatorTaskProvider:
    available: Callable[[], bool]
    requires_queue: Callable[[str], bool]
    required_skill: Callable[[str], str | None]
    run: Callable[[SkillManager, str, str | None], Awaitable[str]]


@dataclass(frozen=True)
class AuthorizedOperatorTask:
    reservation: OperatorTaskReservation
    provider: OperatorTaskProvider
    content: str


_RESERVATIONS = {
    "academy": OperatorTaskReservation(
        command="academy",
        operation="academy_campaign",
        full_required="academy_campaign_requires_full",
        local_required="experiment_localhost_required",
        unavailable="experiment_academy_disabled",
        origin_denied="academy_campaign_origin_denied",
        permission_denied="campaign_operation_denied",
        unauthorized="campaign_operator_command_required",
    )
}
_COMMAND = re.compile(r"^[ \t]*/(?P<name>[a-z][a-z0-9-]*)(?:\s|$)")


def reserved_operator_task(content: str) -> OperatorTaskReservation | None:
    match = _COMMAND.match(content)
    return _RESERVATIONS.get(match["name"]) if match else None


def resolve_authorized_operator_task(
    content: str, task: AuthorizedOperatorTask | None
) -> AuthorizedOperatorTask | None:
    reservation = reserved_operator_task(content)
    if task is None:
        if reservation is not None:
            raise PermissionError(reservation.unauthorized)
        return None
    if task.reservation is not reservation or task.content != content:
        raise PermissionError(task.reservation.unauthorized)
    return task
