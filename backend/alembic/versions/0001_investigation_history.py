"""Create persistent investigation history tables."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0001_investigation_history"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    json_document = postgresql.JSONB(astext_type=sa.Text())
    investigation_id = postgresql.UUID(as_uuid=True)

    op.create_table(
        "investigations",
        sa.Column("id", investigation_id, primary_key=True),
        sa.Column("incident_id", sa.String(length=200), nullable=True),
        sa.Column("incident_title", sa.Text(), nullable=False),
        sa.Column("service_name", sa.String(length=200), nullable=True),
        sa.Column("environment", sa.String(length=100), nullable=True),
        sa.Column("severity", sa.String(length=40), nullable=True),
        sa.Column("status", sa.String(length=40), nullable=False),
        sa.Column("incident_description", sa.Text(), nullable=False),
        sa.Column("supervisor_decision", json_document, nullable=True),
        sa.Column("final_summary", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_seconds", sa.Float(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_investigations_created_at", "investigations", ["created_at"]
    )
    op.create_index(
        "ix_investigations_service_name", "investigations", ["service_name"]
    )
    op.create_index(
        "ix_investigations_severity", "investigations", ["severity"]
    )
    op.create_index("ix_investigations_status", "investigations", ["status"])

    op.create_table(
        "investigation_reports",
        sa.Column("id", investigation_id, primary_key=True),
        sa.Column(
            "investigation_id",
            investigation_id,
            sa.ForeignKey("investigations.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column("report_json", json_document, nullable=False),
        sa.Column("report_version", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_investigation_reports_investigation_id",
        "investigation_reports",
        ["investigation_id"],
    )

    op.create_table(
        "investigation_evidence",
        sa.Column("id", investigation_id, primary_key=True),
        sa.Column(
            "investigation_id",
            investigation_id,
            sa.ForeignKey("investigations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("evidence_id", sa.String(length=300), nullable=False),
        sa.Column("source_type", sa.String(length=80), nullable=False),
        sa.Column("agent_name", sa.String(length=120), nullable=True),
        sa.Column("evidence_json", json_document, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "investigation_id",
            "evidence_id",
            name="uq_investigation_evidence_reference",
        ),
    )
    op.create_index(
        "ix_investigation_evidence_investigation_id",
        "investigation_evidence",
        ["investigation_id"],
    )

    op.create_table(
        "investigation_agent_runs",
        sa.Column("id", investigation_id, primary_key=True),
        sa.Column(
            "investigation_id",
            investigation_id,
            sa.ForeignKey("investigations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("agent_name", sa.String(length=120), nullable=False),
        sa.Column("execution_status", sa.String(length=40), nullable=False),
        sa.Column("duration_ms", sa.Float(), nullable=True),
        sa.Column("result_json", json_document, nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "investigation_id",
            "agent_name",
            name="uq_investigation_agent_run",
        ),
    )
    op.create_index(
        "ix_investigation_agent_runs_investigation_id",
        "investigation_agent_runs",
        ["investigation_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_investigation_agent_runs_investigation_id",
        table_name="investigation_agent_runs",
    )
    op.drop_table("investigation_agent_runs")
    op.drop_index(
        "ix_investigation_evidence_investigation_id",
        table_name="investigation_evidence",
    )
    op.drop_table("investigation_evidence")
    op.drop_index(
        "ix_investigation_reports_investigation_id",
        table_name="investigation_reports",
    )
    op.drop_table("investigation_reports")
    op.drop_index("ix_investigations_status", table_name="investigations")
    op.drop_index("ix_investigations_severity", table_name="investigations")
    op.drop_index("ix_investigations_service_name", table_name="investigations")
    op.drop_index("ix_investigations_created_at", table_name="investigations")
    op.drop_table("investigations")
