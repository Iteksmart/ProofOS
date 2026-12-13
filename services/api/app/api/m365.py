"""Microsoft 365 backup: connect a customer's tenant, check it, and back up its OneDrive files via a collector."""
from __future__ import annotations

import datetime as dt
import json

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.proof import emit
from app.core.security import actor_of, get_current_user
from app.models.models import BackupAssignment, BackupPolicy, BackupRepository, BackupRun, Device, M365Connection
from app.services import m365, vault

router = APIRouter()
LABEL = "Microsoft 365 (OneDrive files)"


def _admin(user):
    if user.role not in {"admin", "manager"}:
        raise HTTPException(status_code=403, detail="admin/manager only")


class ConnectIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    tenant_id: str = Field(max_length=120)
    client_id: str = Field(max_length=80)
    client_secret: str = Field(min_length=8, max_length=400)
    repository_id: int
    device_id: int  # the collector: an endpoint with the ProofOS agent that has disk space and a good connection
    interval_hours: int = Field(24, ge=1, le=168)
    include_mail: bool = False
    include_sharepoint: bool = False


class OptionsIn(BaseModel):
    include_mail: bool | None = None
    include_sharepoint: bool | None = None


def _out(c: M365Connection, db: Session) -> dict:
    last = None
    if c.policy_id:
        r = db.query(BackupRun).join(BackupAssignment, BackupAssignment.id == BackupRun.assignment_id).filter(
            BackupAssignment.policy_id == c.policy_id, BackupRun.kind == "backup").order_by(BackupRun.id.desc()).first()
        if r:
            last = {"status": r.status, "finished_at": r.finished_at, "stats": json.loads(r.stats or "{}") if getattr(r, "stats", None) else {}}
    return {"id": c.id, "name": c.name, "tenant_id": c.tenant_id, "client_id": c.client_id, "policy_id": c.policy_id,
            "include_mail": c.include_mail, "include_sharepoint": c.include_sharepoint, "users_found": c.users_found, "last_check": c.last_check, "last_checked_at": c.last_checked_at, "last_backup": last}


@router.get("")
def list_connections(db: Session = Depends(get_db), user=Depends(get_current_user)):
    rows = db.query(M365Connection).filter(M365Connection.org_id == user.org_id).order_by(M365Connection.id).all()
    return {"connections": [_out(c, db) for c in rows],
            "setup": ["In Microsoft Entra admin center: App registrations, New registration (single tenant).",
                      "API permissions, Microsoft Graph, Application permissions: User.Read.All and Files.Read.All, plus Mail.Read for mailboxes and Sites.Read.All for SharePoint if you want them (all read only). Grant admin consent.",
                      "Certificates & secrets: create a client secret and paste it here once; it is stored encrypted.",
                      "Choose a collector endpoint with enough disk space (OneDrive files are staged there before the encrypted copy goes to your repository)."]}


@router.post("", status_code=201)
def connect(payload: ConnectIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _admin(user)
    if not m365.TENANT.match(payload.tenant_id.strip()):
        raise HTTPException(status_code=422, detail="the tenant must be a directory ID (GUID) or a domain such as contoso.onmicrosoft.com")
    if not m365.GUID.match(payload.client_id.strip()):
        raise HTTPException(status_code=422, detail="the application (client) ID must be a GUID")
    repo = db.query(BackupRepository).filter(BackupRepository.id == payload.repository_id, BackupRepository.org_id == user.org_id).first()
    dev = db.query(Device).filter(Device.id == payload.device_id, Device.org_id == user.org_id).first()
    if repo is None:
        raise HTTPException(status_code=404, detail="backup repository not found")
    if dev is None or not dev.agent_version or dev.device_type == "network":
        raise HTTPException(status_code=422, detail="the collector must be an endpoint that runs the ProofOS agent")
    try:
        found = m365.verify(payload.tenant_id.strip(), payload.client_id.strip(), payload.client_secret)
    except m365.M365Problem as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    pol = BackupPolicy(org_id=user.org_id, repository_id=repo.id, name=f"{LABEL}: {payload.name.strip()}"[:120], paths=json.dumps([LABEL]),
                       excludes="[]", interval_hours=payload.interval_hours)
    db.add(pol)
    db.flush()
    db.add(BackupAssignment(org_id=user.org_id, policy_id=pol.id, device_id=dev.id))
    conn = M365Connection(org_id=user.org_id, name=payload.name.strip(), tenant_id=payload.tenant_id.strip(), client_id=payload.client_id.strip(),
                          secret_enc=vault.encrypt(json.dumps({"secret": payload.client_secret})), policy_id=pol.id, users_found=found, include_mail=payload.include_mail, include_sharepoint=payload.include_sharepoint,
                          last_check="Sign-in worked", last_checked_at=dt.datetime.now(dt.timezone.utc))
    db.add(conn)
    db.commit()
    emit(db, "m365.connected", {"connection_id": conn.id, "tenant": conn.tenant_id, "collector_device_id": dev.id, "users": found, "mail": conn.include_mail},
         actor_of(user), {"org_id": user.org_id}, {"reason": "Microsoft 365 backup connected"})
    return _out(conn, db)


@router.post("/{cid}/check")
def check(cid: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _admin(user)
    c = db.query(M365Connection).filter(M365Connection.id == cid, M365Connection.org_id == user.org_id).first()
    if c is None:
        raise HTTPException(status_code=404, detail="not found")
    try:
        c.users_found = m365.verify(c.tenant_id, c.client_id, json.loads(vault.decrypt(c.secret_enc))["secret"])
        c.last_check = "Sign-in worked"
    except m365.M365Problem as exc:
        c.last_check = str(exc)[:300]
    c.last_checked_at = dt.datetime.now(dt.timezone.utc)
    db.commit()
    return _out(c, db)


@router.patch("/{cid}")
def options(cid: int, payload: OptionsIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _admin(user)
    c = db.query(M365Connection).filter(M365Connection.id == cid, M365Connection.org_id == user.org_id).first()
    if c is None:
        raise HTTPException(status_code=404, detail="not found")
    for field in ("include_mail", "include_sharepoint"):
        if getattr(payload, field) is not None:
            setattr(c, field, getattr(payload, field))
    db.commit()
    emit(db, "m365.options.changed", {"connection_id": c.id, "mail": c.include_mail, "sharepoint": c.include_sharepoint}, actor_of(user), {"org_id": user.org_id}, {"reason": "Microsoft 365 mail backup setting"})
    return _out(c, db)


@router.delete("/{cid}")
def disconnect(cid: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Stops future backups and forgets the stored secret. Existing backups stay in the repository."""
    _admin(user)
    c = db.query(M365Connection).filter(M365Connection.id == cid, M365Connection.org_id == user.org_id).first()
    if c is None:
        raise HTTPException(status_code=404, detail="not found")
    pol = db.get(BackupPolicy, c.policy_id) if c.policy_id else None
    if pol is not None:
        pol.enabled = False
    name, tenant = c.name, c.tenant_id
    db.delete(c)
    db.commit()
    emit(db, "m365.disconnected", {"name": name, "tenant": tenant}, actor_of(user), {"org_id": user.org_id}, {"reason": "Microsoft 365 backup disconnected"})
    return {"disconnected": True, "note": "Existing backups remain in your repository. Remove the app registration in Microsoft Entra to revoke access fully."}
