from types import SimpleNamespace

import pytest
from langchain_core.tools import StructuredTool
from pydantic import ValidationError

from app.mcp_client.langchain_adapter import (
    MCPToLangChainAdapter,
    get_langchain_tools,
)


class FakeMCPClient:
    def __init__(self, registry):
        self.registry = registry
        self.calls = []
        self.call_result = {
            "status": "success",
            "result": {"value": "actual MCP result"},
        }

    async def discover_all_tools(self):
        return self.registry

    async def call_tool(self, server_name, tool_name, arguments):
        self.calls.append((server_name, tool_name, arguments))
        return self.call_result


def _entry(server_name, tool_name, properties=None, required=None, description=""):
    schema = {
        "type": "object",
        "properties": properties or {},
        "required": required or [],
    }
    return {
        "server_name": server_name,
        "tool_name": tool_name,
        "tool": SimpleNamespace(
            name=tool_name,
            description=description,
            inputSchema=schema,
        ),
    }


@pytest.mark.asyncio
async def test_dynamic_discovery_and_tool_conversion():
    client = FakeMCPClient(
        {
            "log__search_logs": _entry(
                "log",
                "search_logs",
                {"keyword": {"type": "string", "description": "Text to search"}},
                ["keyword"],
                "Search processed logs",
            )
        }
    )

    tools = await get_langchain_tools(client)

    assert len(tools) == 1
    assert isinstance(tools[0], StructuredTool)
    assert tools[0].name == "log__search_logs"
    assert tools[0].description == "Search processed logs"
    assert (
        tools[0].args_schema["properties"]["keyword"]["description"]
        == "Text to search"
    )


@pytest.mark.asyncio
async def test_required_and_optional_fields_preserve_schema():
    client = FakeMCPClient(
        {
            "prometheus__query_prometheus": _entry(
                "prometheus",
                "query_prometheus",
                {
                    "query": {"type": "string", "description": "PromQL"},
                    "time": {"type": ["string", "null"], "description": "Evaluation time"},
                    "limit": {"type": "integer", "default": 10},
                },
                ["query"],
            )
        }
    )

    tool = (await get_langchain_tools(client))[0]
    fields = tool.args_schema

    assert fields["required"] == ["query"]
    assert fields["properties"]["query"]["description"] == "PromQL"
    assert tool.metadata["input_schema"]["required"] == ["query"]


@pytest.mark.asyncio
async def test_empty_input_schema_is_supported():
    client = FakeMCPClient({"grafana__get_health": _entry("grafana", "get_health")})
    tool = (await get_langchain_tools(client))[0]

    assert tool.args_schema["properties"] == {}
    assert await tool.ainvoke({}) == client.call_result
    assert client.calls == [("grafana", "get_health", {})]


@pytest.mark.asyncio
async def test_qualified_names_prevent_tool_name_collisions():
    client = FakeMCPClient(
        {
            "log__get_summary": _entry("log", "get_summary"),
            "metrics__get_summary": _entry("metrics", "get_summary"),
        }
    )

    tools = await get_langchain_tools(client)

    assert {tool.name for tool in tools} == {
        "log__get_summary",
        "metrics__get_summary",
    }


@pytest.mark.asyncio
async def test_tool_execution_routes_to_associated_server():
    client = FakeMCPClient(
        {
            "metrics__get_metrics_by_service": _entry(
                "metrics",
                "get_metrics_by_service",
                {
                    "service_name": {"type": "string"},
                    "limit": {"type": "integer"},
                },
                ["service_name"],
            )
        }
    )
    tool = (await MCPToLangChainAdapter(client).get_langchain_tools())[0]

    result = await tool.ainvoke({"service_name": "payments", "limit": 2})

    assert result == client.call_result
    assert client.calls == [
        ("metrics", "get_metrics_by_service", {"service_name": "payments", "limit": 2})
    ]


@pytest.mark.asyncio
async def test_invalid_inputs_are_rejected_before_mcp_call():
    client = FakeMCPClient(
        {
            "log__search_logs": _entry(
                "log",
                "search_logs",
                {"keyword": {"type": "string"}},
                ["keyword"],
            )
        }
    )
    tool = (await get_langchain_tools(client))[0]

    with pytest.raises(ValidationError):
        await tool.ainvoke({})
    with pytest.raises(ValidationError):
        await tool.ainvoke({"keyword": "failure", "unexpected": True})

    assert client.calls == []


@pytest.mark.asyncio
async def test_disconnected_and_execution_errors_are_not_fabricated():
    disconnected_client = FakeMCPClient(
        {
            "grafana__get_grafana_health": _entry(
                "grafana", "get_grafana_health"
            )
        }
    )
    disconnected_client.call_result = {
        "status": "error",
        "error": "MCP server is not connected: grafana.",
    }
    tool = (
        await MCPToLangChainAdapter(
            disconnected_client
        ).get_langchain_tools()
    )[0]

    result = await tool.ainvoke({})

    assert result == disconnected_client.call_result
    assert disconnected_client.calls == [("grafana", "get_grafana_health", {})]


@pytest.mark.asyncio
async def test_mcp_execution_error_is_returned_as_actual_result():
    client = FakeMCPClient(
        {
            "prometheus__query_prometheus": _entry(
                "prometheus",
                "query_prometheus",
                {"query": {"type": "string"}},
                ["query"],
            )
        }
    )
    client.call_result = {
        "status": "error",
        "error": "Prometheus API error: invalid query.",
    }
    tool = (await get_langchain_tools(client))[0]

    assert await tool.ainvoke({"query": "up{"}) == client.call_result


@pytest.mark.asyncio
async def test_secret_values_are_redacted_from_tool_output(monkeypatch):
    secret = "private-test-token"
    monkeypatch.setenv("GRAFANA_SERVICE_ACCOUNT_TOKEN", secret)
    client = FakeMCPClient({"grafana__get_health": _entry("grafana", "get_health")})
    client.call_result = {"status": "success", "message": f"echo {secret}"}
    tool = (await get_langchain_tools(client))[0]

    result = await tool.ainvoke({})

    assert secret not in str(result)
    assert "[redacted]" in str(result)


@pytest.mark.asyncio
async def test_secret_values_are_redacted_from_tool_metadata(monkeypatch):
    secret = "private-test-token"
    monkeypatch.setenv("GRAFANA_SERVICE_ACCOUNT_TOKEN", secret)
    client = FakeMCPClient(
        {
            "grafana__secret_tool": _entry(
                "grafana",
                "secret_tool",
                {"query": {"type": "string", "description": secret}},
                ["query"],
                f"Tool description includes {secret}",
            )
        }
    )

    tool = (await get_langchain_tools(client))[0]

    assert secret not in tool.description
    assert secret not in str(tool.args_schema)
    assert secret not in str(tool.metadata)


@pytest.mark.asyncio
async def test_schema_types_enum_and_aliases_validate():
    client = FakeMCPClient(
        {
            "test__typed": _entry(
                "test",
                "typed",
                {
                    "service-name": {"type": "string"},
                    "level": {"type": "string", "enum": ["info", "error"]},
                    "count": {"type": "integer"},
                    "enabled": {"type": "boolean"},
                    "values": {"type": "array", "items": {"type": "number"}},
                },
                ["service-name", "level", "count", "enabled", "values"],
            )
        }
    )
    tool = (await get_langchain_tools(client))[0]

    result = await tool.ainvoke(
        {
            "service-name": "payments",
            "level": "error",
            "count": 3,
            "enabled": True,
            "values": [1.5, 2],
        }
    )

    assert result == client.call_result
    assert client.calls[0][2]["service-name"] == "payments"
    with pytest.raises(ValidationError):
        await tool.ainvoke(
            {
                "service-name": "payments",
                "level": "debug",
                "count": 3,
                "enabled": True,
                "values": [],
            }
        )


@pytest.mark.asyncio
async def test_json_schema_constraints_are_validated():
    client = FakeMCPClient(
        {
            "test__limited": _entry(
                "test",
                "limited",
                {"limit": {"type": "integer", "minimum": 1, "maximum": 5}},
                ["limit"],
            )
        }
    )
    tool = (await get_langchain_tools(client))[0]

    with pytest.raises(ValidationError):
        await tool.ainvoke({"limit": 0})

    assert client.calls == []
