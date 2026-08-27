"""Database engine, session, and declarative base.

SQLite settings applied on every connection, per ADR-010. Both of them are the
kind that produce confusing bug reports when absent rather than obvious errors.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import DateTime, Engine, TypeDecorator, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

__all__ = ["Base", "UtcDateTime", "create_database_engine", "session_scope"]


class UtcDateTime(TypeDecorator[datetime]):
    """A timestamp that is still timezone-aware after a round trip.

    SQLite has no timestamp type: ``DateTime(timezone=True)`` is honoured on
    the way in and silently dropped on the way out, so every datetime read back
    is naive. Nothing complains, and the value is correct -- it is UTC -- but
    it no longer says so.

    That is not a cosmetic loss. FastAPI serialises a naive datetime without an
    offset, and ``new Date("2026-08-27T20:26:22")`` in a browser parses it as
    *local* time: four hours out on this machine, and a different amount of
    wrong on every other one. Found by reading an end-to-end response rather
    than by any test, because every test compared datetimes to other datetimes
    from the same source.

    Stored as UTC always, including a naive input, which is assumed to be UTC
    rather than guessed at from the local zone.
    """

    impl = DateTime
    cache_ok = True

    def process_bind_param(
        self, value: datetime | None, dialect: object
    ) -> datetime | None:
        """Normalise to UTC before writing."""
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)

    def process_result_value(
        self, value: datetime | None, dialect: object
    ) -> datetime | None:
        """Say what the stored value has always meant."""
        if value is None:
            return None
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value


class Base(DeclarativeBase):
    """Declarative base for every table."""


@event.listens_for(Engine, "connect")
def _configure_sqlite(dbapi_connection: Any, _record: Any) -> None:
    """Apply per-connection SQLite pragmas.

    ``foreign_keys`` is off by default in SQLite, which means a schema can
    declare constraints the database then quietly declines to enforce -- the
    worst of both worlds, since the code trusts them.

    ``journal_mode=WAL`` lets readers proceed during a write. Without it a long
    synthesis holding a write transaction blocks the UI's polling, which
    presents as "the app froze" rather than as a lock.
    """
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        # Wait rather than failing immediately when another writer holds the
        # lock. Five seconds is far longer than any write here should take.
        cursor.execute("PRAGMA busy_timeout=5000")
    finally:
        cursor.close()


def create_database_engine(path: Path, *, echo: bool = False) -> Engine:
    """Create an engine for a SQLite file, creating its directory if needed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    return create_engine(f"sqlite:///{path}", echo=echo, future=True)


@contextmanager
def session_scope(engine: Engine) -> Iterator[Session]:
    """A transactional session that commits on success and rolls back on error.

    Rolling back on *any* exception rather than only on database errors: a
    failure partway through a multi-step write should leave nothing behind,
    whatever caused it.
    """
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
