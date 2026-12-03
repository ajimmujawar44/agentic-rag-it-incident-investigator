"""Environment-backed settings for the FastAPI application."""

from dataclasses import dataclass
import math
import os


@dataclass(frozen=True)
class Settings:
    application_name: str = "Incident Investigator API"
    application_version: str = "1.0.0"
    app_environment: str | None = None
    cors_origins: tuple[str, ...] = ()
    investigation_timeout_seconds: float = 300.0
    demo_access_code: str | None = None
    auth_signing_key: str | None = None
    auth_token_ttl_seconds: int = 900

    def __post_init__(self) -> None:
        if (
            not math.isfinite(self.investigation_timeout_seconds)
            or self.investigation_timeout_seconds <= 0
        ):
            raise ValueError(
                "investigation_timeout_seconds must be a positive number."
            )
        if (
            isinstance(self.auth_token_ttl_seconds, bool)
            or not isinstance(self.auth_token_ttl_seconds, int)
            or self.auth_token_ttl_seconds <= 0
        ):
            raise ValueError("auth_token_ttl_seconds must be a positive integer.")

    @property
    def auth_is_configured(self) -> bool:
        return bool(
            self.demo_access_code
            and self.demo_access_code.strip()
            and self.auth_signing_key
            and len(self.auth_signing_key.encode("utf-8")) >= 32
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
        try:
            auth_token_ttl_seconds = int(
                os.getenv("AUTH_TOKEN_TTL_SECONDS", "900")
            )
        except ValueError as error:
            raise ValueError(
                "AUTH_TOKEN_TTL_SECONDS must be a positive integer."
            ) from error
        return cls(
            application_name=os.getenv(
                "APP_NAME", "Incident Investigator API"
            ),
            application_version=os.getenv("APP_VERSION", "1.0.0"),
            app_environment=os.getenv("APP_ENV", "").strip().lower() or None,
            cors_origins=cors_origins,
            investigation_timeout_seconds=timeout_seconds,
            demo_access_code=os.getenv("DEMO_ACCESS_CODE") or None,
            auth_signing_key=os.getenv("AUTH_SIGNING_KEY") or None,
            auth_token_ttl_seconds=auth_token_ttl_seconds,
        )