from dataclasses import replace
from datetime import datetime, timezone
from io import BytesIO
from uuid import uuid4

import pytest
from pypdf import PdfReader
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker
from fastapi.testclient import TestClient

from app.database.base import Base
from app.database.config import load_database_url
from app.database.repository import InvestigationRepository
from app.database.session import Database
from app.schemas.evidence import Evidence
from app.schemas.incident import IncidentRequest
from app.schemas.investigation_report import InvestigationReport
from app.main import create_app


@pytest.fixture
def repository(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'history.db'}")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    yield InvestigationRepository(sessions)
    engine.dispose()


def test_database_config_falls_back_to_postgres_variables(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://malformed@host")
    monkeypatch.setenv("POSTGRES_HOST", "localhost")
    monkeypatch.setenv("POSTGRES_PORT", "5432")
    monkeypatch.setenv("POSTGRES_DB", "incident_investigator")
    monkeypatch.setenv("POSTGRES_USER", "incident_user")
    monkeypatch.setenv("POSTGRES_PASSWORD", "test-password")

    url = load_database_url()

    assert url is not None
    assert url.drivername == "postgresql+psycopg"
    assert url.host == "localhost"
    assert url.database == "incident_investigator"
    assert url.username == "incident_user"


def _report():
    return InvestigationReport(
        report_id="report-persistence-test",
        incident_id="INC-PERSIST",
        report_status="partial",
        investigation_status="partial",
        incident_summary="Checkout latency increased.",
    )


def test_repository_persists_and_filters_report_evidence_and_agents(
    repository,
    monkeypatch,
):
    secret = "local-test-secret-value"
    monkeypatch.setenv("API_KEY", secret)
    investigation_id = uuid4()
    started_at = datetime(2026, 1, 2, tzinfo=timezone.utc)
    incident = IncidentRequest(
        incident_id="INC-PERSIST",
        description=f"Checkout latency increased. api_key={secret}",
        affected_service="checkout-api",
        severity="SEV-2",
    )
    repository.create_running(investigation_id, incident, started_at)
    evidence = Evidence(
        evidence_id="logs:checkout",
        source_type="application_logs",
        source_name="Checkout logs",
        description=f"Request timed out with {secret}.",
        evidence_classification="current",
        metadata={"scenario_label": "evaluation", "is_anomaly": True},
    )
    completed_at = datetime(2026, 1, 2, 0, 0, 20, tzinfo=timezone.utc)

    repository.complete(
        investigation_id,
        incident,
        _report(),
        {
            "aggregated_evidence": [evidence],
            "execution_metadata": {
                "log_analysis": {
                    "agent_name": "log_analysis",
                    "status": "completed",
                    "duration_seconds": 0.25,
                    "started_at": "2026-01-02T00:00:01Z",
                    "result": {"api_key": secret, "message": f"token={secret}"},
                }
            },
        },
        duration_seconds=20,
        completed_at=completed_at,
    )

    detail = repository.get_investigation(investigation_id)
    report = repository.get_report(investigation_id)
    evidence_rows, evidence_count = repository.list_evidence(
        investigation_id, page=1, page_size=10
    )
    agent_runs = repository.list_agent_runs(investigation_id)
    saved, saved_count = repository.list_investigations(
        page=1, page_size=10, has_report=True, severity="sev-2"
    )
    without_report, without_report_count = repository.list_investigations(
        page=1, page_size=10, has_report=False
    )

    assert detail is not None
    assert detail.status == "partial"
    assert detail.report_available is True
    assert secret not in detail.incident_description
    assert secret not in str(report)
    assert evidence_count == 1
    assert evidence_rows[0].evidence_json["metadata"] == {}
    assert secret not in str(evidence_rows[0].evidence_json)
    assert len(agent_runs) == 1
    assert agent_runs[0].duration_ms == 250
    assert "api_key" not in agent_runs[0].result_json["result"]
    assert secret not in str(agent_runs[0].result_json)
    assert [row.id for row in saved] == [investigation_id]
    assert saved_count == 1
    assert without_report == []
    assert without_report_count == 0


def test_failed_investigation_is_retained_without_a_report(repository):
    investigation_id = uuid4()
    started_at = datetime(2026, 1, 2, tzinfo=timezone.utc)
    repository.create_running(
        investigation_id,
        IncidentRequest(
            incident_id="INC-FAILED",
            description="Checkout service failed.",
        ),
        started_at,
    )

    repository.fail(investigation_id, 2.5, "WorkflowTimeout")

    failed_record = repository.get_investigation(investigation_id)
    assert failed_record is not None
    assert failed_record.status == "failed"
    assert failed_record.final_summary == "Investigation failed (WorkflowTimeout)."

    failed, count = repository.list_investigations(
        page=1, page_size=10, status="FAILED", has_report=False
    )
    assert count == 1
    assert failed[0].id == investigation_id


def test_history_endpoints_serialize_saved_postgresql_records_from_sqlite(
    tmp_path,
    auth_settings,
    auth_headers,
):
    database = Database(
        make_url(f"sqlite+pysqlite:///{tmp_path / 'api-history.db'}")
    )
    Base.metadata.create_all(database.engine)
    repository = InvestigationRepository(database.session_factory)
    investigation_id = uuid4()
    incident = IncidentRequest(
        incident_id="INC-API-PERSIST",
        description="Checkout latency increased.",
        affected_service="checkout-api",
        severity="SEV-2",
    )
    repository.create_running(
        investigation_id,
        incident,
        datetime(2026, 1, 2, tzinfo=timezone.utc),
    )
    repository.complete(
        investigation_id,
        incident,
        _report(),
        {
            "aggregated_evidence": [
                Evidence(
                    evidence_id="logs:api",
                    source_type="application_logs",
                    source_name="Checkout logs",
                    description="Requests timed out.",
                    evidence_classification="current",
                )
            ],
            "execution_metadata": {
                "log_analysis": {
                    "agent_name": "log_analysis",
                    "status": "completed",
                    "duration_seconds": 0.1,
                }
            },
        },
        duration_seconds=10,
    )

    settings = replace(
        auth_settings,
        cors_origins=("http://localhost:5173",),
    )
    with TestClient(
        create_app(settings=settings, database=database),
        headers=auth_headers,
    ) as client:
        history = client.get(
            "/api/v1/investigations",
            params={"page": 1, "page_size": 5, "has_report": "true"},
        )
        stats = client.get("/api/v1/investigations/stats")
        detail = client.get(f"/api/v1/investigations/{investigation_id}")
        report = client.get(
            f"/api/v1/investigations/{investigation_id}/report"
        )
        pdf = client.get(
            f"/api/v1/investigations/{investigation_id}/report/pdf",
            headers={"Origin": "http://localhost:5173"},
        )
        missing_pdf = client.get(
            f"/api/v1/investigations/{uuid4()}/report/pdf"
        )
        evidence = client.get(
            f"/api/v1/investigations/{investigation_id}/evidence",
            params={"page": 1, "page_size": 5},
        )
        agents = client.get(
            f"/api/v1/investigations/{investigation_id}/agents"
        )
        health = client.get("/api/v1/database/health")

    assert history.status_code == 200
    assert history.json()["total"] == 1
    assert history.json()["items"][0]["report_available"] is True
    assert stats.json()["by_status"] == {"partial": 1}
    assert detail.json()["incident_description"] == incident.description
    assert report.json()["report_id"] == "report-persistence-test"
    assert pdf.status_code == 200
    assert pdf.headers["content-type"] == "application/pdf"
    assert pdf.headers["content-disposition"].startswith("attachment; filename=")
    assert "content-disposition" in pdf.headers["access-control-expose-headers"].lower()
    assert PdfReader(BytesIO(pdf.content)).pages
    assert missing_pdf.status_code == 404
    assert evidence.json()["total"] == 1
    assert evidence.json()["items"][0]["evidence_id"] == "logs:api"
    assert agents.json()["items"][0]["agent_name"] == "log_analysis"
    assert health.json() == {"status": "connected", "database": "PostgreSQL"}
