"""SAML 2.0 single sign-on. Each workspace has its own identity provider.

The rules that keep workspaces apart:
- Every workspace has its own reply address and its own entity ID, so a reply made for one is refused by another.
- A sign-in only ever finds a person inside the workspace whose reply address was used.
- A reply is accepted once, only for a request this server made, and only in the browser that asked.
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import uuid
from urllib.parse import urlsplit

import httpx
from cryptography import x509
from onelogin.saml2.auth import OneLogin_Saml2_Auth
from onelogin.saml2.idp_metadata_parser import OneLogin_Saml2_IdPMetadataParser
from onelogin.saml2.response import OneLogin_Saml2_Response
from onelogin.saml2.settings import OneLogin_Saml2_Settings
from onelogin.saml2.xml_utils import OneLogin_Saml2_XML
from sqlalchemy import func, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.models import SsoConfig, SsoLogin, User
from app.services import plans
from app.services.generic_connectors import check_url

REDIRECT = "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-Redirect"
POST = "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST"
MAX_XML = 500_000
LOGIN_MINUTES = 10  # time to finish signing in at the provider
FINISH_MINUTES = 2  # time for the browser to come back with an accepted reply
REFRESH_MINUTES = 10  # how often a failing reply may make us read the provider's metadata again
RELAY = "proofos"  # marks replies to our own requests, see api/sso.py
EMAIL_ATTRIBUTES = ("email", "mail", "emailaddress", "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/emailaddress")


class SsoError(Exception):
    """Something the person signing in, or the administrator, can read."""


def now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _utc(t: dt.datetime | None) -> dt.datetime | None:
    return t.replace(tzinfo=dt.timezone.utc) if t is not None and t.tzinfo is None else t


def base() -> str:
    return get_settings().web_url.rstrip("/")


def addresses(cfg: SsoConfig) -> dict:
    root = f"{base()}/v1/sso/saml/{cfg.key}"
    return {"entity_id": f"{root}/metadata", "acs_url": f"{root}/acs", "login_url": f"{root}/login"}


# ------------------------------------------------------------------ the provider's metadata
def _tree(xml: bytes):
    """Parsed XML, without document types: they allow entity tricks and SAML never needs them."""
    try:
        text = xml.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise SsoError("the XML is not UTF-8") from exc
    if len(xml) > MAX_XML:
        raise SsoError("the XML is too large")
    if "<!DOCTYPE" in text.upper() or "<!ENTITY" in text.upper():
        raise SsoError("the XML contains a document type, which is not allowed")
    try:
        return OneLogin_Saml2_XML.to_etree(text.strip().encode())
    except Exception as exc:
        raise SsoError("it is not valid XML") from exc


def parse_metadata(xml: bytes) -> dict:
    """The provider's name, sign-in address and signing certificates."""
    tree = _tree(xml)
    descriptors = tree.xpath("descendant-or-self::*[local-name()='EntityDescriptor']")
    if len(descriptors) != 1:
        raise SsoError("this is not the metadata of one identity provider")
    try:
        idp = OneLogin_Saml2_IdPMetadataParser.parse(xml.decode("utf-8-sig").strip().encode(), required_sso_binding=REDIRECT).get("idp", {})
    except Exception as exc:
        raise SsoError("this is not identity provider metadata") from exc
    certs = (idp.get("x509certMulti") or {}).get("signing") or ([idp["x509cert"]] if idp.get("x509cert") else [])
    entity_id, sso_url = idp.get("entityId") or "", (idp.get("singleSignOnService") or {}).get("url") or ""
    if not entity_id or len(entity_id) > 255:
        raise SsoError("the metadata has no usable entity ID")
    parts = urlsplit(sso_url)
    if parts.scheme != "https" or not parts.hostname or len(sso_url) > 1000:
        raise SsoError("the metadata has no https sign-in address for the HTTP-Redirect binding")
    certs = ["".join(c.split()) for c in certs]
    if not certs or len(certs) > 10:
        raise SsoError("the metadata has no signing certificate")
    certificate_dates(certs)
    return {"entity_id": entity_id, "sso_url": sso_url, "certificates": certs}


def certificate_dates(certs: list[str]) -> list[dt.datetime]:
    try:
        return [x509.load_der_x509_certificate(base64.b64decode(c)).not_valid_after_utc for c in certs]
    except Exception as exc:
        raise SsoError("a signing certificate in the metadata cannot be read") from exc


def fetch_metadata(url: str) -> bytes:
    try:
        check_url(url)
    except ValueError as exc:
        raise SsoError(str(exc)) from exc
    try:
        with httpx.stream("GET", url, timeout=10, follow_redirects=False) as r:
            if r.status_code != 200:
                raise SsoError(f"the metadata address answered {r.status_code}")
            data = b""
            for chunk in r.iter_bytes():
                data += chunk
                if len(data) > MAX_XML:
                    raise SsoError("the metadata is too large")
            return data
    except httpx.HTTPError as exc:
        raise SsoError("the metadata address cannot be reached") from exc


def save_metadata(db: Session, cfg: SsoConfig, url: str, xml: str) -> bool:
    """Store the provider. True when it replaced a different one, which must then be tested again."""
    found = parse_metadata(fetch_metadata(url) if url else xml.encode())
    changed = found["entity_id"] != cfg.entity_id
    cfg.metadata_url, cfg.entity_id, cfg.sso_url = url, found["entity_id"], found["sso_url"]
    cfg.certificates, cfg.metadata_at = json.dumps(found["certificates"]), now()
    cfg.problem, cfg.problem_at = "", None
    if changed:
        cfg.enabled = cfg.required = False
        cfg.tested_at, cfg.tested_by = None, ""
    db.commit()
    return changed


def _refresh(db: Session, cfg: SsoConfig) -> bool:
    """Providers replace their certificates. Read the metadata again, now and then, when a reply does not verify."""
    if not cfg.metadata_url or (cfg.metadata_at and now() - _utc(cfg.metadata_at) < dt.timedelta(minutes=REFRESH_MINUTES)):
        return False
    cfg.metadata_at = now()
    db.commit()
    try:
        found = parse_metadata(fetch_metadata(cfg.metadata_url))
    except SsoError:
        return False
    if found["entity_id"] != cfg.entity_id or found["certificates"] == json.loads(cfg.certificates):
        return False
    cfg.certificates, cfg.sso_url = json.dumps(found["certificates"]), found["sso_url"]
    db.commit()
    return True


# ------------------------------------------------------------------ who may use it
def config_by_key(db: Session, key: str) -> SsoConfig | None:
    return db.query(SsoConfig).filter(SsoConfig.key == key).first() if key else None


def active(db: Session, cfg: SsoConfig | None) -> bool:
    return bool(cfg is not None and cfg.enabled and plans.includes(plans.org_plan(db, cfg.org_id), "sso"))


def must_use(db: Session, user: User) -> bool:
    """True when this person may only sign in through their provider. Administrators keep their other ways in, so a
    provider that is down or set up wrongly cannot lock the whole workspace out."""
    if user.role == "admin":
        return False
    cfg = db.query(SsoConfig).filter(SsoConfig.org_id == user.org_id).first()
    return active(db, cfg) and cfg.required


def for_email(db: Session, email: str) -> SsoConfig | None:
    user = db.query(User).filter(func.lower(User.email) == email.strip().lower(), User.disabled_at.is_(None)).first()
    cfg = db.query(SsoConfig).filter(SsoConfig.org_id == user.org_id).first() if user else None
    return cfg if active(db, cfg) else None


# ------------------------------------------------------------------ signing in
def _settings(cfg: SsoConfig) -> dict:
    here = addresses(cfg)
    return {
        "strict": True, "debug": False,
        "sp": {"entityId": here["entity_id"], "assertionConsumerService": {"url": here["acs_url"], "binding": POST},
               "NameIDFormat": "urn:oasis:names:tc:SAML:1.1:nameid-format:unspecified"},
        "idp": {"entityId": cfg.entity_id, "singleSignOnService": {"url": cfg.sso_url, "binding": REDIRECT},
                "x509certMulti": {"signing": json.loads(cfg.certificates), "encryption": []}},
        # The library always demands a signature on the reply or on the assertion inside it, and reads only what is signed.
        "security": {"requestedAuthnContext": False,  # people without a password at the provider could not sign in otherwise
                     "wantAttributeStatement": False, "rejectDeprecatedAlgorithm": True},
    }


def _request(cfg: SsoConfig, post: dict | None = None) -> dict:
    acs = urlsplit(addresses(cfg)["acs_url"])
    return {"https": "on" if acs.scheme == "https" else "off", "http_host": acs.netloc, "script_name": acs.path, "get_data": {}, "post_data": post or {}}


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def new_test(db: Session, cfg: SsoConfig, tester: User) -> str:
    row = SsoLogin(id=f"test-{uuid.uuid4().hex}", org_id=cfg.org_id, tester_id=tester.id, state="test", created_at=now())
    db.add(row)
    db.commit()
    return row.id


def take_test(db: Session, cfg: SsoConfig, test_id: str) -> int | None:
    """The administrator who asked for this test, once."""
    row = db.query(SsoLogin).filter(SsoLogin.id == test_id, SsoLogin.org_id == cfg.org_id, SsoLogin.state == "test",
                                    SsoLogin.created_at > now() - dt.timedelta(minutes=LOGIN_MINUTES)).first()
    if row is None:
        return None
    tester = row.tester_id
    db.delete(row)
    db.commit()
    return tester


def start(db: Session, cfg: SsoConfig, browser: str, tester_id: int | None) -> str:
    """Remember the request and return the provider's address to send the browser to."""
    auth = OneLogin_Saml2_Auth(_request(cfg), _settings(cfg))
    url = auth.login(return_to=RELAY)
    db.query(SsoLogin).filter(SsoLogin.created_at < now() - dt.timedelta(hours=1)).delete(synchronize_session=False)
    db.add(SsoLogin(id=auth.get_last_request_id(), org_id=cfg.org_id, browser_sha256=digest(browser), tester_id=tester_id, created_at=now()))
    db.commit()
    return url


def in_response_to(encoded: str) -> str:
    """Which request a reply says it answers. Not trusted: it only picks the request that the signed part must then match."""
    try:
        return str(_tree(base64.b64decode(encoded, validate=False)).get("InResponseTo") or "")
    except ValueError as exc:
        raise SsoError("the reply is not base64") from exc


def _verified_email(cfg: SsoConfig, encoded: str, request_id: str) -> str:
    here = addresses(cfg)
    response = OneLogin_Saml2_Response(OneLogin_Saml2_Settings(_settings(cfg)), encoded)
    response.is_valid(_request(cfg, {"SAMLResponse": encoded}), request_id=request_id, raise_exceptions=True)
    # The library lets both of these through when they are missing.
    if here["entity_id"] not in response.get_audiences():
        raise SsoError("the reply does not name this workspace as its audience")
    confirmations = response._query_assertion("/saml:Subject/saml:SubjectConfirmation/saml:SubjectConfirmationData")
    if request_id not in [c.get("InResponseTo") for c in confirmations]:
        raise SsoError("the signed part of the reply does not name the sign-in request it answers")
    name = (response.get_nameid() or "").strip()
    if "@" not in name:  # some providers send an internal ID there and the address as an attribute
        sent = {k.lower(): v for k, v in response.get_attributes().items()}
        name = next((str(sent[a][0]).strip() for a in EMAIL_ATTRIBUTES if sent.get(a)), "")
    if "@" not in name:
        raise SsoError("the reply has no email address: send it as the Name ID or in an attribute called email")
    return name.lower()


def accept(db: Session, cfg: SsoConfig, encoded: str) -> SsoLogin:
    """Check a reply and mark its request as verified for one person of this workspace."""
    request_id = in_response_to(encoded)
    row = db.query(SsoLogin).filter(SsoLogin.id == request_id, SsoLogin.org_id == cfg.org_id, SsoLogin.state == "started",
                                    SsoLogin.created_at > now() - dt.timedelta(minutes=LOGIN_MINUTES)).first()
    if row is None:
        raise SsoError("This sign-in took too long or was already used. Start again.")
    try:
        try:
            email = _verified_email(cfg, encoded, request_id)
        except Exception:
            if not _refresh(db, cfg):
                raise
            email = _verified_email(cfg, encoded, request_id)
    except Exception as exc:
        cfg.problem, cfg.problem_at = (str(exc) or type(exc).__name__)[:500], now()
        db.commit()
        raise SsoError("Your company's sign-in reply was not accepted. An administrator can see why under Admin, Single sign-on.") from exc
    user = db.query(User).filter(User.org_id == cfg.org_id, func.lower(User.email) == email, User.removed_at.is_(None)).first()
    if user is None:
        raise SsoError(f"{email} is not in this workspace. Ask your administrator to add you.")
    if user.disabled_at is not None:
        raise SsoError("This account is turned off. Ask your administrator.")
    done = db.execute(update(SsoLogin).where(SsoLogin.id == request_id, SsoLogin.state == "started")
                      .values(state="verified", user_id=user.id, verified_at=now()))
    db.commit()
    if done.rowcount != 1:
        raise SsoError("This sign-in was already used. Start again.")
    db.refresh(row)
    return row


def finish(db: Session, login_id: str, browser: str) -> tuple[SsoLogin, SsoConfig, User]:
    """The browser that asked is back: hand over the verified sign-in, once."""
    done = db.execute(update(SsoLogin).where(
        SsoLogin.id == login_id, SsoLogin.state == "verified", SsoLogin.browser_sha256 == digest(browser),
        SsoLogin.verified_at > now() - dt.timedelta(minutes=FINISH_MINUTES)).values(state="used"))
    db.commit()
    row = db.get(SsoLogin, login_id) if browser and done.rowcount == 1 else None
    if row is None:
        raise SsoError("This sign-in was not started in this browser, or it took too long. Start again.")
    cfg = db.query(SsoConfig).filter(SsoConfig.org_id == row.org_id).first()
    user = db.get(User, row.user_id)
    if user is None or user.org_id != row.org_id or user.disabled_at is not None or cfg is None:
        raise SsoError("This account is turned off. Ask your administrator.")
    if row.tester_id is None and not active(db, cfg):
        raise SsoError("Single sign-on is turned off for this workspace.")
    return row, cfg, user
