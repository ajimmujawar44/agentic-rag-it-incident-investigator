from fastapi.testclient import TestClient

from app.main import create_app
from app.mcp_client.status_service import MCPStatusService
from app.schemas.mcp import MCPServerConfiguration, MCPServerStatus, MCPToolStatus


class FakeStatusService:
    def configured_servers(self):
        return [
            MCPServerConfiguration(name="log", transport="stdio"),
            MCPServerConfiguration(name="prometheus", transport="stdio"),
        ]

    async def get_server_status(self, server_name, *, refresh=False):
        if server_name != "log":
            raise KeyError(server_name)
        return MCPServerStatus(
            name="log",
            status="connected",
            transport="stdio",
            tools=[
                MCPToolStatus(
                    name="search_logs",
                    description="Search application logs.",
                    input_schema={
                        "type": "object",
                        "properties": {"service_name": {"type": "string"}},
                        "required": ["service_name"],
                    },
                )
            ],
            resource_count=1,
            checked_at="2026-12-02T10:00:00Z",
            cached=not refresh,
        )

    async def get_all_statuses(self):
        return [
            await self.get_server_status("log"),
            MCPServerStatus(
                name="prometheus",
                status="failed",
                transport="stdio",
                error="Could not connect to prometheus MCP server (RuntimeError).",
            ),
        ]


def _client(auth_settings, auth_headers):
    app = create_app(settings=auth_settings, database=None)
    app.state.mcp_status_service = FakeStatusService()
    return TestClient(app, headers=auth_headers)


def test_configured_servers_return_without_waiting_for_discovery(
    auth_settings,
    auth_headers,
):
    with _client(auth_settings, auth_headers) as client:
        response = client.get("/api/v1/mcp/servers")

    assert response.status_code == 200
    assert response.json() == {
        "servers": [
            {"name": "log", "transport": "stdio"},
            {"name": "prometheus", "transport": "stdio"},
        ]
    }


def test_individual_status_returns_actual_schema_and_cache_metadata(
    auth_settings,
    auth_headers,
):
    with _client(auth_settings, auth_headers) as client:
        response = client.get(
            "/api/v1/mcp/status/log",
            headers={
                **auth_headers,
                "X-Request-ID": "mcp-status-log",
            },
        )

    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == "mcp-status-log"
    payload = response.json()
    assert payload["name"] == "log"
    assert payload["status"] == "connected"
    assert payload["cached"] is True
    assert payload["tools"][0] == {
        "name": "search_logs",
        "description": "Search application logs.",
        "input_schema": {
            "type": "object",
            "properties": {"service_name": {"type": "string"}},
            "required": ["service_name"],
        },
    }


def test_individual_status_rejects_unconfigured_server(
    auth_settings,
    auth_headers,
):
    with _client(auth_settings, auth_headers) as client:
        response = client.get("/api/v1/mcp/status/unknown")

    assert response.status_code == 404
    assert response.json()["detail"] == "The requested resource was not found."


def test_combined_status_keeps_failed_server_details(
    auth_settings,
    auth_headers,
):
    with _client(auth_settings, auth_headers) as client:
        response = client.get("/api/v1/mcp/status")

    assert response.status_code == 200
    servers = response.json()["servers"]
    assert [server["name"] for server in servers] == ["log", "prometheus"]
    assert servers[0]["status"] == "connected"
    assert servers[1]["status"] == "failed"
    assert "Could not connect" in servers[1]["error"]
