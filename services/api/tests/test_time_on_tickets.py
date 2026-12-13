"""Time can be logged against a ticket, but only one in the same workspace."""
from __future__ import annotations


def test_time_is_tied_to_a_ticket_in_this_workspace_only(auth_client):
    c, org_id, _ = auth_client
    tid = c.post("/v1/tickets", json={"org_id": org_id, "title": "Billable work"}).json()["id"]
    entry = {"org_id": org_id, "minutes": 30, "ticket_id": tid}
    r = c.post("/v1/time", json=entry)
    assert r.status_code == 201 and r.json()["ticket_id"] == tid

    from app.core.db import SessionLocal
    from app.models.models import Org, Ticket
    with SessionLocal() as db:
        other = Org(name="Someone else")
        db.add(other)
        db.flush()
        foreign = Ticket(org_id=other.id, title="Not yours")
        db.add(foreign)
        db.commit()
        foreign_id = foreign.id
    assert c.post("/v1/time", json={**entry, "ticket_id": foreign_id}).status_code == 404
    assert c.post("/v1/time", json={**entry, "ticket_id": None, "project_id": 999999}).status_code == 404
