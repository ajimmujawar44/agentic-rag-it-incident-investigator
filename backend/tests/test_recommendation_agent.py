import asyncio
import json

import pytest
from pydantic import ValidationError

from app.agents import recommendation_agent
from app.schemas import Evidence, RCAFinding, RCAResult
from app.schemas.rca import RCAHypothesis
from app.schemas.recommendations import RecommendationDraftSet

_CAUSES = {
    "database": (
        "The database connection pool is saturated and acquisition waits increased.",
        "Database connection pool saturation caused acquisition waits.",
        (
            "Investigate database connection pool saturation and acquisition waits",
            "Monitor database connection pool saturation",
            "Measure database connection acquisition latency",
        ),
    ),
    "cpu": (
        "CPU saturation and resource contention increased for the checkout workload.",
        "CPU saturation caused the checkout workload to slow.",
        (
            "Investigate CPU saturation and resource contention",
            "Monitor CPU saturation for the checkout workload",
            "Compare CPU utilization with workload contention",
        ),
    ),
    "memory": (
        "Memory growth and object retention are consistent with a memory leak.",
        "Memory growth and object retention indicate a memory leak.",
        (
            "Investigate memory growth and object retention",
            "Monitor memory growth for the affected service",
            "Profile object retention to verify the memory leak",
        ),
    ),
    "timeout": (
        "API request timeouts coincide with downstream latency and dependency failures.",
        "Downstream latency caused API request timeouts.",
        (
            "Investigate API request timeouts and downstream latency",
            "Monitor API request timeouts and dependency failures",
            "Compare API request timing with downstream dependency latency",
        ),
    ),
}


def _state(kind="database", *, environment="staging", historical=True):
    evidence_description, cause, _titles = _CAUSES[kind]
    evidence = [
        Evidence(
            evidence_id="current-1",
            source_type="service_metrics",
            source_name="metrics",
            description=evidence_description,
            service="checkout",
        ),
        Evidence(
            evidence_id="current-2",
            source_type="application_logs",
            source_name="logs",
            description=f"Observed incident signal: {evidence_description}",
            service="checkout",
        ),
    ]
    historical_evidence = Evidence(
        evidence_id="historical-1",
        source_type="historical_rag",
        source_name="incident-rag",
        description="A previous incident mentioned an unrelated cache issue.",
        service="checkout",
    )
    finding = RCAFinding(
        finding_id="finding-1",
        summary=cause,
        root_cause=cause,
        affected_services=["checkout"],
        supporting_evidence_ids=["current-1"],
        contradicting_evidence_ids=["current-2"],
        confidence=0.82,
        confidence_explanation="The current signals align.",
        causal_reasoning=cause,
    )
    rca = RCAResult(
        status="completed",
        incident_id="INC-1",
        incident_summary="Checkout is degraded.",
        primary_finding=finding,
        historical_context=(
            [
                {
                    "statement": historical_evidence.description,
                    "statement_type": "historical_context",
                    "evidence_ids": ["historical-1"],
                }
            ]
            if historical
            else []
        ),
        overall_confidence=0.82,
        confidence_explanation="Current evidence supports the finding.",
        analysis_summary="A primary finding was identified.",
    )
    return {
        "incident_id": "INC-1",
        "incident_description": "Checkout is degraded.",
        "affected_service": "checkout",
        "environment": environment,
        "aggregated_evidence": evidence
        + ([historical_evidence] if historical else []),
        "rca_result": rca,
        "evidence_gaps": [],
    }


def _response(kind="database", *, evidence_ids=None, finding_ids=None, **changes):
    _evidence_description, _cause, titles = _CAUSES[kind]
    categories = ("corrective", "preventive", "diagnostic")
    recommendations = []
    for index, (category, title) in enumerate(zip(categories, titles)):
        item = {
            "recommendation_id": f"rec-{index}",
            "title": title,
            "description": title,
            "category": category,
            "priority": "high" if category == "corrective" else "medium",
            "urgency": "immediate" if category == "corrective" else "planned",
            "rationale": "Supported by the validated finding and current evidence.",
            "supporting_evidence_ids": evidence_ids or ["current-1"],
            "related_finding_ids": finding_ids or ["finding-1"],
            "affected_services": ["checkout"],
            "expected_impact": "Improve the affected service behavior.",
            "implementation_risk": "Review the proposed action before applying it.",
            "implementation_effort": "medium",
            "prerequisites": [],
            "verification_steps": [
                "Compare the affected service behavior with the cited current evidence."
            ],
            "rollback_considerations": [],
            "confidence": 0.8,
            "requires_human_approval": False,
        }
        item.update(changes.get(category, {}))
        recommendations.append(item)
    return {
        "recommendations": recommendations,
        "overall_summary": "Actions are based on the validated RCA and current evidence.",
    }


class _FakeModel:
    model = "mock-nvidia"

    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.messages = None
        self.schema = None
        self.structured_output_called = False

    def with_structured_output(self, schema):
        self.schema = schema
        self.structured_output_called = True
        raise AssertionError("NVIDIA compatibility requires plain ainvoke()")

    async def ainvoke(self, messages):
        self.messages = messages
        if self.error:
            raise self.error
        return self.response


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["database", "cpu", "memory", "timeout"])
async def test_recommendations_are_specific_to_the_validated_root_cause(
    monkeypatch, kind
):
    fake = _FakeModel(_response(kind))
    monkeypatch.setattr(recommendation_agent, "create_nvidia_llm", lambda: fake)
    state = _state(kind)
    original_state = json.dumps(
        {
            "evidence": [item.model_dump(mode="json") for item in state["aggregated_evidence"]],
            "rca": state["rca_result"].model_dump(mode="json"),
        },
        sort_keys=True,
    )

    result = await recommendation_agent.generate_recommendations(state)

    assert result.status == "completed"
    assert {item.category for item in result.recommendations} == {
        "corrective",
        "preventive",
        "diagnostic",
    }
    assert all(item.related_finding_ids == ["finding-1"] for item in result.recommendations)
    assert all(item.supporting_evidence_ids == ["current-1"] for item in result.recommendations)
    assert all(_CAUSES[kind][2][index].split()[0].casefold() in item.title.casefold()
               or kind == "timeout"
               for index, item in enumerate(result.recommendations))
    assert fake.structured_output_called is False
    prompt = "\n".join(str(message.content) for message in fake.messages)
    assert "historical_context_only" in prompt
    assert "historical-1" in prompt
    assert "Historical evidence is context only" in fake.messages[0].content
    assert original_state == json.dumps(
        {
            "evidence": [item.model_dump(mode="json") for item in state["aggregated_evidence"]],
            "rca": state["rca_result"].model_dump(mode="json"),
        },
        sort_keys=True,
    )


@pytest.mark.asyncio
async def test_high_error_rate_finding_generates_error_specific_actions(monkeypatch):
    state = _state("timeout")
    finding = state["rca_result"].primary_finding.model_copy(
        update={
            "summary": "High error rate affects the checkout endpoint.",
            "root_cause": "Dependency failures produce a high error rate.",
            "causal_reasoning": "Current endpoint errors coincide with dependency failures.",
        }
    )
    state["rca_result"] = state["rca_result"].model_copy(
        update={"primary_finding": finding}
    )
    for evidence in state["aggregated_evidence"]:
        if evidence.evidence_id == "current-1":
            evidence.description = "High error rate and dependency failures affect checkout endpoint."
    response = _response(
        "timeout",
        corrective={
            "title": "Investigate high error rate patterns at the affected endpoint",
            "description": "Review endpoint errors and dependency failures.",
        },
        preventive={
            "title": "Monitor high error rate and dependency failures",
            "description": "Alert on repeated endpoint errors.",
        },
        diagnostic={
            "title": "Compare endpoint errors with dependency failures",
            "description": "Group observed errors by affected endpoint.",
        },
    )
    fake = _FakeModel(response)
    monkeypatch.setattr(recommendation_agent, "create_nvidia_llm", lambda: fake)

    result = await recommendation_agent.generate_recommendations(state)

    assert result.status == "completed"
    assert "endpoint" in result.recommendations[0].title


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("response", "error"),
    [
        ({"recommendations": [{"broken": True}]}, None),
        (_response("database", evidence_ids=["not-current"]), None),
        (_response("database", evidence_ids=["historical-1"]), None),
        (_response("database", finding_ids=["not-a-finding"]), None),
        (_response("database", corrective={"verification_steps": []}), None),
        (_response("database", corrective={"confidence": 1.5}), None),
        (
            _response(
                "database",
                corrective={
                    "title": "Raise the database pool to 100 connections",
                    "description": "Increase the limit to 100.",
                },
            ),
            None,
        ),
        (None, RuntimeError("model unavailable")),
        (None, asyncio.TimeoutError()),
    ],
)
async def test_invalid_or_failed_model_responses_return_safe_failure(
    monkeypatch, response, error
):
    fake = _FakeModel(response=response, error=error)
    monkeypatch.setattr(recommendation_agent, "create_nvidia_llm", lambda: fake)

    result = await recommendation_agent.generate_recommendations(_state())

    assert result.status == "failed"
    assert result.recommendations == []
    assert result.errors


@pytest.mark.asyncio
async def test_historical_only_rca_does_not_generate_actions(monkeypatch):
    state = _state()
    state["rca_result"] = RCAResult(
        status="insufficient_evidence",
        incident_id="INC-1",
        incident_summary="Insufficient current evidence.",
        historical_context=[
            {
                "statement": "Prior incident involved a database pool.",
                "statement_type": "historical_context",
                "evidence_ids": ["historical-1"],
            }
        ],
        overall_confidence=0.0,
        confidence_explanation="No current evidence supports a finding.",
        analysis_summary="No root cause asserted.",
    )
    fake = _FakeModel(_response())
    monkeypatch.setattr(recommendation_agent, "create_nvidia_llm", lambda: fake)

    result = await recommendation_agent.generate_recommendations(state)

    assert result.status == "insufficient_evidence"
    assert not result.recommendations
    assert fake.messages is None


@pytest.mark.asyncio
async def test_unconfirmed_hypothesis_produces_diagnostic_and_conditional_solution(
    monkeypatch,
):
    state = _state()
    state["rca_result"] = RCAResult(
        status="insufficient_evidence",
        incident_id="INC-1",
        incident_summary="Checkout is degraded.",
        hypotheses=[
            RCAHypothesis(
                hypothesis_id="hypothesis:pool",
                description="Database connection pressure may contribute to checkout errors.",
                supporting_evidence_ids=["current-1", "current-2"],
                confidence=0.52,
                status="plausible",
            )
        ],
        overall_confidence=0.4,
        confidence_explanation="Current evidence is incomplete.",
        analysis_summary="No root cause was established.",
    )
    diagnostic = _response("database")["recommendations"][2]
    diagnostic.update(
        {
            "recommendation_id": "rec-diagnostic",
            "title": "Compare current database connection pool signals",
            "description": (
                "Run a read-only query against the cited connection-pool observations. "
                "If the hypothesis is confirmed by new evidence, seek human approval "
                "of a corrective change."
            ),
            "category": "diagnostic",
            "supporting_evidence_ids": ["current-1"],
            "related_finding_ids": [],
            "verification_steps": [
                "Compare the returned connection-pool observations with the cited current evidence."
            ],
        }
    )
    fake = _FakeModel(
        {
            "recommendations": [diagnostic],
            "overall_summary": (
                "Collect current read-only evidence; any solution remains conditional."
            ),
        }
    )
    monkeypatch.setattr(recommendation_agent, "create_nvidia_llm", lambda: fake)

    result = await recommendation_agent.generate_recommendations(state)

    assert result.status == "partial"
    assert result.corrective_action_count == 0
    assert result.preventive_action_count == 0
    assert result.diagnostic_action_count == 1
    assert result.recommendations[0].category == "diagnostic"
    assert result.recommendations[0].requires_human_approval is True
    assert result.recommendations[0].supporting_evidence_ids == ["current-1"]
    assert result.source_rca_finding_ids == []
    assert "only diagnostic recommendations" in fake.messages[0].content


@pytest.mark.asyncio
@pytest.mark.parametrize("with_historical_record", [False, True])
async def test_context_only_hypotheses_get_generic_actions_without_evidence(
    monkeypatch, with_historical_record
):
    state = _state()
    historical = state["aggregated_evidence"][-1]
    state["aggregated_evidence"] = [historical] if with_historical_record else []
    state["rca_result"] = RCAResult(
        status="insufficient_evidence",
        incident_id="INC-1",
        incident_summary="Checkout is degraded.",
        historical_context=(
            [
                {
                    "statement": historical.description,
                    "statement_type": "historical_context",
                    "evidence_ids": [historical.evidence_id],
                }
            ]
            if with_historical_record
            else []
        ),
        hypotheses=[
            RCAHypothesis(
                hypothesis_id="context-only",
                description="A transient service-side behavior may be relevant.",
                confidence=None,
                status="unresolved",
                basis="service_symptom_context",
                diagnostic_rationale="Generic context only; no current signal was observed.",
                missing_evidence=["Current timestamped operational observations."],
                diagnostic_steps=["Collect authorized read-only current telemetry."],
                diagnostic_commands=[],
                conditional_solution="Consider options only if future current evidence supports a cause.",
                risk="No operational change is justified by this context-only possibility.",
                verification_steps=["Verify against new current evidence."],
            )
        ],
        overall_confidence=None,
        confidence_explanation="No confidence is assigned without current evidence.",
        analysis_summary="No root cause was asserted.",
    )
    called = []
    monkeypatch.setattr(
        recommendation_agent,
        "create_nvidia_llm",
        lambda: called.append(True),
    )

    result = await recommendation_agent.generate_recommendations(state)

    assert result.status == "partial"
    assert result.recommendations
    assert all(item.category == "diagnostic" for item in result.recommendations)
    assert all(not item.supporting_evidence_ids for item in result.recommendations)
    assert all(item.confidence is None for item in result.recommendations)
    assert [(item.priority, item.priority_code) for item in result.recommendations] == [
        ("medium", "P2"),
        ("low", "P3"),
    ]
    assert "Historical records are context only" in result.warnings[0]
    assert not called


@pytest.mark.asyncio
async def test_invalid_primary_support_reference_returns_failed_result(monkeypatch):
    state = _state()
    bad_finding = state["rca_result"].primary_finding.model_copy(
        update={"supporting_evidence_ids": ["historical-1"]}
    )
    state["rca_result"] = state["rca_result"].model_copy(
        update={"primary_finding": bad_finding}
    )
    fake = _FakeModel(_response())
    monkeypatch.setattr(recommendation_agent, "create_nvidia_llm", lambda: fake)

    result = await recommendation_agent.generate_recommendations(state)

    assert result.status == "failed"
    assert not result.recommendations
    assert fake.messages is None


@pytest.mark.asyncio
async def test_human_approval_is_required_for_production_configuration_changes(
    monkeypatch,
):
    state = _state(environment="production")
    state["aggregated_evidence"][0].description += " Database configuration is relevant."
    response = _response(
        "database",
        corrective={
            "title": "Change database connection pool configuration in production",
            "description": "Adjust database connection pool configuration after review.",
        },
        diagnostic={
            "title": "Inspect database connection pool configuration",
            "description": "Read the database configuration without changing it.",
        },
    )
    fake = _FakeModel(response)
    monkeypatch.setattr(recommendation_agent, "create_nvidia_llm", lambda: fake)

    result = await recommendation_agent.generate_recommendations(state)

    assert result.status == "completed"
    recommendations = {item.category: item for item in result.recommendations}
    assert recommendations["corrective"].requires_human_approval is True
    assert recommendations["diagnostic"].requires_human_approval is False


@pytest.mark.parametrize(
    ("text", "environment"),
    [
        ("Restart the affected service after review.", "staging"),
        ("Scale down the affected service after review.", "staging"),
        ("Change the database connection pool limit.", "staging"),
        ("Deploy a revised service version.", "staging"),
        ("Modify production configuration after review.", "production"),
    ],
)
def test_disruptive_actions_require_approval_independent_of_priority(
    text, environment
):
    from app.agents.recommendation_agent import _requires_human_approval
    from app.schemas.recommendations import RecommendationDraft

    draft = RecommendationDraft.model_validate(
        _response(
            "database",
            corrective={
                "title": text,
                "description": text,
            },
        )["recommendations"][0]
    )
    state = {"environment": environment}

    assert _requires_human_approval(draft, state) is True


@pytest.mark.asyncio
async def test_no_rca_skips_generation_without_mutating_existing_state(monkeypatch):
    state = _state()
    state.pop("rca_result")
    original_evidence = list(state["aggregated_evidence"])
    fake = _FakeModel(_response())
    monkeypatch.setattr(recommendation_agent, "create_nvidia_llm", lambda: fake)

    result = await recommendation_agent.generate_recommendations(state)

    assert result.status == "skipped"
    assert state["aggregated_evidence"] == original_evidence
    assert fake.messages is None
