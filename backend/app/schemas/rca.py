"""Structured, evidence-referenced root-cause analysis results."""

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, model_validator

from app.schemas.evidence import EvidenceClassification, EvidenceSourceType
from app.schemas.findings import EvidenceGap
from app.schemas.supervisor import DecisionStatement, EvidenceConflict

RCAStatus = Literal["completed", "insufficient_evidence", "failed", "skipped"]
RCATimelineEventType = Literal[
    "error", "alert", "metric", "degradation", "recovery", "observation"
]
RCAHypothesisStatus = Literal["plausible", "unresolved", "unsupported", "ruled_out"]
RCAHypothesisBasis = Literal["evidence", "service_symptom_context"]
RCARootCauseStatus = Literal["confirmed", "probable", "unconfirmed"]


class RCACausalFactor(BaseModel):
    """A contributing factor with direct evidence references."""

    model_config = ConfigDict(extra="forbid")

    factor: str = Field(min_length=1)
    evidence_ids: list[str] = Field(min_length=1)


class RCAFinding(BaseModel):
    """A probable cause and its evidence-backed reasoning."""

    model_config = ConfigDict(extra="forbid")

    finding_id: str = Field(min_length=1)
    summary: str = Field(min_length=1)
    root_cause: str = Field(min_length=1)
    affected_services: list[str] = Field(default_factory=list)
    contributing_factors: list[RCACausalFactor] = Field(default_factory=list)
    supporting_evidence_ids: list[str] = Field(min_length=1)
    contradicting_evidence_ids: list[str] = Field(default_factory=list)
    confidence: float = Field(ge=0, le=1, allow_inf_nan=False)
    confidence_explanation: str = Field(min_length=1)
    causal_reasoning: str = Field(min_length=1)


class RCATimelineEvent(BaseModel):
    """A source-attributed timeline observation; timestamps may be unavailable."""

    model_config = ConfigDict(extra="forbid")

    event_id: str = Field(min_length=1)
    timestamp: datetime | None = None
    time_range_start: datetime | None = None
    time_range_end: datetime | None = None
    service: str | None = None
    source: EvidenceSourceType
    evidence_classification: EvidenceClassification
    description: str = Field(min_length=1)
    evidence_ids: list[str] = Field(min_length=1)
    event_type: RCATimelineEventType = "observation"

    @model_validator(mode="after")
    def validate_time_range(self) -> "RCATimelineEvent":
        if self.time_range_start is None or self.time_range_end is None:
            return self
        start_is_aware = self.time_range_start.utcoffset() is not None
        end_is_aware = self.time_range_end.utcoffset() is not None
        if start_is_aware != end_is_aware:
            raise ValueError(
                "Timeline range boundaries must both be timezone-aware or naive."
            )
        if self.time_range_start > self.time_range_end:
            raise ValueError("Timeline range start must not follow its end.")
        return self


class RCAHypothesis(BaseModel):
    """An alternative explanation that remains explicitly unverified."""

    model_config = ConfigDict(extra="forbid")

    hypothesis_id: str = Field(min_length=1)
    description: str = Field(min_length=1)
    supporting_evidence_ids: list[str] = Field(default_factory=list)
    contradicting_evidence_ids: list[str] = Field(default_factory=list)
    confidence: float | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)
    diagnostic_priority: int | None = Field(default=None, ge=1)
    status: RCAHypothesisStatus
    basis: RCAHypothesisBasis = "evidence"
    diagnostic_rationale: str | None = None
    missing_evidence: list[str] = Field(default_factory=list)
    diagnostic_steps: list[str] = Field(default_factory=list)
    diagnostic_commands: list[str] = Field(default_factory=list)
    conditional_solution: str | None = None
    risk: str | None = None
    verification_steps: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def require_evidence_reference(self) -> "RCAHypothesis":
        has_evidence = bool(
            self.supporting_evidence_ids or self.contradicting_evidence_ids
        )
        if self.basis == "evidence" and (
            not has_evidence or self.confidence is None
        ):
            raise ValueError(
                "Evidence-based hypotheses require evidence references and confidence."
            )
        if self.basis == "service_symptom_context" and (
            has_evidence or self.confidence is not None
        ):
            raise ValueError(
                "Context-only hypotheses cannot claim evidence support or confidence."
            )
        return self


class RCAResult(BaseModel):
    """Typed RCA output with context-aware evidence reference validation."""

    model_config = ConfigDict(extra="forbid")

    status: RCAStatus
    incident_id: str | None = None
    incident_summary: str = Field(min_length=1)
    primary_finding: RCAFinding | None = None
    root_cause_status: RCARootCauseStatus = "unconfirmed"
    alternative_hypotheses: list[RCAHypothesis] = Field(default_factory=list)
    timeline: list[RCATimelineEvent] = Field(default_factory=list)
    verified_facts: list[DecisionStatement] = Field(default_factory=list)
    historical_context: list[DecisionStatement] = Field(default_factory=list)
    hypotheses: list[RCAHypothesis] = Field(default_factory=list)
    evidence_gaps: list[EvidenceGap] = Field(default_factory=list)
    unresolved_conflicts: list[EvidenceConflict] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    overall_confidence: float | None = Field(
        default=None, ge=0, le=1, allow_inf_nan=False
    )
    confidence_explanation: str = Field(min_length=1)
    analysis_summary: str = Field(min_length=1)
    generated_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )

    @model_validator(mode="after")
    def validate_status_and_classification(self) -> "RCAResult":
        if self.status == "completed" and self.primary_finding is None:
            raise ValueError("A completed RCA requires a primary finding.")
        if self.status != "completed" and self.primary_finding is not None:
            raise ValueError("Only a completed RCA may include a primary finding.")
        if self.primary_finding is None and self.root_cause_status != "unconfirmed":
            raise ValueError("A root-cause status requires a primary finding.")
        if self.primary_finding is not None and self.root_cause_status == "unconfirmed":
            self.root_cause_status = "probable"
        if any(fact.statement_type != "observed_fact" for fact in self.verified_facts):
            raise ValueError("verified_facts may contain only observed facts.")
        if any(
            item.statement_type != "historical_context"
            for item in self.historical_context
        ):
            raise ValueError("historical_context must contain historical statements.")
        return self

    @model_validator(mode="after")
    def validate_evidence_references(self, info: ValidationInfo) -> "RCAResult":
        available = (info.context or {}).get("evidence_by_id")
        if available is None:
            return self

        evidence_by_id = dict(available)
        referenced: set[str] = set()
        if self.primary_finding is not None:
            finding = self.primary_finding
            supporting = set(finding.supporting_evidence_ids)
            current_support = []
            for evidence_id in supporting:
                item = evidence_by_id.get(evidence_id)
                if item is None:
                    continue
                if item.evidence_classification != "current":
                    raise ValueError(
                        "A primary root cause must be supported by current evidence."
                    )
                current_support.append(item)
            if self.root_cause_status == "confirmed":
                source_types = {item.source_type for item in current_support}
                current_contradictions = [
                    evidence_id
                    for evidence_id in finding.contradicting_evidence_ids
                    if evidence_id in evidence_by_id
                    and evidence_by_id[evidence_id].evidence_classification == "current"
                ]
                if (
                    len(supporting) < 2
                    or len(source_types) < 2
                    or current_contradictions
                    or self.unresolved_conflicts
                ):
                    raise ValueError(
                        "A confirmed root cause requires corroborating current "
                        "evidence from at least two source types and no unresolved "
                        "current contradiction."
                    )
            referenced.update(supporting)
            referenced.update(finding.contradicting_evidence_ids)
            for factor in finding.contributing_factors:
                for evidence_id in factor.evidence_ids:
                    item = evidence_by_id.get(evidence_id)
                    if (
                        item is not None
                        and item.evidence_classification != "current"
                    ):
                        raise ValueError(
                            "A contributing factor must cite current evidence."
                        )
                referenced.update(factor.evidence_ids)

        for hypothesis in (*self.alternative_hypotheses, *self.hypotheses):
            hypothesis_evidence_ids = (
                *hypothesis.supporting_evidence_ids,
                *hypothesis.contradicting_evidence_ids,
            )
            if hypothesis.basis == "evidence":
                current_support = [
                    evidence_id
                    for evidence_id in hypothesis.supporting_evidence_ids
                    if evidence_id in evidence_by_id
                    and evidence_by_id[evidence_id].evidence_classification == "current"
                ]
                historical_citations = [
                    evidence_id
                    for evidence_id in hypothesis_evidence_ids
                    if evidence_id in evidence_by_id
                    and evidence_by_id[evidence_id].evidence_classification == "historical"
                ]
                if not current_support or historical_citations:
                    raise ValueError(
                        "Evidence-based hypotheses must rely only on current "
                        "operational evidence; historical records are context only."
                    )
            referenced.update(hypothesis.supporting_evidence_ids)
            referenced.update(hypothesis.contradicting_evidence_ids)

        for event in self.timeline:
            for evidence_id in event.evidence_ids:
                item = evidence_by_id.get(evidence_id)
                if item is not None and item.source_type != event.source:
                    raise ValueError(
                        "Timeline source must match its referenced evidence."
                    )
                if (
                    item is not None
                    and item.evidence_classification != event.evidence_classification
                ):
                    raise ValueError(
                        "Timeline classification must match its referenced evidence."
                    )
                if (
                    item is not None
                    and event.service is not None
                    and item.service != event.service
                ):
                    raise ValueError(
                        "Timeline service must match its referenced evidence."
                    )
                if item is not None and (
                    event.timestamp != item.observed_at
                    or event.time_range_start != item.time_range_start
                    or event.time_range_end != item.time_range_end
                ):
                    raise ValueError(
                        "Timeline timestamps must match the referenced evidence."
                    )
            referenced.update(event.evidence_ids)

        for statement in (*self.verified_facts, *self.historical_context):
            for evidence_id in statement.evidence_ids:
                item = evidence_by_id.get(evidence_id)
                expected = (
                    "current"
                    if statement.statement_type == "observed_fact"
                    else "historical"
                )
                if item is not None and item.evidence_classification != expected:
                    raise ValueError(
                        f"{statement.statement_type} references evidence that is "
                        f"not classified as {expected}."
                    )
            referenced.update(statement.evidence_ids)

        for conflict in self.unresolved_conflicts:
            referenced.update(conflict.evidence_ids)

        unknown = referenced - set(evidence_by_id)
        if unknown:
            raise ValueError(
                "RCA references evidence IDs not present in the investigation: "
                + ", ".join(sorted(unknown))
            )
        return self


class RCAAnalysisDraft(BaseModel):
    """Model-produced analysis before deterministic timeline and fact assembly."""

    model_config = ConfigDict(extra="forbid")

    primary_finding: RCAFinding | None = None
    alternative_hypotheses: list[RCAHypothesis] = Field(default_factory=list)
    hypotheses: list[RCAHypothesis] = Field(default_factory=list)
    evidence_gaps: list[EvidenceGap] = Field(default_factory=list)
    overall_confidence: float = Field(ge=0, le=1, allow_inf_nan=False)
    confidence_explanation: str = Field(min_length=1)

    @model_validator(mode="after")
    def validate_evidence_references(self, info: ValidationInfo) -> "RCAAnalysisDraft":
        available = (info.context or {}).get("evidence_by_id")
        if available is None:
            return self
        evidence_by_id = dict(available)
        referenced: set[str] = set()
        if self.primary_finding is not None:
            finding = self.primary_finding
            referenced.update(finding.supporting_evidence_ids)
            referenced.update(finding.contradicting_evidence_ids)
            for factor in finding.contributing_factors:
                referenced.update(factor.evidence_ids)
                for evidence_id in factor.evidence_ids:
                    item = evidence_by_id.get(evidence_id)
                    if (
                        item is not None
                        and item.evidence_classification != "current"
                    ):
                        raise ValueError(
                            "A contributing factor must cite current evidence."
                        )
            for evidence_id in finding.supporting_evidence_ids:
                item = evidence_by_id.get(evidence_id)
                if item is not None and item.evidence_classification != "current":
                    raise ValueError(
                        "A primary root cause must be supported by current evidence."
                    )
            allowed_services = {
                service
                for item in evidence_by_id.values()
                if item.evidence_classification == "current"
                for service in (item.service,)
                if service
            }
            incident_service = (info.context or {}).get("incident_service")
            if isinstance(incident_service, str) and incident_service:
                allowed_services.add(incident_service)
            unknown_services = set(finding.affected_services) - allowed_services
            if unknown_services:
                raise ValueError(
                    "RCA finding references services not present in the incident "
                    "or current evidence: " + ", ".join(sorted(unknown_services))
                )
        for hypothesis in (*self.alternative_hypotheses, *self.hypotheses):
            hypothesis_evidence_ids = (
                *hypothesis.supporting_evidence_ids,
                *hypothesis.contradicting_evidence_ids,
            )
            if hypothesis.basis == "evidence":
                current_support = [
                    evidence_id
                    for evidence_id in hypothesis.supporting_evidence_ids
                    if evidence_id in evidence_by_id
                    and evidence_by_id[evidence_id].evidence_classification == "current"
                ]
                historical_citations = [
                    evidence_id
                    for evidence_id in hypothesis_evidence_ids
                    if evidence_id in evidence_by_id
                    and evidence_by_id[evidence_id].evidence_classification == "historical"
                ]
                if not current_support or historical_citations:
                    raise ValueError(
                        "Evidence-based hypotheses must rely only on current "
                        "operational evidence; historical records are context only."
                    )
            referenced.update(hypothesis.supporting_evidence_ids)
            referenced.update(hypothesis.contradicting_evidence_ids)

        unknown = referenced - set(evidence_by_id)
        if unknown:
            raise ValueError(
                "RCA references evidence IDs not present in the investigation: "
                + ", ".join(sorted(unknown))
            )
        return self
