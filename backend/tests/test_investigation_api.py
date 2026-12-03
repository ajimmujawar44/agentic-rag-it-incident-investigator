import asyncio
import importlib
import re
import subprocess

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.engine import make_url

from app.api.dependencies import get_investigation_service
from app.config import Settings
from app.database.base import Base
from app.database.session import Database
from app.main import create_app
from app.schemas.investigation_report import InvestigationReport
from app.services.investigation_service import (
    InvestigationService,
    InvestigationTimeoutError,
)


def _report(incident_id="INC-API"):
    return InvestigationReport(
        report_id="report-api-1",
        incident_id=incident_id,
        report_status="insufficient_evidence",
        incident_summary="Checkout requests are delayed.",
        investigation_status="insufficient_evidence",
    )


def _client(
    service=None,
    *,
    settings=None,
    database=None,
    auth_headers=None,
):
    api = create_app(settings or Settings(), database=database)
    if service is not None:
        api.dependency_overrides[get_investigation_service] = lambda: service
    return TestClient(api, headers=auth_headers)


def test_health_and_readiness_endpoints_are_lightweight():
    with _client(
        settings=Settings(
            application_name="Incident API",
            application_version="2.4.1",
        )
    ) as client:
        health = client.get("/api/v1/health")
        readiness = client.get("/api/v1/ready")

    assert health.status_code == 200
    assert health.json() == {
        "status": "ok",
        "application": "Incident API",
        "version": "2.4.1",
    }
    assert readiness.status_code == 200
    assert readiness.json() == {
        "status": "ready",
        "application": "Incident API",
        "version": "2.4.1",
        "external_dependencies": "not_checked",
    }


def test_only_versioned_health_and_investigation_routes_are_registered():
    expected_paths = {
        "/api/v1/health",
        "/api/v1/ready",
        "/api/v1/investigations",
    }
    api = create_app(database=None)
    registered_paths =  set(api.openapi()["paths"])
    
    assert expected_paths <= registered_paths
    assert not {"/health", "/ready"} & registered_paths

    with TestClient(api) as client:
        assert client.get("/health").status_code == 404
        assert client.get("/ready").status_code == 404


@pytest.mark.parametrize("app_environment", ["development", "test"])
def test_development_and_test_docs_are_available(app_environment):
    with _client(settings=Settings(app_environment=app_environment)) as client:
        docs = client.get("/docs")
        redoc = client.get("/redoc")
        openapi = client.get("/openapi.json")

    assert docs.status_code == 200
    assert "swagger-ui" in docs.text.lower()
    assert redoc.status_code == 200
    assert openapi.status_code == 200
    paths = openapi.json()["paths"]
    assert "get" in paths["/api/v1/health"]
    assert "get" in paths["/api/v1/ready"]
    assert "post" in paths["/api/v1/investigations"]


def test_production_docs_and_openapi_are_disabled():
    with _client(settings=Settings(app_environment="production")) as client:
        assert client.get("/docs").status_code == 404
        assert client.get("/redoc").status_code == 404
        assert client.get("/openapi.json").status_code == 404


@pytest.mark.parametrize("app_environment", [None, "invalid"])
def test_missing_or_invalid_app_environment_disables_docs(
    app_environment,
    monkeypatch,
):
    if app_environment is None:
        monkeypatch.delenv("APP_ENV", raising=False)
    else:
        monkeypatch.setenv("APP_ENV", app_environment)

    settings = Settings.from_environment()
    with _client(settings=settings) as client:
        assert client.get("/docs").status_code == 404
        assert client.get("/redoc").status_code == 404
        assert client.get("/openapi.json").status_code == 404


def test_investigation_endpoint_returns_the_structured_report(
    auth_settings,
    auth_headers,
):
    class FakeService:
        async def investigate(self, incident):
            return _report(incident.incident_id)

    with _client(
        FakeService(),
        settings=auth_settings,
        auth_headers=auth_headers,
    ) as client:
        response = client.post(
            "/api/v1/investigations",
            headers={
                **auth_headers,
                "X-Request-ID": "investigation-test-24",
            },
            json={
                "incident_id": "INC-API",
                "description": "Checkout requests are delayed.",
                "affected_service": "checkout",
            },
        )

    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == "investigation-test-24"
    assert response.json()["report_id"] == "report-api-1"
    assert response.json()["incident_id"] == "INC-API"
    assert response.json()["report_status"] == "insufficient_evidence"
    assert "investigation_report" not in response.json()


def test_validation_error_is_sanitized_and_has_request_id(
    auth_settings,
    auth_headers,
):
    with _client(settings=auth_settings, auth_headers=auth_headers) as client:
        response = client.post(
            "/api/v1/investigations",
            headers=auth_headers,
            json={
                "description": " ",
                "secret": "sensitive-value",
            },
        )

    assert response.status_code == 422
    assert response.json()["detail"] == "Request validation failed."
    assert response.json()["request_id"] == response.headers["X-Request-ID"]
    assert "sensitive-value" not in response.text


def test_invalid_request_id_is_replaced(auth_settings, auth_headers):
    class FakeService:
        async def investigate(self, incident):
            return _report(incident.incident_id)

    with _client(
        FakeService(),
        settings=auth_settings,
        auth_headers=auth_headers,
    ) as client:
        response = client.post(
            "/api/v1/investigations",
            headers={
                **auth_headers,
                "X-Request-ID": "not a valid id",
            },
            json={"incident_id": "INC-API", "description": "A service failed."},
        )

    assert response.status_code == 200
    assert response.headers["X-Request-ID"] != "not a valid id"
    assert re.fullmatch(r"[a-f0-9]{32}", response.headers["X-Request-ID"])


def test_timeout_response_is_safe_and_correlated(auth_settings, auth_headers):
    class TimeoutService:
        async def investigate(self, _incident):
            raise InvestigationTimeoutError()

    with _client(
        TimeoutService(),
        settings=auth_settings,
        auth_headers=auth_headers,
    ) as client:
        response = client.post(
            "/api/v1/investigations",
            headers={
                **auth_headers,
                "X-Request-ID": "timeout-request",
            },
            json={"incident_id": "INC-TIMEOUT", "description": "A service failed."},
        )

    assert response.status_code == 504
    assert response.json() == {
        "detail": "The investigation workflow timed out.",
        "request_id": "timeout-request",
    }


def test_workflow_exception_text_is_not_returned(auth_settings, auth_headers):
    async def workflow_runner(_incident):
        raise RuntimeError("api_key=must-not-be-returned")

    service = InvestigationService(workflow_runner=workflow_runner)
    with _client(
        service,
        settings=auth_settings,
        auth_headers=auth_headers,
    ) as client:
        response = client.post(
            "/api/v1/investigations",
            headers={
                **auth_headers,
                "X-Request-ID": "workflow-error",
            },
            json={"incident_id": "INC-ERROR", "description": "A service failed."},
        )

    assert response.status_code == 500
    assert response.json()["request_id"] == "workflow-error"
    assert "must-not-be-returned" not in response.text


def test_cors_is_configured_from_settings():
    with _client(
        settings=Settings(cors_origins=("https://ui.example",))
    ) as client:
        response = client.options(
            "/api/v1/investigations",
            headers={
                "Origin": "https://ui.example",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": (
                    "authorization,content-type,x-request-id"
                ),
            },
        )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "https://ui.example"
    assert "authorization" in response.headers["access-control-allow-headers"].lower()


def test_environment_settings_include_cors_and_timeout(monkeypatch):
    monkeypatch.setenv(
        "CORS_ORIGINS",
        "https://ui.example, https://admin.example,https://ui.example",
    )
    monkeypatch.setenv("INVESTIGATION_TIMEOUT_SECONDS", "42")

    settings = Settings.from_environment()

    assert settings.cors_origins == (
        "https://ui.example",
        "https://admin.example",
    )
    assert settings.investigation_timeout_seconds == 42


def test_endpoint_calls_workflow_through_the_investigation_service(
    monkeypatch,
    tmp_path,
    auth_settings,
    auth_headers,
):
    calls = []

    async def workflow_runner(incident):
        calls.append(incident.incident_id)
        report = _report(incident.incident_id)
        return {
            "incident_id": incident.incident_id,
            "aggregated_evidence": [],
            "rca_result": None,
            "recommendation_result": None,
            "investigation_report": report,
            "final_report": report,
        }

    monkeypatch.setattr(
        "app.services.investigation_service._get_workflow_runner",
        lambda: workflow_runner,
    )
    database = Database(
        make_url(f"sqlite+pysqlite:///{tmp_path / 'service-api.db'}")
    )
    Base.metadata.create_all(database.engine)
    with _client(
        settings=auth_settings,
        database=database,
        auth_headers=auth_headers,
    ) as client:
        response = client.post(
            "/api/v1/investigations",
            headers=auth_headers,
            json={
                "incident_id": "INC-ROUTE-WORKFLOW",
                "description": "Checkout requests are delayed.",
            },
        )

    assert response.status_code == 200
    assert calls == ["INC-ROUTE-WORKFLOW"]
    assert response.json()["incident_id"] == "INC-ROUTE-WORKFLOW"


def test_app_import_does_not_start_mcp_subprocesses(monkeypatch):
    def fail_if_started(*_args, **_kwargs):
        raise AssertionError("App import must not start an external process.")

    monkeypatch.setattr(subprocess, "Popen", fail_if_started)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", fail_if_started)
    monkeypatch.setattr(asyncio, "create_subprocess_shell", fail_if_started)

    module = importlib.reload(importlib.import_module("app.main"))

    assert module.app is not None
