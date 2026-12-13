"""Authenticator-app codes (TOTP, RFC 6238: SHA-1, 6 digits, 30 seconds) and one-time recovery codes."""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote

STEP = 30


def new_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def code_at(secret: str, step: int) -> str:
    key = base64.b32decode(secret + "=" * (-len(secret) % 8))
    mac = hmac.new(key, struct.pack(">Q", step), hashlib.sha1).digest()
    at = mac[-1] & 0x0F
    return f"{(struct.unpack('>I', mac[at:at + 4])[0] & 0x7FFFFFFF) % 1_000_000:06d}"


def match(secret: str, code: str, last_step: int, now: float | None = None) -> int | None:
    """The time step this code belongs to (one step of clock drift either way), or None. A used step is not accepted again."""
    current = int((time.time() if now is None else now) // STEP)
    for step in (current - 1, current, current + 1):
        if step > last_step and hmac.compare_digest(code_at(secret, step), code):
            return step
    return None


def uri(secret: str, email: str) -> str:
    return f"otpauth://totp/ProofOS:{quote(email)}?secret={secret}&issuer=ProofOS"


def new_recovery_codes(n: int = 8) -> list[str]:
    return [f"{secrets.token_hex(3)}-{secrets.token_hex(3)}" for _ in range(n)]


def digest(recovery_code: str) -> str:
    return hashlib.sha256(recovery_code.strip().lower().encode()).hexdigest()
