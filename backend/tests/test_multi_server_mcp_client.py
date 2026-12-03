import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from mcp.client.stdio import StdioServerParameters

from app.mcp_client import server_config
from app.mcp_client import multi_server_client as mcp_client_module
from app.mcp_client.multi_server_client import MultiServerMCPClient


class FakeResult:
    isError = False

    def model_dump(self, **kwargs):
        return {
            "content": [{"type": "text", "text": "safe result"}],
        }


class FakeSession:
    def __init__(self, tool_names=(), fail_call=False, fail_resources=False):
        self.tool_names = tool_names
        self.fail_call = fail_call
        self.fail_resources = fail_resources
        self.called_with = None

    async def list_tools(self):
        return SimpleNamespace(
            tools=[SimpleNamespace(name=name) for name in self.tool_names]
        )

    async def list_resources(self):
        if self.fail_resources:
            raise RuntimeError("resource listing unavailable")
        return SimpleNamespace(resources=[])

    async def call_tool(self, name, arguments):
        if self.fail_call:
            raise RuntimeError("private-test-token leaked")
        self.called_with = (name, arguments)
        return FakeResult()


class FakeExitStack:
    def __init__(self):
        self.closed = False

    async def aclose(self):
        self.closed = True


def _client(server_names=("log", "metrics")):
    configs = {
        name: StdioServerParameters(command="python", args=["-m", name])
        for name in server_names
    }
    return MultiServerMCPClient(configs)


def test_server_configuration_uses_expected_modules_and_backend_directory():
    configs = server_config.load_server_config()

    assert set(configs) == {"log", "metrics", "prometheus", "grafana"}
    assert all(config.command for config in configs.values())
    assert all(config.cwd == str(server_config.BACKEND_ROOT) for config in configs.values())
    assert configs["log"].args == ["-m", "app.mcp_servers.log_mcp_server"]
    assert configs["metrics"].args == ["-m", "app.mcp_servers.metrics_mcp_server"]
    assert configs["prometheus"].args == ["-m", "app.mcp_servers.prometheus_mcp_server"]
    assert configs["grafana"].args == ["-m", "app.mcp_servers.grafana_mcp_server"]


@pytest.mark.asyncio
async def test_connects_to_multiple_servers_and_reuses_sessions(monkeypatch):
    client = _client()
    opened = []

    async def open_connection(name, config):
        opened.append(name)
        return FakeConnection(FakeSession(["read_data"]), FakeExitStack())

    monkeypatch.setattr(client, "_open_connection", open_connection)

    statuses = await client.connect_all()
    second = await client.connect_server("log")

    assert statuses["log"]["status"] == "connected"
    assert statuses["metrics"]["status"] == "connected"
    assert second == {"status": "connected"}
    assert opened == ["log", "metrics"]


@pytest.mark.asyncio
async def test_connect_all_initializes_servers_concurrently(monkeypatch):
    client = _client()
    started = []
    both_started = asyncio.Event()

    async def open_connection(name, config):
        started.append(name)
        if len(started) == 2:
            both_started.set()
        await asyncio.wait_for(both_started.wait(), timeout=0.1)
        return FakeConnection(FakeSession(["read_data"]), FakeExitStack())

    monkeypatch.setattr(client, "_open_connection", open_connection)

    statuses = await client.connect_all()

    assert set(started) == {"log", "metrics"}
    assert statuses["log"]["status"] == "connected"
    assert statuses["metrics"]["status"] == "connected"


@pytest.mark.asyncio
async def test_one_unavailable_server_does_not_stop_others(monkeypatch):
    client = _client()

    async def open_connection(name, config):
        if name == "log":
            raise RuntimeError("private-test-token")
        return FakeConnection(FakeSession(["metrics_tool"]), FakeExitStack())

    monkeypatch.setattr(client, "_open_connection", open_connection)

    statuses = await client.connect_all()

    assert statuses["log"]["status"] == "failed"
    assert "RuntimeError" in statuses["log"]["error"]
    assert "private-test-token" not in str(statuses)
    assert statuses["metrics"]["status"] == "connected"


@pytest.mark.asyncio
async def test_initialization_timeout_closes_stdio_contexts(monkeypatch):
    closed = []

    @asynccontextmanager
    async def fake_stdio_client(_config):
        try:
            yield object(), object()
        finally:
            closed.append("stdio")

    class HangingSession:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            closed.append("session")

        async def initialize(self):
            await asyncio.Event().wait()

    monkeypatch.setattr(mcp_client_module, "stdio_client", fake_stdio_client)
    monkeypatch.setattr(
        mcp_client_module, "ClientSession", lambda *_args: HangingSession()
    )
    monkeypatch.setattr(
        mcp_client_module, "INITIALIZE_TIMEOUT_SECONDS", 0.01
    )
    client = _client(("log",))

    with pytest.raises(TimeoutError):
        await client._open_connection("log", client.server_configs["log"])

    assert sorted(closed) == ["session", "stdio"]


@pytest.mark.asyncio
async def test_dynamic_tool_discovery_and_qualified_names(monkeypatch):
    client = _client()
    client.connections = {
        "log": FakeConnection(FakeSession(["get_recent_logs"]), FakeExitStack()),
        "metrics": FakeConnection(FakeSession(["get_latest_metrics"]), FakeExitStack()),
    }

    registry = await client.discover_all_tools()

    assert set(registry) == {"log__get_recent_logs", "metrics__get_latest_metrics"}
    assert registry["log__get_recent_logs"]["server_name"] == "log"
    assert registry["log__get_recent_logs"]["tool_name"] == "get_recent_logs"
    assert client.connection_status["log"]["tool_count"] == "1"


@pytest.mark.asyncio
async def test_same_tool_name_from_multiple_servers_does_not_collide():
    client = _client()
    client.connections = {
        "log": FakeConnection(FakeSession(["health"]), FakeExitStack()),
        "metrics": FakeConnection(FakeSession(["health"]), FakeExitStack()),
    }

    registry = await client.discover_all_tools()

    assert set(registry) == {"log__health", "metrics__health"}


@pytest.mark.asyncio
async def test_tool_invocation_uses_correct_server_session():
    client = _client()
    log_session = FakeSession(["same_name"])
    metrics_session = FakeSession(["same_name"])
    client.connections = {
        "log": FakeConnection(log_session, FakeExitStack()),
        "metrics": FakeConnection(metrics_session, FakeExitStack()),
    }
    await client.discover_all_tools()

    result = await client.call_qualified_tool(
        "metrics__same_name", {"limit": 1}
    )

    assert result["status"] == "success"
    assert metrics_session.called_with == ("same_name", {"limit": 1})
    assert log_session.called_with is None


@pytest.mark.asyncio
async def test_unknown_server_and_unknown_tool_are_reported():
    client = _client()

    unknown_server = await client.call_tool("missing", "tool")
    disconnected = await client.call_tool("log", "tool")

    client.connections["log"] = FakeConnection(FakeSession(), FakeExitStack())
    unknown_tool = await client.call_tool("log", "missing_tool")
    unknown_qualified = await client.call_qualified_tool("missing__tool")

    assert "Unknown MCP server" in unknown_server["error"]
    assert "not connected" in disconnected["error"]
    assert "Unknown tool" in unknown_tool["error"]
    assert "Unknown server-qualified" in unknown_qualified["error"]


@pytest.mark.asyncio
async def test_tool_execution_error_is_safe():
    client = _client()
    client.connections["log"] = FakeConnection(
        FakeSession(["failing_tool"], fail_call=True),
        FakeExitStack(),
    )
    await client.discover_all_tools()

    result = await client.call_tool("log", "failing_tool")

    assert result["status"] == "error"
    assert "RuntimeError" in result["error"]
    assert "private-test-token" not in str(result)


@pytest.mark.asyncio
async def test_graceful_cleanup_closes_each_session():
    client = _client()
    stacks = [FakeExitStack(), FakeExitStack()]
    client.connections = {
        "log": FakeConnection(FakeSession(), stacks[0]),
        "metrics": FakeConnection(FakeSession(), stacks[1]),
    }

    await client.close()

    assert all(stack.closed for stack in stacks)
    assert client.connections == {}
    assert client.tool_registry == {}
    assert all(status["status"] == "closed" for status in client.connection_status.values())


@pytest.mark.asyncio
async def test_resources_failure_does_not_discard_discovered_tools():
    client = _client(("log",))
    client.connections["log"] = FakeConnection(
        FakeSession(["get_recent_logs"], fail_resources=True),
        FakeExitStack(),
    )

    registry = await client.discover_all_tools()

    assert "log__get_recent_logs" in registry
    assert client.connections["log"].resources == []
    assert client.connection_status["log"]["status"] == "connected"


@pytest.mark.asyncio
async def test_tool_discovery_timeout_isolated_to_slow_server(monkeypatch):
    class SlowSession(FakeSession):
        async def list_tools(self):
            await asyncio.Event().wait()

    client = _client()
    client.connections = {
        "log": FakeConnection(FakeSession(["get_recent_logs"]), FakeExitStack()),
        "metrics": FakeConnection(SlowSession(), FakeExitStack()),
    }
    monkeypatch.setattr(
        mcp_client_module, "TOOL_DISCOVERY_TIMEOUT_SECONDS", 0.01
    )

    registry = await client.discover_all_tools()

    assert "log__get_recent_logs" in registry
    assert "metrics__" not in str(registry)
    assert client.connection_status["log"]["status"] == "connected"
    assert client.connection_status["metrics"]["status"] == "discovery_failed"
    assert "TimeoutError" in client.connection_status["metrics"]["error"]


@pytest.mark.asyncio
async def test_configured_secrets_are_redacted_from_tool_result(monkeypatch):
    monkeypatch.setenv("GRAFANA_SERVICE_ACCOUNT_TOKEN", "private-test-token")
    client = _client(("grafana",))
    session = FakeSession(["secret_tool"])

    class SecretResult(FakeResult):
        def model_dump(self, **kwargs):
            return {"content": [{"type": "text", "text": "private-test-token"}]}

    async def call_tool(name, arguments):
        return SecretResult()

    session.call_tool = call_tool
    client.connections["grafana"] = FakeConnection(session, FakeExitStack())
    await client.discover_all_tools()

    result = await client.call_tool("grafana", "secret_tool")

    assert "private-test-token" not in str(result)
    assert "[redacted]" in str(result)


class FakeConnection:
    def __init__(self, session, exit_stack):
        self.session = session
        self.exit_stack = exit_stack
        self.tools = {}
        self.resources = []
