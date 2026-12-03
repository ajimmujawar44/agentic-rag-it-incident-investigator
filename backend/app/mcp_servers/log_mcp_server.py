"""MCP tools and a resource for searching the processed local log datasets."""

from __future__ import annotations

import csv
import json
import re
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from mcp.server.fastmcp import FastMCP

BACKEND_ROOT = Path(__file__).resolve().parents[2]
LOGS_ROOT = BACKEND_ROOT / "data" / "logs"
PROCESSED_DATASETS = (
    LOGS_ROOT / "processed" / "Apache_log.csv",
    LOGS_ROOT / "processed" / "payment_api_logs.csv",
)
AVAILABLE_DATASETS = (
    LOGS_ROOT / "processed" / "Apache_log.csv",
    LOGS_ROOT / "processed" / "payment_api_logs.csv",
    LOGS_ROOT / "raw" / "Apache.log",
    LOGS_ROOT / "raw" / "payment_api_logs.jsonl",
)

mcp = FastMCP("log-mcp-server")


def _record_time(record: Dict[str, Any]) -> float:
    value = record.get("timestamp") or record.get("Time")
    if not value:
        return float("-inf")
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        try:
            parsed = datetime.strptime(str(value), "%a %b %d %H:%M:%S %Y")
        except ValueError:
            return float("-inf")
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def _validate_limit(limit: int) -> None:
    if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
        raise ValueError("limit must be a positive integer.")


@lru_cache(maxsize=1)
def _load_processed_logs() -> Tuple[Dict[str, Any], ...]:
    """Load the structured processed CSV logs once for reuse across tool calls."""
    records: List[Dict[str, Any]] = []
    for path in PROCESSED_DATASETS:
        with path.open("r", encoding="utf-8-sig", newline="") as source:
            for row in csv.DictReader(source):
                row["source_dataset"] = path.relative_to(BACKEND_ROOT).as_posix()
                records.append(row)
    return tuple(records)


def _ordered_logs() -> List[Dict[str, Any]]:
    return sorted(
        _load_processed_logs(),
        key=_record_time,
        reverse=True,
    )


def _dataset_description(path: Path) -> Dict[str, Any]:
    """Describe one real log file without returning its records."""
    relative_path = path.relative_to(BACKEND_ROOT).as_posix()
    if path.suffix.casefold() == ".csv":
        with path.open("r", encoding="utf-8-sig", newline="") as source:
            reader = csv.DictReader(source)
            fields = reader.fieldnames or []
            count = sum(1 for _ in reader)
        indexed = path in PROCESSED_DATASETS
    elif path.suffix.casefold() == ".jsonl":
        count = 0
        fields: List[str] = []
        with path.open("r", encoding="utf-8") as source:
            for line in source:
                if not line.strip():
                    continue
                count += 1
                if not fields:
                    value = json.loads(line)
                    if isinstance(value, dict):
                        fields = list(value)
        indexed = False
    else:
        with path.open("r", encoding="utf-8", errors="replace") as source:
            count = sum(1 for line in source if line.strip())
        fields = ["raw_line"]
        indexed = False

    return {
        "dataset": relative_path,
        "format": path.suffix.lstrip(".").casefold() or "text",
        "fields": fields,
        "record_count": count,
        "used_by_tools": indexed,
    }


@lru_cache(maxsize=1)
def _available_dataset_descriptions() -> Tuple[Dict[str, Any], ...]:
    return tuple(_dataset_description(path) for path in AVAILABLE_DATASETS)


@mcp.tool()
def get_recent_logs(limit: int = 20) -> List[Dict[str, Any]]:
    """Return up to limit recent records from the processed log datasets."""
    _validate_limit(limit)
    return _ordered_logs()[:limit]


@mcp.tool()
def search_logs(keyword: str, limit: int = 20) -> List[Dict[str, Any]]:
    """Search all fields of processed log records for a case-insensitive keyword."""
    _validate_limit(limit)
    if not isinstance(keyword, str) or not keyword.strip():
        raise ValueError("keyword must be a non-empty string.")
    needle = keyword.casefold()
    matches = [
        record
        for record in _ordered_logs()
        if any(needle in str(value).casefold() for value in record.values())
    ]
    return matches[:limit]


@mcp.tool()
def filter_logs_by_level(level: str, limit: int = 20) -> List[Dict[str, Any]]:
    """Return records at a supported severity level, newest first."""
    _validate_limit(limit)
    if not isinstance(level, str) or not level.strip():
        raise ValueError("level must be a non-empty string.")
    supported_levels = sorted(
        {
            str(record.get("level") or record.get("Level")).upper()
            for record in _load_processed_logs()
            if record.get("level") or record.get("Level")
        }
    )
    requested_level = level.strip().upper()
    if requested_level not in supported_levels:
        raise ValueError(
            f"Unsupported level {level!r}. Available levels: "
            f"{', '.join(supported_levels)}."
        )
    matches = [
        record
        for record in _ordered_logs()
        if str(record.get("level") or record.get("Level")).upper()
        == requested_level
    ]
    return matches[:limit]


@mcp.tool()
def get_error_logs(limit: int = 20) -> List[Dict[str, Any]]:
    """Return records marked as errors or containing error details."""
    _validate_limit(limit)
    error_pattern = re.compile(r"\b(error|exception|failed|failure)\b", re.IGNORECASE)

    def is_error(record: Dict[str, Any]) -> bool:
        level = str(record.get("level") or record.get("Level") or "").upper()
        if level in {"ERROR", "CRITICAL", "FATAL"}:
            return True
        if record.get("error_code") or record.get("error_message"):
            return True
        return bool(
            error_pattern.search(
                str(record.get("Content") or record.get("event") or "")
            )
        )

    return [record for record in _ordered_logs() if is_error(record)][:limit]


@mcp.resource("logs://available")
def available_logs() -> str:
    """Describe available log datasets, fields, counts, and tool coverage."""
    return json.dumps(
        {"datasets": list(_available_dataset_descriptions())},
        ensure_ascii=False,
        indent=2,
    )


if __name__ == "__main__":
    mcp.run(transport="stdio")
