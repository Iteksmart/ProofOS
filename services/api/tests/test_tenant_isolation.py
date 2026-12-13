"""One workspace must never see or change another's data: every endpoint that signs a person in is tried."""
from __future__ import annotations

import re

from tests.test_read_only_roles import _calls, _routes
from app.core import security
from app.main import app

MARK = "ZZTENANTA"


def _seed(c, org_id):
    """Data in workspace A, every free-text field marked. Returns what was accepted."""
    made = []

    def post(url, body):
        r = c.post(url, json=body)
        if r.status_code < 300:
            made.append(url)
        return r.json() if r.status_code < 300 else {}

    d = post("/v1/devices", {"org_id": org_id, "hostname": f"{MARK}-host"})
    agent = {"X-Agent-Token": d.get("device_secret", "")}
    c.post(f"/v1/devices/{d['id']}/heartbeat", headers=agent, json={"status": "online", "agent_version": "2.11.0"})
    t = post("/v1/tickets", {"org_id": org_id, "title": f"{MARK} ticket", "body": f"{MARK} body"})
    post(f"/v1/tickets/{t['id']}/comments", {"body": f"{MARK} note", "public": False})
    post("/v1/secrets", {"org_id": org_id, "name": f"{MARK} secret", "value": f"{MARK}-value"})
    post("/v1/customers", {"org_id": org_id, "name": f"{MARK} client"})
    post("/v1/knowledge", {"org_id": org_id, "title": f"{MARK} article", "body": f"{MARK} article body"})
    post("/v1/cmdb", {"org_id": org_id, "name": f"{MARK} ci", "ci_type": "server"})
    post("/v1/scripts", {"org_id": org_id, "name": f"{MARK} script", "body": f"echo {MARK}"})
    post("/v1/changes", {"org_id": org_id, "title": f"{MARK} change", "description": f"{MARK} change text"})
    repo = post("/v1/backups/repositories", {"name": f"{MARK} repo", "kind": "local", "settings": {"path": f"/mnt/{MARK}"}})
    post("/v1/backups/policies", {"name": f"{MARK} policy", "repository_id": repo.get("id", 0), "paths": [f"/srv/{MARK}"], "device_ids": [d["id"]]})
    post("/v1/continuum/services", {"name": f"{MARK} service", "tier": "warm", "device_ids": [d["id"]], "runbook": f"{MARK} runbook"})
    post("/v1/network-devices", {"collector_id": d["id"], "devices": [{"host": "192.0.2.9", "name": f"{MARK}-switch"}], "snmp": {"version": "none"}})
    post("/v1/connectors", {"kind": "slack", "name": f"{MARK} slack", "settings": {"webhook_url": "https://hooks.slack.com/services/T/B/x"}})
    post("/v1/dashboards", {"org_id": org_id, "name": f"{MARK} dashboard", "widgets": []})
    post("/v1/patching/policies", {"org_id": org_id, "name": f"{MARK} patch policy"})
    post("/v1/proof/emit", {"what": f"{MARK}.event", "payload": {"note": MARK}})
    return made


def _signed_in(methods):
    for path, route in _routes(app.routes):
        if any(x is security.get_current_user for x in _calls(route.dependant)):
            for m in route.methods & methods:
                yield m, path


def test_another_workspace_sees_and_changes_nothing(auth_client):
    c, org_a, token_a = auth_client
    made = _seed(c, org_a)
    assert len(made) >= 14 and {"/v1/dashboards", "/v1/patching/policies"} <= set(made), made
    before = c.get(f"/v1/tickets?org_id={org_a}").text
    b = c.post("/v1/auth/bootstrap", json={"name": "Workspace B"}).json()
    org_b = b["org"]["id"]
    c.headers["Authorization"] = f"Bearer {b['access_token']}"

    leaks, tried = [], 0
    for _, path in sorted(set(_signed_in({"GET"}))):
        ids = (1, 2) if "{" in path else (0,)
        for i in ids:
            url = re.sub(r"\{[^}]+\}", str(i), path)
            for query in ("", f"?org_id={org_a}"):
                try:
                    r = c.get(url + query)
                except Exception as exc:  # noqa: BLE001 - a crash is a finding of its own, not a leak
                    leaks.append(("CRASH", url + query, type(exc).__name__))
                    continue
                tried += 1
                if MARK in r.text:
                    leaks.append(("LEAK", url + query, r.status_code))

    for method, path in sorted(set(_signed_in({"POST", "PUT", "PATCH", "DELETE"}))):
        if path.startswith("/v1/auth/"):
            continue
        url = re.sub(r"\{[^}]+\}", "1", path)
        try:
            r = c.request(method, f"{url}?org_id={org_a}", json={"org_id": org_a, "title": "from B", "name": "from B", "body": "from B", "status": "resolved"})
        except Exception as exc:  # noqa: BLE001
            leaks.append(("CRASH", f"{method} {url}", type(exc).__name__))
            continue
        tried += 1
        if MARK in r.text:
            leaks.append(("LEAK", f"{method} {url}", r.status_code))
        elif r.status_code < 300 and "{" in path:
            leaks.append(("CHANGED?", f"{method} {url}", r.status_code))

    c.headers["Authorization"] = f"Bearer {token_a}"
    assert tried > 300
    assert leaks == [], "\n".join(map(str, leaks))
    assert c.get(f"/v1/tickets?org_id={org_a}").text == before
    assert org_b != org_a
