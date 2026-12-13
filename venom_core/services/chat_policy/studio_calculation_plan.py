"""A Studio calculation verified by the shared calculator before rendering."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from venom_core.services.chat_policy.direct_calculator import (
    CalculatorRequest,
    execute_calculator,
)


@dataclass(frozen=True)
class OperandSource:
    """Exact slice in the current (0) or an earlier (-1, -2, ...) user turn."""

    turn_offset: int
    start: int
    end: int
    text: str


@dataclass(frozen=True)
class StudioCalculation:
    expression: str
    unit: str | None
    render: Callable[[str], str]
    failure_reply: str | None = None
    operands: tuple[OperandSource, ...] = ()

    def publish(self) -> dict[str, Any]:
        reply = execute_calculator(CalculatorRequest(self.expression, self.unit))
        if reply["tool_result"]["status"] == "succeeded":
            reply["text"] = self.render(reply["text"])
        elif self.failure_reply is not None:
            reply["text"] = self.failure_reply
        return reply
