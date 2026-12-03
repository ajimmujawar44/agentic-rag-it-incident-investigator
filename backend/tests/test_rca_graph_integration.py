from copy import deepcopy

import pytest

from app.agents.root_cause_agent import RCAAnalysisRun
from app.graph import nodes, workflow
from app.schemas import (
    Evidence,
    IncidentRequest,
    InvestigationDecision,
    RCAFinding,
    RCAResult,
)
from app.schemas.recommendations import RecommendationResult

_CHANNELS = {
    "historical_rag": ("historical_evidence", "historical_rag"),
    "log_analysis": ("log_evidence", "application_logs"),
    "metrics_analysis": ("metrics_evidence", "service_metrics"),
    "prometheus_analysis": ("prometheus_evidence", "prometheus"),
    "grafana_analysis": ("grafana_evidence", "grafana"),
}
_SOURCE_TYPES = tuple(value[1] for value in _CHANNELS.values())
_BRANCH_FUNCTIONS = {
    "historical_rag": "historical_rag_node",
    "log_analysis": "log_analysis_node",
    "metrics_analysis": "metrics_analysis_node",
    "prometheus_analysis": "prometheus_analysis_node",
    "grafana_analysis": "grafana_analysis_node",
}


def _evidence(source_type, incident_id):
    return Evidence(
        evidence_id=f"{source_type}:{incident_id}",
        source_type=source_type,
        source_name=source_type,
        description=f"{source_type} signal for {incident_id}.",
        service="checkout",
    )


def _decision(state, status="ready_for_rca"):
    evidence = state.get("aggregated_evidence", [])
    conflicts = []
    if status == "ready_for_rca":
        sufficiency, next_stage = "sufficient", "root_cause_analysis"
    elif status == "conflicting_evidence":
        from app.schemas import EvidenceConflict

        conflicts = [
            EvidenceConflict(
                conflict_id="conflict:test",
                description="Current observations conflict.",
                evidence_ids=[
                    f"application_logs:{state.get('incident_id')}",
                    f"service_metrics:{state.get('incident_id')}",
                ],
            )
        ]
        sufficiency, next_stage = "partial", "evidence_conflict_review"
    elif status == "no_evidence":
        sufficiency, next_stage = "insufficient", "manual_review"
    else:
        sufficiency, next_stage = "partial", "additional_evidence_collection"
    return InvestigationDecision.model_validate(
        {
            "incident_id": state.get("incident_id"),
            "decision_status": status,
            "evidence_sufficiency": sufficiency,
            "evidence_summary": "Investigation evidence reviewed.",
            "source_assessments": [
                {
                    "source_type": source_type,
                    "evidence_count": sum(
                        item.source_type == source_type for item in evidence
                    ),
                    "evidence_classifications": sorted(
                        {
                            item.evidence_classification
                            for item in evidence
                            if item.source_type == source_type
                        }
                    ),
                    "execution_status": "success",
                    "quality": "high",
                    "assessment": "Evidence source completed.",
                }
                for source_type in _SOURCE_TYPES
            ],
            "conflicts": conflicts,
            "supporting_evidence_ids": [item.evidence_id for item in evidence],
            "historical_current_alignment": "aligned",
            "confidence": 0.8,
            "decision_rationale": "Current evidence is sufficient for analysis.",
            "recommended_next_stage": next_stage,
        },
        context={"available_evidence_ids": {item.evidence_id for item in evidence}},
    )


def _result(state):
    incident_id = state["incident_id"]
    logs_id = f"application_logs:{incident_id}"
    metrics_id = f"service_metrics:{incident_id}"
    return RCAResult(
        status="completed",
        incident_id=incident_id,
        incident_summary=state["incident_description"],
        primary_finding=RCAFinding(
            finding_id=f"finding:{incident_id}",
            summary="Current log and metric evidence indicate database connection pressure.",
            root_cause="The database connection pool became saturated.",
            affected_services=["checkout"],
            supporting_evidence_ids=[logs_id, metrics_id],
            confidence=0.7,
            confidence_explanation="Two current sources support the hypothesis.",
            causal_reasoning="The log and metric records are aligned.",
        ),
        overall_confidence=0.7,
        confidence_explanation="Confidence is qualitative.",
        analysis_summary="A probable cause was identified.",
    )


def _install_workflow_mocks(monkeypatch, *, supervisor_status="ready_for_rca"):
    observed = {"supervisor": [], "rca": [], "recommendations": []}
    for node_name, (channel, source_type) in _CHANNELS.items():
        async def branch(
            state,
            evidence_channel=channel,
            source=source_type,
            branch_name=node_name,
        ):
            incident_id = state["incident_id"]
            return {
                evidence_channel: [_evidence(source, incident_id)],
                "execution_metadata": {
                    f"{branch_name}.{incident_id}": {
                        "agent_name": branch_name,
                        "status": "success",
                        "errors": [],
                        "warnings": [],
                    }
                },
                "errors": [],
                "warnings": [],
            }

        setattr(workflow, _BRANCH_FUNCTIONS[node_name], branch)

    async def supervisor(state):
        observed["supervisor"].append(
            {item.source_type for item in state["aggregated_evidence"]}
        )
        return {
            "supervisor_decision": _decision(state, supervisor_status),
            "current_stage": "supervisor_decision",
            "execution_metadata": {},
            "errors": [],
            "warnings": [],
        }

    async def analyze(state):
        observed["rca"].append(
            (
                state["supervisor_decision"].decision_status,
                {item.evidence_id for item in state["aggregated_evidence"]},
            )
        )
        result = _result(state)
        return RCAAnalysisRun(
            result=result,
            status="success",
            warnings=[],
            errors=[],
            model_used="mock-model",
            input_evidence_count=len(state["aggregated_evidence"]),
        )

    async def recommend(state):
        observed["recommendations"].append(state["incident_id"])
        return RecommendationResult(
            status="skipped",
            incident_id=state.get("incident_id"),
            overall_summary="Recommendation generation is mocked in this RCA test.",
            corrective_action_count=0,
            preventive_action_count=0,
            diagnostic_action_count=0,
        )

    async def report(_state):
        return {
            "investigation_report": None,
            "final_report": None,
            "current_stage": "report_generation",
        }

    monkeypatch.setattr(workflow, "supervisor_node", supervisor)
    monkeypatch.setattr(workflow, "report_generation_node", report)
    monkeypatch.setattr(nodes, "analyze_root_cause", analyze)
    monkeypatch.setattr(nodes, "generate_recommendations", recommend)
    monkeypatch.setattr(
        workflow, "investigation_graph", workflow.build_investigation_graph()
    )
    return observed


@pytest.mark.asyncio
async def test_ready_decision_runs_rca_after_aggregation_and_persists_result(monkeypatch):
    observed = _install_workflow_mocks(monkeypatch)
    request = IncidentRequest(
        incident_id="INC-A",
        description="Checkout requests are failing.",
        affected_service="checkout",
    )

    result = await workflow.run_investigation(request)

    assert observed["supervisor"] == [set(_SOURCE_TYPES)]
    assert len(observed["rca"]) == 1
    assert observed["rca"][0][0] == "ready_for_rca"
    assert result["rca_result"].status == "completed"
    assert result["current_stage"] == "report_generation"
    assert result["recommendation_result"].status == "skipped"
    assert observed["recommendations"] == ["INC-A"]
    assert len(result["aggregated_evidence"]) == len(_SOURCE_TYPES)
    assert {item.evidence_id for item in result["aggregated_evidence"]} == observed[
        "rca"
    ][0][1]
    assert result["rca_result"].primary_finding.supporting_evidence_ids == [
        "application_logs:INC-A",
        "service_metrics:INC-A",
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["needs_more_evidence", "conflicting_evidence"])
async def test_partial_supervisor_decision_still_runs_rca(monkeypatch, status):
    observed = _install_workflow_mocks(
        monkeypatch, supervisor_status=status
    )

    result = await workflow.run_investigation(
        IncidentRequest(incident_id=f"INC-{status}", description="Service is slow.")
    )

    assert len(observed["rca"]) == 1
    assert observed["rca"][0][0] == status
    assert result["rca_result"].status == "completed"
    assert result["recommendation_result"].status == "skipped"


@pytest.mark.asyncio
async def test_no_evidence_supervisor_decision_still_runs_guarded_rca(monkeypatch):
    observed = _install_workflow_mocks(monkeypatch, supervisor_status="no_evidence")

    result = await workflow.run_investigation(
        IncidentRequest(incident_id="INC-no-evidence", description="Service is slow.")
    )

    assert len(observed["rca"]) == 1
    assert observed["rca"][0][0] == "no_evidence"
    assert result["rca_result"].status == "completed"


@pytest.mark.asyncio
async def test_repeated_investigations_do_not_leak_rca_or_evidence_state(monkeypatch):
    _install_workflow_mocks(monkeypatch)

    first = await workflow.run_investigation(
        IncidentRequest(incident_id="INC-1", description="First incident.")
    )
    second = await workflow.run_investigation(
        IncidentRequest(incident_id="INC-2", description="Second incident.")
    )

    first_ids = {item.evidence_id for item in first["aggregated_evidence"]}
    second_ids = {item.evidence_id for item in second["aggregated_evidence"]}
    assert first_ids.isdisjoint(second_ids)
    assert first["rca_result"].incident_id == "INC-1"
    assert second["rca_result"].incident_id == "INC-2"
    assert set(first["rca_result"].primary_finding.supporting_evidence_ids) <= first_ids
    assert set(second["rca_result"].primary_finding.supporting_evidence_ids) <= second_ids


@pytest.mark.asyncio
async def test_rca_node_failure_preserves_evidence_and_existing_results(monkeypatch):
    async def fail(_state):
        raise RuntimeError("sensitive provider detail")

    monkeypatch.setattr(nodes, "analyze_root_cause", fail)
    prior = {
        "aggregated_evidence": [_evidence("application_logs", "INC-3")],
        "errors": ["Earlier error."],
        "warnings": ["Earlier warning."],
        "root_cause_findings": [],
        "selected_root_cause": None,
        "final_report": None,
    }
    original = deepcopy(prior)

    update = await nodes.root_cause_analysis_node(prior)

    assert prior == original
    assert update["rca_result"].status == "failed"
    assert "aggregated_evidence" not in update
    assert "root_cause_findings" not in update
    assert "selected_root_cause" not in update
    assert update["errors"] == ["RCA node failed (RuntimeError); no cause was asserted."]
    assert "sensitive provider detail" not in str(update)


def test_rca_result_is_a_single_writer_state_field():
    from app.graph.state import InvestigationState
    from typing import Annotated, get_type_hints, get_origin

    annotation = get_type_hints(InvestigationState, include_extras=True)["rca_result"]

    assert get_origin(annotation) is not Annotated
