"""MCP tools and a resource for the processed service metrics dataset."""

from __future__ import annotations

import csv
import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from mcp.server.fastmcp import FastMCP

BACKEND_ROOT = Path(__file__).resolve().parents[2]
METRICS_DATASET = (
    BACKEND_ROOT / "data" / "metrics" / "processed" / "service_metrics.csv"
)
EVALUATION_FIELDS = {"scenario_label", "is_anomaly"}
METRIC_FIELDS = (
    "cpu_usage_percent",
    "memory_usage_percent",
    "request_count",
    "error_count",
    "avg_latency_ms",
    "active_connections",
    "db_connections",
    "disk_usage_percent",
)

mcp = FastMCP("metrics-mcp-server")


def _validate_limit(limit: int) -> None:
    if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
        raise ValueError("limit must be a positive integer.")


@lru_cache(maxsize=1)
def _load_metrics() -> Tuple[Dict[str, str], ...]:
    """Load operational metric records once, excluding evaluation-only fields."""
    with METRICS_DATASET.open("r", encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        return tuple(
            {
                field: value
                for field, value in row.items()
                if field and field not in EVALUATION_FIELDS and value is not None
            }
            for row in reader
        )


def _ordered_metrics(
    service_name: Optional[str] = None,
) -> List[Dict[str, str]]:
    records = [
        record
        for record in _load_metrics()
        if service_name is None or record.get("service_name") == service_name
    ]
    return sorted(
        records,
        key=lambda record: record.get("timestamp", ""),
        reverse=True,
    )


def _metric_values(
    field: str, service_name: Optional[str], limit: int
) -> List[Dict[str, str]]:
    _validate_limit(limit)
    return [
        {
            key: record[key]
            for key in ("timestamp", "service_name", field)
            if key in record
        }
        for record in _ordered_metrics(service_name)[:limit]
    ]


@mcp.tool()
def get_latest_metrics(limit: int = 20) -> List[Dict[str, str]]:
    """Return up to limit operational records, newest first."""
    _validate_limit(limit)
    return _ordered_metrics()[:limit]


@mcp.tool()
def get_metrics_by_service(
    service_name: str, limit: int = 20
) -> List[Dict[str, str]]:
    """Return up to limit newest operational records for a service."""
    _validate_limit(limit)
    return _ordered_metrics(service_name)[:limit]


@mcp.tool()
def get_cpu_usage(
    service_name: Optional[str] = None, limit: int = 20
) -> List[Dict[str, str]]:
    """Return timestamps, services, and CPU usage."""
    return _metric_values("cpu_usage_percent", service_name, limit)


@mcp.tool()
def get_memory_usage(
    service_name: Optional[str] = None, limit: int = 20
) -> List[Dict[str, str]]:
    """Return timestamps, services, and memory usage."""
    return _metric_values("memory_usage_percent", service_name, limit)


@mcp.tool()
def get_latency_metrics(
    service_name: Optional[str] = None, limit: int = 20
) -> List[Dict[str, str]]:
    """Return timestamps, services, and average latency."""
    return _metric_values("avg_latency_ms", service_name, limit)


@mcp.tool()
def get_error_metrics(
    service_name: Optional[str] = None, limit: int = 20
) -> List[Dict[str, str]]:
    """Return timestamps, services, request counts, and error counts."""
    _validate_limit(limit)
    return [
        {
            key: record[key]
            for key in (
                "timestamp",
                "service_name",
                "request_count",
                "error_count",
            )
            if key in record
        }
        for record in _ordered_metrics(service_name)[:limit]
    ]


@mcp.tool()
def get_database_connections(
    service_name: Optional[str] = None, limit: int = 20
) -> List[Dict[str, str]]:
    """Return timestamps, services, and database connection counts."""
    return _metric_values("db_connections", service_name, limit)


@mcp.tool()
def get_service_summary(service_name: str) -> Dict[str, Any]:
    """Summarize available operational metrics for one service."""
    records = _ordered_metrics(service_name)
    summary: Dict[str, Any] = {
        "service_name": service_name,
        "record_count": len(records),
    }
    if not records:
        return summary

    averages_and_maxima = {
        "cpu_usage_percent": (
            "average_cpu_usage_percent",
            "maximum_cpu_usage_percent",
        ),
        "memory_usage_percent": (
            "average_memory_usage_percent",
            "maximum_memory_usage_percent",
        ),
        "avg_latency_ms": ("average_latency_ms", "maximum_latency_ms"),
    }
    for field, (average_key, maximum_key) in averages_and_maxima.items():
        values = [float(record[field]) for record in records if record.get(field)]
        if values:
            summary[average_key] = sum(values) / len(values)
            summary[maximum_key] = max(values)

    for field, summary_key in (
        ("request_count", "total_requests"),
        ("error_count", "total_errors"),
    ):
        values = [int(record[field]) for record in records if record.get(field)]
        if values:
            summary[summary_key] = sum(values)

    database_connections = [
        int(record["db_connections"])
        for record in records
        if record.get("db_connections")
    ]
    if database_connections:
        summary["maximum_db_connections"] = max(database_connections)
    return summary


def get_metrics_dataset_metadata() -> Dict[str, Any]:
    """Return provenance and coverage for the processed local sample dataset."""
    records = _load_metrics()
    with METRICS_DATASET.open("r", encoding="utf-8-sig", newline="") as source:
        source_fields = set(csv.DictReader(source).fieldnames or [])
    service_record_counts: Dict[str, int] = {}
    timestamps = []
    for record in records:
        service_name = record.get("service_name")
        if service_name:
            service_record_counts[service_name] = (
                service_record_counts.get(service_name, 0) + 1
            )
        timestamp = record.get("timestamp")
        if timestamp:
            timestamps.append(timestamp)
    return {
        "source_file": METRICS_DATASET.relative_to(BACKEND_ROOT).as_posix(),
        "data_type": "static_scenario_dataset",
        "is_live": False,
        "record_count": len(records),
        "available_services": sorted(service_record_counts),
        "service_record_counts": service_record_counts,
        "timestamp_start": min(timestamps) if timestamps else None,
        "timestamp_end": max(timestamps) if timestamps else None,
        "has_evaluation_labels": bool(source_fields & EVALUATION_FIELDS),
    }


@mcp.resource("metrics://available")
def available_metrics() -> str:
    """Describe the operational fields and coverage of the metrics dataset."""
    records = _load_metrics()
    fields = list(records[0]) if records else []
    metadata = get_metrics_dataset_metadata()
    supported_metrics = [field for field in METRIC_FIELDS if field in fields]
    return json.dumps(
        {
            "dataset": metadata["source_file"],
            "available_services": metadata["available_services"],
            "actual_metric_fields": fields,
            "record_count": metadata["record_count"],
            "service_record_counts": metadata["service_record_counts"],
            "data_type": metadata["data_type"],
            "is_live": metadata["is_live"],
            "timestamp_range": {
                "start": metadata["timestamp_start"],
                "end": metadata["timestamp_end"],
            },
            "supported_metrics": supported_metrics,
        },
        ensure_ascii=False,
        indent=2,
    )


if __name__ == "__main__":
    mcp.run(transport="stdio")
