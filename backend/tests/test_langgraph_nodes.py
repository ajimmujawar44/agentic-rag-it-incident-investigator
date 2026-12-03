from copy import deepcopy

import pytest
from langgraph.graph import StateGraph

from app.graph import InvestigationState
from app.graph import nodes
from app.graph.state import (
    merge_aggregated_evidence,
    merge_execution_metadata,
    merge_grafana_evidence,
    merge_historical_evidence,
    merge_log_evidence,
    merge_metrics_evidence,
    merge_prometheus_evidence,
    merge_unique_strings,
)
from app.schemas import Evidence, EvidenceGap


def _evidence(source_type, evidence_id, description=None):
    return Evidence(
        evidence_id=evidence_id,
        source_type=source_type,
        source_name=source_type,
        description=description or f"Evidence from {source_type}.",
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("node_name", "runner_name", "expected_field", "unexpected_fields"),
    [
        (
            "historical_rag_node",
            "investigate_historical_incidents",
            "historical_evidence",
            {"log_evidence", "metrics_evidence", "prometheus_evidence", "grafana_evidence"},
        ),
        (
            "log_analysis_node",
            "investigate_logs",
            "log_evidence",
            {"historical_evidence", "metrics_evidence", "prometheus_evidence", "grafana_evidence"},
        ),
        (
            "metrics_analysis_node",
            "investigate_metrics",
            "metrics_evidence",
            {"historical_evidence", "log_evidence", "prometheus_evidence", "grafana_evidence"},
        ),
        (
            "prometheus_analysis_node",
            "investigate_prometheus",
            "prometheus_evidence",
            {"historical_evidence", "log_evidence", "metrics_evidence", "grafana_evidence"},
        ),
        (
            "grafana_analysis_node",
            "investigate_grafana",
            "grafana_evidence",
            {"historical_evidence", "log_evidence", "metrics_evidence", "prometheus_evidence"},
        ),
    ],
)
async def test_specialist_nodes_return_only_their_partial_channel(
    monkeypatch, node_name, runner_name, expected_field, unexpected_fields
):
    expected_update = {expected_field: []}
    received = []

    async def runner(state):
        received.append(state)
        return expected_update

    monkeypatch.setattr(nodes, runner_name, runner)
    state: InvestigationState = {"incident_description": "Service is slow."}
    node = getattr(nodes, node_name)

    update = await node(state)

    assert update == expected_update
    assert received == [state]
    assert not (unexpected_fields & set(update))


@pytest.mark.asyncio
async def test_node_does_not_mutate_input_and_preserves_partial_errors(monkeypatch):
    async def runner(_state):
        return {
            "log_evidence": [],
            "errors": ["Log tool failed."],
            "warnings": ["No warning-level records."],
            "execution_metadata": {"log.run-1": {"status": "partial_success"}},
        }

    monkeypatch.setattr(nodes, "investigate_logs", runner)
    state: InvestigationState = {
        "incident_description": "Checkout error.",
        "errors": ["Earlier error."],
        "warnings": ["Earlier warning."],
    }
    original = deepcopy(state)

    update = await nodes.log_analysis_node(state)

    assert state == original
    assert update["errors"] == ["Log tool failed."]
    assert update["warnings"] == ["No warning-level records."]
    assert update["execution_metadata"]["log.run-1"]["status"] == "partial_success"


@pytest.mark.asyncio
async def test_unexpected_specialist_exception_returns_failed_partial_update(monkeypatch):
    async def fail(_state):
        raise RuntimeError("sensitive provider detail")

    monkeypatch.setattr(nodes, "investigate_grafana", fail)

    update = await nodes.grafana_analysis_node(
        {"incident_description": "dashboard outage"}
    )

    assert update["grafana_evidence"] == []
    assert update["errors"] == ["grafana_analysis specialist failed (RuntimeError)."]
    assert "sensitive provider detail" not in str(update)
    assert next(iter(update["execution_metadata"].values()))["status"] == "failed"


@pytest.mark.asyncio
async def test_aggregation_deduplicates_and_keeps_historical_current_distinct():
    historical = _evidence("historical_rag", "rag:chunk-1")
    log = _evidence("application_logs", "log:1")
    metrics = _evidence("service_metrics", "metric:1")
    state: InvestigationState = {
        "historical_evidence": [historical, historical],
        "log_evidence": [log],
        "metrics_evidence": [metrics],
        "evidence_gaps": [
            EvidenceGap(gap_id="gap-1", description="No alert history.")
        ],
        "warnings": ["One specialist was partial."],
    }

    update = await nodes.evidence_aggregation_node(state)

    assert update["aggregated_evidence"] == [historical, log, metrics]
    assert update["aggregated_evidence"][0].evidence_classification == "historical"
    assert all(
        item.evidence_classification == "current"
        for item in update["aggregated_evidence"][1:]
    )
    assert state["evidence_gaps"][0].gap_id == "gap-1"
    assert state["warnings"] == ["One specialist was partial."]
    assert "evidence_gaps" not in update


@pytest.mark.asyncio
async def test_aggregation_preserves_conflicting_evidence_with_distinct_ids():
    first = _evidence("historical_rag", "shared-id", "Prior timeout incident.")
    conflicting = _evidence("historical_rag", "shared-id", "Prior database incident.")

    update = await nodes.evidence_aggregation_node(
        {"historical_evidence": [first, conflicting]}
    )

    assert len(update["aggregated_evidence"]) == 2
    assert update["aggregated_evidence"][0] == first
    assert update["aggregated_evidence"][1].metadata["original_evidence_id"] == "shared-id"
    assert update["aggregated_evidence"][1].evidence_id != first.evidence_id
    assert any("both records were preserved" in item for item in update["warnings"])


@pytest.mark.asyncio
async def test_aggregation_skips_invalid_source_and_reports_warning():
    wrong_source = _evidence("grafana", "grafana:1")

    update = await nodes.evidence_aggregation_node(
        {"log_evidence": [wrong_source]}
    )

    assert update["aggregated_evidence"] == []
    assert update["warnings"]
    assert "log_evidence" in update["warnings"][0]


def test_parallel_branch_updates_use_isolated_idempotent_reducers():
    branches = [
        ("historical_evidence", _evidence("historical_rag", "rag:1"), merge_historical_evidence),
        ("log_evidence", _evidence("application_logs", "log:1"), merge_log_evidence),
        ("metrics_evidence", _evidence("service_metrics", "metric:1"), merge_metrics_evidence),
        ("prometheus_evidence", _evidence("prometheus", "prom:1"), merge_prometheus_evidence),
        ("grafana_evidence", _evidence("grafana", "grafana:1"), merge_grafana_evidence),
    ]
    state = {field: [] for field, _, _ in branches}

    for field, evidence, reducer in branches:
        state[field] = reducer(state[field], [evidence])
        state[field] = reducer(state[field], [evidence])

    assert [len(state[field]) for field, _, _ in branches] == [1, 1, 1, 1, 1]
    assert [state[field][0].source_type for field, _, _ in branches] == [
        "historical_rag",
        "application_logs",
        "service_metrics",
        "prometheus",
        "grafana",
    ]


def test_error_warning_and_metadata_reducers_preserve_parallel_results():
    errors = merge_unique_strings(["historical timeout"], ["log unavailable"])
    warnings = merge_unique_strings([], ["Prometheus returned no series."])
    metadata = merge_execution_metadata(
        {"historical_rag.run-1": {"status": "success"}},
        {"log_analysis.run-1": {"status": "partial_success"}},
    )

    assert errors == ["historical timeout", "log unavailable"]
    assert warnings == ["Prometheus returned no series."]
    assert len(metadata) == 2


def test_langgraph_accepts_shared_state_schema_without_compiling_workflow():
    graph_builder = StateGraph(InvestigationState)

    assert "aggregated_evidence" in graph_builder.channels
    assert graph_builder.channels["aggregated_evidence"].get() == []
    channel = graph_builder.channels["log_evidence"]
    first = _evidence("application_logs", "log:parallel-1")
    second = _evidence("application_logs", "log:parallel-2")
    channel.update([[first], [second, first]])

    assert [item.evidence_id for item in channel.get()] == [
        "log:parallel-1",
        "log:parallel-2",
    ]


def test_all_nodes_are_importable_from_nodes_module():
    from app.graph.nodes import (
        evidence_aggregation_node,
        grafana_analysis_node,
        historical_rag_node,
        log_analysis_node,
        metrics_analysis_node,
        prometheus_analysis_node,
    )

    assert all(
        callable(node)
        for node in (
            historical_rag_node,
            log_analysis_node,
            metrics_analysis_node,
            prometheus_analysis_node,
            grafana_analysis_node,
            evidence_aggregation_node,
        )
    )
