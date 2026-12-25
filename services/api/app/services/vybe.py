"""Vybe: the ProofOS IT assistant.

Vybe answers from this workspace's live facts (alerts, tickets, endpoints, changes, rollouts, backups,
storage, auto-fixes, knowledge articles) and the reviewed command vault, with Nemotron doing the reasoning.

What Vybe can and cannot do:
- It reads and explains, drafts reports, audits, scripts and knowledge articles.
- It may SUGGEST actions: a vault command on an endpoint, a ticket, a walkthrough. A suggestion is a button
  for a person. Vault commands that change something always go through an approval; Vybe never runs anything
  by itself and its own text never reaches an endpoint's shell.
- Every question and every action taken from it is a signed proof record.
"""
from __future__ import annotations

import base64
import datetime as dt
import json
import re

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.models.models import (Alert, Article, AutoFix, BackupAssignment, BackupPolicy, BackupRun, ChangeRequest, Device,
                               NetworkDevice, ProofRecord, Rollout, ScriptRun, Ticket, TicketComment)
from app.services import command_vault as vault
from app.services import ai_guard

PERSONA = (
    "You are Vybe, the IT assistant inside ProofOS, helping an IT team or MSP with troubleshooting, outages, "
    "reports, audits, changes, updates and rollbacks, backups, tickets and scripts on Windows, Linux and macOS.\n"
    "Rules:\n"
    "1. Use the FACTS given. Cite them inline like [alert 12], [ticket 7], [device ws-01], [kb 3], [cmd win.net.ipconfig]. "
    "If the facts do not answer the question, say what is missing and how to find it. Never invent endpoints, numbers or events.\n"
    "2. Be practical: short steps, most likely cause first, how to confirm it, how to fix it, how to roll back.\n"
    "3. Prefer commands from the COMMAND VAULT (cite their id). If you show any other command, label it 'not reviewed' and "
    "keep it read-only where possible.\n"
    "4. You cannot run anything yourself. To suggest actions, end your answer with one fenced block:\n"
    "```actions\n[{\"type\": \"command\", \"id\": \"<vault id>\", \"device\": \"<hostname>\"}, "
    "{\"type\": \"ticket\", \"title\": \"...\", \"priority\": \"normal|high|urgent\"}, {\"type\": \"walkthrough\", \"id\": \"<id>\"}]\n```\n"
    "Only include actions that clearly help. Omit the block if none.\n"
    "5. Plain, friendly, concise English. Use markdown headings and lists for reports.\n"
    "6. Do not show your reasoning or planning. Your reply must start with the line FINAL ANSWER: followed by the answer itself."
)
REASONING = re.compile(r"^\s*(the user (wants|asks|is asking)|i need to|i should|we need to|let me|okay[,.]|ok[,.]|first,? i)", re.I)


def final_text(text: str) -> str | None:
    """The answer without any leaked reasoning; None if the reply is only reasoning."""
    text = re.sub(r"(?s)<think>.*?</think>", "", text or "").strip()
    if "FINAL ANSWER:" in text:
        return text.rsplit("FINAL ANSWER:", 1)[1].strip()
    return None if REASONING.match(text) else text
MAX_HISTORY = 10
STOP = {"the", "a", "an", "is", "are", "on", "in", "of", "to", "and", "or", "for", "with", "my", "our", "what", "why", "how",
        "can", "you", "me", "it", "this", "that", "was", "be", "do", "does", "there", "any", "all", "from", "show", "help", "please"}


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _iso(t):
    if t is None:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=dt.timezone.utc)
    return t.isoformat(timespec="minutes")


def keywords(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9][a-z0-9._-]{2,}", (text or "").lower()) if w not in STOP][:12]


def mentioned_devices(db: Session, org_id: int, text: str) -> list[Device]:
    low = (text or "").lower()
    devs = db.query(Device).filter(Device.org_id == org_id).limit(5000).all()
    return [d for d in devs if d.hostname and len(d.hostname) >= 3 and d.hostname.lower() in low][:3]


def facts(db: Session, org_id: int, question: str, context: dict | None = None) -> dict:
    """The workspace's live state that a question could need. Small, factual, and scoped to the tenant."""
    now = _now()
    day = now - dt.timedelta(days=1)
    week = now - dt.timedelta(days=7)
    devs = db.query(Device).filter(Device.org_id == org_id)
    total = devs.count()
    from app.services.status_sync import effective_status

    offline = [d for d in devs.all() if effective_status(d) != "online"][:15]
    names = {d.id: d.hostname for d in db.query(Device.id, Device.hostname).filter(Device.org_id == org_id).limit(5000)}
    alerts = (db.query(Alert).filter(Alert.org_id == org_id, Alert.acked.is_(False)).order_by(Alert.severity, Alert.id.desc()).limit(20).all())
    tickets = (db.query(Ticket).filter(Ticket.org_id == org_id, Ticket.status.notin_(("closed", "resolved")))
               .order_by(Ticket.id.desc()).limit(12).all())
    rollouts = db.query(Rollout).filter(Rollout.org_id == org_id, Rollout.created_at >= week).order_by(Rollout.id.desc()).limit(8).all()
    changes = (db.query(ChangeRequest).filter(ChangeRequest.org_id == org_id).order_by(ChangeRequest.id.desc()).limit(6).all())
    fixes = db.query(AutoFix).filter(AutoFix.org_id == org_id, AutoFix.created_at >= week).order_by(AutoFix.id.desc()).limit(8).all()
    b_total = db.query(BackupAssignment).filter(BackupAssignment.org_id == org_id).count()
    b_fail = (db.query(BackupRun).filter(BackupRun.org_id == org_id, BackupRun.status == "failed", BackupRun.created_at >= week)
              .order_by(BackupRun.id.desc()).limit(6).all())
    out = {
        "proof_records": {"total": db.query(ProofRecord).filter(ProofRecord.org_id == org_id).count()},
        "reviewed_command_vault": {"total": len(vault.COMMANDS), "by_os": {family: sum(c["os"] == family for c in vault.COMMANDS) for family in ("windows", "linux", "macos")}},
        "now_utc": _iso(now),
        "endpoints": {"total": total, "not_online": [{"device": d.hostname, "status": effective_status(d), "last_seen": _iso(d.last_seen) if d.agent_version else None} for d in offline]},
        "open_alerts": [{"id": a.id, "device": names.get(a.device_id, ""), "kind": a.kind, "severity": a.severity,
                         "message": a.message[:200], "since": _iso(a.created_at), "count": a.occurrences} for a in alerts],
        "open_tickets": [{"id": t.id, "title": t.title[:150], "status": t.status, "priority": t.priority, "device": names.get(t.device_id, ""),
                          "assignee": t.assignee, "opened": _iso(t.created_at)} for t in tickets],
        "rollouts_7d": [{"id": r.id, "name": r.name, "kind": r.kind, "status": r.status, "ring": r.current_ring, "rollback_of": r.rollback_of,
                         "started": _iso(r.created_at)} for r in rollouts],
        "change_requests": [{"id": c.id, "title": c.title[:120], "status": c.status, "risk": c.risk,
                             "window": [_iso(c.window_start), _iso(c.window_end)], "has_rollback_plan": bool(c.rollback_plan)} for c in changes],
        "autofix_7d": [{"id": f.id, "device": names.get(f.device_id, ""), "fix": f.playbook, "status": f.status, "ticket": f.ticket_id} for f in fixes],
        "backups": {"endpoints_covered": b_total, "failed_runs_7d": [{"device": names.get(r.device_id, ""), "kind": r.kind, "error": (r.error or "")[:160],
                                                                     "when": _iso(r.created_at)} for r in b_fail]},
    }
    context = context or {}
    # Network devices: always summarised (small), so network questions have facts to work from.
    nds = db.query(NetworkDevice).filter(NetworkDevice.org_id == org_id).limit(40).all()
    if nds:
        out["network_devices"] = [{"device": names.get(n.device_id, n.host), "host": n.host, "vendor": n.vendor, "model": n.model[:60],
                                   "reachable": n.reachable, "snmp_ok": n.snmp_ok, "ports_up": n.if_up, "ports_down": n.if_down,
                                   "latency_ms": n.latency_ms, "error": n.last_error[:120], "polled": _iso(n.last_polled_at)} for n in nds]
    # The page the person is looking at.
    if context.get("page"):
        out["page_in_view"] = str(context["page"])[:40]
    tid = context.get("ticket_id")
    ticket_device_id = None
    if tid:
        tk = db.query(Ticket).filter(Ticket.id == int(tid), Ticket.org_id == org_id).first()
        if tk:
            ticket_device_id = tk.device_id
            notes = db.query(TicketComment).filter(TicketComment.ticket_id == tk.id).order_by(TicketComment.id.desc()).limit(8).all()
            out["ticket_in_view"] = {"id": tk.id, "title": tk.title, "status": tk.status, "priority": tk.priority, "device": names.get(tk.device_id, ""),
                                     "body": tk.body[:1500], "notes": [{"by": c.author, "text": c.body[:600]} for c in reversed(notes)]}
    # Endpoint-level detail for any endpoint named in the question or open on screen.
    detail = []
    targets = mentioned_devices(db, org_id, question)
    did = context.get("device_id") or ticket_device_id
    if did:
        d0 = db.query(Device).filter(Device.id == int(did), Device.org_id == org_id).first()
        if d0 and d0 not in targets:
            targets.insert(0, d0)
    for d in targets[:3]:
        runs = db.query(ScriptRun).filter(ScriptRun.device_id == d.id, ScriptRun.created_at >= day).order_by(ScriptRun.id.desc()).limit(5).all()
        pols = (db.query(BackupPolicy.name, BackupAssignment.last_status, BackupAssignment.last_success_at)
                .join(BackupPolicy, BackupPolicy.id == BackupAssignment.policy_id).filter(BackupAssignment.device_id == d.id).all())
        detail.append({"device": d.hostname, "os": d.os, "status": d.status, "last_seen": _iso(d.last_seen),
                       "agent_version": getattr(d, "agent_version", ""),
                       "alerts": [a["message"] for a in out["open_alerts"] if a["device"] == d.hostname][:8],
                       "commands_24h": [{"run": r.id, "status": r.status, "exit": r.exit_code, "output_tail": (r.output or "")[-300:]} for r in runs],
                       "backups": [{"policy": p, "last": s, "last_success": _iso(t)} for p, s, t in pols]})
    if detail:
        out["endpoint_detail"] = detail
    words = keywords(question)
    if words:
        cond = [or_(Article.title.ilike(f"%{w}%"), Article.tags.ilike(f"%{w}%"), Article.body.ilike(f"%{w}%")) for w in words[:6]]
        arts = db.query(Article).filter(Article.org_id == org_id, Article.published.is_(True), or_(*cond)).limit(4).all()
        out["knowledge"] = [{"id": a.id, "title": a.title, "excerpt": a.body[:500]} for a in arts]
    return out


def vault_hits(question: str, devices: list[Device]) -> list[dict]:
    families = {vault.os_family(d.os) for d in devices} or {"windows", "linux", "macos"}
    words = set(keywords(question))
    scored = []
    for c in vault.COMMANDS:
        if c["os"] not in families:
            continue
        hay = set(re.findall(r"[a-z0-9]+", f"{c['title']} {c['category']} {c['note']}".lower()))
        score = len(words & hay)
        if score:
            scored.append((score, c))
    scored.sort(key=lambda x: -x[0])
    return [{"id": c["id"], "os": c["os"], "title": c["title"], "risk": c["risk"]} for _, c in scored[:12]]


ACTIONS = re.compile(r"```actions\s*(\[.*?\])\s*```", re.S)


def parse_actions(db: Session, org_id: int, text: str) -> tuple[str, list[dict]]:
    """Strip the actions block and keep only actions that are valid in this workspace."""
    m = ACTIONS.search(text or "")
    if not m:
        return text, []
    clean = (text[:m.start()] + text[m.end():]).strip()
    try:
        raw = json.loads(m.group(1))
    except ValueError:
        return clean, []
    out = []
    for a in raw if isinstance(raw, list) else []:
        if not isinstance(a, dict):
            continue
        if a.get("type") == "command" and a.get("id") in vault.BY_ID:
            c = vault.BY_ID[a["id"]]
            named = (db.query(Device).filter(Device.org_id == org_id, Device.hostname == str(a.get("device", ""))).limit(2).all()
                     if a.get("device") else [])
            d = named[0] if len(named) == 1 else None  # a shared name is not enough to pick a machine
            if d is not None and vault.os_family(d.os) != c["os"]:
                continue
            out.append({"type": "command", "id": c["id"], "title": c["title"], "risk": c["risk"], "command": c["command"],
                        "device_id": d.id if d else None, "device": d.hostname if d else ""})
        elif a.get("type") == "ticket" and str(a.get("title", "")).strip():
            pr = a.get("priority") if a.get("priority") in ("low", "normal", "high", "urgent") else "normal"
            out.append({"type": "ticket", "title": str(a["title"])[:200], "priority": pr})
        elif a.get("type") == "walkthrough" and any(w["id"] == a.get("id") for w in vault.WALKTHROUGHS):
            out.append({"type": "walkthrough", "id": a["id"], "title": next(w["title"] for w in vault.WALKTHROUGHS if w["id"] == a["id"])})
    return clean, out[:6]


def prepare(db: Session, org_id: int, question: str, history: list[dict], context: dict | None = None) -> dict:
    """Everything a Vybe answer needs, gathered while the database session is open."""
    from app.services import llm

    f = facts(db, org_id, question, context)
    devs = mentioned_devices(db, org_id, question)
    if (context or {}).get("device_id"):
        devs = [d for d in db.query(Device).filter(Device.id == int(context["device_id"]), Device.org_id == org_id)] + devs
    hits = vault_hits(question, devs)
    msgs = [{"role": m["role"], "content": str(m["content"])[:4000]} for m in history[-MAX_HISTORY:] if m.get("role") in ("user", "assistant")]
    msgs.append({"role": "user", "content": (
        f"{PERSONA}\n\nFACTS (live, this workspace only):\n{json.dumps(f, default=str)}\n\n"
        f"COMMAND VAULT (reviewed; full text is shown to the user when you cite an id):\n{json.dumps(hits)}\n"
        f"WALKTHROUGHS: {json.dumps([{'id': w['id'], 'title': w['title']} for w in vault.WALKTHROUGHS])}\n\nQUESTION: {question}")})
    return {"facts": f, "vault": hits, "msgs": msgs, "client": llm.get_llm_client(org_id)}


def finish(org_id: int, text: str, hits: list[dict], facts: dict | None = None) -> dict:
    from app.core.db import SessionLocal
    from app.core.workspace import bind

    with SessionLocal() as db:
        bind(db, org_id)
        answer, actions = parse_actions(db, org_id, text)
    answer = ai_guard.safe_answer(answer)
    if ai_guard.suspicious(facts or {}):
        actions = [a for a in actions if a["type"] != "command"]
        answer += ai_guard.NO_COMMANDS
    return {"answer": answer, "engine": "nemotron", "vault": hits, "actions": actions,
            "cited": sorted(set(re.findall(r"\[(?:alert|ticket|kb) \d+\]", answer)))}


NO_AI = "The AI model is not reachable right now. Here is what ProofOS can show you directly."


def ask(db: Session, org_id: int, question: str, history: list[dict], context: dict | None = None) -> dict:
    pre = prepare(db, org_id, question, history, context)
    client, msgs, f, hits = pre["client"], pre["msgs"], pre["facts"], pre["vault"]
    if client is None:
        return {"answer": NO_AI, "engine": "facts-only", "facts": f, "vault": hits, "actions": []}
    text = None
    try:
        for attempt in range(2):  # one retry when the model only "thinks aloud"
            raw = client.chat(msgs, max_tokens=3500)
            text = final_text(raw)
            if text:
                break
            msgs = [*msgs, {"role": "assistant", "content": raw[-1500:]},
                    {"role": "user", "content": "Now write only the final answer for the user. Start with FINAL ANSWER:"}]
    except Exception as exc:  # noqa: BLE001
        return {"answer": f"The AI model did not answer ({str(exc)[:120]}). Try again in a moment.", "engine": "error", "facts": f,
                "vault": hits, "actions": []}
    if not text:
        return {"answer": "The AI model did not produce a usable answer. Try asking again, perhaps more specifically.", "engine": "error",
                "facts": f, "vault": hits, "actions": []}
    return finish(org_id, text, hits, f)


MARK = "FINAL ANSWER:"
HOLD = len("```actions")  # keep back a tail so a starting actions block is never shown


def stream(org_id: int, pre: dict):
    """Yield events: {"type": "status"} while the model works, {"type": "delta", "text"} for visible answer text,
    and one {"type": "done", ...} with the cleaned answer and validated actions. Leaked reasoning is never shown."""
    client, msgs, f, hits = pre["client"], pre["msgs"], pre["facts"], pre["vault"]
    if client is None:
        yield {"type": "done", "answer": NO_AI, "engine": "facts-only", "facts": f, "vault": hits, "actions": []}
        return
    yield {"type": "status", "text": "Looking at your workspace…"}
    raw, shown, started = "", 0, False
    try:
        for piece in client.chat_stream(msgs, max_tokens=3500):
            raw += piece
            if not started:
                if MARK in raw:
                    started = True
                    base = raw.index(MARK) + len(MARK)
                    shown = base
                elif len(raw) > 40 and not REASONING.match(raw.lstrip()) and "<think>" not in raw:
                    started, shown = True, 0  # the model answered directly without the marker
                else:
                    continue
            if MARK in raw[shown:]:  # a second marker: the real answer starts again after it
                shown = raw.rindex(MARK) + len(MARK)
            visible_end = raw.find("```actions", shown)
            limit = visible_end if visible_end >= 0 else max(shown, len(raw) - HOLD)
            if limit > shown:
                chunk = raw[shown:limit]
                if shown == 0 or raw[:shown].endswith(MARK):
                    chunk = chunk.lstrip()
                if chunk:
                    yield {"type": "delta", "text": chunk}
                shown = limit
    except Exception as exc:  # noqa: BLE001 - fall back to one plain request
        raw = ""
        try:
            raw = client.chat(msgs, max_tokens=3500)
        except Exception:  # noqa: BLE001
            yield {"type": "done", "answer": f"The AI model did not answer ({str(exc)[:120]}). Try again in a moment.", "engine": "error",
                   "facts": f, "vault": hits, "actions": []}
            return
    text = final_text(raw)
    if not text:  # only reasoning came back: ask once more for the answer itself
        try:
            again = client.chat([*msgs, {"role": "assistant", "content": raw[-1500:]},
                                 {"role": "user", "content": "Now write only the final answer for the user. Start with FINAL ANSWER:"}], max_tokens=3500)
            text = final_text(again)
        except Exception:  # noqa: BLE001
            text = None
    if not text:
        yield {"type": "done", "answer": "The AI model did not produce a usable answer. Try asking again, perhaps more specifically.",
               "engine": "error", "facts": f, "vault": hits, "actions": []}
        return
    yield {"type": "done", **finish(org_id, text, hits, f)}


# ------------------------------------------------------------ knowledge from tickets, with proof
def _decode(rec: ProofRecord) -> dict:
    try:
        return json.loads(base64.urlsafe_b64decode(rec.canonical_bytes))
    except Exception:  # noqa: BLE001
        return {}


def ticket_proof(db: Session, ticket: Ticket) -> list[dict]:
    """Signed proof records about this ticket or its endpoint while it was open."""
    start = ticket.created_at - dt.timedelta(minutes=10)
    end = (ticket.updated_at or _now()) + dt.timedelta(hours=1)
    recs = (db.query(ProofRecord).filter(ProofRecord.org_id == ticket.org_id, ProofRecord.created_at >= start, ProofRecord.created_at <= end)
            .order_by(ProofRecord.created_at).limit(3000).all())
    out = []
    for r in recs:
        b = _decode(r)
        p, w = b.get("payload") or {}, b.get("where") or {}
        if p.get("ticket_id") == ticket.id or (ticket.device_id and (w.get("device_id") == ticket.device_id or p.get("device_id") == ticket.device_id)):
            out.append({"id": r.id, "what": r.what, "when": _iso(r.created_at), "digest": r.payload_digest,
                        "summary": json.dumps(p, default=str)[:240]})
    return out[:60]


def draft_article(db: Session, ticket: Ticket) -> dict:
    from app.services import llm

    comments = db.query(TicketComment).filter(TicketComment.ticket_id == ticket.id).order_by(TicketComment.id).all()
    proof = ticket_proof(db, ticket)
    dev = db.get(Device, ticket.device_id) if ticket.device_id else None
    client = llm.get_llm_client(ticket.org_id)
    if client is None:
        raise RuntimeError("Nemotron is not reachable")
    prompt = (
        "Write an internal IT knowledge-base article from this resolved ticket, for technicians who meet the same problem.\n"
        "Sections (markdown): ## Symptoms, ## Cause, ## Fix (numbered steps, exact commands), ## How to confirm it is fixed, "
        "## Roll back, ## Prevent it. Only use what the ticket, its notes and the proof records show; where something is not known, "
        "say so. No names of people or customers. End with one line: TAGS: comma-separated keywords.\n\n"
        f"Endpoint OS: {dev.os if dev else 'unknown'}\nTicket: {ticket.title}\n{ticket.body[:3000]}\n\nNotes:\n"
        + "\n---\n".join(c.body[:1500] for c in comments[-20:])
        + "\n\nProof records (what ProofOS recorded):\n" + "\n".join(f"- {p['when']} {p['what']}: {p['summary']}" for p in proof[:40]))
    text = client.chat([{"role": "user", "content": prompt}], max_tokens=1600)
    tags = ""
    m = re.search(r"^TAGS:\s*(.+)$", text, re.M)
    if m:
        tags = m.group(1).strip()[:450]
        text = (text[:m.start()] + text[m.end():]).strip()
    return {"title": re.sub(r"^Auto-fix:\s*", "", ticket.title)[:200], "body": text, "tags": tags, "proof": proof}


SCRIPT_DANGER = [
    (r"Format-Volume|format\s+[a-z]:|mkfs\.|diskpart", "formats a disk"),
    (r"rm\s+-rf\s+/(\s|$)|Remove-Item\s+[\"']?[A-Za-z]:\\[\"']?\s+-Recurse", "deletes a whole drive or the root"),
    (r"Clear-EventLog|wevtutil\s+cl|journalctl\s+--vacuum-size=0", "erases logs (also the audit trail)"),
    (r"Invoke-Expression|\biex\b|curl[^|\n]*\|\s*(ba)?sh|DownloadString", "downloads and runs code"),
    (r"Set-MpPreference\s+-Disable|Stop-Service\s+WinDefend|ufw\s+disable|setenforce\s+0", "turns off a security control"),
    (r"(password|secret|apikey)\s*=\s*[\"'][^\"']{4,}", "contains a hard-coded secret"),
    (r"shutdown|Restart-Computer|reboot\b", "restarts the endpoint"),
]


def review_script(text: str) -> list[str]:
    return sorted({why for pat, why in SCRIPT_DANGER if re.search(pat, text or "", re.I)})


def write_script(goal: str, os_name: str, org_id: int | None = None) -> dict:
    from app.services import llm

    client = llm.get_llm_client(org_id)
    if client is None:
        raise RuntimeError("Nemotron is not reachable")
    lang = {"windows": "PowerShell 5.1 (works on Windows PowerShell and PowerShell 7)", "linux": "POSIX sh / bash",
            "macos": "zsh / bash for macOS"}[os_name]
    text = client.chat([{"role": "user", "content": (
        f"Write a {lang} script for this IT task: {goal}\n"
        "Requirements: safe by default (read-only unless the task needs a change), a -WhatIf / DRY_RUN switch when it changes "
        "anything, clear output lines, exit code 0 on success and non-zero on failure, comments for each step, no hard-coded "
        "passwords, no downloading code from the internet. Reply with ONE fenced code block, then 2-4 short notes on what it "
        "does and how to roll back.")}], max_tokens=1600)
    m = re.search(r"```[a-zA-Z0-9]*\n(.*?)```", text, re.S)
    code = m.group(1).strip() if m else text.strip()
    notes = (text[m.end():] if m else "").strip()
    if os_name == "windows" and not code.startswith("#proofos:shell="):
        code = vault.PS + code
    return {"script": code, "notes": notes, "warnings": review_script(code), "reviewed": False}


def transform_script(text: str, mode: str, to_os: str, org_id: int | None = None) -> dict:
    """Explain, convert or review a script (or an error message). Output is advice or a draft; nothing runs."""
    from app.services import llm

    client = llm.get_llm_client(org_id)
    if client is None:
        raise RuntimeError("the AI model is not reachable")
    lang = {"windows": "PowerShell 5.1", "linux": "bash", "macos": "zsh/bash for macOS"}[to_os]
    ask_for = {
        "explain": "Explain what this script or error message does or means, step by step, for an IT professional. Point out anything risky. "
                   "If it is an error, give the most likely causes and how to fix each. No code unless needed for a fix.",
        "convert": f"Convert this script to {lang}, keeping the behaviour the same. Reply with ONE fenced code block, then short notes on "
                   "anything that cannot be converted exactly.",
        "review": "Review this script like a senior engineer: bugs, edge cases, security problems, missing error handling, and idempotency. "
                  "List findings by severity, then give a corrected version in ONE fenced code block.",
    }[mode]
    out = client.chat([{"role": "user", "content": f"{ask_for}\n\n----\n{text}\n----\nStart your reply with FINAL ANSWER:"}], max_tokens=3000)
    body = final_text(out) or out
    m = re.search(r"```[a-zA-Z0-9]*\n(.*?)```", body, re.S)
    code = m.group(1).strip() if m else ""
    if code and to_os == "windows" and mode == "convert" and not code.startswith("#proofos:shell="):
        code = vault.PS + code
    return {"text": body, "script": code, "warnings": review_script(code) if code else []}
