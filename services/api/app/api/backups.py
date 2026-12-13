"""Backups: repositories, policies, assignments, runs, restore tests and restores."""
from __future__ import annotations

import json
import re

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.proof import emit
from app.core.security import actor_of, get_current_user
from app.models.models import BackupAssignment, BackupPolicy, BackupRepository, BackupRun, Device
from app.services import backups as bk

router = APIRouter()
PATH = re.compile(r"^([A-Za-z]:\\|/|\\\\)[^\r\n\"`$|<>]{0,500}$")


def _writer(user):
    if user.role not in {"admin", "manager"}:
        raise HTTPException(status_code=403, detail="admin/manager only")


def _own(db: Session, user, model, oid: int):
    row = db.query(model).filter(model.id == oid, model.org_id == user.org_id).first()
    if row is None:
        raise HTTPException(status_code=404, detail="not found")
    return row


@router.get("")
def overview(db: Session = Depends(get_db), user=Depends(get_current_user)):
    return bk.overview(db, user.org_id)


class RepositoryIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    kind: str = Field(pattern="^(s3|b2|azure|local)$")
    settings: dict = Field(default_factory=dict)
    keys: dict = Field(default_factory=dict)
    password: str = Field(default="", max_length=200)


@router.post("/repositories", status_code=201)
def add_repository(payload: RepositoryIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Create a repository. The encryption password is returned ONCE: keep a copy; without it backups cannot be read."""
    _writer(user)
    try:
        repo, pw = bk.make_repository(user.org_id, payload.name, payload.kind, payload.settings, payload.keys, payload.password or None)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    db.add(repo)
    db.commit()
    emit(db, "backup.repository.created", {"repository_id": repo.id, "kind": repo.kind, "name": repo.name}, actor_of(user),
         {"org_id": user.org_id}, {"reason": "backup storage"})
    return {"id": repo.id, "name": repo.name, "kind": repo.kind, "password": pw,
            "note": "Store this encryption password somewhere safe (a password manager). Anyone restoring without ProofOS needs it."}


@router.post("/repositories/{repo_id}/reveal-password")
def reveal_password(repo_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="admins only")
    repo = _own(db, user, BackupRepository, repo_id)
    emit(db, "backup.repository.password_revealed", {"repository_id": repo.id}, actor_of(user), {"org_id": user.org_id}, {"reason": "reveal"})
    return {"password": bk.repository_password(repo)}


@router.delete("/repositories/{repo_id}", status_code=204)
def delete_repository(repo_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _writer(user)
    repo = _own(db, user, BackupRepository, repo_id)
    if db.query(BackupPolicy.id).filter(BackupPolicy.repository_id == repo.id).first():
        raise HTTPException(status_code=409, detail="remove the policies that use this repository first")
    db.delete(repo)
    db.commit()
    emit(db, "backup.repository.removed", {"repository_id": repo_id}, actor_of(user), {"org_id": user.org_id},
         {"reason": "removed from ProofOS; the stored backups themselves are not deleted"})


class PolicyIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    repository_id: int
    paths: list[str] = Field(min_length=1, max_length=50)
    excludes: list[str] = Field(default_factory=list, max_length=100)
    interval_hours: int = Field(default=24, ge=1, le=168)
    keep_daily: int = Field(default=7, ge=0, le=365)
    keep_weekly: int = Field(default=4, ge=0, le=520)
    keep_monthly: int = Field(default=6, ge=0, le=240)
    restore_test_days: int = Field(default=7, ge=0, le=90)
    device_ids: list[int] = Field(default_factory=list, max_length=1000)


def _check_paths(paths: list[str], excludes: list[str]) -> None:
    for p in paths:
        if not PATH.fullmatch(p.strip()):
            raise HTTPException(status_code=422, detail=f"{p!r} is not an absolute folder path (C:\\Data, /srv/data or \\\\server\\share)")
    for e in excludes:
        if len(e) > 300 or any(ch in e for ch in "\r\n\"`$|<>"):
            raise HTTPException(status_code=422, detail=f"{e!r} is not a valid exclude pattern")


def _assign(db: Session, user, p: BackupPolicy, device_ids: list[int]) -> int:
    added = 0
    for did in device_ids:
        dev = db.query(Device).filter(Device.id == did, Device.org_id == user.org_id).first()
        if dev is None or not dev.agent_version or dev.device_type == "network":
            raise HTTPException(status_code=422, detail=f"endpoint {did} does not run the ProofOS agent")
        if not db.query(BackupAssignment.id).filter(BackupAssignment.policy_id == p.id, BackupAssignment.device_id == did).first():
            db.add(BackupAssignment(org_id=user.org_id, policy_id=p.id, device_id=did))
            added += 1
    return added


@router.post("/policies", status_code=201)
def add_policy(payload: PolicyIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _writer(user)
    _own(db, user, BackupRepository, payload.repository_id)
    _check_paths(payload.paths, payload.excludes)
    p = BackupPolicy(org_id=user.org_id, repository_id=payload.repository_id, name=payload.name.strip(),
                     paths=json.dumps([x.strip() for x in payload.paths]), excludes=json.dumps(payload.excludes),
                     interval_hours=payload.interval_hours, keep_daily=payload.keep_daily, keep_weekly=payload.keep_weekly,
                     keep_monthly=payload.keep_monthly, restore_test_days=payload.restore_test_days)
    db.add(p)
    db.flush()
    added = _assign(db, user, p, payload.device_ids)
    db.commit()
    emit(db, "backup.policy.created", {"policy_id": p.id, "paths": json.loads(p.paths), "endpoints": added}, actor_of(user),
         {"org_id": user.org_id}, {"reason": "backup policy"})
    return {"id": p.id, "endpoints": added}


class PolicyUpdate(BaseModel):
    enabled: bool | None = None
    paths: list[str] | None = Field(default=None, max_length=50)
    excludes: list[str] | None = Field(default=None, max_length=100)
    interval_hours: int | None = Field(default=None, ge=1, le=168)
    restore_test_days: int | None = Field(default=None, ge=0, le=90)
    add_device_ids: list[int] = Field(default_factory=list)
    remove_device_ids: list[int] = Field(default_factory=list)


@router.put("/policies/{policy_id}")
def update_policy(policy_id: int, payload: PolicyUpdate, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _writer(user)
    p = _own(db, user, BackupPolicy, policy_id)
    if payload.paths is not None or payload.excludes is not None:
        _check_paths(payload.paths or json.loads(p.paths), payload.excludes or [])
    if payload.paths is not None:
        p.paths = json.dumps([x.strip() for x in payload.paths])
    if payload.excludes is not None:
        p.excludes = json.dumps(payload.excludes)
    for f in ("enabled", "interval_hours", "restore_test_days"):
        if getattr(payload, f) is not None:
            setattr(p, f, getattr(payload, f))
    _assign(db, user, p, payload.add_device_ids)
    for did in payload.remove_device_ids:
        a = db.query(BackupAssignment).filter(BackupAssignment.policy_id == p.id, BackupAssignment.device_id == did).first()
        if a and not db.query(BackupRun.id).filter(BackupRun.assignment_id == a.id).first():
            db.delete(a)
    db.commit()
    emit(db, "backup.policy.updated", {"policy_id": p.id}, actor_of(user), {"org_id": user.org_id}, {"reason": "backup policy changed"})
    return {"id": p.id}


@router.post("/assignments/{assignment_id}/run-now")
def run_now(assignment_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    a = _own(db, user, BackupAssignment, assignment_id)
    a.next_due_at = None
    db.commit()
    return {"queued": True, "note": "The endpoint starts it within about a minute."}


@router.post("/assignments/{assignment_id}/restore-test-now")
def restore_test_now(assignment_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    a = _own(db, user, BackupAssignment, assignment_id)
    if a.last_success_at is None:
        raise HTTPException(status_code=409, detail="there is no successful backup to test yet")
    a.next_restore_test_at = None
    db.commit()
    return {"queued": True}


class RestoreIn(BaseModel):
    snapshot_id: str = Field(default="", pattern="^[0-9a-f]{0,64}$")
    include: list[str] = Field(default_factory=list, max_length=50)


@router.post("/assignments/{assignment_id}/restore", status_code=202)
def restore(assignment_id: int, payload: RestoreIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Restore into a NEW folder on the endpoint (C:\\ProofOS-Restores or /var/lib/proofos-restores); never over the originals."""
    _writer(user)
    a = _own(db, user, BackupAssignment, assignment_id)
    for p in payload.include:
        if len(p) > 500 or any(ch in p for ch in "\r\n\"`$|<>"):
            raise HTTPException(status_code=422, detail=f"{p!r} is not a valid path")
    run = BackupRun(org_id=user.org_id, assignment_id=a.id, device_id=a.device_id, kind="restore", status="queued",
                    requested_by=user.email, snapshot_id=payload.snapshot_id, include=json.dumps(payload.include))
    db.add(run)
    db.commit()
    emit(db, "backup.restore.requested", {"run_id": run.id, "snapshot_id": payload.snapshot_id or "latest", "include": payload.include},
         actor_of(user), {"org_id": user.org_id, "device_id": a.device_id}, {"reason": "restore to a new folder"})
    return {"run_id": run.id}


@router.get("/runs/{run_id}")
def run_detail(run_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    r = _own(db, user, BackupRun, run_id)
    return {"id": r.id, "kind": r.kind, "status": r.status, "snapshot_id": r.snapshot_id, "stats": json.loads(r.stats or "{}"), "error": r.error,
            "created_at": bk.aware(r.created_at), "finished_at": bk.aware(r.finished_at),
            "duration_seconds": bk.run_duration_seconds(r)}
