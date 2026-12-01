"""License tokens from the iTechSmart license server, and plan purchases through Stripe.

License token: base64url(canonical JSON payload) + "." + base64url(Ed25519 signature), signed by
the license server. ProofOS verifies it offline against the pinned public key, so a self-hosted
install keeps working without calling home; an optional online check catches revocations.

Payments: Stripe Checkout (hosted by Stripe, so card details never reach ProofOS). A signed
webhook moves the workspace to the paid plan and asks the license server for a license.
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import json
import logging
import os
import time

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from app.services import plans

log = logging.getLogger("proofos.licensing")

# Public key of the iTechSmart license server (GET /api/public-key). Override with PROOFOS_LICENSE_PUBLIC_KEY.
DEFAULT_PUBLIC_KEY = "610cdae1e83044a87fba78ae0602dc1057ab9cadc20ae0749753b157ddb5c2db"
PRODUCTS = {"proofos", "all"}


class LicenseError(ValueError):
    pass


def public_key() -> str:
    return os.getenv("PROOFOS_LICENSE_PUBLIC_KEY", DEFAULT_PUBLIC_KEY)


def _b64(part: str) -> bytes:
    return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))


def verify_token(token: str, now: dt.datetime | None = None) -> dict:
    """Return the license payload if the signature, product, plan and expiry check out."""
    try:
        body_b64, sig_b64 = token.strip().split(".")
        body = _b64(body_b64)
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(public_key())).verify(_b64(sig_b64), body)
        payload = json.loads(body)
    except (ValueError, InvalidSignature, json.JSONDecodeError) as exc:
        raise LicenseError("This license is not valid: its signature does not match iTechSmart's license key.") from exc
    if not PRODUCTS & set(payload.get("products") or []):
        raise LicenseError("This license is not for ProofOS.")
    if payload.get("plan") not in plans.PLANS:
        raise LicenseError("This license does not name a ProofOS plan.")
    expires = dt.datetime.fromisoformat(payload["expires_at"])
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=dt.timezone.utc)
    if expires < (now or dt.datetime.now(dt.timezone.utc)):
        raise LicenseError(f"This license expired on {expires.date().isoformat()}.")
    return payload


def online_status(license_key: str) -> bool | None:
    """True/False from the license server, or None when it cannot be reached (offline installs keep working)."""
    url = os.getenv("PROOFOS_LICENSE_SERVER_URL", "")
    if not url:
        return None
    try:
        r = httpx.get(f"{url.rstrip('/')}/api/validate/{license_key}", timeout=5)
        return bool(r.json().get("valid")) if r.status_code == 200 else None
    except (httpx.HTTPError, ValueError):
        return None


def issue_license(org_name: str, plan: str, endpoints: int, months: int, reference: str) -> str | None:
    """Ask the license server for a signed license after payment. Returns the token, or None if unavailable."""
    url, token = os.getenv("PROOFOS_LICENSE_SERVER_URL", ""), os.getenv("PROOFOS_LICENSE_ADMIN_TOKEN", "")
    if not url or not token:
        return None
    try:
        r = httpx.post(f"{url.rstrip('/')}/api/generate-license", headers={"X-Admin-Token": token}, timeout=10,
                       json={"user": org_name, "products": ["proofos"], "plan": plan, "endpoint_limit": endpoints,
                             "valid_days": 31 * months + 7, "reference": reference})
        if r.status_code == 200 and r.json().get("success"):
            return r.json()["license"]["token"]
        log.warning("license server refused to issue: %s", r.status_code)
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        log.warning("license server unreachable: %s", exc)
    return None


# ----------------------------------------------------------------------------- Stripe

STRIPE_API = "https://api.stripe.com/v1"
# ProofOS products in the iTechSmart Stripe account (itechsmart_key proofos_*). Override with PROOFOS_STRIPE_PRODUCT_<PLAN>.
STRIPE_PRODUCTS = {"essentials": "prod_Vj9VLcld6oRdvk", "professional": "prod_Vj9VodPJ1K3W5X", "assured": "prod_Vj9VT36wlhDtGx"}


def stripe_product(plan: str) -> str:
    return os.getenv(f"PROOFOS_STRIPE_PRODUCT_{plan.upper()}", STRIPE_PRODUCTS.get(plan, ""))


def stripe_configured() -> bool:
    return bool(os.getenv("STRIPE_SECRET_KEY")) and bool(os.getenv("STRIPE_WEBHOOK_SECRET"))


def create_checkout(org_id: int, org_name: str, email: str, plan: str, endpoints: int, annual: bool, web_url: str) -> str:
    """Create a Stripe Checkout Session for a subscription and return its URL."""
    q = plans.quote(plan, endpoints, annual)
    amount_cents = int(round((q["yearly"] if annual else q["monthly"]) * 100))
    form = {
        "mode": "subscription",
        "success_url": f"{web_url.rstrip('/')}/app?checkout=success",
        "cancel_url": f"{web_url.rstrip('/')}/app?checkout=cancelled",
        "customer_email": email,
        "client_reference_id": str(org_id),
        "line_items[0][quantity]": "1",
        "line_items[0][price_data][currency]": "usd",
        "line_items[0][price_data][unit_amount]": str(amount_cents),
        "line_items[0][price_data][recurring][interval]": "year" if annual else "month",
        **({"line_items[0][price_data][product]": stripe_product(plan)} if stripe_product(plan)
           else {"line_items[0][price_data][product_data][name]": f"ProofOS {plans.PLANS[plan]['name']}"}),
        "subscription_data[description]": f"ProofOS {plans.PLANS[plan]['name']} for {endpoints} endpoints",
        "metadata[org_id]": str(org_id), "metadata[plan]": plan, "metadata[endpoints]": str(endpoints),
        "metadata[annual]": "1" if annual else "0",
        "subscription_data[metadata][org_id]": str(org_id), "subscription_data[metadata][plan]": plan,
    }
    r = httpx.post(f"{STRIPE_API}/checkout/sessions", data=form, auth=(os.environ["STRIPE_SECRET_KEY"], ""), timeout=15)
    if r.status_code >= 400:
        raise RuntimeError(f"Stripe refused the checkout: {r.json().get('error', {}).get('message', r.status_code)}")
    return r.json()["url"]


def grow_subscription(subscription_id: str, plan: str, endpoints: int) -> dict:
    """Raise a paid subscription to cover `endpoints`, prorated for the rest of the period.

    The price is recomputed with the normal quote (volume discounts, $99 minimum). Billing interval
    (monthly or yearly) is kept from the existing subscription. Subscriptions are never lowered here."""
    key = os.environ["STRIPE_SECRET_KEY"]
    r = httpx.get(f"{STRIPE_API}/subscriptions/{subscription_id}", auth=(key, ""), timeout=15)
    if r.status_code >= 400:
        raise RuntimeError(f"Stripe could not find the subscription: {r.json().get('error', {}).get('message', r.status_code)}")
    sub = r.json()
    if sub.get("status") not in {"active", "trialing"}:
        raise RuntimeError(f"the subscription is {sub.get('status')}")
    item = sub["items"]["data"][0]
    price = item.get("price") or {}
    annual = (price.get("recurring") or {}).get("interval") == "year"
    q = plans.quote(plan, endpoints, annual)
    amount_cents = int(round((q["yearly"] if annual else q["monthly"]) * 100))
    form = {
        "items[0][id]": item["id"],
        "items[0][quantity]": "1",
        "items[0][price_data][currency]": "usd",
        "items[0][price_data][unit_amount]": str(amount_cents),
        "items[0][price_data][recurring][interval]": "year" if annual else "month",
        "items[0][price_data][product]": price.get("product") or stripe_product(plan),
        "proration_behavior": "create_prorations",
        "description": f"ProofOS {plans.PLANS[plan]['name']} for {endpoints} endpoints",
        "metadata[endpoints]": str(endpoints),
    }
    r = httpx.post(f"{STRIPE_API}/subscriptions/{subscription_id}", data=form, auth=(key, ""),
                   headers={"Idempotency-Key": f"proofos-grow-{subscription_id}-{endpoints}"}, timeout=15)
    if r.status_code >= 400:
        raise RuntimeError(f"Stripe refused the change: {r.json().get('error', {}).get('message', r.status_code)}")
    return {"endpoints": endpoints, "annual": annual, "amount": amount_cents / 100, "previous_amount": (price.get("unit_amount") or 0) / 100}


def verify_webhook(payload: bytes, signature_header: str, tolerance: int = 300) -> dict:
    """Check Stripe's signature (HMAC-SHA256 of 't.payload') and age, then return the event."""
    secret = os.getenv("STRIPE_WEBHOOK_SECRET", "")
    parts = dict(p.split("=", 1) for p in (signature_header or "").split(",") if "=" in p)
    signatures = [v for k, v in (p.split("=", 1) for p in (signature_header or "").split(",") if "=" in p) if k == "v1"]
    if not secret or "t" not in parts or not signatures:
        raise LicenseError("missing or malformed Stripe signature")
    expected = hmac.new(secret.encode(), f"{parts['t']}.".encode() + payload, hashlib.sha256).hexdigest()
    if not any(hmac.compare_digest(expected, s) for s in signatures):
        raise LicenseError("Stripe signature does not match")
    if abs(time.time() - int(parts["t"])) > tolerance:
        raise LicenseError("Stripe event is too old")
    return json.loads(payload)
