"""Convert dynamically discovered MCP tools to LangChain StructuredTools."""

from __future__ import annotations

import keyword
import os
import re
from typing import Any, Dict, List, Literal, Optional, Type, Union

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, ConfigDict, Field, create_model

from app.mcp_client.multi_server_client import MultiServerMCPClient


def _redact_secrets(value: Any) -> Any:
    secrets = [
        os.environ[key]
        for key in ("PROMETHEUS_BEARER_TOKEN", "GRAFANA_SERVICE_ACCOUNT_TOKEN")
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


def _type_from_schema(schema: Dict[str, Any]) -> Any:
    """Map the common JSON Schema types used by MCP tools to Python types."""
    schema_type = schema.get("type")
    if isinstance(schema.get("enum"), list) and schema["enum"]:
        return Literal.__getitem__(tuple(schema["enum"]))
    if isinstance(schema_type, list):
        types = [
            _type_from_schema({**schema, "type": item})
            for item in schema_type
            if item != "null"
        ]
        if not types:
            return Any
        mapped = types[0] if len(types) == 1 else Union[tuple(types)]
        return Optional[mapped] if "null" in schema_type else mapped
    if schema_type == "string":
        return str
    if schema_type == "integer":
        return int
    if schema_type == "number":
        return float
    if schema_type == "boolean":
        return bool
    if schema_type == "array":
        item_schema = schema.get("items")
        item_type = (
            _type_from_schema(item_schema)
            if isinstance(item_schema, dict)
            else Any
        )
        return List[item_type]
    if schema_type == "object" or "properties" in schema:
        return Dict[str, Any]
    if "anyOf" in schema or "oneOf" in schema:
        alternatives = schema.get("anyOf", schema.get("oneOf", []))
        types = [
            _type_from_schema(item)
            for item in alternatives
            if isinstance(item, dict) and item.get("type") != "null"
        ]
        if not types:
            return Any
        mapped = types[0] if len(types) == 1 else Union[tuple(types)]
        if any(
            isinstance(item, dict) and item.get("type") == "null"
            for item in alternatives
        ):
            return Optional[mapped]
        return mapped
    return Any


def _field_name(name: str) -> str:
    safe_name = re.sub(r"\W|^(?=\d)", "_", name)
    if safe_name.startswith("_"):
        safe_name = f"arg{safe_name}"
    if keyword.iskeyword(safe_name):
        safe_name += "_"
    return safe_name


def _field_constraints(schema: Dict[str, Any]) -> Dict[str, Any]:
    constraints = {
        "minimum": "ge",
        "maximum": "le",
        "exclusiveMinimum": "gt",
        "exclusiveMaximum": "lt",
        "multipleOf": "multiple_of",
        "minLength": "min_length",
        "maxLength": "max_length",
        "minItems": "min_length",
        "maxItems": "max_length",
        "pattern": "pattern",
    }
    return {
        target: schema[source]
        for source, target in constraints.items()
        if source in schema
    }


def _make_args_schema(
    qualified_name: str,
    input_schema: Dict[str, Any],
) -> Type[BaseModel]:
    properties = input_schema.get("properties") or {}
    if not isinstance(properties, dict):
        raise ValueError(f"Invalid input schema for MCP tool {qualified_name}.")
    required = input_schema.get("required", [])
    if not isinstance(required, list) or not all(
        isinstance(name, str) for name in required
    ):
        raise ValueError(f"Invalid required fields for MCP tool {qualified_name}.")
    if not set(required).issubset(properties):
        raise ValueError(f"Invalid required fields for MCP tool {qualified_name}.")
    if any(not isinstance(value, dict) for value in properties.values()):
        raise ValueError(f"Invalid property schema for MCP tool {qualified_name}.")

    fields: Dict[str, Any] = {}
    for original_name, property_schema in properties.items():
        field_name = _field_name(original_name)
        if field_name in fields:
            raise ValueError(
                f"Input schema has conflicting field names for MCP tool "
                f"{qualified_name}."
            )
        python_type = _type_from_schema(property_schema)
        description = property_schema.get("description")
        default = property_schema.get("default", ...)
        if original_name not in required and default is ...:
            default = None
            python_type = Optional[python_type]
        fields[field_name] = (
            python_type,
            Field(
                default=default,
                alias=original_name,
                description=description,
                **_field_constraints(property_schema),
            ),
        )

    model_name = re.sub(r"\W", "_", qualified_name.title()) + "Args"
    return create_model(
        model_name,
        __config__=ConfigDict(extra="forbid", populate_by_name=True),
        **fields,
    )


class MCPToLangChainAdapter:
    """Expose the connected MCP client's discovered tools to LangChain."""

    def __init__(self, client: MultiServerMCPClient):
        self.client = client
        self.langchain_tools: List[StructuredTool] = []

    async def get_langchain_tools(self) -> List[StructuredTool]:
        """Discover MCP tools and return validated, server-qualified LangChain tools."""
        registry = await self.client.discover_all_tools()
        tools: List[StructuredTool] = []

        for qualified_name, entry in registry.items():
            server_name = entry["server_name"]
            original_name = entry["tool_name"]
            mcp_tool = entry["tool"]
            input_schema = _redact_secrets(mcp_tool.inputSchema)
            description = _redact_secrets(mcp_tool.description or "")
            if not isinstance(input_schema, dict):
                raise ValueError(
                    f"MCP tool {qualified_name} has an invalid input schema."
                )
            args_schema = _make_args_schema(qualified_name, input_schema)
            async def invoke_tool(
                arguments: Dict[str, Any],
                connected_server: str,
                mcp_tool_name: str,
                argument_model: Type[BaseModel],
            ) -> Dict[str, Any]:
                validated = argument_model.model_validate(arguments)
                mcp_arguments = validated.model_dump(
                    by_alias=True,
                    exclude_unset=True,
                )
                result = await self.client.call_tool(
                    connected_server,
                    mcp_tool_name,
                    mcp_arguments,
                )
                return _redact_secrets(result)

            def make_invoker(
                connected_server: str,
                mcp_tool_name: str,
                argument_model: Type[BaseModel],
            ):
                async def invoke(**arguments: Any) -> Dict[str, Any]:
                    return await invoke_tool(
                        arguments,
                        connected_server,
                        mcp_tool_name,
                        argument_model,
                    )

                return invoke

            tool = StructuredTool(
                name=qualified_name,
                description=description,
                args_schema=input_schema,
                coroutine=make_invoker(server_name, original_name, args_schema),
                metadata={
                    "server_name": server_name,
                    "original_tool_name": original_name,
                    "input_schema": input_schema,
                },
            )
            tools.append(tool)

        self.langchain_tools = tools
        return tools


async def get_langchain_tools(
    client: MultiServerMCPClient,
) -> List[StructuredTool]:
    """Convenience function to convert all currently discoverable MCP tools."""
    return await MCPToLangChainAdapter(client).get_langchain_tools()
