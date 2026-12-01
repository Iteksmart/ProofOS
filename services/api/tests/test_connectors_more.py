"""Jira two-way sync, and Slack / Teams / PagerDuty alerts through the shared outbound listener (services simulated)."""
from __future__ import annotations

import json

import httpx
import pytest

from app.services import outbound


def _create(c, kind, settings):
    r = c.post("/v1/connectors", json={"kind": kind, "name": f"{kind} test", "settings": settings})
    assert r.status_code == 201, r.text
    return r.json()


@pytest.fixture
def live_outbound(monkeypatch):
    """Run the after-commit delivery inline, against a simulated transport."""
    calls = []

    def handler(request: httpx.Request):
        calls.append((request.method, str(request.url), json.loads(request.content) if request.content else None))
        if "atlassian.net" in request.url.host:
            if request.method == "POST" and request.url.path == "/rest/api/3/issue":
                return httpx.Response(201, json={"id": "10042", "key": "OPS-7"})
            if request.url.path.endswith("/transitions") and request.method == "GET":
                return httpx.Response(200, json={"transitions": [{"id": "11", "to": {"statusCategory": {"key": "indeterminate"}}},
                                                                 {"id": "31", "to": {"statusCategory": {"key": "done"}}}]})
            return httpx.Response(204 if request.method in {"PUT", "POST"} and "transitions" in request.url.path else 200, json={})
        return httpx.Response(202 if "pagerduty" in request.url.host else 200, json={"status": "success"})

    monkeypatch.setattr(outbound, "SYNC_ENABLED", True)
    monkeypatch.setattr(outbound, "TRANSPORT", httpx.MockTransport(handler))
    monkeypatch.setattr(outbound.threading, "Thread", lambda target, args, daemon, name: type("T", (), {"start": lambda self: target(*args)})())
    return calls


def test_jira_two_way(auth_client, live_outbound):
    c, org_id, _ = auth_client
    assert c.post("/v1/connectors", json={"kind": "jira", "name": "x", "settings": {"site_url": "https://evil.example.com", "project_key": "OPS",
                  "email": "a@b.co", "api_token": "t"}}).status_code == 422
    conn = _create(c, "jira", {"site_url": "https://acme.atlassian.net", "project_key": "OPS", "email": "bot@acme.com", "api_token": "atl-token"})
    ticket = c.post("/v1/tickets", json={"org_id": org_id, "title": "Printer queue stuck", "priority": "high"}).json()
    create = next(x for x in live_outbound if x[0] == "POST" and x[1].endswith("/rest/api/3/issue"))
    assert create[2]["fields"]["project"] == {"key": "OPS"} and create[2]["fields"]["description"]["type"] == "doc"
    assert "proofos-high" in create[2]["fields"]["labels"]

    c.post(f"/v1/tickets/{ticket['id']}/comments", json={"body": "Cleared the spooler", "public": False})
    comment = next(x for x in live_outbound if x[1].endswith("/rest/api/3/issue/OPS-7/comment"))
    assert "Internal note" in json.dumps(comment[2]) and "Cleared the spooler" in json.dumps(comment[2])

    assert c.patch(f"/v1/tickets/{ticket['id']}", json={"status": "in_progress"}).status_code == 200
    assert c.patch(f"/v1/tickets/{ticket['id']}", json={"status": "resolved"}).status_code == 200
    assert any(x[1].endswith("/rest/api/3/issue/OPS-7/transitions") and x[0] == "POST" and x[2] == {"transition": {"id": "31"}} for x in live_outbound)

    sent_before = len(live_outbound)
    hook = f"/v1/connectors/{conn['id']}/jira/webhook?token={conn['inbound_token']}"
    assert c.post(f"/v1/connectors/{conn['id']}/jira/webhook?token=nope", json={}, headers={"Authorization": ""}).status_code == 401
    r = c.post(hook, headers={"Authorization": ""}, json={"webhookEvent": "jira:issue_updated", "issue": {"id": "10042", "key": "OPS-7", "fields": {
        "status": {"statusCategory": {"key": "indeterminate"}}, "assignee": {"displayName": "Sam Ortiz"}}}})
    assert r.json()["changed"] == ["status", "assignee"]
    r = c.post(hook, headers={"Authorization": ""}, json={"webhookEvent": "comment_created", "issue": {"key": "OPS-7"},
               "comment": {"author": {"displayName": "Sam Ortiz"}, "body": {"type": "doc", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "Toner replaced"}]}]}}})
    assert r.json()["changed"] == ["comment"]
    assert len(live_outbound) == sent_before  # inbound changes are not sent back to Jira
    t = c.get(f"/v1/tickets/{ticket['id']}").json()
    assert t["status"] == "in_progress" and t["assignee"] == "Sam Ortiz"


def test_alerts_to_slack_teams_pagerduty(auth_client, live_outbound):
    c, org_id, _ = auth_client
    assert c.post("/v1/connectors", json={"kind": "slack", "name": "x", "settings": {"webhook_url": "https://example.com/hook"}}).status_code == 422
    assert c.post("/v1/connectors", json={"kind": "pagerduty", "name": "x", "settings": {"routing_key": "short"}}).status_code == 422
    _create(c, "slack", {"webhook_url": "https://hooks.slack.com/services/T000/B000/XXXX"})
    _create(c, "teams", {"webhook_url": "https://prod-01.westus.logic.azure.com/workflows/abc/triggers/manual/paths/invoke?sig=x", "min_severity": "critical"})
    _create(c, "pagerduty", {"routing_key": "R0123456789abcdef0123456789abcde"})
    dev = c.post("/v1/devices", json={"org_id": org_id, "hostname": "core-sw-01", "os": "IOS"}).json()

    from app.core.db import SessionLocal
    from app.models.models import Alert

    with SessionLocal() as db:
        warn = Alert(org_id=org_id, device_id=dev["id"], kind="monitor.ping", severity="warning", message="core-sw-01: latency 900 ms", acked=False)
        crit = Alert(org_id=org_id, device_id=dev["id"], kind="monitor.ping", severity="critical", message="core-sw-01: no reply", acked=False)
        db.add_all([warn, crit])
        db.commit()
        crit_id = crit.id
    slack = [x for x in live_outbound if "hooks.slack.com" in x[1]]
    teams = [x for x in live_outbound if "logic.azure.com" in x[1]]
    pd = [x for x in live_outbound if "events.pagerduty.com" in x[1]]
    assert len(slack) == 2 and "core-sw-01" in slack[1][2]["text"]  # warning and critical
    assert len(teams) == 1 and teams[0][2]["attachments"][0]["content"]["body"][0]["text"] == "Critical alert on core-sw-01"  # critical only
    assert len(pd) == 1 and pd[0][2]["event_action"] == "trigger" and pd[0][2]["dedup_key"] == f"proofos-{org_id}-{crit_id}"

    with SessionLocal() as db:
        db.get(Alert, crit_id).acked = True
        db.commit()
    pd = [x for x in live_outbound if "events.pagerduty.com" in x[1]]
    assert pd[-1][2] == {"routing_key": "R0123456789abcdef0123456789abcde", "event_action": "resolve", "dedup_key": f"proofos-{org_id}-{crit_id}"}
    assert "Resolved on core-sw-01" in [x for x in live_outbound if "hooks.slack.com" in x[1]][-1][2]["text"]

    c.post("/v1/tickets", json={"org_id": org_id, "title": "CEO laptop will not boot", "priority": "urgent"})
    assert "New urgent ticket" in [x for x in live_outbound if "hooks.slack.com" in x[1]][-1][2]["text"]
    rows = {r["kind"]: r for r in c.get("/v1/connectors").json()}
    assert rows["pagerduty"]["last_status"] == "ok" and rows["slack"]["last_status"] == "ok"
