"""Operational metrics exposed by the read-only metrics API."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class MetricsDatasetMetadata(BaseModel):
    """Provenance and time coverage for the local metrics sample dataset."""

    model_config = ConfigDict(extra="forbid")

    source_file: str
    data_type: Literal["static_scenario_dataset"]
    is_live: Literal[False]
    record_count: int = Field(ge=0)
    available_services: list[str]
    service_record_counts: dict[str, int]
    timestamp_start: str | None = None
    timestamp_end: str | None = None
    has_evaluation_labels: bool


class OperationalMetric(BaseModel):
    """A single operational sample; evaluation-only labels are intentionally absent."""

    model_config = ConfigDict(extra="forbid")

    timestamp: str = Field(min_length=1)
    service_name: str = Field(min_length=1)
    cpu_usage_percent: float | None = Field(default=None, ge=0, le=100)
    memory_usage_percent: float | None = Field(default=None, ge=0, le=100)
    request_count: int | None = Field(default=None, ge=0)
    error_count: int | None = Field(default=None, ge=0)
    avg_latency_ms: float | None = Field(default=None, ge=0)
    active_connections: int | None = Field(default=None, ge=0)
    db_connections: int | None = Field(default=None, ge=0)
    disk_usage_percent: float | None = Field(default=None, ge=0, le=100)
