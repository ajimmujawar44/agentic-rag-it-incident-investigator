import asyncio

import pytest

from app.agents import report_generation_agent as report_agent
from app.schemas import Evidence, InvestigationDecision, RCAFinding, RCAResult
from app.schemas.recommendations import Recommendation, RecommendationResult
from app.schemas.supervisor import DecisionStatement


class MockStructuredModel:
    def __init__(self, response=None, error=None, delay=0, responses=None):
        self.response = response
        self.error = error
        self.delay = delay
        self.responses = list(responses) if responses is not None else None
        self.calls = 0
        self.messages = None

    async def ainvoke(self, messages):
        self.calls += 1
        self.messages = messages

        if self.delay:
            await asyncio.sleep(self.delay)

        if self.error:
            raise self.error

        if self.responses is not None:
            return self.responses.pop(0)

        return self.response

def _narrative(**overrides):
    return {
        "executive_summary": (
            "Checkout experienced a database connection pool incident."
        ),
        "conclusion": (
            "Current evidence supports a probable database connection pool cause."
        ),
        "supporting_evidence_ids": ["metric-current"],
        **overrides,
    }


def _state(*, include_rca=True, include_recommendations=True):
    current = Evidence(
        evidence_id="metric-current",
        source_type="service_metrics",
        source_name="metrics",
        description="Checkout database connection pool saturation observed.",
        service="checkout",
        observed_at="2026-01-01T00:02:00Z",
    )
    historical = Evidence(
        evidence_id="rag-history",
        source_type="historical_rag",
        source_name="incident-store",
        description="A previous incident involved connection pressure.",
        service="checkout",
        observed_at="2025-12-01T00:00:00Z",
    )
    decision = InvestigationDecision(
        incident_id="INC-REPORT",
        decision_status="ready_for_rca",
        evidence_sufficiency="sufficient",
        evidence_summary="Current metrics support further analysis.",
        source_assessments=[],
        supporting_evidence_ids=[current.evidence_id],
        observed_facts=[
            DecisionStatement(
                statement="Connection pressure was observed.",
                statement_type="observed_fact",
                evidence_ids=[current.evidence_id],
            )
        ],
        historical_context=[
            DecisionStatement(
                statement="A similar prior incident was retrieved.",
                statement_type="historical_context",
                evidence_ids=[historical.evidence_id],
            )
        ],
        historical_current_alignment="aligned",
        confidence=0.8,
        decision_rationale="The current signal supports RCA.",
        recommended_next_stage="root_cause_analysis",
    )
    rca = RCAResult(
        status="completed",
        incident_id="INC-REPORT",
        incident_summary="Checkout connection errors.",
        primary_finding=RCAFinding(
            finding_id="finding-db",
            summary="The checkout database connection pool saturated.",
            root_cause="Database connection pool saturation.",
            affected_services=["checkout"],
            supporting_evidence_ids=[current.evidence_id],
            confidence=0.8,
            confidence_explanation="Current metrics support this cause.",
            causal_reasoning="The current pool signal aligns with the incident.",
        ),
        historical_context=[
            DecisionStatement(
                statement="A similar connection issue occurred previously.",
                statement_type="historical_context",
                evidence_ids=[historical.evidence_id],
            )
        ],
        overall_confidence=0.8,
        confidence_explanation="Current support is available.",
        analysis_summary="Current evidence supports a probable cause.",
    )
    recommendations = [
        Recommendation(
            recommendation_id=f"recommendation-{category}",
            title=f"{category.title()} database connection action",
            description="Review connection pool behavior.",
            category=category,
            rationale="The validated RCA identifies connection pool saturation.",
            supporting_evidence_ids=[current.evidence_id],
            related_finding_ids=["finding-db"],
            affected_services=["checkout"],
            verification_steps=["Compare acquisition latency to current evidence."],
            confidence=0.8,
        )
        for category in ("corrective", "preventive", "diagnostic")
    ]
    result = RecommendationResult(
        status="completed",
        incident_id="INC-REPORT",
        recommendations=recommendations,
        corrective_action_count=1,
        preventive_action_count=1,
        diagnostic_action_count=1,
        overall_summary="Validated next steps for the database connection finding.",
        source_rca_finding_ids=["finding-db"],
    )
    return {
        "incident_id": "INC-REPORT",
        "incident_description": "Checkout is experiencing connection errors.",
        "affected_service": "checkout",
        "severity": "high",
        "investigation_status": "success",
        "aggregated_evidence": [current, historical],
        "supervisor_decision": decision,
        "rca_result": rca if include_rca else None,
        "recommendation_result": result if include_recommendations else None,
        "observations": [],
        "rag_observations": [],
        "evidence_gaps": [],
        "errors": [],
        "warnings": [],
    }


def _install_model(monkeypatch, response=None, error=None, delay=0, responses=None):
    mock = MockStructuredModel(
        response=response,
        error=error,
        delay=delay,
        responses=responses,
    )
    monkeypatch.setattr(
        report_agent, "create_nvidia_llm", lambda **_kwargs: mock
    )
    return mock


@pytest.mark.asyncio
async def test_report_uses_validated_findings_and_preserves_history_as_context(
    monkeypatch,
):
    mock = _install_model(monkeypatch, _narrative())

    report = await report_agent.generate_investigation_report(_state())

    assert mock.messages is not None
    assert (
        report_agent.ReportNarrativeDraft.model_json_schema()["title"]
        in mock.messages[0].content
    )
    assert "Return exactly one valid JSON object" in mock.messages[0].content
    assert "If validated_rca is null or has no primary_finding" in mock.messages[0].content
    assert report.report_status == "completed"
    assert report.root_cause_analysis.primary_finding.finding_id == "finding-db"
    assert len(report.recommendations) == 3
    assert [item.category for item in report.recommendations] == [
        "corrective",
        "preventive",
        "diagnostic",
    ]
    assert {
        item.evidence_id: item.source_classification
        for item in report.evidence_references
    } == {"metric-current": "current", "rag-history": "historical"}
    assert report.executive_summary.supporting_evidence_ids == ["metric-current"]
    assert report.investigation_metadata.recommendation_status == "completed"


@pytest.mark.asyncio
async def test_narrative_allows_generic_service_and_occurrence_terms(monkeypatch):
    _install_model(
        monkeypatch,
        _narrative(
            executive_summary="Checkout service was observed.",
            conclusion="Connection pool saturation occurred.",
        ),
    )

    report = await report_agent.generate_investigation_report(_state())

    assert report.report_status == "completed"
    assert report.executive_summary.description == "Checkout service was observed."


@pytest.mark.asyncio
async def test_report_preserves_partial_diagnostics_without_asserting_a_cause(
    monkeypatch,
):
    state = _state()
    current = state["aggregated_evidence"][0]
    state["supervisor_decision"] = state["supervisor_decision"].model_copy(
        update={
            "decision_status": "needs_more_evidence",
            "evidence_sufficiency": "partial",
            "recommended_next_stage": "additional_evidence_collection",
        }
    )
    state["rca_result"] = RCAResult(
        status="insufficient_evidence",
        incident_id="INC-REPORT",
        incident_summary="Checkout connection errors.",
        hypotheses=[
            {
                "hypothesis_id": "hypothesis-db",
                "description": "Connection pressure may contribute to checkout errors.",
                "supporting_evidence_ids": [current.evidence_id],
                "confidence": 0.5,
                "status": "plausible",
            }
        ],
        overall_confidence=0.4,
        confidence_explanation="The evidence is incomplete.",
        analysis_summary="No root cause was established.",
    )
    diagnostic = Recommendation(
        recommendation_id="recommendation-diagnostic-partial",
        title="Collect a read-only connection-pool comparison",
        description="Compare current connection-pool observations.",
        category="diagnostic",
        priority="high",
        rationale="Additional current evidence is needed.",
        supporting_evidence_ids=[current.evidence_id],
        verification_steps=["Compare the result with current incident observations."],
    )
    state["recommendation_result"] = RecommendationResult(
        status="partial",
        incident_id="INC-REPORT",
        recommendations=[diagnostic],
        corrective_action_count=0,
        preventive_action_count=0,
        diagnostic_action_count=1,
        overall_summary="A diagnostic action is available while cause remains unconfirmed.",
        warnings=["No probable cause was established."],
    )
    mock = _install_model(
        monkeypatch,
        {
            "executive_summary": "Current evidence remains incomplete.",
            "conclusion": "No cause was established; collect additional evidence.",
            "supporting_evidence_ids": [current.evidence_id],
        },
    )

    report = await report_agent.generate_investigation_report(state)

    assert report.report_status == "partial"
    assert report.root_cause_analysis.primary_finding is None
    assert [item.recommendation_id for item in report.recommendations] == [
        "recommendation-diagnostic-partial"
    ]
    assert report.investigation_metadata.recommendation_status == "partial"
    assert mock.calls == 0
    assert any("no validated primary finding" in item for item in report.warnings)


@pytest.mark.asyncio
async def test_invalid_model_output_keeps_deterministic_evidence_grounded_report(
    monkeypatch,
):
    _install_model(monkeypatch, _narrative(supporting_evidence_ids=["invented-id"]))

    report = await report_agent.generate_investigation_report(_state())

    assert report.report_status == "partial"
    assert report.root_cause_analysis.primary_finding.finding_id == "finding-db"
    assert [item.recommendation_id for item in report.recommendations] == [
        "recommendation-corrective",
        "recommendation-preventive",
        "recommendation-diagnostic",
    ]
    assert any("narrative" in warning.lower() for warning in report.warnings)
    assert report.investigation_metadata.errors


@pytest.mark.parametrize(
    "invalid_response",
    [
        "not valid json",
        {
            "executive_summary": "Checkout errors were reported.",
            "unexpected_field": "not allowed",
        },
    ],
)
@pytest.mark.asyncio
async def test_invalid_narrative_response_retries_once_and_recovers(
    monkeypatch, invalid_response
):
    mock = _install_model(
        monkeypatch,
        responses=[invalid_response, _narrative()],
    )

    report = await report_agent.generate_investigation_report(_state())

    assert mock.calls == 2
    assert report.report_status == "completed"
    assert report.executive_summary.supporting_evidence_ids == ["metric-current"]
    assert any("schema-correction retry" in item for item in report.warnings)


@pytest.mark.asyncio
async def test_model_failure_and_timeout_use_safe_deterministic_fallback(
    monkeypatch,
):
    _install_model(monkeypatch, error=RuntimeError("provider unavailable"))
    failed_report = await report_agent.generate_investigation_report(_state())
    assert failed_report.report_status == "partial"
    assert failed_report.root_cause_analysis.primary_finding.finding_id == "finding-db"
    assert failed_report.recommendations

    timeout_model = _install_model(monkeypatch, _narrative(), delay=0.05)
    monkeypatch.setattr(report_agent, "MODEL_TIMEOUT_SECONDS", 0.001)
    timeout_report = await report_agent.generate_investigation_report(_state())
    assert timeout_model.calls == 1
    assert timeout_report.report_status == "partial"
    assert timeout_report.root_cause_analysis.primary_finding.finding_id == "finding-db"
    assert timeout_report.recommendations


@pytest.mark.asyncio
async def test_insufficient_investigation_produces_partial_report_without_inventing_rca(
    monkeypatch,
):
    _install_model(monkeypatch, _narrative(supporting_evidence_ids=[]))
    state = _state(include_rca=False, include_recommendations=False)
    state["aggregated_evidence"] = []
    state["supervisor_decision"] = None
    state["investigation_status"] = "no_evidence"

    report = await report_agent.generate_investigation_report(state)

    assert report.report_status == "insufficient_evidence"
    assert report.root_cause_analysis is None
    assert report.recommendations == []
    assert "Root cause analysis" in report.missing_sections


@pytest.mark.asyncio
async def test_historical_evidence_cannot_be_used_as_current_recommendation_support(
    monkeypatch,
):
    _install_model(monkeypatch, _narrative())
    state = _state()
    result = state["recommendation_result"]
    historical_recommendations = [
        item.model_copy(
            update={"supporting_evidence_ids": ["rag-history"]}
        )
        for item in result.recommendations
    ]
    state["recommendation_result"] = result.model_copy(
        update={"recommendations": historical_recommendations}
    )

    report = await report_agent.generate_investigation_report(state)

    assert report.recommendations == []
    assert report.investigation_metadata.recommendation_status is None
    assert any(
        "historical evidence" in warning.lower() for warning in report.warnings
    )


@pytest.mark.asyncio
async def test_missing_rca_is_explicit_and_does_not_invent_a_cause(monkeypatch):
    _install_model(
        monkeypatch,
        _narrative(
            executive_summary="Checkout errors were reported.",
            conclusion=(
                "A validated RCA is unavailable; the available evidence and "
                "uncertainty are recorded."
            ),
        ),
    )
    state = _state(include_rca=False, include_recommendations=False)

    report = await report_agent.generate_investigation_report(state)

    assert report.root_cause_analysis is None
    assert report.root_cause is None
    assert report.report_status == "partial"
    assert "Root cause analysis" in report.missing_sections
    assert report.conclusion.root_cause_established is False


@pytest.mark.asyncio
async def test_incomplete_rca_is_preserved_as_inconclusive(monkeypatch):
    _install_model(
        monkeypatch,
        _narrative(
            executive_summary="Checkout errors were reported.",
            conclusion=(
                "The RCA was inconclusive; current evidence does not establish "
                "a root cause."
            ),
        ),
    )
    state = _state(include_rca=False, include_recommendations=False)
    state["rca_result"] = RCAResult(
        status="insufficient_evidence",
        incident_id="INC-REPORT",
        incident_summary="Checkout connection errors remain unexplained.",
        overall_confidence=0.0,
        confidence_explanation="The available evidence is insufficient.",
        analysis_summary="No cause was established.",
    )

    report = await report_agent.generate_investigation_report(state)

    assert report.root_cause_analysis.status == "insufficient_evidence"
    assert report.root_cause is None
    assert report.report_status == "insufficient_evidence"
    assert report.conclusion.root_cause_established is False


@pytest.mark.asyncio
async def test_missing_recommendations_are_reported_without_invention(monkeypatch):
    _install_model(monkeypatch, _narrative())
    state = _state(include_recommendations=False)

    report = await report_agent.generate_investigation_report(state)

    assert report.root_cause_analysis.primary_finding.finding_id == "finding-db"
    assert report.root_cause_analysis.root_cause_status == "probable"
    assert report.conclusion.root_cause_established is False
    assert "unconfirmed" in report.conclusion.outcome
    assert report.recommendations == []
    assert report.investigation_metadata.recommendation_status is None
    assert "Validated recommendations" in report.missing_sections


@pytest.mark.asyncio
async def test_misclassified_historical_evidence_is_excluded(monkeypatch):
    _install_model(monkeypatch, _narrative())
    state = _state()
    state["aggregated_evidence"] = [
        state["aggregated_evidence"][0],
        {
            **state["aggregated_evidence"][1].model_dump(mode="python"),
            "evidence_classification": "current",
        },
    ]

    report = await report_agent.generate_investigation_report(state)

    assert {item.evidence_id for item in report.evidence_references} == {
        "metric-current"
    }
    assert report.report_status == "partial"
    assert any("RCA validation failed" in item for item in report.warnings)
    assert report.investigation_metadata.errors


@pytest.mark.asyncio
async def test_invalid_rca_evidence_id_is_omitted(monkeypatch):
    _install_model(
        monkeypatch,
        _narrative(
            executive_summary="Checkout errors were reported.",
            conclusion="A validated RCA result is unavailable.",
        ),
    )
    state = _state()
    finding = state["rca_result"].primary_finding.model_copy(
        update={"supporting_evidence_ids": ["invented-evidence"]}
    )
    state["rca_result"] = state["rca_result"].model_copy(
        update={"primary_finding": finding}
    )
    state["recommendation_result"] = None

    report = await report_agent.generate_investigation_report(state)

    assert report.root_cause_analysis is None
    assert report.recommendations == []
    assert any("RCA validation failed" in item for item in report.warnings)


@pytest.mark.asyncio
async def test_invalid_rca_finding_id_invalidates_recommendations_only(monkeypatch):
    _install_model(monkeypatch, _narrative())
    state = _state()
    state["recommendation_result"] = state["recommendation_result"].model_copy(
        update={"source_rca_finding_ids": ["invented-finding"]}
    )

    report = await report_agent.generate_investigation_report(state)

    assert report.root_cause_analysis.primary_finding.finding_id == "finding-db"
    assert report.recommendations == []
    assert report.investigation_metadata.recommendation_status is None
    assert any("Recommendation result validation failed" in item for item in report.warnings)


@pytest.mark.asyncio
async def test_unsupported_narrative_claims_trigger_deterministic_fallback(monkeypatch):
    unsupported_claims = [
        "Checkout recovered in 3 minutes.",
        "Payments API recovered successfully.",
        "Checkout recovered at 2026-02-01T04:05:06Z.",
        "Checkout was caused by leaked credentials.",
        "Restart the checkout service immediately.",
        "The incident caused significant customer losses.",
        "A TLS handshake deadlock explains the checkout failures.",
    ]
    for unsupported in unsupported_claims:
        _install_model(
            monkeypatch,
            _narrative(
                executive_summary=unsupported,
                conclusion=unsupported,
            ),
        )

        report = await report_agent.generate_investigation_report(_state())

        assert report.report_status == "partial"
        assert report.root_cause_analysis.primary_finding.finding_id == "finding-db"
        assert [item.recommendation_id for item in report.recommendations] == [
            "recommendation-corrective",
            "recommendation-preventive",
            "recommendation-diagnostic",
        ]
        assert any("deterministic" in warning.lower() for warning in report.warnings)


@pytest.mark.asyncio
async def test_malformed_structured_output_uses_deterministic_fallback(monkeypatch):
    _install_model(
        monkeypatch,
        {
            "executive_summary": "Checkout errors were reported.",
            "unexpected_field": "not allowed",
        },
    )

    report = await report_agent.generate_investigation_report(_state())

    assert report.report_status == "partial"
    assert report.root_cause_analysis.primary_finding.finding_id == "finding-db"
    assert any("deterministic" in warning.lower() for warning in report.warnings)


@pytest.mark.asyncio
async def test_report_preserves_complete_validated_rca_and_recommendations(monkeypatch):
    _install_model(monkeypatch, _narrative())
    state = _state()
    original_rca = state["rca_result"]
    original_recommendations = state["recommendation_result"].model_copy(
        update={
            "recommendations": [
                item.model_copy(
                    update={
                        "priority": "critical",
                        "implementation_risk": "Changes can disrupt checkout.",
                        "requires_human_approval": True,
                        "verification_steps": ["Compare current pool saturation."],
                        "rollback_considerations": ["Restore the previous pool limits."],
                    }
                )
                for item in state["recommendation_result"].recommendations
            ]
        }
    )
    state["recommendation_result"] = original_recommendations

    report = await report_agent.generate_investigation_report(state)

    assert report.root_cause_analysis == original_rca
    expected_recommendations = [
        item.model_copy(update={"priority_code": "P0"})
        for item in original_recommendations.recommendations
    ]
    assert report.recommendations == expected_recommendations
    assert all(item.priority == "critical" and item.priority_code == "P0"
               for item in report.recommendations)
