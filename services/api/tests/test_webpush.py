"""Web Push: RFC 8291 encryption a browser can decrypt, VAPID, allowed push services, alerts and approvals delivered once."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


def _b64u(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _hkdf(salt, ikm, info, n):
    prk = hmac.new(salt, ikm, hashlib.sha256).digest()
    return hmac.new(prk, info + b"\x01", hashlib.sha256).digest()[:n]


def _browser():
    """A browser's subscription keys, and a decryptor that does what the browser does (RFC 8291)."""
    ua = ec.generate_private_key(ec.SECP256R1())
    ua_pub = ua.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    auth = os.urandom(16)

    def decrypt(body: bytes) -> bytes:
        salt, idlen = body[:16], body[20]
        as_pub = body[21:21 + idlen]
        shared = ua.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), as_pub))
        ikm = _hkdf(auth, shared, b"WebPush: info\x00" + ua_pub + as_pub, 32)
        cek = _hkdf(salt, ikm, b"Content-Encoding: aes128gcm\x00", 16)
        nonce = _hkdf(salt, ikm, b"Content-Encoding: nonce\x00", 12)
        plain = AESGCM(cek).decrypt(nonce, body[21 + idlen:], None)
        assert plain.endswith(b"\x02")
        return plain[:-1]

    return _b64u(ua_pub), _b64u(auth), decrypt


def test_encryption_is_readable_by_the_browser():
    from app.services import webpush

    p256dh, auth, decrypt = _browser()
    body = webpush.encrypt(b'{"title":"Critical alert"}', p256dh, auth)
    assert decrypt(body) == b'{"title":"Critical alert"}'


def test_only_real_push_services_are_allowed():
    from app.services import webpush

    assert webpush.allowed_endpoint("https://fcm.googleapis.com/fcm/send/abc")
    assert webpush.allowed_endpoint("https://web.push.apple.com/QGx")
    assert webpush.allowed_endpoint("https://updates.push.services.mozilla.com/wpush/v2/x")
    for bad in ("http://fcm.googleapis.com/x", "https://169.254.169.254/latest", "https://evil.example.com/fcm.googleapis.com", "https://localhost:8000/x"):
        assert not webpush.allowed_endpoint(bad)


def test_alerts_and_approvals_reach_the_phone_once(auth_client):
    c, org_id, _ = auth_client
    from app.core.db import SessionLocal
    from app.models.models import Approval
    from app.services import webpush
    from app.services.monitoring import raise_alert

    p256dh, auth, decrypt = _browser()
    endpoint = "https://fcm.googleapis.com/fcm/send/test-phone-1"
    assert c.get("/v1/push/web/key").json()["public_key"]
    assert c.post("/v1/push/web/subscribe", json={"endpoint": "https://127.0.0.1/x" + "y" * 20, "p256dh": p256dh, "auth": auth}).status_code == 422
    assert c.post("/v1/push/web/subscribe", json={"endpoint": endpoint, "p256dh": p256dh, "auth": auth, "label": "Pixel"}).status_code == 201

    delivered = []

    def handler(request: httpx.Request):
        assert request.headers["Content-Encoding"] == "aes128gcm" and request.headers["Authorization"].startswith("vapid t=")
        delivered.append(json.loads(decrypt(request.content)))
        return httpx.Response(201)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with SessionLocal() as db:
        raise_alert(db, org_id, None, "monitor.ping", "critical", "old alert before the phone subscribed", "old")
        db.commit()
        webpush.sweep(db, client)  # first sweep only records where we are: old alerts are never replayed
        assert delivered == []
        raise_alert(db, org_id, None, "monitor.ping", "critical", "web-01 is not answering", "k1")
        raise_alert(db, org_id, None, "monitor.ping", "warning", "slow, not critical", "k2")
        db.add(Approval(org_id=org_id, requester_id="ai", requester_kind="ai", kind="command", description="Restart IIS on web-01",
                        target_type="device", payload="{}"))
        db.commit()
        webpush.sweep(db, client)
        webpush.sweep(db, client)  # nothing twice
    assert [d["title"] for d in delivered] == ["Critical alert", "Approval needed"]
    assert delivered[0]["body"] == "web-01 is not answering" and delivered[1]["url"] == "/app?m=approvals"

    gone = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(410)))
    with SessionLocal() as db:
        from app.models.models import WebPushSubscription

        sub = db.query(WebPushSubscription).filter(WebPushSubscription.endpoint == endpoint).first()
        assert webpush.send(db, sub, {"title": "x"}, gone) is False
        assert db.query(WebPushSubscription).filter(WebPushSubscription.endpoint == endpoint).first() is None  # removed when the phone is gone
