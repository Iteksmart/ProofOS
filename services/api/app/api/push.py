from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.security import get_current_user
from app.core.workspace import whole_platform
from app.models.models import PushDevice
from app.schemas.schemas import PushDeviceOut, PushRegister
from app.services import fcm

router = APIRouter()


def _scope(user, org_id: int) -> None:
    if user.org_id != org_id:
        raise HTTPException(status_code=403, detail="org scope mismatch")


@router.post("/register", response_model=PushDeviceOut, status_code=201)
def register(payload: PushRegister, db: Session = Depends(get_db), user=Depends(get_current_user)):
    if payload.user_id != user.id and user.role not in {"admin", "manager"}:
        raise HTTPException(status_code=403, detail="cannot register a token for another user")
    _scope(user, payload.org_id)
    existing = db.query(PushDevice).filter(PushDevice.org_id == user.org_id, PushDevice.fcm_token == payload.fcm_token).first()
    if existing:
        return existing
    pd = PushDevice(org_id=payload.org_id, user_id=payload.user_id, fcm_token=payload.fcm_token, platform=payload.platform)
    db.add(pd)
    db.commit()
    db.refresh(pd)
    return pd


@router.get("", response_model=list[PushDeviceOut])
def list_devices(org_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _scope(user, org_id)
    return db.query(PushDevice).filter(PushDevice.org_id == org_id).all()


@router.post("/test")
def test_push(org_id: int, title: str = "ProofOS", body: str = "Test push notification", db: Session = Depends(get_db), user=Depends(get_current_user)):
    _scope(user, org_id)
    if not fcm.configured():
        raise HTTPException(status_code=400, detail="FCM not configured — set FCM_PROJECT_ID and FCM_SERVICE_ACCOUNT_JSON")
    tokens = db.query(PushDevice).filter(PushDevice.org_id == org_id).all()
    results = [fcm.send_push(t.fcm_token, title, body) for t in tokens]
    return {"sent": len(tokens), "results": results}


# ------------------------------------------------------------------ Web Push (phone app)
from pydantic import BaseModel as _BaseModel, Field as _Field  # noqa: E402

from app.models.models import WebPushSubscription  # noqa: E402
from app.services import webpush  # noqa: E402


@router.get("/web/key")
def web_push_key(db: Session = Depends(get_db), user=Depends(get_current_user)):
    """The public key a phone needs to subscribe to ProofOS notifications."""
    _, pub = webpush.keys(db)
    return {"public_key": pub}


class WebSubscribeIn(_BaseModel):
    endpoint: str = _Field(min_length=20, max_length=1000)
    p256dh: str = _Field(min_length=40, max_length=200)
    auth: str = _Field(min_length=10, max_length=100)
    label: str = _Field(default="", max_length=120)


@router.post("/web/subscribe", status_code=201)
def web_subscribe(payload: WebSubscribeIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    if not webpush.allowed_endpoint(payload.endpoint):
        raise HTTPException(status_code=422, detail="not a known browser push service")
    with whole_platform(db):  # this browser may have been signed in to another workspace before; it stops hearing from that one
        db.query(WebPushSubscription).filter(WebPushSubscription.endpoint == payload.endpoint, WebPushSubscription.org_id != user.org_id).delete()
    sub = db.query(WebPushSubscription).filter(WebPushSubscription.org_id == user.org_id, WebPushSubscription.endpoint == payload.endpoint).first()
    if sub is None:
        sub = WebPushSubscription(endpoint=payload.endpoint)
        db.add(sub)
    sub.org_id, sub.user_id, sub.p256dh, sub.auth, sub.label = user.org_id, user.id, payload.p256dh, payload.auth, payload.label
    db.commit()
    return {"subscribed": True, "id": sub.id}


class WebUnsubscribeIn(_BaseModel):
    endpoint: str = _Field(min_length=20, max_length=1000)


@router.post("/web/unsubscribe")
def web_unsubscribe(payload: WebUnsubscribeIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    n = db.query(WebPushSubscription).filter(WebPushSubscription.endpoint == payload.endpoint, WebPushSubscription.user_id == user.id).delete()
    db.commit()
    return {"removed": n}


@router.post("/web/test")
def web_push_test(db: Session = Depends(get_db), user=Depends(get_current_user)):
    subs = db.query(WebPushSubscription).filter(WebPushSubscription.user_id == user.id).all()
    if not subs:
        raise HTTPException(status_code=409, detail="turn on notifications on this phone first")
    ok = sum(webpush.send(db, s, {"title": "ProofOS", "body": "Notifications are working on this device.", "tag": "test", "url": "/app"}) for s in subs)
    return {"sent": ok, "devices": len(subs)}
