"""Playbooks: drafted from a resolved ticket, approved and signed, applied as a note; edits need approval again."""
from __future__ import annotations

from app.services import llm


class _Nemotron:
    def chat(self, messages, max_tokens=None, model=None):
        return '{"title": "Clear a stuck print queue", "problem": "Jobs hang.", "steps": ["1. Stop the spooler", "Delete queued files", "Start the spooler"]}'


def test_playbook_from_resolved_ticket_to_applied(auth_client, monkeypatch):
    c, org_id, _ = auth_client
    monkeypatch.setattr(llm, "get_llm_client", lambda org: _Nemotron())
    done = c.post("/v1/tickets", json={"org_id": org_id, "title": "Printer stuck"}).json()
    open_ = c.post("/v1/tickets", json={"org_id": org_id, "title": "Printer stuck again"}).json()
    assert c.post("/v1/playbooks/draft", json={"ticket_id": done["id"]}).status_code == 422  # not resolved yet
    c.patch(f"/v1/tickets/{done['id']}", json={"status": "in_progress"})
    assert c.patch(f"/v1/tickets/{done['id']}", json={"status": "resolved"}).status_code == 200

    p = c.post("/v1/playbooks/draft", json={"ticket_id": done["id"]}).json()
    assert p["drafted_by"] == "nemotron" and p["status"] == "draft"
    assert p["steps"].startswith("1. Stop the spooler\n2. Delete queued files")
    assert c.post(f"/v1/playbooks/{p['id']}/apply", json={"ticket_id": open_["id"]}).status_code == 422  # not approved

    approved = c.post(f"/v1/playbooks/{p['id']}/approve").json()
    assert approved["status"] == "approved" and approved["proof_id"] and approved["approved_by"]
    assert c.post(f"/v1/playbooks/{p['id']}/apply", json={"ticket_id": open_["id"]}).json()["uses"] == 1
    notes = c.get(f"/v1/tickets/{open_['id']}/comments").json()
    assert any("Stop the spooler" in n["body"] and n["public"] is False for n in notes)

    edited = c.put(f"/v1/playbooks/{p['id']}", json={"title": p["title"], "steps": "1. Restart the print server"}).json()
    assert edited["status"] == "draft" and edited["version"] == 2 and not edited["proof_id"]
    listing = c.get("/v1/playbooks").json()
    assert [t["id"] for t in listing["resolved_tickets"]] == [done["id"]]
    assert c.delete(f"/v1/playbooks/{p['id']}").status_code == 204
    assert c.post("/v1/playbooks/999/approve").status_code == 404


def test_playbook_without_nemotron_is_a_template(auth_client, monkeypatch):
    c, org_id, _ = auth_client
    monkeypatch.setattr(llm, "get_llm_client", lambda org: None)
    t = c.post("/v1/tickets", json={"org_id": org_id, "title": "VPN fix"}).json()
    c.patch(f"/v1/tickets/{t['id']}", json={"status": "in_progress"})
    c.post(f"/v1/tickets/{t['id']}/comments", json={"body": "Renewed the certificate", "public": False})
    c.patch(f"/v1/tickets/{t['id']}", json={"status": "resolved"})
    p = c.post("/v1/playbooks/draft", json={"ticket_id": t["id"]}).json()
    assert p["drafted_by"] == "template" and "Renewed the certificate" in p["steps"]
