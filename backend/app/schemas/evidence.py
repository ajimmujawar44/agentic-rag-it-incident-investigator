"""Structured evidence and historical retrieval result schemas."""

from datetime import datetime
from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.common import JsonValue

EvidenceSourceType = Literal[
    "historical_rag",
    "application_logs",
    "service_metrics",
    "prometheus",
    "grafana",
]
EvidenceClassification = Literal["historical", "current"]


class Evidence(BaseModel):
    """One traceable observation; historical evidence is never current evidence."""

    model_config = ConfigDict(extra="forbid")

    evidence_id: str = Field(min_length=1)
    source_type: EvidenceSourceType
    source_name: str = Field(min_length=1)
    description: str = Field(min_length=1)
    evidence_classification: EvidenceClassification
    observed_at: datetime | None = None
    time_range_start: datetime | None = None
    time_range_end: datetime | None = None
    service: str | None = None
    severity: str | None = None
    raw_reference: str | None = None
    metadata: dict[str, JsonValue] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def infer_evidence_classification(cls, value: object) -> object:
        if not isinstance(value, dict):
            return value

        source_type = value.get("source_type")
        if source_type not in get_args(EvidenceSourceType):
            return value

        normalized = dict(value)
        normalized.setdefault(
            "evidence_classification",
            "historical" if source_type == "historical_rag" else "current",
        )
        return normalized

    @model_validator(mode="after")
    def validate_evidence_details(self) -> "Evidence":
        if not self.evidence_id.strip():
            raise ValueError("evidence_id cannot be empty.")
        if not self.source_name.strip():
            raise ValueError("source_name cannot be empty.")
        if not self.description.strip():
            raise ValueError("description cannot be empty.")

        expected_classification = (
            "historical" if self.source_type == "historical_rag" else "current"
        )
        if self.evidence_classification != expected_classification:
            raise ValueError(
                f"{self.source_type} evidence must be classified as "
                f"{expected_classification}."
            )

        if self.time_range_start is not None and self.time_range_end is not None:
            start_is_aware = self.time_range_start.utcoffset() is not None
            end_is_aware = self.time_range_end.utcoffset() is not None
            if start_is_aware != end_is_aware:
                raise ValueError(
                    "time_range_start and time_range_end must both be "
                    "timezone-aware or naive."
                )
            if self.time_range_start > self.time_range_end:
                raise ValueError(
                    "time_range_start must be earlier than or equal to "
                    "time_range_end."
                )

        return self


class HistoricalIncidentMatch(BaseModel):
    """A retrieved RAG chunk, retaining its incident and ranking information."""

    model_config = ConfigDict(extra="forbid")

    chunk_id: str = Field(min_length=1)
    text: str
    incident_id: str | None = None
    metadata: dict[str, JsonValue] = Field(default_factory=dict)
    retrieval_metadata: dict[str, JsonValue] = Field(default_factory=dict)
