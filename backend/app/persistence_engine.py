"""SQLAlchemy engine factory for the staged database-portability migration.

The existing application continues to use app.database (SQLite) until each
application repository has been migrated and its contract tests pass.
"""
from __future__ import annotations

import os
from typing import Mapping

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine, URL, make_url


DATABASE_URL_ENV = "TAIMOBOT_DATABASE_URL"


def resolve_database_url(
    url: str | URL | None = None,
    environ: Mapping[str, str] | None = None,
) -> URL:
    """Resolve an explicit SQLAlchemy URL or TAIMOBOT_DATABASE_URL."""
    if isinstance(url, URL):
        return url

    raw_url = url
    if raw_url is None:
        source = os.environ if environ is None else environ
        raw_url = source.get(DATABASE_URL_ENV)

    if not isinstance(raw_url, str) or not raw_url.strip():
        raise ValueError(
            f"Database URL is required; set {DATABASE_URL_ENV}. "
            "The legacy SQLite application path is not changed by this module."
        )

    return make_url(raw_url.strip())


def create_database_engine(
    url: str | URL | None = None,
    *,
    echo: bool = False,
    environ: Mapping[str, str] | None = None,
) -> Engine:
    """Create a SQLAlchemy engine without opening a database connection."""
    resolved_url = resolve_database_url(url, environ=environ)
    backend = resolved_url.get_backend_name()

    engine_options = {
        "echo": echo,
        "pool_pre_ping": True,
    }

    if backend == "sqlite":
        engine_options["connect_args"] = {"timeout": 30}

    engine = create_engine(resolved_url, **engine_options)

    if backend == "sqlite":
        @event.listens_for(engine, "connect")
        def configure_sqlite_connection(dbapi_connection, connection_record):
            cursor = dbapi_connection.cursor()
            try:
                cursor.execute("PRAGMA foreign_keys = ON")
                cursor.execute("PRAGMA busy_timeout = 30000")
            finally:
                cursor.close()

    return engine
