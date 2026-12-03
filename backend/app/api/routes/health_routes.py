"""Health and readiness endpoints."""

from fastapi import APIRouter, Request

from app.schemas.api import HealthResponse, ReadinessResponse

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
async def health(request: Request) -> HealthResponse:
    settings = request.app.state.settings
    return HealthResponse(
        status="ok",
        application=settings.application_name,
        version=settings.application_version,
    )


@router.get("/ready", response_model=ReadinessResponse)
async def readiness(request: Request) -> ReadinessResponse:
    settings = request.app.state.settings
    return ReadinessResponse(
        status="ready",
        application=settings.application_name,
        version=settings.application_version,
    )