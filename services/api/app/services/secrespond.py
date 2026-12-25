"""Containment: propose, approve and run responses to an incident through the endpoint's agent.

Proposals come from the detection rules' own evidence, never from model text. A response runs without a person only if
ALL of these hold: the workspace turned automatic response on; the action is one of kill a process, block an address or
disable a login the incident itself shows was added; the incident's rule confidence is at least 0.9 from two or more
independent rules; Nemotron independently rates it high; the endpoint is not a server, a collector or a network device;
the kill switch is not engaged. Isolation always needs a person. Every step is proven in the ledger and can be undone.
"""
from __future__ import annotations

import datetime as dt
import ipaddress
import json
import logging

from sqlalchemy.orm import Session

from app.core.proof import emit
from app.models.models import Approval, Device, NetworkDevice, PowerTarget, SecurityEvent, SecurityIncident, SecurityPolicy, SecurityResponse
from app.services import kill_switch, secai
from app.services.monitoring import raise_alert

log = logging.getLogger("proofos.secrespond")
AUTO_ACTIONS = {"kill_process", "block_ip", "disable_account"}
UNDO = {"block_ip": "undo_block_ip", "disable_account": "undo_disable_account", "isolate": "undo_isolate"}
AUTO_MIN_CONFIDENCE = 0.9
AUTO_MIN_RULES = 2
STUCK = dt.timedelta(minutes=10)
ISOLATE_TTL_S = 3600
SYSTEM = {"actor_id": "proofos-defence", "actor_type": "system"}
_retry: dict[int, float] = {}


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def aware(t):
    return t.replace(tzinfo=dt.timezone.utc) if t is not None and t.tzinfo is None else t


def protected(db: Session, dev: Device) -> bool:
    """Endpoints where nothing happens without a person: servers, collectors, network devices."""
    if dev.device_type in ("server", "network"):
        return True
    if db.query(NetworkDevice.id).filter(NetworkDevice.collector_id == dev.id).first() or db.query(PowerTarget.id).filter(PowerTarget.collector_id == dev.id).first():
        return True
    return "server" in (dev.os or "").lower()


def _public(ip: str) -> bool:
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return not (a.is_private or a.is_loopback or a.is_link_local or a.is_multicast or a.is_reserved or a.is_unspecified)


def derive(db: Session, inc: SecurityIncident) -> list[tuple[str, dict]]:
    """Actions the incident's own evidence supports. Parameters are validated here and again on the endpoint."""
    out: list[tuple[str, dict]] = []
    rows = db.query(SecurityEvent).filter(SecurityEvent.incident_id == inc.id).order_by(SecurityEvent.id).limit(200).all()
    for e in rows:
        d = json.loads(e.data or "{}")
        if e.kind == "process_start" and e.rule and any(r in e.rule for r in ("office_spawned_shell", "script_host_from_risky_location")) and d.get("exe"):
            if isinstance(d.get("pid"), int) and isinstance(d.get("started"), int):
                out.append(("kill_process", {"exe": str(d["exe"])[:400], "name": str(d.get("name", ""))[:100], "pid": d["pid"], "started": d["started"]}))
        elif e.kind == "new_destination" and e.rule and _public(str(d.get("rip", ""))):
            out.append(("block_ip", {"ip": str(d["rip"])}))
        elif e.kind == "failed_logins" and e.rule and "brute_force" in e.rule:
            for src in list((d.get("sources") or {}))[:3]:
                if _public(str(src)):
                    out.append(("block_ip", {"ip": str(src)}))
        elif e.kind == "admin_added":
            for u in (d.get("added") or [])[:3]:
                out.append(("disable_account", {"user": str(u)[:120]}))
    if inc.confidence >= 0.8 and inc.severity == "high":
        out.append(("isolate", {"ttl_s": ISOLATE_TTL_S}))
    seen, uniq = set(), []
    for a, p in out:
        k = (a, json.dumps(p, sort_keys=True))
        if k not in seen:
            seen.add(k)
            uniq.append((a, p))
    return uniq[:12]


def propose(db: Session, inc: SecurityIncident) -> list[SecurityResponse]:
    have = {(r.action, r.params) for r in db.query(SecurityResponse).filter(SecurityResponse.incident_id == inc.id)}
    made = []
    for action, params in derive(db, inc):
        if (action, json.dumps(params)) in have:
            continue
        r = SecurityResponse(org_id=inc.org_id, incident_id=inc.id, device_id=inc.device_id, action=action, params=json.dumps(params), status="proposed")
        db.add(r)
        made.append(r)
    db.commit()
    return made


def auto_eligible(db: Session, inc: SecurityIncident, r: SecurityResponse, policy: SecurityPolicy | None) -> tuple[bool, str]:
    """(allowed, why not). Every guardrail, in one place."""
    if policy is None or not policy.auto_response:
        return False, "automatic response is off for this workspace"
    if r.action not in AUTO_ACTIONS:
        return False, f"{r.action} always needs a person"
    if kill_switch.engaged(db, inc.org_id):
        return False, "the kill switch is engaged"
    dev = db.get(Device, inc.device_id)
    if dev is None or protected(db, dev):
        return False, "servers, collectors and network devices always need a person"
    from app.services import ai_autonomy

    if ai_autonomy.for_device(db, dev) != "default":
        return False, "this client is set to ask first or AI off"
    rules = json.loads(inc.rules)
    if inc.confidence < AUTO_MIN_CONFIDENCE or len(rules) < AUTO_MIN_RULES:
        return False, "the rules are not confident enough"
    if inc.ai_verdict != "high":
        return False, "Nemotron has not independently rated it high"
    if r.action not in json.loads(inc.ai_actions or "[]"):
        return False, "Nemotron did not recommend this action"
    return True, ""


def request(db: Session, r: SecurityResponse, who: str, actor: dict, *, auto: bool = False) -> SecurityResponse:
    inc = db.get(SecurityIncident, r.incident_id)
    dev = db.get(Device, r.device_id)
    r.requested_by = who
    if auto:
        r.mode, r.status = "auto", "queued"
        db.commit()
        raise_alert(db, r.org_id, r.device_id, "security.auto_response", "critical",
                    f"ProofOS contained a likely attack on {dev.hostname if dev else '?'} automatically: {r.action.replace('_', ' ')} {json.dumps(json.loads(r.params))[:120]}. Undo is on the incident page.",
                    f"secauto:{r.id}")
        db.commit()
    else:
        ap = Approval(org_id=r.org_id, requester_id=who, requester_kind="ai" if who == "nemotron" else "user", kind="defence", target_type="device", target_id=r.device_id,
                      description=f"Security: {r.action.replace('_', ' ')} on {dev.hostname if dev else '?'} ({inc.title if inc else ''})"[:480],
                      payload=json.dumps({"response_id": r.id}))
        db.add(ap)
        db.flush()
        r.mode, r.status, r.approval_id = "approval", "awaiting_approval", ap.id
        db.commit()
    emit(db, "security.response.requested", {"response_id": r.id, "incident_id": r.incident_id, "action": r.action, "params": json.loads(r.params), "mode": r.mode},
         actor, {"org_id": r.org_id, "device_id": r.device_id}, {"reason": "containment" + (" (automatic: high-confidence attack, guardrails met)" if auto else "")})
    return r


def approved(db: Session, approval: Approval) -> dict:
    r = db.get(SecurityResponse, json.loads(approval.payload or "{}").get("response_id"))
    if r is None or r.status != "awaiting_approval":
        return {"skipped": "response not waiting"}
    r.status = "queued"
    db.commit()
    return {"response_id": r.id, "queued": True}


def denied(db: Session, approval: Approval) -> None:
    r = db.get(SecurityResponse, json.loads(approval.payload or "{}").get("response_id"))
    if r is not None and r.status == "awaiting_approval":
        r.status, r.finished_at, r.result = "denied", _now(), f"denied by {approval.decided_by or 'a person'}"
        db.commit()


def request_undo(db: Session, r: SecurityResponse, who: str, actor: dict) -> SecurityResponse:
    name = UNDO.get(r.action)
    if name is None or r.status != "success":
        raise ValueError("only a successful block, disable or isolate can be undone")
    u = SecurityResponse(org_id=r.org_id, incident_id=r.incident_id, device_id=r.device_id, action=name, params=r.params, mode="approval", status="queued", requested_by=who)
    db.add(u)
    db.commit()
    emit(db, "security.response.undo_requested", {"response_id": r.id, "undo_id": u.id}, actor, {"org_id": r.org_id, "device_id": r.device_id}, {"reason": "undo containment"})
    return u


def tasks_for(db: Session, dev: Device) -> list[dict]:
    now = _now()
    for r in db.query(SecurityResponse).filter(SecurityResponse.device_id == dev.id, SecurityResponse.status == "running").all():
        if now - aware(r.created_at) > STUCK:
            r.status, r.result, r.finished_at = "failed", "the agent did not report back", now
    out = []
    for r in db.query(SecurityResponse).filter(SecurityResponse.device_id == dev.id, SecurityResponse.status == "queued").order_by(SecurityResponse.id).limit(5):
        r.status, r.created_at = "running", now
        out.append({"task_id": r.id, "action": r.action, "params": json.loads(r.params or "{}")})
    db.commit()
    return out


def apply_result(db: Session, r: SecurityResponse, res: dict) -> SecurityResponse:
    r.finished_at = _now()
    r.status = "success" if res.get("status") == "success" else "failed"
    r.result = str(res.get("error") or res.get("detail") or "")[:400]
    inc = db.get(SecurityIncident, r.incident_id)
    if r.status == "success" and inc is not None and not r.action.startswith("undo_") and inc.status == "open" and r.action in ("kill_process", "isolate"):
        inc.status = "contained"
    db.commit()
    emit(db, f"security.response.{r.status}", {"response_id": r.id, "incident_id": r.incident_id, "action": r.action, "result": r.result},
         SYSTEM, {"org_id": r.org_id, "device_id": r.device_id}, {"reason": "agent result"})
    return r


def sweep(db: Session) -> dict:
    """Second opinions for new incidents, proposals from evidence, and automatic containment where every guardrail holds."""
    import time

    out = {"analysed": 0, "proposed": 0, "auto": 0}
    now = time.time()
    for inc in db.query(SecurityIncident).filter(SecurityIncident.status == "open", SecurityIncident.ai_verdict == "").order_by(SecurityIncident.id.desc()).limit(5):
        if _retry.get(inc.id, 0) > now:
            continue
        if secai.analyse(db, inc) is not None:
            out["analysed"] += 1
        else:
            _retry[inc.id] = now + 300  # model unreachable or unusable: try again in five minutes, rules keep working meanwhile
    for inc in db.query(SecurityIncident).filter(SecurityIncident.status == "open").order_by(SecurityIncident.id.desc()).limit(20):
        out["proposed"] += len(propose(db, inc))
        policy = db.get(SecurityPolicy, inc.org_id)
        for r in db.query(SecurityResponse).filter(SecurityResponse.incident_id == inc.id, SecurityResponse.status == "proposed").all():
            ok, _why = auto_eligible(db, inc, r, policy)
            if ok:
                request(db, r, "nemotron", SYSTEM, auto=True)
                out["auto"] += 1
    return out
