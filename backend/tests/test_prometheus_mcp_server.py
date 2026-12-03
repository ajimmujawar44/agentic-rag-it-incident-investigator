import json

import httpx
import pytest
from mcp.server.fastmcp import FastMCP

from app.mcp_servers import prometheus_mcp_server as server
from app.mcp_servers import validate_prometheus_connection as diagnostic


class FakeResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self.payload = payload

    def json(self):
        if isinstance(self.payload, Exception):
            raise self.payload
        return self.payload


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setenv("PROMETHEUS_URL", "http://prometheus.example")
    monkeypatch.setenv("PROMETHEUS_BEARER_TOKEN", "")
    monkeypatch.delenv("PROMETHEUS_USERNAME", raising=False)


def test_successful_instant_query(configured, monkeypatch):
    response = FakeResponse(
        payload={
            "status": "success",
            "data": {"resultType": "vector", "result": [{"value": [1, "2"]}]},
        }
    )

    def fake_get(url, params, headers, auth, timeout):
        assert url == "http://prometheus.example/api/v1/query"
        assert params == {"query": "up"}
        assert headers == {}
        assert auth is None
        assert timeout == server.HTTP_TIMEOUT_SECONDS
        return response

    monkeypatch.setattr(server.httpx, "get", fake_get)

    assert server.query_prometheus("up") == response.payload


def test_successful_range_query(configured, monkeypatch):
    payload = {
        "status": "success",
        "data": {"resultType": "matrix", "result": [{"values": []}]},
    }
    monkeypatch.setattr(server.httpx, "get", lambda *args, **kwargs: FakeResponse(payload=payload))

    result = server.query_prometheus_range(
        "up", "100", "160", "15s"
    )

    assert result == payload


def test_successful_target_retrieval(configured, monkeypatch):
    payload = {
        "status": "success",
        "data": {
            "activeTargets": [
                {
                    "health": "up",
                    "scrapeUrl": "http://localhost:9090/metrics",
                    "lastScrape": "2026-11-05T10:00:00Z",
                    "lastScrapeDuration": 0.01,
                    "lastError": "",
                }
            ],
            "droppedTargets": [],
        },
    }
    monkeypatch.setattr(server.httpx, "get", lambda *args, **kwargs: FakeResponse(payload=payload))

    assert server.get_prometheus_targets() == payload


def test_successful_alert_retrieval(configured, monkeypatch):
    payload = {
        "status": "success",
        "data": {
            "alerts": [
                {
                    "labels": {"alertname": "InstanceDown"},
                    "annotations": {"summary": "Target is down"},
                    "state": "firing",
                    "activeAt": "2026-11-05T10:00:00Z",
                }
            ]
        },
    }
    monkeypatch.setattr(server.httpx, "get", lambda *args, **kwargs: FakeResponse(payload=payload))

    assert server.get_prometheus_alerts() == payload


def test_successful_health_check(configured, monkeypatch):
    monkeypatch.setattr(
        server.httpx,
        "get",
        lambda *args, **kwargs: FakeResponse(
            payload={"status": "success", "data": {"version": "2.54.1"}}
        ),
    )

    assert server.get_prometheus_health() == {
        "status": "success",
        "connected": True,
        "version": "2.54.1",
    }


def test_missing_prometheus_url_is_reported_without_request(monkeypatch):
    monkeypatch.delenv("PROMETHEUS_URL", raising=False)
    monkeypatch.setattr(
        server.httpx,
        "get",
        lambda *args, **kwargs: pytest.fail("HTTP should not be called"),
    )

    result = server.query_prometheus("up")

    assert result == {
        "status": "error",
        "error": "PROMETHEUS_URL is not configured.",
    }
    assert server.get_prometheus_health()["connected"] is False


def test_authentication_failure_has_safe_error(configured, monkeypatch):
    monkeypatch.setenv("PROMETHEUS_BEARER_TOKEN", "private-test-token")
    monkeypatch.setattr(
        server.httpx,
        "get",
        lambda *args, **kwargs: FakeResponse(status_code=401),
    )

    result = server.query_prometheus("up")

    assert "authentication failed" in result["error"]
    assert "private-test-token" not in json.dumps(result)


def test_bearer_token_is_sent_but_never_returned(configured, monkeypatch):
    token = "private-test-token"
    monkeypatch.setenv("PROMETHEUS_BEARER_TOKEN", token)

    def fake_get(url, params, headers, auth, timeout):
        assert headers == {"Authorization": f"Bearer {token}"}
        assert auth is None
        return FakeResponse(
            payload={"status": "success", "data": {"version": "2.54.1"}}
        )

    monkeypatch.setattr(server.httpx, "get", fake_get)
    result = server.get_prometheus_health()

    assert token not in json.dumps(result)
    assert token not in server.available_prometheus()


def test_connection_timeout_is_reported(configured, monkeypatch):
    def timeout(*args, **kwargs):
        request = httpx.Request("GET", "http://prometheus.example")
        raise httpx.ReadTimeout("timed out", request=request)

    monkeypatch.setattr(server.httpx, "get", timeout)

    assert server.query_prometheus("up") == {
        "status": "error",
        "error": "Connection to Prometheus timed out.",
    }


def test_connection_error_is_reported_without_request_details(configured, monkeypatch):
    def connection_error(*args, **kwargs):
        request = httpx.Request("GET", "http://prometheus.example")
        raise httpx.ConnectError("connection refused", request=request)

    monkeypatch.setattr(server.httpx, "get", connection_error)

    result = server.query_prometheus("up")

    assert result == {
        "status": "error",
        "error": "Could not connect to Prometheus.",
    }


def test_http_error_is_reported_without_response_body(configured, monkeypatch):
    monkeypatch.setattr(
        server.httpx,
        "get",
        lambda *args, **kwargs: FakeResponse(status_code=503),
    )

    assert server.query_prometheus("up") == {
        "status": "error",
        "error": "Prometheus returned HTTP 503.",
    }


def test_forbidden_response_is_distinguished_from_authentication_failure(
    configured, monkeypatch
):
    monkeypatch.setattr(
        server.httpx,
        "get",
        lambda *args, **kwargs: FakeResponse(status_code=403),
    )

    result = server.query_prometheus("up")

    assert "authorization failed (HTTP 403)" in result["error"]
    assert "may lack permission" in result["error"]


def test_basic_auth_uses_configured_username_and_token(configured, monkeypatch):
    username = "prometheus-instance"
    token = "private-test-token"
    monkeypatch.setenv("PROMETHEUS_USERNAME", username)
    monkeypatch.setenv("PROMETHEUS_BEARER_TOKEN", token)

    def fake_get(url, params, headers, auth, timeout):
        assert headers == {}
        assert isinstance(auth, httpx.BasicAuth)
        return FakeResponse(
            payload={"status": "success", "data": {"version": "2.54.1"}}
        )

    monkeypatch.setattr(server.httpx, "get", fake_get)

    result = server.get_prometheus_health()

    assert result["connected"] is True
    assert token not in json.dumps(result)


def test_promql_api_error_is_reported(configured, monkeypatch):
    monkeypatch.setattr(
        server.httpx,
        "get",
        lambda *args, **kwargs: FakeResponse(
            payload={
                "status": "error",
                "errorType": "bad_data",
                "error": "invalid parameter 'query': parse error",
            }
        ),
    )

    result = server.query_prometheus("up{")

    assert result["status"] == "error"
    assert "parse error" in result["error"]


@pytest.mark.parametrize(
    "payload",
    [
        [],
        {"status": "success"},
        {"status": "success", "data": []},
        {"status": "unexpected", "data": {}},
    ],
)
def test_invalid_api_response_is_reported(configured, monkeypatch, payload):
    monkeypatch.setattr(
        server.httpx,
        "get",
        lambda *args, **kwargs: FakeResponse(payload=payload),
    )

    result = server.query_prometheus("up")

    assert result["status"] == "error"
    assert "invalid" in result["error"]


def test_invalid_json_response_is_reported(configured, monkeypatch):
    monkeypatch.setattr(
        server.httpx,
        "get",
        lambda *args, **kwargs: FakeResponse(
            payload=ValueError("not JSON")
        ),
    )

    assert server.query_prometheus("up") == {
        "status": "error",
        "error": "Prometheus returned invalid JSON.",
    }


def test_api_error_cannot_echo_bearer_token(configured, monkeypatch):
    token = "private-test-token"
    monkeypatch.setenv("PROMETHEUS_BEARER_TOKEN", token)
    monkeypatch.setattr(
        server.httpx,
        "get",
        lambda *args, **kwargs: FakeResponse(
            payload={
                "status": "error",
                "error": f"rejected {token}",
            }
        ),
    )

    result = server.query_prometheus("up")

    assert token not in json.dumps(result)
    assert "[redacted]" in result["error"]


def test_range_query_validates_bounds_and_step(configured, monkeypatch):
    monkeypatch.setattr(
        server.httpx,
        "get",
        lambda *args, **kwargs: pytest.fail("Invalid range should not call HTTP"),
    )

    assert "end must be later" in server.query_prometheus_range(
        "up", "200", "100", "15s"
    )["error"]
    assert "step must be a positive" in server.query_prometheus_range(
        "up", "100", "200", "0s"
    )["error"]


def test_invalid_prometheus_url_is_reported_without_request(monkeypatch):
    monkeypatch.setenv("PROMETHEUS_URL", "file:///etc/passwd")
    monkeypatch.setattr(
        server.httpx,
        "get",
        lambda *args, **kwargs: pytest.fail("Invalid URL should not call HTTP"),
    )

    assert server.query_prometheus("up") == {
        "status": "error",
        "error": (
            "PROMETHEUS_URL must be an HTTP(S) URL without credentials, "
            "query parameters, or a fragment."
        ),
    }


def test_mcp_tools_resource_and_safe_configuration_metadata(configured):
    assert isinstance(server.mcp, FastMCP)
    assert {
        tool.name for tool in server.mcp._tool_manager.list_tools()
    } == set(server.PROMETHEUS_TOOLS)
    assert [
        str(resource.uri)
        for resource in server.mcp._resource_manager.list_resources()
    ] == ["prometheus://available"]

    resource = json.loads(server.available_prometheus())
    assert resource["connection_configured"] is True
    assert resource["url_configured"] is True
    assert resource["authentication"] == {
        "bearer_token_configured": False,
        "username_configured": False,
        "mode": "none",
    }
    assert "/api/v1/query_range" in resource["supported_operations"]
    assert "prometheus.example" not in json.dumps(resource)
    assert "private-test-token" not in json.dumps(resource)


def test_diagnostic_response_validation_and_empty_results():
    valid, details = diagnostic._instant_query(
        {
            "result": [
                {"value": [1, "1"]},
                {"value": [2, "0"]},
            ]
        }
    )
    assert valid is True
    assert details["series_count"] == 2
    assert details["up_targets"] == 1
    assert details["down_targets"] == 1

    assert diagnostic._instant_query({"result": []}) == (
        True,
        {
            "series_count": 0,
            "up_targets": 0,
            "down_targets": 0,
            "up_value_meaning": "1 means target is up; 0 means target is down.",
        },
    )
    assert diagnostic._range_query({"result": []}) == (
        True,
        {"series_count": 0},
    )
    assert diagnostic._targets(
        {"activeTargets": [], "droppedTargets": []}
    ) == (
        True,
        {"target_count": 0, "dropped_target_count": 0},
    )
    assert diagnostic._alerts({"alerts": []}) == (
        True,
        {"active_alert_count": 0},
    )


def test_resource_reports_missing_url_and_auth_status(monkeypatch):
    monkeypatch.delenv("PROMETHEUS_URL", raising=False)
    monkeypatch.setenv("PROMETHEUS_BEARER_TOKEN", "private-test-token")

    resource = json.loads(server.available_prometheus())

    assert resource["connection_configured"] is False
    assert resource["url_configured"] is False
    assert resource["authentication"]["bearer_token_configured"] is True
    assert "private-test-token" not in json.dumps(resource)
