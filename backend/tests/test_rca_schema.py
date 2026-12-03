from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from app.schemas import Evidence, RCAFinding, RCAResult, RCATimelineEvent

NOW = datetime(2026, 11, 6, 10, 0, tzinfo=timezone.utc)


def _evidence(evidence_id="logs:1", source_type="application_logs"):
    return Evidence(
        evidence_id=evidence_id,
        source_type=source_type,
        source_name=source_type,
        description="Request errors increased during the incident.",
        observed_at=NOW,
        service="checkout",
    )


def _finding(**updates):
    payload = {
        "finding_id": "finding:1",
        "summary": "Database connection saturation preceded request errors.",
        "root_cause": "The connection pool was saturated.",
        "affected_services": ["checkout"],
        "supporting_evidence_ids": ["logs:1"],
        "contradicting_evidence_ids": [],
        "confidence": 0.72,
        "confidence_explanation": "Two aligned current signals support this explanation.",
        "causal_reasoning": "The log evidence identifies connection wait errors.",
    }
    payload.update(updates)
    return payload


def _payload(**updates):
    payload = {
        "status": "completed",
        "incident_id": "INC-22",
        "incident_summary": "Checkout requests are failing.",
        "primary_finding": _finding(),
        "timeline": [
            {
                "event_id": "timeline:1",
                "timestamp": NOW,
                "service": "checkout",
                "source": "application_logs",
                "evidence_classification": "current",
                "description": "Request errors increased during the incident.",
                "evidence_ids": ["logs:1"],
                "event_type": "error",
            }
        ],
        "verified_facts": [
            {
                "statement": "Request errors increased during the incident.",
                "statement_type": "observed_fact",
                "evidence_ids": ["logs:1"],
            }
        ],
        "overall_confidence": 0.7,
        "confidence_explanation": "Confidence reflects two corroborating current sources.",
        "analysis_summary": "One evidence-supported probable cause was identified.",
    }
    payload.update(updates)
    return payload


def test_rca_result_accepts_evidence_referenced_findings_and_timeline():
    evidence = _evidence()
    result = RCAResult.model_validate(
        _payload(),
        context={"evidence_by_id": {evidence.evidence_id: evidence}},
    )

    assert result.status == "completed"
    assert result.primary_finding.supporting_evidence_ids == ["logs:1"]
    assert result.timeline[0].source == "application_logs"


@pytest.mark.parametrize("value", [-0.01, 1.01, float("nan"), float("inf")])
def test_rca_confidence_values_must_be_finite_and_between_zero_and_one(value):
    evidence = _evidence()
    payload = _payload(
        primary_finding=_finding(confidence=value),
        overall_confidence=value,
    )

    with pytest.raises(ValidationError):
        RCAResult.model_validate(
            payload,
            context={"evidence_by_id": {evidence.evidence_id: evidence}},
        )


def test_rca_rejects_unknown_evidence_ids():
    evidence = _evidence()
    with pytest.raises(ValidationError, match="not present"):
        RCAResult.model_validate(
            _payload(primary_finding=_finding(supporting_evidence_ids=["invented"])),
            context={"evidence_by_id": {evidence.evidence_id: evidence}},
        )

def test_confirmed_root_cause_requires_corroborating_current_source_types():
    logs = _evidence("logs:1", "application_logs")
    metrics = _evidence("metrics:1", "service_metrics")
    evidence_by_id = {logs.evidence_id: logs, metrics.evidence_id: metrics}
    payload = _payload(
        primary_finding=_finding(supporting_evidence_ids=["logs:1", "metrics:1"]),
        root_cause_status="confirmed",
    )

    result = RCAResult.model_validate(payload, context={"evidence_by_id": evidence_by_id})

    assert result.root_cause_status == "confirmed"
    with pytest.raises(ValidationError, match="corroborating current evidence"):
        RCAResult.model_validate(
            _payload(root_cause_status="confirmed"),
            context={"evidence_by_id": {logs.evidence_id: logs}},
        )


def test_historical_rag_cannot_support_a_current_hypothesis():
    historical = _evidence("history:1", "historical_rag")
    payload = _payload(
        primary_finding=None,
        status="insufficient_evidence",
        hypotheses=[
            {
                "hypothesis_id": "hypothesis:history",
                "description": "A prior incident may be relevant.",
                "supporting_evidence_ids": ["history:1"],
                "confidence": 0.6,
                "status": "plausible",
                "basis": "evidence",
            }
        ],
    )

    with pytest.raises(ValidationError, match="historical records are context only"):
        RCAResult.model_validate(
            payload,
            context={"evidence_by_id": {historical.evidence_id: historical}},
        )


def test_completed_rca_requires_a_primary_finding():
    evidence = _evidence()
    with pytest.raises(ValidationError, match="requires a primary finding"):
        RCAResult.model_validate(
            _payload(primary_finding=None),
            context={"evidence_by_id": {evidence.evidence_id: evidence}},
        )


def test_historical_evidence_cannot_support_a_current_primary_cause():
    historical = _evidence("history:1", "historical_rag")
    with pytest.raises(ValidationError, match="current evidence"):
        RCAResult.model_validate(
            _payload(
                primary_finding=_finding(supporting_evidence_ids=["history:1"])
            ),
            context={"evidence_by_id": {historical.evidence_id: historical}},
        )


def test_timeline_evidence_ids_must_exist_and_match_source():
    evidence = _evidence()
    payload = _payload(
        timeline=[
            {
                "event_id": "timeline:bad",
                "timestamp": NOW,
                "service": "checkout",
                "source": "application_logs",
                "evidence_classification": "current",
                "description": "An event.",
                "evidence_ids": ["missing:1"],
            }
        ]
    )

    with pytest.raises(ValidationError, match="not present"):
        RCAResult.model_validate(
            payload,
            context={"evidence_by_id": {evidence.evidence_id: evidence}},
        )


def test_timeline_rejects_fabricated_timestamps_and_wrong_source():
    evidence = _evidence()
    payload = _payload(
        timeline=[
            RCATimelineEvent(
                event_id="timeline:wrong",
                timestamp=datetime(2026, 11, 6, 11, 0, tzinfo=timezone.utc),
                source="prometheus",
                evidence_classification="current",
                description="An event.",
                evidence_ids=["logs:1"],
            )
        ]
    )

    with pytest.raises(ValidationError, match="Timeline source"):
        RCAResult.model_validate(
            payload,
            context={"evidence_by_id": {evidence.evidence_id: evidence}},
        )
