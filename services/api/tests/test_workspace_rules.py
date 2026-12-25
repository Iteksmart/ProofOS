"""The second barrier between workspaces: what the database refuses when the application forgets to filter.

The PostgreSQL tests run when DATABASE_URL points at PostgreSQL (CI does this); SQLite has no row rules.
"""
from __future__ import annotations

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core import workspace
from app.core.db import Base, SessionLocal, engine, get_db
from app.core.security import get_current_user
from app.models.models import Device, ProofRecord, SalesLead, TraceSpan, WebPushSubscription
from tests.test_tenant_isolation import _seed

postgres = pytest.mark.skipif(engine.dialect.name != "postgresql", reason="row rules need PostgreSQL")


@pytest.fixture
def two(auth_client):
    """Workspaces A and B, both with data."""
    c, org_a, token_a = auth_client
    _seed(c, org_a)
    b = c.post("/v1/auth/bootstrap", json={"name": "Workspace B"}).json()
    c.headers["Authorization"] = f"Bearer {b['access_token']}"
    _seed(c, b["org"]["id"])
    del c.headers["Authorization"]
    return c, org_a, {"Authorization": f"Bearer {token_a}"}, b["org"]["id"], {"Authorization": f"Bearer {b['access_token']}"}


# ------------------------------------------------------------------------------------------------ any database
def test_every_table_has_a_decision():
    undecided = [t.name for t in Base.metadata.sorted_tables
                 if workspace.rule_for(t) == (None, "") and t.name not in workspace.PLATFORM_ONLY]
    assert undecided == [], "say in app/core/workspace.py who may read these tables"


def test_a_kill_switch_stops_only_its_own_workspace(two):
    c, org_a, a, org_b, b = two
    assert c.post("/v1/ops/kill-switch", headers=b, json={"engaged": True, "reason": "ours"}).json()["engaged"]
    assert c.get("/v1/ops/kill-switch", headers=b).json()["reason"] == "ours"
    assert c.get("/v1/ops/kill-switch", headers=a).json() == {"engaged": False, "db_engaged": False, "env_override": False, "reason": ""}

    def run(h, org):
        device = c.get(f"/v1/devices?org_id={org}", headers=h).json()[0]["id"]
        script = c.get(f"/v1/scripts?org_id={org}", headers=h).json()[0]["id"]
        return c.post(f"/v1/scripts/{script}/runs?device_id={device}", headers=h).status_code

    assert run(a, org_a) == 201
    assert run(b, org_b) >= 400
    c.post("/v1/ops/kill-switch", headers=b, json={"engaged": False})
    assert run(b, org_b) == 201


def test_nobody_signs_into_another_workspaces_record(two):
    c, org_a, a, org_b, b = two
    r = c.post("/v1/proof/emit", headers=b, json={"what": "forged.event", "payload": {}, "where": {"org_id": org_a}})
    assert r.status_code == 201
    with SessionLocal() as db:
        assert db.query(ProofRecord).filter(ProofRecord.what == "forged.event").one().org_id == org_b


def test_records_and_traces_of_nobody_are_not_shown(two):
    c, org_a, a, *_ = two
    from app.core.proof import emit

    with SessionLocal() as db:
        rid = emit(db, "sales.email.sent", {"to": "someone"}, {}, {}, {}).id
        db.add(TraceSpan(trace_id="t", span_id="s", path="/v1/leads/unsubscribe/secret"))
        db.commit()
    assert c.get(f"/v1/proof/verify/{rid}", headers=a).status_code in (403, 404)
    assert "secret" not in c.get(f"/v1/analytics/traces?org_id={org_a}", headers=a).text


def test_a_browser_that_changes_workspace_moves_its_notifications(two):
    c, org_a, a, org_b, b = two
    body = {"endpoint": "https://fcm.googleapis.com/fcm/send/abcdefghijk", "p256dh": "k" * 60, "auth": "a" * 20}
    assert c.post("/v1/push/web/subscribe", headers=a, json=body).status_code == 201
    assert c.post("/v1/push/web/subscribe", headers=b, json=body).status_code == 201
    assert c.post("/v1/push/web/subscribe", headers=b, json=body).status_code == 201
    with SessionLocal() as db:
        assert [s.org_id for s in db.query(WebPushSubscription)] == [org_b]


def test_the_chain_stays_whole_across_workspaces(two):
    c, org_a, a, org_b, b = two
    from app.core.proof import verify_chain

    with SessionLocal() as db:
        chain = verify_chain(db.query(ProofRecord).all())
    assert chain["chain_ok"] and chain["count"] > 20
    for h in (a, b):
        assert c.get("/v1/proof/chain", headers=h).json()["chain_ok"]
        assert c.get("/v1/ops/selfcheck", headers=h).json()["checks"]["ledger"]["status"] == "ok"


# ------------------------------------------------------------------------------------------------ PostgreSQL
def _bound(org_id):
    db = SessionLocal()
    workspace.bind(db, org_id)
    return db


@postgres
def test_a_forgotten_filter_shows_nothing_of_others(two):
    """A route with the mistake we fear: no workspace filter at all."""
    c, org_a, a, *_ = two
    app = FastAPI()

    @app.get("/oops")
    def oops(db=Depends(get_db), user=Depends(get_current_user)):
        before = {d.org_id for d in db.query(Device)}
        db.commit()
        return [sorted(before), sorted({d.org_id for d in db.query(Device)})]  # and again in the next transaction

    assert TestClient(app).get("/oops", headers=a).json() == [[org_a], [org_a]]


@postgres
def test_no_table_leaks_or_accepts_changes(two):
    _, org_a, _, org_b, _ = two
    checked = 0
    with SessionLocal() as db:
        holds_b = {t.name for t in Base.metadata.sorted_tables if "org_id" in t.c
                   and db.scalar(text(f'SELECT count(*) FROM "{t.name}" WHERE org_id = :o'), {"o": org_b})}
    assert len(holds_b) > 12
    for name in holds_b:
        with _bound(org_a) as db:
            if name in workspace.PLATFORM_ONLY:
                continue
            assert set(db.scalars(text(f'SELECT DISTINCT org_id FROM "{name}"'))) <= {org_a}, name
            assert db.execute(text(f'UPDATE "{name}" SET org_id = org_id WHERE org_id = :o'), {"o": org_b}).rowcount == 0, name
            assert db.execute(text(f'DELETE FROM "{name}" WHERE org_id = :o'), {"o": org_b}).rowcount == 0, name
            db.rollback()
            checked += 1
    assert checked > 12
    with _bound(org_a) as db:
        assert db.scalars(text("SELECT id FROM orgs")).all() == [org_a]


@postgres
def test_rows_cannot_be_put_into_or_moved_to_another_workspace(two):
    _, org_a, _, org_b, _ = two
    for sql in ("INSERT INTO alerts (org_id, kind, severity, message, acked, created_at) VALUES (:b, 'x', 'low', 'x', false, now())",
                "UPDATE devices SET org_id = :b"):
        with _bound(org_a) as db, pytest.raises(DBAPIError, match="row-level security"):
            db.execute(text(sql), {"b": org_b})


@postgres
def test_proofos_own_tables_are_closed(two):
    _, org_a, *_ = two
    for table in ("sales_leads", "sales_emails", "proof_ledger_records", "alembic_version"):
        with SessionLocal() as db:
            if db.scalar(text("SELECT to_regclass(:t)"), {"t": table}) is None:
                continue
        with _bound(org_a) as db, pytest.raises(DBAPIError, match="permission denied"):
            db.execute(text(f"SELECT * FROM {table}"))


@postgres
def test_the_binding_ends_with_the_session(two):
    _, org_a, _, org_b, _ = two
    for _ in range(60):  # more than the connection pool holds, so connections are used again
        with _bound(org_a) as db:
            assert db.scalar(text("SELECT current_user")) == workspace.ROLE
    with SessionLocal() as db:
        assert db.scalar(text("SELECT current_user")) != workspace.ROLE
        assert {d.org_id for d in db.query(Device)} == {org_a, org_b}
    with _bound(org_a) as db, pytest.raises(RuntimeError):
        workspace.bind(db, org_b)


@postgres
def test_looking_across_workspaces_ends_again(two):
    _, org_a, _, org_b, _ = two

    def mine(db):
        return {d.org_id for d in db.query(Device)} == {org_a}

    with _bound(org_a) as db:
        with workspace.whole_platform(db):
            assert not mine(db)
            db.commit()
            assert not mine(db)
            with workspace.whole_platform(db):
                pass
            assert not mine(db)
        assert mine(db)
        with pytest.raises(ValueError), workspace.whole_platform(db):
            db.execute(text("SELECT 1"))
            raise ValueError
        assert mine(db)
        with pytest.raises(DBAPIError, match="no_such_table"), workspace.whole_platform(db):  # the first error, not a second one
            db.execute(text("SELECT * FROM no_such_table"))
        db.rollback()
        assert mine(db)
        with db.begin_nested():
            assert mine(db)
        assert mine(db)


@postgres
def test_the_rules_repair_themselves(two):
    _, org_a, *_ = two
    assert workspace.install(engine) == 0  # nothing to do, so no locks on a busy database
    with engine.begin() as c:
        c.execute(text("ALTER TABLE devices DISABLE ROW LEVEL SECURITY"))
        policy = c.scalar(text("SELECT policyname FROM pg_policies WHERE tablename = 'tickets'"))
        c.execute(text(f'DROP POLICY "{policy}" ON tickets'))
        c.execute(text(f"GRANT SELECT ON sales_leads TO {workspace.ROLE}"))
    assert workspace.install(engine) == 3
    with _bound(org_a) as db:
        assert {d.org_id for d in db.query(Device)} == {org_a}
    with _bound(org_a) as db, pytest.raises(DBAPIError, match="permission denied"):
        db.query(SalesLead).all()


@postgres
def test_a_role_that_could_skip_the_rules_stops_the_start(client):
    with engine.begin() as c:
        c.execute(text(f"ALTER ROLE {workspace.ROLE} BYPASSRLS"))
    try:
        with pytest.raises(RuntimeError, match="may skip row rules"):
            workspace.install(engine)
    finally:
        with engine.begin() as c:
            c.execute(text(f"ALTER ROLE {workspace.ROLE} NOBYPASSRLS"))
