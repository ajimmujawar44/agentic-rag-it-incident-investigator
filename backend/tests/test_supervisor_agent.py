import asyncio
from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from app.agents import supervisor_agent
from app.schemas import (
    Evidence,
    EvidenceConflict,
    EvidenceGap,
    InvestigationDecision,
)


NOW = datetime(2026, 11, 6, 12, 0, tzinfo=timezone.utc)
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
    description="checkout latency increased in request logs",
    observed_at=NOW,
    service="checkout",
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


def _state(evidence=(), **updates):
    state = {
        "incident_id": "INC-21",
        "incident_description": "checkout latency increased",
        "affected_service": "checkout",
        "aggregated_evidence": list(evidence),
        "execution_metadata": {},
        "evidence_gaps": [],
        "errors": [],
        "warnings": [],
    }
    state.update(updates)
    return state


def _decision_payload(evidence_ids=(), **updates):
    payload = {
        "incident_id": "INC-21",
        "decision_status": "needs_more_evidence",
        "evidence_sufficiency": "partial",
        "evidence_summary": "Relevant evidence was reviewed.",
        "source_assessments": [
            {
                "source_type": source_type,
                "evidence_count": 0,
                "evidence_classifications": [],
                "execution_status": "not_run",
                "quality": "unavailable",
                "assessment": "No evidence was supplied by this source.",
            }
            for source_type in SOURCE_TYPES
        ],
        "evidence_gaps": [],
        "conflicts": [],
        "supporting_evidence_ids": list(evidence_ids),
        "historical_current_alignment": "not_comparable",
        "confidence": 0.5,
        "decision_rationale": "Additional corroboration is needed.",
        "recommended_next_stage": "additional_evidence_collection",
    }
    payload.update(updates)
    return payload


class _FakeModel:
    def __init__(self, response=None, error=None, responses=None):
        self.response = response
        self.error = error
        self.responses = list(responses) if responses is not None else None
        self.calls = 0
        self.messages = []

    def with_structured_output(self, _schema):
        return self

    async def ainvoke(self, messages):
        self.calls += 1
        self.messages.append(messages)
        if self.error is not None:
            if isinstance(self.error, BaseException):
                raise self.error
            return await self.error()
        if self.responses is not None:
            return self.responses.pop(0)
        return self.response


@pytest.fixture(autouse=True)
def _default_model_failure(monkeypatch):
    monkeypatch.setattr(
        supervisor_agent,
        "create_nvidia_llm",
        lambda **_kwargs: _FakeModel(
            error=RuntimeError("provider details must not leak")
        ),
    )


def test_decision_schema_validates_supported_values_and_nested_fields():
    decision = InvestigationDecision.model_validate(
        _decision_payload(["logs:1"]),
        context={"available_evidence_ids": {"logs:1"}},
    )

    assert decision.decision_status == "needs_more_evidence"
    assert decision.confidence == 0.5
    assert decision.source_assessments[0].source_type == "historical_rag"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("decision_status", "root_cause_found"),
        ("evidence_sufficiency", "unknown"),
        ("recommended_next_stage", "remediate"),
        ("confidence", -0.01),
        ("confidence", 1.01),
    ],
)
def test_decision_schema_rejects_invalid_values(field, value):
    with pytest.raises(ValidationError):
        InvestigationDecision.model_validate(_decision_payload(**{field: value}))


def test_decision_schema_rejects_unknown_evidence_references():
    with pytest.raises(ValidationError, match="not present"):
        InvestigationDecision.model_validate(
            _decision_payload(["fabricated:1"]),
            context={"available_evidence_ids": {"logs:1"}},
        )


def test_decision_schema_rejects_missing_required_fields():
    payload = _decision_payload()
    payload.pop("decision_rationale")
    with pytest.raises(ValidationError):
        InvestigationDecision.model_validate(payload)


def test_decision_schema_requires_citations_for_observed_facts():
    payload = _decision_payload(
        observed_facts=[
            {"statement": "A verified fact.", "statement_type": "observed_fact"}
        ]
    )
    with pytest.raises(ValidationError, match="require evidence IDs"):
        InvestigationDecision.model_validate(payload)


@pytest.mark.asyncio
async def test_no_evidence_returns_manual_review_without_claiming_health():
    result = await supervisor_agent.assess_investigation(_state())

    assert result.decision.decision_status == "no_evidence"
    assert result.decision.evidence_sufficiency == "insufficient"
    assert result.decision.recommended_next_stage == "manual_review"
    assert "cannot infer system health" in result.decision.decision_rationale
    assert not result.decision.observed_facts
    assert result.input_evidence_count == 0


@pytest.mark.asyncio
async def test_all_specialists_failed_are_reported_but_produce_no_invented_evidence():
    failed_metadata = {
        f"{source_type}.run": {
            "agent_name": agent_name,
            "status": "failed",
        }
        for source_type, agent_name in supervisor_agent.SOURCE_TO_AGENT.items()
    }

    result = await supervisor_agent.assess_investigation(
        _state(
            [],
            errors=["All investigation branches failed."],
            execution_metadata=failed_metadata,
        )
    )

    assert result.decision.decision_status == "no_evidence"
    assert result.decision.recommended_next_stage == "manual_review"
    assert all(
        item.execution_status == "failed"
        for item in result.decision.source_assessments
    )
    assert not result.decision.observed_facts


@pytest.mark.asyncio
async def test_historical_only_evidence_is_context_not_current_confirmation():
    historical = _evidence(
        "rag:1",
        "historical_rag",
        description="checkout latency increased in a prior incident",
        observed_at=NOW,
    )

    result = await supervisor_agent.assess_investigation(_state([historical]))

    assert result.decision.decision_status == "needs_more_evidence"
    assert result.decision.evidence_sufficiency == "insufficient"
    assert result.decision.historical_current_alignment == "historical_only"
    assert result.decision.historical_context[0].evidence_ids == ["rag:1"]
    assert not result.decision.observed_facts


@pytest.mark.asyncio
async def test_only_one_current_source_is_not_sufficient():
    current = _evidence()

    result = await supervisor_agent.assess_investigation(_state([current]))

    assert result.decision.decision_status == "needs_more_evidence"
    assert result.decision.evidence_sufficiency == "partial"
    assert result.decision.recommended_next_stage == "additional_evidence_collection"


@pytest.mark.asyncio
async def test_prometheus_up_series_at_one_is_not_incident_symptom_corroboration():
    logs = _evidence("logs:1")
    scrape_up = _evidence(
        "prom:1",
        "prometheus",
        description="Prometheus up scrape-health series",
        metadata={
            "query": "up",
            "result": {
                "metric": {"__name__": "up", "service": "checkout"},
                "value": [NOW.timestamp(), "1"],
            },
        },
    )

    result = await supervisor_agent.assess_investigation(
        _state([logs, scrape_up])
    )

    assert result.decision.decision_status == "needs_more_evidence"
    assert result.decision.evidence_sufficiency == "partial"


@pytest.mark.asyncio
async def test_prometheus_down_target_can_corroborate_current_log_signal():
    logs = _evidence("logs:1")
    scrape_down = _evidence(
        "prom:1",
        "prometheus",
        description="Prometheus up scrape-health series",
        metadata={
            "query": "up",
            "result": {
                "metric": {"__name__": "up", "service": "checkout"},
                "value": [NOW.timestamp(), "0"],
            },
        },
    )

    result = await supervisor_agent.assess_investigation(
        _state([logs, scrape_down])
    )

    assert result.decision.decision_status == "ready_for_rca"
    assert result.decision.evidence_sufficiency == "sufficient"


@pytest.mark.asyncio
async def test_relevant_corroborated_timestamped_sources_are_ready_for_rca():
    logs = _evidence("logs:1", "application_logs")
    metrics = _evidence(
        "metrics:1",
        "service_metrics",
        description="checkout latency metric increased",
        metadata={"avg_latency_ms": 850},
    )

    result = await supervisor_agent.assess_investigation(_state([logs, metrics]))

    assert result.decision.decision_status == "ready_for_rca"
    assert result.decision.evidence_sufficiency == "sufficient"
    assert result.decision.recommended_next_stage == "root_cause_analysis"
    assert set(result.decision.supporting_evidence_ids) == {"logs:1", "metrics:1"}


@pytest.mark.asyncio
async def test_unrelated_or_unserviceable_evidence_is_not_sufficient():
    unrelated = _evidence(
        "logs:other",
        description="catalog cache warming completed",
        service="catalog",
    )

    result = await supervisor_agent.assess_investigation(_state([unrelated]))

    assert result.decision.decision_status == "needs_more_evidence"
    assert not result.decision.supporting_evidence_ids
    assert any("No current operational evidence" in gap.description
               for gap in result.decision.evidence_gaps)


@pytest.mark.asyncio
async def test_missing_timestamps_reduce_evidence_quality():
    logs = _evidence("logs:1", observed_at=None)
    metrics = _evidence(
        "metrics:1",
        "service_metrics",
        description="checkout latency metric increased",
        observed_at=None,
        metadata={"avg_latency_ms": 850},
    )

    result = await supervisor_agent.assess_investigation(_state([logs, metrics]))

    assert result.decision.decision_status == "needs_more_evidence"
    assert result.decision.evidence_sufficiency == "partial"
    assert not result.decision.supporting_evidence_ids


@pytest.mark.asyncio
async def test_timestamp_and_service_aligned_metric_disagreement_is_conflict():
    first = _evidence(
        "metric:1",
        "service_metrics",
        description="checkout average latency metric",
        metadata={"avg_latency_ms": 300},
    )
    second = _evidence(
        "metric:2",
        "service_metrics",
        description="checkout average latency metric",
        metadata={"avg_latency_ms": 900},
    )

    result = await supervisor_agent.assess_investigation(_state([first, second]))

    assert result.decision.decision_status == "conflicting_evidence"
    assert result.decision.recommended_next_stage == "evidence_conflict_review"
    assert result.decision.conflicts[0].evidence_ids == ["metric:1", "metric:2"]


@pytest.mark.asyncio
async def test_partial_branch_failure_does_not_invalidate_surviving_evidence():
    logs = _evidence("logs:1")
    metrics = _evidence(
        "metrics:1",
        "service_metrics",
        description="checkout latency metric increased",
        metadata={"avg_latency_ms": 850},
    )
    state = _state(
        [logs, metrics],
        errors=["Prometheus is unavailable."],
        execution_metadata={
            "log.run": {"agent_name": "log_analysis", "status": "success"},
            "metrics.run": {"agent_name": "metrics_analysis", "status": "success"},
            "prom.run": {"agent_name": "prometheus_analysis", "status": "failed"},
        },
    )

    result = await supervisor_agent.assess_investigation(state)

    assert result.decision.decision_status == "ready_for_rca"
    assert "Prometheus is unavailable." not in result.errors
    prometheus = next(
        item
        for item in result.decision.source_assessments
        if item.source_type == "prometheus"
    )
    assert prometheus.execution_status == "failed"


@pytest.mark.asyncio
async def test_duplicate_evidence_ids_are_not_counted_twice():
    record = _evidence("logs:1")

    result = await supervisor_agent.assess_investigation(_state([record, record]))

    logs = next(
        item
        for item in result.decision.source_assessments
        if item.source_type == "application_logs"
    )
    assert logs.evidence_count == 1
    assert result.input_evidence_count == 1


@pytest.mark.asyncio
async def test_unsupported_and_duplicate_observations_are_flagged_as_gaps():
    record = _evidence()
    observations = [
        {
            "observation_id": "obs:1",
            "agent_name": "log_analysis",
            "observation": "The service is slow.",
            "evidence_classification": "current",
            "evidence_ids": [],
        },
        {
            "observation_id": "obs:2",
            "agent_name": "metrics_analysis",
            "observation": "The service is slow.",
            "evidence_classification": "current",
            "evidence_ids": ["unknown:1"],
        },
    ]

    result = await supervisor_agent.assess_investigation(
        _state([record], observations=observations)
    )

    descriptions = [item.description for item in result.decision.evidence_gaps]
    assert any("lacked valid citations" in item for item in descriptions)
    assert any("duplicate specialist observation" in item for item in descriptions)


@pytest.mark.asyncio
async def test_historical_current_disagreement_is_reported_from_structured_review(
    monkeypatch,
):
    historical = _evidence(
        "rag:1",
        "historical_rag",
        description="checkout latency returned to normal during prior event",
    )
    logs = _evidence()
    response = _decision_payload(
        ["logs:1"],
        historical_current_alignment="disagreement",
    )
    monkeypatch.setattr(
        supervisor_agent,
        "create_nvidia_llm",
        lambda **_kwargs: _FakeModel(response=response),
    )

    result = await supervisor_agent.assess_investigation(
        _state([historical, logs])
    )

    assert result.decision.historical_current_alignment == "disagreement"
    assert not result.fallback_used


@pytest.mark.parametrize(
    "bad_response",
    [
        "not json",
        {"decision_status": "invalid"},
    ],
)
@pytest.mark.asyncio
async def test_invalid_model_output_uses_safe_fallback(monkeypatch, bad_response):
    monkeypatch.setattr(
        supervisor_agent,
        "create_nvidia_llm",
        lambda **_kwargs: _FakeModel(response=bad_response),
    )
    evidence = _evidence()

    result = await supervisor_agent.assess_investigation(_state([evidence]))

    assert result.fallback_used
    assert result.errors
    assert result.decision.decision_status == "needs_more_evidence"
    assert "provider details" not in str(result.errors)


@pytest.mark.asyncio
async def test_invalid_model_response_retries_once_and_recovers(monkeypatch):
    response = _decision_payload(["logs:1"])
    fake = _FakeModel(responses=["not json", response])
    monkeypatch.setattr(
        supervisor_agent,
        "create_nvidia_llm",
        lambda **_kwargs: fake,
    )

    result = await supervisor_agent.assess_investigation(_state([_evidence()]))

    assert fake.calls == 2
    assert (
        "no_evidence requires insufficient and manual_review"
        in fake.messages[0][0].content
    )
    assert "cross-field" in fake.messages[1][-1].content
    assert not result.fallback_used
    assert any("schema-correction retry" in item for item in result.warnings)


@pytest.mark.asyncio
async def test_model_timeout_uses_safe_fallback(monkeypatch):
    async def never_returns():
        await asyncio.Event().wait()

    fake = _FakeModel(error=never_returns)
    monkeypatch.setattr(
        supervisor_agent,
        "create_nvidia_llm",
        lambda **_kwargs: fake,
    )
    monkeypatch.setattr(supervisor_agent, "MODEL_TIMEOUT_SECONDS", 0.01)

    result = await supervisor_agent.assess_investigation(_state([_evidence()]))

    assert result.fallback_used
    assert "TimeoutError" in result.errors[0]
    assert fake.calls == 1


@pytest.mark.asyncio
async def test_model_exception_uses_safe_fallback(monkeypatch):
    monkeypatch.setattr(
        supervisor_agent,
        "create_nvidia_llm",
        lambda **_kwargs: _FakeModel(error=RuntimeError("secret response")),
    )

    result = await supervisor_agent.assess_investigation(_state([_evidence()]))

    assert result.fallback_used
    assert "RuntimeError" in result.errors[0]
    assert "secret response" not in str(result.errors)


@pytest.mark.asyncio
async def test_hallucinated_evidence_id_is_rejected(monkeypatch):
    response = _decision_payload(["fabricated:99"])
    monkeypatch.setattr(
        supervisor_agent,
        "create_nvidia_llm",
        lambda **_kwargs: _FakeModel(response=response),
    )

    result = await supervisor_agent.assess_investigation(_state([_evidence()]))

    assert result.fallback_used
    assert "ValidationError" in result.errors[0]
    assert result.decision.supporting_evidence_ids == ["logs:1"]


@pytest.mark.asyncio
async def test_response_with_unsupported_root_cause_claim_is_rejected(monkeypatch):
    response = _decision_payload(
        ["logs:1"],
        decision_rationale="The root cause is a database overload.",
    )
    monkeypatch.setattr(
        supervisor_agent,
        "create_nvidia_llm",
        lambda **_kwargs: _FakeModel(response=response),
    )

    result = await supervisor_agent.assess_investigation(_state([_evidence()]))

    assert result.fallback_used
    assert "ValueError" in result.errors[0]
    assert "root cause" not in result.decision.decision_rationale.lower()


@pytest.mark.asyncio
async def test_invalid_incident_state_uses_deterministic_fallback():
    result = await supervisor_agent.assess_investigation(
        _state([_evidence()], incident_description=" ")
    )

    assert result.fallback_used
    assert "ValidationError" in result.errors[0]
    assert result.decision.decision_status == "needs_more_evidence"


@pytest.mark.asyncio
async def test_valid_structured_model_response_is_policy_checked(monkeypatch):
    response = _decision_payload(
        ["logs:1"],
        decision_status="ready_for_rca",
        evidence_sufficiency="sufficient",
        recommended_next_stage="root_cause_analysis",
        historical_current_alignment="aligned",
    )
    monkeypatch.setattr(
        supervisor_agent,
        "create_nvidia_llm",
        lambda **_kwargs: _FakeModel(response=response),
    )
    evidence = _evidence()

    result = await supervisor_agent.assess_investigation(_state([evidence]))

    assert not result.fallback_used
    assert result.decision.decision_status == "needs_more_evidence"
    assert result.decision.evidence_sufficiency == "partial"
    assert result.decision.historical_current_alignment == "no_historical_evidence"


@pytest.mark.asyncio
async def test_model_conflict_review_requires_actual_current_evidence_ids(monkeypatch):
    logs = _evidence("logs:1")
    metrics = _evidence(
        "metrics:1",
        "service_metrics",
        description="checkout latency metric increased",
        metadata={"avg_latency_ms": 850},
    )
    response = _decision_payload(
        ["logs:1", "metrics:1"],
        conflicts=[
            {
                "conflict_id": "model-conflict",
                "description": "The two current observations disagree.",
                "evidence_ids": ["logs:1", "metrics:1"],
            }
        ],
    )
    monkeypatch.setattr(
        supervisor_agent,
        "create_nvidia_llm",
        lambda **_kwargs: _FakeModel(response=response),
    )

    result = await supervisor_agent.assess_investigation(
        _state([logs, metrics])
    )

    assert result.decision.decision_status == "conflicting_evidence"
    assert result.decision.evidence_sufficiency == "partial"
    assert result.decision.conflicts[0].evidence_ids == ["logs:1", "metrics:1"]
