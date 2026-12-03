"""SQLAlchemy models for durable investigation history."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    DateTime,
    Float,
    ForeignKey,
    Index,
    JSON,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base

JSON_DOCUMENT = JSON().with_variant(JSONB(), "postgresql")


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class InvestigationRecord(Base):
    __tablename__ = "investigations"
    __table_args__ = (
        Index("ix_investigations_created_at", "created_at"),
        Index("ix_investigations_service_name", "service_name"),
        Index("ix_investigations_severity", "severity"),
        Index("ix_investigations_status", "status"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    incident_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    incident_title: Mapped[str] = mapped_column(Text, nullable=False)
    service_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    environment: Mapped[str | None] = mapped_column(String(100), nullable=True)
    severity: Mapped[str | None] = mapped_column(String(40), nullable=True)
    status: Mapped[str] = mapped_column(String(40), nullable=False)
    incident_description: Mapped[str] = mapped_column(Text, nullable=False)
    supervisor_decision: Mapped[dict[str, Any] | None] = mapped_column(
        JSON_DOCUMENT, nullable=True
    )
    final_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    report: Mapped[InvestigationReportRecord | None] = relationship(
        back_populates="investigation",
        cascade="all, delete-orphan",
        uselist=False,
    )
    evidence: Mapped[list[InvestigationEvidenceRecord]] = relationship(
        back_populates="investigation",
        cascade="all, delete-orphan",
    )
    agent_runs: Mapped[list[InvestigationAgentRunRecord]] = relationship(
        back_populates="investigation",
        cascade="all, delete-orphan",
    )

    @property
    def report_available(self) -> bool:
        return self.report is not None


class InvestigationReportRecord(Base):
    __tablename__ = "investigation_reports"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    investigation_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("investigations.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    report_json: Mapped[dict[str, Any]] = mapped_column(
        JSON_DOCUMENT, nullable=False
    )
    report_version: Mapped[str] = mapped_column(
        String(32), nullable=False, default="1.0"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    investigation: Mapped[InvestigationRecord] = relationship(
        back_populates="report"
    )


class InvestigationEvidenceRecord(Base):
    __tablename__ = "investigation_evidence"
    __table_args__ = (
        UniqueConstraint(
            "investigation_id",
            "evidence_id",
            name="uq_investigation_evidence_reference",
        ),
        Index("ix_investigation_evidence_investigation_id", "investigation_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    investigation_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("investigations.id", ondelete="CASCADE"),
        nullable=False,
    )
    evidence_id: Mapped[str] = mapped_column(String(300), nullable=False)
    source_type: Mapped[str] = mapped_column(String(80), nullable=False)
    agent_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    evidence_json: Mapped[dict[str, Any]] = mapped_column(
        JSON_DOCUMENT, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    investigation: Mapped[InvestigationRecord] = relationship(
        back_populates="evidence"
    )


class InvestigationAgentRunRecord(Base):
    __tablename__ = "investigation_agent_runs"
    __table_args__ = (
        UniqueConstraint(
            "investigation_id",
            "agent_name",
            name="uq_investigation_agent_run",
        ),
        Index("ix_investigation_agent_runs_investigation_id", "investigation_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    investigation_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("investigations.id", ondelete="CASCADE"),
        nullable=False,
    )
    agent_name: Mapped[str] = mapped_column(String(120), nullable=False)
    execution_status: Mapped[str] = mapped_column(String(40), nullable=False)
    duration_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    result_json: Mapped[dict[str, Any]] = mapped_column(
        JSON_DOCUMENT, nullable=False
    )
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    investigation: Mapped[InvestigationRecord] = relationship(
        back_populates="agent_runs"
    )
