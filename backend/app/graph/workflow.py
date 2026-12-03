"""Executable parallel LangGraph investigation workflow."""

from __future__ import annotations

import logging

from app.graph.nodes import (
    evidence_aggregation_node,
    grafana_analysis_node,
    historical_rag_node,
    log_analysis_node,
    metrics_analysis_node,
    prometheus_analysis_node,
    recommendation_node,
    report_generation_node,
    root_cause_analysis_node,
    supervisor_node,
)
from app.graph.state import InvestigationState
from app.schemas import Evidence, IncidentRequest
from app.schemas.rca import RCAResult
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

SPECIALIST_NODES = (
    "historical_rag",
    "log_analysis",
    "metrics_analysis",
    "prometheus_analysis",
    "grafana_analysis",
)
AGGREGATION_NODE = "evidence_aggregation"
SUPERVISOR_NODE = "supervisor"
RCA_NODE = "root_cause_analysis"
RECOMMENDATION_NODE = "recommendation"
REPORT_NODE = "report_generation"
logger = logging.getLogger(__name__)


def route_after_supervisor(state: InvestigationState) -> str:
    """Run guarded RCA for valid decisions, including no-evidence outcomes."""
    decision = state.get("supervisor_decision")
    status = (
        decision.get("decision_status")
        if isinstance(decision, dict)
        else getattr(decision, "decision_status", None)
    )
    return (
        RCA_NODE
        if status in {
            "ready_for_rca",
            "needs_more_evidence",
            "conflicting_evidence",
            "no_evidence",
        }
        else REPORT_NODE
    )


def route_after_rca(state: InvestigationState) -> str:
    """Recommend for a supported finding or evidence-backed open hypotheses."""
    raw_rca = state.get("rca_result")
    if raw_rca is None:
        logger.warning("Recommendation route ended because the RCA result is missing.")
        return REPORT_NODE
    evidence_by_id: dict[str, Evidence] = {}
    try:
        for raw_item in state.get("aggregated_evidence", []):
            item = (
                raw_item
                if isinstance(raw_item, Evidence)
                else Evidence.model_validate(raw_item)
            )
            evidence_by_id[item.evidence_id] = item
        payload = (
            raw_rca.model_dump(mode="python")
            if isinstance(raw_rca, RCAResult)
            else raw_rca
        )
        rca = RCAResult.model_validate(
            payload,
            context={"evidence_by_id": evidence_by_id},
        )
    except Exception as error:
        logger.warning(
            "Recommendation route ended because RCA validation failed (%s).",
            type(error).__name__,
        )
        return REPORT_NODE
    hypotheses = [
        item
        for item in (*rca.alternative_hypotheses, *rca.hypotheses)
        if item.status in {"plausible", "unresolved"}
    ]
    has_supported_finding = (
        rca.status == "completed"
        and rca.primary_finding is not None
        and any(
            evidence_id in evidence_by_id
            and evidence_by_id[evidence_id].evidence_classification == "current"
            for evidence_id in rca.primary_finding.supporting_evidence_ids
        )
    )
    has_evidence_backed_hypothesis = any(
        any(
            evidence_id in evidence_by_id
            and evidence_by_id[evidence_id].evidence_classification == "current"
            for evidence_id in (
                *hypothesis.supporting_evidence_ids,
                *hypothesis.contradicting_evidence_ids,
            )
        )
        for hypothesis in hypotheses
    )
    has_context_diagnostic = any(
        hypothesis.basis == "service_symptom_context"
        and hypothesis.status == "unresolved"
        for hypothesis in rca.hypotheses
    )
    if not (
        has_supported_finding
        or has_evidence_backed_hypothesis
        or has_context_diagnostic
    ):
        logger.info(
            "Recommendation route ended because the RCA has no current evidence basis."
        )
        return REPORT_NODE
    return RECOMMENDATION_NODE


def build_investigation_graph() -> CompiledStateGraph:
    """Build and compile a fresh fan-out/join investigation graph."""
    builder = StateGraph(InvestigationState)
    builder.add_node("historical_rag", historical_rag_node)
    builder.add_node("log_analysis", log_analysis_node)
    builder.add_node("metrics_analysis", metrics_analysis_node)
    builder.add_node("prometheus_analysis", prometheus_analysis_node)
    builder.add_node("grafana_analysis", grafana_analysis_node)
    builder.add_node(AGGREGATION_NODE, evidence_aggregation_node)
    builder.add_node(SUPERVISOR_NODE, supervisor_node)
    builder.add_node(RCA_NODE, root_cause_analysis_node)
    builder.add_node(RECOMMENDATION_NODE, recommendation_node)
    builder.add_node(REPORT_NODE, report_generation_node)

    for node_name in SPECIALIST_NODES:
        builder.add_edge(START, node_name)
    builder.add_edge(list(SPECIALIST_NODES), AGGREGATION_NODE)
    builder.add_edge(AGGREGATION_NODE, SUPERVISOR_NODE)
    builder.add_conditional_edges(
        SUPERVISOR_NODE,
        route_after_supervisor,
        {RCA_NODE: RCA_NODE, REPORT_NODE: REPORT_NODE},
    )
    builder.add_conditional_edges(
        RCA_NODE,
        route_after_rca,
        {RECOMMENDATION_NODE: RECOMMENDATION_NODE, REPORT_NODE: REPORT_NODE},
    )
    builder.add_edge(RECOMMENDATION_NODE, REPORT_NODE)
    builder.add_edge(REPORT_NODE, END)
    return builder.compile()


investigation_graph = build_investigation_graph()


async def run_investigation(request: IncidentRequest) -> InvestigationState:
    """Validate an incident request, run all branches, and return final state."""
    incident = IncidentRequest.model_validate(request)
    initial_state: InvestigationState = {
        "incident_id": incident.incident_id,
        "incident_description": incident.description,
        "affected_service": incident.affected_service,
        "environment": incident.environment,
        "severity": incident.severity,
        "start_time": incident.start_time,
        "end_time": incident.end_time,
        "additional_context": (
            dict(incident.additional_context)
            if incident.additional_context is not None
            else None
        ),
        "investigation_status": "running",
        "current_stage": "investigation",
        "supervisor_decision": None,
        "rca_result": None,
        "recommendation_result": None,
        "investigation_report": None,
        "execution_metadata": {},
        "historical_evidence": [],
        "historical_incident_matches": [],
        "rag_observations": [],
        "log_evidence": [],
        "metrics_evidence": [],
        "prometheus_evidence": [],
        "grafana_evidence": [],
        "aggregated_evidence": [],
        "observations": [],
        "evidence_gaps": [],
        "root_cause_findings": [],
        "selected_root_cause": None,
        "recommendations": [],
        "final_report": None,
        "errors": [],
        "warnings": [],
    }
    return await investigation_graph.ainvoke(initial_state)


def get_investigation_graph_diagram() -> str:
    """Return a Mermaid diagram of the compiled investigation graph."""
    return (
        investigation_graph.get_graph()
        .draw_mermaid()
        .replace("__start__", "START")
        .replace("__end__", "END")
    )
