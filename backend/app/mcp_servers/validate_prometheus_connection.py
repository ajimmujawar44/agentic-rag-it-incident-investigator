"""Safely validate live Prometheus API access using configured credentials."""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Optional, Tuple
from urllib.parse import urlsplit

from app.mcp_servers import prometheus_mcp_server as prometheus


def _validate_operation(
    name: str,
    endpoint: str,
    params: Optional[Dict[str, str]],
    validate: Callable[[Dict[str, Any]], Tuple[bool, Dict[str, Any]]],
) -> Tuple[Dict[str, Any], bool]:
    try:
        payload, status_code = prometheus._request_with_status(endpoint, params)
        structurally_valid, details = validate(payload["data"])
        return (
            {
                "operation": name,
                "http_status": status_code,
                "success": structurally_valid,
                "response_structure_valid": structurally_valid,
                **details,
                **(
                    {}
                    if structurally_valid
                    else {"error": "Prometheus returned an invalid response structure."}
                ),
            },
            False,
        )
    except prometheus.PrometheusAPIError as error:
        auth_failure = error.status_code in {401, 403}
        return (
            {
                "operation": name,
                "http_status": error.status_code,
                "success": False,
                "response_structure_valid": False,
                "error": str(error),
            },
            auth_failure,
        )


def _health(data: Dict[str, Any]) -> Tuple[bool, Dict[str, Any]]:
    version = data.get("version")
    valid = isinstance(version, str) or version is None
    return valid, {"version": version if valid else None}


def _instant_query(data: Dict[str, Any]) -> Tuple[bool, Dict[str, Any]]:
    results = data.get("result")
    if not isinstance(results, list):
        return False, {"series_count": None}

    up_count = 0
    down_count = 0
    for series in results:
        if not isinstance(series, dict):
            return False, {"series_count": None}
        value = series.get("value")
        if (
            isinstance(value, list)
            and len(value) >= 2
            and value[1] == "1"
        ):
            up_count += 1
        elif (
            isinstance(value, list)
            and len(value) >= 2
            and value[1] == "0"
        ):
            down_count += 1
    return True, {
        "series_count": len(results),
        "up_targets": up_count,
        "down_targets": down_count,
        "up_value_meaning": "1 means target is up; 0 means target is down.",
    }


def _range_query(data: Dict[str, Any]) -> Tuple[bool, Dict[str, Any]]:
    results = data.get("result")
    valid = isinstance(results, list) and all(
        isinstance(series, dict)
        and isinstance(series.get("values"), list)
        for series in results
    )
    return valid, {"series_count": len(results) if valid else None}


def _targets(data: Dict[str, Any]) -> Tuple[bool, Dict[str, Any]]:
    active = data.get("activeTargets")
    dropped = data.get("droppedTargets", [])
    valid = (
        isinstance(active, list)
        and all(isinstance(target, dict) for target in active)
        and isinstance(dropped, list)
        and all(isinstance(target, dict) for target in dropped)
    )
    return valid, {
        "target_count": len(active) if valid else None,
        "dropped_target_count": len(dropped) if valid else None,
    }


def _alerts(data: Dict[str, Any]) -> Tuple[bool, Dict[str, Any]]:
    alerts = data.get("alerts")
    valid = isinstance(alerts, list) and all(
        isinstance(alert, dict) for alert in alerts
    )
    return valid, {"active_alert_count": len(alerts) if valid else None}


def _provider_category(url: str) -> str:
    hostname = (urlsplit(url).hostname or "").lower()
    if hostname.endswith("grafana.net"):
        return "grafana-cloud"
    if hostname in {"localhost", "127.0.0.1", "::1"}:
        return "local"
    return "other"


def validate_connection() -> Dict[str, Any]:
    url, token, username = prometheus._configuration()
    auth_mode = "basic" if token and username else "bearer" if token else "none"
    report: Dict[str, Any] = {
        "url_configured": True,
        "provider_category": _provider_category(url),
        "authentication_mode": auth_mode,
        "operations": [],
    }

    health, stop = _validate_operation(
        "health/buildinfo", "status/buildinfo", None, _health
    )
    report["operations"].append(health)
    if stop or not health["success"]:
        report["operations"].extend(
            {
                "operation": name,
                "http_status": None,
                "success": False,
                "response_structure_valid": False,
                "error": "Not attempted because the health check failed.",
            }
            for name in ("query", "query_range", "targets", "alerts")
        )
        return report

    now = time.time()
    start = now - 300
    end = now
    operations = (
        (
            "query",
            "query",
            {"query": "up"},
            _instant_query,
        ),
        (
            "query_range",
            "query_range",
            {
                "query": "up",
                "start": str(start),
                "end": str(end),
                "step": "60s",
            },
            _range_query,
        ),
        ("targets", "targets", None, _targets),
        ("alerts", "alerts", None, _alerts),
    )
    for name, endpoint, params, validator in operations:
        result, stop = _validate_operation(name, endpoint, params, validator)
        report["operations"].append(result)
        if stop:
            break
    return report


def main() -> None:
    try:
        report = validate_connection()
    except prometheus.PrometheusAPIError as error:
        report = {
            "url_configured": False,
            "live_connection_successful": False,
            "error": str(error),
            "operations": [],
        }

    report["live_connection_successful"] = bool(
        report["operations"]
        and all(operation["success"] for operation in report["operations"])
    )
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
