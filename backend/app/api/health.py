"""Process liveness without database, identity or model readiness claims."""

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

router = APIRouter(tags=["health"])


class HealthResponse(BaseModel):
    """The deliberately small public contract of the skeleton process."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    status: Literal["ok"] = "ok"
    service: Literal["opspilot-api"] = "opspilot-api"
    version: Literal["0.1.0"] = "0.1.0"
    scope: Literal["skeleton"] = "skeleton"


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="Check skeleton process liveness",
    description=(
        "Reports that the API process can answer a request. "
        "It does not check database, authentication, model or cloud readiness."
    ),
)
async def read_health() -> HealthResponse:
    """Return public build metadata without inspecting request or configuration."""
    return HealthResponse()
