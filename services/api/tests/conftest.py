"""Shared fixtures. Environment must be set before the app is imported."""
from __future__ import annotations

import os

os.environ.setdefault("DATABASE_URL", "sqlite:///./test_proofos.db")
os.environ.setdefault("JWT_SECRET", "test-secret-with-at-least-32-characters")
os.environ.setdefault("PROOF_SIGNING_SEED_HEX", "00" * 32)

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, event


@event.listens_for(Engine, "connect")
def _fast_throwaway_database(connection, _record):
    """Test databases are rebuilt for every test, so waiting for each write to reach the disk only costs time."""
    if type(connection).__module__.startswith("sqlite3"):
        connection.execute("PRAGMA synchronous=OFF")
        connection.execute("PRAGMA journal_mode=MEMORY")


@pytest.fixture()
def client():
    from app.core.db import Base, engine

    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    from app.main import app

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
