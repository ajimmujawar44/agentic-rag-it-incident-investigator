"""Structured, evidence-referenced supervisor decisions."""

from datetime import datetime, timezone
from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationInfo,
    model_validator,
)

from app.schemas.evidence import EvidenceClassification, EvidenceSourceType
from app.schemas.findings import EvidenceGap

DecisionStatus = Literal[
    "ready_for_rca",
    "needs_more_evidence",
    "conflicting_evidence",
    "no_evidence",
]
EvidenceSufficiency = Literal["sufficient", "partial", "insufficient"]
RecommendedNextStage = Literal[
    "root_cause_analysis",
    "additional_evidence_collection",
    "evidence_conflict_review",
    "manual_review",
]
HistoricalCurrentAlignment = Literal[
    "aligned",
    "disagreement",
    "not_comparable",
    "historical_only",
    "no_historical_evidence",
]
DecisionStatementType = Literal[
    "observed_fact",
    "historical_context",
    "hypothesis",
]
SourceExecutionStatus = Literal[
    "success",
    "partial_success",
    "failed",
    "no_evidence",
    "not_run",
]
EvidenceQuality = Literal["high", "limited", "unavailable"]


class SourceAssessment(BaseModel):
    """Observed coverage and quality of one known evidence source."""

    model_config = ConfigDict(extra="forbid")

    source_type: EvidenceSourceType
    evidence_count: int = Field(ge=0)
    evidence_classifications: list[EvidenceClassification] = Field(
        default_factory=list
    )
    execution_status: SourceExecutionStatus
    quality: EvidenceQuality
    assessment: str = Field(min_length=1)

    @model_validator(mode="after")
    def validate_classification_count(self) -> "SourceAssessment":
        if self.evidence_count == 0 and self.evidence_classifications:
            raise ValueError(
                "A source with zero evidence cannot have evidence classifications."
            )
        return self


class EvidenceConflict(BaseModel):
    """A material contradiction among cited current evidence records."""

    model_config = ConfigDict(extra="forbid")

    conflict_id: str = Field(min_length=1)
    description: str = Field(min_length=1)
    evidence_ids: list[str] = Field(min_length=2)
    evidence_classification: Literal["current"] = "current"

    @model_validator(mode="after")
    def require_distinct_evidence(self) -> "EvidenceConflict":
        if len(set(self.evidence_ids)) < 2:
            raise ValueError("A conflict must cite at least two distinct evidence IDs.")
        return self


class DecisionStatement(BaseModel):
    """A statement explicitly classified as fact, history, or hypothesis."""

    model_config = ConfigDict(extra="forbid")

    statement: str = Field(min_length=1)
    statement_type: DecisionStatementType
    evidence_ids: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def require_citations_for_facts(self) -> "DecisionStatement":
        if self.statement_type != "hypothesis" and not self.evidence_ids:
            raise ValueError("Observed facts and historical context require evidence IDs.")
        return self


class InvestigationDecision(BaseModel):
    """Supervisor decision; it assesses readiness but does not infer a root cause."""

    model_config = ConfigDict(extra="forbid")

    incident_id: str | None = None
    decision_status: DecisionStatus
    evidence_sufficiency: EvidenceSufficiency
    evidence_summary: str = Field(min_length=1)
    source_assessments: list[SourceAssessment]
    evidence_gaps: list[EvidenceGap] = Field(default_factory=list)
    conflicts: list[EvidenceConflict] = Field(default_factory=list)
    supporting_evidence_ids: list[str] = Field(default_factory=list)
    observed_facts: list[DecisionStatement] = Field(default_factory=list)
    historical_context: list[DecisionStatement] = Field(default_factory=list)
    hypotheses: list[DecisionStatement] = Field(default_factory=list)
    historical_current_alignment: HistoricalCurrentAlignment
    confidence: float = Field(ge=0, le=1, allow_inf_nan=False)
    decision_rationale: str = Field(min_length=1)
    recommended_next_stage: RecommendedNextStage
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )

    @model_validator(mode="after")
    def validate_decision_path(self) -> "InvestigationDecision":
        expected = {
            "ready_for_rca": ("sufficient", "root_cause_analysis"),
            "conflicting_evidence": ("partial", "evidence_conflict_review"),
            "no_evidence": ("insufficient", "manual_review"),
        }
        requirement = expected.get(self.decision_status)
        if requirement and (
            self.evidence_sufficiency,
            self.recommended_next_stage,
        ) != requirement:
            raise ValueError(
                f"{self.decision_status} requires sufficiency and next stage "
                f"{requirement!r}."
            )
        if self.decision_status == "needs_more_evidence" and (
            self.recommended_next_stage == "root_cause_analysis"
            or self.evidence_sufficiency == "sufficient"
        ):
            raise ValueError(
                "needs_more_evidence must not claim sufficiency or recommend RCA."
            )
        if self.decision_status == "conflicting_evidence" and not self.conflicts:
            raise ValueError("conflicting_evidence requires at least one conflict.")
        return self

    @model_validator(mode="after")
    def validate_evidence_references(self, info: ValidationInfo) -> "InvestigationDecision":
        available_ids = (info.context or {}).get("available_evidence_ids")
        if available_ids is None:
            return self

        available = set(available_ids)
        referenced = set(self.supporting_evidence_ids)
        for conflict in self.conflicts:
            referenced.update(conflict.evidence_ids)
        for statement in (
            *self.observed_facts,
            *self.historical_context,
            *self.hypotheses,
        ):
            referenced.update(statement.evidence_ids)
        unknown = referenced - available
        if unknown:
            raise ValueError(
                "Decision references evidence IDs not present in the investigation: "
                + ", ".join(sorted(unknown))
            )
        return self
