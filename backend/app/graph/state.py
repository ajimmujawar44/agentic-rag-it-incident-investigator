"""Shared LangGraph investigation state and idempotent branch reducers.

Evidence and finding updates are merged by stable IDs: identical updates are
no-ops, while conflicting values for one ID raise instead of silently losing
source attribution. Existing list order is retained and new records append in
update order. Empty updates preserve the current value. The separate evidence
channels also validate source type, so historical RAG evidence cannot enter an
operational channel. Parallel metadata keys must be namespaced by their writer;
conflicting values are rejected. Errors and warnings are unique strings.
"""

from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Literal, TypeVar, TypedDict

from pydantic import BaseModel

from app.schemas.common import JsonValue
from app.schemas.evidence import (
    Evidence,
    EvidenceSourceType,
    HistoricalIncidentMatch,
)
from app.schemas.findings import (
    AgentObservation,
    EvidenceGap,
    Recommendation,
    RootCauseFinding,
)
from app.schemas.investigation_report import (
    InvestigationReport,
)
from app.schemas.rca import RCAResult
from app.schemas.recommendations import RecommendationResult
from app.schemas.supervisor import InvestigationDecision

Record = TypeVar("Record", bound=BaseModel)
InvestigationExecutionStatus = Literal[
    "pending",
    "running",
    "completed",
    "partial",
    "failed",
    "success",
    "partial_success",
    "no_evidence",
]


def _merge_records(
    current: list[Record],
    updates: list[Record],
    record_id: Callable[[Record], str],
) -> list[Record]:
    merged = list(current)
    index_by_id = {record_id(record): index for index, record in enumerate(merged)}

    for record in updates:
        identifier = record_id(record)
        existing_index = index_by_id.get(identifier)
        if existing_index is None:
            index_by_id[identifier] = len(merged)
            merged.append(record)
        elif merged[existing_index] != record:
            raise ValueError(
                f"Conflicting updates for record ID {identifier!r}."
            )
    return merged


def _merge_evidence(
    current: list[Evidence],
    updates: list[Evidence],
    expected_source: EvidenceSourceType,
) -> list[Evidence]:
    if any(item.source_type != expected_source for item in (*current, *updates)):
        raise ValueError(
            f"Evidence channel requires source_type {expected_source!r}."
        )
    return _merge_records(current, updates, lambda item: item.evidence_id)


def merge_historical_evidence(
    current: list[Evidence], updates: list[Evidence]
) -> list[Evidence]:
    return _merge_evidence(current, updates, "historical_rag")


def merge_aggregated_evidence(
    current: list[Evidence], updates: list[Evidence]
) -> list[Evidence]:
    return _merge_records(current, updates, lambda item: item.evidence_id)


def merge_log_evidence(
    current: list[Evidence], updates: list[Evidence]
) -> list[Evidence]:
    return _merge_evidence(current, updates, "application_logs")


def merge_metrics_evidence(
    current: list[Evidence], updates: list[Evidence]
) -> list[Evidence]:
    return _merge_evidence(current, updates, "service_metrics")


def merge_prometheus_evidence(
    current: list[Evidence], updates: list[Evidence]
) -> list[Evidence]:
    return _merge_evidence(current, updates, "prometheus")


def merge_grafana_evidence(
    current: list[Evidence], updates: list[Evidence]
) -> list[Evidence]:
    return _merge_evidence(current, updates, "grafana")


def merge_historical_incident_matches(
    current: list[HistoricalIncidentMatch],
    updates: list[HistoricalIncidentMatch],
) -> list[HistoricalIncidentMatch]:
    return _merge_records(current, updates, lambda item: item.chunk_id)


def merge_rag_observations(
    current: list[AgentObservation], updates: list[AgentObservation]
) -> list[AgentObservation]:
    if any(
        item.evidence_classification != "historical"
        for item in (*current, *updates)
    ):
        raise ValueError("rag_observations must be historical observations.")
    return _merge_records(current, updates, lambda item: item.observation_id)


def merge_observations(
    current: list[AgentObservation], updates: list[AgentObservation]
) -> list[AgentObservation]:
    return _merge_records(current, updates, lambda item: item.observation_id)


def merge_root_cause_findings(
    current: list[RootCauseFinding], updates: list[RootCauseFinding]
) -> list[RootCauseFinding]:
    return _merge_records(current, updates, lambda item: item.finding_id)


def merge_recommendations(
    current: list[Recommendation], updates: list[Recommendation]
) -> list[Recommendation]:
    return _merge_records(current, updates, lambda item: item.recommendation_id)


def merge_evidence_gaps(
    current: list[EvidenceGap], updates: list[EvidenceGap]
) -> list[EvidenceGap]:
    return _merge_records(current, updates, lambda item: item.gap_id)


def merge_execution_metadata(
    current: dict[str, JsonValue], updates: dict[str, JsonValue]
) -> dict[str, JsonValue]:
    merged = dict(current)
    for key, value in updates.items():
        if key in merged and merged[key] != value:
            raise ValueError(f"Conflicting execution metadata for key {key!r}.")
        merged[key] = value
    return merged


def merge_unique_strings(current: list[str], updates: list[str]) -> list[str]:
    merged = list(current)
    known = set(current)
    for value in updates:
        if value not in known:
            known.add(value)
            merged.append(value)
    return merged


class InvestigationState(TypedDict, total=False):
    """Typed shared state; only channels written by concurrent branches reduce."""

    incident_id: str | None
    incident_description: str
    affected_service: str | None
    environment: str | None
    severity: str | None
    start_time: datetime | None
    end_time: datetime | None
    additional_context: dict[str, JsonValue] | None

    investigation_status: InvestigationExecutionStatus
    current_stage: str | None
    supervisor_decision: InvestigationDecision | None
    rca_result: RCAResult | None
    recommendation_result: RecommendationResult | None
    investigation_report: InvestigationReport | None
    execution_metadata: Annotated[
        dict[str, JsonValue], merge_execution_metadata
    ]

    historical_evidence: Annotated[list[Evidence], merge_historical_evidence]
    aggregated_evidence: Annotated[list[Evidence], merge_aggregated_evidence]
    historical_incident_matches: Annotated[
        list[HistoricalIncidentMatch], merge_historical_incident_matches
    ]
    rag_observations: Annotated[list[AgentObservation], merge_rag_observations]

    log_evidence: Annotated[list[Evidence], merge_log_evidence]
    metrics_evidence: Annotated[list[Evidence], merge_metrics_evidence]
    prometheus_evidence: Annotated[list[Evidence], merge_prometheus_evidence]
    grafana_evidence: Annotated[list[Evidence], merge_grafana_evidence]

    observations: Annotated[list[AgentObservation], merge_observations]
    evidence_gaps: Annotated[list[EvidenceGap], merge_evidence_gaps]
    root_cause_findings: Annotated[
        list[RootCauseFinding], merge_root_cause_findings
    ]
    selected_root_cause: RootCauseFinding | None
    recommendations: Annotated[list[Recommendation], merge_recommendations]

    final_report: InvestigationReport | None
    errors: Annotated[list[str], merge_unique_strings]
    warnings: Annotated[list[str], merge_unique_strings]
