"""Microsoft 365 backup connection: verified before saving, secret only reaches the collector."""
from __future__ import annotations

TENANT = "11111111-2222-3333-4444-555555555555"
APP = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
SECRET = "super-secret-value-123"


def _setup(c, org_id):
    d = c.post("/v1/devices", json={"org_id": org_id, "hostname": "collector-01", "os": "Windows Server 2022", "device_type": "server"}).json()
    agent = {"X-Agent-Token": d["device_secret"]}
    c.post(f"/v1/devices/{d['id']}/heartbeat", headers=agent, json={"status": "online", "agent_version": "2.7.0"})
    repo = c.post("/v1/backups/repositories", json={"name": "NAS", "kind": "local", "settings": {"path": "/mnt/nas"}}).json()
    return d, agent, repo


def test_connect_checks_sign_in_and_hands_the_secret_only_to_the_collector(auth_client, monkeypatch):
    c, org_id, _ = auth_client
    from app.services import m365
    d, agent, repo = _setup(c, org_id)
    body = {"name": "Acme", "tenant_id": TENANT, "client_id": APP, "client_secret": SECRET, "repository_id": repo["id"], "device_id": d["id"]}

    def reject(*a, **k):
        raise m365.M365Problem("Microsoft rejected the sign-in: AADSTS7000215")
    monkeypatch.setattr(m365, "verify", reject)
    r = c.post("/v1/m365", json=body)
    assert r.status_code == 400 and "AADSTS7000215" in r.json()["detail"]
    assert c.get("/v1/m365").json()["connections"] == []  # nothing saved on failure

    monkeypatch.setattr(m365, "verify", lambda *a, **k: 42)
    r = c.post("/v1/m365", json=body)
    assert r.status_code == 201, r.text
    conn = r.json()
    assert conn["users_found"] == 42 and SECRET not in r.text
    assert SECRET not in c.get("/v1/m365").text and SECRET not in c.get("/v1/backups").text

    task = c.get(f"/v1/agent/backup-tasks?device_id={d['id']}", headers=agent).json()["envelope"]["tasks"][0]
    assert task["kind"] == "backup" and task["m365"] == {"tenant_id": TENANT, "client_id": APP, "client_secret": SECRET, "include_mail": False, "include_sharepoint": False}
    assert c.patch(f"/v1/m365/{conn['id']}", json={"include_mail": True}).json()["include_mail"] is True
    both = c.patch(f"/v1/m365/{conn['id']}", json={"include_sharepoint": True}).json()
    assert both["include_sharepoint"] is True and both["include_mail"] is True

    assert c.post("/v1/m365", json={**body, "tenant_id": "not a tenant!"}).status_code == 422
    assert c.post("/v1/m365", json={**body, "client_id": "nope"}).status_code == 422
    assert c.post("/v1/m365", json={**body, "device_id": 99999}).status_code == 422

    out = c.delete(f"/v1/m365/{conn['id']}")
    assert out.status_code == 200 and c.get("/v1/m365").json()["connections"] == []


def test_other_workspaces_cannot_see_or_remove_a_connection(auth_client, monkeypatch):
    c, org_id, _ = auth_client
    from app.services import m365
    d, _agent, repo = _setup(c, org_id)
    monkeypatch.setattr(m365, "verify", lambda *a, **k: 1)
    cid = c.post("/v1/m365", json={"name": "A", "tenant_id": TENANT, "client_id": APP, "client_secret": SECRET,
                                   "repository_id": repo["id"], "device_id": d["id"]}).json()["id"]
    other = c.post("/v1/auth/bootstrap", json={"name": "Other MSP"}).json()
    h = {"Authorization": f"Bearer {other['access_token']}"}
    assert c.get("/v1/m365", headers=h).json()["connections"] == []
    assert c.delete(f"/v1/m365/{cid}", headers=h).status_code == 404
    assert c.post(f"/v1/m365/{cid}/check", headers=h).status_code == 404


def test_verify_reports_a_readable_reason_for_each_failure():
    import httpx
    import pytest
    from app.services import m365

    def run(token_status, users_status, users=None):
        def h(req):
            if "oauth2" in str(req.url):
                return (httpx.Response(200, json={"access_token": "t"}) if token_status == 200
                        else httpx.Response(token_status, json={"error_description": "AADSTS7000215: Invalid client secret.\r\nTrace"}))
            return httpx.Response(users_status, json={"value": users or []})
        return m365.verify(TENANT, APP, SECRET, httpx.MockTransport(h))

    assert run(200, 200, [{"id": "1"}, {"id": "2"}]) == 2
    with pytest.raises(m365.M365Problem, match="AADSTS7000215"):
        run(401, 200)
    with pytest.raises(m365.M365Problem, match="User.Read.All"):
        run(200, 403)
