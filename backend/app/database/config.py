"""Database URL loading without logging connection credentials."""

import os
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError


BACKEND_ENV_PATH = Path(__file__).resolve().parents[2] / ".env"


class DatabaseConfigurationError(ValueError):
    """Raised when database configuration is missing or invalid."""


def load_database_url() -> URL | None:
    load_dotenv(BACKEND_ENV_PATH, override=False)

    raw_url = os.getenv("DATABASE_URL", "").strip()
    if raw_url:
        try:
            url = make_url(raw_url)
        except ArgumentError as error:
            url = None
        if url is not None:
            if not url.drivername.startswith("postgresql"):
                url = None
            else:
                host_is_valid = (
                    bool(url.host)
                    and "@" not in url.host
                    and not any(
                        character.isspace() for character in url.host
                    )
                )
                if not (
                    host_is_valid
                    and url.username
                    and url.password
                    and url.database
                ):
                    url = None
            if url is not None:
                return url.set(drivername="postgresql+psycopg")

    names = (
        "POSTGRES_HOST",
        "POSTGRES_PORT",
        "POSTGRES_DB",
        "POSTGRES_USER",
        "POSTGRES_PASSWORD",
    )
    values = {name: os.getenv(name, "").strip() for name in names}
    if not any(values.values()):
        return None

    missing = [name for name, value in values.items() if not value]
    if missing:
        raise DatabaseConfigurationError(
            "PostgreSQL configuration is incomplete: "
            + ", ".join(missing)
            + "."
        )

    try:
        port = int(values["POSTGRES_PORT"])
    except ValueError as error:
        raise DatabaseConfigurationError(
            "POSTGRES_PORT must be an integer."
        ) from error
    if not 1 <= port <= 65535:
        raise DatabaseConfigurationError(
            "POSTGRES_PORT must be between 1 and 65535."
        )

    return URL.create(
        drivername="postgresql+psycopg",
        username=values["POSTGRES_USER"],
        password=values["POSTGRES_PASSWORD"],
        host=values["POSTGRES_HOST"],
        port=port,
        database=values["POSTGRES_DB"],
    )
