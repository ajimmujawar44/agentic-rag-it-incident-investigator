"""Cached, per-server MCP status discovery for the status API."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
from time import monotonic

from app.mcp_client.multi_server_client import MultiServerMCPClient
from app.mcp_client.server_config import SERVER_CONFIGS
from app.schemas.mcp import MCPServerConfiguration, MCPServerStatus, MCPToolStatus

STATUS_CACHE_TTL_SECONDS = 30.0
FAILED_STATUS_CACHE_TTL_SECONDS = 5.0


@dataclass(frozen=True)
class _CachedStatus:
    stored_at: float
    value: MCPServerStatus


class MCPStatusService:
    """Discover each configured server independently and cache short-lived results."""

    def __init__(self) -> None:
        self._server_configs = SERVER_CONFIGS
        self._cache: dict[str, _CachedStatus] = {}
        self._locks = {
            name: asyncio.Lock()
            for name in self._server_configs
        }

    def configured_servers(self) -> list[MCPServerConfiguration]:
        return [
            MCPServerConfiguration(name=name, transport="stdio")
            for name in self._server_configs
        ]

    async def get_server_status(
        self,
        server_name: str,
        *,
        refresh: bool = False,
    ) -> MCPServerStatus:
        if server_name not in self._server_configs:
            raise KeyError(server_name)

        cached = self._cached_value(server_name)
        if cached is not None and not refresh:
            return cached

        async with self._locks[server_name]:
            cached = self._cached_value(server_name)
            if cached is not None and not refresh:
                return cached

            value = await self._probe_server(server_name)
            self._cache[server_name] = _CachedStatus(monotonic(), value)
            return value.model_copy(deep=True)

    async def get_all_statuses(self) -> list[MCPServerStatus]:
        return await asyncio.gather(
            *(
                self.get_server_status(server_name)
                for server_name in self._server_configs
            )
        )

    def _cached_value(self, server_name: str) -> MCPServerStatus | None:
        entry = self._cache.get(server_name)
        if entry is None:
            return None

        ttl = (
            STATUS_CACHE_TTL_SECONDS
            if entry.value.status == "connected"
            else FAILED_STATUS_CACHE_TTL_SECONDS
        )
        if monotonic() - entry.stored_at >= ttl:
            return None
        return entry.value.model_copy(update={"cached": True}, deep=True)

    async def _probe_server(self, server_name: str) -> MCPServerStatus:
        client = MultiServerMCPClient(
            {server_name: self._server_configs[server_name]}
        )
        try:
            connection_result = await client.connect_server(server_name)
            if connection_result.get("status") != "connected":
                return self._status_from_failure(
                    server_name,
                    connection_result.get("error")
                    or f"Could not connect to {server_name} MCP server.",
                )

            await client.discover_all_tools()
            status = client.connection_status.get(server_name, {})
            connection = client.connections.get(server_name)
            if status.get("status") != "connected" or connection is None:
                return self._status_from_failure(
                    server_name,
                    status.get("error")
                    or f"Could not discover tools for {server_name} MCP server.",
                )

            return MCPServerStatus(
                name=server_name,
                status="connected",
                transport="stdio",
                tools=[
                    MCPToolStatus(
                        name=tool.name,
                        description=tool.description or "",
                        input_schema=tool.inputSchema,
                    )
                    for tool in connection.tools.values()
                ],
                resource_count=len(connection.resources),
                resource_error=connection.resource_error,
                checked_at=datetime.now(timezone.utc),
            )
        except Exception as error:
            return self._status_from_failure(
                server_name,
                f"Could not inspect {server_name} MCP server "
                f"({type(error).__name__}).",
            )
        finally:
            await client.close()

    @staticmethod
    def _status_from_failure(server_name: str, message: str) -> MCPServerStatus:
        return MCPServerStatus(
            name=server_name,
            status="failed",
            transport="stdio",
            tools=[],
            error=message,
            checked_at=datetime.now(timezone.utc),
        )
