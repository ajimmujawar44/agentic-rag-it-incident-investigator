"""Remove secret-bearing and evaluation-only fields before persistence."""

import math
import os
import re
from datetime import date, datetime
from enum import Enum
from typing import Any
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

_SECRET_FIELD = re.compile(
    r"(?:api[_-]?key|access[_-]?token|password|secret|credential)",
    re.IGNORECASE,
)
_INLINE_SECRET = re.compile(
    r"(?i)\b(api[_ -]?key|access[_ -]?token|password|secret|credential)"
    r"(\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;]+)"
)
_EVALUATION_FIELDS = {"scenario_label", "is_anomaly"}


def _secret_values() -> list[str]:
    secrets = [
        value
        for name, value in os.environ.items()
        if _SECRET_FIELD.search(name) and len(value) >= 8
    ]
    raw_url = os.getenv("DATABASE_URL", "")
    if raw_url:
        try:
            password = make_url(raw_url).password
        except ArgumentError:
            password = None
        if password and len(password) >= 8:
            secrets.append(password)
    return sorted(set(secrets), key=len, reverse=True)


def _sanitize_string(value: str, secrets: list[str]) -> str:
    value = _INLINE_SECRET.sub(r"\1\2[redacted]", value)
    for secret in secrets:
        value = value.replace(secret, "[redacted]")
    return value


def sanitize_for_persistence(value: Any) -> Any:
    secrets = _secret_values()

    def sanitize(item: Any) -> Any:
        if isinstance(item, BaseModel):
            return sanitize(item.model_dump(mode="json"))
        if isinstance(item, dict):
            result = {}
            for key, child in item.items():
                normalized_key = str(key).casefold()
                if normalized_key in _EVALUATION_FIELDS or _SECRET_FIELD.search(
                    normalized_key
                ):
                    continue
                result[str(key)] = sanitize(child)
            return result
        if isinstance(item, (list, tuple)):
            return [sanitize(child) for child in item]
        if isinstance(item, str):
            return _sanitize_string(item, secrets)
        if isinstance(item, Enum):
            return sanitize(item.value)
        if isinstance(item, (datetime, date)):
            return item.isoformat()
        if isinstance(item, UUID):
            return str(item)
        if isinstance(item, float) and not math.isfinite(item):
            return None
        if item is None or isinstance(item, (str, bool, int, float)):
            return item
        return _sanitize_string(str(item), secrets)

    return sanitize(value)
