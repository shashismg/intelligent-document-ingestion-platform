from typing import Literal

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.services.health import run_checks

router = APIRouter(tags=["health"])


class LivenessResponse(BaseModel):
    status: Literal["ok"]


class ReadinessResponse(BaseModel):
    status: Literal["ready", "not_ready"]
    checks: dict[str, Literal["ok", "failed"]]


@router.get("/health", response_model=LivenessResponse)
def liveness() -> LivenessResponse:
    """Process is up. Does not touch dependencies."""
    return LivenessResponse(status="ok")


@router.get(
    "/health/ready",
    response_model=ReadinessResponse,
    responses={503: {"model": ReadinessResponse}},
)
def readiness(request: Request) -> JSONResponse:
    """All dependencies reachable. Returns 503 if any check fails."""
    results = run_checks(request.app.state.readiness_checks)
    ready = all(v == "ok" for v in results.values())
    body = ReadinessResponse(status="ready" if ready else "not_ready", checks=results)
    return JSONResponse(status_code=200 if ready else 503, content=body.model_dump())
