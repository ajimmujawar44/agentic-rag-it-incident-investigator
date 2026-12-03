"""MCP tools for querying a Prometheus HTTP API."""

from __future__ import annotations

import json
import math
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlsplit

import httpx
from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP

BACKEND_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ENV_PATH = BACKEND_ROOT / ".env"
HTTP_TIMEOUT_SECONDS = 5.0
PROMETHEUS_TOOLS = (
    "query_prometheus",
    "query_prometheus_range",
    "get_prometheus_targets",
    "get_prometheus_alerts",
    "get_prometheus_health",
)

load_dotenv(BACKEND_ENV_PATH, override=False)

mcp = FastMCP("prometheus-mcp-server")


class PrometheusAPIError(Exception):
    """An error safe to return to an MCP caller."""

    def __init__(self, message: str, status_code: Optional[int] = None):
        super().__init__(message)
        self.status_code = status_code


def _configuration() -> Tuple[str, str, str]:
    url = os.getenv("PROMETHEUS_URL", "").strip()
    token = os.getenv("PROMETHEUS_BEARER_TOKEN", "").strip()
    username = os.getenv("PROMETHEUS_USERNAME", "").strip()
    if not url:
        raise PrometheusAPIError("PROMETHEUS_URL is not configured.")
    if username and not token:
        raise PrometheusAPIError(
            "PROMETHEUS_BEARER_TOKEN must be configured when "
            "PROMETHEUS_USERNAME is set."
        )

    try:
        parsed = urlsplit(url)
        parsed.port
    except ValueError:
        raise PrometheusAPIError("PROMETHEUS_URL is invalid.") from None
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or any(character.isspace() for character in parsed.hostname)
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise PrometheusAPIError(
            "PROMETHEUS_URL must be an HTTP(S) URL without credentials, "
            "query parameters, or a fragment."
        )

    return url.rstrip("/"), token, username


def _safe_api_error(message: str, token: str) -> str:
    if token:
        message = message.replace(token, "[redacted]")
    return message


def _request_with_status(
    endpoint: str, params: Optional[Dict[str, str]] = None
) -> Tuple[Dict[str, Any], int]:
    base_url, token, username = _configuration()
    headers = {}
    auth = None
    if username and token:
        auth = httpx.BasicAuth(username, token)
    elif token:
        headers["Authorization"] = f"Bearer {token}"

    try:
        response = httpx.get(
            f"{base_url}/api/v1/{endpoint}",
            params=params,
            headers=headers,
            auth=auth,
            timeout=HTTP_TIMEOUT_SECONDS,
        )
    except httpx.TimeoutException:
        raise PrometheusAPIError("Connection to Prometheus timed out.") from None
    except httpx.RequestError:
        raise PrometheusAPIError("Could not connect to Prometheus.") from None

    if response.status_code == 401:
        raise PrometheusAPIError(
            "Prometheus authentication failed (HTTP 401).",
            status_code=response.status_code,
        )
    if response.status_code == 403:
        raise PrometheusAPIError(
            "Prometheus authorization failed (HTTP 403); the credentials "
            "may lack permission for this operation.",
            status_code=response.status_code,
        )
    if not 200 <= response.status_code < 300:
        raise PrometheusAPIError(
            f"Prometheus returned HTTP {response.status_code}.",
            status_code=response.status_code,
        )

    try:
        payload = response.json()
    except (ValueError, json.JSONDecodeError):
        raise PrometheusAPIError(
            "Prometheus returned invalid JSON.",
            status_code=response.status_code,
        ) from None

    if not isinstance(payload, dict) or not isinstance(payload.get("status"), str):
        raise PrometheusAPIError(
            "Prometheus returned an invalid API response.",
            status_code=response.status_code,
        )
    if payload["status"] == "error":
        error_type = payload.get("errorType")
        error_message = payload.get("error")
        if isinstance(error_message, str) and error_message:
            detail = _safe_api_error(error_message, token)
        elif isinstance(error_type, str) and error_type:
            detail = _safe_api_error(error_type, token)
        else:
            detail = "unknown API error"
        raise PrometheusAPIError(
            f"Prometheus API error: {detail}",
            status_code=response.status_code,
        )
    if payload["status"] != "success" or "data" not in payload:
        raise PrometheusAPIError(
            "Prometheus returned an invalid API response.",
            status_code=response.status_code,
        )

    return payload, response.status_code


def _request(endpoint: str, params: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    payload, _ = _request_with_status(endpoint, params)
    return payload


def _tool_error(error: PrometheusAPIError) -> Dict[str, str]:
    return {"status": "error", "error": str(error)}


def _timestamp_seconds(value: str) -> float:
    try:
        timestamp = float(value)
    except ValueError:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            raise ValueError(
                "timestamps must be Unix seconds or RFC3339/ISO-8601 values."
            ) from None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        timestamp = parsed.timestamp()
    if not math.isfinite(timestamp):
        raise ValueError("timestamps must be finite Unix seconds or ISO-8601 values.")
    return timestamp


def _validate_step(step: str) -> None:
    match = re.fullmatch(r"(\d+(?:\.\d+)?)(ms|[smhdwy])?", step.strip())
    if not match or float(match.group(1)) <= 0:
        raise ValueError("step must be a positive number of seconds or duration.")


@mcp.tool()
def query_prometheus(query: str, time: Optional[str] = None) -> Dict[str, Any]:
    """Execute an instant PromQL query, optionally at a specific time."""
    if not isinstance(query, str) or not query.strip():
        return {"status": "error", "error": "query must be a non-empty expression."}
    params = {"query": query.strip()}
    if time is not None:
        try:
            _timestamp_seconds(time)
        except (TypeError, ValueError) as error:
            return {"status": "error", "error": str(error)}
        params["time"] = time

    try:
        payload = _request("query", params)
        data = payload["data"]
        if not isinstance(data, dict) or not isinstance(data.get("result"), list):
            raise PrometheusAPIError("Prometheus returned an invalid query response.")
        return payload
    except PrometheusAPIError as error:
        return _tool_error(error)


@mcp.tool()
def query_prometheus_range(
    query: str, start: str, end: str, step: str
) -> Dict[str, Any]:
    """Execute a range PromQL query for a validated time range and resolution."""
    if not isinstance(query, str) or not query.strip():
        return {"status": "error", "error": "query must be a non-empty expression."}
    try:
        if _timestamp_seconds(end) <= _timestamp_seconds(start):
            raise ValueError("end must be later than start.")
        _validate_step(step)
    except (TypeError, ValueError) as error:
        return {"status": "error", "error": str(error)}

    try:
        payload = _request(
            "query_range",
            {
                "query": query.strip(),
                "start": start,
                "end": end,
                "step": step.strip(),
            },
        )
        data = payload["data"]
        if not isinstance(data, dict) or not isinstance(data.get("result"), list):
            raise PrometheusAPIError(
                "Prometheus returned an invalid range query response."
            )
        return payload
    except PrometheusAPIError as error:
        return _tool_error(error)


@mcp.tool()
def get_prometheus_targets() -> Dict[str, Any]:
    """Retrieve active and dropped Prometheus scrape targets."""
    try:
        payload = _request("targets")
        data = payload["data"]
        if not isinstance(data, dict) or not isinstance(data.get("activeTargets"), list):
            raise PrometheusAPIError(
                "Prometheus returned an invalid targets response."
            )
        return payload
    except PrometheusAPIError as error:
        return _tool_error(error)


@mcp.tool()
def get_prometheus_alerts() -> Dict[str, Any]:
    """Retrieve currently active Prometheus alerts."""
    try:
        payload = _request("alerts")
        data = payload["data"]
        if not isinstance(data, dict) or not isinstance(data.get("alerts"), list):
            raise PrometheusAPIError(
                "Prometheus returned an invalid alerts response."
            )
        return payload
    except PrometheusAPIError as error:
        return _tool_error(error)


@mcp.tool()
def get_prometheus_health() -> Dict[str, Any]:
    """Check Prometheus API connectivity and report its version when available."""
    try:
        payload = _request("status/buildinfo")
        data = payload["data"]
        if not isinstance(data, dict):
            raise PrometheusAPIError(
                "Prometheus returned an invalid build information response."
            )
        return {
            "status": "success",
            "connected": True,
            "version": data.get("version"),
        }
    except PrometheusAPIError as error:
        return {
            "status": "error",
            "connected": False,
            "error": str(error),
        }


@mcp.resource("prometheus://available")
def available_prometheus() -> str:
    """Describe configured Prometheus access without revealing endpoint secrets."""
    url = os.getenv("PROMETHEUS_URL", "").strip()
    token = os.getenv("PROMETHEUS_BEARER_TOKEN", "").strip()
    try:
        _configuration()
        configured = True
    except PrometheusAPIError:
        configured = False

    return json.dumps(
        {
            "connection_configured": configured,
            "url_configured": bool(url),
            "authentication": {
                "bearer_token_configured": bool(token),
                "username_configured": bool(
                    os.getenv("PROMETHEUS_USERNAME", "").strip()
                ),
                "mode": (
                    "basic"
                    if token and os.getenv("PROMETHEUS_USERNAME", "").strip()
                    else "bearer"
                    if token
                    else "none"
                ),
            },
            "tools": list(PROMETHEUS_TOOLS),
            "supported_operations": [
                "/api/v1/query",
                "/api/v1/query_range",
                "/api/v1/targets",
                "/api/v1/alerts",
                "/api/v1/status/buildinfo",
            ],
        },
        indent=2,
    )


if __name__ == "__main__":
    mcp.run(transport="stdio")
