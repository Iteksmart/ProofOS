"""Vybe (IT assistant), command vault, scripts, knowledge from tickets, and the workspace's AI model."""
from __future__ import annotations

import datetime as dt
import ipaddress
import json
import re
import socket
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.proof import emit
from app.core.security import actor_of, get_current_user
from app.models.models import AiProviderSetting, Approval, Article, ArticleEvidence, Device, Ticket
from app.services import command_vault as cv
from app.services import llm, vault, vybe
from app.services.execution import queue_command

router = APIRouter()
PLACEHOLDER = re.compile(r"<[a-z][a-z0-9_-]*>")


def _writer(user):
    if user.role not in {"admin", "manager"}:
        raise HTTPException(status_code=403, detail="admin/manager only")


# ------------------------------------------------------------------ chat
class Msg(BaseModel):
    role: str = Field(pattern="^(user|assistant)$")
    content: str = Field(max_length=8000)


class PageContext(BaseModel):
    page: str = Field(default="", max_length=40)
    device_id: int | None = None
    ticket_id: int | None = None


class AskIn(BaseModel):
    question: str = Field(min_length=2, max_length=4000)
    history: list[Msg] = Field(default_factory=list, max_length=30)
    context: PageContext = Field(default_factory=PageContext)


@router.post("/ask")
def ask(payload: AskIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    result = vybe.ask(db, user.org_id, payload.question, [m.model_dump() for m in payload.history], payload.context.model_dump())
    emit(db, "vybe.ask", {"question": payload.question[:300], "engine": result["engine"], "actions": [a["type"] for a in result["actions"]],
                          "page": payload.context.page}, actor_of(user), {"org_id": user.org_id}, {"reason": "IT assistant"})
    return result


@router.post("/ask/stream")
def ask_stream(payload: AskIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """The same answer as /ask, streamed as newline-delimited JSON events (status, delta, done)."""
    pre = vybe.prepare(db, user.org_id, payload.question, [m.model_dump() for m in payload.history], payload.context.model_dump())
    emit(db, "vybe.ask", {"question": payload.question[:300], "engine": "stream", "page": payload.context.page}, actor_of(user),
         {"org_id": user.org_id}, {"reason": "IT assistant"})
    org_id = user.org_id

    def events():
        for ev in vybe.stream(org_id, pre):
            yield json.dumps(ev, default=str) + "\n"

    return StreamingResponse(events(), media_type="application/x-ndjson", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


# ------------------------------------------------------------------ command vault
@router.get("/commands")
def commands(q: str = "", os: str = "", role: str = "", user=Depends(get_current_user)):
    return {"commands": cv.search(q, os, 300, role), "walkthroughs": cv.WALKTHROUGHS,
            "roles": [{"key": k, "label": v["label"], "starters": v["starters"]} for k, v in cv.ROLES.items()]}


class RunIn(BaseModel):
    command_id: str = Field(max_length=80)
    device_id: int
    reason: str = Field(default="", max_length=500)


@router.post("/commands/run", status_code=202)
def run_command(payload: RunIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Read-only vault commands run now (admin/manager). Commands that change something become an approval request.
    Commands with <placeholders> cannot run from here: copy them into the command console and fill them in."""
    _writer(user)
    c = cv.BY_ID.get(payload.command_id)
    if c is None:
        raise HTTPException(status_code=404, detail="unknown command")
    dev = db.query(Device).filter(Device.id == payload.device_id, Device.org_id == user.org_id).first()
    if dev is None:
        raise HTTPException(status_code=404, detail="endpoint not found")
    if cv.os_family(dev.os) != c["os"]:
        raise HTTPException(status_code=422, detail=f"this command is for {c['os']}; {dev.hostname} runs {dev.os}")
    if PLACEHOLDER.search(c["command"]):
        raise HTTPException(status_code=422, detail="this command has placeholders; open it in the command console and fill them in")
    if c["risk"] == "read":
        run = queue_command(db, user.org_id, dev.id, c["command"], actor_of(user))
        db.commit()
        return {"run_id": run.id, "status": "queued"}
    ap = Approval(org_id=user.org_id, requester_id=user.email, requester_kind="user", kind="command",
                  description=f"{c['title']} on {dev.hostname}" + (f": {payload.reason}" if payload.reason else ""),
                  target_type="device", target_id=dev.id, payload=json.dumps({"device_id": dev.id, "body": c["command"], "vault_id": c["id"]}))
    db.add(ap)
    db.commit()
    emit(db, "vybe.command.proposed", {"approval_id": ap.id, "command_id": c["id"], "device_id": dev.id}, actor_of(user),
         {"org_id": user.org_id, "device_id": dev.id}, {"reason": "changes the endpoint: needs approval"})
    return {"approval_id": ap.id, "status": "awaiting_approval"}


# ------------------------------------------------------------------ scripts
class ScriptIn(BaseModel):
    goal: str = Field(min_length=5, max_length=2000)
    os: str = Field(pattern="^(windows|linux|macos)$")


@router.post("/scripts/write")
def write_script(payload: ScriptIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    try:
        out = vybe.write_script(payload.goal, payload.os, user.org_id)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"the AI model did not answer: {str(exc)[:150]}") from exc
    emit(db, "vybe.script.drafted", {"os": payload.os, "goal": payload.goal[:300], "warnings": out["warnings"]}, actor_of(user),
         {"org_id": user.org_id}, {"reason": "script draft (not run)"})
    return out


class TransformIn(BaseModel):
    script: str = Field(min_length=3, max_length=50000)
    mode: str = Field(pattern="^(explain|convert|review)$")
    to_os: str = Field(default="linux", pattern="^(windows|linux|macos)$")


@router.post("/scripts/transform")
def transform(payload: TransformIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Explain a script or error, convert a script to another OS, or review it for bugs and risks. Nothing runs."""
    try:
        out = vybe.transform_script(payload.script, payload.mode, payload.to_os, user.org_id)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"the AI model did not answer: {str(exc)[:150]}") from exc
    emit(db, f"vybe.script.{payload.mode}", {"chars": len(payload.script), "to_os": payload.to_os if payload.mode == "convert" else ""},
         actor_of(user), {"org_id": user.org_id}, {"reason": "script help (not run)"})
    return out


class ReviewIn(BaseModel):
    script: str = Field(max_length=100000)


@router.post("/scripts/review")
def review(payload: ReviewIn, user=Depends(get_current_user)):
    return {"warnings": vybe.review_script(payload.script)}


# ------------------------------------------------------------------ knowledge from tickets, with proof
@router.post("/tickets/{ticket_id}/article", status_code=201)
def article_from_ticket(ticket_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Draft a knowledge article from a ticket, with the proof records it was written from. Saved unpublished for review."""
    _writer(user)
    t = db.query(Ticket).filter(Ticket.id == ticket_id, Ticket.org_id == user.org_id).first()
    if t is None:
        raise HTTPException(status_code=404, detail="ticket not found")
    try:
        d = vybe.draft_article(db, t)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"the AI model did not answer: {str(exc)[:150]}") from exc
    proof = [{k: p[k] for k in ("id", "what", "when", "digest")} for p in d["proof"]]
    footer = "\n\n---\n**Evidence:** written from ticket #%d and %d signed ProofOS records%s." % (
        t.id, len(proof), (": " + ", ".join(f"`{p['what']}` {p['id'][:8]}" for p in proof[:12])) if proof else "")
    a = Article(org_id=user.org_id, title=d["title"], body=d["body"] + footer, category="from-tickets", tags=d["tags"], published=False)
    db.add(a)
    db.flush()
    db.add(ArticleEvidence(article_id=a.id, org_id=user.org_id, ticket_id=t.id, proof=json.dumps(proof), drafted_by="vybe"))
    db.commit()
    emit(db, "kb.article.drafted", {"article_id": a.id, "ticket_id": t.id, "proof_ids": [p["id"] for p in proof]}, actor_of(user),
         {"org_id": user.org_id}, {"reason": "knowledge from a resolved ticket"})
    return {"id": a.id, "title": a.title, "body": a.body, "tags": a.tags, "published": False, "proof": proof}


@router.get("/articles/{article_id}/evidence")
def evidence(article_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    e = db.query(ArticleEvidence).filter(ArticleEvidence.article_id == article_id, ArticleEvidence.org_id == user.org_id).first()
    if e is None:
        return {"ticket_id": None, "proof": []}
    return {"ticket_id": e.ticket_id, "proof": json.loads(e.proof), "drafted_by": e.drafted_by, "created_at": e.created_at}


# ------------------------------------------------------------------ the workspace's AI model
def _check_url(url: str) -> None:
    u = urlparse(url)
    if u.scheme != "https" or not u.hostname:
        raise HTTPException(status_code=422, detail="the endpoint must be an https:// URL")
    try:
        infos = socket.getaddrinfo(u.hostname, 443)
    except OSError as exc:
        raise HTTPException(status_code=422, detail=f"cannot resolve {u.hostname}") from exc
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            raise HTTPException(status_code=422, detail="the endpoint must be a public address")


def _view(s: AiProviderSetting | None) -> dict:
    return {"provider": s.provider if s else "nemotron", "model": s.model if s else "", "base_url": s.base_url if s else "",
            "key_hint": s.key_hint if s else "", "has_key": bool(s and s.key_enc),
            "last_test_ok": s.last_test_ok if s else None, "last_test_detail": s.last_test_detail if s else "",
            "updated_by": s.updated_by if s else "",
            "providers": [{"key": k, **v} for k, v in llm.PROVIDERS.items()]}


@router.get("/ai-provider")
def get_provider(db: Session = Depends(get_db), user=Depends(get_current_user)):
    return _view(db.get(AiProviderSetting, user.org_id))


class ProviderIn(BaseModel):
    provider: str = Field(max_length=20)
    model: str = Field(default="", max_length=120)
    base_url: str = Field(default="", max_length=300)
    api_key: str = Field(default="", max_length=500)  # empty = keep the stored key


def _test(provider: str, model: str, base_url: str, key: str) -> tuple[bool, str]:
    try:
        text = llm.client_for(provider, model, base_url, key).chat([{"role": "user", "content": "Reply with the single word: ready"}], max_tokens=20)
        return True, f"answered: {text[:60]}"
    except Exception as exc:  # noqa: BLE001
        msg = str(exc)
        for secret in (key,):
            if secret:
                msg = msg.replace(secret, "***")
        return False, msg[:250]


@router.put("/ai-provider")
def set_provider(payload: ProviderIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Choose this workspace's AI model. The key is tested, stored encrypted, and never shown again (only its last 4 characters)."""
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="admins only")
    if payload.provider not in llm.PROVIDERS:
        raise HTTPException(status_code=422, detail="unknown provider")
    s = db.get(AiProviderSetting, user.org_id) or AiProviderSetting(org_id=user.org_id)
    if payload.provider == "nemotron":
        s.provider, s.model, s.base_url, s.key_enc, s.key_hint = "nemotron", "", "", "", ""
        s.last_test_ok, s.last_test_detail = None, ""
    else:
        spec = llm.PROVIDERS[payload.provider]
        base = payload.base_url.strip() or spec["base_url"]
        if payload.provider == "custom" or (payload.base_url.strip() and payload.base_url.strip() != spec["base_url"]):
            _check_url(base)
        model = payload.model.strip() or spec["model"]
        if not model:
            raise HTTPException(status_code=422, detail="enter the model name (for example from the provider's model list)")
        key = payload.api_key.strip()
        if not key:
            if not s.key_enc or s.provider != payload.provider:
                raise HTTPException(status_code=422, detail="enter the API key")
            key = vault.decrypt(s.key_enc)
        ok, detail = _test(payload.provider, model, base, key)
        if not ok:
            raise HTTPException(status_code=422, detail=f"the provider did not accept this setup: {detail}")
        s.provider, s.model, s.base_url = payload.provider, model, base
        s.key_enc, s.key_hint = vault.encrypt(key), "…" + key[-4:]
        s.last_test_ok, s.last_test_detail = True, detail
    s.updated_by = user.email
    s.updated_at = dt.datetime.now(dt.timezone.utc)
    db.add(s)
    db.commit()
    emit(db, "ai.provider.changed", {"provider": s.provider, "model": s.model, "base_url": s.base_url}, actor_of(user),
         {"org_id": user.org_id}, {"reason": "workspace AI model"})
    return _view(s)


@router.post("/ai-provider/test")
def test_provider(db: Session = Depends(get_db), user=Depends(get_current_user)):
    s = db.get(AiProviderSetting, user.org_id)
    if s is None or s.provider == "nemotron":
        c = llm.get_llm_client(user.org_id)
        if c is None:
            return {"ok": False, "detail": "no AI model is configured"}
        try:
            return {"ok": True, "detail": "Nemotron answered: " + c.chat([{"role": "user", "content": "Reply with the single word: ready"}], max_tokens=20)[:60]}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "detail": str(exc)[:200]}
    ok, detail = _test(s.provider, s.model, s.base_url, vault.decrypt(s.key_enc))
    s.last_test_ok, s.last_test_detail = ok, detail
    db.commit()
    return {"ok": ok, "detail": detail}
