from __future__ import annotations

import sys
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import create_engine, pool

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))

from app.database.base import Base
from app.database import models as _models
from app.database.config import DatabaseConfigurationError, load_database_url

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    raise RuntimeError(
        "Offline migrations are disabled because database credentials must not "
        "be written to generated SQL."
    )


def run_migrations_online() -> None:
    try:
        url = load_database_url()
    except DatabaseConfigurationError as error:
        raise RuntimeError(str(error)) from error
    if url is None:
        raise RuntimeError("PostgreSQL database configuration is required.")

    connectable = create_engine(
        url,
        poolclass=pool.NullPool,
        pool_pre_ping=True,
        echo=False,
    )
    try:
        with connectable.connect() as connection:
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
                compare_type=True,
                render_as_batch=False,
            )
            with context.begin_transaction():
                context.run_migrations()
    finally:
        connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
