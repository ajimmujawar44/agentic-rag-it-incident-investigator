"""Request schemas for incident investigations."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.common import JsonValue


class IncidentRequest(BaseModel):
    """Incident details supplied to a future investigation workflow."""

    model_config = ConfigDict(extra="forbid")

    incident_id: str | None = None
    description: str = Field(min_length=1)
    affected_service: str | None = None
    environment: str | None = None
    severity: str | None = None
    start_time: datetime | None = None
    end_time: datetime | None = None
    additional_context: dict[str, JsonValue] | None = None

    @model_validator(mode="after")
    def validate_incident_details(self) -> "IncidentRequest":
        if not self.description.strip():
            raise ValueError("description cannot be empty.")

        if self.start_time is not None and self.end_time is not None:
            start_is_aware = self.start_time.utcoffset() is not None
            end_is_aware = self.end_time.utcoffset() is not None
            if start_is_aware != end_is_aware:
                raise ValueError(
                    "start_time and end_time must both be timezone-aware or naive."
                )
            if self.start_time > self.end_time:
                raise ValueError("start_time must be earlier than or equal to end_time.")

        return self
