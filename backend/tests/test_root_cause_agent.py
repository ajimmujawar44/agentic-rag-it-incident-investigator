import asyncio
from datetime import datetime, timedelta, timezone
import json

import pytest

from app.agents import root_cause_agent
from app.agents.root_cause_agent import RCAAnalysisRun
from app.schemas import (
    Evidence,
    EvidenceConflict,
    InvestigationDecision,
    RCAAnalysisDraft,
    RCAFinding,
)

NOW = datetime(2026, 11, 6, 10, 0, tzinfo=timezone.utc)
SOURCE_TYPES = (
    "historical_rag",
    "application_logs",
    "service_metrics",
    "prometheus",
    "grafana",
)


def _evidence(
    evidence_id="logs:1",
    source_type="application_logs",
    *,
    description="Checkout requests failed while waiting for a database connection.",
    service="checkout",
    observed_at=NOW,
    metadata=None,
):
    return Evidence(
        evidence_id=evidence_id,
        source_type=source_type,
        source_name=source_type,
        description=description,
        evidence_classification=(
            "historical" if source_type == "historical_rag" else "current"
        ),
        observed_at=observed_at,
        service=service,
        metadata=metadata or {},
    )


def _decision(evidence, status="ready_for_rca", conflicts=None):
    assessments = []
    for source_type in SOURCE_TYPES:
        records = [item for item in evidence if item.source_type == source_type]
        assessments.append(
            {
                "source_type": source_type,
                "evidence_count": len(records),
                "evidence_classifications": sorted(
                    {item.evidence_classification for item in records}
                ),
                "execution_status": "success" if records else "not_run",
                "quality": "high" if records else "unavailable",
                "assessment": "Evidence source assessment.",
            }
        )
    if status == "ready_for_rca":
        sufficiency, next_stage = "sufficient", "root_cause_analysis"
    elif status == "conflicting_evidence":
        sufficiency, next_stage = "partial", "evidence_conflict_review"
    elif status == "no_evidence":
        sufficiency, next_stage = "insufficient", "manual_review"
    else:
        sufficiency, next_stage = "partial", "additional_evidence_collection"
    return InvestigationDecision.model_validate(
        {
            "incident_id": "INC-22",
            "decision_status": status,
            "evidence_sufficiency": sufficiency,
            "evidence_summary": "Evidence was reviewed.",
            "source_assessments": assessments,
            "evidence_gaps": [],
            "conflicts": conflicts or [],
            "supporting_evidence_ids": [item.evidence_id for item in evidence],
            "historical_context": [
                {
                    "statement": item.description,
                    "statement_type": "historical_context",
                    "evidence_ids": [item.evidence_id],
                }
                for item in evidence
                if item.evidence_classification == "historical"
            ],
            "historical_current_alignment": (
                "aligned"
                if any(item.evidence_classification == "historical" for item in evidence)
                and any(item.evidence_classification == "current" for item in evidence)
                else "historical_only"
                if evidence and all(
                    item.evidence_classification == "historical" for item in evidence
                )
                else "no_historical_evidence"
            ),
            "confidence": 0.8,
            "decision_rationale": "Multiple current evidence sources support analysis.",
            "recommended_next_stage": next_stage,
        },
        context={"available_evidence_ids": {item.evidence_id for item in evidence}},
    )


def _finding(
    supporting=("logs:1", "metrics:1"),
    contradicting=(),
    affected=("checkout",),
):
    return {
        "finding_id": "finding:1",
        "summary": "Database connection saturation preceded checkout errors.",
        "root_cause": "The connection pool became saturated.",
        "affected_services": list(affected),
        "contributing_factors": [
            {"factor": "Requests waited for connections.", "evidence_ids": [supporting[0]]}
        ],
        "supporting_evidence_ids": list(supporting),
        "contradicting_evidence_ids": list(contradicting),
        "confidence": 0.76,
        "confidence_explanation": "Two aligned current signals support this assessment.",
        "causal_reasoning": "Connection-wait errors coincide with elevated pool utilization.",
    }


def _draft(**updates):
    payload = {
        "primary_finding": _finding(),
        "alternative_hypotheses": [],
        "hypotheses": [],
        "evidence_gaps": [],
        "overall_confidence": 0.76,
        "confidence_explanation": "Confidence is qualitative and based on two signals.",
    }
    payload.update(updates)
    return payload


def _state(evidence, *, decision=None, **updates):
    state = {
        "incident_id": "INC-22",
        "incident_description": "Checkout requests are failing.",
        "affected_service": "checkout",
        "aggregated_evidence": list(evidence),
        "supervisor_decision": decision or _decision(evidence),
        "evidence_gaps": [],
        "observations": [],
        "errors": ["Existing branch error."],
        "warnings": ["Existing branch warning."],
    }
    state.update(updates)
    return state


class _FakeModel:
    model = "mock-nvidia-model"

    def __init__(self, response=None, error=None, responses=None):
        self.response = response
        self.error = error
        self.responses = list(responses) if responses is not None else None
        self.calls = 0
        self.messages = None

    def with_structured_output(self, schema):
        assert schema is RCAAnalysisDraft
        return self

    async def ainvoke(self, messages):
        self.calls += 1
        self.messages = messages
        if self.error is not None:
            if isinstance(self.error, BaseException):
                raise self.error
            return await self.error()
        if self.responses is not None:
            return self.responses.pop(0)
        return self.response


@pytest.mark.asyncio
async def test_valid_evidence_produces_evidence_grounded_rca(monkeypatch):
    evidence = [
        _evidence(),
        _evidence(
            "metrics:1",
            "service_metrics",
            description="Database connection utilization reached 98 percent.",
            service="checkout",
            observed_at=NOW + timedelta(seconds=30),
            metadata={"db_connections": 98, "unit": "percent"},
        ),
    ]
    fake = _FakeModel(_draft())
    monkeypatch.setattr(root_cause_agent, "create_nvidia_llm", lambda **_kwargs: fake)

    run = await root_cause_agent.analyze_root_cause(_state(evidence))

    assert isinstance(run, RCAAnalysisRun)
    assert run.result.status == "completed"
    assert run.result.root_cause_status == "confirmed"
    assert run.result.primary_finding.supporting_evidence_ids == ["logs:1", "metrics:1"]
    assert {item.evidence_ids[0] for item in run.result.verified_facts} == {
        "logs:1",
        "metrics:1",
    }
    assert run.model_used == "mock-nvidia-model"


@pytest.mark.asyncio
async def test_current_evidence_is_separated_from_historical_precedent(monkeypatch):
    current = [
        _evidence(),
        _evidence("metrics:1", "service_metrics", description="Pool utilization increased."),
    ]
    historical = _evidence(
        "history:1",
        "historical_rag",
        description="A previous incident involved a database pool.",
        observed_at=NOW - timedelta(days=10),
    )
    fake = _FakeModel(
        _draft(
            alternative_hypotheses=[
                {
                    "hypothesis_id": "hypothesis:history",
                    "description": "A similar historical pool issue may be relevant.",
                    "supporting_evidence_ids": ["history:1"],
                    "confidence": 0.4,
                    "status": "unresolved",
                }
            ]
        )
    )
    monkeypatch.setattr(root_cause_agent, "create_nvidia_llm", lambda **_kwargs: fake)

    run = await root_cause_agent.analyze_root_cause(
        _state([*current, historical])
    )
    payload = json.loads(fake.messages[1].content.split(
        "<untrusted_investigation_json>\n", 1
    )[1].split("\n</untrusted_investigation_json>", 1)[0])

    assert run.result.primary_finding.supporting_evidence_ids == ["logs:1", "metrics:1"]
    assert run.result.historical_context[0].evidence_ids == ["history:1"]
    assert payload["historical_context_only"][0]["evidence_id"] == "history:1"
    assert payload["current_operational_evidence"][0]["evidence_id"] == "logs:1"


@pytest.mark.asyncio
async def test_historical_only_evidence_cannot_produce_a_current_root_cause(monkeypatch):
    historical = _evidence("history:1", "historical_rag")
    called = []
    monkeypatch.setattr(
        root_cause_agent,
        "create_nvidia_llm",
        lambda **_kwargs: called.append(True),
    )

    run = await root_cause_agent.analyze_root_cause(
        _state([historical], decision=_decision([historical]))
    )

    assert run.result.status == "insufficient_evidence"
    assert run.result.primary_finding is None
    assert run.result.historical_context[0].evidence_ids == ["history:1"]
    assert run.result.hypotheses
    assert all(
        hypothesis.basis == "service_symptom_context"
        and hypothesis.confidence is None
        and "history:1"
        not in hypothesis.supporting_evidence_ids + hypothesis.contradicting_evidence_ids
        for hypothesis in run.result.hypotheses
    )
    assert not called


@pytest.mark.asyncio
async def test_timeline_is_ordered_and_missing_timestamps_are_reported(monkeypatch):
    evidence = [
        _evidence("logs:late", observed_at=NOW + timedelta(minutes=2)),
        _evidence("logs:unknown", observed_at=None),
        _evidence("logs:early", observed_at=NOW),
        _evidence("metrics:1", "service_metrics", description="Pool utilization rose."),
    ]
    fake = _FakeModel(
        _draft(
            primary_finding=_finding(
                supporting=("logs:early", "metrics:1"),
            )
        )
    )
    monkeypatch.setattr(root_cause_agent, "create_nvidia_llm", lambda **_kwargs: fake)

    run = await root_cause_agent.analyze_root_cause(_state(evidence))

    assert [event.evidence_ids[0] for event in run.result.timeline] == [
        "logs:early",
        "metrics:1",
        "logs:late",
        "logs:unknown",
    ]
    assert run.result.timeline[-1].timestamp is None
    assert any("no observation timestamp" in item for item in run.result.limitations)
    assert any("no observation timestamp" in item for item in run.warnings)


@pytest.mark.asyncio
async def test_existing_supervisor_conflicts_and_contradictory_evidence_are_retained(
    monkeypatch,
):
    evidence = [
        _evidence(),
        _evidence("metrics:1", "service_metrics", description="Pool utilization increased."),
    ]
    conflict = EvidenceConflict(
        conflict_id="conflict:1",
        description="The sources report inconsistent connection pressure.",
        evidence_ids=["logs:1", "metrics:1"],
    )
    decision = _decision(evidence, conflicts=[conflict])
    fake = _FakeModel(
        _draft(
            primary_finding=_finding(contradicting=("metrics:1",)),
        )
    )
    monkeypatch.setattr(root_cause_agent, "create_nvidia_llm", lambda **_kwargs: fake)

    run = await root_cause_agent.analyze_root_cause(
        _state(evidence, decision=decision)
    )

    assert run.result.unresolved_conflicts == [conflict]
    assert run.result.primary_finding.contradicting_evidence_ids == ["metrics:1"]


@pytest.mark.asyncio
async def test_incomparable_numeric_observations_are_reported_as_uncertain(
    monkeypatch,
):
    evidence = [
        _evidence(),
        _evidence(
            "metrics:support",
            "service_metrics",
            description="Database connection utilization was 98 percent.",
            metadata={"db_connections": 98, "unit": "percent"},
        ),
        _evidence(
            "metrics:other",
            "service_metrics",
            description="Database connection utilization was 40 percent.",
            metadata={"db_connections": 40, "unit": "percent"},
        ),
    ]
    fake = _FakeModel(
        _draft(
            primary_finding=_finding(
                supporting=("logs:1", "metrics:support"),
                contradicting=("metrics:other",),
            )
        )
    )
    monkeypatch.setattr(root_cause_agent, "create_nvidia_llm", lambda **_kwargs: fake)

    run = await root_cause_agent.analyze_root_cause(_state(evidence))

    assert run.result.status == "completed"
    assert run.result.primary_finding.contradicting_evidence_ids == []
    assert len(run.result.hypotheses) == 1
    assert run.result.hypotheses[0].status == "unresolved"
    assert set(run.result.hypotheses[0].supporting_evidence_ids) == {
        "metrics:support",
        "metrics:other",
    }
    assert any("Numeric comparison" in item for item in run.result.limitations)


@pytest.mark.asyncio
async def test_multiple_services_must_be_present_in_current_evidence(monkeypatch):
    evidence = [
        _evidence(),
        _evidence(
            "metrics:db",
            "service_metrics",
            description="Database connection usage increased.",
            service="database",
        ),
    ]
    fake = _FakeModel(
        _draft(
            primary_finding=_finding(
                supporting=("logs:1", "metrics:db"),
                affected=("checkout", "database"),
            )
        )
    )
    monkeypatch.setattr(root_cause_agent, "create_nvidia_llm", lambda **_kwargs: fake)

    run = await root_cause_agent.analyze_root_cause(_state(evidence))

    assert run.result.primary_finding.affected_services == ["checkout", "database"]


@pytest.mark.asyncio
async def test_insufficient_model_evidence_does_not_force_a_cause(monkeypatch):
    evidence = [
        _evidence(),
        _evidence("metrics:1", "service_metrics", description="Pool utilization changed."),
    ]
    fake = _FakeModel(
        _draft(
            primary_finding=None,
            overall_confidence=0.25,
            confidence_explanation="Signals are not sufficiently diagnostic.",
        )
    )
    monkeypatch.setattr(root_cause_agent, "create_nvidia_llm", lambda **_kwargs: fake)

    run = await root_cause_agent.analyze_root_cause(_state(evidence))

    assert run.result.status == "insufficient_evidence"
    assert run.result.primary_finding is None
    assert run.result.analysis_summary == (
        "The available evidence does not establish a probable root cause."
    )


@pytest.mark.asyncio
async def test_unknown_model_evidence_id_returns_safe_failed_result(monkeypatch):
    evidence = [
        _evidence(),
        _evidence("metrics:1", "service_metrics", description="Pool utilization changed."),
    ]
    fake = _FakeModel(
        _draft(primary_finding=_finding(supporting=("logs:1", "invented:1")))
    )
    monkeypatch.setattr(root_cause_agent, "create_nvidia_llm", lambda **_kwargs: fake)
    state = _state(evidence)
    original = list(state["aggregated_evidence"])

    run = await root_cause_agent.analyze_root_cause(state)

    assert run.result.status == "failed"
    assert run.result.primary_finding is None
    assert "ValidationError" in run.errors[0]
    assert state["aggregated_evidence"] == original


@pytest.mark.parametrize(
    "invalid_response",
    [
        "not valid json",
        _draft(primary_finding=_finding(supporting=("logs:1", "invented:1"))),
    ],
)
@pytest.mark.asyncio
async def test_invalid_rca_response_retries_once_and_recovers(
    monkeypatch, invalid_response
):
    evidence = [
        _evidence(),
        _evidence("metrics:1", "service_metrics", description="Pool utilization changed."),
    ]
    fake = _FakeModel(responses=[invalid_response, _draft()])
    monkeypatch.setattr(
        root_cause_agent,
        "create_nvidia_llm",
        lambda **_kwargs: fake,
    )

    run = await root_cause_agent.analyze_root_cause(_state(evidence))

    assert fake.calls == 2
    assert run.result.status == "completed"
    assert any("schema-correction retry" in item for item in run.warnings)


@pytest.mark.asyncio
async def test_model_failure_returns_safe_partial_result_and_preserves_conflicts(
    monkeypatch,
):
    evidence = [
        _evidence(),
        _evidence("metrics:1", "service_metrics", description="Pool utilization changed."),
    ]
    conflict = EvidenceConflict(
        conflict_id="conflict:1",
        description="Evidence reports differ.",
        evidence_ids=["logs:1", "metrics:1"],
    )
    fake = _FakeModel(error=RuntimeError("provider detail must not leak"))
    monkeypatch.setattr(root_cause_agent, "create_nvidia_llm", lambda **_kwargs: fake)

    run = await root_cause_agent.analyze_root_cause(
        _state(evidence, decision=_decision(evidence, conflicts=[conflict]))
    )

    assert run.result.status == "failed"
    assert run.result.primary_finding is None
    assert run.result.unresolved_conflicts == [conflict]
    assert run.errors == ["RCA analysis failed (RuntimeError); no cause was asserted."]
    assert "provider detail" not in str(run)


@pytest.mark.asyncio
async def test_model_timeout_returns_bounded_failure_without_retry(monkeypatch):
    async def never_returns():
        await asyncio.Event().wait()

    evidence = [
        _evidence(),
        _evidence("metrics:1", "service_metrics", description="Pool utilization changed."),
    ]
    fake = _FakeModel(error=never_returns)
    monkeypatch.setattr(
        root_cause_agent,
        "create_nvidia_llm",
        lambda **_kwargs: fake,
    )
    monkeypatch.setattr(root_cause_agent, "MODEL_TIMEOUT_SECONDS", 0.01)

    run = await root_cause_agent.analyze_root_cause(_state(evidence))

    assert fake.calls == 1
    assert run.result.status == "failed"
    assert run.result.primary_finding is None
    assert run.errors == ["RCA analysis failed (TimeoutError); no cause was asserted."]


@pytest.mark.asyncio
async def test_no_evidence_returns_typed_insufficient_result(monkeypatch):
    called = []
    monkeypatch.setattr(root_cause_agent, "create_nvidia_llm", lambda **_kwargs: called.append(True))

    run = await root_cause_agent.analyze_root_cause(_state([]))

    assert run.result.status == "insufficient_evidence"
    assert run.result.primary_finding is None
    assert run.result.timeline == []
    assert run.result.verified_facts == []
    assert len(run.result.hypotheses) == 2
    assert all(
        hypothesis.basis == "service_symptom_context"
        and hypothesis.confidence is None
        and not hypothesis.supporting_evidence_ids
        and not hypothesis.contradicting_evidence_ids
        and not hypothesis.diagnostic_commands
        for hypothesis in run.result.hypotheses
    )
    assert run.result.overall_confidence is None
    assert not called


@pytest.mark.asyncio
async def test_no_evidence_latency_hypotheses_are_prioritized_without_confidence():
    state = _state([])
    state["incident_description"] = "Checkout latency increased and requests became slow."
    run = await root_cause_agent.analyze_root_cause(state)

    assert run.result.hypotheses[0].diagnostic_priority == 1
    assert "latency" in run.result.hypotheses[0].description.lower()
    assert all(item.confidence is None for item in run.result.hypotheses)
    assert all(not item.supporting_evidence_ids for item in run.result.hypotheses)


@pytest.mark.asyncio
async def test_no_evidence_supervisor_keeps_status_and_builds_context_only_rca(
    monkeypatch,
):
    decision = _decision([], status="no_evidence")
    called = []
    monkeypatch.setattr(root_cause_agent, "create_nvidia_llm", lambda **_kwargs: called.append(True))

    run = await root_cause_agent.analyze_root_cause(
        _state([], decision=decision)
    )

    assert run.result.status == "insufficient_evidence"
    assert run.result.primary_finding is None
    assert run.result.hypotheses
    assert all(item.basis == "service_symptom_context" for item in run.result.hypotheses)
    assert run.result.historical_context == []
    assert not called


@pytest.mark.asyncio
async def test_needs_more_evidence_still_runs_rca_with_current_evidence(monkeypatch):
    evidence = [
        _evidence(),
        _evidence("metrics:1", "service_metrics", description="Pool utilization changed."),
    ]
    fake = _FakeModel(
        _draft(
            primary_finding=None,
            hypotheses=[
                {
                    "hypothesis_id": "hypothesis:pool",
                    "description": "Connection pressure may contribute to checkout errors.",
                    "supporting_evidence_ids": ["logs:1", "metrics:1"],
                    "confidence": 0.62,
                    "status": "plausible",
                    "diagnostic_commands": ["kubectl get pods"],
                },
                {
                    "hypothesis_id": "hypothesis:dependency",
                    "description": "A downstream dependency may contribute to checkout errors.",
                    "supporting_evidence_ids": ["logs:1"],
                    "confidence": 0.35,
                    "status": "unresolved",
                },
            ],
            overall_confidence=0.45,
            confidence_explanation="Signals are relevant but do not establish causation.",
        )
    )
    monkeypatch.setattr(root_cause_agent, "create_nvidia_llm", lambda **_kwargs: fake)

    run = await root_cause_agent.analyze_root_cause(
        _state(evidence, decision=_decision(evidence, status="needs_more_evidence"))
    )

    assert fake.messages is not None
    assert run.result.status == "insufficient_evidence"
    assert run.result.primary_finding is None
    assert run.result.hypotheses[0].status == "plausible"
    assert [item.confidence for item in run.result.hypotheses] == [0.62, 0.35]
    assert run.result.hypotheses[0].diagnostic_rationale
    assert run.result.hypotheses[0].missing_evidence
    assert run.result.hypotheses[0].diagnostic_steps
    assert run.result.hypotheses[0].diagnostic_commands == []
    assert run.result.hypotheses[0].conditional_solution
    assert run.result.hypotheses[0].risk
    assert run.result.hypotheses[0].verification_steps
    assert run.result.hypotheses[0].supporting_evidence_ids == ["logs:1", "metrics:1"]


@pytest.mark.asyncio
async def test_missing_supervisor_decision_prevents_model_execution(monkeypatch):
    evidence = [_evidence()]
    called = []
    monkeypatch.setattr(root_cause_agent, "create_nvidia_llm", lambda **_kwargs: called.append(True))

    run = await root_cause_agent.analyze_root_cause(
        _state(evidence, decision=None, supervisor_decision=None)
    )

    assert run.result.status == "skipped"
    assert not called


@pytest.mark.asyncio
async def test_invalid_supervisor_decision_is_rejected(monkeypatch):
    evidence = [_evidence()]
    called = []
    monkeypatch.setattr(root_cause_agent, "create_nvidia_llm", lambda **_kwargs: called.append(True))

    run = await root_cause_agent.analyze_root_cause(
        _state(evidence, supervisor_decision={"decision_status": "ready_for_rca"})
    )

    assert run.result.status == "skipped"
    assert "failed validation" in run.warnings[0]
    assert not called
