"""Uptime and response time in the monthly report: only this client, failures counted, honest about gaps."""
import datetime as dt

from app.core.db import SessionLocal
from app.models.models import MonitorCheck
from app.services import monthly_report

MONTH = "2026-11"


def _device(c, org_id, host, customer_id):
    r = c.post("/v1/devices", json={"org_id": org_id, "hostname": host, "os": "Windows 11", "customer_id": customer_id})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _checks(org_id, device_id, pattern, kind="ping", target="10.0.0.5", latency=20.0, minute0=0):
    """One check per minute; pattern letters: o = ok, w = slow, x = failed, u = could not run."""
    base = dt.datetime(2026, 11, 10, 8, 0, tzinfo=dt.timezone.utc) + dt.timedelta(minutes=minute0)
    word = {"o": "ok", "w": "warning", "x": "critical", "u": "unknown"}
    with SessionLocal() as db:
        for n, ch in enumerate(pattern):
            db.add(MonitorCheck(org_id=org_id, device_id=device_id, kind=kind, target=target, status=word[ch],
                                latency_ms=latency + n, created_at=base + dt.timedelta(minutes=n)))
        db.commit()


def _report(c, customer_id):
    from app.models.models import Customer

    with SessionLocal() as db:
        return monthly_report.build(db, db.get(Customer, customer_id), MONTH, dt.datetime(2026, 12, 5, tzinfo=dt.timezone.utc))["availability"]


def test_availability_outages_and_response_time(auth_client):
    c, org_id, _ = auth_client
    acme = c.post("/v1/customers", json={"name": "Acme"}).json()["id"]
    pc = _device(c, org_id, "ACME-1", acme)
    _checks(org_id, pc, "ooooxxxoooooooooooww")
    a = _report(c, acme)
    t = a["targets"][0]
    assert t["name"] == "ACME-1: Ping 10.0.0.5" and t["checks"] == 20 and t["availability"] == 85.0
    assert t["outages"] == 1 and t["longest_outage_minutes"] == 3 and t["downtime_minutes"] == 3 and not t["still_down"]
    assert t["p95_ms"] == 39 and t["minutes_between_checks"] == 1.0
    assert a["overall"] == {"checks": 20, "availability": 85.0, "outages": 1, "downtime_minutes": 3, "targets": 1}


def test_a_month_with_failures_never_shows_one_hundred(auth_client):
    c, org_id, _ = auth_client
    acme = c.post("/v1/customers", json={"name": "Acme"}).json()["id"]
    pc = _device(c, org_id, "ACME-1", acme)
    _checks(org_id, pc, "x" + "o" * 5000)
    assert _report(c, acme)["targets"][0]["availability"] == 99.98


def test_checks_that_could_not_run_count_as_down_and_ongoing_is_flagged(auth_client):
    c, org_id, _ = auth_client
    acme = c.post("/v1/customers", json={"name": "Acme"}).json()["id"]
    pc = _device(c, org_id, "ACME-1", acme)
    _checks(org_id, pc, "oouuux", kind="http", target="https://acme.test")
    t = _report(c, acme)["targets"][0]
    assert t["availability"] == 33.33 and t["still_down"] and t["outages"] == 1 and t["name"].endswith("Website https://acme.test")


def test_worst_target_is_listed_first(auth_client):
    c, org_id, _ = auth_client
    acme = c.post("/v1/customers", json={"name": "Acme"}).json()["id"]
    pc = _device(c, org_id, "ACME-1", acme)
    _checks(org_id, pc, "oooo", target="good")
    _checks(org_id, pc, "ooxx", target="bad")
    assert [t["name"].split()[-1] for t in _report(c, acme)["targets"]] == ["bad", "good"]


def test_no_monitors_says_so_instead_of_claiming_perfect(auth_client):
    c, org_id, _ = auth_client
    acme = c.post("/v1/customers", json={"name": "Acme"}).json()["id"]
    _device(c, org_id, "ACME-1", acme)
    a = _report(c, acme)
    assert a["overall"] is None and a["targets"] == [] and "nothing to report" in a["note"]


def test_other_clients_and_other_months_are_left_out(auth_client):
    c, org_id, _ = auth_client
    acme = c.post("/v1/customers", json={"name": "Acme"}).json()["id"]
    globex = c.post("/v1/customers", json={"name": "Globex"}).json()["id"]
    mine, theirs = _device(c, org_id, "ACME-1", acme), _device(c, org_id, "GLOBEX-1", globex)
    _checks(org_id, mine, "oo")
    _checks(org_id, theirs, "xxxx")
    _checks(org_id, mine, "xxxx", minute0=60 * 24 * 40)  # late December
    a = _report(c, acme)
    assert a["overall"]["checks"] == 2 and a["overall"]["availability"] == 100.0 and "GLOBEX" not in str(a)


def test_issued_report_carries_it_and_the_client_link_shows_only_that_client(auth_client):
    c, org_id, _ = auth_client
    acme = c.post("/v1/customers", json={"name": "Acme"}).json()["id"]
    globex = c.post("/v1/customers", json={"name": "Globex"}).json()["id"]
    _checks(org_id, _device(c, org_id, "ACME-1", acme), "ooxo")
    _checks(org_id, _device(c, org_id, "GLOBEX-1", globex), "xxxx")
    made = c.post("/v1/client-reports", json={"customer_id": acme, "month": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m")})
    assert made.status_code == 201, made.text
    seen = c.get("/v1/client-report-view", headers={"Authorization": "", "X-Report-Token": made.json()["path"].split("#", 1)[1]})
    assert seen.status_code == 200 and "GLOBEX" not in seen.text
