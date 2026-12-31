"""Operator-only read model for the Flows configuration tab."""

from fastapi import APIRouter, Depends, Response

from venom_core.api.schemas.workflow_configuration import FlowConfigurationResponse
from venom_core.api.transport_access import require_operator_request
from venom_core.services.workflow_configuration import read_flow_configuration

router = APIRouter(prefix="/api/v1/workflow", tags=["workflow-control"])


@router.get(
    "/configuration",
    dependencies=[Depends(require_operator_request)],
    responses={403: {"description": "Operator access required"}},
)
def get_flow_configuration(response: Response) -> FlowConfigurationResponse:
    """Use a worker thread for synchronous configuration and service probes."""
    response.headers["Cache-Control"] = "private, no-store"
    return read_flow_configuration()
