from datetime import datetime, timezone
from io import BytesIO
from uuid import uuid4

from pypdf import PdfReader

from app.schemas.investigation_report import InvestigationReport, ReportTimelineEvent
from app.schemas.rca import RCAHypothesis, RCAResult
from app.schemas.recommendations import Recommendation
from app.services.report_pdf_service import (
    generate_investigation_pdf,
    report_pdf_filename,
)


def _report():
    return InvestigationReport(
        report_id="report-pdf-test",
        incident_id="INC-PDF",
        title="Café / checkout: latency",
        report_status="insufficient_evidence",
        investigation_status="insufficient_evidence",
        incident_summary="Checkout latency increased, but evidence is incomplete.",
        executive_summary={
            "title": "Café / checkout: latency",
            "incident_status": "open",
            "description": "Users reported slower checkout responses.",
            "investigation_outcome": "The available evidence is insufficient to establish a cause.",
        },
        incident_overview={
            "title": "Café / checkout: latency",
            "description": "Users reported slower checkout responses.",
            "investigation_scope": "Review current checkout service signals.",
            "investigation_status": "insufficient_evidence",
            "generated_at": datetime(2026, 1, 2, tzinfo=timezone.utc),
        },
        supervisor_decision={
            "decision_status": "needs_more_evidence",
            "evidence_sufficiency": "partial",
            "evidence_summary": "Application logs were not available.",
            "source_assessments": [],
            "historical_current_alignment": "no_historical_evidence",
            "confidence": 0.3,
            "decision_rationale": "Additional current evidence is needed.",
            "recommended_next_stage": "additional_evidence_collection",
        },
        generated_at=datetime(2026, 1, 2, tzinfo=timezone.utc),
    )


def test_pdf_preserves_insufficient_evidence_status_unicode_and_safe_filename():
    report = _report()
    pdf = generate_investigation_pdf(report, investigation_id=uuid4())
    reader = PdfReader(BytesIO(pdf))
    text = "\n".join(page.extract_text() or "" for page in reader.pages)

    assert pdf.startswith(b"%PDF-")
    assert "Needs more evidence" in text
    assert "Root cause could not be confirmed" in text
    assert "identified cause" not in text.lower()
    assert "Café" in text
    assert report_pdf_filename(report).startswith("incident_report_cafe_checkout_latency_")
    assert report_pdf_filename(report).endswith(".pdf")


def test_pdf_paginates_long_timelines_and_empty_sections():
    report = _report()
    report.timeline = [
        ReportTimelineEvent(
            event_id=f"event-{index}",
            description=f"Service observation {index} " + ("details " * 22),
            source="service_metrics",
            evidence_classification="current",
            evidence_ids=[f"metric-{index}"],
        )
        for index in range(35)
    ]
    pdf = generate_investigation_pdf(report, investigation_id="verification-record")
    pages = PdfReader(BytesIO(pdf)).pages

    assert len(pages) > 1
    assert all("Page " in (page.extract_text() or "") for page in pages)


def test_pdf_renders_partial_hypotheses_recommendations_and_long_sections():
    report = _report()
    report.report_status = "partial"
    report.investigation_status = "partial"
    long_text = "Read-only diagnostic detail and conditional follow-up. " * 120
    report.root_cause_analysis = RCAResult(
        status="insufficient_evidence",
        incident_id=report.incident_id,
        incident_summary=report.incident_summary,
        hypotheses=[
            RCAHypothesis(
                hypothesis_id="hypothesis:current",
                description="Connection pressure may contribute to checkout latency.",
                supporting_evidence_ids=["logs:current"],
                confidence=0.55,
                status="plausible",
            ),
            RCAHypothesis(
                hypothesis_id="hypothesis:lower-ranked",
                description="A separate dependency issue remains possible.",
                supporting_evidence_ids=["metrics:current"],
                confidence=0.3,
                status="unresolved",
            ),
        ],
        overall_confidence=0.4,
        confidence_explanation="The current signals are incomplete.",
        analysis_summary="No root cause was asserted.",
    )
    report.recommendations = [
        Recommendation(
            recommendation_id="diagnostic:partial",
            title="Collect a read-only time-aligned comparison",
            description=long_text,
            category="diagnostic",
            priority="high",
            urgency="immediate",
            rationale="Current evidence is incomplete; this step gathers verification data.",
            supporting_evidence_ids=["logs:current"],
            related_finding_ids=[],
            expected_impact="Narrow the hypotheses without changing production.",
            implementation_risk="Read-only; do not apply changes based on historical context.",
            implementation_effort="low",
            prerequisites=["Use an authorized read-only account."],
            verification_steps=[long_text],
            rollback_considerations=[
                "Only consider a recovery procedure after a human-approved change."
            ],
        ),
        Recommendation(
            recommendation_id="diagnostic:low",
            title="Review a lower-priority source gap",
            description="Review the lower-priority missing source.",
            category="diagnostic",
            priority="low",
            urgency="planned",
            rationale="This is secondary to current incident checks.",
            supporting_evidence_ids=["metrics:current"],
            verification_steps=["Confirm whether new current evidence is available."],
        ),
    ]

    reader = PdfReader(
        BytesIO(generate_investigation_pdf(report, investigation_id="partial-long"))
    )
    text = "\n".join(page.extract_text() or "" for page in reader.pages)

    assert len(reader.pages) > 2
    assert "Ranked evidence-based hypotheses (unconfirmed)" in text
    assert "Collect a read-only time-aligned comparison" in text
    assert "Read-only diagnostic detail" in text
    assert "Prerequisites" in text
    assert "Conditional / rollback notes" in text
    assert text.index("Collect a read-only time-aligned comparison") < text.index(
        "Review a lower-priority source gap"
    )
    assert text.index("Connection pressure may contribute") < text.index(
        "A separate dependency issue"
    )
    assert "Root cause could not be confirmed" in text
    assert "identified cause" not in text.lower()


def test_pdf_exposes_full_no_evidence_hypothesis_plan_without_fake_confidence():
    report = _report()
    report.supervisor_decision = report.supervisor_decision.model_copy(
        update={
            "decision_status": "no_evidence",
            "evidence_sufficiency": "insufficient",
            "recommended_next_stage": "manual_review",
        }
    )
    report.root_cause_analysis = RCAResult(
        status="insufficient_evidence",
        incident_id=report.incident_id,
        incident_summary=report.incident_summary,
        hypotheses=[
            RCAHypothesis(
                hypothesis_id="context-only",
                description="A transient service-side behavior may be related to the reported symptoms.",
                confidence=None,
                status="unresolved",
                basis="service_symptom_context",
                diagnostic_priority=1,
                diagnostic_rationale="Generic service/symptom context only; no telemetry supports this possibility.",
                missing_evidence=["Current timestamped operational observations."],
                diagnostic_steps=["Collect authorized, read-only current service telemetry."],
                diagnostic_commands=[],
                conditional_solution="If a cause is later supported, prepare a proposal for human review.",
                risk="No operational change is justified without current evidence.",
                verification_steps=["Verify against new, time-aligned current observations."],
            )
        ],
        overall_confidence=None,
        confidence_explanation="No confidence is assigned without current evidence.",
        analysis_summary="No root cause was asserted.",
    )
    report.recommendations = [
        Recommendation(
            recommendation_id="diagnostic-context",
            title="Collect current service observations",
            description="Collect current timestamped observations using read-only access.",
            category="diagnostic",
            priority="medium",
            urgency="within_24_hours",
            rationale="Current evidence is unavailable.",
            supporting_evidence_ids=[],
            related_finding_ids=[],
            confidence=None,
            expected_impact="May narrow the investigation; recovery is not guaranteed.",
            implementation_risk="Do not make changes based on generic possibilities.",
            prerequisites=["Use authorized read-only access."],
            verification_steps=["Confirm collected observations are current."],
        )
    ]

    reader = PdfReader(
        BytesIO(generate_investigation_pdf(report, investigation_id="no-evidence"))
    )
    text = "\n".join(page.extract_text() or "" for page in reader.pages)

    assert "Generic diagnostic possibilities" in text
    assert "prioritized for triage only" in text
    assert "Diagnostic priority 1" in text
    assert "Incident Overview" in text
    assert "Impact assessment" in text
    assert "Problem Investigated" in text
    assert "Evidence & Findings" in text
    assert "Recommendations" in text
    assert "Step-by-Step Troubleshooting & Solutions" in text
    assert "Verification Plan" in text
    assert "Investigation Gaps" in text
    assert "Final Conclusion" in text
    assert "Rationale:" in text
    assert "Missing evidence:" in text
    assert "Troubleshooting steps:" in text
    assert "Conditional solution:" in text
    assert "Risk:" in text
    assert "Verification:" in text
    assert "Collect current service observations" in text
    assert "P2" in text
    assert "Grounded commands / queries" not in text
    assert "qualitative confidence" not in text.lower()
