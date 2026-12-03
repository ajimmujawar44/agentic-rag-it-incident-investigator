"""Structured application logging and request correlation context."""

from contextvars import ContextVar
from datetime import datetime, timezone
import json
import logging

request_id_context: ContextVar[str | None] = ContextVar(
    "request_id", default=None
)


class StructuredLogFormatter(logging.Formatter):
    """Render fixed event fields as JSON without serializing arbitrary extras."""

    _field_names = (
        "event",
        "request_id",
        "method",
        "path",
        "status_code",
        "duration_ms",
        "exception_type",
    )

    def format(self, record: logging.LogRecord) -> str:
        timestamp = datetime.fromtimestamp(record.created, timezone.utc)
        payload: dict[str, object] = {
            "timestamp": timestamp.isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        request_id = getattr(record, "request_id", None) or request_id_context.get()
        if request_id:
            payload["request_id"] = request_id
        for field in self._field_names:
            value = getattr(record, field, None)
            if value is not None and field != "request_id":
                payload[field] = value
        return json.dumps(payload, ensure_ascii=True, separators=(",", ":"))


def configure_logging() -> None:
    root_logger = logging.getLogger()
    if any(
        getattr(handler, "_incident_api_structured", False)
        for handler in root_logger.handlers
    ):
        return

    handler = logging.StreamHandler()
    handler.setFormatter(StructuredLogFormatter())
    setattr(handler, "_incident_api_structured", True)
    root_logger.addHandler(handler)
    if root_logger.level > logging.INFO:
        root_logger.setLevel(logging.INFO)