from datetime import datetime, timezone

import pytest

from app.agents import supervisor_agent
from app.agents.supervisor_agent import SupervisorRun, deterministic_fallback
from app.graph import nodes
from app.graph.state import merge_execution_metadata, merge_unique_strings
from app.schemas import Evidence, InvestigationDecision


NOW = datetime(2026, 11, 6, 12, 0, tzinfo=timezone.utc)


def _evidence():
    return Evidence(
        evidence_id="logs:1",
        source_type="application_logs",
        source_name="log-mcp",
        description="checkout latency increased in request logs",
        evidence_classification="current",
        observed_at=NOW,
        service="checkout",
    )


def _state():
    return {
        "incident_id": "INC-21",
        "incident_description": "checkout latency increased",
        "affected_service": "checkout",
        "aggregated_evidence": [_evidence()],
        "errors": ["Earlier MCP warning."],
        "warnings": ["Existing branch warning."],
        "execution_metadata": {},
        "evidence_gaps": [],
        "root_cause_findings": [],
        "selected_root_cause": None,
    }


@pytest.mark.asyncio
async def test_supervisor_node_reads_aggregated_evidence_and_stores_decision(
    monkeypatch,
):
    observed = []
    decision = deterministic_fallback(_state())

    async def assess(state):
        observed.append(state["aggregated_evidence"])
        return SupervisorRun(
            decision=decision,
            warnings=[],
            errors=[],
            model_used="configured-model",
            fallback_used=False,
            input_evidence_count=1,
        )

    monkeypatch.setattr(nodes, "assess_investigation", assess)
    state = _state()

    update = await nodes.supervisor_node(state)

    assert observed == [state["aggregated_evidence"]]
    assert update["supervisor_decision"] == decision
    assert update["current_stage"] == "supervisor_decision"
    assert state["aggregated_evidence"] == [_evidence()]
    record = next(iter(update["execution_metadata"].values()))
    assert record["agent_name"] == "supervisor"
    assert record["input_evidence_count"] == 1
    assert record["decision_status"] == decision.decision_status
    assert record["model_used"] == "configured-model"
    assert record["fallback_used"] is False


@pytest.mark.asyncio
async def test_supervisor_node_preserves_state_errors_warnings_and_evidence(monkeypatch):
    decision = deterministic_fallback(_state())

    async def assess(_state):
        return SupervisorRun(
            decision=decision,
            warnings=["Supervisor used conservative review."],
            errors=["Supervisor model review failed (TimeoutError)."],
            model_used="model-x",
            fallback_used=True,
            input_evidence_count=1,
        )

    monkeypatch.setattr(nodes, "assess_investigation", assess)
    state = _state()

    update = await nodes.supervisor_node(state)
    merged_errors = merge_unique_strings(state["errors"], update["errors"])
    merged_warnings = merge_unique_strings(state["warnings"], update["warnings"])
    merged_metadata = merge_execution_metadata(
        state["execution_metadata"], update["execution_metadata"]
    )

    assert state["aggregated_evidence"] == [_evidence()]
    assert merged_errors == [
        "Earlier MCP warning.",
        "Supervisor model review failed (TimeoutError).",
    ]
    assert merged_warnings == [
        "Existing branch warning.",
        "Supervisor used conservative review.",
    ]
    assert len(merged_metadata) == 1
    assert next(iter(merged_metadata.values()))["fallback_used"] is True
    assert state["root_cause_findings"] == []
    assert state["selected_root_cause"] is None


@pytest.mark.asyncio
async def test_supervisor_node_records_internal_failure_and_safe_fallback(
    monkeypatch,
):
    async def fail(_state):
        raise RuntimeError("sensitive provider response")

    monkeypatch.setattr(nodes, "assess_investigation", fail)
    state = _state()

    update = await nodes.supervisor_node(state)

    decision = update["supervisor_decision"]
    assert isinstance(decision, InvestigationDecision)
    assert decision.decision_status == "needs_more_evidence"
    assert update["errors"] == ["Supervisor assessment failed (RuntimeError)."]
    assert "sensitive provider response" not in str(update)
    record = next(iter(update["execution_metadata"].values()))
    assert record["status"] == "partial_success"
    assert record["fallback_used"] is True


@pytest.mark.asyncio
async def test_supervisor_model_failure_is_visible_in_node_output(monkeypatch):
    def fail_model(**_kwargs):
        raise RuntimeError("credential detail must not leak")

    monkeypatch.setattr(supervisor_agent, "create_nvidia_llm", fail_model)

    update = await nodes.supervisor_node(_state())

    assert update["supervisor_decision"].decision_status == "needs_more_evidence"
    assert update["errors"] == [
        "Supervisor model review failed (RuntimeError)."
    ]
    assert update["warnings"]
    assert "credential detail" not in str(update)
    record = next(iter(update["execution_metadata"].values()))
    assert record["fallback_used"] is True
    assert record["input_evidence_count"] == 1


@pytest.mark.asyncio
async def test_empty_evidence_node_does_not_create_root_cause(monkeypatch):
    state = _state()
    state["aggregated_evidence"] = []

    async def assess(empty_state):
        from app.agents.supervisor_agent import assess_investigation

        return await assess_investigation(empty_state)

    monkeypatch.setattr(nodes, "assess_investigation", assess)
    update = await nodes.supervisor_node(state)

    assert update["supervisor_decision"].decision_status == "no_evidence"
    assert update["supervisor_decision"].supporting_evidence_ids == []
    assert "root_cause_findings" not in update
    assert "selected_root_cause" not in update
