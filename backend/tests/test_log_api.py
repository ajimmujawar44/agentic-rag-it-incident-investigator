from fastapi.testclient import TestClient

from app.api.routes import log_routes
from app.main import create_app


def test_log_endpoint_returns_real_processed_records(auth_settings, auth_headers):
    with TestClient(
        create_app(settings=auth_settings, database=None),
        headers=auth_headers,
    ) as client:
        response = client.get(
            "/api/v1/logs",
            params={"service": "payment-api", "level": "INFO", "limit": 2},
            headers={"X-Request-ID": "log-source-test"},
        )

    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == "log-source-test"
    records = response.json()
    assert len(records) == 2
    assert all(record["service"] == "payment-api" for record in records)
    assert all(record["level"] == "INFO" for record in records)
    assert all(record["source"] == "payment_api_logs.csv" for record in records)
    assert records[0]["timestamp"] >= records[1]["timestamp"]
    assert records[0]["message"]


def test_log_endpoint_applies_service_level_search_and_time_filters(
    monkeypatch,
    auth_settings,
    auth_headers,
):
    source_records = (
        {
            "timestamp": "2026-10-01T10:00:00+00:00",
            "level": "WARN",
            "event": "payment_timeout",
            "error_message": "Gateway timed out",
            "http_status": "504",
            "source_dataset": "data/logs/processed/payment_api_logs.csv",
        },
        {
            "timestamp": "2026-10-01T09:00:00+00:00",
            "level": "INFO",
            "event": "payment_timeout",
            "source_dataset": "data/logs/processed/payment_api_logs.csv",
        },
        {
            "Time": "Sun Dec 04 04:47:44 2005",
            "Level": "error",
            "Content": "worker failed",
            "source_dataset": "data/logs/processed/Apache_log.csv",
        },
    )
    monkeypatch.setattr(log_routes, "_load_processed_logs", lambda: source_records)

    with TestClient(
        create_app(settings=auth_settings, database=None),
        headers=auth_headers,
    ) as client:
        response = client.get(
            "/api/v1/logs",
            params={
                "service": "payment-api",
                "level": "WARNING",
                "search": "timed out",
                "from": "2026-10-01T09:30:00Z",
                "to": "2026-10-01T10:30:00Z",
            },
        )

    assert response.status_code == 200
    assert response.json() == [
        {
            "timestamp": "2026-10-01T10:00:00+00:00",
            "level": "WARNING",
            "service": "payment-api",
            "message": "payment_timeout · Gateway timed out · HTTP 504",
            "source": "payment_api_logs.csv",
        }
    ]


def test_log_endpoint_supports_apache_records_and_rejects_inverted_time_window(
    monkeypatch,
    auth_settings,
    auth_headers,
):
    source_records = (
        {
            "Time": "Sun Dec 04 04:47:44 2005",
            "Level": "error",
            "Content": "workerEnv.init() in error state",
            "source_dataset": "data/logs/processed/Apache_log.csv",
        },
    )
    monkeypatch.setattr(log_routes, "_load_processed_logs", lambda: source_records)

    with TestClient(
        create_app(settings=auth_settings, database=None),
        headers=auth_headers,
    ) as client:
        apache = client.get(
            "/api/v1/logs",
            params={"service": "Apache", "level": "ERROR"},
        )
        inverted_window = client.get(
            "/api/v1/logs",
            params={
                "from": "2026-10-02T00:00:00Z",
                "to": "2026-10-01T00:00:00Z",
            },
        )

    assert apache.status_code == 200
    assert apache.json()[0]["message"] == "workerEnv.init() in error state"
    assert inverted_window.status_code == 422
