"""Passkeys (WebAuthn): sign in with a fingerprint, face, device PIN or security key.

ProofOS stores only a public key. The browser signs a fresh challenge, and the signature covers the address the person was
really on, so a look-alike site gets nothing it could use. The device must also check the person (user verification), which
is why a passkey counts as two factors.

We ask for no attestation (proof of the device's make). Without it nobody vouches for the key in the registration but the
signed-in browser that sends it, so the browser's own decoding of the key is taken as it is and no CBOR is parsed here.
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import ipaddress
import json
import secrets
import struct
from urllib.parse import urlsplit

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, padding, rsa
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.models import Passkey, PasskeyChallenge, User

ES256, RS256, EDDSA = -7, -257, -8
CHALLENGE_MINUTES = 5
MAX_PER_PERSON = 10
USER_PRESENT, USER_VERIFIED, BACKED_UP, HAS_CREDENTIAL = 0x01, 0x04, 0x10, 0x40


class PasskeyError(Exception):
    """Something the person can read."""


def now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def unb64(text: str) -> bytes:
    try:
        return base64.b64decode(text + "=" * (-len(text) % 4), altchars=b"-_", validate=True)
    except ValueError as exc:
        raise PasskeyError("The passkey reply could not be read. Try again.") from exc


def site() -> tuple[str, str]:
    """(the name passkeys are bound to, the exact origin of the app), from WEB_URL."""
    parts = urlsplit(get_settings().web_url)
    return parts.hostname or "", f"{parts.scheme}://{parts.netloc}"


def available() -> bool:
    """Browsers allow passkeys only on a named https site, or on localhost."""
    host, origin = site()
    try:
        ipaddress.ip_address(host)
        return False
    except ValueError:
        return bool(host) and (origin.startswith("https://") or host == "localhost")


# ------------------------------------------------------------------ challenges
def new_challenge(db: Session, user_id: int | None) -> str:
    challenge = b64(secrets.token_bytes(32))
    db.query(PasskeyChallenge).filter(PasskeyChallenge.created_at < now() - dt.timedelta(minutes=CHALLENGE_MINUTES)).delete(synchronize_session=False)
    db.add(PasskeyChallenge(id=hashlib.sha256(challenge.encode()).hexdigest(), user_id=user_id, created_at=now()))
    db.commit()
    return challenge


def _use_challenge(db: Session, challenge: str, user_id: int | None) -> bool:
    """True once: deleting the row is what uses it up, so two replies at the same moment cannot both pass."""
    owner = PasskeyChallenge.user_id.is_(None) if user_id is None else PasskeyChallenge.user_id == user_id
    used = db.query(PasskeyChallenge).filter(PasskeyChallenge.id == hashlib.sha256(challenge.encode()).hexdigest(), owner,
                                             PasskeyChallenge.created_at > now() - dt.timedelta(minutes=CHALLENGE_MINUTES)).delete(synchronize_session=False)
    db.commit()
    return used == 1


def _check(db: Session, client_data: bytes, authenticator_data: bytes, kind: str, user_id: int | None) -> tuple[int, int]:
    """What registration and sign-in have in common. Returns (flags, signature count)."""
    host, origin = site()
    try:
        client = json.loads(client_data)
        challenge = str(client["challenge"])
    except (ValueError, KeyError, TypeError) as exc:
        raise PasskeyError("The passkey reply could not be read. Try again.") from exc
    if not _use_challenge(db, challenge, user_id):
        raise PasskeyError("This took too long or was already used. Try again.")
    if client.get("type") != kind or client.get("origin") != origin or client.get("crossOrigin"):
        raise PasskeyError(f"Passkeys work only on {origin}.")
    if len(authenticator_data) < 37 or not hmac.compare_digest(authenticator_data[:32], hashlib.sha256(host.encode()).digest()):
        raise PasskeyError(f"This passkey is not for {host}.")
    flags, count = struct.unpack(">BI", authenticator_data[32:37])
    if not flags & USER_PRESENT or not flags & USER_VERIFIED:
        raise PasskeyError("Your device did not check your fingerprint, face or PIN. Set one up on it, then try again.")
    return flags, count


# ------------------------------------------------------------------ adding one
def _load_key(der: bytes, algorithm: int):
    try:
        key = serialization.load_der_public_key(der)
    except Exception as exc:
        raise PasskeyError("This passkey uses a key ProofOS cannot read.") from exc
    fits = (algorithm == ES256 and isinstance(key, ec.EllipticCurvePublicKey) and isinstance(key.curve, ec.SECP256R1)
            or algorithm == RS256 and isinstance(key, rsa.RSAPublicKey) and 2048 <= key.key_size <= 4096
            or algorithm == EDDSA and isinstance(key, ed25519.Ed25519PublicKey))
    if not fits:
        raise PasskeyError("This passkey uses a kind of key ProofOS does not accept.")
    return key


def of(db: Session, user_id: int) -> list[Passkey]:
    return db.query(Passkey).filter(Passkey.user_id == user_id).order_by(Passkey.id).all()


def creation_options(db: Session, user: User) -> dict:
    mine = of(db, user.id)
    if len(mine) >= MAX_PER_PERSON:
        raise PasskeyError(f"You already have {MAX_PER_PERSON} passkeys. Remove one first.")
    host, _ = site()
    # The same handle for all of a person's passkeys, so a device replaces its old one. Random: it says nothing about them.
    handle = mine[0].user_handle if mine else b64(secrets.token_bytes(32))
    return {"rp": {"id": host, "name": "ProofOS"}, "user": {"id": handle, "name": user.email, "displayName": user.display_name or user.email},
            "challenge": new_challenge(db, user.id), "timeout": CHALLENGE_MINUTES * 60_000, "attestation": "none",
            "pubKeyCredParams": [{"type": "public-key", "alg": a} for a in (ES256, EDDSA, RS256)],
            "excludeCredentials": [{"type": "public-key", "id": p.credential_id} for p in mine],
            "authenticatorSelection": {"residentKey": "required", "requireResidentKey": True, "userVerification": "required"}}


def add(db: Session, user: User, credential_id: str, user_handle: str, client_data: str, authenticator_data: str, public_key: str, algorithm: int, name: str) -> Passkey:
    data = unb64(authenticator_data)
    flags, count = _check(db, unb64(client_data), data, "webauthn.create", user.id)
    raw_id = unb64(credential_id)
    size = struct.unpack(">H", data[53:55])[0] if len(data) >= 55 else 0
    if not flags & HAS_CREDENTIAL or not 16 <= size <= 1023 or data[55:55 + size] != raw_id:
        raise PasskeyError("The passkey reply could not be read. Try again.")
    der = unb64(public_key)
    _load_key(der, algorithm)
    if len(unb64(user_handle)) != 32:
        raise PasskeyError("The passkey reply could not be read. Try again.")
    db.query(User).filter(User.id == user.id).with_for_update().one()  # one at a time, or the limit could be passed
    mine = of(db, user.id)
    if len(mine) >= MAX_PER_PERSON:
        raise PasskeyError(f"You already have {MAX_PER_PERSON} passkeys. Remove one first.")
    if mine and mine[0].user_handle != user_handle:
        raise PasskeyError("The passkey reply could not be read. Try again.")
    row = Passkey(user_id=user.id, credential_id=b64(raw_id), user_handle=user_handle, public_key=b64(der), algorithm=algorithm, sign_count=count,
                  name=name.strip() or "Passkey", synced=bool(flags & BACKED_UP), created_at=now())
    db.add(row)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise PasskeyError("This passkey was already added.") from exc
    db.refresh(row)
    return row


# ------------------------------------------------------------------ signing in
def _signature_ok(row: Passkey, signature: bytes, signed: bytes) -> bool:
    key = _load_key(unb64(row.public_key), row.algorithm)
    try:
        if row.algorithm == ES256:
            key.verify(signature, signed, ec.ECDSA(hashes.SHA256()))
        elif row.algorithm == RS256:
            key.verify(signature, signed, padding.PKCS1v15(), hashes.SHA256())
        else:
            key.verify(signature, signed)
    except InvalidSignature:
        return False
    return True


def sign_in(db: Session, credential_id: str, client_data: str, authenticator_data: str, signature: str, user_handle: str) -> tuple[User, Passkey]:
    """The person a signed challenge belongs to. Whether they may come in is for the caller to decide."""
    client, data = unb64(client_data), unb64(authenticator_data)
    flags, count = _check(db, client, data, "webauthn.get", None)
    row = db.query(Passkey).filter(Passkey.credential_id == b64(unb64(credential_id))).first()
    # One answer for both, so nobody can find out which passkeys exist.
    if row is None or not _signature_ok(row, unb64(signature), data + hashlib.sha256(client).digest()) or not hmac.compare_digest(row.user_handle, user_handle):
        raise PasskeyError("ProofOS does not know this passkey. It may have been removed. Sign in another way.")
    # Devices that count their signatures must never go backwards: that means a copy of the key is in use. Synced ones send 0.
    not_backwards = Passkey.sign_count < count if count else Passkey.sign_count == 0
    moved = db.execute(update(Passkey).where(Passkey.id == row.id, not_backwards)
                       .values(sign_count=count, last_used_at=now(), synced=bool(flags & BACKED_UP)))
    db.commit()
    if moved.rowcount != 1:
        raise PasskeyError("This passkey looks copied, so it was refused. Sign in another way, then remove it and add a new one.")
    db.refresh(row)
    return db.get(User, row.user_id), row


def remove_all(db: Session, user_id: int) -> int:
    """The caller commits."""
    return db.query(Passkey).filter(Passkey.user_id == user_id).delete(synchronize_session=False)
