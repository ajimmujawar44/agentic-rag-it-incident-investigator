from datetime import datetime, timezone
from typing import Annotated, get_origin, get_type_hints

import pytest

from app.graph import InvestigationState
from app.graph.state import (
    merge_execution_metadata,
    merge_grafana_evidence,
    merge_historical_evidence,
    merge_historical_incident_matches,
    merge_log_evidence,
    merge_metrics_evidence,
    merge_observations,
    merge_prometheus_evidence,
    merge_rag_observations,
    merge_recommendations,
    merge_root_cause_findings,
    merge_unique_strings,
)
from app.schemas import (
    AgentObservation,
    Evidence,
    HistoricalIncidentMatch,
    Recommendation,
    RootCauseFinding,
)


def _evidence(source_type: str, evidence_id: str) -> Evidence:
    return Evidence(
        evidence_id=evidence_id,
        source_type=source_type,
        source_name=f"{source_type}-server",
        description=f"Evidence from {source_type}.",
    )


def _observation(observation_id: str, classification: str) -> AgentObservation:
    return AgentObservation(
        observation_id=observation_id,
        agent_name="investigator",
        observation="Relevant signal found.",
        evidence_classification=classification,
    )


def test_state_initialization_accepts_input_without_requiring_every_channel():
    state: InvestigationState = {
        "incident_id": "INC-100",
        "incident_description": "Elevated latency.",
        "start_time": datetime(2026, 1, 1, tzinfo=timezone.utc),
        "additional_context": {"region": "east"},
        "investigation_status": "running",
    }

    assert state["incident_description"] == "Elevated latency."
    assert "historical_evidence" not in state


def test_historical_rag_state_update_merges_retries_idempotently():
    evidence = _evidence("historical_rag", "chunk-1")
    state: InvestigationState = {"historical_evidence": []}

    state["historical_evidence"] = merge_historical_evidence(
        state["historical_evidence"], [evidence]
    )
    state["historical_evidence"] = merge_historical_evidence(
        state["historical_evidence"], [evidence]
    )

    assert state["historical_evidence"] == [evidence]
    assert state["historical_evidence"][0].evidence_classification == "historical"


@pytest.mark.parametrize(
    ("field", "source_type", "reducer"),
    [
        ("log_evidence", "application_logs", merge_log_evidence),
        ("metrics_evidence", "service_metrics", merge_metrics_evidence),
        ("prometheus_evidence", "prometheus", merge_prometheus_evidence),
        ("grafana_evidence", "grafana", merge_grafana_evidence),
    ],
)
def test_operational_evidence_updates_preserve_source_attribution(
    field, source_type, reducer
):
    evidence = _evidence(source_type, f"{source_type}-1")
    state: InvestigationState = {field: []}

    state[field] = reducer(state[field], [evidence])

    assert state[field] == [evidence]
    assert state[field][0].source_type == source_type
    assert state[field][0].evidence_classification == "current"


def test_parallel_evidence_merge_is_idempotent_and_preserves_distinct_ids():
    first = _evidence("application_logs", "log-1")
    second = _evidence("application_logs", "log-2")

    merged = merge_log_evidence([], [first])
    merged = merge_log_evidence(merged, [second, first])

    assert merged == [first, second]
    assert len({item.evidence_id for item in merged}) == 2
    assert all(item.source_type == "application_logs" for item in merged)


def test_same_evidence_id_with_conflicting_payload_is_rejected():
    original = _evidence("prometheus", "prom-1")
    conflicting = original.model_copy(
        update={"description": "A different observation."}
    )

    with pytest.raises(ValueError, match="Conflicting updates"):
        merge_prometheus_evidence([original], [conflicting])


def test_evidence_cannot_be_merged_into_another_source_channel():
    with pytest.raises(ValueError, match="requires source_type"):
        merge_log_evidence([], [_evidence("grafana", "dashboard-1")])


def test_empty_evidence_updates_leave_each_channel_unchanged():
    cases = [
        (merge_historical_evidence, _evidence("historical_rag", "rag-1")),
        (merge_log_evidence, _evidence("application_logs", "log-1")),
        (merge_metrics_evidence, _evidence("service_metrics", "metric-1")),
        (merge_prometheus_evidence, _evidence("prometheus", "prom-1")),
        (merge_grafana_evidence, _evidence("grafana", "grafana-1")),
    ]

    for reducer, evidence in cases:
        existing = [evidence]
        assert reducer(existing, []) == existing


def test_historical_rag_match_and_observation_updates_are_typed_and_idempotent():
    match = HistoricalIncidentMatch(
        chunk_id="chunk-1",
        text="Prior incident details.",
        incident_id="INC-1",
        retrieval_metadata={"rrf_score": 0.01},
    )
    observation = _observation("rag-observation-1", "historical")

    assert merge_historical_incident_matches([match], [match]) == [match]
    assert merge_rag_observations([observation], [observation]) == [observation]

    with pytest.raises(ValueError, match="must be historical"):
        merge_rag_observations([], [_observation("current-1", "current")])


def test_shared_analysis_channels_merge_parallel_updates_without_duplicates():
    observation = _observation("observation-1", "current")
    finding = RootCauseFinding(
        finding_id="finding-1",
        probable_cause="Connection saturation.",
        confidence=0.75,
        explanation="Connections increased with latency.",
    )
    recommendation = Recommendation(
        recommendation_id="recommendation-1",
        action="Review pool capacity.",
        rationale="Capacity pressure is supported by metrics.",
        priority="high",
        expected_outcome="Reduce connection timeouts.",
    )

    assert merge_observations([observation], [observation]) == [observation]
    assert merge_root_cause_findings([finding], [finding]) == [finding]
    assert merge_recommendations([recommendation], [recommendation]) == [
        recommendation
    ]


def test_execution_metadata_rejects_conflicting_parallel_values():
    assert merge_execution_metadata({"log.tool": "recent"}, {"rag.top_k": 5}) == {
        "log.tool": "recent",
        "rag.top_k": 5,
    }
    with pytest.raises(ValueError, match="Conflicting execution metadata"):
        merge_execution_metadata({"log.tool": "recent"}, {"log.tool": "errors"})


def test_errors_and_warnings_merge_unique_updates():
    assert merge_unique_strings(["timeout"], ["timeout", "unavailable"]) == [
        "timeout",
        "unavailable",
    ]
    assert merge_unique_strings(["warning"], []) == ["warning"]


def test_input_and_control_fields_do_not_use_unnecessary_reducers():
    annotations = get_type_hints(InvestigationState, include_extras=True)

    assert get_origin(annotations["incident_description"]) is None
    assert get_origin(annotations["current_stage"]) is not Annotated
    assert get_origin(annotations["historical_evidence"]) is Annotated
    assert get_origin(annotations["log_evidence"]) is Annotated


def test_graph_and_schema_package_imports_remain_available():
    from app.graph.state import InvestigationState as StateModuleExport
    from app.schemas import IncidentRequest as SchemaPackageExport
    from app.schemas.incident import IncidentRequest as IncidentModuleExport

    assert StateModuleExport is InvestigationState
    assert SchemaPackageExport is IncidentModuleExport
