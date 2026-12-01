"""Contracts for the isolated Studio test executor."""

from typing import Annotated, Literal

from pydantic import UUID4, BaseModel, ConfigDict, Field

SimulatedValue = Annotated[int, Field(strict=True, ge=1, le=10000)]
OperationStatus = Literal[
    "editing", "review", "cancelled", "confirmed", "receiptPending"
]


class StudioSimulationIdentity(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: UUID4
    revision: int = Field(strict=True, ge=1)


class StudioSimulationOperation(StudioSimulationIdentity):
    before: SimulatedValue
    value: SimulatedValue
    lose_receipt: bool = Field(alias="loseReceipt")
    status: OperationStatus
    receipt: UUID4 | None = None


class StudioSimulationState(BaseModel):
    mode: Literal["simulation", "filePilot"] = "simulation"
    value: SimulatedValue = 20
    writes: int = 0
    operation: StudioSimulationOperation | None = None


class StudioSimulationPreview(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    kind: Literal["preview"]
    expected: StudioSimulationIdentity | None
    value: SimulatedValue
    lose_receipt: bool = Field(alias="loseReceipt", strict=True)


class StudioSimulationCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["edit", "confirm", "cancel", "restart"]
    expected: StudioSimulationIdentity


StudioSimulationAction = Annotated[
    StudioSimulationPreview | StudioSimulationCommand, Field(discriminator="kind")
]


class StudioSimulationResult(BaseModel):
    state: StudioSimulationState
    changed: bool = False
