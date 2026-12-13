"""The client readiness report: only that client's data, and missing data never counted as good."""
from __future__ import annotations


def _device(c, org_id, name, customer_id):
    return c.post("/v1/devices", json={"org_id": org_id, "hostname": name, "os": "Windows 11", "customer_id": customer_id}).json()


def test_report_is_scoped_and_honest(auth_client):
    c, org_id, _ = auth_client
    acme = c.post("/v1/customers", json={"name": "Acme"}).json()["id"]
    other = c.post("/v1/customers", json={"name": "Globex"}).json()["id"]
    mine = _device(c, org_id, "ACME-1", acme)
    theirs = _device(c, org_id, "GLOBEX-1", other)
    for d in (mine, theirs):
        c.post("/v1/patches", json={"org_id": org_id, "device_id": d["id"], "name": "KB1", "severity": "critical"})
    c.post("/v1/tickets", json={"org_id": org_id, "title": "Printer", "customer_id": acme})

    r = c.get(f"/v1/reports/customer/{acme}").json()
    assert r["customer"] == "Acme" and [e["hostname"] for e in r["endpoints"]] == ["ACME-1"]
    s = r["summary"]
    assert (s["endpoints"], s["patches_waiting"], s["critical_waiting"], s["backed_up"], s["restore_proven"]) == (1, 1, 1, 0, 0)
    assert r["endpoints"][0]["backup_set_up"] is False and r["threats"]["monitoring_on"] is False
    assert r["tickets"]["opened"] == 1 and r["tickets"]["open_now"] == 1
    got = r["receipts"]
    assert got["total"] >= 1 and all(x["verified"] for x in got["latest"])
    assert c.get(f"/v1/proof/public/{got['latest'][0]['id']}").json()["verified"] is True
    assert "GLOBEX" not in str(r)


def test_another_workspace_cannot_read_it(auth_client):
    c, _, _ = auth_client
    acme = c.post("/v1/customers", json={"name": "Acme"}).json()["id"]
    b = c.post("/v1/auth/bootstrap", json={"name": "Workspace B"}).json()
    assert c.get(f"/v1/reports/customer/{acme}", headers={"Authorization": f"Bearer {b['access_token']}"}).status_code == 404
