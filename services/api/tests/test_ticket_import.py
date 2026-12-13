"""Ticket history from another system: statuses and priorities mapped, no duplicates, no false missed deadlines."""
from __future__ import annotations

CSV = """Ticket Number,Summary,Description,Status,Priority,Company,Contact Email,Date Entered
1001,Printer jam,"Line one
line two",Completed,Priority 3 - Normal,Acme,pat@e2e-test.dev,03/04/2025 09:15
1002,Server down,,In Progress,Critical,Acme,,2026-01-05T10:00:00Z
1003,New laptop,,Waiting on client,Low,Globex,not-an-email,
1003,New laptop,,Waiting on client,Low,Globex,,
,,,Open,,Acme,,
"""


def test_import_maps_and_does_not_repeat(auth_client):
    c, org_id, _ = auth_client
    seen = c.post("/v1/migrate/tickets/preview", json={"csv": CSV}).json()
    assert (seen["tickets_new"], len(seen["skipped"]), seen["without_a_date"]) == (3, 2, 1)
    assert seen["by_status"] == {"closed": 1, "in_progress": 1, "pending": 1}
    done = c.post("/v1/migrate/tickets/import", json={"csv": CSV}).json()
    assert (done["tickets_added"], done["customers_added"]) == (3, 2)
    got = {t["title"]: t for t in c.get("/v1/tickets", params={"org_id": org_id}).json()}
    jam, down, laptop = got["Printer jam"], got["Server down"], got["New laptop"]
    assert jam["status"] == "closed" and jam["due_at"] is None and jam["created_at"].startswith("2025-03-04")
    assert "line two" in jam["body"] and jam["requester_email"] == "pat@e2e-test.dev"
    assert (down["priority"], down["severity"]) == ("urgent", "P1") and down["due_at"]
    assert laptop["requester_email"] == ""
    assert c.post("/v1/migrate/tickets/import", json={"csv": CSV}).json()["tickets_added"] == 0


def test_engineers_cannot_import(auth_client):
    c, org_id, _ = auth_client
    c.post("/v1/auth/users", json={"org_id": org_id, "email": "tech@e2e-test.dev", "password": "Long-enough-pass-1", "role": "engineer"})
    token = c.post("/v1/auth/login", json={"email": "tech@e2e-test.dev", "password": "Long-enough-pass-1"}).json()["access_token"]
    r = c.post("/v1/migrate/tickets/import", json={"csv": CSV}, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 403
