import asyncio
from types import SimpleNamespace

import pytest

from app.mcp_client import status_service
from app.mcp_client.status_service import MCPStatusService


class FakeMCPClient:
    instances = []
    active_connections = 0
    max_active_connections = 0

    def __init__(self, server_configs):
        self.server_configs = server_configs
        self.connections = {}
        self.connection_status = {
            name: {"status": "not_connected"}
            for name in server_configs
        }
        self.closed = False
        self.__class__.instances.append(self)

    async def connect_server(self, server_name):
        self.__class__.active_connections += 1
        self.__class__.max_active_connections = max(
            self.__class__.max_active_connections,
            self.__class__.active_connections,
        )
        await asyncio.sleep(0.01)
        self.__class__.active_connections -= 1
        if server_name == "offline":
            self.connection_status[server_name] = {
                "status": "failed",
                "error": (
                    "Could not connect to offline MCP server (TimeoutError)."
                ),
            }
            return {"status": "error", **self.connection_status[server_name]}
        self.connection_status[server_name] = {"status": "connected"}
        self.connections[server_name] = SimpleNamespace(
            tools={},
            resources=[],
            resource_error=None,
        )
        return {"status": "connected"}

    async def discover_all_tools(self):
        for server_name, connection in self.connections.items():
            connection.tools = {
                "read_status": SimpleNamespace(
                    name="read_status",
                    description="Read actual server status.",
                    inputSchema={
                        "type": "object",
                        "properties": {"limit": {"type": "integer"}},
                    },
                )
            }
            self.connection_status[server_name] = {
                "status": "connected",
                "tool_count": "1",
                "resource_count": "0",
            }
        return {}

    async def close(self):
        self.closed = True


@pytest.fixture
def install_fake_clients(monkeypatch):
    FakeMCPClient.instances = []
    FakeMCPClient.active_connections = 0
    FakeMCPClient.max_active_connections = 0
    monkeypatch.setattr(status_service, "MultiServerMCPClient", FakeMCPClient)
    monkeypatch.setattr(
        status_service,
        "SERVER_CONFIGS",
        {
            "log": object(),
            "metrics": object(),
            "offline": object(),
        },
    )
    return FakeMCPClient


@pytest.mark.asyncio
async def test_server_status_cache_reuses_snapshot_and_force_refreshes(
    install_fake_clients,
):
    service = MCPStatusService()

    first = await service.get_server_status("log")
    cached = await service.get_server_status("log")
    refreshed = await service.get_server_status("log", refresh=True)

    assert first.status == "connected"
    assert first.cached is False
    assert first.tools[0].input_schema["properties"]["limit"]["type"] == "integer"
    assert cached.cached is True
    assert refreshed.cached is False
    assert len(install_fake_clients.instances) == 2
    assert all(client.closed for client in install_fake_clients.instances)


@pytest.mark.asyncio
async def test_all_server_probes_run_concurrently_and_failures_are_isolated(
    install_fake_clients,
):
    service = MCPStatusService()

    statuses = await service.get_all_statuses()

    assert install_fake_clients.max_active_connections == 3
    assert {status.name: status.status for status in statuses} == {
        "log": "connected",
        "metrics": "connected",
        "offline": "failed",
    }
    offline = next(status for status in statuses if status.name == "offline")
    assert "TimeoutError" in offline.error
    assert all(
        client.closed
        for client in install_fake_clients.instances
    )
