"""Owner automation API for n8n: token, event feed with cursor, metrics, onboarding, health, notify, run log."""
from __future__ import annotations

import pytest

TOKEN = "t" * 48


@pytest.fixture
def auto(monkeypatch, client):
    monkeypatch.setenv("PROOFOS_AUTOMATION_TOKEN", TOKEN)
    return client, {"Authorization": f"Bearer {TOKEN}"}


def test_token_is_required(client, monkeypatch):
    monkeypatch.delenv("PROOFOS_AUTOMATION_TOKEN", raising=False)
    assert client.get("/v1/automation/metrics", headers={"Authorization": ""}).status_code == 503
    monkeypatch.setenv("PROOFOS_AUTOMATION_TOKEN", TOKEN)
    assert client.get("/v1/automation/metrics", headers={"Authorization": "Bearer wrong"}).status_code == 401


def test_event_feed_cursor_metrics_and_onboarding(auto, auth_client):
    c, h = auto
    user_client, org_id, _ = auth_client
    first = c.get("/v1/automation/events?include_test=true", headers=h).json()
    created = [e for e in first["events"] if e["event_type"] == "org.created" and e["tenant_id"] == org_id]
    assert created and created[0]["event_id"]
    cursor = first["next_cursor"]
    assert c.get(f"/v1/automation/events?after={cursor}&include_test=true", headers=h).json()["events"] == []  # nothing twice

    user_client.post("/v1/devices", json={"org_id": org_id, "hostname": "auto-01", "os": "Linux"})
    new = c.get(f"/v1/automation/events?after={cursor}&include_test=true", headers=h).json()
    assert [e["event_type"] for e in new["events"]] == ["device.created"] and new["events"][0]["tenant_id"] == org_id

    m = c.get("/v1/automation/metrics?include_test=true", headers=h).json()
    assert m["workspaces"] >= 1 and m["endpoints_total"] >= 1 and "mrr" in m and set(m["plans"]) == {"community", "essentials", "professional", "assured"}
    ob = c.get("/v1/automation/onboarding?include_test=true", headers=h).json()
    mine = next(w for w in ob["workspaces"] if w["tenant_id"] == org_id)
    assert mine["milestones"]["workspace_created"] and not mine["milestones"]["first_agent_installed"]
    assert mine["next_step"] == "first_agent_installed" and mine["stalled"] is False  # under a day old


def test_health_notify_and_run_log(auto, monkeypatch):
    c, h = auto
    health = c.get("/v1/automation/health", headers=h).json()
    assert health["checks"]["database"]["ok"] is True and "disk" in health["checks"]

    sent = []
    monkeypatch.setenv("PROOFOS_OWNER_EMAIL", "owner@example.com")
    monkeypatch.setattr("app.services.password_reset.deliver", lambda msg: sent.append(msg))
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "smtp_host", "smtp.example.com")
    r = c.post("/v1/automation/notify", headers=h, json={"subject": "Daily report", "body": "All good", "workflow": "11 - CEO report"})
    assert r.status_code == 200 and sent[0]["To"] == "owner@example.com" and sent[0]["Subject"] == "[ProofOS] Daily report"
    assert "to" not in r.request.content.decode()  # callers cannot pick a recipient

    log = c.post("/v1/automation/runs", headers=h, json={"workflow": "05 - security ops", "execution_id": "42", "event_id": "abc",
                                                          "status": "success", "summary": "classified", "action_taken": "owner notified"})
    assert log.status_code == 201 and log.json()["proof_id"]
    assert c.post("/v1/automation/runs", headers=h, json={"workflow": "x1", "status": "deleted-everything"}).status_code == 422
