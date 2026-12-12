from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from sqlalchemy import Engine, MetaData, create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

NAMING_CONVENTION: dict[str, str] = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    """Declarative base for all SQLAlchemy ORM models."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None


def create_engine_from_url(database_url: str) -> Engine:
    """Build a SQLAlchemy engine configured for PostgreSQL or SQLite."""
    connect_args: dict[str, Any] = {}
    engine_kwargs: dict[str, Any] = {"future": True, "pool_pre_ping": True}
    if database_url.startswith("sqlite"):
        connect_args["check_same_thread"] = False
        engine_kwargs.pop("pool_pre_ping", None)
    return create_engine(database_url, connect_args=connect_args, **engine_kwargs)


def get_engine() -> Engine:
    """Return the lazily-initialized singleton SQLAlchemy engine."""
    global _engine
    if _engine is None:
        from app.settings import get_settings

        _engine = create_engine_from_url(get_settings().database_url)
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    """Return the lazily-initialized sessionmaker bound to the active engine."""
    global _session_factory
    if _session_factory is None:
        _session_factory = sessionmaker(
            bind=get_engine(),
            autoflush=False,
            autocommit=False,
            expire_on_commit=False,
        )
    return _session_factory


def configure_engine(engine: Engine) -> sessionmaker[Session]:
    """Override the module-level engine and session factory (primarily for tests)."""
    global _engine, _session_factory
    _engine = engine
    _session_factory = sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
    return _session_factory


def reset_db_engine() -> None:
    """Dispose and clear the cached engine and session factory."""
    global _engine, _session_factory
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _session_factory = None


def get_db() -> Iterator[Session]:
    """FastAPI dependency yielding a scoped SQLAlchemy Session."""
    session = get_session_factory()()
    try:
        yield session
    finally:
        session.close()


def readiness_check(session: Session | None = None) -> dict[str, Any]:
    """Verify database connectivity and inspect the active Alembic schema revision."""
    owns_session = session is None
    db = session if session is not None else get_session_factory()()
    try:
        db.execute(text("SELECT 1"))
        revision: str | None = None
        try:
            revision = db.execute(text("SELECT version_num FROM alembic_version LIMIT 1")).scalar()
        except SQLAlchemyError:
            db.rollback()
            revision = None
        return {
            "ready": True,
            "database": "ok",
            "alembic_revision": revision,
        }
    except SQLAlchemyError as exc:
        return {
            "ready": False,
            "database": "error",
            "alembic_revision": None,
            "detail": str(exc.__class__.__name__),
        }
    finally:
        if owns_session:
            db.close()
