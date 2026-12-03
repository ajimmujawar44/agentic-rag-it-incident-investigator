import pytest
from pydantic import ValidationError

from app.schemas import Evidence, InvestigationReport


def _evidence():
    return Evidence(
        evidence_id="log-1",
        source_type="application_logs",
        source_name="logs",
        description="Current checkout request failed.",
        service="checkout",
        observed_at="2026-01-01T00:01:00Z",
    )


def _report():
    evidence = _evidence()
    return InvestigationReport(
        report_id="report-1",
        incident_id="INC-1",
        title="Checkout errors",
        report_status="partial",
        executive_summary={
            "incident_id": "INC-1",
            "title": "Checkout errors",
            "incident_status": "partial",
            "description": "Checkout errors were observed.",
            "investigation_outcome": "No cause established.",
            "supporting_evidence_ids": [evidence.evidence_id],
        },
        incident_overview={
            "title": "Checkout errors",
            "description": "Checkout errors were observed.",
            "investigation_scope": "Available evidence reviewed.",
            "investigation_status": "partial",
            "generated_at": "2026-01-01T00:05:00Z",
        },
        evidence_references=[
            {
                "evidence_id": evidence.evidence_id,
                "source_type": evidence.source_type,
                "source_classification": evidence.evidence_classification,
                "source_name": evidence.source_name,
                "description": evidence.description,
                "observed_at": evidence.observed_at,
                "affected_service": evidence.service,
            }
        ],
        incident_summary="Checkout errors were observed.",
        investigation_status="partial",
    )


def test_report_context_validates_exact_evidence_references():
    evidence = _evidence()
    report = InvestigationReport.model_validate(
        _report().model_dump(mode="python"),
        context={
            "available_evidence": {evidence.evidence_id: evidence},
            "available_finding_ids": set(),
            "available_recommendation_ids": set(),
        },
    )
    assert report.evidence_references[0].evidence_id == evidence.evidence_id


def test_report_rejects_unknown_evidence_reference():
    report = _report().model_dump(mode="python")
    report["executive_summary"]["supporting_evidence_ids"] = ["invented"]
    with pytest.raises(ValidationError, match="unavailable evidence IDs"):
        InvestigationReport.model_validate(
            report,
            context={
                "available_evidence": {"log-1": _evidence()},
                "available_finding_ids": set(),
                "available_recommendation_ids": set(),
            },
        )


def test_report_rejects_unknown_finding_and_recommendation_links():
    evidence = _evidence()
    report = _report().model_dump(mode="python")
    report["evidence_references"][0]["associated_finding_ids"] = ["invented-finding"]
    with pytest.raises(ValidationError, match="unavailable finding IDs"):
        InvestigationReport.model_validate(
            report,
            context={
                "available_evidence": {evidence.evidence_id: evidence},
                "available_finding_ids": set(),
                "available_recommendation_ids": set(),
            },
        )


def test_report_rejects_recommendation_not_in_validated_result():
    evidence = _evidence()
    report = _report().model_dump(mode="python")
    report["recommendations"] = [
        {
            "recommendation_id": "invented-recommendation",
            "title": "Restart the checkout service",
            "supporting_evidence_ids": [evidence.evidence_id],
        }
    ]

    with pytest.raises(ValidationError, match="not present in the validated result"):
        InvestigationReport.model_validate(
            report,
            context={
                "available_evidence": {evidence.evidence_id: evidence},
                "available_finding_ids": set(),
                "available_recommendation_ids": set(),
            },
        )


def test_report_rejects_evidence_source_and_classification_mismatch():
    report = _report().model_dump(mode="python")
    report["evidence_references"][0]["source_classification"] = "historical"
    with pytest.raises(ValidationError, match="conflicts with source"):
        InvestigationReport.model_validate(report)


def test_report_rejects_nonchronological_timeline():
    evidence = _evidence()
    later_evidence = Evidence.model_validate(
        {
            **evidence.model_dump(mode="python"),
            "evidence_id": "log-2",
            "observed_at": "2026-01-01T00:03:00Z",
        }
    )
    report = _report().model_dump(mode="python")
    report["evidence_references"].append(
        {
            "evidence_id": later_evidence.evidence_id,
            "source_type": later_evidence.source_type,
            "source_classification": later_evidence.evidence_classification,
            "source_name": later_evidence.source_name,
            "description": later_evidence.description,
            "observed_at": later_evidence.observed_at,
            "affected_service": later_evidence.service,
        }
    )
    report["timeline"] = [
        {
            "event_id": "later",
            "timestamp": "2026-01-01T00:03:00Z",
            "description": "Later signal.",
            "source": "application_logs",
            "evidence_classification": "current",
            "evidence_ids": [later_evidence.evidence_id],
        },
        {
            "event_id": "earlier",
            "timestamp": "2026-01-01T00:01:00Z",
            "description": "Earlier signal.",
            "source": "application_logs",
            "evidence_classification": "current",
            "evidence_ids": [evidence.evidence_id],
        },
    ]
    with pytest.raises(ValidationError, match="chronological"):
        InvestigationReport.model_validate(
            report,
            context={
                "available_evidence": {
                    evidence.evidence_id: evidence,
                    later_evidence.evidence_id: later_evidence,
                },
                "available_finding_ids": set(),
                "available_recommendation_ids": set(),
            },
        )
