"""Database connection health endpoint."""

import logging

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.dependencies import get_database_session
from app.schemas.investigation_history import DatabaseHealthResponse

logger = logging.getLogger(__name__)
router = APIRouter(tags=["database"])


@router.get("/database/health", response_model=DatabaseHealthResponse)
def database_health(
    session: Session = Depends(get_database_session),
) -> DatabaseHealthResponse:
    try:
        session.execute(text("SELECT 1"))
    except SQLAlchemyError as error:
        logger.error(
            "database_health_check_failed",
            extra={
                "event": "database_health_check_failed",
                "exception_type": type(error).__name__,
            },
        )
        raise HTTPException(
            status_code=503,
            detail="PostgreSQL is unavailable.",
        ) from error
    return DatabaseHealthResponse(status="connected", database="PostgreSQL")
