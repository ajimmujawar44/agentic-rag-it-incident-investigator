"""Response model for normalized, source-backed application log records."""

from pydantic import BaseModel, ConfigDict, Field


class ApplicationLog(BaseModel):
    model_config = ConfigDict(extra="forbid")

    timestamp: str = Field(min_length=1)
    level: str = Field(min_length=1)
    service: str = Field(min_length=1)
    message: str
    source: str = Field(min_length=1)
