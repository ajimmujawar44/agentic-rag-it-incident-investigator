"""Shared execution, MCP, and payload helpers for specialist agents."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import time
import uuid
from contextlib import asynccontextmanager
from collections.abc import Awaitable, Callable, Sequence
from datetime import datetime, timezone
from typing import AsyncIterator, Iterable, TypeVar

from langchain_core.messages import BaseMessage, HumanMessage
from langchain_core.tools import StructuredTool

from app.mcp_client.langchain_adapter import MCPToLangChainAdapter
from app.mcp_client.multi_server_client import MultiServerMCPClient
from app.schemas.common import JsonValue

_SECRET_ENVIRONMENT_KEYS = (
    "PROMETHEUS_BEARER_TOKEN",
    "GRAFANA_SERVICE_ACCOUNT_TOKEN",
)
_RESPONSE_RETRY_MESSAGE = (
    "The previous response failed JSON parsing, schema validation, or "
    "evidence-grounding checks. Return one corrected JSON object only. "
    "Follow all schema, cross-field, and evidence-grounding rules in the "
    "system prompt. Use only facts and evidence references from the original "
    "payload; do not invent content."
)
_ValidatedResponse = TypeVar("_ValidatedResponse")


async def invoke_with_validation_retry(
    invoke: Callable[[Sequence[BaseMessage]], Awaitable[object]],
    messages: Sequence[BaseMessage],
    validate: Callable[[object], _ValidatedResponse],
    *,
    timeout_seconds: float,
) -> tuple[_ValidatedResponse, bool]:
    """Invoke once more only when JSON parsing or schema validation fails."""
    retry_messages = list(messages)
    for attempt in range(2):
        response = await asyncio.wait_for(
            invoke(retry_messages),
            timeout=timeout_seconds,
        )
        try:
            return validate(response), attempt == 1
        except (TypeError, ValueError):
            if attempt == 1:
                raise
            retry_messages.append(HumanMessage(content=_RESPONSE_RETRY_MESSAGE))

    raise AssertionError("Validation retry loop exited unexpectedly.")


class MCPAccessError(RuntimeError):
    """A safe, user-facing MCP connection or discovery failure."""


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def execution_record(
    agent_name: str,
    started_at: datetime,
    started_monotonic: float,
    status: str,
    evidence_count: int,
    errors: list[str],
    warnings: list[str],
) -> dict[str, JsonValue]:
    completed_at = utc_now()
    return {
        f"{agent_name}.{uuid.uuid4().hex}": {
            "agent_name": agent_name,
            "started_at": started_at.isoformat(),
            "completed_at": completed_at.isoformat(),
            "duration_seconds": max(0.0, time.perf_counter() - started_monotonic),
            "status": status,
            "evidence_count": evidence_count,
            "errors": errors,
            "warnings": warnings,
        }
    }


def json_value(value: object) -> JsonValue:
    """Convert external MCP values to JSON-compatible schema data."""
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    if isinstance(value, dict):
        return {
            str(key): json_value(item)
            for key, item in value.items()
            if str(key) not in {"scenario_label", "is_anomaly"}
        }
    if isinstance(value, (list, tuple)):
        return [json_value(item) for item in value]
    return str(value)


def json_object(value: object) -> dict[str, JsonValue]:
    if not isinstance(value, dict):
        return {}
    converted = json_value(value)
    return converted if isinstance(converted, dict) else {}

def parse_json_object(response: object, source: str = "Model") -> dict[str, object]:
    """Parse a JSON object from a plain string or LangChain model response."""
    if isinstance(response, dict):
        return response

    if isinstance(response, str):
        content = response
    else:
        content = getattr(response, "content", None)

    if isinstance(content, list):
        text_blocks = [
            block if isinstance(block, str) else block["text"]
            for block in content
            if isinstance(block, str)
            or (
                isinstance(block, dict)
                and isinstance(block.get("text"), str)
            )
        ]
        content = "\n".join(text_blocks)

    if not isinstance(content, str) or not content.strip():
        raise TypeError(f"{source} model returned no readable text.")

    content = content.strip()

    # Remove optional Markdown JSON code fences.
    content = re.sub(
        r"^\s*```(?:json)?\s*",
        "",
        content,
        count=1,
        flags=re.IGNORECASE,
    )
    content = re.sub(r"\s*```\s*$", "", content, count=1)

    try:
        payload = json.loads(content)
    except json.JSONDecodeError:
        # Allow explanatory text before or after one JSON object.
        start = content.find("{")
        if start < 0:
            raise ValueError(f"{source} model did not return a JSON object.")

        try:
            payload, _ = json.JSONDecoder().raw_decode(content[start:])
        except json.JSONDecodeError as error:
            raise ValueError(
                f"{source} model returned invalid JSON."
            ) from error

    if not isinstance(payload, dict):
        raise TypeError(f"{source} model response must be a JSON object.")

    return payload


def stable_id(prefix: str, value: object) -> str:
    encoded = json.dumps(
        json_value(value), sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode("utf-8")
    return f"{prefix}:{hashlib.sha256(encoded).hexdigest()[:24]}"


def text_tokens(value: str, limit: int = 3) -> list[str]:
    tokens = re.findall(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{2,}", value)
    excluded = {"the", "and", "for", "with", "from", "that", "this", "during"}
    result: list[str] = []
    seen: set[str] = set()
    for token in tokens:
        normalized = token.casefold()
        if normalized not in excluded and normalized not in seen:
            seen.add(normalized)
            result.append(token)
            if len(result) == limit:
                break
    return result


def parse_datetime(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _redact(value: object) -> object:
    secrets = [
        os.environ[key]
        for key in _SECRET_ENVIRONMENT_KEYS
        if os.environ.get(key)
    ]
    if isinstance(value, str):
        for secret in secrets:
            value = value.replace(secret, "[redacted]")
        return value
    if isinstance(value, list):
        return [_redact(item) for item in value]
    if isinstance(value, dict):
        return {key: _redact(item) for key, item in value.items()}
    return value


def _error_detail(result: dict[str, object]) -> str:
    detail = result.get("error")
    if isinstance(detail, str):
        redacted = _redact(detail)
        return redacted if isinstance(redacted, str) else "tool reported an error"

    serialized = result.get("result")
    if isinstance(serialized, dict):
        structured = serialized.get("structuredContent")
        if isinstance(structured, dict) and isinstance(structured.get("error"), str):
            redacted = _redact(structured["error"])
            return redacted if isinstance(redacted, str) else "tool reported an error"
        content = serialized.get("content")
        if isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and isinstance(block.get("text"), str):
                    try:
                        decoded = json.loads(block["text"])
                    except json.JSONDecodeError:
                        decoded = block["text"]
                    if isinstance(decoded, dict) and isinstance(
                        decoded.get("error"), str
                    ):
                        detail = decoded["error"]
                    elif isinstance(decoded, str):
                        detail = decoded
                    else:
                        continue
                    redacted = _redact(detail)
                    return (
                        redacted
                        if isinstance(redacted, str)
                        else "tool reported an error"
                    )
    return "tool reported an error"


@asynccontextmanager
async def connected_server_tools(
    server_name: str,
    warnings: list[str] | None = None,
) -> AsyncIterator[dict[str, StructuredTool]]:
    """Connect only the requested server and reuse its discovered tools."""
    client = MultiServerMCPClient()
    try:
        status = await client.connect_server(server_name)
        if status.get("status") != "connected":
            error = status.get("error")
            if not isinstance(error, str) or not error:
                error = f"Could not connect to {server_name} MCP server."
            raise MCPAccessError(error)

        discovered = await MCPToLangChainAdapter(client).get_langchain_tools()
        discovery_status = client.connection_status.get(server_name, {})
        if discovery_status.get("status") == "discovery_failed":
            error = discovery_status.get("error")
            if not isinstance(error, str) or not error:
                error = f"Could not discover tools for {server_name} MCP server."
            raise MCPAccessError(error)

        prefix = f"{server_name}__"
        tools = {
            tool.name[len(prefix) :]: tool
            for tool in discovered
            if tool.name.startswith(prefix)
        }
        if not tools:
            raise MCPAccessError(
                f"No tools were discovered from the {server_name} MCP server."
            )
        yield tools
    finally:
        await client.close()
        if warnings is not None:
            status = client.connection_status.get(server_name, {})
            if status.get("status") == "close_failed":
                warnings.append(
                    f"Could not close {server_name} MCP server session."
                )


async def call_tool(
    tools: dict[str, StructuredTool],
    tool_name: str,
    arguments: dict[str, object] | None = None,
) -> tuple[object | None, str | None]:
    """Invoke one discovered, schema-validating LangChain MCP tool."""
    tool = tools.get(tool_name)
    if tool is None:
        return None, f"Required MCP tool {tool_name!r} was not discovered."
    try:
        result = await tool.ainvoke(arguments or {})
    except Exception as error:
        return None, f"Tool {tool_name!r} invocation failed ({type(error).__name__})."

    if not isinstance(result, dict):
        return None, f"Tool {tool_name!r} returned an invalid response."
    if result.get("status") == "error":
        detail = _error_detail(result)
        return None, f"Tool {tool_name!r} failed: {detail}"

    serialized = result.get("result")
    if not isinstance(serialized, dict):
        return None, f"Tool {tool_name!r} returned an invalid MCP result."

    if "structuredContent" in serialized:
        payload = serialized["structuredContent"]
        if isinstance(payload, dict) and set(payload) == {"result"}:
            payload = payload["result"]
    else:
        payload = None
        content = serialized.get("content")
        if isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and isinstance(block.get("text"), str):
                    try:
                        payload = json.loads(block["text"])
                    except json.JSONDecodeError:
                        payload = block["text"]
                    break
        if payload is None and not content:
            payload = serialized

    payload = _redact(payload)
    if isinstance(payload, dict) and payload.get("status") == "error":
        detail = payload.get("error")
        if not isinstance(detail, str):
            detail = "tool reported an error"
        return None, f"Tool {tool_name!r} failed: {detail}"
    return payload, None


def unique_records(
    records: Iterable[dict[str, object]],
) -> list[dict[str, object]]:
    unique: list[dict[str, object]] = []
    seen: set[str] = set()
    for record in records:
        key = json.dumps(
            json_value(record), sort_keys=True, separators=(",", ":"), default=str
        )
        if key not in seen:
            seen.add(key)
            unique.append(record)
    return unique
