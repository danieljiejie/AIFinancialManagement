from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

if TYPE_CHECKING:
    from fastapi.testclient import TestClient
    from sqlalchemy import Engine
    from sqlalchemy.orm import Session, sessionmaker


def _configure_sqlite_pragmas(engine: Engine) -> None:
    if engine.dialect.name != "sqlite":
        return
    from sqlalchemy import event

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_conn: Any, _connection_record: Any) -> None:
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.close()


def _truncate_all_tables(engine: Engine) -> None:
    from sqlalchemy import text

    from app.db import Base

    if engine.dialect.name == "postgresql":
        table_names = [table.name for table in Base.metadata.sorted_tables]
        if table_names:
            quoted = ", ".join(f'"{name}"' for name in table_names)
            with engine.begin() as conn:
                conn.execute(text(f"TRUNCATE TABLE {quoted} RESTART IDENTITY CASCADE"))
    else:
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)


@pytest.fixture
def db_url(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """Resolve test database URL: use TEST_DATABASE_URL (PostgreSQL) when set, else temp SQLite."""
    from app.settings import clear_settings_cache

    pg_url = os.environ.get("TEST_DATABASE_URL", "").strip()
    url = pg_url if pg_url else f"sqlite:///{(tmp_path / 'test_cashflow.db').as_posix()}"

    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("BROKER_MODE", "fake")
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("ALLOWED_SYMBOL", "SPY")
    monkeypatch.setenv("RECONCILE_MAX_ATTEMPTS", "5")
    monkeypatch.setenv("TOKEN_SIGNING_KEY", "test-signing-key-at-least-32-characters-long")
    clear_settings_cache()
    return url


@pytest.fixture
def db_engine(db_url: str) -> Iterator[Engine]:
    import app.models  # noqa: F401
    from app.db import Base, configure_engine, create_engine_from_url, reset_db_engine
    from app.settings import clear_settings_cache

    engine = create_engine_from_url(db_url)
    _configure_sqlite_pragmas(engine)
    Base.metadata.create_all(bind=engine)
    _truncate_all_tables(engine)
    configure_engine(engine)
    try:
        yield engine
    finally:
        reset_db_engine()
        engine.dispose()
        clear_settings_cache()


@pytest.fixture
def session_factory(db_engine: Engine) -> sessionmaker[Session]:
    from app.db import configure_engine

    return configure_engine(db_engine)


@pytest.fixture
def db_session(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    with session_factory() as session:
        yield session


@pytest.fixture
def client(session_factory: sessionmaker[Session]) -> Iterator[TestClient]:
    from fastapi.testclient import TestClient

    from app.main import create_app

    app = create_app()
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def seeded_data(session_factory: sessionmaker[Session]) -> dict[str, Any]:
    from app.cli import DEMO_MONTH, seed_demo_data

    return seed_demo_data(session_factory=session_factory, month=DEMO_MONTH)


@pytest.fixture
def login_helper(
    client: TestClient,
    seeded_data: dict[str, Any],
) -> Callable[[str, str], dict[str, Any]]:
    from app.cli import DEMO_EMAIL, DEMO_PASSWORD

    def _login(email: str = DEMO_EMAIL, password: str = DEMO_PASSWORD) -> dict[str, Any]:
        resp = client.post("/v1/auth/login", json={"email": email, "password": password})
        assert resp.status_code == 200, resp.text
        return resp.json()

    return _login


@pytest.fixture
def demo_auth_headers(login_helper: Callable[[str, str], dict[str, Any]]) -> dict[str, str]:
    from app.cli import DEMO_EMAIL, DEMO_PASSWORD

    tokens = login_helper(DEMO_EMAIL, DEMO_PASSWORD)
    return {"Authorization": f"Bearer {tokens['access_token']}"}


@pytest.fixture
def other_auth_headers(login_helper: Callable[[str, str], dict[str, Any]]) -> dict[str, str]:
    from app.cli import OTHER_EMAIL, OTHER_PASSWORD

    tokens = login_helper(OTHER_EMAIL, OTHER_PASSWORD)
    return {"Authorization": f"Bearer {tokens['access_token']}"}
