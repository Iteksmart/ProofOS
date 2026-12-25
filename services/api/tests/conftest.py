"""Shared fixtures. Environment must be set before the app is imported."""
from __future__ import annotations

import os

os.environ.setdefault("DATABASE_URL", "sqlite:///./test_proofos.db")
os.environ.setdefault("JWT_SECRET", "test-secret-with-at-least-32-characters")
os.environ.setdefault("PROOF_SIGNING_SEED_HEX", "00" * 32)

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, event, inspect, text


@event.listens_for(Engine, "connect")
def _fast_throwaway_database(connection, _record):
    """Test databases are rebuilt for every test, so waiting for each write to reach the disk only costs time."""
    if type(connection).__module__.startswith("sqlite3"):
        connection.execute("PRAGMA synchronous=OFF")
        connection.execute("PRAGMA journal_mode=MEMORY")


_EMPTY = """
DO $$ DECLARE r record; BEGIN
  SET LOCAL session_replication_role = replica;
  FOR r IN SELECT tablename FROM pg_tables WHERE schemaname = 'public' LOOP EXECUTE format('DELETE FROM %I', r.tablename); END LOOP;
  FOR r IN SELECT sequencename FROM pg_sequences WHERE schemaname = 'public' AND last_value IS NOT NULL LOOP
    PERFORM setval(format('%I', r.sequencename)::regclass, 1, false); END LOOP;
END $$"""


_built: list[bool] = []


@pytest.fixture()
def client(monkeypatch):
    from app.core.db import Base, engine
    from app import main
    from app.main import app

    if engine.dialect.name == "postgresql":  # building the tables for every test is slow there; empty them instead
        if not _built or not inspect(engine).has_table("orgs"):  # test_api.py removes the tables when it is done
            main.init_db()
            _built.append(True)
        monkeypatch.setattr(main, "init_db", lambda: None)
        with engine.begin() as connection:
            connection.execute(text(_EMPTY))
        with TestClient(app) as c:
            yield c
        return
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    with TestClient(app) as c:
        yield c
    Base.metadata.drop_all(bind=engine)


@pytest.fixture()
def auth_client(client):
    r = client.post("/v1/auth/bootstrap", json={"name": "Test Org"})
    assert r.status_code == 201, r.text
    data = r.json()
    client.headers.update({"Authorization": f"Bearer {data['access_token']}"})
    return client, data["org"]["id"], data["access_token"]


@pytest.fixture(autouse=True)
def _reset_rate_limiters():
    """The limiters are process-wide; each test starts with a clean window."""
    from app.core import security

    for limiter in (security.login_limiter, security.password_reset_limiter, security.enroll_limiter, security.enroll_failure_limiter):
        limiter._hits.clear()
    yield


@pytest.fixture(autouse=True)
def _offline_kev(monkeypatch):
    """Tests never reach CISA; a test that needs KEV entries patches kev.catalog itself."""
    from app.services import kev

    monkeypatch.setattr(kev, "catalog", lambda *a, **k: {})
