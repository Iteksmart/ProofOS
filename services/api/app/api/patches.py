from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.proof import emit
from app.core.security import actor_of, get_current_user
from app.models.models import Device, Patch, Script, ScriptRun
from app.schemas.schemas import PatchCreate, PatchOut
from app.services.execution import queue_command
from app.services import kill_switch, patching

router = APIRouter()

SCAN_CMD = {
    "windows": patching.encoded_powershell(patching.WINDOWS_UPDATE_SCAN),
    "linux": r"""set -e
if command -v apt-get >/dev/null 2>&1; then
  echo 'Refreshing APT package indexes using the endpoint APT configuration.'
  refresh_exit=0
  # Reserve time to list available updates if a repository stalls. The agent
  # runs the scan in a process group, which must remain intact for cancellation.
  timeout --foreground --kill-after=30s 45m apt-get update -qq -o APT::Update::Error-Mode=any || refresh_exit=$?
  echo 'Listing available updates from local APT indexes.'
  LC_ALL=C apt list --upgradable
  if [ "$refresh_exit" -ne 0 ]; then
    echo 'PROOFOS_PATCH_SCAN_PARTIAL'
    printf 'Repository refresh incomplete (exit %s). Listed updates are candidates; compliance is unverified.\n' "$refresh_exit"
    exit 0
  fi
elif command -v dnf >/dev/null 2>&1; then
  code=0; LC_ALL=C dnf check-update --refresh || code=$?
  [ "$code" -eq 0 ] || [ "$code" -eq 100 ]
elif command -v yum >/dev/null 2>&1; then
  code=0; LC_ALL=C yum check-update || code=$?
  [ "$code" -eq 0 ] || [ "$code" -eq 100 ]
else
  echo 'No supported patch provider (apt, dnf or yum)' >&2; exit 2
fi
echo PROOFOS_PATCH_SCAN_COMPLETE
""",
    "macos": patching.MAC_SCAN,
}

def _scope(user, org_id: int) -> None:
    if user.org_id != org_id:
        raise HTTPException(status_code=403, detail="org scope mismatch")


def _require_admin(user) -> None:
    if user.role not in {"admin", "manager"}:
        raise HTTPException(status_code=403, detail="admin/manager only")


@router.get("", response_model=list[PatchOut])
def list_patches(org_id: int, status: str | None = None, category: str | None = None, device_id: int | None = None, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _scope(user, org_id)
    q = db.query(Patch).filter(Patch.org_id == org_id)
    if status:
        q = q.filter(Patch.status == status)
    if category:
        q = q.filter(Patch.category == category)
    if device_id:
        q = q.filter(Patch.device_id == device_id)
    return q.order_by(Patch.severity.desc(), Patch.name.asc()).all()


@router.post("", response_model=PatchOut, status_code=201)
def register_patch(payload: PatchCreate, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _scope(user, payload.org_id)
    dev = db.query(Device).filter(Device.id == payload.device_id, Device.org_id == payload.org_id).first()
    if not dev:
        raise HTTPException(status_code=404, detail="device not found")
    p = Patch(org_id=payload.org_id, device_id=payload.device_id, name=payload.name, category=payload.category, current_version=payload.current_version, available_version=payload.available_version, severity=payload.severity)
    db.add(p)
    db.commit()
    db.refresh(p)
    emit(db, "patch.registered", {"id": p.id, "name": p.name, "severity": p.severity}, actor_of(user), {"org_id": payload.org_id, "device_id": payload.device_id}, {"reason": "patch inventory"})
    return p


@router.post("/{pid}/deploy")
def deploy_patch(pid: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Queue an OS-specific update; installation is confirmed only by the agent result."""
    p = db.query(Patch).filter(Patch.id == pid).first()
    if not p:
        raise HTTPException(status_code=404, detail="patch not found")
    _scope(user, p.org_id)
    _require_admin(user)
    kill_switch.require_disengaged(db)
    dev = db.query(Device).filter(Device.id == p.device_id).first()
    if p.status == "deploying":
        raise HTTPException(status_code=409, detail="patch deployment is already in progress")
    if p.approval == "rejected":
        raise HTTPException(status_code=409, detail="this patch was rejected; reset its approval before deploying")
    try:
        cmd = patching.deploy_command(dev, "never", [p])
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="this patch has no exact package id or KB number to install; rescan the endpoint") from exc
    # Keep the patch-to-run relationship explicit in the script name.  The agent
    # completion handler uses it to mark the patch installed or failed; queued
    # work must never be presented as an installed patch.
    script = Script(org_id=p.org_id, name=f"patch-deploy:{p.id}", body=cmd, version="1.0.0")
    db.add(script)
    db.flush()
    run = ScriptRun(org_id=p.org_id, device_id=p.device_id, script_id=script.id, status="pending")
    db.add(run)
    p.status = "deploying"
    db.commit()
    db.refresh(p)
    emit(db, "patch.deployment.queued", {"patch_id": p.id, "name": p.name, "run_id": run.id}, actor_of(user), {"org_id": p.org_id, "device_id": p.device_id}, {"reason": "patch deployment"})
    return {"patch_id": p.id, "status": p.status, "run_id": run.id, "command": cmd}


@router.post("/scan")
def scan_device(device_id: int, org_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Queue the OS patch enumeration command (output appears in Scripts → run history)."""
    _scope(user, org_id)
    _require_admin(user)
    dev = db.query(Device).filter(Device.id == device_id, Device.org_id == org_id).first()
    if not dev:
        raise HTTPException(status_code=404, detail="device not found")
    return queue_patch_scan(db, dev, actor_of(user))


def queue_patch_scan(db: Session, dev: Device, actor: dict) -> dict:
    """Queue and audit a scan for an endpoint already authorized by the caller."""
    os_key = "windows" if (dev.os or "").lower().startswith("win") else "macos" if patching.is_mac(dev) else "linux"
    kill_switch.require_disengaged(db)
    # The script name marks the run so the agent's result is parsed into patch records.
    script = Script(org_id=dev.org_id, name="patch-scan", body=SCAN_CMD[os_key], version="1.0.0")
    db.add(script)
    db.flush()
    run = ScriptRun(org_id=dev.org_id, device_id=dev.id, script_id=script.id, status="pending")
    db.add(run)
    db.flush()
    emit(db, "patch.scan", {"device_id": dev.id, "run_id": run.id}, actor, {"org_id": dev.org_id, "device_id": dev.id}, {"reason": "patch scan"})
    return {"device_id": dev.id, "run_id": run.id, "command": script.body}
