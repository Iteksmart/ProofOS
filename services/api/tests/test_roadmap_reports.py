"""Auto-fix effectiveness report and tickets opened by failed recovery drills."""
from __future__ import annotations

import datetime as dt

from sqlalchemy import select


def test_autofix_report_counts_results_per_playbook(auth_client):
    c, org_id, _ = auth_client
    from app.core.db import SessionLocal
    from app.models.models import Alert, AutoFix, Device

    with SessionLocal() as db:
        dev = Device(org_id=org_id, hostname="rep-01")
        db.add(dev)
        db.flush()
        t0 = dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=10)
        for status, fin in (("fixed", True), ("fixed", True), ("failed", True), ("declined", False)):
            a = Alert(org_id=org_id, device_id=dev.id, kind="disk_low", message="x")
            db.add(a)
            db.flush()
            db.add(AutoFix(org_id=org_id, alert_id=a.id, device_id=dev.id, playbook="clean_temp", status=status,
                           created_at=t0, finished_at=t0 + dt.timedelta(seconds=120) if fin else None))
        db.commit()
    r = c.get("/v1/autofix/report?days=30")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total"] == 4 and body["fixed"] == 2 and body["failed"] == 1 and body["success_rate"] == 67
    row = body["playbooks"][0]
    assert row["declined"] == 1 and row["avg_seconds_to_fix"] == 120


def test_failed_drill_opens_one_ticket_with_signed_evidence(auth_client):
    c, org_id, _ = auth_client
    from app.core.db import SessionLocal
    from app.models.models import ContinuumDrill, ContinuumService, Ticket
    from app.services import continuum

    with SessionLocal() as db:
        svc = ContinuumService(org_id=org_id, name="Payroll")
        db.add(svc)
        db.flush()
        d1 = ContinuumDrill(org_id=org_id, service_id=svc.id, status="failed")
        d2 = ContinuumDrill(org_id=org_id, service_id=svc.id, status="failed")
        db.add_all([d1, d2])
        db.flush()
        continuum._drill_ticket(db, d1, svc, ["restore took 3h, over the 1h target"], "abc123")
        continuum._drill_ticket(db, d2, svc, ["restore took 3h, over the 1h target"], "def456")  # same service: no duplicate
        tickets = db.scalars(select(Ticket).where(Ticket.org_id == org_id, Ticket.title == "Recovery drill failed: Payroll")).all()
        assert len(tickets) == 1
        assert "abc123" in tickets[0].body and "/v1/proof/public/abc123" in tickets[0].body and tickets[0].severity == "P2"
