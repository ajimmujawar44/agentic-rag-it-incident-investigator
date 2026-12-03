"""MCP tools for retrieving dashboards and alert data from Grafana."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, urlsplit

import httpx
from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP
from mcp.types import CallToolResult, TextContent

BACKEND_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ENV_PATH = BACKEND_ROOT / ".env"
HTTP_TIMEOUT_SECONDS = 5.0
GRAFANA_TOOLS = (
    "list_dashboards",
    "search_dashboards",
    "get_dashboard",
    "list_alert_rules",
    "get_alert_instances",
    "get_grafana_health",
)

load_dotenv(BACKEND_ENV_PATH, override=False)

mcp = FastMCP("grafana-mcp-server")


class GrafanaAPIError(Exception):
    """An error safe to return to an MCP caller."""

    def __init__(
        self,
        message: str,
        status_code: Optional[int] = None,
        retry_after: Optional[str] = None,
    ):
        super().__init__(message)
        self.status_code = status_code
        self.retry_after = retry_after


def _configuration() -> Tuple[str, str]:
    url = os.getenv("GRAFANA_URL", "").strip()
    token = os.getenv("GRAFANA_SERVICE_ACCOUNT_TOKEN", "").strip()
    if not url:
        raise GrafanaAPIError("GRAFANA_URL is not configured.")
    if not token:
        raise GrafanaAPIError("GRAFANA_SERVICE_ACCOUNT_TOKEN is not configured.")

    try:
        parsed = urlsplit(url)
        parsed.port
    except ValueError:
        raise GrafanaAPIError("GRAFANA_URL is invalid.") from None
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or any(character.isspace() for character in parsed.hostname)
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise GrafanaAPIError(
            "GRAFANA_URL must be an HTTP(S) URL without credentials, "
            "query parameters, or a fragment."
        )

    return url.rstrip("/"), token


def _sanitize_value(value: Any, token: str) -> Any:
    if not token:
        return value
    if isinstance(value, str):
        return value.replace(token, "[redacted]")
    if isinstance(value, list):
        return [_sanitize_value(item, token) for item in value]
    if isinstance(value, dict):
        return {
            str(key).replace(token, "[redacted]"): _sanitize_value(item, token)
            for key, item in value.items()
        }
    return value


def _request(
    endpoint: str,
    params: Optional[Dict[str, str]] = None,
) -> Tuple[Any, int, Optional[str]]:
    base_url, token = _configuration()
    try:
        response = httpx.get(
            f"{base_url}{endpoint}",
            params=params,
            headers={"Authorization": f"Bearer {token}"},
            timeout=HTTP_TIMEOUT_SECONDS,
        )
    except httpx.TimeoutException:
        raise GrafanaAPIError("Connection to Grafana timed out.") from None
    except httpx.RequestError:
        raise GrafanaAPIError("Could not connect to Grafana.") from None

    status = response.status_code
    retry_after = response.headers.get("Retry-After")
    if retry_after:
        retry_after = retry_after.replace(token, "[redacted]")
    if status == 401:
        raise GrafanaAPIError(
            "Grafana authentication failed (HTTP 401).",
            status_code=status,
        )
    if status == 403:
        raise GrafanaAPIError(
            "Grafana authorization failed (HTTP 403); the service-account "
            "token may lack permission for this operation.",
            status_code=status,
        )
    if status == 404:
        raise GrafanaAPIError(
            "Grafana resource or API endpoint was not found (HTTP 404).",
            status_code=status,
        )
    if status == 429:
        raise GrafanaAPIError(
            "Grafana rate limit exceeded (HTTP 429).",
            status_code=status,
            retry_after=retry_after,
        )
    if not 200 <= status < 300:
        raise GrafanaAPIError(
            f"Grafana returned HTTP {status}.",
            status_code=status,
        )

    try:
        payload = response.json()
    except (ValueError, json.JSONDecodeError):
        raise GrafanaAPIError(
            "Grafana returned invalid JSON.",
            status_code=status,
        ) from None
    return _sanitize_value(payload, token), status, retry_after


def _tool_error(error: GrafanaAPIError) -> Dict[str, Any]:
    result: Dict[str, Any] = {"status": "error", "error": str(error)}
    if error.status_code is not None:
        result["http_status"] = error.status_code
    if error.retry_after:
        result["retry_after"] = error.retry_after
    return result


def _dashboard_metadata(payload: Any) -> List[Dict[str, Any]]:
    if not isinstance(payload, list) or not all(
        isinstance(item, dict) for item in payload
    ):
        raise GrafanaAPIError("Grafana returned an invalid dashboard search response.")
    return [
        {
            key: item[key]
            for key in ("uid", "title", "url", "folderTitle", "type")
            if key in item
        }
        for item in payload
    ]


def _collection_result(items: List[Dict[str, Any]]) -> CallToolResult:
    serialized = json.dumps(items, ensure_ascii=False, separators=(",", ":"))
    return CallToolResult(
        content=[TextContent(type="text", text=serialized)],
        structuredContent={"result": items},
    )


@mcp.tool()
def list_dashboards() -> Any:
    """List Grafana dashboards and their folder metadata."""
    try:
        payload, _, _ = _request("/api/search", {"type": "dash-db"})
        return _collection_result(_dashboard_metadata(payload))
    except GrafanaAPIError as error:
        return _tool_error(error)


@mcp.tool()
def search_dashboards(query: str) -> Any:
    """Search Grafana dashboards by title or keyword."""
    if not isinstance(query, str) or not query.strip():
        return {"status": "error", "error": "query must be a non-empty string."}
    try:
        payload, _, _ = _request(
            "/api/search",
            {"type": "dash-db", "query": query.strip()},
        )
        return _collection_result(_dashboard_metadata(payload))
    except GrafanaAPIError as error:
        return _tool_error(error)


@mcp.tool()
def get_dashboard(uid: str) -> Any:
    """Retrieve a complete Grafana dashboard configuration by UID."""
    if not isinstance(uid, str) or not uid.strip():
        return {"status": "error", "error": "uid must be a non-empty string."}
    try:
        payload, _, _ = _request(
            f"/api/dashboards/uid/{quote(uid.strip(), safe='')}"
        )
        if not isinstance(payload, dict):
            raise GrafanaAPIError("Grafana returned an invalid dashboard response.")
        dashboard = payload.get("dashboard")
        if not isinstance(dashboard, dict):
            raise GrafanaAPIError("Grafana returned an invalid dashboard response.")
        return payload
    except GrafanaAPIError as error:
        return _tool_error(error)


@mcp.tool()
def list_alert_rules() -> Any:
    """Retrieve provisioned Grafana alert rules."""
    try:
        payload, _, _ = _request("/api/v1/provisioning/alert-rules")
        if not isinstance(payload, list) or not all(
            isinstance(rule, dict) for rule in payload
        ):
            raise GrafanaAPIError("Grafana returned an invalid alert-rules response.")
        return _collection_result(payload)
    except GrafanaAPIError as error:
        return _tool_error(error)


@mcp.tool()
def get_alert_instances() -> Any:
    """Retrieve Grafana alert instances and their current states."""
    try:
        payload, _, _ = _request("/api/alertmanager/grafana/api/v2/alerts")
        if not isinstance(payload, list) or not all(
            isinstance(alert, dict) for alert in payload
        ):
            raise GrafanaAPIError(
                "Grafana returned an invalid alert-instances response."
            )
        return _collection_result(payload)
    except GrafanaAPIError as error:
        return _tool_error(error)


@mcp.tool()
def get_grafana_health() -> Dict[str, Any]:
    """Check Grafana API connectivity and return safe health metadata."""
    try:
        payload, _, _ = _request("/api/health")
        if not isinstance(payload, dict):
            raise GrafanaAPIError("Grafana returned an invalid health response.")
        result = {
            "status": "success",
            "connected": True,
        }
        for key in ("database", "version", "commit"):
            if key in payload:
                result[key] = payload[key]
        return result
    except GrafanaAPIError as error:
        result = {
            "status": "error",
            "connected": False,
            "error": str(error),
        }
        if error.status_code is not None:
            result["http_status"] = error.status_code
        return result


@mcp.resource("grafana://available")
def available_grafana() -> str:
    """Describe configured Grafana access without exposing credentials."""
    url = os.getenv("GRAFANA_URL", "").strip()
    token = os.getenv("GRAFANA_SERVICE_ACCOUNT_TOKEN", "").strip()
    try:
        _configuration()
        configured = True
    except GrafanaAPIError:
        configured = False
    return json.dumps(
        {
            "connection_configured": configured,
            "url_configured": bool(url),
            "authentication": {
                "service_account_token_configured": bool(token),
                "mode": "bearer" if token else "none",
            },
            "tools": list(GRAFANA_TOOLS),
            "supported_operations": [
                "GET /api/search?type=dash-db",
                "GET /api/dashboards/uid/{uid}",
                "GET /api/v1/provisioning/alert-rules",
                "GET /api/alertmanager/grafana/api/v2/alerts",
                "GET /api/health",
            ],
        },
        indent=2,
    )


if __name__ == "__main__":
    mcp.run(transport="stdio")
