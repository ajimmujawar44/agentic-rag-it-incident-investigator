import asyncio

import pytest

from app.schemas.evidence import Evidence
from app.schemas.findings import RootCauseFinding
from app.schemas.incident import IncidentRequest
from app.schemas.investigation_report import InvestigationReport
from app.schemas.rca import RCAFinding, RCAResult
from app.schemas.recommendations import Recommendation, RecommendationResult
from app.services.investigation_service import (
    InvestigationExecutionError,
    InvestigationService,
    InvestigationTimeoutError,
    InvalidInvestigationReportError,
    MissingInvestigationReportError,
)


def _report(incident_id, *, status="insufficient_evidence", report_id="report-1"):
    return InvestigationReport(
        report_id=report_id,
        incident_id=incident_id,
        report_status=status,
        incident_summary="Checkout requests are delayed.",
        investigation_status=(
            "insufficient_evidence" if status == "insufficient_evidence" else "partial"
        ),
    )


def _validated_results(incident_id):
    evidence = Evidence(
        evidence_id="application_logs:checkout",
        source_type="application_logs",
        source_name="application logs",
        description="Checkout requests timed out.",
        evidence_classification="current",
        service="checkout",
    )
    finding = RCAFinding(
        finding_id="finding:checkout",
        summary="Checkout requests are timing out.",
        root_cause="The checkout request path is failing.",
        affected_services=["checkout"],
        supporting_evidence_ids=[evidence.evidence_id],
        confidence=0.8,
        confidence_explanation="Current log evidence supports this finding.",
        causal_reasoning="The current log evidence reports checkout timeouts.",
    )
    rca = RCAResult(
        status="completed",
        incident_id=incident_id,
        incident_summary="Checkout requests are delayed.",
        primary_finding=finding,
        overall_confidence=0.8,
        confidence_explanation="Current evidence is available.",
        analysis_summary="A probable cause was identified.",
    )
    recommendations = [
        Recommendation(
            recommendation_id=f"recommendation:{category}",
            category=category,
            supporting_evidence_ids=[evidence.evidence_id],
            related_finding_ids=[finding.finding_id],
        )
        for category in ("corrective", "preventive", "diagnostic")
    ]
    recommendation_result = RecommendationResult(
        status="completed",
        incident_id=incident_id,
        recommendations=recommendations,
        corrective_action_count=1,
        preventive_action_count=1,
        diagnostic_action_count=1,
        overall_summary="Validated recommendations are available.",
        source_rca_finding_ids=[finding.finding_id],
    )
    legacy_finding = RootCauseFinding(
        finding_id=finding.finding_id,
        probable_cause=finding.root_cause,
        confidence=finding.confidence,
        supporting_evidence_ids=list(finding.supporting_evidence_ids),
        contradicting_evidence_ids=list(finding.contradicting_evidence_ids),
        explanation=finding.causal_reasoning,
    )
    report = _report(incident_id, status="partial").model_copy(
        update={
            "root_cause_analysis": rca,
            "root_cause": legacy_finding,
            "recommendations": recommendations,
        }
    )
    return evidence, rca, recommendation_result, report


def _state(report, incident_id, **updates):
    state = {
        "incident_id": incident_id,
        "aggregated_evidence": [],
        "rca_result": None,
        "recommendation_result": None,
        "investigation_report": report,
        "final_report": report,
    }
    state.update(updates)
    return state


@pytest.mark.asyncio
async def test_service_calls_workflow_once_and_returns_partial_report():
    calls = []

    async def workflow_runner(request):
        calls.append(request)
        return _state(
            _report(request.incident_id),
            request.incident_id,
        )

    service = InvestigationService(workflow_runner=workflow_runner)
    result = await service.investigate(
        IncidentRequest(description="Checkout requests are delayed.")
    )

    assert len(calls) == 1
    assert calls[0].incident_id.startswith("INV-")
    assert result.report_status == "insufficient_evidence"
    assert result.incident_id == calls[0].incident_id


@pytest.mark.asyncio
async def test_service_accepts_final_report_field_and_generates_missing_report_id():
    incident_id = "INC-FINAL"

    async def workflow_runner(_request):
        report = _report(incident_id, report_id=None)
        return _state(
            None,
            incident_id,
            final_report=report,
        )

    result = await InvestigationService(
        workflow_runner=workflow_runner
    ).investigate(
        IncidentRequest(
            incident_id=incident_id,
            description="Checkout requests are delayed.",
        )
    )

    assert result.report_id.startswith("report-")
    assert result.incident_id == incident_id


@pytest.mark.asyncio
async def test_service_reports_missing_final_report():
    async def workflow_runner(_request):
        return {"incident_id": "INC-MISSING"}

    with pytest.raises(MissingInvestigationReportError):
        await InvestigationService(
            workflow_runner=workflow_runner
        ).investigate(
            IncidentRequest(
                incident_id="INC-MISSING",
                description="Checkout requests are delayed.",
            )
        )


@pytest.mark.asyncio
async def test_service_rejects_malformed_report():
    async def workflow_runner(_request):
        return _state(
            {"incident_id": "INC-BAD", "report_status": "partial"},
            "INC-BAD",
        )

    with pytest.raises(InvalidInvestigationReportError):
        await InvestigationService(
            workflow_runner=workflow_runner
        ).investigate(
            IncidentRequest(
                incident_id="INC-BAD",
                description="Checkout requests are delayed.",
            )
        )


@pytest.mark.asyncio
async def test_service_rejects_unknown_evidence_reference():
    incident_id = "INC-UNKNOWN-EVIDENCE"
    report = _report(incident_id, status="partial").model_dump(mode="python")
    report["evidence_references"] = [
        {
            "evidence_id": "application_logs:missing",
            "source_type": "application_logs",
            "source_classification": "current",
            "source_name": "application logs",
            "description": "Unregistered evidence.",
        }
    ]

    async def workflow_runner(_request):
        return _state(report, incident_id)

    with pytest.raises(InvalidInvestigationReportError):
        await InvestigationService(
            workflow_runner=workflow_runner
        ).investigate(
            IncidentRequest(
                incident_id=incident_id,
                description="Checkout requests are delayed.",
            )
        )


@pytest.mark.asyncio
async def test_service_rejects_historical_evidence_classified_as_current():
    incident_id = "INC-HISTORICAL"
    report = _report(incident_id, status="partial").model_dump(mode="python")
    report["evidence_references"] = [
        {
            "evidence_id": "historical:one",
            "source_type": "historical_rag",
            "source_classification": "current",
            "source_name": "historical incident",
            "description": "A prior incident.",
        }
    ]

    async def workflow_runner(_request):
        return _state(
            report,
            incident_id,
            aggregated_evidence=[
                {
                    "evidence_id": "historical:one",
                    "source_type": "historical_rag",
                    "source_name": "historical incident",
                    "description": "A prior incident.",
                    "evidence_classification": "current",
                }
            ],
        )

    with pytest.raises(InvalidInvestigationReportError):
        await InvestigationService(
            workflow_runner=workflow_runner
        ).investigate(
            IncidentRequest(
                incident_id=incident_id,
                description="Checkout requests are delayed.",
            )
        )


@pytest.mark.asyncio
async def test_service_preserves_validated_rca_and_recommendations():
    incident_id = "INC-PRESERVE"
    evidence, rca, recommendation_result, report = _validated_results(incident_id)

    async def workflow_runner(_request):
        return _state(
            report,
            incident_id,
            aggregated_evidence=[evidence],
            rca_result=rca,
            recommendation_result=recommendation_result,
        )

    result = await InvestigationService(
        workflow_runner=workflow_runner
    ).investigate(
        IncidentRequest(
            incident_id=incident_id,
            description="Checkout requests are delayed.",
        )
    )

    assert result.root_cause_analysis == rca
    assert result.recommendations == recommendation_result.recommendations


@pytest.mark.asyncio
async def test_service_rejects_report_with_changed_rca_finding_id():
    incident_id = "INC-CHANGED-RCA"
    evidence, rca, recommendation_result, report = _validated_results(incident_id)
    changed_finding = rca.primary_finding.model_copy(
        update={"finding_id": "finding:unvalidated"}
    )
    changed_rca = rca.model_copy(update={"primary_finding": changed_finding})
    changed_report = report.model_copy(
        update={
            "root_cause_analysis": changed_rca,
        }
    )

    async def workflow_runner(_request):
        return _state(
            changed_report,
            incident_id,
            aggregated_evidence=[evidence],
            rca_result=rca,
            recommendation_result=recommendation_result,
        )

    with pytest.raises(InvalidInvestigationReportError):
        await InvestigationService(
            workflow_runner=workflow_runner
        ).investigate(
            IncidentRequest(
                incident_id=incident_id,
                description="Checkout requests are delayed.",
            )
        )


@pytest.mark.asyncio
async def test_service_rejects_unvalidated_recommendation_id():
    incident_id = "INC-CHANGED-RECOMMENDATION"
    evidence, rca, recommendation_result, report = _validated_results(incident_id)
    forged = recommendation_result.recommendations[0].model_copy(
        update={"recommendation_id": "recommendation:forged"}
    )
    changed_report = report.model_copy(
        update={
            "recommendations": [
                forged,
                *recommendation_result.recommendations[1:],
            ]
        }
    )

    async def workflow_runner(_request):
        return _state(
            changed_report,
            incident_id,
            aggregated_evidence=[evidence],
            rca_result=rca,
            recommendation_result=recommendation_result,
        )

    with pytest.raises(InvalidInvestigationReportError):
        await InvestigationService(
            workflow_runner=workflow_runner
        ).investigate(
            IncidentRequest(
                incident_id=incident_id,
                description="Checkout requests are delayed.",
            )
        )


@pytest.mark.asyncio
async def test_service_maps_workflow_failure_without_leaking_exception():
    async def workflow_runner(_request):
        raise RuntimeError("access_token=do-not-return")

    with pytest.raises(InvestigationExecutionError) as raised:
        await InvestigationService(
            workflow_runner=workflow_runner
        ).investigate(
            IncidentRequest(
                incident_id="INC-ERROR",
                description="Checkout requests are delayed.",
            )
        )

    assert "do-not-return" not in str(raised.value)


@pytest.mark.asyncio
async def test_service_maps_workflow_timeout():
    async def workflow_runner(_request):
        await asyncio.sleep(1)
        return {}

    with pytest.raises(InvestigationTimeoutError):
        await InvestigationService(
            timeout_seconds=0.001,
            workflow_runner=workflow_runner,
        ).investigate(
            IncidentRequest(
                incident_id="INC-TIMEOUT",
                description="Checkout requests are delayed.",
            )
        )


@pytest.mark.asyncio
async def test_concurrent_service_calls_keep_request_state_isolated():
    calls = []

    async def workflow_runner(request):
        calls.append(request.incident_id)
        await asyncio.sleep(0)
        return _state(_report(request.incident_id), request.incident_id)

    service = InvestigationService(workflow_runner=workflow_runner)
    first, second = await asyncio.gather(
        service.investigate(
            IncidentRequest(
                incident_id="INC-FIRST",
                description="First incident.",
            )
        ),
        service.investigate(
            IncidentRequest(
                incident_id="INC-SECOND",
                description="Second incident.",
            )
        ),
    )

    assert calls == ["INC-FIRST", "INC-SECOND"]
    assert first.incident_id == "INC-FIRST"
    assert second.incident_id == "INC-SECOND"
    assert first is not second
