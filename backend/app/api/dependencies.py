"""FastAPI dependencies for database access and API services."""

from collections.abc import Generator

from fastapi import HTTPException, Request
from sqlalchemy.orm import Session

from app.database.repository import InvestigationRepository
from app.database.session import Database
from app.services.investigation_service import InvestigationService


def get_database(request: Request) -> Database:
    database = getattr(request.app.state, "database", None)
    if database is None:
        raise HTTPException(
            status_code=503,
            detail="Investigation history database is not configured.",
        )
    return database


def get_database_session(request: Request) -> Generator[Session, None, None]:
    database = get_database(request)
    session = database.session_factory()
    try:
        yield session
    finally:
        session.close()


def get_investigation_repository(
    request: Request,
) -> InvestigationRepository:
    database = get_database(request)
    return InvestigationRepository(database.session_factory)


def get_investigation_service(request: Request) -> InvestigationService:
    settings = request.app.state.settings
    database = getattr(request.app.state, "database", None)
    repository = (
        InvestigationRepository(database.session_factory)
        if database is not None
        else None
    )
    return InvestigationService(
        timeout_seconds=settings.investigation_timeout_seconds,
        repository=repository,
        require_persistence=True,
    )
