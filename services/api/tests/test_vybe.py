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


class StreamLLM(FakeLLM):
    def __init__(self, pieces, whole=""):
        super().__init__(whole)
        self.pieces = pieces

    def chat_stream(self, messages, max_tokens=None, model=None):
        self.seen.append(messages)
        yield from self.pieces


def _events(c, body):
    import json as _j

    r = c.post("/v1/vybe/ask/stream", json=body)
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/x-ndjson")
    return [_j.loads(x) for x in r.text.splitlines() if x.strip()]


def test_streaming_hides_reasoning_and_actions_block(auth_client, monkeypatch):
    c, org_id, _ = auth_client
    from app.services import llm

    _dev(c, org_id, "dc-01", "Windows Server 2022")
    pieces = ["The user wants to know. I need to check facts...", "\nFINAL ANSWER:", " DNS on **dc-01** ", "looks fine [cmd win.net.ipconfig].",
              "\n```act", 'ions\n[{"type": "command", "id": "win.net.ipconfig", "device": "dc-01"}]\n```']
    monkeypatch.setattr(llm, "get_llm_client", lambda *a, **k: StreamLLM(pieces))
    ev = _events(c, {"question": "check dns on dc-01"})
    shown = "".join(e["text"] for e in ev if e["type"] == "delta")
    assert "user wants" not in shown and "```" not in shown and "actions" not in shown
    assert shown.startswith("DNS on **dc-01**")
    done = ev[-1]
    assert done["type"] == "done" and done["answer"].startswith("DNS on") and "```" not in done["answer"]
    assert done["actions"][0]["id"] == "win.net.ipconfig" and done["actions"][0]["device"] == "dc-01"


def test_streaming_direct_answer_and_fallbacks(auth_client, monkeypatch):
    c, _, _ = auth_client
    from app.services import llm

    direct = ["All quiet: no open alerts and every endpoint is online. ", "Nothing needs you today."]
    monkeypatch.setattr(llm, "get_llm_client", lambda *a, **k: StreamLLM(direct))
    ev = _events(c, {"question": "status?"})
    assert "".join(e["text"] for e in ev if e["type"] == "delta").startswith("All quiet") and ev[-1]["answer"].endswith("today.")

    class Broken(StreamLLM):
        def chat_stream(self, messages, max_tokens=None, model=None):
            raise RuntimeError("stream not supported")
            yield  # pragma: no cover

    monkeypatch.setattr(llm, "get_llm_client", lambda *a, **k: Broken([], "FINAL ANSWER: fine via the plain request"))
    assert _events(c, {"question": "status?"})[-1]["answer"] == "fine via the plain request"
    monkeypatch.setattr(llm, "get_llm_client", lambda *a, **k: None)
    assert _events(c, {"question": "status?"})[-1]["engine"] == "facts-only"


def test_page_context_reaches_the_model(auth_client, monkeypatch):
    c, org_id, _ = auth_client
    from app.services import llm

    d = _dev(c, org_id, "app-07", "Ubuntu 24.04")
    t = c.post("/v1/tickets", json={"org_id": org_id, "title": "Website returns 502", "body": "since 9:00", "device_id": d["id"]}).json()
    fake = FakeLLM("FINAL ANSWER: ok")
    monkeypatch.setattr(llm, "get_llm_client", lambda *a, **k: fake)
    c.post("/v1/vybe/ask", json={"question": "what is wrong here?", "context": {"page": "tickets", "ticket_id": t["id"], "device_id": d["id"]}})
    prompt = fake.seen[-1][-1]["content"]
    assert "Website returns 502" in prompt and '"device": "app-07"' in prompt and '"page_in_view": "tickets"' in prompt
    other = c.post("/v1/auth/bootstrap", json={"name": "Ctx other tenant"}).json()
    c.post("/v1/vybe/ask", json={"question": "what is wrong here?", "context": {"ticket_id": t["id"], "device_id": d["id"]}},
           headers={"Authorization": f"Bearer {other['access_token']}"})
    assert "Website returns 502" not in fake.seen[-1][-1]["content"] and "app-07" not in fake.seen[-1][-1]["content"]  # tenant-scoped


def test_roles_and_script_transform(auth_client, monkeypatch):
    c, _, _ = auth_client
    from app.services import llm

    r = c.get("/v1/vybe/commands?role=devops&os=linux").json()
    assert {x["category"] for x in r["commands"]} <= {"Containers", "Kubernetes", "Web servers", "Certificates", "Logs", "Code"}
    assert {x["key"] for x in r["roles"]} == {"sysadmin", "sysengineer", "netadmin", "neteng", "devops", "coder"}
    assert any(x["id"] == "lin.net.trace" for x in c.get("/v1/vybe/commands?role=netadmin&os=linux").json()["commands"])
    monkeypatch.setattr(llm, "get_llm_client", lambda *a, **k: FakeLLM("FINAL ANSWER: Converted.\n```bash\nls -la /tmp\n```\nNotes."))
    out = c.post("/v1/vybe/scripts/transform", json={"script": "Get-ChildItem C:\Temp", "mode": "convert", "to_os": "linux"}).json()
    assert out["script"] == "ls -la /tmp" and out["text"].startswith("Converted")
    assert c.post("/v1/vybe/scripts/transform", json={"script": "x", "mode": "delete"}).status_code == 422
