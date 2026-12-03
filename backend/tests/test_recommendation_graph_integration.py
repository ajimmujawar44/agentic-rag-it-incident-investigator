import pytest

from app.graph import nodes, workflow
from app.schemas import Evidence, IncidentRequest, RCAFinding, RCAResult
from app.schemas.recommendations import Recommendation, RecommendationResult

_BRANCH_CHANNELS = {
    "historical_rag": ("historical_evidence", "historical_rag"),
    "log_analysis": ("log_evidence", "application_logs"),
    "metrics_analysis": ("metrics_evidence", "service_metrics"),
    "prometheus_analysis": ("prometheus_evidence", "prometheus"),
    "grafana_analysis": ("grafana_evidence", "grafana"),
}


def _current_evidence(incident_id):
    return Evidence(
        evidence_id=f"service_metrics:{incident_id}",
        source_type="service_metrics",
        source_name="metrics",
        description="Database connection pool saturation affected checkout.",
        service="checkout",
    )


def _rca(state, status="completed"):
    finding = (
        RCAFinding(
            finding_id=f"finding:{state['incident_id']}",
            summary="Database connection pool saturation.",
            root_cause="The database connection pool saturated.",
            affected_services=["checkout"],
            supporting_evidence_ids=[f"service_metrics:{state['incident_id']}"],
            confidence=0.8,
            confidence_explanation="Current connection pool evidence supports the cause.",
            causal_reasoning="Pool saturation coincided with the service impact.",
        )
        if status == "completed"
        else None
    )
    return RCAResult(
        status=status,
        incident_id=state.get("incident_id"),
        incident_summary=state["incident_description"],
        primary_finding=finding,
        overall_confidence=0.8 if finding else 0.0,
        confidence_explanation="Validated RCA result.",
        analysis_summary="RCA completed." if finding else "RCA did not complete.",
    )


def _recommendation_result(state):
    finding = state["rca_result"].primary_finding
    recommendations = [
        Recommendation(
            recommendation_id=f"rec-{category}:{state['incident_id']}",
            title=f"{category.title()} database pool action",
            description="Review the database connection pool evidence.",
            category=category,
            priority="high" if category == "corrective" else "medium",
            urgency="within_24_hours",
            rationale="The validated finding supports review of this signal.",
            supporting_evidence_ids=finding.supporting_evidence_ids,
            related_finding_ids=[finding.finding_id],
            affected_services=["checkout"],
            expected_impact="Improve service stability.",
            implementation_risk="Review before changes.",
            implementation_effort="medium",
            verification_steps=["Compare the affected service to current evidence."],
            confidence=0.8,
        )
        for category in ("corrective", "preventive", "diagnostic")
    ]
    return RecommendationResult(
        status="completed",
        incident_id=state["incident_id"],
        recommendations=recommendations,
        corrective_action_count=1,
        preventive_action_count=1,
        diagnostic_action_count=1,
        overall_summary="Mocked recommendation result.",
        source_rca_finding_ids=[finding.finding_id],
    )


def _mock_graph(
    monkeypatch, *, rca_status="completed", supervisor_status="ready_for_rca"
):
    for branch_name, (channel, source_type) in _BRANCH_CHANNELS.items():
        async def branch(state, name=branch_name, target=channel, source=source_type):
            incident_id = state["incident_id"]
            return {
                target: [
                    Evidence(
                        evidence_id=f"{source}:{incident_id}",
                        source_type=source,
                        source_name=name,
                        description=f"Evidence from {name}.",
                    )
                ],
                "errors": [],
                "warnings": [],
            }

        monkeypatch.setattr(workflow, f"{branch_name}_node", branch)

    async def supervisor(_state):
        return {
            "supervisor_decision": {"decision_status": supervisor_status},
            "errors": [],
            "warnings": [],
        }

    async def rca_node(state):
        result = _rca(state, rca_status)
        return {
            "rca_result": result,
            "recommendation_result": (
                None
                if rca_status == "completed"
                else RecommendationResult(
                    status=(
                        "insufficient_evidence"
                        if rca_status == "insufficient_evidence"
                        else "skipped"
                    ),
                    incident_id=state.get("incident_id"),
                    overall_summary="Recommendation generation was safely skipped.",
                    corrective_action_count=0,
                    preventive_action_count=0,
                    diagnostic_action_count=0,
                )
            ),
            "current_stage": "root_cause_analysis",
            "errors": [],
            "warnings": [],
        }

    async def recommendations(state):
        return _recommendation_result(state)

    async def report(state):
        return {
            "investigation_report": None,
            "final_report": None,
            "current_stage": "report_generation",
        }

    monkeypatch.setattr(workflow, "supervisor_node", supervisor)
    monkeypatch.setattr(workflow, "root_cause_analysis_node", rca_node)
    monkeypatch.setattr(workflow, "report_generation_node", report)
    monkeypatch.setattr(nodes, "generate_recommendations", recommendations)
    monkeypatch.setattr(
        workflow, "investigation_graph", workflow.build_investigation_graph()
    )


def test_graph_registers_recommendation_node_and_conditional_route(monkeypatch):
    _mock_graph(monkeypatch)
    graph = workflow.build_investigation_graph()
    edges = {(edge.source, edge.target) for edge in graph.get_graph().edges}

    assert workflow.RECOMMENDATION_NODE in graph.get_graph().nodes
    assert (workflow.RCA_NODE, workflow.RECOMMENDATION_NODE) in edges
    assert (workflow.RECOMMENDATION_NODE, workflow.REPORT_NODE) in edges
    assert (workflow.REPORT_NODE, "__end__") in edges


@pytest.mark.asyncio
async def test_completed_rca_flows_to_recommendation_and_persists_result(monkeypatch):
    _mock_graph(monkeypatch)

    result = await workflow.run_investigation(
        IncidentRequest(
            incident_id="INC-GRAPH",
            description="Checkout is degraded.",
            affected_service="checkout",
        )
    )

    assert result["rca_result"].status == "completed"
    assert result["recommendation_result"].status == "completed"
    assert len(result["recommendations"]) == 3
    assert result["current_stage"] == "report_generation"
    assert result["recommendation_result"].source_rca_finding_ids == [
        "finding:INC-GRAPH"
    ]


@pytest.mark.asyncio
async def test_partial_supervisor_assessment_still_generates_recommendations(monkeypatch):
    _mock_graph(monkeypatch, supervisor_status="needs_more_evidence")

    result = await workflow.run_investigation(
        IncidentRequest(
            incident_id="INC-PARTIAL-RECOMMEND",
            description="Checkout is degraded and further evidence is needed.",
            affected_service="checkout",
        )
    )

    assert result["supervisor_decision"]["decision_status"] == "needs_more_evidence"
    assert result["rca_result"].status == "completed"
    assert result["recommendation_result"].status == "completed"
    assert len(result["recommendations"]) == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("rca_status", ["failed", "skipped", "insufficient_evidence"])
async def test_noncompleted_rca_terminates_without_recommendation_node(
    monkeypatch, rca_status
):
    _mock_graph(monkeypatch, rca_status=rca_status)

    result = await workflow.run_investigation(
        IncidentRequest(
            incident_id=f"INC-{rca_status.upper()}",
            description="Checkout is degraded.",
            affected_service="checkout",
        )
    )

    assert result["rca_result"].status == rca_status
    assert result["recommendation_result"].status in {
        "skipped",
        "insufficient_evidence",
    }
    assert result["recommendations"] == []
    assert result["current_stage"] == "report_generation"


def test_rca_router_rejects_malformed_and_noncompleted_results():
    assert workflow.route_after_rca({"rca_result": {"invalid": True}}) == workflow.REPORT_NODE
    assert workflow.route_after_rca(
        {"rca_result": _rca({"incident_id": "INC-X", "incident_description": "x"}, "failed")}
    ) == workflow.REPORT_NODE


def test_rca_router_allows_currently_supported_unconfirmed_hypotheses():
    current = _current_evidence("INC-HYPOTHESIS")
    rca = RCAResult(
        status="insufficient_evidence",
        incident_id="INC-HYPOTHESIS",
        incident_summary="Checkout is degraded.",
        hypotheses=[
            {
                "hypothesis_id": "hypothesis:current",
                "description": "Connection-pool pressure may be relevant.",
                "supporting_evidence_ids": [current.evidence_id],
                "confidence": 0.4,
                "status": "unresolved",
            }
        ],
        overall_confidence=0.4,
        confidence_explanation="Signals are incomplete.",
        analysis_summary="No cause was established.",
    )

    assert workflow.route_after_rca(
        {"rca_result": rca, "aggregated_evidence": [current]}
    ) == workflow.RECOMMENDATION_NODE
    historical = current.model_copy(
        update={
            "evidence_id": "historical:INC-HYPOTHESIS",
            "source_type": "historical_rag",
            "evidence_classification": "historical",
        }
    )
    historical_rca = rca.model_copy(
        update={
            "hypotheses": [
                rca.hypotheses[0].model_copy(
                    update={"supporting_evidence_ids": [historical.evidence_id]}
                )
            ]
        }
    )
    assert workflow.route_after_rca(
        {"rca_result": historical_rca, "aggregated_evidence": [historical]}
    ) == workflow.REPORT_NODE


def test_rca_router_allows_context_only_hypotheses_without_evidence():
    rca = RCAResult(
        status="insufficient_evidence",
        incident_id="INC-CONTEXT-ONLY",
        incident_summary="Checkout is degraded.",
        hypotheses=[
            {
                "hypothesis_id": "hypothesis:context",
                "description": "A transient service-side behavior may be relevant.",
                "confidence": None,
                "status": "unresolved",
                "basis": "service_symptom_context",
            }
        ],
        overall_confidence=None,
        confidence_explanation="No confidence is assigned.",
        analysis_summary="No root cause was asserted.",
    )

    assert workflow.route_after_rca(
        {"rca_result": rca, "aggregated_evidence": []}
    ) == workflow.RECOMMENDATION_NODE


@pytest.mark.asyncio
async def test_graph_state_is_isolated_between_incidents(monkeypatch):
    _mock_graph(monkeypatch)

    first, second = await pytest.importorskip("asyncio").gather(
        workflow.run_investigation(
            IncidentRequest(
                incident_id="INC-FIRST",
                description="First incident.",
                affected_service="checkout",
            )
        ),
        workflow.run_investigation(
            IncidentRequest(
                incident_id="INC-SECOND",
                description="Second incident.",
                affected_service="checkout",
            )
        ),
    )

    assert first["recommendation_result"].incident_id == "INC-FIRST"
    assert second["recommendation_result"].incident_id == "INC-SECOND"
    assert all(
        "INC-SECOND" not in item.recommendation_id
        for item in first["recommendations"]
    )
    assert all(
        "INC-FIRST" not in item.recommendation_id
        for item in second["recommendations"]
    )
