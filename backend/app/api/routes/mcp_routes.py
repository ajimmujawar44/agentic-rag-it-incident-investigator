"""Read-only status and discovery for configured MCP servers."""

from fastapi import APIRouter, HTTPException, Query, Request

from app.mcp_client.status_service import MCPStatusService
from app.schemas.mcp import (
    MCPServerConfigurationResponse,
    MCPServerStatus,
    MCPStatusResponse,
)

router = APIRouter(tags=["mcp"])


@router.get("/mcp/status", response_model=MCPStatusResponse)
async def mcp_status(request: Request) -> MCPStatusResponse:
    """Return all server snapshots, discovering servers concurrently as needed."""
    service: MCPStatusService = request.app.state.mcp_status_service
    return MCPStatusResponse(servers=await service.get_all_statuses())


@router.get(
    "/mcp/servers",
    response_model=MCPServerConfigurationResponse,
)
async def configured_mcp_servers(request: Request) -> MCPServerConfigurationResponse:
    """Return configured server identities without waiting for MCP processes."""
    service: MCPStatusService = request.app.state.mcp_status_service
    return MCPServerConfigurationResponse(servers=service.configured_servers())


@router.get("/mcp/status/{server_name}", response_model=MCPServerStatus)
async def mcp_server_status(
    server_name: str,
    request: Request,
    refresh: bool = Query(default=False),
) -> MCPServerStatus:
    """Discover one server independently; healthy peers are never held up."""
    service: MCPStatusService = request.app.state.mcp_status_service
    try:
        return await service.get_server_status(server_name, refresh=refresh)
    except KeyError as error:
        raise HTTPException(
            status_code=404,
            detail="The requested MCP server is not configured.",
        ) from error
