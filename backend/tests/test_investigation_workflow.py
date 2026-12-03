import asyncio
from copy import deepcopy

import pytest
from pydantic import ValidationError

from app.graph import workflow
from app.graph.nodes import _EVIDENCE_CHANNELS
from app.agents.supervisor_agent import deterministic_fallback
from app.schemas import Evidence, IncidentRequest, RCAResult


_BRANCH_CHANNELS = {
    "historical_rag": "historical_evidence",
    "log_analysis": "log_evidence",
    "metrics_analysis": "metrics_evidence",
    "prometheus_analysis": "prometheus_evidence",
    "grafana_analysis": "grafana_evidence",
}
_BRANCH_FUNCTIONS = {
    "historical_rag": "historical_rag_node",
    "log_analysis": "log_analysis_node",
    "metrics_analysis": "metrics_analysis_node",
    "prometheus_analysis": "prometheus_analysis_node",
    "grafana_analysis": "grafana_analysis_node",
}
_SOURCE_TYPES = {
    channel: source_type
    for channel, source_type, _classification in _EVIDENCE_CHANNELS
}


def _branch_evidence(branch_name):
    source_type = _SOURCE_TYPES[_BRANCH_CHANNELS[branch_name]]
    classification = "historical" if source_type == "historical_rag" else "current"
    return Evidence(
        evidence_id=f"{source_type}:test",
        source_type=source_type,
        source_name=f"{branch_name}-test",
        description=f"Evidence from {branch_name}.",
        evidence_classification=classification,
    )


def _branch_update(branch_name, status="success", include_evidence=True):
    update = {
        _BRANCH_CHANNELS[branch_name]: (
            [_branch_evidence(branch_name)] if include_evidence else []
        ),
        "execution_metadata": {
            f"{branch_name}.test-run": {
                "agent_name": branch_name,
                "status": status,
                "errors": [f"{branch_name} unavailable."] if status == "failed" else [],
                "warnings": [],
            }
        },
        "errors": [f"{branch_name} unavailable."] if status == "failed" else [],
        "warnings": [],
    }
    return update


def _install_branch_mocks(
    monkeypatch,
    results=None,
    *,
    on_complete=None,
    on_supervisor=None,
):
    results = results or {}
    for branch_name, function_name in _BRANCH_FUNCTIONS.items():
        async def fake_node(state, name=branch_name):
            if on_complete is not None:
                await on_complete(name, state)
            return deepcopy(results.get(name, _branch_update(name)))

        monkeypatch.setattr(workflow, function_name, fake_node)

    async def fake_supervisor(state):
        if on_supervisor is not None:
            await on_supervisor(state)
        return {
            "supervisor_decision": deterministic_fallback(state),
            "execution_metadata": {
                "supervisor.test-run": {
                    "agent_name": "supervisor",
                    "status": "success",
                    "decision_status": "ready_for_rca",
                    "model_used": None,
                    "fallback_used": False,
                }
            },
            "errors": [],
            "warnings": [],
            "current_stage": "supervisor_decision",
        }

    monkeypatch.setattr(workflow, "supervisor_node", fake_supervisor)
    async def fake_report(state):
        return {
            "investigation_report": None,
            "final_report": None,
            "current_stage": "report_generation",
        }

    async def fake_rca(state):
        return {
            "rca_result": RCAResult(
                status="insufficient_evidence",
                incident_id=state.get("incident_id"),
                incident_summary=state.get("incident_description") or "Test incident.",
                overall_confidence=0.0,
                confidence_explanation="The workflow test does not model causal analysis.",
                analysis_summary="No root cause was asserted by the test stub.",
            ),
            "recommendation_result": None,
            "current_stage": "root_cause_analysis",
        }

    monkeypatch.setattr(workflow, "root_cause_analysis_node", fake_rca)
    monkeypatch.setattr(workflow, "report_generation_node", fake_report)
    monkeypatch.setattr(
        workflow, "investigation_graph", workflow.build_investigation_graph()
    )


@pytest.mark.parametrize(
    "node_name",
    [
        "historical_rag",
        "log_analysis",
        "metrics_analysis",
        "prometheus_analysis",
        "grafana_analysis",
        "evidence_aggregation",
        "supervisor",
        "root_cause_analysis",
        "recommendation",
        "report_generation",
    ],
)
def test_graph_registers_required_nodes(monkeypatch, node_name):
    _install_branch_mocks(monkeypatch)
    graph = workflow.build_investigation_graph()

    assert node_name in graph.get_graph().nodes


def test_graph_has_fanout_join_and_end_edges(monkeypatch):
    _install_branch_mocks(monkeypatch)
    graph = workflow.build_investigation_graph()
    edges = {
        (edge.source, edge.target)
        for edge in graph.get_graph().edges
    }

    assert all(("__start__", name) in edges for name in workflow.SPECIALIST_NODES)
    assert all(
        (name, workflow.AGGREGATION_NODE) in edges
        for name in workflow.SPECIALIST_NODES
    )
    assert (workflow.AGGREGATION_NODE, workflow.SUPERVISOR_NODE) in edges
    assert (workflow.SUPERVISOR_NODE, workflow.RCA_NODE) in edges
    assert (workflow.SUPERVISOR_NODE, workflow.REPORT_NODE) in edges
    assert (workflow.RCA_NODE, workflow.REPORT_NODE) in edges
    assert (workflow.RCA_NODE, workflow.RECOMMENDATION_NODE) in edges
    assert (workflow.RECOMMENDATION_NODE, workflow.REPORT_NODE) in edges
    assert (workflow.REPORT_NODE, "__end__") in edges
    assert not any(
        (left, right) in edges
        for left in workflow.SPECIALIST_NODES
        for right in workflow.SPECIALIST_NODES
    )


@pytest.mark.asyncio
async def test_all_branches_receive_the_same_incident_input(monkeypatch):
    seen = {}

    async def record(name, state):
        seen[name] = (
            state["incident_id"],
            state["incident_description"],
            state["affected_service"],
            state["start_time"],
            state["end_time"],
        )

    _install_branch_mocks(monkeypatch, on_complete=record)
    request = IncidentRequest(
        incident_id="INC-42",
        description="Checkout requests are timing out.",
        affected_service="checkout",
        start_time="2026-11-06T09:00:00Z",
        end_time="2026-11-06T09:15:00Z",
    )

    await workflow.run_investigation(request)

    assert set(seen) == set(workflow.SPECIALIST_NODES)
    assert len(set(seen.values())) == 1
    assert next(iter(seen.values()))[:3] == (
        "INC-42",
        "Checkout requests are timing out.",
        "checkout",
    )


@pytest.mark.asyncio
async def test_all_branch_evidence_reaches_aggregation_and_stays_classified(
    monkeypatch,
):
    _install_branch_mocks(monkeypatch)

    result = await workflow.run_investigation(
        IncidentRequest(description="Service is slow.")
    )

    assert {
        item.source_type for item in result["aggregated_evidence"]
    } == set(_SOURCE_TYPES.values())
    historical = [
        item
        for item in result["aggregated_evidence"]
        if item.source_type == "historical_rag"
    ]
    current = [
        item
        for item in result["aggregated_evidence"]
        if item.source_type != "historical_rag"
    ]
    assert all(item.evidence_classification == "historical" for item in historical)
    assert all(item.evidence_classification == "current" for item in current)
    assert result["investigation_status"] == "success"
    assert result["current_stage"] == "report_generation"
    assert result["supervisor_decision"] is not None


@pytest.mark.asyncio
async def test_duplicate_evidence_from_parallel_branches_is_deduplicated(monkeypatch):
    duplicate = _branch_evidence("historical_rag")
    results = {
        "historical_rag": {
            **_branch_update("historical_rag"),
            "historical_evidence": [duplicate, duplicate],
        }
    }
    _install_branch_mocks(monkeypatch, results)

    result = await workflow.run_investigation(
        IncidentRequest(description="Service is slow.")
    )

    ids = [item.evidence_id for item in result["aggregated_evidence"]]
    assert len(ids) == len(set(ids)) == len(result["aggregated_evidence"])


@pytest.mark.asyncio
async def test_one_failed_branch_keeps_other_evidence_and_marks_partial(
    monkeypatch,
):
    results = {"prometheus_analysis": _branch_update("prometheus_analysis", "failed", False)}
    _install_branch_mocks(monkeypatch, results)

    result = await workflow.run_investigation(
        IncidentRequest(description="Service is slow.")
    )

    assert result["investigation_status"] == "partial_success"
    assert len(result["aggregated_evidence"]) == 4
    assert "prometheus_analysis unavailable." in result["errors"]
    assert any("prometheus_analysis investigation branch failed" in gap.description
               for gap in result["evidence_gaps"])
    assert any(
        metadata.get("agent_name") == "prometheus_analysis"
        and metadata.get("status") == "failed"
        for metadata in result["execution_metadata"].values()
    )


@pytest.mark.asyncio
async def test_multiple_failed_branches_do_not_discard_successful_results(
    monkeypatch,
):
    results = {
        "log_analysis": _branch_update("log_analysis", "failed", False),
        "grafana_analysis": _branch_update("grafana_analysis", "failed", False),
    }
    _install_branch_mocks(monkeypatch, results)

    result = await workflow.run_investigation(
        IncidentRequest(description="Service is slow.")
    )

    assert result["investigation_status"] == "partial_success"
    assert {item.source_type for item in result["aggregated_evidence"]} == {
        "historical_rag",
        "service_metrics",
        "prometheus",
    }
    assert len(
        [
            gap for gap in result["evidence_gaps"]
            if "investigation branch failed" in gap.description
        ]
    ) == 2


@pytest.mark.asyncio
async def test_no_evidence_finishes_without_inventing_findings(monkeypatch):
    results = {
        name: _branch_update(name, "no_evidence", False)
        for name in workflow.SPECIALIST_NODES
    }
    _install_branch_mocks(monkeypatch, results)

    result = await workflow.run_investigation(
        IncidentRequest(description="Service is slow.")
    )

    assert result["investigation_status"] == "no_evidence"
    assert result["aggregated_evidence"] == []
    assert result["root_cause_findings"] == []
    assert result["selected_root_cause"] is None
    assert result["recommendations"] == []
    assert any("no usable branch evidence" in item for item in result["warnings"]    )


@pytest.mark.asyncio
async def test_historical_success_survives_all_operational_branch_failures(
    monkeypatch,
):
    results = {
        name: _branch_update(name, "failed", False)
        for name in workflow.SPECIALIST_NODES
        if name != "historical_rag"
    }
    _install_branch_mocks(monkeypatch, results)

    result = await workflow.run_investigation(
        IncidentRequest(description="Service is slow.")
    )

    assert result["investigation_status"] == "partial_success"
    assert [item.source_type for item in result["aggregated_evidence"]] == [
        "historical_rag"
    ]
    assert len(
        [
            gap for gap in result["evidence_gaps"]
            if "investigation branch failed" in gap.description
        ]
    ) == 4


@pytest.mark.asyncio
async def test_all_failed_branches_return_failed_status_and_gaps(monkeypatch):
    results = {
        name: _branch_update(name, "failed", False)
        for name in workflow.SPECIALIST_NODES
    }
    _install_branch_mocks(monkeypatch, results)

    result = await workflow.run_investigation(
        IncidentRequest(description="Service is slow.")
    )

    assert result["investigation_status"] == "failed"
    assert result["aggregated_evidence"] == []
    assert len(
        [
            gap for gap in result["evidence_gaps"]
            if "investigation branch failed" in gap.description
        ]
    ) == len(workflow.SPECIALIST_NODES)


@pytest.mark.asyncio
async def test_aggregation_runs_only_after_every_branch_finishes(monkeypatch):
    completed = set()
    aggregation_saw = []
    original_aggregator = workflow.evidence_aggregation_node

    async def mark_complete(name, _state):
        completed.add(name)

    async def aggregate(state):
        aggregation_saw.append(set(completed))
        return await original_aggregator(state)

    _install_branch_mocks(monkeypatch, on_complete=mark_complete)
    monkeypatch.setattr(workflow, "evidence_aggregation_node", aggregate)
    monkeypatch.setattr(
        workflow, "investigation_graph", workflow.build_investigation_graph()
    )

    await workflow.run_investigation(
        IncidentRequest(description="Service is slow.")
    )

    assert aggregation_saw == [set(workflow.SPECIALIST_NODES)]


@pytest.mark.asyncio
async def test_supervisor_runs_once_after_aggregation_with_all_branch_evidence(
    monkeypatch,
):
    observed = []

    async def on_supervisor(state):
        observed.append(
            {item.source_type for item in state["aggregated_evidence"]}
        )

    _install_branch_mocks(monkeypatch, on_supervisor=on_supervisor)
    result = await workflow.run_investigation(
        IncidentRequest(description="Service is slow.")
    )

    assert len(observed) == 1
    assert observed[0] == set(_SOURCE_TYPES.values())
    assert result["supervisor_decision"] is not None


@pytest.mark.asyncio
async def test_execution_metadata_errors_and_warnings_are_merged(monkeypatch):
    results = {
        "log_analysis": {
            **_branch_update("log_analysis"),
            "errors": ["Log returned partial data."],
            "warnings": ["Warning records are unavailable."],
        }
    }
    _install_branch_mocks(monkeypatch, results)

    result = await workflow.run_investigation(
        IncidentRequest(description="Service is slow.")
    )

    assert result["investigation_status"] == "partial_success"
    assert "Log returned partial data." in result["errors"]
    assert "Warning records are unavailable." in result["warnings"]
    assert {
        value.get("agent_name")
        for value in result["execution_metadata"].values()
        if isinstance(value, dict)
    } >= {*workflow.SPECIALIST_NODES, "evidence_aggregation"}


@pytest.mark.asyncio
async def test_invalid_incident_request_is_rejected(monkeypatch):
    _install_branch_mocks(monkeypatch)

    with pytest.raises(ValidationError):
        await workflow.run_investigation({"description": "  "})


@pytest.mark.asyncio
async def test_repeated_invocations_are_independent_and_do_not_mutate_request(
    monkeypatch,
):
    _install_branch_mocks(monkeypatch)
    request_one = IncidentRequest(
        incident_id="INC-1",
        description="First incident.",
        additional_context={"labels": ["one"]},
    )
    request_two = IncidentRequest(
        incident_id="INC-2",
        description="Second incident.",
    )
    original_one = deepcopy(request_one.model_dump())

    result_one = await workflow.run_investigation(request_one)
    result_two = await workflow.run_investigation(request_two)

    assert request_one.model_dump() == original_one
    assert result_one["incident_id"] == "INC-1"
    assert result_two["incident_id"] == "INC-2"
    assert result_one["aggregated_evidence"] is not result_two["aggregated_evidence"]
    assert result_one["execution_metadata"] is not result_two["execution_metadata"]


@pytest.mark.asyncio
async def test_five_specialist_branches_execute_concurrently(monkeypatch):
    started = set()
    all_started = asyncio.Event()

    async def wait_for_all(name, _state):
        started.add(name)
        if len(started) == len(workflow.SPECIALIST_NODES):
            all_started.set()
        await asyncio.wait_for(all_started.wait(), timeout=1)

    _install_branch_mocks(monkeypatch, on_complete=wait_for_all)

    result = await workflow.run_investigation(
        IncidentRequest(description="Parallel timing test.")
    )

    assert started == set(workflow.SPECIALIST_NODES)
    assert result["investigation_status"] == "success"
    assert not result["errors"]


def test_graph_diagram_shows_start_branches_join_and_end(monkeypatch):
    _install_branch_mocks(monkeypatch)

    diagram = workflow.get_investigation_graph_diagram()

    assert "START" in diagram
    assert "END" in diagram
    assert all(name in diagram for name in workflow.SPECIALIST_NODES)
    assert workflow.AGGREGATION_NODE in diagram
    assert workflow.SUPERVISOR_NODE in diagram
    assert workflow.REPORT_NODE in diagram


def test_graph_imports_and_compiles(monkeypatch):
    _install_branch_mocks(monkeypatch)

    graph = workflow.build_investigation_graph()

    assert callable(graph.ainvoke)
    assert workflow.investigation_graph is not None
