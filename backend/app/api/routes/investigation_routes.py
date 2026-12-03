"""Investigation API endpoints."""

from time import perf_counter

from fastapi import APIRouter, Depends, Request, Response

from app.api.dependencies import get_investigation_service
from app.schemas.api import APIErrorResponse, InvestigationResponse
from app.schemas.incident import IncidentRequest
from app.security.rate_limit import authenticated_rate_limit
from app.services.investigation_service import InvestigationService

router = APIRouter(tags=["investigations"])


@router.post(
    "/investigations",
    response_model=InvestigationResponse,
    dependencies=[
        Depends(
            authenticated_rate_limit(
                "investigation-create",
                limit=3,
                window_seconds=3600,
                detail="Investigation creation limit exceeded.",
            )
        )
    ],
    responses={
        422: {"model": APIErrorResponse},
        500: {"model": APIErrorResponse},
        503: {"model": APIErrorResponse},
        504: {"model": APIErrorResponse},
    },
)
async def create_investigation(
    incident: IncidentRequest,
    request: Request,
    response: Response,
    service: InvestigationService = Depends(get_investigation_service),
) -> InvestigationResponse:
    started = perf_counter()
    outcome = "failure"
    try:
        report = await service.investigate(incident)
        outcome = "success"
    finally:
        request.app.state.metrics.record_investigation(
            outcome,
            perf_counter() - started,
        )
    investigation_id = getattr(service, "investigation_id", None)
    if investigation_id is not None:
        response.headers["X-Investigation-ID"] = str(investigation_id)
    return report