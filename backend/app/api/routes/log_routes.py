"""Read-only search over the processed application log datasets."""

from datetime import datetime, timezone
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query

from app.mcp_servers.log_mcp_server import (
    PROCESSED_DATASETS,
    _load_processed_logs,
    _record_time,
)
from app.schemas.logs import ApplicationLog

router = APIRouter(tags=["logs"])
_SERVICE_BY_DATASET = {
    path.name: "payment-api" if path.stem == "payment_api_logs" else "Apache"
    for path in PROCESSED_DATASETS
}


def _parse_bound(value: datetime | None, name: str) -> float | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.timestamp()


def _normalize_record(record: dict[str, Any]) -> ApplicationLog:
    dataset = str(record["source_dataset"])
    source_name = dataset.rsplit("/", 1)[-1]
    timestamp = record.get("timestamp") or record.get("Time") or ""
    level = str(record.get("level") or record.get("Level") or "UNKNOWN").upper()
    if level == "WARN":
        level = "WARNING"

    message_parts = []
    for value in (
        record.get("Content"),
        record.get("event"),
        record.get("error_message"),
    ):
        text = str(value).strip() if value is not None else ""
        if text and text not in message_parts:
            message_parts.append(text)
    if record.get("http_status"):
        message_parts.append(f"HTTP {record['http_status']}")

    service = record.get("service") or record.get("service_name")
    if not service:
        service = _SERVICE_BY_DATASET.get(source_name, source_name)

    return ApplicationLog(
        timestamp=str(timestamp),
        level=level,
        service=str(service),
        message=" · ".join(message_parts),
        source=source_name,
    )


@router.get("/logs", response_model=list[ApplicationLog])
def search_application_logs(
    service: Annotated[str | None, Query(max_length=100)] = None,
    level: Annotated[str | None, Query(max_length=30)] = None,
    search: Annotated[str | None, Query(max_length=500)] = None,
    from_time: Annotated[datetime | None, Query(alias="from")] = None,
    to_time: Annotated[datetime | None, Query(alias="to")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 500,
) -> list[ApplicationLog]:
    """Return matching records from the processed payment and Apache log files."""
    start = _parse_bound(from_time, "from")
    end = _parse_bound(to_time, "to")
    if start is not None and end is not None and start > end:
        raise HTTPException(
            status_code=422,
            detail="'from' must be earlier than or equal to 'to'.",
        )

    normalized_service = service.strip().casefold() if service else ""
    normalized_level = level.strip().upper() if level else ""
    normalized_search = search.strip().casefold() if search else ""
    matches = []
    for record in _load_processed_logs():
        normalized = _normalize_record(record)
        if normalized_service and normalized.service.casefold() != normalized_service:
            continue
        if normalized_level and normalized.level != normalized_level:
            continue
        if normalized_search and normalized_search not in normalized.message.casefold():
            continue
        record_time = _record_time(record)
        if start is not None and record_time < start:
            continue
        if end is not None and record_time > end:
            continue
        matches.append((record_time, normalized))

    matches.sort(key=lambda item: item[0], reverse=True)
    return [record for _, record in matches[:limit]]
