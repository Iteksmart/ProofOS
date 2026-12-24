"""Access map: who can reach what, and how.

Three columns: people -> access paths -> what they reach. Edges are either "scope" (what a role allows,
drawn dashed) or "recorded" (an approved grant or an action in the signed record, drawn solid). Every
node carries the records behind it so the screen can list them. Tenant-scoped; admins, managers and
auditors only, because the map itself is sensitive.
"""
from __future__ import annotations

import base64
import datetime as dt
import json
from collections import defaultdict

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.security import get_current_user
from app.models.models import AccessGrant, Connector, Device, Org, ProofRecord, Secret, ServiceNode, User

router = APIRouter()

PATHS = [
    ("role_full", "Full control", "Admins and managers: manage, approve, change"),
    ("role_operate", "Operate", "Engineers: day-to-day work; risky actions need a grant"),
    ("role_read", "Read only", "Auditors and viewers: see, never change"),
    ("grants", "Temporary access", "Approved, time-limited grants to one target"),
    ("vault", "Vault", "Secret reveals, approved and recorded"),
]
ROLE_PATH = {"admin": "role_full", "manager": "role_full", "engineer": "role_operate", "auditor": "role_read", "viewer": "role_read"}
DEVICE_GROUPS = [("workstation", "Workstations"), ("laptop", "Laptops"), ("server", "Servers"), ("vm", "Virtual machines"), ("network", "Network devices")]
SCOPE = {  # what each role path reaches by default
    "role_full": [g for g, _ in DEVICE_GROUPS] + ["services", "secrets", "connectors"],
    "role_operate": [g for g, _ in DEVICE_GROUPS] + ["services"],
    "role_read": [g for g, _ in DEVICE_GROUPS] + ["services"],
}


def _aware(v):
    return v if v is None or v.tzinfo else v.replace(tzinfo=dt.timezone.utc)


def _group(device: Device) -> str:
    t = (device.device_type or "workstation").lower()
    return t if t in {g for g, _ in DEVICE_GROUPS} else "workstation"


@router.get("")
def access_map(days: int = 30, db: Session = Depends(get_db), user=Depends(get_current_user)):
    if user.role not in {"admin", "manager", "auditor"}:
        raise HTTPException(status_code=403, detail="admins, managers and auditors only")
    org = user.org_id
    now = dt.datetime.now(dt.timezone.utc)
    users = db.query(User).filter(User.org_id == org, User.disabled_at.is_(None)).order_by(User.role, User.email).all()
    devices = db.query(Device).filter(Device.org_id == org).all()
    dev_by_id = {d.id: d for d in devices}
    services = db.query(ServiceNode).filter(ServiceNode.org_id == org).all()
    secrets = db.query(Secret).filter(Secret.org_id == org).all()
    connectors = db.query(Connector).filter(Connector.org_id == org).all()
    grants = db.query(AccessGrant).filter(AccessGrant.org_id == org).order_by(AccessGrant.id.desc()).limit(500).all()

    # Resources
    resources = {g: {"id": f"res:{g}", "label": label, "kind": "devices", "records": []} for g, label in DEVICE_GROUPS}
    for d in devices:
        resources[_group(d)]["records"].append({"title": d.hostname, "detail": f"{d.os or 'unknown OS'} · {d.status}", "ref": f"device:{d.id}"})
    resources["services"] = {"id": "res:services", "label": "Services", "kind": "services",
                             "records": [{"title": s.name, "detail": f"on {dev_by_id[s.device_id].hostname}" if s.device_id in dev_by_id else "not tied to an endpoint"} for s in services]}
    resources["secrets"] = {"id": "res:secrets", "label": "Vault secrets", "kind": "secrets",
                            "records": [{"title": s.name, "detail": f"category {s.category}"} for s in secrets]}
    resources["connectors"] = {"id": "res:connectors", "label": "Connected tools", "kind": "connectors",
                               "records": [{"title": c.name, "detail": f"{c.kind} · {c.last_status}"} for c in connectors]}

    # Paths and people
    paths = {pid: {"id": f"path:{pid}", "label": label, "description": desc, "records": []} for pid, label, desc in PATHS}
    people = []
    edges = defaultdict(lambda: {"weight": 0, "kind": "scope"})

    def edge(a, b, kind, n=1):
        e = edges[(a, b)]
        e["weight"] += n
        if kind == "recorded":
            e["kind"] = "recorded"

    for u in users:
        pid = ROLE_PATH.get(u.role, "role_read")
        people.append({"id": f"person:{u.id}", "label": u.email.split("@")[0], "email": u.email, "role": u.role, "records": []})
        paths[pid]["records"].append({"title": u.email, "detail": f"role {u.role}"})
        edge(f"person:{u.id}", f"path:{pid}", "scope")
    for pid, groups in SCOPE.items():
        if paths[pid]["records"]:
            for g in groups:
                if resources[g]["records"]:
                    edge(f"path:{pid}", f"res:{g}", "scope")

    person = {p["id"]: p for p in people}
    for g in grants:
        active = g.status == "approved" and (g.expires_at is None or _aware(g.expires_at) > now)
        target = dev_by_id.get(g.target_id) if g.capability != "vault_reveal" else None
        pid = "vault" if g.capability == "vault_reveal" else "grants"
        res = "secrets" if pid == "vault" else (_group(target) if target else None)
        title = f"{g.capability.replace('_', ' ')} on {target.hostname if target else ('secret #' + str(g.target_id))}"
        rec = {"title": title, "detail": f"{g.status}{' (active)' if active else ''} · {g.reason[:120]}", "when": _aware(g.created_at)}
        paths[pid]["records"].append(rec)
        p = person.get(f"person:{g.requester_id}")
        if p:
            p["records"].append(rec)
            if g.status in ("approved", "expired", "revoked", "used"):
                edge(p["id"], f"path:{pid}", "recorded")
        if res and g.status in ("approved", "expired", "revoked", "used"):
            edge(f"path:{pid}", f"res:{res}", "recorded")

    # What people actually did, from the signed record (last `days` days)
    since = now - dt.timedelta(days=max(1, min(days, 365)))
    acted = defaultdict(int)
    for r in db.query(ProofRecord).filter(ProofRecord.org_id == org, ProofRecord.created_at >= since).order_by(ProofRecord.created_at.desc()).limit(5000).all():
        try:
            body = json.loads(base64.urlsafe_b64decode(r.canonical_bytes))
        except ValueError:
            continue
        who, where = body.get("who") or {}, body.get("where") or {}
        if who.get("actor_type") != "user" or not where.get("device_id"):
            continue
        p, d = person.get(f"person:{who.get('actor_id')}"), dev_by_id.get(where.get("device_id"))
        if not p or not d:
            continue
        acted[(p["id"], _group(d))] += 1
        if len(p["records"]) < 60:
            p["records"].append({"title": f"{r.what} on {d.hostname}", "detail": "signed action", "when": _aware(r.created_at), "ref": f"proof:{r.id}"})
    for (pid_person, g), n in acted.items():
        role_path = f"path:{ROLE_PATH.get(next(u.role for u in users if f'person:{u.id}' == pid_person), 'role_read')}"
        edge(pid_person, role_path, "recorded", n)
        edge(role_path, f"res:{g}", "recorded", n)

    out_resources = [dict(v, count=len(v["records"])) for v in resources.values()]
    org_row = db.get(Org, org)
    return {"organization": {"id": org, "name": getattr(org_row, "name", "") or "Your workspace"}, "window_days": days,
            "people": [dict(p, count=len(p["records"])) for p in people],
            "paths": [dict(v, count=len(v["records"])) for v in paths.values()],
            "resources": out_resources,
            "edges": [{"from": a, "to": b, **v} for (a, b), v in edges.items()],
            "legend": {"scope": "What a role allows (dashed)", "recorded": "An approved grant or a signed action (solid)"}}
