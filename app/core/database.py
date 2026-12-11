"""Async SQLAlchemy 2.0 database engine and SQLite PRAGMA configuration."""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import MetaData, event
from sqlalchemy import types as sqltypes
from sqlalchemy.dialects.sqlite import DATETIME as SQLITE_DATETIME
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.pool import NullPool

NAMING_CONVENTION: dict[str, str] = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    """Shared SQLAlchemy declarative base with deterministic constraint names."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class _UtcSqliteDateTime(SQLITE_DATETIME):
    """SQLite keeps no offset: store every datetime as UTC and hand it back tz-aware.

    Without this, naive values reach the API without a 'Z' (browsers read them as local time)
    and non-UTC aware values are written with their wall-clock time, silently shifted.
    """

    def bind_processor(self, dialect: Any) -> Any:
        base = super().bind_processor(dialect)

        def process(value: Any) -> Any:
            if isinstance(value, datetime) and value.tzinfo is not None:
                value = value.astimezone(UTC).replace(tzinfo=None)
            return base(value) if base else value

        return process

    def result_processor(self, dialect: Any, coltype: Any) -> Any:
        base = super().result_processor(dialect, coltype)

        def process(value: Any) -> Any:
            value = base(value) if base else value
            if isinstance(value, datetime) and value.tzinfo is None:
                value = value.replace(tzinfo=UTC)
            return value

        return process


def _register_sqlite_pragmas(engine: AsyncEngine, busy_timeout_ms: int) -> None:
    """Apply WAL mode, foreign keys, and busy timeout on every SQLite connection."""

    @event.listens_for(engine.sync_engine, "connect")
    def _set_sqlite_pragma(dbapi_connection: Any, _connection_record: Any) -> None:
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA synchronous=NORMAL")
            cursor.execute(f"PRAGMA busy_timeout={int(busy_timeout_ms)}")
        finally:
            cursor.close()


def create_sqlite_engine(
    database_url: str,
    *,
    echo: bool = False,
    busy_timeout_ms: int = 5000,
    use_null_pool: bool = False,
) -> AsyncEngine:
    """Build an async SQLite engine with concurrency-safe PRAGMA defaults."""
    engine_kwargs: dict[str, Any] = {
        "echo": echo,
        "connect_args": {"timeout": busy_timeout_ms / 1000.0, "check_same_thread": False},
    }
    if use_null_pool:
        engine_kwargs["poolclass"] = NullPool

    engine = create_async_engine(database_url, **engine_kwargs)
    dialect = engine.sync_engine.dialect
    dialect.colspecs = {**dialect.colspecs, sqltypes.DateTime: _UtcSqliteDateTime}
    _register_sqlite_pragmas(engine, busy_timeout_ms=busy_timeout_ms)
    return engine


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Create async session maker configured cleanly for async repositories."""
    return async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )
