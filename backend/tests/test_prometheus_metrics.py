from fastapi.testclient import TestClient

from app.api.dependencies import get_investigation_service
from app.main import create_app
from app.schemas.investigation_report import InvestigationReport
from app.services.investigation_service import InvestigationTimeoutError


def test_metrics_endpoint_exposes_http_metrics_without_raw_request_data(
    auth_settings,
    auth_headers,
):
    app = create_app(settings=auth_settings, database=None)
    with TestClient(app) as client:
        health = client.get("/api/v1/health?token=private-value")
        unauthorized = client.get("/metrics")
        response = client.get("/metrics", headers=auth_headers)

    assert health.status_code == 200
    assert unauthorized.status_code == 401
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert "# TYPE http_requests_total counter" in response.text
    assert (
        'http_requests_total{endpoint="health",method="GET",'
        'status_code="200"} 1.0'
    ) in response.text
    assert (
        'http_request_duration_seconds_count{endpoint="health",'
        'method="GET",status_code="200"} 1.0'
    ) in response.text
    assert 'endpoint="prometheus_metrics"' not in response.text
    assert "private-value" not in response.text


def test_investigation_metrics_record_success_and_failure_without_incident_labels(
    auth_settings,
    auth_headers,
):
    class FakeService:
        def __init__(self):
            self.calls = 0

        async def investigate(self, incident):
            self.calls += 1
            if self.calls == 2:
                raise InvestigationTimeoutError()
            return InvestigationReport(
                report_id="report-metrics-test",
                incident_id=incident.incident_id,
                report_status="insufficient_evidence",
                incident_summary="A test incident.",
                investigation_status="insufficient_evidence",
            )

    app = create_app(settings=auth_settings, database=None)
    service = FakeService()
    app.dependency_overrides[get_investigation_service] = lambda: service
    with TestClient(app) as client:
        success = client.post(
            "/api/v1/investigations",
            headers=auth_headers,
            json={
                "incident_id": "INC-SENSITIVE-TEST",
                "description": "Sensitive incident description.",
            },
        )
        failure = client.post(
            "/api/v1/investigations",
            headers=auth_headers,
            json={
                "incident_id": "INC-SENSITIVE-TEST",
                "description": "Sensitive incident description.",
            },
        )
        metrics = client.get("/metrics", headers=auth_headers)

    assert success.status_code == 200
    assert failure.status_code == 504
    assert (
        'investigation_executions_total{outcome="success"} 1.0'
        in metrics.text
    )
    assert (
        'investigation_executions_total{outcome="failure"} 1.0'
        in metrics.text
    )
    assert (
        'investigation_duration_seconds_count{outcome="success"} 1.0'
        in metrics.text
    )
    assert (
        'investigation_duration_seconds_count{outcome="failure"} 1.0'
        in metrics.text
    )
    assert "INC-SENSITIVE-TEST" not in metrics.text
    assert "Sensitive incident description." not in metrics.text
