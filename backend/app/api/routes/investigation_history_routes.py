"""PostgreSQL-backed investigation history endpoints."""

from datetime import datetime, timezone
import logging
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import ValidationError

from app.api.dependencies import get_investigation_repository
from app.database.repository import InvestigationRepository
from app.schemas.investigation_history import (
    AgentRunListResponse,
    EvidenceListResponse,
    InvestigationDetail,
    InvestigationListResponse,
    InvestigationSummary,
    InvestigationStatsResponse,
)
from app.schemas.investigation_report import InvestigationReport
from app.services.report_pdf_service import (
    generate_investigation_pdf,
    report_pdf_filename,
)

logger = logging.getLogger(__name__)
router = APIRouter(tags=["investigations", "investigation-history"])


def _utc_datetime_range(
    date_from: datetime | None,
    date_to: datetime | None,
) -> tuple[datetime | None, datetime | None]:
    if date_from is not None:
        date_from = (
            date_from.replace(tzinfo=timezone.utc)
            if date_from.tzinfo is None
            else date_from.astimezone(timezone.utc)
        )
    if date_to is not None:
        date_to = (
            date_to.replace(tzinfo=timezone.utc)
            if date_to.tzinfo is None
            else date_to.astimezone(timezone.utc)
        )
    if date_from is not None and date_to is not None and date_from > date_to:
        raise HTTPException(
            status_code=422,
            detail="date_from must not be later than date_to.",
        )
    return date_from, date_to


def _require_investigation(
    repository: InvestigationRepository,
    investigation_id: UUID,
):
    investigation = repository.get_investigation(investigation_id)
    if investigation is None:
        raise HTTPException(status_code=404, detail="Investigation not found.")
    return investigation


@router.get(
    "/investigations/stats",
    response_model=InvestigationStatsResponse,
)
def investigation_statistics(
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    repository: InvestigationRepository = Depends(get_investigation_repository),
) -> InvestigationStatsResponse:
    date_from, date_to = _utc_datetime_range(date_from, date_to)
    return InvestigationStatsResponse.model_validate(
        repository.statistics(date_from=date_from, date_to=date_to)
    )


@router.get("/investigations", response_model=InvestigationListResponse)
def list_investigations(
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
    service_name: Annotated[str | None, Query(max_length=200)] = None,
    severity: Annotated[str | None, Query(max_length=40)] = None,
    status: Annotated[str | None, Query(max_length=40)] = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    search: Annotated[str | None, Query(max_length=200)] = None,
    has_report: bool | None = None,
    repository: InvestigationRepository = Depends(get_investigation_repository),
) -> InvestigationListResponse:
    date_from, date_to = _utc_datetime_range(date_from, date_to)
    rows, total = repository.list_investigations(
        page=page,
        page_size=page_size,
        service_name=service_name.strip() if service_name else None,
        severity=severity.strip() if severity else None,
        status=status.strip() if status else None,
        date_from=date_from,
        date_to=date_to,
        search=search.strip() if search else None,
        has_report=has_report,
    )
    return InvestigationListResponse(
        items=[InvestigationSummary.model_validate(row) for row in rows],
        page=page,
        page_size=page_size,
        total=total,
    )


@router.get(
    "/investigations/{investigation_id}/report",
    response_model=InvestigationReport,
)
def get_investigation_report(
    investigation_id: UUID,
    repository: InvestigationRepository = Depends(get_investigation_repository),
) -> InvestigationReport:
    _require_investigation(repository, investigation_id)
    report = repository.get_report(investigation_id)
    if report is None:
        raise HTTPException(status_code=404, detail="Investigation report not found.")
    return InvestigationReport.model_validate(report)


@router.get("/investigations/{investigation_id}/report/pdf")
def download_investigation_report_pdf(
    investigation_id: UUID,
    repository: InvestigationRepository = Depends(get_investigation_repository),
) -> Response:
    investigation = _require_investigation(repository, investigation_id)
    saved_report = repository.get_report(investigation_id)
    if saved_report is None:
        raise HTTPException(status_code=404, detail="Investigation report not found.")
    try:
        report = InvestigationReport.model_validate(saved_report)
    except ValidationError as error:
        logger.error(
            "saved_investigation_report_invalid_for_pdf",
            extra={
                "event": "saved_investigation_report_invalid_for_pdf",
                "investigation_id": str(investigation_id),
                "exception_type": type(error).__name__,
            },
        )
        raise HTTPException(
            status_code=500,
            detail="The saved investigation report is unavailable.",
        ) from error

    try:
        content = generate_investigation_pdf(
            report,
            investigation_id=investigation_id,
            incident_title=investigation.incident_title,
            incident_description=investigation.incident_description,
            service_name=investigation.service_name,
            severity=investigation.severity,
            investigation_started_at=investigation.started_at,
        )
    except Exception as error:
        logger.error(
            "investigation_report_pdf_generation_failed",
            extra={
                "event": "investigation_report_pdf_generation_failed",
                "investigation_id": str(investigation_id),
                "exception_type": type(error).__name__,
            },
        )
        raise HTTPException(
            status_code=500,
            detail="The investigation PDF could not be generated.",
        ) from error

    return Response(
        content=content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": (
                f'attachment; filename="{report_pdf_filename(report)}"'
            )
        },
    )


@router.get(
    "/investigations/{investigation_id}/evidence",
    response_model=EvidenceListResponse,
)
def list_investigation_evidence(
    investigation_id: UUID,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
    repository: InvestigationRepository = Depends(get_investigation_repository),
) -> EvidenceListResponse:
    _require_investigation(repository, investigation_id)
    items, total = repository.list_evidence(
        investigation_id, page=page, page_size=page_size
    )
    return EvidenceListResponse(
        items=items,
        page=page,
        page_size=page_size,
        total=total,
    )


@router.get(
    "/investigations/{investigation_id}/agents",
    response_model=AgentRunListResponse,
)
def list_investigation_agent_runs(
    investigation_id: UUID,
    repository: InvestigationRepository = Depends(get_investigation_repository),
) -> AgentRunListResponse:
    _require_investigation(repository, investigation_id)
    return AgentRunListResponse(
        items=repository.list_agent_runs(investigation_id)
    )


@router.get(
    "/investigations/{investigation_id}",
    response_model=InvestigationDetail,
)
def get_investigation(
    investigation_id: UUID,
    repository: InvestigationRepository = Depends(get_investigation_repository),
) -> InvestigationDetail:
    return InvestigationDetail.model_validate(
        _require_investigation(repository, investigation_id)
    )
