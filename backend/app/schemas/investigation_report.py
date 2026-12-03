"""Validated structured incident investigation reports."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationInfo,
    model_validator,
)

from app.schemas.evidence import Evidence, EvidenceClassification, EvidenceSourceType
from app.schemas.findings import (
    AgentObservation,
    EvidenceGap,
    Recommendation,
    RootCauseFinding,
)
from app.schemas.rca import RCAResult
from app.schemas.recommendations import RecommendationResult
from app.schemas.supervisor import InvestigationDecision

InvestigationStatus = Literal[
    "pending", "running", "completed", "partial", "failed", "insufficient_evidence"
]
ReportStatus = Literal["completed", "partial", "insufficient_evidence", "failed"]


class ReportExecutiveSummary(BaseModel):
    """Concise stakeholder-facing incident summary with explicit uncertainty."""

    model_config = ConfigDict(extra="forbid")

    incident_id: str | None = None
    title: str = Field(min_length=1)
    severity: str | None = None
    affected_services: list[str] = Field(default_factory=list)
    incident_status: str = Field(min_length=1)
    description: str = Field(min_length=1)
    investigation_outcome: str = Field(min_length=1)
    root_cause_summary: str | None = None
    business_impact: str | None = None
    key_recommendation_ids: list[str] = Field(default_factory=list)
    supporting_evidence_ids: list[str] = Field(default_factory=list)


class ReportIncidentOverview(BaseModel):
    """Incident request details and investigation scope."""

    model_config = ConfigDict(extra="forbid")

    incident_id: str | None = None
    title: str = Field(min_length=1)
    description: str = Field(min_length=1)
    reported_symptoms: list[str] = Field(default_factory=list)
    affected_services: list[str] = Field(default_factory=list)
    severity: str | None = None
    environment: str | None = None
    start_time: datetime | None = None
    end_time: datetime | None = None
    investigation_scope: str = Field(min_length=1)
    investigation_status: str = Field(min_length=1)
    generated_at: datetime


class ReportTimelineEvent(BaseModel):
    """Evidence-backed timeline event; timestamps are never synthesized."""

    model_config = ConfigDict(extra="forbid")

    event_id: str = Field(min_length=1)
    timestamp: datetime | None = None
    description: str = Field(min_length=1)
    affected_service: str | None = None
    source: EvidenceSourceType
    evidence_classification: EvidenceClassification
    evidence_ids: list[str] = Field(min_length=1)
    finding_ids: list[str] = Field(default_factory=list)


class ReportEvidenceGroup(BaseModel):
    """Evidence records grouped by their original source and classification."""

    model_config = ConfigDict(extra="forbid")

    source_type: EvidenceSourceType
    evidence_classification: EvidenceClassification
    affected_services: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(min_length=1)
    observations: list[AgentObservation] = Field(default_factory=list)

    @model_validator(mode="after")
    def enforce_source_classification(self) -> "ReportEvidenceGroup":
        expected = "historical" if self.source_type == "historical_rag" else "current"
        if self.evidence_classification != expected:
            raise ValueError("Evidence group classification conflicts with its source.")
        return self


class ReportEvidenceStatement(BaseModel):
    """A fact, hypothesis, or contradiction linked to existing records."""

    model_config = ConfigDict(extra="forbid")

    statement: str = Field(min_length=1)
    statement_type: Literal[
        "observed_fact",
        "historical_context",
        "hypothesis",
        "contradiction",
    ]
    evidence_ids: list[str] = Field(default_factory=list)
    finding_ids: list[str] = Field(default_factory=list)


class ReportEvidenceAnalysis(BaseModel):
    """Source groups plus explicitly classified facts, hypotheses and gaps."""

    model_config = ConfigDict(extra="forbid")

    groups: list[ReportEvidenceGroup] = Field(default_factory=list)
    confirmed_facts: list[ReportEvidenceStatement] = Field(default_factory=list)
    hypotheses: list[ReportEvidenceStatement] = Field(default_factory=list)
    contradictory_evidence: list[ReportEvidenceStatement] = Field(default_factory=list)
    missing_information: list[EvidenceGap] = Field(default_factory=list)


class ReportConclusion(BaseModel):
    """Investigation outcome and remaining uncertainty."""

    model_config = ConfigDict(extra="forbid")

    outcome: str = Field(min_length=1)
    root_cause_established: bool
    most_important_findings: list[str] = Field(default_factory=list)
    recommended_next_steps: list[str] = Field(default_factory=list)
    remaining_uncertainty: list[str] = Field(default_factory=list)


class ReportEvidenceReference(BaseModel):
    """An exact evidence record with links to real findings and recommendations."""

    model_config = ConfigDict(extra="forbid")

    evidence_id: str = Field(min_length=1)
    source_type: EvidenceSourceType
    source_classification: EvidenceClassification
    source_name: str = Field(min_length=1)
    description: str = Field(min_length=1)
    observed_at: datetime | None = None
    time_range_start: datetime | None = None
    time_range_end: datetime | None = None
    affected_service: str | None = None
    associated_finding_ids: list[str] = Field(default_factory=list)
    associated_recommendation_ids: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_classification(self) -> "ReportEvidenceReference":
        expected = (
            "historical" if self.source_type == "historical_rag" else "current"
        )
        if self.source_classification != expected:
            raise ValueError("Evidence reference classification conflicts with source.")
        return self


class ReportInvestigationMetadata(BaseModel):
    """Machine-readable provenance and process status."""

    model_config = ConfigDict(extra="forbid")

    investigation_status: str
    supervisor_status: str | None = None
    rca_status: str | None = None
    recommendation_status: str | None = None
    evidence_count: int = Field(ge=0)
    observation_count: int = Field(ge=0)
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class ReportNarrativeDraft(BaseModel):
    """Constrained LLM output; factual sections are assembled deterministically."""

    model_config = ConfigDict(extra="forbid")

    executive_summary: str = Field(min_length=1)
    conclusion: str = Field(min_length=1)
    supporting_evidence_ids: list[str] = Field(min_length=1)

    @model_validator(mode="after")
    def reject_blank_narrative(self) -> "ReportNarrativeDraft":
        if not self.executive_summary.strip() or not self.conclusion.strip():
            raise ValueError("Narrative sections must not be blank.")
        return self

    @model_validator(mode="after")
    def validate_evidence(self, info: ValidationInfo) -> "ReportNarrativeDraft":
        available = (info.context or {}).get("available_evidence_ids")
        if available is not None and not set(self.supporting_evidence_ids) <= set(
            available
        ):
            raise ValueError("Narrative references unavailable evidence IDs.")
        return self


class InvestigationReport(BaseModel):
    """Comprehensive report preserving validated investigation outputs."""

    model_config = ConfigDict(extra="forbid")

    report_id: str | None = None
    incident_id: str | None = None
    title: str | None = None
    generated_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )
    report_status: ReportStatus = "partial"
    executive_summary: ReportExecutiveSummary | None = None
    incident_overview: ReportIncidentOverview | None = None
    timeline: list[ReportTimelineEvent] = Field(default_factory=list)
    evidence_analysis: ReportEvidenceAnalysis | None = None
    supervisor_decision: InvestigationDecision | None = None
    root_cause_analysis: RCAResult | None = None
    unresolved_issues: list[str] = Field(default_factory=list)
    conclusion: ReportConclusion | None = None
    evidence_references: list[ReportEvidenceReference] = Field(default_factory=list)
    investigation_metadata: ReportInvestigationMetadata | None = None
    missing_sections: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)

    # Legacy report fields retained for callers and serialized reports.
    incident_summary: str = Field(min_length=1)
    affected_service: str | None = None
    investigation_status: InvestigationStatus
    observations: list[AgentObservation] = Field(default_factory=list)
    historical_findings: list[AgentObservation] = Field(default_factory=list)
    current_findings: list[AgentObservation] = Field(default_factory=list)
    root_cause: RootCauseFinding | None = None
    recommendations: list[Recommendation] = Field(default_factory=list)
    evidence_gaps: list[EvidenceGap] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_finding_classifications(self) -> "InvestigationReport":
        if any(
            finding.evidence_classification != "historical"
            for finding in self.historical_findings
        ):
            raise ValueError("historical_findings must contain historical observations.")
        if any(
            finding.evidence_classification != "current"
            for finding in self.current_findings
        ):
            raise ValueError("current_findings must contain current observations.")
        if self.report_status == "completed" and self.missing_sections:
            raise ValueError("A completed report cannot list missing sections.")
        if self.report_status == "insufficient_evidence" and (
            self.root_cause_analysis is not None
            and self.root_cause_analysis.status == "completed"
        ):
            raise ValueError(
                "An insufficient-evidence report cannot contain a completed RCA."
            )
        return self

    @model_validator(mode="after")
    def validate_report_references(self, info: ValidationInfo) -> "InvestigationReport":
        context = info.context or {}
        available_evidence = context.get("available_evidence")
        available_findings = context.get("available_finding_ids")
        available_recommendations = context.get("available_recommendation_ids")
        if available_evidence is None:
            return self

        evidence_by_id: dict[str, Evidence] = dict(available_evidence)
        evidence_ids = set(evidence_by_id)
        finding_ids = set(available_findings or [])
        recommendation_ids = set(available_recommendations or [])
        reference_ids = [
            reference.evidence_id for reference in self.evidence_references
        ]
        if len(reference_ids) != len(set(reference_ids)):
            raise ValueError("Evidence references must be unique.")
        event_ids = [event.event_id for event in self.timeline]
        if len(event_ids) != len(set(event_ids)):
            raise ValueError("Timeline event IDs must be unique.")

        def validate_evidence_ids(ids: list[str], location: str) -> None:
            unknown = set(ids) - evidence_ids
            if unknown:
                raise ValueError(
                    f"{location} references unavailable evidence IDs: "
                    + ", ".join(sorted(unknown))
                )

        def validate_finding_ids(ids: list[str], location: str) -> None:
            unknown = set(ids) - finding_ids
            if unknown:
                raise ValueError(
                    f"{location} references unavailable finding IDs: "
                    + ", ".join(sorted(unknown))
                )

        for observation in self.observations:
            validate_evidence_ids(observation.evidence_ids, "Observation")
            for evidence_id in observation.evidence_ids:
                if (
                    evidence_by_id[evidence_id].evidence_classification
                    != observation.evidence_classification
                ):
                    raise ValueError(
                        "Observation classification conflicts with cited evidence."
                    )

        for event in self.timeline:
            validate_evidence_ids(event.evidence_ids, "Timeline event")
            validate_finding_ids(event.finding_ids, "Timeline event")
            for evidence_id in event.evidence_ids:
                evidence = evidence_by_id[evidence_id]
                if (
                    evidence.source_type != event.source
                    or evidence.evidence_classification
                    != event.evidence_classification
                ):
                    raise ValueError(
                        "Timeline source or classification conflicts with evidence."
                    )

        for group in self.evidence_analysis.groups if self.evidence_analysis else []:
            validate_evidence_ids(group.evidence_ids, "Evidence group")
            for evidence_id in group.evidence_ids:
                evidence = evidence_by_id[evidence_id]
                if (
                    evidence.source_type != group.source_type
                    or evidence.evidence_classification
                    != group.evidence_classification
                ):
                    raise ValueError(
                        "Evidence group source or classification conflicts with evidence."
                    )
            for observation in group.observations:
                validate_evidence_ids(observation.evidence_ids, "Source observation")
                if observation.evidence_classification != group.evidence_classification:
                    raise ValueError(
                        "Source observation classification conflicts with its group."
                    )
                if any(
                    evidence_by_id[evidence_id].evidence_classification
                    != observation.evidence_classification
                    for evidence_id in observation.evidence_ids
                ):
                    raise ValueError(
                        "Source observation classification conflicts with evidence."
                    )

        for reference in self.evidence_references:
            evidence = evidence_by_id.get(reference.evidence_id)
            if evidence is None:
                raise ValueError(
                    f"Evidence reference {reference.evidence_id!r} is unavailable."
                )
            if (
                reference.source_type != evidence.source_type
                or reference.source_classification
                != evidence.evidence_classification
                or reference.source_name != evidence.source_name
                or reference.description != evidence.description
                or reference.observed_at != evidence.observed_at
                or reference.time_range_start != evidence.time_range_start
                or reference.time_range_end != evidence.time_range_end
                or reference.affected_service != evidence.service
            ):
                raise ValueError(
                    "Evidence reference content does not match the original evidence."
                )
            validate_finding_ids(
                reference.associated_finding_ids, "Evidence reference"
            )
            unknown_recommendations = (
                set(reference.associated_recommendation_ids) - recommendation_ids
            )
            if unknown_recommendations:
                raise ValueError(
                    "Evidence reference points to unavailable recommendation IDs."
                )

        for item in self.recommendations:
            if item.recommendation_id not in recommendation_ids:
                raise ValueError(
                    "Report contains a recommendation not present in the validated result."
                )
            validate_evidence_ids(
                item.supporting_evidence_ids, "Recommendation"
            )
            validate_finding_ids(item.related_finding_ids, "Recommendation")
            if any(
                evidence_by_id[evidence_id].evidence_classification != "current"
                for evidence_id in item.supporting_evidence_ids
            ):
                raise ValueError(
                    "Recommendations must not use historical evidence as current support."
                )

        for statement in (
            self.evidence_analysis.confirmed_facts
            + self.evidence_analysis.hypotheses
            + self.evidence_analysis.contradictory_evidence
            if self.evidence_analysis
            else []
        ):
            validate_evidence_ids(statement.evidence_ids, "Evidence analysis statement")
            validate_finding_ids(statement.finding_ids, "Evidence analysis statement")
            expected_classification = {
                "observed_fact": "current",
                "historical_context": "historical",
            }.get(statement.statement_type)
            if expected_classification and any(
                evidence_by_id[evidence_id].evidence_classification
                != expected_classification
                for evidence_id in statement.evidence_ids
            ):
                raise ValueError(
                    f"{statement.statement_type} has conflicting evidence classification."
                )

        if self.executive_summary is not None:
            validate_evidence_ids(
                self.executive_summary.supporting_evidence_ids,
                "Executive summary",
            )
            unknown_recommendations = (
                set(self.executive_summary.key_recommendation_ids)
                - recommendation_ids
            )
            if unknown_recommendations:
                raise ValueError(
                    "Executive summary references unavailable recommendation IDs."
                )

        if self.supervisor_decision is not None:
            decision = self.supervisor_decision
            decision_evidence_ids = set(decision.supporting_evidence_ids)
            validate_evidence_ids(
                list(decision_evidence_ids), "Supervisor decision"
            )
            for conflict in decision.conflicts:
                validate_evidence_ids(conflict.evidence_ids, "Supervisor conflict")
                decision_evidence_ids.update(conflict.evidence_ids)
                if any(
                    evidence_by_id[evidence_id].evidence_classification != "current"
                    for evidence_id in conflict.evidence_ids
                ):
                    raise ValueError("Supervisor conflicts must use current evidence.")
            for statement in (
                *decision.observed_facts,
                *decision.historical_context,
                *decision.hypotheses,
            ):
                validate_evidence_ids(statement.evidence_ids, "Supervisor statement")
                decision_evidence_ids.update(statement.evidence_ids)
                expected_classification = {
                    "observed_fact": "current",
                    "historical_context": "historical",
                }.get(statement.statement_type)
                if expected_classification and any(
                    evidence_by_id[evidence_id].evidence_classification
                    != expected_classification
                    for evidence_id in statement.evidence_ids
                ):
                    raise ValueError(
                        f"Supervisor {statement.statement_type} has conflicting evidence."
                    )
            validate_evidence_ids(
                list(decision_evidence_ids), "Supervisor decision"
            )

        if self.root_cause_analysis is not None:
            rca = self.root_cause_analysis
            rca_evidence_ids: set[str] = set()
            if rca.primary_finding is not None:
                finding = rca.primary_finding
                validate_evidence_ids(
                    [
                        *finding.supporting_evidence_ids,
                        *finding.contradicting_evidence_ids,
                    ],
                    "RCA finding",
                )
                rca_evidence_ids.update(finding.supporting_evidence_ids)
                rca_evidence_ids.update(finding.contradicting_evidence_ids)
                if any(
                    evidence_by_id[evidence_id].evidence_classification != "current"
                    for evidence_id in finding.supporting_evidence_ids
                ):
                    raise ValueError(
                        "RCA findings require current supporting evidence."
                    )
                for factor in finding.contributing_factors:
                    validate_evidence_ids(factor.evidence_ids, "RCA factor")
                    rca_evidence_ids.update(factor.evidence_ids)
                    if any(
                        evidence_by_id[evidence_id].evidence_classification
                        != "current"
                        for evidence_id in factor.evidence_ids
                    ):
                        raise ValueError(
                            "RCA contributing factors require current evidence."
                        )
            for hypothesis in (*rca.alternative_hypotheses, *rca.hypotheses):
                rca_evidence_ids.update(hypothesis.supporting_evidence_ids)
                rca_evidence_ids.update(hypothesis.contradicting_evidence_ids)
            for event in rca.timeline:
                validate_evidence_ids(event.evidence_ids, "RCA timeline")
                rca_evidence_ids.update(event.evidence_ids)
                for evidence_id in event.evidence_ids:
                    evidence = evidence_by_id[evidence_id]
                    if (
                        evidence.source_type != event.source
                        or evidence.evidence_classification
                        != event.evidence_classification
                        or (
                            event.service is not None
                            and evidence.service != event.service
                        )
                        or event.timestamp != evidence.observed_at
                        or event.time_range_start != evidence.time_range_start
                        or event.time_range_end != evidence.time_range_end
                    ):
                        raise ValueError(
                            "RCA timeline attribution conflicts with evidence."
                        )
            for statement in (*rca.verified_facts, *rca.historical_context):
                validate_evidence_ids(statement.evidence_ids, "RCA statement")
                rca_evidence_ids.update(statement.evidence_ids)
                expected_classification = (
                    "current"
                    if statement.statement_type == "observed_fact"
                    else "historical"
                )
                if any(
                    evidence_by_id[evidence_id].evidence_classification
                    != expected_classification
                    for evidence_id in statement.evidence_ids
                ):
                    raise ValueError(
                        "RCA fact classification conflicts with evidence."
                    )
            for conflict in rca.unresolved_conflicts:
                validate_evidence_ids(conflict.evidence_ids, "RCA conflict")
                rca_evidence_ids.update(conflict.evidence_ids)
                if any(
                    evidence_by_id[evidence_id].evidence_classification != "current"
                    for evidence_id in conflict.evidence_ids
                ):
                    raise ValueError("RCA conflicts must use current evidence.")
            validate_evidence_ids(list(rca_evidence_ids), "RCA result")
            if rca.root_cause_status == "confirmed":
                decision = self.supervisor_decision
                finding = rca.primary_finding
                if (
                    decision is None
                    or finding is None
                    or decision.decision_status != "ready_for_rca"
                    or decision.conflicts
                    or not set(finding.supporting_evidence_ids)
                    <= set(decision.supporting_evidence_ids)
                ):
                    raise ValueError(
                        "A confirmed root cause requires supervisor-approved "
                        "corroborating current evidence."
                    )

        for event in self.timeline:
            cited = [evidence_by_id[evidence_id] for evidence_id in event.evidence_ids]
            if event.affected_service and any(
                evidence.service != event.affected_service for evidence in cited
            ):
                raise ValueError("Timeline service conflicts with its evidence.")
            if event.timestamp is not None:
                source_timestamps = {
                    timestamp
                    for evidence in cited
                    for timestamp in (
                        evidence.observed_at,
                        evidence.time_range_start,
                        evidence.time_range_end,
                    )
                    if timestamp is not None
                }
                if source_timestamps and event.timestamp not in source_timestamps:
                    raise ValueError("Timeline timestamp conflicts with its evidence.")

        if self.conclusion is not None:
            established = bool(
                self.root_cause_analysis is not None
                and self.root_cause_analysis.root_cause_status == "confirmed"
            )
            if self.conclusion.root_cause_established != established:
                raise ValueError(
                    "Conclusion root-cause status conflicts with the validated RCA."
                )

        timestamps = [
            _timestamp_sort_value(event.timestamp)
            for event in self.timeline
            if event.timestamp is not None
        ]
        if timestamps != sorted(timestamps):
            raise ValueError("Timeline events with timestamps must be chronological.")
        return self


def _timestamp_sort_value(value: datetime) -> float:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.timestamp()
