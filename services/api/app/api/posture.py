"""Endpoint security posture and conditional access for secure workspaces."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.security import get_current_user
from app.models.models import Device, DevicePosture, SecureEnclave
from app.services import posture

router = APIRouter()


@router.get("")
def fleet_posture(db: Session = Depends(get_db), user=Depends(get_current_user)):
    devices = db.query(Device).filter(Device.org_id == user.org_id).order_by(Device.hostname).all()
    rows = {r.device_id: r for r in db.query(DevicePosture).filter(DevicePosture.org_id == user.org_id).all()}
    items = [posture.out(rows.get(d.id), d) for d in devices]
    evaluated = [i for i in items if i["evaluated"]]
    failing: dict[str, int] = {}
    for i in evaluated:
        for c in i["checks"]:
            if c["status"] == "fail":
                failing[c["label"]] = failing.get(c["label"], 0) + 1
    return {"summary": {"devices": len(items), "evaluated": len(evaluated),
                        "compliant": sum(1 for i in evaluated if i["compliant"]),
                        "non_compliant": sum(1 for i in evaluated if not i["compliant"]),
                        "average_score": round(sum(i["score"] for i in evaluated) / len(evaluated)) if evaluated else None,
                        "top_failures": sorted(failing.items(), key=lambda x: -x[1])[:6]},
            "devices": items}


@router.get("/{device_id}")
def device_posture(device_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    d = db.query(Device).filter(Device.id == device_id, Device.org_id == user.org_id).first()
    if not d:
        raise HTTPException(status_code=404, detail="device not found")
    return posture.out(db.query(DevicePosture).filter(DevicePosture.device_id == d.id).first(), d)


@router.post("/evaluate")
def evaluate_all(db: Session = Depends(get_db), user=Depends(get_current_user)):
    if user.role not in {"admin", "manager"}:
        raise HTTPException(status_code=403, detail="admin/manager only")
    devices = db.query(Device).filter(Device.org_id == user.org_id).all()
    rows = [posture.evaluate(db, d) for d in devices]
    return {"evaluated": len(rows), "compliant": sum(1 for r in rows if r.compliant)}


@router.get("/enclaves/{enclave_id}/access")
def enclave_access(enclave_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Conditional access decision for a secure workspace, with the reasons behind it."""
    e = db.query(SecureEnclave).filter(SecureEnclave.id == enclave_id, SecureEnclave.org_id == user.org_id).first()
    if not e:
        raise HTTPException(status_code=404, detail="enclave not found")
    row = db.query(DevicePosture).filter(DevicePosture.device_id == e.device_id).first()
    d = db.get(Device, e.device_id)
    p = posture.out(row, d)
    reasons = [c["label"] for c in p["checks"] if c["required"] and c["status"] == "fail"]
    if not p["evaluated"]:
        reasons = ["device posture has not been evaluated yet"]
    allow = e.status == "active" and p["evaluated"] and bool(p["compliant"])
    if e.status != "active":
        reasons = [f"workspace is {e.status}"] + reasons
    return {"enclave_id": e.id, "device_id": e.device_id, "allow": allow, "reasons": reasons, "posture_score": p["score"]}
