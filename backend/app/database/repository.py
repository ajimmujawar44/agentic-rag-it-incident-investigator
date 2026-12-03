"""Transactional data access for investigations and their outputs."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session, selectinload, sessionmaker

from app.database.models import (
    InvestigationAgentRunRecord,
    InvestigationEvidenceRecord,
    InvestigationRecord,
    InvestigationReportRecord,
)
from app.database.sanitize import sanitize_for_persistence
from app.schemas.evidence import Evidence
from app.schemas.incident import IncidentRequest
from app.schemas.investigation_report import InvestigationReport

_SOURCE_AGENT_NAMES = {
    "historical_rag": "historical_rag",
    "application_logs": "log_analysis",
    "service_metrics": "metrics_analysis",
    "prometheus": "prometheus_analysis",
    "grafana": "grafana_analysis",
}


class InvestigationNotFoundError(LookupError):
    """Raised when an investigation ID does not exist."""


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _safe_object(value: Any) -> dict[str, Any]:
    sanitized = sanitize_for_persistence(value)
    return sanitized if isinstance(sanitized, dict) else {}


def _duration_ms(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value) or value < 0:
        return None
    return float(value) * 1000


def _parse_timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


class InvestigationRepository:
    def __init__(self, sessions: sessionmaker[Session]) -> None:
        self._sessions = sessions

    def create_running(
        self,
        investigation_id: UUID,
        incident: IncidentRequest,
        started_at: datetime,
    ) -> None:
        safe_description = sanitize_for_persistence(incident.description)
        with self._sessions.begin() as session:
            session.add(
                InvestigationRecord(
                    id=investigation_id,
                    incident_id=incident.incident_id,
                    incident_title=safe_description,
                    service_name=sanitize_for_persistence(
                        incident.affected_service
                    ),
                    environment=sanitize_for_persistence(incident.environment),
                    severity=sanitize_for_persistence(incident.severity),
                    status="running",
                    incident_description=safe_description,
                    started_at=started_at,
                    created_at=started_at,
                    updated_at=started_at,
                )
            )

    def complete(
        self,
        investigation_id: UUID,
        incident: IncidentRequest,
        report: InvestigationReport,
        workflow_state: Mapping[str, Any],
        duration_seconds: float,
        completed_at: datetime | None = None,
    ) -> None:
        completed_at = completed_at or _utc_now()
        report_json = _safe_object(report)
        supervisor_decision = (
            _safe_object(report.supervisor_decision)
            if report.supervisor_decision is not None
            else None
        )
        title = (
            report.executive_summary.title
            if report.executive_summary
            else report.incident_overview.title
            if report.incident_overview
            else report.title
            or incident.description
        )
        summary = (
            report.executive_summary.investigation_outcome
            if report.executive_summary
            else report.incident_summary
        )
        evidence_by_id: dict[str, Evidence] = {}
        for item in workflow_state.get("aggregated_evidence") or []:
            evidence = (
                item
                if isinstance(item, Evidence)
                else Evidence.model_validate(item)
            )
            previous = evidence_by_id.get(evidence.evidence_id)
            if previous is not None and previous != evidence:
                raise ValueError("Conflicting evidence IDs cannot be persisted.")
            evidence_by_id[evidence.evidence_id] = evidence

        raw_execution = workflow_state.get("execution_metadata") or {}
        execution_records = (
            list(raw_execution.values())
            if isinstance(raw_execution, Mapping)
            else []
        )

        with self._sessions.begin() as session:
            row = session.get(InvestigationRecord, investigation_id)
            if row is None:
                raise InvestigationNotFoundError()
            if row.status != "running":
                raise ValueError("Only a running investigation can be completed.")

            session.execute(
                delete(InvestigationReportRecord).where(
                    InvestigationReportRecord.investigation_id
                    == investigation_id
                )
            )
            session.execute(
                delete(InvestigationEvidenceRecord).where(
                    InvestigationEvidenceRecord.investigation_id
                    == investigation_id
                )
            )
            session.execute(
                delete(InvestigationAgentRunRecord).where(
                    InvestigationAgentRunRecord.investigation_id
                    == investigation_id
                )
            )

            row.incident_id = report.incident_id or incident.incident_id
            row.incident_title = sanitize_for_persistence(title)
            row.service_name = sanitize_for_persistence(
                incident.affected_service
                or (
                    report.executive_summary.affected_services[0]
                    if report.executive_summary
                    and report.executive_summary.affected_services
                    else None
                )
            )
            row.environment = sanitize_for_persistence(incident.environment)
            row.severity = sanitize_for_persistence(
                incident.severity
                or (
                    report.executive_summary.severity
                    if report.executive_summary
                    else None
                )
            )
            row.status = report.report_status
            row.supervisor_decision = supervisor_decision
            row.final_summary = sanitize_for_persistence(summary)
            row.completed_at = completed_at
            row.duration_seconds = max(0.0, duration_seconds)
            row.updated_at = completed_at

            session.add(
                InvestigationReportRecord(
                    id=uuid4(),
                    investigation_id=investigation_id,
                    report_json=report_json,
                    report_version="1.0",
                    created_at=completed_at,
                )
            )
            for evidence in evidence_by_id.values():
                session.add(
                    InvestigationEvidenceRecord(
                        id=uuid4(),
                        investigation_id=investigation_id,
                        evidence_id=evidence.evidence_id,
                        source_type=evidence.source_type,
                        agent_name=_SOURCE_AGENT_NAMES.get(evidence.source_type),
                        evidence_json=_safe_object(evidence),
                        created_at=completed_at,
                    )
                )
            for record in execution_records:
                if not isinstance(record, Mapping):
                    continue
                agent_name = record.get("agent_name")
                status = record.get("status")
                if not isinstance(agent_name, str) or not isinstance(status, str):
                    continue
                safe_record = _safe_object(record)
                errors = safe_record.get("errors")
                error_message = (
                    "; ".join(item for item in errors if isinstance(item, str))
                    if isinstance(errors, list)
                    else None
                )
                session.add(
                    InvestigationAgentRunRecord(
                        id=uuid4(),
                        investigation_id=investigation_id,
                        agent_name=sanitize_for_persistence(agent_name),
                        execution_status=sanitize_for_persistence(status),
                        duration_ms=_duration_ms(record.get("duration_seconds")),
                        result_json=safe_record,
                        error_message=error_message or None,
                        created_at=_parse_timestamp(record.get("started_at"))
                        or completed_at,
                    )
                )

    def fail(
        self,
        investigation_id: UUID,
        duration_seconds: float,
        error_type: str,
        completed_at: datetime | None = None,
        supervisor_decision: Any = None,
    ) -> None:
        completed_at = completed_at or _utc_now()
        safe_error = f"Investigation failed ({error_type})."
        with self._sessions.begin() as session:
            row = session.get(InvestigationRecord, investigation_id)
            if row is None:
                raise InvestigationNotFoundError()
            if row.status != "running":
                return
            row.status = "failed"
            row.final_summary = safe_error
            row.completed_at = completed_at
            row.duration_seconds = max(0.0, duration_seconds)
            row.updated_at = completed_at
            if supervisor_decision is not None:
                row.supervisor_decision = _safe_object(supervisor_decision)
            session.add(
                InvestigationAgentRunRecord(
                    id=uuid4(),
                    investigation_id=investigation_id,
                    agent_name="investigation",
                    execution_status="failed",
                    duration_ms=None,
                    result_json={"error_type": error_type},
                    error_message=safe_error,
                    created_at=completed_at,
                )
            )

    def list_investigations(
        self,
        *,
        page: int,
        page_size: int,
        service_name: str | None = None,
        severity: str | None = None,
        status: str | None = None,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        search: str | None = None,
        has_report: bool | None = None,
    ) -> tuple[list[InvestigationRecord], int]:
        conditions = self._conditions(
            service_name=service_name,
            severity=severity,
            status=status,
            date_from=date_from,
            date_to=date_to,
            search=search,
            has_report=has_report,
        )
        with self._sessions() as session:
            total = session.scalar(
                select(func.count(InvestigationRecord.id)).where(*conditions)
            ) or 0
            rows = list(
                session.scalars(
                    select(InvestigationRecord)
                    .options(selectinload(InvestigationRecord.report))
                    .where(*conditions)
                    .order_by(
                        InvestigationRecord.created_at.desc(),
                        InvestigationRecord.id.desc(),
                    )
                    .offset((page - 1) * page_size)
                    .limit(page_size)
                )
            )
            return rows, total

    def get_investigation(self, investigation_id: UUID) -> InvestigationRecord | None:
        with self._sessions() as session:
            return session.scalar(
                select(InvestigationRecord)
                .options(selectinload(InvestigationRecord.report))
                .where(InvestigationRecord.id == investigation_id)
            )

    def get_report(self, investigation_id: UUID) -> dict[str, Any] | None:
        with self._sessions() as session:
            report = session.scalar(
                select(InvestigationReportRecord).where(
                    InvestigationReportRecord.investigation_id
                    == investigation_id
                )
            )
            return dict(report.report_json) if report is not None else None

    def list_evidence(
        self, investigation_id: UUID, page: int, page_size: int
    ) -> tuple[list[InvestigationEvidenceRecord], int]:
        with self._sessions() as session:
            total = session.scalar(
                select(func.count(InvestigationEvidenceRecord.id)).where(
                    InvestigationEvidenceRecord.investigation_id
                    == investigation_id
                )
            ) or 0
            items = list(
                session.scalars(
                    select(InvestigationEvidenceRecord)
                    .where(
                        InvestigationEvidenceRecord.investigation_id
                        == investigation_id
                    )
                    .order_by(
                        InvestigationEvidenceRecord.created_at.asc(),
                        InvestigationEvidenceRecord.evidence_id.asc(),
                    )
                    .offset((page - 1) * page_size)
                    .limit(page_size)
                )
            )
            return items, total

    def list_agent_runs(
        self, investigation_id: UUID
    ) -> list[InvestigationAgentRunRecord]:
        with self._sessions() as session:
            return list(
                session.scalars(
                    select(InvestigationAgentRunRecord)
                    .where(
                        InvestigationAgentRunRecord.investigation_id
                        == investigation_id
                    )
                    .order_by(
                        InvestigationAgentRunRecord.created_at.asc(),
                        InvestigationAgentRunRecord.agent_name.asc(),
                    )
                )
            )

    def statistics(
        self,
        *,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
    ) -> dict[str, Any]:
        conditions = self._conditions(date_from=date_from, date_to=date_to)
        with self._sessions() as session:
            total = session.scalar(
                select(func.count(InvestigationRecord.id)).where(*conditions)
            ) or 0
            return {
                "total": total,
                "by_severity": self._group_counts(
                    session, InvestigationRecord.severity, conditions
                ),
                "by_status": self._group_counts(
                    session, InvestigationRecord.status, conditions
                ),
                "by_service": self._group_counts(
                    session, InvestigationRecord.service_name, conditions
                ),
                "date_from": date_from,
                "date_to": date_to,
            }

    @staticmethod
    def _conditions(
        *,
        service_name: str | None = None,
        severity: str | None = None,
        status: str | None = None,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        search: str | None = None,
        has_report: bool | None = None,
    ) -> list[Any]:
        conditions = []
        if service_name:
            conditions.append(
                func.lower(InvestigationRecord.service_name)
                == service_name.casefold()
            )
        if severity:
            conditions.append(
                func.lower(InvestigationRecord.severity) == severity.casefold()
            )
        if status:
            conditions.append(
                func.lower(InvestigationRecord.status) == status.casefold()
            )
        if date_from:
            conditions.append(InvestigationRecord.created_at >= date_from)
        if date_to:
            conditions.append(InvestigationRecord.created_at <= date_to)
        if search:
            pattern = f"%{search.strip()}%"
            conditions.append(
                or_(
                    InvestigationRecord.incident_title.ilike(pattern),
                    InvestigationRecord.incident_description.ilike(pattern),
                    InvestigationRecord.service_name.ilike(pattern),
                    InvestigationRecord.incident_id.ilike(pattern),
                )
            )
        if has_report is not None:
            has_report_condition = InvestigationRecord.report.has()
            conditions.append(
                has_report_condition if has_report else ~has_report_condition
            )
        return conditions

    @staticmethod
    def _group_counts(
        session: Session,
        column: Any,
        conditions: Sequence[Any],
    ) -> dict[str, int]:
        rows = session.execute(
            select(column, func.count(InvestigationRecord.id))
            .where(*conditions)
            .group_by(column)
        )
        return {
            str(value) if value is not None else "not_provided": count
            for value, count in rows
        }
