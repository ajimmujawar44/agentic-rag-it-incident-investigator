"""Manage independent MCP stdio sessions and a unified dynamic tool registry."""

from __future__ import annotations

import asyncio
import os
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.types import CallToolResult, Tool

from app.mcp_client.server_config import SERVER_CONFIGS

INITIALIZE_TIMEOUT_SECONDS = 30
TOOL_DISCOVERY_TIMEOUT_SECONDS = 10
RESOURCE_DISCOVERY_TIMEOUT_SECONDS = 3
SECRET_ENVIRONMENT_KEYS = (
    "PROMETHEUS_BEARER_TOKEN",
    "GRAFANA_SERVICE_ACCOUNT_TOKEN",
)


def _redact_secrets(value: Any) -> Any:
    """Redact configured tokens from any data crossing the unified client."""
    secrets = [
        os.environ[key]
        for key in SECRET_ENVIRONMENT_KEYS
        if os.environ.get(key)
    ]
    if isinstance(value, str):
        for secret in secrets:
            value = value.replace(secret, "[redacted]")
        return value
    if isinstance(value, list):
        return [_redact_secrets(item) for item in value]
    if isinstance(value, dict):
        return {
            _redact_secrets(key): _redact_secrets(item)
            for key, item in value.items()
        }
    return value


@dataclass
class ServerConnection:
    """An initialized MCP session and its discovered capabilities."""

    session: ClientSession
    exit_stack: AsyncExitStack
    tools: Dict[str, Tool] = field(default_factory=dict)
    resources: List[Any] = field(default_factory=list)
    resource_error: Optional[str] = None


class MultiServerMCPClient:
    """Connect to multiple stdio MCP servers and invoke their discovered tools."""

    def __init__(
        self,
        server_configs: Optional[Dict[str, StdioServerParameters]] = None,
    ):
        self.server_configs = server_configs or SERVER_CONFIGS
        self.connections: Dict[str, ServerConnection] = {}
        self.connection_status: Dict[str, Dict[str, str]] = {
            name: {"status": "not_connected"}
            for name in self.server_configs
        }
        self.tool_registry: Dict[str, Dict[str, Any]] = {}

    async def _open_connection(
        self, server_name: str, config: StdioServerParameters
    ) -> ServerConnection:
        exit_stack = AsyncExitStack()
        try:
            read_stream, write_stream = await exit_stack.enter_async_context(
                stdio_client(config)
            )
            session = await exit_stack.enter_async_context(
                ClientSession(read_stream, write_stream)
            )
            await asyncio.wait_for(
                session.initialize(),
                timeout=INITIALIZE_TIMEOUT_SECONDS,
            )
            return ServerConnection(session=session, exit_stack=exit_stack)
        except BaseException:
            await exit_stack.aclose()
            raise

    async def connect_server(self, server_name: str) -> Dict[str, str]:
        """Connect to one server, reusing an existing session when available."""
        if server_name not in self.server_configs:
            return {
                "status": "error",
                "error": f"Unknown MCP server: {server_name}.",
            }
        if server_name in self.connections:
            return {"status": "connected"}

        try:
            connection = await self._open_connection(
                server_name, self.server_configs[server_name]
            )
            self.connections[server_name] = connection
            self.connection_status[server_name] = {"status": "connected"}
            return {"status": "connected"}
        except Exception as error:
            # Exception details from subprocesses are intentionally not returned.
            safe_message = f"Could not connect to {server_name} MCP server ({type(error).__name__})."
            self.connection_status[server_name] = {
                "status": "failed",
                "error": safe_message,
            }
            return {"status": "error", "error": safe_message}

    async def connect_all(self) -> Dict[str, Dict[str, str]]:
        """Attempt every configured server without stopping at a failed server."""
        await asyncio.gather(
            *(self.connect_server(server_name) for server_name in self.server_configs)
        )
        return {
            name: dict(status)
            for name, status in self.connection_status.items()
        }

    async def discover_all_tools(self) -> Dict[str, Dict[str, Any]]:
        """Discover tools and resources and build server-qualified tool names."""
        self.tool_registry.clear()
        async def discover_server(
            server_name: str,
            connection: ServerConnection,
        ) -> tuple[str, Dict[str, Tool] | None]:
            try:
                tools_result = await asyncio.wait_for(
                    connection.session.list_tools(),
                    timeout=TOOL_DISCOVERY_TIMEOUT_SECONDS,
                )
                tools = {
                    tool.name: tool for tool in tools_result.tools
                }
                connection.tools = tools
                try:
                    resources_result = await asyncio.wait_for(
                        connection.session.list_resources(),
                        timeout=RESOURCE_DISCOVERY_TIMEOUT_SECONDS,
                    )
                    connection.resources = list(resources_result.resources)
                    connection.resource_error = None
                except Exception as error:
                    connection.resources = []
                    connection.resource_error = (
                        f"Resource discovery failed ({type(error).__name__})."
                    )
                self.connection_status[server_name] = {
                    "status": "connected",
                    "tool_count": str(len(connection.tools)),
                    "resource_count": str(len(connection.resources)),
                }
                return server_name, tools
            except Exception as error:
                self.connection_status[server_name] = {
                    "status": "discovery_failed",
                    "error": (
                        f"Could not discover tools for {server_name} "
                        f"MCP server ({type(error).__name__})."
                    ),
                }
                return server_name, None

        discoveries = await asyncio.gather(
            *(
                discover_server(server_name, connection)
                for server_name, connection in self.connections.items()
            )
        )
        for server_name, tools in discoveries:
            if tools is None:
                continue
            for tool_name, tool in tools.items():
                qualified_name = f"{server_name}__{tool_name}"
                self.tool_registry[qualified_name] = {
                    "server_name": server_name,
                    "tool_name": tool_name,
                    "tool": tool,
                }
        return dict(self.tool_registry)

    @staticmethod
    def _format_tool_result(
        server_name: str, tool_name: str, result: CallToolResult
    ) -> Dict[str, Any]:
        serialized = result.model_dump(mode="json", by_alias=True, exclude_none=True)
        return {
            "status": "error" if result.isError else "success",
            "server_name": server_name,
            "tool_name": tool_name,
            "result": serialized,
        }

    async def call_tool(
        self,
        server_name: str,
        tool_name: str,
        arguments: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Call a discovered tool through the session that owns it."""
        connection = self.connections.get(server_name)
        if connection is None:
            if server_name not in self.server_configs:
                return {
                    "status": "error",
                    "error": f"Unknown MCP server: {server_name}.",
                }
            return {
                "status": "error",
                "error": f"MCP server is not connected: {server_name}.",
            }
        if tool_name not in connection.tools:
            return {
                "status": "error",
                "error": (
                    f"Unknown tool for {server_name} MCP server: {tool_name}."
                ),
            }
        if arguments is not None and not isinstance(arguments, dict):
            return {
                "status": "error",
                "error": "Tool arguments must be provided as an object.",
            }

        try:
            result = await connection.session.call_tool(
                tool_name,
                arguments=arguments or {},
            )
            formatted = self._format_tool_result(server_name, tool_name, result)
            return _redact_secrets(formatted)
        except Exception as error:
            return {
                "status": "error",
                "server_name": server_name,
                "tool_name": tool_name,
                "error": (
                    f"Tool execution failed for {server_name} MCP server "
                    f"({type(error).__name__})."
                ),
            }

    async def call_qualified_tool(
        self,
        qualified_tool_name: str,
        arguments: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Invoke a tool by its server-qualified registry name."""
        tool = self.tool_registry.get(qualified_tool_name)
        if tool is None:
            return {
                "status": "error",
                "error": f"Unknown server-qualified MCP tool: {qualified_tool_name}.",
            }
        return await self.call_tool(
            tool["server_name"],
            tool["tool_name"],
            arguments,
        )

    async def close(self) -> None:
        """Close all active sessions and their stdio subprocesses."""
        active = list(self.connections.items())
        self.connections.clear()
        self.tool_registry.clear()
        for server_name, connection in reversed(active):
            try:
                await connection.exit_stack.aclose()
            except Exception as error:
                self.connection_status[server_name] = {
                    "status": "close_failed",
                    "error": (
                        f"Could not close {server_name} MCP server "
                        f"({type(error).__name__})."
                    ),
                }
            else:
                self.connection_status[server_name] = {"status": "closed"}

    async def __aenter__(self) -> "MultiServerMCPClient":
        await self.connect_all()
        return self

    async def __aexit__(self, exc_type, exc_value, traceback) -> None:
        await self.close()


async def discover_all_tools(
    client: MultiServerMCPClient,
) -> Dict[str, Dict[str, Any]]:
    """Convenience function to dynamically discover tools for an active client."""
    return await client.discover_all_tools()
