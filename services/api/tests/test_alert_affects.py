"""An alert says which services it takes down, from the service map, and only for open alerts in this workspace."""
import datetime as dt

from app.core.db import SessionLocal
from app.models.models import Alert


def _device(c, org_id, host, customer_id=None):
    r = c.post("/v1/devices", json={"org_id": org_id, "hostname": host, "os": "Windows Server 2022", "customer_id": customer_id})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _alert(org_id, device_id, message="disk full", acked=False):
    with SessionLocal() as db:
        a = Alert(org_id=org_id, device_id=device_id, message=message, severity="critical", acked=acked, created_at=dt.datetime.now(dt.timezone.utc))
        db.add(a)
        db.commit()
        return a.id


def _alerts(c, org_id):
    r = c.get(f"/v1/monitor/alerts?org_id={org_id}")
    assert r.status_code == 200, r.text
    return {a["id"]: a for a in r.json()}


def _service(c, name, device_id=None, people=0):
    r = c.post("/v1/topology/services", json={"name": name, "device_id": device_id, "people": people})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_an_alert_names_the_services_and_client(auth_client):
    c, org_id, _ = auth_client
    client = c.post("/v1/customers", json={"name": "Harbor Dental"}).json()["id"]
    files = _device(c, org_id, "FILES-01", client)
    share, books = _service(c, "File share", files), _service(c, "QuickBooks", None, people=6)
    assert c.post("/v1/topology/dependencies", json={"source_id": books, "target_id": share}).status_code == 201
    alert = _alert(org_id, files)
    a = _alerts(c, org_id)[alert]["affects"]
    assert a["text"] == "Affects QuickBooks (6 people), File share at Harbor Dental" and a["count"] == 2 and a["services"] == ["QuickBooks", "File share"]


def test_a_long_list_is_cut_and_counted(auth_client):
    c, org_id, _ = auth_client
    pc = _device(c, org_id, "BIG-01")
    core = _service(c, "Service 0", pc)
    for n in range(1, 5):
        assert c.post("/v1/topology/dependencies", json={"source_id": _service(c, f"Service {n}"), "target_id": core}).status_code == 201
    alert = _alert(org_id, pc)
    a = _alerts(c, org_id)[alert]["affects"]
    assert a["count"] == 5 and a["text"].endswith("and 2 more")


def test_unmapped_computers_and_cleared_alerts_say_nothing(auth_client):
    c, org_id, _ = auth_client
    plain, mapped = _device(c, org_id, "PLAIN-01"), _device(c, org_id, "MAPPED-01")
    _service(c, "Phones", mapped)
    unmapped, cleared = _alert(org_id, plain), _alert(org_id, mapped, acked=True)
    shown = _alerts(c, org_id)
    assert shown[unmapped]["affects"] is None and shown[cleared]["affects"] is None


def test_another_workspaces_map_is_never_used(auth_client):
    c, org_id, _ = auth_client
    pc = _device(c, org_id, "FILES-01")
    alert = _alert(org_id, pc)
    b = c.post("/v1/auth/bootstrap", json={"name": "Workspace B"}).json()
    hb = {"Authorization": f"Bearer {b['access_token']}"}
    assert c.post("/v1/topology/services", json={"name": "Secret payroll", "device_id": pc}, headers=hb).status_code in (404, 422)
    assert _alerts(c, org_id)[alert]["affects"] is None
    assert "Secret payroll" not in c.get(f"/v1/monitor/alerts?org_id={org_id}").text
