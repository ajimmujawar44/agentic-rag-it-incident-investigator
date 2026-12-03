import pytest
from pydantic import ValidationError

from app.schemas import Recommendation
from app.schemas.recommendations import (
    RecommendationDraft,
    RecommendationDraftSet,
    RecommendationResult,
)


def _draft(
    category="corrective",
    *,
    recommendation_id="rec-1",
    evidence_ids=None,
    finding_ids=None,
    **updates,
):
    value = {
        "recommendation_id": recommendation_id,
        "title": f"Review {category} action",
        "description": "Review the supported operational signal.",
        "category": category,
        "priority": "high" if category == "corrective" else "medium",
        "urgency": "within_24_hours",
        "rationale": "The validated RCA finding supports this action.",
        "supporting_evidence_ids": evidence_ids or ["evidence-1"],
        "related_finding_ids": finding_ids or ["finding-1"],
        "affected_services": ["checkout"],
        "expected_impact": "Improve service stability.",
        "implementation_risk": "Review before applying changes.",
        "implementation_effort": "medium",
        "prerequisites": [],
        "verification_steps": ["Compare service behavior with current evidence."],
        "rollback_considerations": [],
        "confidence": 0.8,
        "requires_human_approval": False,
    }
    value.update(updates)
    return value


def _draft_set():
    return {
        "recommendations": [
            _draft("corrective"),
            _draft("preventive", recommendation_id="rec-2"),
            _draft("diagnostic", recommendation_id="rec-3"),
        ],
        "overall_summary": "One action per category.",
    }


def test_draft_set_requires_corrective_preventive_and_diagnostic_actions():
    validated = RecommendationDraftSet.model_validate(_draft_set())
    assert {item.category for item in validated.recommendations} == {
        "corrective",
        "preventive",
        "diagnostic",
    }


@pytest.mark.parametrize(
    "updates",
    [
        {"confidence": -0.01},
        {"confidence": 1.01},
        {"confidence": float("nan")},
        {"verification_steps": []},
        {"verification_steps": [" "]},
    ],
)
def test_draft_rejects_invalid_confidence_and_empty_verification(updates):
    with pytest.raises(ValidationError):
        RecommendationDraft.model_validate(_draft(**updates))


def test_draft_set_rejects_duplicate_recommendation_ids():
    value = _draft_set()
    value["recommendations"][1]["recommendation_id"] = "rec-1"
    with pytest.raises(ValidationError, match="unique"):
        RecommendationDraftSet.model_validate(value)


@pytest.mark.parametrize(
    ("evidence_ids", "finding_ids", "error"),
    [
        (["missing"], ["finding-1"], "evidence IDs"),
        (["evidence-1"], ["missing"], "finding IDs"),
    ],
)
def test_draft_set_validates_evidence_and_finding_references(
    evidence_ids, finding_ids, error
):
    value = _draft_set()
    value["recommendations"][0]["supporting_evidence_ids"] = evidence_ids
    value["recommendations"][0]["related_finding_ids"] = finding_ids
    with pytest.raises(ValidationError, match=error):
        RecommendationDraftSet.model_validate(
            value,
            context={
                "available_evidence_ids": {"evidence-1"},
                "available_finding_ids": {"finding-1"},
            },
        )


def test_result_validates_reference_sets_and_category_counts():
    output = RecommendationResult.model_validate(
        {
            "status": "completed",
            "incident_id": "INC-1",
            "recommendations": [
                Recommendation.model_validate(item) for item in _draft_set()["recommendations"]
            ],
            "corrective_action_count": 1,
            "preventive_action_count": 1,
            "diagnostic_action_count": 1,
            "overall_summary": "Validated recommendation set.",
            "source_rca_finding_ids": ["finding-1"],
        },
        context={
            "available_evidence_ids": {"evidence-1"},
            "available_finding_ids": {"finding-1"},
        },
    )
    assert output.status == "completed"

    with pytest.raises(ValidationError, match="unavailable evidence"):
        RecommendationResult.model_validate(
            {
                "status": "completed",
                "recommendations": [
                    Recommendation.model_validate(
                        _draft(
                            "corrective",
                            evidence_ids=["missing"],
                        )
                    ),
                    Recommendation.model_validate(
                        _draft("preventive", recommendation_id="rec-2")
                    ),
                    Recommendation.model_validate(
                        _draft("diagnostic", recommendation_id="rec-3")
                    ),
                ],
                "corrective_action_count": 1,
                "preventive_action_count": 1,
                "diagnostic_action_count": 1,
                "overall_summary": "Invalid evidence link.",
                "source_rca_finding_ids": ["finding-1"],
            },
            context={
                "available_evidence_ids": {"evidence-1"},
                "available_finding_ids": {"finding-1"},
            },
        )


def test_legacy_recommendation_fields_remain_compatible():
    recommendation = Recommendation(
        recommendation_id="legacy-1",
        action="Review capacity.",
        rationale="Evidence indicates pressure.",
        priority="high",
        expected_outcome="Reduce timeouts.",
    )
    assert recommendation.title == "Review capacity."
    assert recommendation.expected_impact == "Reduce timeouts."
    assert recommendation.verification_steps
