from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from app.schemas import (
    AgentObservation,
    Evidence,
    EvidenceGap,
    HistoricalIncidentMatch,
    IncidentRequest,
    InvestigationReport,
    Recommendation,
    RootCauseFinding,
)


def _observation(
    observation_id: str,
    evidence_classification: str,
) -> AgentObservation:
    return AgentObservation(
        observation_id=observation_id,
        agent_name="investigator",
        observation="Observed a relevant signal.",
        evidence_classification=evidence_classification,
        evidence_ids=["evidence-1"],
    )


def test_valid_incident_request():
    request = IncidentRequest(
        incident_id="INC-42",
        description="Elevated request latency.",
        affected_service="checkout",
        environment="production",
        severity="high",
        start_time=datetime(2026, 1, 1, tzinfo=timezone.utc),
        end_time=datetime(2026, 1, 1, 1, tzinfo=timezone.utc),
        additional_context={"region": "west", "attempts": 2},
    )

    assert request.incident_id == "INC-42"
    assert request.additional_context == {"region": "west", "attempts": 2}


@pytest.mark.parametrize("description", ["", " ", "\t\n"])
def test_empty_incident_description_is_rejected(description):
    with pytest.raises(ValidationError, match="description"):
        IncidentRequest(description=description)


def test_invalid_incident_time_range_is_rejected():
    with pytest.raises(ValidationError, match="start_time"):
        IncidentRequest(
            description="Service outage.",
            start_time=datetime(2026, 1, 2),
            end_time=datetime(2026, 1, 1),
        )


def test_mixed_timezone_awareness_in_incident_range_is_rejected():
    with pytest.raises(ValidationError, match="timezone-aware"):
        IncidentRequest(
            description="Service outage.",
            start_time=datetime(2026, 1, 1, tzinfo=timezone.utc),
            end_time=datetime(2026, 1, 2),
        )


def test_valid_evidence_creation():
    evidence = Evidence(
        evidence_id="metric-1",
        source_type="service_metrics",
        source_name="metrics-mcp",
        description="Elevated latency measurement.",
        observed_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        time_range_start=datetime(2026, 1, 1, tzinfo=timezone.utc),
        time_range_end=datetime(2026, 1, 2, tzinfo=timezone.utc),
        service="checkout",
        severity="warning",
        raw_reference="metrics://checkout/latency",
        metadata={"p95_ms": 240, "labels": ["checkout", "prod"]},
    )

    assert evidence.evidence_classification == "current"
    assert evidence.metadata["p95_ms"] == 240


def test_historical_evidence_is_classified_as_historical():
    evidence = Evidence(
        evidence_id="chunk-1",
        source_type="historical_rag",
        source_name="incident-vector-store",
        description="Prior incident reported a similar timeout.",
    )

    assert evidence.evidence_classification == "historical"


@pytest.mark.parametrize(
    "source_type",
    ["application_logs", "service_metrics", "prometheus", "grafana"],
)
def test_operational_evidence_is_classified_as_current(source_type):
    evidence = Evidence(
        evidence_id=f"{source_type}-1",
        source_type=source_type,
        source_name=f"{source_type}-server",
        description="Current operational observation.",
    )

    assert evidence.evidence_classification == "current"


def test_evidence_rejects_classification_that_conflicts_with_source():
    with pytest.raises(ValidationError, match="must be classified"):
        Evidence(
            evidence_id="historical-1",
            source_type="historical_rag",
            source_name="rag",
            description="Historical observation.",
            evidence_classification="current",
        )


@pytest.mark.parametrize("confidence", [0.0, 1.0])
def test_root_cause_confidence_boundaries_are_valid(confidence):
    finding = RootCauseFinding(
        finding_id="cause-1",
        probable_cause="Connection pool exhaustion.",
        confidence=confidence,
        supporting_evidence_ids=["metric-1"],
        contradicting_evidence_ids=[],
        explanation="Connection utilization increased before the errors.",
        alternative_causes=["Downstream database saturation."],
    )

    assert finding.confidence == confidence


@pytest.mark.parametrize("confidence", [-0.01, 1.01, float("nan")])
def test_root_cause_confidence_outside_zero_to_one_is_rejected(confidence):
    with pytest.raises(ValidationError, match="confidence"):
        RootCauseFinding(
            finding_id="cause-1",
            probable_cause="Connection pool exhaustion.",
            confidence=confidence,
            explanation="Insufficient capacity caused timeouts.",
        )


def test_recommendation_is_structured_and_advisory():
    recommendation = Recommendation(
        recommendation_id="recommendation-1",
        action="Review the database connection pool limit.",
        rationale="Current evidence shows connection utilization near capacity.",
        priority="high",
        expected_outcome="Reduce connection acquisition timeouts.",
        supporting_evidence_ids=["metric-1"],
        risk_or_caution="Validate capacity before changing production settings.",
    )

    assert recommendation.priority == "high"
    assert recommendation.risk_or_caution.startswith("Validate")


def test_investigation_report_creation():
    report = InvestigationReport(
        incident_id="INC-42",
        incident_summary="Checkout latency increased.",
        affected_service="checkout",
        investigation_status="partial",
        observations=[_observation("observation-current", "current")],
        historical_findings=[_observation("observation-historical", "historical")],
        current_findings=[_observation("observation-current-2", "current")],
        root_cause=RootCauseFinding(
            finding_id="cause-1",
            probable_cause="Connection pressure.",
            confidence=0.8,
            explanation="Metrics increased during the incident.",
        ),
        recommendations=[
            Recommendation(
                recommendation_id="recommendation-1",
                action="Review capacity.",
                rationale="Evidence indicates pressure.",
                priority="medium",
                expected_outcome="Improve resilience.",
            )
        ],
        evidence_gaps=[
            EvidenceGap(
                gap_id="gap-1",
                description="No deployment timeline was available.",
                suggested_sources=["deployment history"],
            )
        ],
        limitations=["Operational evidence covered only a short time range."],
    )

    assert report.incident_id == "INC-42"
    assert report.historical_findings[0].evidence_classification == "historical"
    assert report.current_findings[0].evidence_classification == "current"
    assert report.generated_at.tzinfo is not None


def test_report_rejects_historical_observation_in_current_findings():
    with pytest.raises(ValidationError, match="current_findings"):
        InvestigationReport(
            incident_summary="Checkout latency increased.",
            investigation_status="completed",
            current_findings=[_observation("observation-1", "historical")],
        )


def test_historical_match_preserves_rag_chunk_and_ranking_data():
    match = HistoricalIncidentMatch(
        chunk_id="chunk-7",
        text="Prior report describes intermittent connection timeouts.",
        incident_id="INC-7",
        metadata={"service": "checkout"},
        retrieval_metadata={"rrf_score": 0.02, "semantic_rank": 1},
    )

    assert match.chunk_id == "chunk-7"
    assert match.retrieval_metadata["semantic_rank"] == 1
