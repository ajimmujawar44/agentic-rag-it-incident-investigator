"""HTTP response schemas for the incident investigation API."""

from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.schemas.investigation_report import InvestigationReport


class HealthResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["ok"]
    application: str
    version: str


class ReadinessResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["ready"]
    application: str
    version: str
    external_dependencies: Literal["not_checked"] = "not_checked"


class APIErrorResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    detail: str
    request_id: str


InvestigationResponse = InvestigationReport


__all__ = [
    "APIErrorResponse",
    "HealthResponse",
    "InvestigationReport",
    "InvestigationResponse",
    "ReadinessResponse",
]
