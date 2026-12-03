import asyncio

import pytest

from app.agents import report_generation_agent
from app.graph import workflow
from app.schemas import Evidence, IncidentRequest
from app.schemas.rca import RCAFinding, RCAResult
from app.schemas.recommendations import RecommendationResult


_BRANCH_CHANNELS = {
    "historical_rag": ("historical_evidence", "historical_rag"),
    "log_analysis": ("log_evidence", "application_logs"),
    "metrics_analysis": ("metrics_evidence", "service_metrics"),
    "prometheus_analysis": ("prometheus_evidence", "prometheus"),
    "grafana_analysis": ("grafana_evidence", "grafana"),
}


def _install_graph(monkeypatch, *, decision_status="ready_for_rca"):
    observed = {"recommendation": [], "report": []}
    for branch_name, (channel, source_type) in _BRANCH_CHANNELS.items():
        async def branch(state, target=channel, source=source_type, name=branch_name):
            incident_id = state["incident_id"]
            return {
                target: [
                    Evidence(
                        evidence_id=f"{source}:{incident_id}",
                        source_type=source,
                        source_name=name,
                        description=f"Evidence for {incident_id}.",
                        service="checkout",
                    )
                ]
            }

        monkeypatch.setattr(workflow, f"{branch_name}_node", branch)

    async def supervisor(state):
        return {
            "supervisor_decision": {"decision_status": decision_status},
            "errors": [],
            "warnings": [],
        }

    async def rca(state):
        evidence = next(
            item
            for item in state["aggregated_evidence"]
            if item.source_type == "application_logs"
        )
        return {
            "rca_result": RCAResult(
                status="completed",
                incident_id=state["incident_id"],
                incident_summary=state["incident_description"],
                primary_finding=RCAFinding(
                    finding_id=f"finding:{state['incident_id']}",
                    summary="Current evidence supports a checkout issue.",
                    root_cause="A checkout service issue.",
                    affected_services=["checkout"],
                    supporting_evidence_ids=[evidence.evidence_id],
                    confidence=0.8,
                    confidence_explanation="Current log support.",
                    causal_reasoning="The current log record supports the cause.",
                ),
                overall_confidence=0.8,
                confidence_explanation="Current evidence is available.",
                analysis_summary="A probable cause was identified.",
            ),
            "errors": [],
            "warnings": [],
        }

    async def recommendation(state):
        observed["recommendation"].append(state["incident_id"])
        return {
            "recommendation_result": {
                "status": "skipped",
                "incident_id": state["incident_id"],
                "recommendations": [],
                "corrective_action_count": 0,
                "preventive_action_count": 0,
                "diagnostic_action_count": 0,
                "overall_summary": "Mock recommendation result.",
            },
            "recommendations": [],
        }

    async def report(state):
        observed["report"].append(
            (
                state["incident_id"],
                state.get("rca_result"),
                state.get("recommendation_result"),
                {item.evidence_id for item in state["aggregated_evidence"]},
            )
        )
        return {
            "investigation_report": f"report:{state['incident_id']}",
            "final_report": f"report:{state['incident_id']}",
            "current_stage": "report_generation",
        }

    monkeypatch.setattr(workflow, "supervisor_node", supervisor)
    monkeypatch.setattr(workflow, "root_cause_analysis_node", rca)
    monkeypatch.setattr(workflow, "recommendation_node", recommendation)
    monkeypatch.setattr(workflow, "report_generation_node", report)
    monkeypatch.setattr(
        workflow, "investigation_graph", workflow.build_investigation_graph()
    )
    return observed


def test_conditional_routes_send_all_terminal_investigations_to_report():
    assert workflow.route_after_supervisor(
        {"supervisor_decision": {"decision_status": "needs_more_evidence"}}
    ) == workflow.RCA_NODE
    assert workflow.route_after_supervisor(
        {"supervisor_decision": {"decision_status": "conflicting_evidence"}}
    ) == workflow.RCA_NODE
    assert workflow.route_after_supervisor(
        {"supervisor_decision": {"decision_status": "no_evidence"}}
    ) == workflow.RCA_NODE
    assert workflow.route_after_supervisor(
        {"supervisor_decision": {"decision_status": "unrecognized"}}
    ) == workflow.REPORT_NODE
    assert workflow.route_after_supervisor(
        {"supervisor_decision": {"decision_status": "ready_for_rca"}}
    ) == workflow.RCA_NODE
    assert workflow.route_after_rca({"rca_result": None}) == workflow.REPORT_NODE


def test_graph_has_report_node_after_recommendations_and_early_decisions(monkeypatch):
    _install_graph(monkeypatch)
    graph = workflow.build_investigation_graph()
    edges = {(edge.source, edge.target) for edge in graph.get_graph().edges}

    assert workflow.REPORT_NODE in graph.get_graph().nodes
    assert (workflow.RECOMMENDATION_NODE, workflow.REPORT_NODE) in edges
    assert (workflow.REPORT_NODE, "__end__") in edges
    assert (workflow.SUPERVISOR_NODE, workflow.REPORT_NODE) in edges
    assert (workflow.RCA_NODE, workflow.REPORT_NODE) in edges


@pytest.mark.asyncio
async def test_ready_investigation_passes_rca_and_recommendations_to_report(monkeypatch):
    observed = _install_graph(monkeypatch)
    result = await workflow.run_investigation(
        IncidentRequest(
            incident_id="INC-REPORT-READY",
            description="Checkout requests are failing.",
            affected_service="checkout",
        )
    )

    assert result["investigation_report"] == "report:INC-REPORT-READY"
    assert observed["recommendation"] == ["INC-REPORT-READY"]
    assert observed["report"][0][0] == "INC-REPORT-READY"
    assert observed["report"][0][1].status == "completed"
    assert observed["report"][0][2]["status"] == "skipped"
    assert len(observed["report"][0][3]) == len(_BRANCH_CHANNELS)


@pytest.mark.asyncio
async def test_partial_supervisor_runs_rca_and_recommendations_before_report(
    monkeypatch,
):
    observed = _install_graph(monkeypatch, decision_status="needs_more_evidence")
    result = await workflow.run_investigation(
        IncidentRequest(
            incident_id="INC-REPORT-PARTIAL",
            description="Checkout evidence is incomplete.",
        )
    )

    assert result["investigation_report"] == "report:INC-REPORT-PARTIAL"
    assert observed["recommendation"] == ["INC-REPORT-PARTIAL"]
    assert observed["report"][0][1].status == "completed"
    assert observed["report"][0][2]["status"] == "skipped"


@pytest.mark.asyncio
async def test_reports_remain_isolated_between_concurrent_incidents(monkeypatch):
    observed = _install_graph(monkeypatch)
    first, second = await asyncio.gather(
        workflow.run_investigation(
            IncidentRequest(
                incident_id="INC-REPORT-A",
                description="First incident.",
            )
        ),
        workflow.run_investigation(
            IncidentRequest(
                incident_id="INC-REPORT-B",
                description="Second incident.",
            )
        ),
    )

    assert first["investigation_report"] == "report:INC-REPORT-A"
    assert second["investigation_report"] == "report:INC-REPORT-B"
    first_ids = next(item[3] for item in observed["report"] if item[0] == "INC-REPORT-A")
    second_ids = next(item[3] for item in observed["report"] if item[0] == "INC-REPORT-B")
    assert first_ids.isdisjoint(second_ids)


@pytest.mark.asyncio
async def test_graph_executes_real_final_report_node_with_mocked_model(monkeypatch):
    class MockNarrativeModel:
        model = "mock-nvidia"

        def with_structured_output(self, _schema):
            return self

        async def ainvoke(self, _messages):
            return {
                "executive_summary": (
                    "Checkout evidence supports a probable checkout request failure."
                ),
                "conclusion": (
                    "The validated RCA identifies checkout request failure as a "
                    "probable cause."
                ),
                "supporting_evidence_ids": ["application_logs:INC-REPORT-FINAL"],
            }

    monkeypatch.setattr(
        report_generation_agent,
        "create_nvidia_llm",
        lambda: MockNarrativeModel(),
    )
    for branch_name, (channel, source_type) in _BRANCH_CHANNELS.items():
        async def branch(
            state,
            target=channel,
            source=source_type,
            name=branch_name,
        ):
            return {
                target: [
                    Evidence(
                        evidence_id=f"{source}:{state['incident_id']}",
                        source_type=source,
                        source_name=name,
                        description=f"Checkout evidence from {name}.",
                        service="checkout",
                    )
                ]
            }

        monkeypatch.setattr(workflow, f"{branch_name}_node", branch)

    async def supervisor(_state):
        return {
            "supervisor_decision": {"decision_status": "ready_for_rca"},
            "errors": [],
            "warnings": [],
        }

    async def rca(state):
        evidence = next(
            item
            for item in state["aggregated_evidence"]
            if item.source_type == "application_logs"
        )
        return {
            "rca_result": RCAResult(
                status="completed",
                incident_id=state["incident_id"],
                incident_summary=state["incident_description"],
                primary_finding=RCAFinding(
                    finding_id="finding-final",
                    summary="Checkout request failure.",
                    root_cause="Checkout request failure.",
                    affected_services=["checkout"],
                    supporting_evidence_ids=[evidence.evidence_id],
                    confidence=0.8,
                    confidence_explanation="Current log evidence supports the finding.",
                    causal_reasoning="The current log evidence supports the finding.",
                ),
                overall_confidence=0.8,
                confidence_explanation="Current evidence is available.",
                analysis_summary="A probable cause was identified.",
            ),
            "errors": [],
            "warnings": [],
        }

    async def recommendation(_state):
        return {
            "recommendation_result": RecommendationResult(
                status="skipped",
                incident_id="INC-REPORT-FINAL",
                corrective_action_count=0,
                preventive_action_count=0,
                diagnostic_action_count=0,
                overall_summary="Recommendation generation was skipped.",
            ),
            "recommendations": [],
        }

    monkeypatch.setattr(workflow, "supervisor_node", supervisor)
    monkeypatch.setattr(workflow, "root_cause_analysis_node", rca)
    monkeypatch.setattr(workflow, "recommendation_node", recommendation)
    monkeypatch.setattr(
        workflow, "investigation_graph", workflow.build_investigation_graph()
    )

    result = await workflow.run_investigation(
        IncidentRequest(
            incident_id="INC-REPORT-FINAL",
            description="Checkout requests are failing.",
            affected_service="checkout",
        )
    )

    assert result["current_stage"] == "report_generation"
    assert result["investigation_report"] == result["final_report"]
    assert result["final_report"].root_cause_analysis.primary_finding.finding_id == (
        "finding-final"
    )
    assert result["final_report"].executive_summary.supporting_evidence_ids == [
        "application_logs:INC-REPORT-FINAL"
    ]
