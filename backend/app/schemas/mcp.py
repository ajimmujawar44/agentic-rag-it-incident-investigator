"""Response models for backend-managed MCP discovery."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class MCPToolStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    description: str = ""
    input_schema: dict[str, Any] = Field(default_factory=dict)


class MCPServerStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    status: str
    transport: str
    tools: list[MCPToolStatus] = Field(default_factory=list)
    resource_count: int = Field(default=0, ge=0)
    error: str | None = None
    resource_error: str | None = None
    checked_at: datetime | None = None
    cached: bool = False


class MCPStatusResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    servers: list[MCPServerStatus]


class MCPServerConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    transport: str


class MCPServerConfigurationResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    servers: list[MCPServerConfiguration]
