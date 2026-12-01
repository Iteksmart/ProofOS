"""License activation (offline-verified) and Stripe payments (signed webhooks), without real money."""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import json
import time

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.services import licensing

KEY = Ed25519PrivateKey.generate()
PUB = KEY.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()


def _token(plan="professional", endpoints=40, days=365, products=("proofos",), key=KEY):
    now = dt.datetime.now()
    payload = {"license_key": "TESTKEY0000000000001", "user": "Acme IT", "products": list(products), "plan": plan,
               "endpoint_limit": endpoints, "issued_at": now.isoformat(), "expires_at": (now + dt.timedelta(days=days)).isoformat(),
               "issuer": "itechsmart-license-server"}
    body = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    enc = lambda b: base64.urlsafe_b64encode(b).decode().rstrip("=")  # noqa: E731
    return f"{enc(body)}.{enc(key.sign(body))}"


@pytest.fixture(autouse=True)
def pinned_key(monkeypatch):
    monkeypatch.setenv("PROOFOS_LICENSE_PUBLIC_KEY", PUB)
    monkeypatch.delenv("PROOFOS_LICENSE_SERVER_URL", raising=False)


def _set(org_id, **fields):
    from app.core.db import SessionLocal
    from app.models.models import Org

    with SessionLocal() as db:
        org = db.get(Org, org_id)
        for k, v in fields.items():
            setattr(org, k, v)
        db.commit()


def test_license_activation(auth_client):
    c, org_id, _ = auth_client
    _set(org_id, plan="community")
    assert c.post("/v1/plans/license", json={"token": _token(key=Ed25519PrivateKey.generate())}).status_code == 422  # wrong signer
    assert "expired" in c.post("/v1/plans/license", json={"token": _token(days=-2)}).json()["detail"]
    assert "not for ProofOS" in c.post("/v1/plans/license", json={"token": _token(products=("vault",))}).json()["detail"]
    body, sig = _token().split(".")
    tampered = base64.urlsafe_b64encode(base64.urlsafe_b64decode(body + "==").replace(b'"endpoint_limit":40', b'"endpoint_limit":9999')).decode().rstrip("=")
    assert c.post("/v1/plans/license", json={"token": f"{tampered}.{sig}"}).status_code == 422

    r = c.post("/v1/plans/license", json={"token": _token()})
    assert r.status_code == 200, r.text
    assert r.json()["plan"] == "professional" and r.json()["endpoint_limit"] == 40 and r.json()["license_key"] == "TESTKEY0000000000001"
    assert c.get("/v1/customers").status_code == 200  # a Professional feature is now on
    assert "plan.license.activated" in [p["what"] for p in c.get("/v1/proof?limit=30").json()]

    # When the license lapses the workspace drops to the free tier, not the paid one.
    _set(org_id, license_expires_at=dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=1))
    assert c.get("/v1/plans/current").json()["plan"] == "community"


def _signed(event: dict, secret="whsec_test", ts=None):
    raw = json.dumps(event).encode()
    ts = ts or int(time.time())
    sig = hmac.new(secret.encode(), f"{ts}.".encode() + raw, hashlib.sha256).hexdigest()
    return raw, {"Stripe-Signature": f"t={ts},v1={sig}", "Content-Type": "application/json", "Authorization": ""}


def test_checkout_and_webhooks(auth_client, monkeypatch):
    c, org_id, _ = auth_client
    _set(org_id, plan="community")
    assert c.post("/v1/plans/checkout", json={"plan": "professional", "endpoints": 30}).status_code == 503  # not configured

    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_placeholder")
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", "whsec_test")
    sent = {}

    def fake_post(url, data=None, auth=None, timeout=None, **_):
        sent.update(url=url, data=data)
        return httpx.Response(200, json={"url": "https://checkout.stripe.com/c/pay/cs_test_123"}, request=httpx.Request("POST", url))

    monkeypatch.setattr(licensing.httpx, "post", fake_post)
    r = c.post("/v1/plans/checkout", json={"plan": "professional", "endpoints": 30})
    assert r.status_code == 200 and r.json()["url"].startswith("https://checkout.stripe.com/")
    assert sent["data"]["line_items[0][price_data][unit_amount]"] == "15000"  # 30 x $5
    assert sent["data"]["metadata[org_id]"] == str(org_id) and sent["data"]["mode"] == "subscription"
    assert sent["data"]["line_items[0][price_data][product]"] == "prod_Vj9VodPJ1K3W5X"  # the live ProofOS Professional product

    monkeypatch.setattr(licensing, "issue_license", lambda *a, **k: _token(plan="professional", endpoints=30, days=38))
    done = {"type": "checkout.session.completed", "data": {"object": {"client_reference_id": str(org_id), "customer": "cus_1",
            "subscription": "sub_1", "metadata": {"org_id": str(org_id), "plan": "professional", "endpoints": "30", "annual": "0"}}}}
    raw, h = _signed(done)
    assert c.post("/v1/plans/stripe/webhook", content=raw, headers={**h, "Stripe-Signature": h["Stripe-Signature"].replace("v1=", "v1=0")}).status_code == 400
    old_raw, old_h = _signed(done, ts=int(time.time()) - 3600)
    assert c.post("/v1/plans/stripe/webhook", content=old_raw, headers=old_h).status_code == 400
    assert c.post("/v1/plans/stripe/webhook", content=raw, headers=h).json() == {"ok": True, "plan": "professional"}
    cur = c.get("/v1/plans/current").json()
    assert cur["plan"] == "professional" and cur["endpoint_limit"] == 30 and cur["billing_status"] == "active" and cur["license_key"]

    for i in range(30):
        c.post("/v1/devices", json={"org_id": org_id, "hostname": f"paid-{i}", "os": "Linux"})

    # The 31st endpoint raises the subscription (prorated) instead of blocking.
    stripe_sub = {"id": "sub_1", "status": "active", "items": {"data": [{"id": "si_1", "price": {
        "product": "prod_Vj9VodPJ1K3W5X", "unit_amount": 15000, "recurring": {"interval": "month"}}}]}}
    monkeypatch.setattr(licensing.httpx, "get", lambda url, **_: httpx.Response(200, json=stripe_sub, request=httpx.Request("GET", url)))
    grown = {}

    def fake_update(url, data=None, headers=None, **_):
        grown.update(url=url, data=data, headers=headers)
        return httpx.Response(200, json={"id": "sub_1"}, request=httpx.Request("POST", url))

    monkeypatch.setattr(licensing.httpx, "post", fake_update)
    added = c.post("/v1/devices", json={"org_id": org_id, "hostname": "paid-31", "os": "Linux"})
    assert added.status_code in (200, 201), added.text
    assert grown["url"].endswith("/subscriptions/sub_1") and grown["data"]["items[0][id]"] == "si_1"
    assert grown["data"]["items[0][price_data][unit_amount]"] == "15500"  # 31 x $5
    assert grown["data"]["proration_behavior"] == "create_prorations" and grown["data"]["items[0][price_data][recurring][interval]"] == "month"
    assert grown["headers"]["Idempotency-Key"] == "proofos-grow-sub_1-31"
    assert c.get("/v1/plans/current").json()["endpoint_limit"] == 31
    assert "plan.endpoints_added" in [p["what"] for p in c.get("/v1/proof?limit=30").json()]

    # If Stripe refuses, the customer is asked instead and nothing changes.
    monkeypatch.setattr(licensing.httpx, "post", lambda url, **_: httpx.Response(402, json={"error": {"message": "card declined"}}, request=httpx.Request("POST", url)))
    over = c.post("/v1/devices", json={"org_id": org_id, "hostname": "paid-32", "os": "Linux"})
    assert over.status_code == 402 and "subscription covers 31 endpoints" in over.json()["detail"]
    assert c.get("/v1/plans/current").json()["endpoint_limit"] == 31

    raw, h = _signed({"type": "invoice.payment_failed", "data": {"object": {"subscription": "sub_1"}}})
    assert c.post("/v1/plans/stripe/webhook", content=raw, headers=h).json()["billing_status"] == "past_due"
    raw, h = _signed({"type": "customer.subscription.deleted", "data": {"object": {"id": "sub_1"}}})
    assert c.post("/v1/plans/stripe/webhook", content=raw, headers=h).json()["billing_status"] == "cancelled"
    assert c.get("/v1/plans/current").json()["plan"] == "community"
    whats = [p["what"] for p in c.get("/v1/proof?limit=60").json()]
    assert "plan.paid" in whats and "plan.cancelled" in whats and "plan.checkout.started" in whats
