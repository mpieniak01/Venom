"""Local opt-in access to Studio simulation and the isolated file pilot."""

import os
import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import UUID4, ValidationError

from venom_core.api.operator_origin import require_operator_origin
from venom_core.api.schemas.studio_operation_simulation import (
    StudioSimulationAction,
    StudioSimulationResult,
)
from venom_core.api.transport_access import is_localhost_request
from venom_core.config import SETTINGS
from venom_core.services.studio_operation_file_pilot import StudioOperationFilePilot
from venom_core.services.studio_operation_simulation import StudioOperationSimulation
from venom_core.utils.runtime_state import runtime_state_root


def _require_enabled(request: Request) -> None:
    if (
        SETTINGS.ENVIRONMENT_ROLE != "dev"
        or os.environ.get("VENOM_STUDIO_OPERATION_SIMULATOR") != "1"
    ):
        raise HTTPException(404, "studio_operation_simulator_disabled")
    if not is_localhost_request(request):
        raise HTTPException(403, "studio_operation_simulator_local_only")
    reason = "studio_operation_simulator_origin_denied"
    origin = request.headers.get("origin")
    # The Studio proxy preserves the browser Host. Isolate other local ports too.
    if request.headers.get("sec-fetch-site") == "same-site" or (
        origin is not None and origin != f"{request.url.scheme}://{request.url.netloc}"
    ):
        raise HTTPException(403, reason)
    require_operator_origin(request, reason)


router = APIRouter(
    prefix="/api/v1/studio/operation-simulations",
    tags=["studio-operation-simulator"],
    dependencies=[Depends(_require_enabled)],
)


def _executor() -> StudioOperationSimulation:
    root = runtime_state_root()
    if os.environ.get("VENOM_STUDIO_OPERATION_FILE_PILOT") == "1":
        directory = root / "studio-operation-file-pilot"
        return StudioOperationSimulation(
            root / "studio-operation-file-pilot-proposals.sqlite3",
            pilot=StudioOperationFilePilot(directory),
        )
    return StudioOperationSimulation(root / "studio-operation-simulator.sqlite3")


@router.get(
    "/{simulation_id}",
    responses={503: {"description": "Studio operation storage unavailable"}},
)
def read_simulation(simulation_id: UUID4) -> StudioSimulationResult:
    try:
        return _executor().state(simulation_id)
    except (OSError, ValidationError, sqlite3.DatabaseError) as error:
        raise HTTPException(503, "studio_operation_storage_unavailable") from error


@router.post(
    "/{simulation_id}",
    responses={503: {"description": "Studio operation storage unavailable"}},
)
def apply_simulation(
    simulation_id: UUID4, action: StudioSimulationAction
) -> StudioSimulationResult:
    try:
        return _executor().apply(simulation_id, action)
    except (OSError, ValidationError, sqlite3.DatabaseError) as error:
        raise HTTPException(503, "studio_operation_storage_unavailable") from error
