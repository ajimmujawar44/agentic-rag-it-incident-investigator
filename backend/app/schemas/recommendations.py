"""Structured recommendations generated from validated RCA findings."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationInfo,
    field_validator,
    model_validator,
)

RecommendationCategory = Literal["corrective", "preventive", "diagnostic"]
RecommendationPriority = Literal["critical", "high", "medium", "low"]
RecommendationUrgency = Literal[
    "immediate",
    "within_24_hours",
    "planned",
    "informational",
]
RecommendationStatus = Literal[
    "completed",
    "partial",
    "skipped",
    "insufficient_evidence",
    "failed",
]


class RecommendationDraft(BaseModel):
    """Strict structured-output contract returned by the recommendation model."""

    model_config = ConfigDict(extra="forbid")

    recommendation_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    description: str = Field(min_length=1)
    category: RecommendationCategory
    priority: RecommendationPriority
    urgency: RecommendationUrgency
    rationale: str = Field(min_length=1)
    supporting_evidence_ids: list[str] = Field(min_length=1)
    related_finding_ids: list[str] = Field(default_factory=list)
    affected_services: list[str] = Field(default_factory=list)
    expected_impact: str = Field(min_length=1)
    implementation_risk: str = Field(min_length=1)
    implementation_effort: str = Field(min_length=1)
    prerequisites: list[str] = Field(default_factory=list)
    verification_steps: list[str] = Field(min_length=1)
    rollback_considerations: list[str] = Field(default_factory=list)
    confidence: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    requires_human_approval: bool = False

    @field_validator(
        "recommendation_id",
        "title",
        "description",
        "rationale",
        "expected_impact",
        "implementation_risk",
        "implementation_effort",
    )
    @classmethod
    def reject_blank_text(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Text fields cannot be blank.")
        return value

    @field_validator(
        "supporting_evidence_ids",
        "related_finding_ids",
        "verification_steps",
        "prerequisites",
        "rollback_considerations",
        "affected_services",
    )
    @classmethod
    def reject_blank_list_items(cls, values: list[str]) -> list[str]:
        if any(not value.strip() for value in values):
            raise ValueError("List items cannot be blank.")
        return values


class RecommendationDraftSet(BaseModel):
    """Structured model output before deterministic evidence validation."""

    model_config = ConfigDict(extra="forbid")

    recommendations: list[RecommendationDraft] = Field(min_length=1)
    overall_summary: str = Field(min_length=1)

    @field_validator("overall_summary")
    @classmethod
    def reject_blank_summary(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("overall_summary cannot be blank.")
        return value

    @model_validator(mode="after")
    def validate_ids(self) -> "RecommendationDraftSet":
        ids = [item.recommendation_id for item in self.recommendations]
        if len(ids) != len(set(ids)):
            raise ValueError("Recommendation IDs must be unique.")
        return self

    @model_validator(mode="after")
    def validate_references(self, info: ValidationInfo) -> "RecommendationDraftSet":
        context = info.context or {}
        available_evidence = context.get("available_evidence_ids")
        available_findings = context.get("available_finding_ids")
        if available_evidence is None or available_findings is None:
            return self

        evidence_ids = set(available_evidence)
        finding_ids = set(available_findings)
        for item in self.recommendations:
            unknown_evidence = set(item.supporting_evidence_ids) - evidence_ids
            if unknown_evidence:
                raise ValueError(
                    "Recommendation references unavailable evidence IDs: "
                    + ", ".join(sorted(unknown_evidence))
                )
            unknown_findings = set(item.related_finding_ids) - finding_ids
            if unknown_findings:
                raise ValueError(
                    "Recommendation references unavailable finding IDs: "
                    + ", ".join(sorted(unknown_findings))
                )
        return self


class Recommendation(BaseModel):
    """Advisory action for operators; this model never performs remediation."""

    model_config = ConfigDict(extra="forbid")

    recommendation_id: str = Field(min_length=1)
    title: str | None = None
    description: str | None = None
    category: RecommendationCategory = "corrective"
    priority: RecommendationPriority = "medium"
    priority_code: Literal["P0", "P1", "P2", "P3"] | None = None
    urgency: RecommendationUrgency = "within_24_hours"
    rationale: str | None = None
    supporting_evidence_ids: list[str] = Field(default_factory=list)
    related_finding_ids: list[str] = Field(default_factory=list)
    affected_services: list[str] = Field(default_factory=list)
    expected_impact: str | None = None
    implementation_risk: str | None = None
    implementation_effort: str | None = None
    prerequisites: list[str] = Field(default_factory=list)
    verification_steps: list[str] = Field(default_factory=list)
    rollback_considerations: list[str] = Field(default_factory=list)
    confidence: float | None = Field(default=0.5, ge=0.0, le=1.0, allow_inf_nan=False)
    requires_human_approval: bool = False

    # Compatibility fields used by the original report schema and callers.
    action: str | None = None
    expected_outcome: str | None = None
    risk_or_caution: str | None = None

    @model_validator(mode="before")
    @classmethod
    def normalize_legacy_fields(cls, value: object) -> object:
        if not isinstance(value, dict):
            return value
        normalized = dict(value)
        legacy = any(
            normalized.get(field)
            for field in ("action", "expected_outcome", "risk_or_caution")
        )
        if legacy:
            normalized.setdefault("title", normalized.get("action") or "Review recommendation")
            normalized.setdefault(
                "description", normalized.get("rationale") or normalized["title"]
            )
            normalized.setdefault(
                "expected_impact",
                normalized.get("expected_outcome") or "Improve operational stability.",
            )
            normalized.setdefault(
                "implementation_risk",
                normalized.get("risk_or_caution")
                or "Validate before applying in production.",
            )
            normalized.setdefault("implementation_effort", "medium")
            normalized.setdefault("verification_steps", ["Verify the expected outcome."])
        return normalized

    @model_validator(mode="after")
    def validate_content(self) -> "Recommendation":
        priority_codes = {
            "critical": "P0",
            "high": "P1",
            "medium": "P2",
            "low": "P3",
        }
        expected_priority_code = priority_codes[self.priority]
        self.priority_code = expected_priority_code
        if not self.title:
            self.title = self.action or "Review recommendation"
        if not self.description:
            self.description = self.rationale or self.title
        if not self.rationale:
            self.rationale = self.description or self.title
        if not self.expected_impact:
            self.expected_impact = self.expected_outcome or "Improve operational stability."
        if not self.implementation_risk:
            self.implementation_risk = (
                self.risk_or_caution or "Validate before applying in production."
            )
        if not self.implementation_effort:
            self.implementation_effort = "medium"
        if not self.verification_steps:
            self.verification_steps = ["Verify the expected outcome."]
        return self


class RecommendationResult(BaseModel):
    """Typed recommendations and safe failure details for one incident."""

    model_config = ConfigDict(extra="forbid")

    status: RecommendationStatus
    incident_id: str | None = None
    recommendations: list[Recommendation] = Field(default_factory=list)
    corrective_action_count: int = Field(ge=0)
    preventive_action_count: int = Field(ge=0)
    diagnostic_action_count: int = Field(ge=0)
    overall_summary: str = Field(min_length=1)
    source_rca_finding_ids: list[str] = Field(default_factory=list)
    evidence_gaps: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    generated_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )

    @model_validator(mode="after")
    def validate_result(self, info: ValidationInfo) -> "RecommendationResult":
        actual = {
            "corrective": sum(
                item.category == "corrective" for item in self.recommendations
            ),
            "preventive": sum(
                item.category == "preventive" for item in self.recommendations
            ),
            "diagnostic": sum(
                item.category == "diagnostic" for item in self.recommendations
            ),
        }
        expected = {
            "corrective": self.corrective_action_count,
            "preventive": self.preventive_action_count,
            "diagnostic": self.diagnostic_action_count,
        }
        if actual != expected:
            raise ValueError(
                "Recommendation counts must match recommendation categories."
            )
        recommendation_ids = [
            item.recommendation_id for item in self.recommendations
        ]
        if len(recommendation_ids) != len(set(recommendation_ids)):
            raise ValueError("Recommendation IDs must be unique.")
        if self.status == "completed" and any(
            expected[category] == 0
            for category in ("corrective", "preventive", "diagnostic")
        ):
            raise ValueError("Completed results must include each recommendation category.")

        context = info.context or {}
        available_evidence = context.get("available_evidence_ids")
        available_findings = context.get("available_finding_ids")
        if available_evidence is not None:
            available = set(available_evidence)
            for item in self.recommendations:
                unknown = set(item.supporting_evidence_ids) - available
                if unknown:
                    raise ValueError(
                        "Recommendation references unavailable evidence IDs: "
                        + ", ".join(sorted(unknown))
                    )
        if available_findings is not None:
            available = set(available_findings)
            if set(self.source_rca_finding_ids) - available:
                raise ValueError("Result references unavailable RCA finding IDs.")
            for item in self.recommendations:
                if set(item.related_finding_ids) - available:
                    raise ValueError(
                        "Recommendation references unavailable RCA finding IDs."
                    )
        return self
