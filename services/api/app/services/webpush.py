"""Web Push for the ProofOS phone app: critical alerts and approvals waiting, delivered to the lock screen.

Standards: message encryption RFC 8291 (aes128gcm), sender identification VAPID RFC 8292. Implemented with the
`cryptography` library already used by ProofOS. Notifications go only to the browser vendors' push services.
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import json
import logging
import os
import struct
import time
from urllib.parse import urlparse

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.models import Alert, Approval, User, WebPushKey, WebPushState, WebPushSubscription
from app.services import vault

log = logging.getLogger("proofos.webpush")
settings = get_settings()
PUSH_HOSTS = ("fcm.googleapis.com", "updates.push.services.mozilla.com", "push.services.mozilla.com", "web.push.apple.com",
              "notify.windows.com", "wns2-par02p.notify.windows.com")
SUFFIXES = (".push.apple.com", ".notify.windows.com", ".push.services.mozilla.com")


def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def unb64u(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def allowed_endpoint(url: str) -> bool:
    u = urlparse(url)
    host = (u.hostname or "").lower()
    return u.scheme == "https" and (host in PUSH_HOSTS or host.endswith(SUFFIXES))


def keys(db: Session) -> tuple[ec.EllipticCurvePrivateKey, str]:
    row = db.get(WebPushKey, 1)
    if row is None:
        priv = ec.generate_private_key(ec.SECP256R1())
        pem = priv.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
        pub = priv.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        row = WebPushKey(id=1, private_key_enc=vault.encrypt(pem), public_key=b64u(pub))
        db.add(row)
        db.commit()
    priv = serialization.load_pem_private_key(vault.decrypt(row.private_key_enc).encode(), password=None)
    return priv, row.public_key


def _hkdf(salt: bytes, ikm: bytes, info: bytes, length: int) -> bytes:
    prk = hmac.new(salt, ikm, hashlib.sha256).digest()
    return hmac.new(prk, info + b"\x01", hashlib.sha256).digest()[:length]


def encrypt(payload: bytes, p256dh: str, auth: str, salt: bytes | None = None, server_key: ec.EllipticCurvePrivateKey | None = None) -> bytes:
    """RFC 8291 aes128gcm body for one subscription."""
    ua_public = unb64u(p256dh)
    auth_secret = unb64u(auth)
    as_private = server_key or ec.generate_private_key(ec.SECP256R1())
    as_public = as_private.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    shared = as_private.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_public))
    ikm = _hkdf(auth_secret, shared, b"WebPush: info\x00" + ua_public + as_public, 32)
    salt = salt or os.urandom(16)
    cek = _hkdf(salt, ikm, b"Content-Encoding: aes128gcm\x00", 16)
    nonce = _hkdf(salt, ikm, b"Content-Encoding: nonce\x00", 12)
    body = AESGCM(cek).encrypt(nonce, payload + b"\x02", None)
    return salt + struct.pack("!L", 4096) + bytes([len(as_public)]) + as_public + body


def vapid_header(priv: ec.EllipticCurvePrivateKey, public_b64: str, endpoint: str) -> str:
    u = urlparse(endpoint)
    header = b64u(json.dumps({"typ": "JWT", "alg": "ES256"}, separators=(",", ":")).encode())
    claims = b64u(json.dumps({"aud": f"{u.scheme}://{u.netloc}", "exp": int(time.time()) + 12 * 3600,
                              "sub": (settings.web_url or "https://proofos.itechsmart.dev").rstrip("/")}, separators=(",", ":")).encode())
    r, s = decode_dss_signature(priv.sign(f"{header}.{claims}".encode(), ec.ECDSA(hashes.SHA256())))
    sig = b64u(r.to_bytes(32, "big") + s.to_bytes(32, "big"))
    return f"vapid t={header}.{claims}.{sig}, k={public_b64}"


def send(db: Session, sub: WebPushSubscription, message: dict, client: httpx.Client | None = None) -> bool:
    if not allowed_endpoint(sub.endpoint):
        return False
    priv, pub = keys(db)
    body = encrypt(json.dumps(message).encode()[:3000], sub.p256dh, sub.auth)
    headers = {"Authorization": vapid_header(priv, pub, sub.endpoint), "Content-Encoding": "aes128gcm", "TTL": "3600",
               "Urgency": "high", "Content-Type": "application/octet-stream"}
    try:
        c = client or httpx.Client(timeout=10)
        r = c.post(sub.endpoint, content=body, headers=headers)
    except httpx.HTTPError as exc:
        log.warning("push to %s failed: %s", urlparse(sub.endpoint).hostname, exc)
        return False
    if r.status_code in (404, 410):  # the phone unsubscribed or the app was removed
        db.delete(sub)
        db.commit()
        return False
    if r.status_code >= 300:
        log.warning("push service %s answered %s", urlparse(sub.endpoint).hostname, r.status_code)
        return False
    sub.last_ok_at = dt.datetime.now(dt.timezone.utc)
    db.commit()
    return True


def sweep(db: Session, client: httpx.Client | None = None) -> int:
    """Send new critical alerts (to everyone subscribed) and new approvals (to admins and managers). Returns messages sent."""
    sent = 0
    org_ids = [o for (o,) in db.query(WebPushSubscription.org_id).distinct()]
    for org_id in org_ids:
        st = db.get(WebPushState, org_id)
        top_alert = db.query(Alert.id).filter(Alert.org_id == org_id).order_by(Alert.id.desc()).first()
        top_appr = db.query(Approval.id).filter(Approval.org_id == org_id).order_by(Approval.id.desc()).first()
        if st is None:  # first time: start from now, never replay old alerts
            db.add(WebPushState(org_id=org_id, last_alert_id=top_alert[0] if top_alert else 0, last_approval_id=top_appr[0] if top_appr else 0))
            db.commit()
            continue
        subs = db.query(WebPushSubscription).filter(WebPushSubscription.org_id == org_id).all()
        roles = {u.id: u.role for u in db.query(User).filter(User.org_id == org_id, User.disabled_at.is_(None))}
        alerts = (db.query(Alert).filter(Alert.org_id == org_id, Alert.id > st.last_alert_id, Alert.severity == "critical", Alert.acked.is_(False))
                  .order_by(Alert.id).limit(10).all())
        approvals = (db.query(Approval).filter(Approval.org_id == org_id, Approval.id > st.last_approval_id, Approval.status == "pending")
                     .order_by(Approval.id).limit(10).all())
        for a in alerts:
            if a.incident_id is not None:
                continue  # the incident is announced once, to the person on call
            for s in subs:
                sent += send(db, s, {"title": "Critical alert", "body": a.message[:180], "tag": f"alert-{a.id}", "url": "/app?m=alerts"}, client)
        for ap in approvals:
            for s in subs:
                if roles.get(s.user_id) in ("admin", "manager"):
                    sent += send(db, s, {"title": "Approval needed", "body": ap.description[:180], "tag": f"approval-{ap.id}",
                                         "url": "/app?m=approvals"}, client)
        st.last_alert_id = max([st.last_alert_id] + [a.id for a in alerts] + ([top_alert[0]] if top_alert and not alerts else []))
        st.last_approval_id = max([st.last_approval_id] + [a.id for a in approvals] + ([top_appr[0]] if top_appr and not approvals else []))
        db.commit()
    return sent
