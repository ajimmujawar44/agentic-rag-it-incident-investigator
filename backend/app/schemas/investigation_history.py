"""Response contracts for persisted investigation history."""

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.schemas.common import JsonValue


class InvestigationSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: UUID
    incident_id: str | None
    incident_title: str
    service_name: str | None
    environment: str | None
    severity: str | None
    status: str
    started_at: datetime
    completed_at: datetime | None
    duration_seconds: float | None
    created_at: datetime
    updated_at: datetime
    report_available: bool


class InvestigationDetail(InvestigationSummary):
    incident_description: str
    supervisor_decision: dict[str, JsonValue] | None
    final_summary: str | None


class InvestigationListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[InvestigationSummary]
    page: int
    page_size: int
    total: int


class EvidenceRecordResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: UUID
    investigation_id: UUID
    evidence_id: str
    source_type: str
    agent_name: str | None
    evidence_json: dict[str, Any]
    created_at: datetime


class EvidenceListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[EvidenceRecordResponse]
    page: int
    page_size: int
    total: int


class AgentRunResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: UUID
    investigation_id: UUID
    agent_name: str
    execution_status: str
    duration_ms: float | None
    result_json: dict[str, Any]
    error_message: str | None
    created_at: datetime


class AgentRunListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[AgentRunResponse]


class InvestigationStatsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total: int
    by_severity: dict[str, int]
    by_status: dict[str, int]
    by_service: dict[str, int]
    date_from: datetime | None = None
    date_to: datetime | None = None


class DatabaseHealthResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: str
    database: str
