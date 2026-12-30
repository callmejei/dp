"""Database engine, sessions and small helpers."""

from datetime import UTC, datetime

from fastapi import Request
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

SCHEMA_REVISION = "0003"


def utcnow() -> datetime:
    return datetime.now(UTC)


def make_sessions(url: str) -> sessionmaker[Session]:
    engine = create_engine(url, pool_pre_ping=True, pool_size=10, max_overflow=10)
    return sessionmaker(engine, expire_on_commit=False)


def check_revision(sessions: sessionmaker[Session]) -> None:
    """The application never changes the schema itself; it refuses to run on the wrong one."""
    with sessions() as s:
        exists = s.scalar(text("SELECT to_regclass('dps.alembic_version') IS NOT NULL"))
        found = s.scalar(text("SELECT version_num FROM dps.alembic_version")) if exists else None
    if found != SCHEMA_REVISION:
        raise RuntimeError(f"Database is at version {found}, but {SCHEMA_REVISION} is needed. Run scripts/migrate.py.")


def db(request: Request):
    """One transaction per request, committed before the response is sent."""
    with request.app.state.sessions() as session, session.begin():
        yield session
