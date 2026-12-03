from fastapi.testclient import TestClient

from app.api.routes import metrics_routes
from app.main import create_app


def test_metrics_endpoint_returns_chronological_operational_samples(
    monkeypatch,
    auth_settings,
    auth_headers,
):
    source_records = [
        {
            "timestamp": "2026-11-02 12:04:00",
            "service_name": "payment-api",
            "cpu_usage_percent": "96.32",
            "memory_usage_percent": "82.32",
            "request_count": "100",
            "error_count": "12",
            "avg_latency_ms": "8650.75",
            "active_connections": "172",
            "db_connections": "108",
            "disk_usage_percent": "40.0",
            "scenario_label": "must-not-be-returned",
            "is_anomaly": "1",
        },
        {
            "timestamp": "2026-11-02 10:00:00",
            "service_name": "payment-api",
            "cpu_usage_percent": "24.03",
            "memory_usage_percent": "37.09",
            "request_count": "90",
            "error_count": "1",
            "avg_latency_ms": "130.21",
            "active_connections": "20",
            "db_connections": "10",
            "disk_usage_percent": "35.0",
        },
    ]
    calls = []

    def get_metrics_by_service(service_name, limit):
        calls.append((service_name, limit))
        return source_records[:limit]

    monkeypatch.setattr(
        metrics_routes,
        "get_metrics_by_service",
        get_metrics_by_service,
    )
    with TestClient(
        create_app(settings=auth_settings, database=None),
        headers=auth_headers,
    ) as client:
        response = client.get(
            "/api/v1/metrics",
            params={"service_name": "payment-api", "limit": 2},
            headers={"X-Request-ID": "metrics-request-1"},
        )

    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == "metrics-request-1"
    assert calls == [("payment-api", 2)]
    records = response.json()
    assert [record["timestamp"] for record in records] == [
        "2026-11-02 10:00:00",
        "2026-11-02 12:04:00",
    ]
    assert records[-1]["cpu_usage_percent"] == 96.32
    assert records[-1]["avg_latency_ms"] == 8650.75
    assert "scenario_label" not in response.text
    assert "is_anomaly" not in response.text
    assert "must-not-be-returned" not in response.text


def test_metrics_endpoint_returns_source_payment_api_samples(
    auth_settings,
    auth_headers,
):
    with TestClient(
        create_app(settings=auth_settings, database=None),
        headers=auth_headers,
    ) as client:
        response = client.get(
            "/api/v1/metrics",
            params={"service_name": "payment-api", "limit": 2},
        )

    assert response.status_code == 200
    records = response.json()
    assert len(records) == 2
    assert all(record["service_name"] == "payment-api" for record in records)
    assert records[0]["timestamp"] <= records[1]["timestamp"]
    assert isinstance(records[0]["cpu_usage_percent"], float)
    assert not ({"scenario_label", "is_anomaly"} & set(records[0]))


def test_metrics_metadata_discloses_static_dataset_provenance_and_coverage(
    auth_settings,
    auth_headers,
):
    with TestClient(
        create_app(settings=auth_settings, database=None),
        headers=auth_headers,
    ) as client:
        response = client.get("/api/v1/metrics/metadata")

    assert response.status_code == 200
    metadata = response.json()
    assert metadata["source_file"] == "data/metrics/processed/service_metrics.csv"
    assert metadata["data_type"] == "static_scenario_dataset"
    assert metadata["is_live"] is False
    assert metadata["record_count"] == 500
    assert metadata["available_services"] == [
        "auth-service",
        "database-service",
        "order-service",
        "payment-api",
    ]
    assert metadata["service_record_counts"]["payment-api"] == 125
    assert metadata["timestamp_start"] == "2026-11-02 10:00:00"
    assert metadata["timestamp_end"] == "2026-11-02 12:04:00"
    assert metadata["has_evaluation_labels"] is True


def test_metrics_endpoint_validates_limit_and_service_name(
    auth_settings,
    auth_headers,
):
    with TestClient(
        create_app(settings=auth_settings, database=None),
        headers=auth_headers,
    ) as client:
        invalid_limit = client.get(
            "/api/v1/metrics",
            params={"service_name": "payment-api", "limit": 0},
        )
        blank_service = client.get(
            "/api/v1/metrics",
            params={"service_name": "   "},
        )

    assert invalid_limit.status_code == 422
    assert invalid_limit.headers["X-Request-ID"]
    assert blank_service.status_code == 422
    assert blank_service.headers["X-Request-ID"]
