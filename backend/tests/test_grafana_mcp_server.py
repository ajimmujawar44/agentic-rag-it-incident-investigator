import json

import httpx
import pytest
from mcp.server.fastmcp import FastMCP
from mcp.types import CallToolResult

from app.agents.specialist_common import call_tool
from app.mcp_client.multi_server_client import MultiServerMCPClient
from app.mcp_servers import grafana_mcp_server as server


class FakeResponse:
    def __init__(self, status_code=200, payload=None, headers=None):
        self.status_code = status_code
        self.payload = payload
        self.headers = headers or {}

    def json(self):
        if isinstance(self.payload, Exception):
            raise self.payload
        return self.payload


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setenv("GRAFANA_URL", "https://grafana.example")
    monkeypatch.setenv("GRAFANA_SERVICE_ACCOUNT_TOKEN", "private-test-token")


def _install_response(monkeypatch, response):
    def fake_get(url, params, headers, timeout):
        assert headers == {"Authorization": "Bearer private-test-token"}
        assert timeout == server.HTTP_TIMEOUT_SECONDS
        return response

    monkeypatch.setattr(server.httpx, "get", fake_get)


def _assert_collection_result(result, expected):
    assert isinstance(result, CallToolResult)
    assert result.structuredContent == {"result": expected}
    assert len(result.content) == 1
    assert json.loads(result.content[0].text) == expected


def test_successful_dashboard_listing(configured, monkeypatch):
    _install_response(
        monkeypatch,
        FakeResponse(
            payload=[
                {
                    "uid": "overview",
                    "title": "Service Overview",
                    "url": "/d/overview/service-overview",
                    "folderTitle": "Operations",
                    "type": "dash-db",
                    "extra": "not returned",
                }
            ]
        ),
    )

    expected = [
        {
            "uid": "overview",
            "title": "Service Overview",
            "url": "/d/overview/service-overview",
            "folderTitle": "Operations",
            "type": "dash-db",
        }
    ]
    _assert_collection_result(server.list_dashboards(), expected)


def test_successful_dashboard_search(configured, monkeypatch):
    def fake_get(url, params, headers, timeout):
        assert url == "https://grafana.example/api/search"
        assert params == {"type": "dash-db", "query": "latency"}
        return FakeResponse(payload=[])

    monkeypatch.setattr(server.httpx, "get", fake_get)

    _assert_collection_result(server.search_dashboards(" latency "), [])


def test_successful_dashboard_retrieval(configured, monkeypatch):
    payload = {
        "dashboard": {
            "id": 42,
            "uid": "overview",
            "title": "Service Overview",
            "description": "Service health",
            "panels": [{"id": 1, "datasource": {"uid": "prometheus"}}],
            "templating": {"list": []},
        },
        "meta": {"folderTitle": "Operations"},
    }

    def fake_get(url, params, headers, timeout):
        assert url == "https://grafana.example/api/dashboards/uid/overview"
        assert params is None
        return FakeResponse(payload=payload)

    monkeypatch.setattr(server.httpx, "get", fake_get)

    assert server.get_dashboard("overview") == payload


def test_successful_alert_rule_retrieval(configured, monkeypatch):
    payload = [
        {
            "uid": "high-latency",
            "title": "High latency",
            "condition": "A",
            "labels": {"severity": "warning"},
            "annotations": {"summary": "Latency is high"},
            "folderUID": "ops",
            "for": "5m",
        }
    ]
    _install_response(monkeypatch, FakeResponse(payload=payload))

    _assert_collection_result(server.list_alert_rules(), payload)


def test_successful_alert_instance_retrieval(configured, monkeypatch):
    payload = [
        {
            "labels": {"alertname": "HighLatency"},
            "annotations": {"summary": "Latency is high"},
            "status": {"state": "active"},
            "startsAt": "2026-11-05T10:00:00Z",
            "fingerprint": "abc123",
        }
    ]
    _install_response(monkeypatch, FakeResponse(payload=payload))

    _assert_collection_result(server.get_alert_instances(), payload)


def test_successful_grafana_health_check(configured, monkeypatch):
    _install_response(
        monkeypatch,
        FakeResponse(
            payload={
                "database": "ok",
                "version": "11.2.0",
                "commit": "abc123",
                "secret": "do not return",
            }
        ),
    )

    result = server.get_grafana_health()

    assert result == {
        "status": "success",
        "connected": True,
        "database": "ok",
        "version": "11.2.0",
        "commit": "abc123",
    }


def test_missing_configuration_is_reported(monkeypatch):
    monkeypatch.delenv("GRAFANA_URL", raising=False)
    monkeypatch.delenv("GRAFANA_SERVICE_ACCOUNT_TOKEN", raising=False)
    monkeypatch.setattr(
        server.httpx,
        "get",
        lambda *args, **kwargs: pytest.fail("HTTP should not be called"),
    )

    assert server.list_dashboards() == {
        "status": "error",
        "error": "GRAFANA_URL is not configured.",
    }
    assert server.get_grafana_health()["connected"] is False


@pytest.mark.parametrize(
    ("status_code", "message"),
    [
        (401, "authentication failed (HTTP 401)"),
        (403, "authorization failed (HTTP 403)"),
        (404, "not found (HTTP 404)"),
        (429, "rate limit exceeded (HTTP 429)"),
        (500, "HTTP 500"),
    ],
)
def test_http_errors_are_safe(configured, monkeypatch, status_code, message):
    _install_response(
        monkeypatch,
        FakeResponse(
            status_code=status_code,
            payload={"error": "contains private-test-token"},
            headers={"Retry-After": "30"},
        ),
    )

    result = server.list_dashboards()

    assert result["status"] == "error"
    assert message in result["error"]
    assert "private-test-token" not in json.dumps(result)
    if status_code == 429:
        assert result["retry_after"] == "30"


def test_dashboard_not_found_error(configured, monkeypatch):
    _install_response(monkeypatch, FakeResponse(status_code=404))

    assert server.get_dashboard("missing") == {
        "status": "error",
        "error": "Grafana resource or API endpoint was not found (HTTP 404).",
        "http_status": 404,
    }


def test_connection_timeout_is_reported(configured, monkeypatch):
    def timeout(*args, **kwargs):
        request = httpx.Request("GET", "https://grafana.example")
        raise httpx.ReadTimeout("private-test-token timeout", request=request)

    monkeypatch.setattr(server.httpx, "get", timeout)

    assert server.list_dashboards() == {
        "status": "error",
        "error": "Connection to Grafana timed out.",
    }


@pytest.mark.parametrize(
    ("payload", "operation"),
    [
        ({"bad": "shape"}, "dashboards"),
        ({"dashboard": []}, "dashboard"),
        ({"not_alert_rules": []}, "alert-rules"),
        ({"not_alerts": []}, "alert-instances"),
        ([], "health"),
    ],
)
def test_malformed_api_responses_are_reported(
    configured, monkeypatch, payload, operation
):
    _install_response(monkeypatch, FakeResponse(payload=payload))
    result = {
        "dashboards": server.list_dashboards,
        "dashboard": lambda: server.get_dashboard("uid"),
        "alert-rules": server.list_alert_rules,
        "alert-instances": server.get_alert_instances,
        "health": server.get_grafana_health,
    }[operation]()

    if operation == "health":
        assert result["connected"] is False
    else:
        assert result["status"] == "error"
    assert "invalid" in json.dumps(result).lower()


def test_token_is_never_exposed_in_outputs_or_api_error(configured, monkeypatch):
    _install_response(
        monkeypatch,
        FakeResponse(
            payload={"error": "private-test-token leaked by upstream"}
        ),
    )

    result = server.list_dashboards()

    assert "private-test-token" not in json.dumps(result)
    assert "private-test-token" not in server.available_grafana()


def test_token_is_redacted_from_successful_api_payload(configured, monkeypatch):
    _install_response(
        monkeypatch,
        FakeResponse(
            payload=[
                {
                    "uid": "dashboard",
                    "title": "private-test-token",
                    "url": "/dashboard",
                    "folderTitle": "Operations",
                    "type": "dash-db",
                }
            ]
        ),
    )

    result = server.list_dashboards()

    _assert_collection_result(
        result,
        [
            {
                "uid": "dashboard",
                "title": "[redacted]",
                "url": "/dashboard",
                "folderTitle": "Operations",
                "type": "dash-db",
            }
        ],
    )
    assert "private-test-token" not in json.dumps(
        result.model_dump(mode="json")
    )


def test_empty_dashboard_search_and_alert_results(configured, monkeypatch):
    _install_response(monkeypatch, FakeResponse(payload=[]))

    _assert_collection_result(server.list_dashboards(), [])
    _assert_collection_result(server.search_dashboards("latency"), [])
    _assert_collection_result(server.list_alert_rules(), [])
    _assert_collection_result(server.get_alert_instances(), [])


@pytest.mark.asyncio
@pytest.mark.parametrize("records", [[], [{"uid": "dashboard-1"}]])
async def test_collection_result_survives_mcp_serialization(records):
    result = server._collection_result(records)
    wrapped = MultiServerMCPClient._format_tool_result(
        "grafana", "search_dashboards", result
    )

    class Tool:
        async def ainvoke(self, _arguments):
            return wrapped

    payload, error = await call_tool(
        {"search_dashboards": Tool()},
        "search_dashboards",
        {"query": "latency"},
    )

    assert error is None
    assert payload == records


def test_tool_and_resource_registration(configured):
    assert isinstance(server.mcp, FastMCP)
    assert {
        tool.name for tool in server.mcp._tool_manager.list_tools()
    } == set(server.GRAFANA_TOOLS)
    assert [
        str(resource.uri)
        for resource in server.mcp._resource_manager.list_resources()
    ] == ["grafana://available"]
    resource = json.loads(server.available_grafana())
    assert resource["connection_configured"] is True
    assert resource["authentication"] == {
        "service_account_token_configured": True,
        "mode": "bearer",
    }
