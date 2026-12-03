"""Environment-backed settings for the FastAPI application."""

from dataclasses import dataclass
import math
import os


@dataclass(frozen=True)
class Settings:
    application_name: str = "Incident Investigator API"
    application_version: str = "1.0.0"
    cors_origins: tuple[str, ...] = ()
    investigation_timeout_seconds: float = 300.0

    def __post_init__(self) -> None:
        if (
            not math.isfinite(self.investigation_timeout_seconds)
            or self.investigation_timeout_seconds <= 0
        ):
            raise ValueError(
                "investigation_timeout_seconds must be a positive number."
            )

    @classmethod
    def from_environment(cls) -> "Settings":
        raw_origins = os.getenv("CORS_ORIGINS", "")
        cors_origins = tuple(
            dict.fromkeys(
                origin.strip()
                for origin in raw_origins.split(",")
                if origin.strip()
            )
        )
        try:
            timeout_seconds = float(
                os.getenv("INVESTIGATION_TIMEOUT_SECONDS", "300")
            )
        except ValueError as error:
            raise ValueError(
                "INVESTIGATION_TIMEOUT_SECONDS must be a positive number."
            ) from error
        return cls(
            application_name=os.getenv(
                "APP_NAME", "Incident Investigator API"
            ),
            application_version=os.getenv("APP_VERSION", "1.0.0"),
            cors_origins=cors_origins,
            investigation_timeout_seconds=timeout_seconds,
        )