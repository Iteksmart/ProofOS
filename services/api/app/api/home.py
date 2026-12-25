"""The household view: devices grouped by who uses them, in plain English."""
from __future__ import annotations

import datetime as dt
import hashlib
import logging
import secrets

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.security import SlidingWindowLimiter, actor_of, get_current_user
from app.core.proof import emit
from app.core.workspace import bind
from app.models.models import Alert, Device, EstateItem, Org
from app.schemas.schemas import DeviceCreate
from app.services import estate, home, home_safety, lifecycle, plans, vault

router = APIRouter()


class PersonIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    person: str = Field(default="", max_length=80)


class HomeDeviceIn(PersonIn):
    name: str = Field(min_length=1, max_length=255)
    os: str = Field(default="Windows", pattern="^(Windows|macOS|Linux)$")


def _writer(user) -> None:
    if user.role not in {"admin", "manager"}:
        raise HTTPException(status_code=403, detail="only the household admin can change this")


@router.get("/summary")
def summary(utc_offset_minutes: int | None = Query(default=None, ge=-840, le=840), db: Session = Depends(get_db), user=Depends(get_current_user)):
    if utc_offset_minutes is not None and user.role in {"admin", "manager"}:  # follows the clocks changing
        db.get(Org, user.org_id).utc_offset_minutes = utc_offset_minutes
        db.commit()
    out = home.summary(db, user.org_id)
    out["device_limit"] = plans.endpoint_limit(db, user.org_id)
    out["kind"] = db.get(Org, user.org_id).kind
    devices = db.query(Device).filter(Device.org_id == user.org_id).order_by(Device.hostname).all()
    out["forecast"] = lifecycle.forecast(devices, dt.datetime.now(dt.timezone.utc).year)
    out["bedtimes"] = [{"id": d.id, "name": d.hostname, "person": d.person, "start": d.bedtime_start, "end": d.bedtime_end} for d in devices]
    out["help_link_on"] = bool(db.get(Org, user.org_id).help_token_sha256)
    out["ages"] = [{"id": d.id, "name": d.hostname, "purchase_year": d.purchase_year} for d in devices]
    return out


@router.post("/devices", status_code=201)
def add_device(payload: HomeDeviceIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _writer(user)
    from app.api.devices import create_device

    made = create_device(DeviceCreate(org_id=user.org_id, hostname=payload.name.strip(), os=payload.os), db, user)
    device_id = made["id"] if isinstance(made, dict) else made.id
    db.get(Device, device_id).person = payload.person.strip()
    db.commit()
    return {"id": device_id}


@router.put("/devices/{device_id}/person")
def set_person(device_id: int, payload: PersonIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _writer(user)
    device = db.query(Device).filter(Device.id == device_id, Device.org_id == user.org_id).first()
    if not device:
        raise HTTPException(status_code=404, detail="device not found")
    device.person = payload.person.strip()
    db.commit()
    emit(db, "home.device.assigned", {"device_id": device.id}, actor_of(user), {"org_id": user.org_id, "device_id": device.id}, {"reason": "who uses this device"})
    return {"id": device.id, "person": device.person}


class SettingsIn(BaseModel):
    weekly_digest: bool = False
    watch_network: bool = False
    emergency_contact: str = Field(default="", max_length=500)


def _settings(org: Org) -> dict:
    return {"weekly_digest": org.weekly_digest, "watch_network": org.watch_network, "emergency_contact": org.emergency_contact}


@router.get("/settings")
def get_settings_(db: Session = Depends(get_db), user=Depends(get_current_user)):
    _writer(user)
    return _settings(db.get(Org, user.org_id))


@router.put("/settings")
def set_settings(payload: SettingsIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _writer(user)
    org = db.get(Org, user.org_id)
    org.weekly_digest, org.watch_network = payload.weekly_digest, payload.watch_network
    org.emergency_contact = payload.emergency_contact.strip()
    db.commit()
    emit(db, "home.settings.changed", {"weekly_digest": org.weekly_digest, "watch_network": org.watch_network}, actor_of(user), {"org_id": org.id}, {"reason": "household settings"})
    return _settings(org)


class AgeIn(BaseModel):
    purchase_year: int = Field(ge=0, le=2100)


@router.put("/devices/{device_id}/age")
def set_age(device_id: int, payload: AgeIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _writer(user)
    device = db.query(Device).filter(Device.id == device_id, Device.org_id == user.org_id).first()
    if not device:
        raise HTTPException(status_code=404, detail="device not found")
    if payload.purchase_year and not 1990 <= payload.purchase_year <= dt.datetime.now(dt.timezone.utc).year:
        raise HTTPException(status_code=422, detail="enter the year it was bought")
    device.purchase_year = payload.purchase_year
    db.commit()
    return {"id": device.id, "purchase_year": device.purchase_year}


class ItemIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    kind: str = Field(default="other", pattern="^(account|document|subscription|other)$")
    title: str = Field(min_length=1, max_length=200)
    notes: str = Field(default="", max_length=1000)


def _item(i: EstateItem) -> dict:
    return {"id": i.id, "kind": i.kind, "title": i.title, "notes": i.notes}


def _items(db: Session, org_id: int) -> list[EstateItem]:
    return db.query(EstateItem).filter(EstateItem.org_id == org_id).order_by(EstateItem.kind, EstateItem.title).limit(500).all()


@router.get("/items")
def list_items(db: Session = Depends(get_db), user=Depends(get_current_user)):
    _writer(user)
    return [_item(i) for i in _items(db, user.org_id)]


@router.post("/items", status_code=201)
def add_item(payload: ItemIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _writer(user)
    item = EstateItem(org_id=user.org_id, kind=payload.kind, title=payload.title.strip(), notes=payload.notes.strip())
    db.add(item)
    db.commit()
    return _item(item)


@router.delete("/items/{item_id}")
def delete_item(item_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _writer(user)
    item = db.query(EstateItem).filter(EstateItem.id == item_id, EstateItem.org_id == user.org_id).first()
    if not item:
        raise HTTPException(status_code=404, detail="item not found")
    db.delete(item)
    db.commit()
    return {"removed": True}


@router.get("/inventory.pdf")
def inventory_pdf(db: Session = Depends(get_db), user=Depends(get_current_user)):
    _writer(user)
    org = db.get(Org, user.org_id)
    content = estate.pdf(db, user.org_id, _items(db, user.org_id), org.emergency_contact or "Not recorded")
    emit(db, "home.inventory.exported", {}, actor_of(user), {"org_id": org.id}, {"reason": "household inventory PDF"})
    return Response(content=content, media_type="application/pdf",
                    headers={"Content-Disposition": 'attachment; filename="household-inventory.pdf"', "Cache-Control": "no-store"})


class BedtimeIn(BaseModel):
    start: int = Field(ge=-1, le=23)  # -1 switches it off
    end: int = Field(ge=-1, le=23)
    utc_offset_minutes: int = Field(ge=-840, le=840)


def _own_device(db: Session, user, device_id: int) -> Device:
    device = db.query(Device).filter(Device.id == device_id, Device.org_id == user.org_id).first()
    if not device:
        raise HTTPException(status_code=404, detail="device not found")
    return device


@router.put("/devices/{device_id}/bedtime")
def set_bedtime(device_id: int, payload: BedtimeIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _writer(user)
    device = _own_device(db, user, device_id)
    if (payload.start < 0) != (payload.end < 0) or (payload.start >= 0 and payload.start == payload.end):
        raise HTTPException(status_code=422, detail="choose a start and a different end time, or switch both off")
    device.bedtime_start, device.bedtime_end = payload.start, payload.end
    db.get(Org, user.org_id).utc_offset_minutes = payload.utc_offset_minutes
    db.commit()
    emit(db, "home.bedtime.set", {"device_id": device.id, "start": payload.start, "end": payload.end}, actor_of(user),
         {"org_id": user.org_id, "device_id": device.id}, {"reason": "parent mode"})
    return {"id": device.id, "start": device.bedtime_start, "end": device.bedtime_end}


@router.post("/devices/{device_id}/bedtime/snooze")
def snooze_bedtime(device_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _writer(user)
    device = _own_device(db, user, device_id)
    device.bedtime_snooze_until = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1)
    db.commit()
    emit(db, "home.bedtime.extra_hour", {"device_id": device.id}, actor_of(user), {"org_id": user.org_id, "device_id": device.id}, {"reason": "one more hour"})
    return {"until": device.bedtime_snooze_until}


@router.post("/help-link")
def make_help_link(db: Session = Depends(get_db), user=Depends(get_current_user)):
    """A private page for a family member with one button. Making a new link ends the old one."""
    _writer(user)
    token = secrets.token_urlsafe(32)
    org = db.get(Org, user.org_id)
    org.help_token_sha256 = hashlib.sha256(token.encode()).hexdigest()
    org.help_token_enc = vault.encrypt(token)
    db.commit()
    emit(db, "home.help_link.created", {}, actor_of(user), {"org_id": user.org_id}, {"reason": "help button"})
    return {"path": f"/help#{token}"}  # the fragment is never sent in the address


@router.get("/help-link")
def read_help_link(response: Response, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """The current link again, for the household admin. Links made before this was kept cannot be read back."""
    _writer(user)
    org = db.get(Org, user.org_id)
    response.headers["Cache-Control"] = "no-store"
    if not org.help_token_enc:
        raise HTTPException(status_code=404, detail="make a new help link; the old one cannot be shown again")
    try:
        return {"path": f"/help#{vault.decrypt(org.help_token_enc)}"}
    except Exception as exc:  # noqa: BLE001 - e.g. the encryption key changed
        raise HTTPException(status_code=404, detail="make a new help link; the old one cannot be shown again") from exc


class HelpIn(BaseModel):
    token: str = Field(min_length=20, max_length=200)
    name: str = Field(default="", max_length=80)
    message: str = Field(default="", max_length=500)


@router.post("/help", status_code=202)
def ask_for_help(payload: HelpIn, db: Session = Depends(get_db)):
    """No sign-in: the secret link is the key, and all it can do is raise a call for help."""
    org = db.query(Org).filter(Org.help_token_sha256 == hashlib.sha256(payload.token.encode()).hexdigest()).first()
    if not org:
        raise HTTPException(status_code=401, detail="this help link no longer works")
    bind(db, org.id)
    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=1)
    if db.query(Alert.id).filter(Alert.org_id == org.id, Alert.kind == "home.help", Alert.created_at >= since).count() >= 5:
        raise HTTPException(status_code=429, detail="help was already asked for; please phone them")
    who = payload.name.strip() or "Someone in your family"
    text = f"{who} is asking for help. {payload.message.strip()}".strip()
    db.add(Alert(org_id=org.id, kind="home.help", severity="critical", message=text))  # critical: pushed to phones
    db.commit()
    try:
        from app.core.config import get_settings
        from app.models.models import User
        from app.services.billing_jobs import _send

        if get_settings().smtp_host:
            for (email,) in db.query(User.email).filter(User.org_id == org.id, User.disabled_at.is_(None), User.role == "admin").all():
                _send(email, f"{who} is asking for help", text)
    except Exception as exc:  # noqa: BLE001 - the alert is already raised
        logging.getLogger("proofos.home").warning("help email failed: %s", type(exc).__name__)
    return {"sent": True}


# ------------------------------------------------------------------------------- Home Safety Check
scam_limiter = SlidingWindowLimiter(max_calls=20, window_seconds=3600.0)


@router.get("/safety")
def safety(db: Session = Depends(get_db), user=Depends(get_current_user)):
    return home_safety.check(db, user.org_id)


class ScamIn(BaseModel):
    text: str = Field(min_length=5, max_length=8000)


@router.post("/scam-check")
def scam_check(payload: ScamIn, user=Depends(get_current_user)):
    """A second opinion on a pasted text or email. The message is not stored or written to the proof record."""
    if not scam_limiter.allow(f"org:{user.org_id}"):
        raise HTTPException(status_code=429, detail="that's a lot of messages in one hour; try again a bit later")
    return home_safety.scam_check(payload.text, user.org_id)
