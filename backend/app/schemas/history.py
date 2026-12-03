"""Response models for historical incident and retrieval APIs."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

class HistoricalIncidentSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    record_type: Literal["historical_incident"] = "historical_incident"
    incident_id: str
    title: str
    company: str
    date: datetime
    severity: str
    status: str | None = None
    service_stack: list[str] = Field(default_factory=list)
    categories: list[str] = Field(default_factory=list)
    source_url: str | None = None


class HistoricalPostmortem(HistoricalIncidentSummary):
    symptom_logs: str | None = None
    root_cause_analysis: str | None = None
    remediation_patch: str | None = None
    prevention_checklist: list[str] = Field(default_factory=list)


class IndexedIncidentDocument(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    incident_id: str | None = None
    title: str | None = None
    company: str | None = None
    severity: str | None = None
    date: str | None = None
    source_url: str | None = None
    preview: str


class RAGStatusResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_count: int = Field(ge=0)
    chunk_count: int = Field(ge=0)
    embedding_model: str
    vector_database: str
    vector_database_status: Literal["connected"]
    collection_name: str
    ingestion_status: Literal["indexed", "empty"]
    documents: list[IndexedIncidentDocument]


class HistoricalSearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=2000, pattern=r".*\S.*")
    top_k: int = Field(default=5, ge=1, le=20)


class HistoricalSearchResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    chunk_id: str
    incident_id: str | None = None
    title: str | None = None
    company: str | None = None
    severity: str | None = None
    date: str | None = None
    source_url: str | None = None
    snippet: str
    score: float
    retrieval_method: str
    semantic_rank: int | None = None
    bm25_rank: int | None = None
    retrieval_sources: list[str] = Field(default_factory=list)


class HistoricalSearchResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str
    results: list[HistoricalSearchResult]
