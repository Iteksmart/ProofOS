from __future__ import annotations

import hashlib
import hmac
import re
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone

import bcrypt
from fastapi import Depends, HTTPException, Request
import jwt
from jwt import PyJWTError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_db
from app.core.workspace import bind

settings = get_settings()


def hash_password(raw: str) -> str:
    return bcrypt.hashpw(raw.encode(), bcrypt.gensalt()).decode()


def verify_password(raw: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(raw.encode(), hashed.encode())
    except (ValueError, TypeError):
        return False


def create_access_token(subject: str, extra: dict | None = None) -> str:
    payload = {
        "sub": subject,
        "exp": datetime.now(timezone.utc) + timedelta(minutes=settings.jwt_expire_minutes),
    }
    if extra:
        payload.update(extra)
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algo)


def decode_token(token: str) -> dict:
    return jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algo])


def session_ok(user, claims: dict) -> bool:
    """False once the person was turned off or removed, or their sessions were ended after this token was issued."""
    return user is not None and user.disabled_at is None and int(claims.get("sv") or 0) == int(user.session_epoch or 0)


def user_token(user, auth_method: str) -> str:
    """The only way to sign a person in: the token is tied to their current session number."""
    return create_access_token(str(user.id), {"email": user.email, "role": user.role, "org_id": user.org_id,
                                              "auth_method": auth_method, "sv": int(user.session_epoch or 0)})


def _password_version(user) -> str:
    return hmac.new(
        settings.jwt_secret.encode(), user.hashed_password.encode(), hashlib.sha256
    ).hexdigest()


def create_password_reset_token(user) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user.id),
        "purpose": "password_reset",
        "password_version": _password_version(user),
        "iat": now,
        "exp": now + timedelta(minutes=20),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algo)


def verify_password_reset_token(token: str, user) -> bool:
    try:
        claims = decode_token(token)
    except PyJWTError:
        return False
    return (
        claims.get("purpose") == "password_reset"
        and claims.get("sub") == str(user.id)
        and hmac.compare_digest(str(claims.get("password_version", "")), _password_version(user))
    )


def _bearer_token(request: Request) -> str | None:
    auth = request.headers.get("authorization") or request.headers.get("Authorization")
    if not auth:
        return None
    if auth.lower().startswith("bearer "):
        return auth.split(" ", 1)[1].strip()
    return auth.strip()


# Viewers and auditors are read-only. They may only send these: their own sign-in and notifications, questions and
# simulations that change nothing, asking for access, and the two actions that check a scoped access grant themselves.
READ_ONLY_ROLES = {"viewer", "auditor"}
_READ_ONLY_MAY = re.compile(
    r"^/v1/(auth/password|auth/mfa/(setup|enable|disable)|auth/passkeys(/.+)?|push/.+|access|vybe/ask(/stream)?|automations/simulate|continuum/what-if|audits/run|devices/\d+/command|secrets/\d+/reveal)$")


def _refuse_read_only(user, request: Request) -> None:
    if user.role in READ_ONLY_ROLES and request.method not in {"GET", "HEAD", "OPTIONS"} and not _READ_ONLY_MAY.match(request.url.path):
        raise HTTPException(status_code=403, detail="Your role is read-only. Ask an administrator for access.")


# While a workspace requires multi-factor sign-in, a password session that has not set it up may only do that.
_BEFORE_MFA = re.compile(r"^/v1/auth/(mfa(/setup|/enable)?|password)$")


def _require_second_factor(user, claims: dict, request: Request, db: Session) -> None:
    if user.totp_enabled or claims.get("auth_method", "password") != "password" or _BEFORE_MFA.match(request.url.path):
        return
    from app.models.models import Org

    org = db.get(Org, user.org_id)
    if org is not None and org.require_mfa:
        raise HTTPException(status_code=403, detail="Your workspace requires multi-factor sign-in. Set it up to continue.")


def get_current_user(request: Request, db: Session = Depends(get_db)):
    """Require a valid JWT. Returns User or raises 401."""
    token = _bearer_token(request)
    if not token:
        raise HTTPException(status_code=401, detail="Missing Authorization: Bearer <token>")
    try:
        claims = decode_token(token)
    except PyJWTError:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    sub = claims.get("sub")
    if not sub or claims.get("purpose"):
        raise HTTPException(status_code=401, detail="Invalid token payload")

    from app.models.models import User

    user = db.query(User).filter(User.id == int(sub) if str(sub).isdigit() else sub).first() if str(sub).isdigit() else None
    if user is None and str(sub).isdigit():
        raise HTTPException(status_code=401, detail="User not found")
    if user is None:
        # Fallback: token subject may be email in legacy clients
        user = db.query(User).filter(User.email == str(sub)).first()
    if user is None:
        raise HTTPException(status_code=401, detail="User not found")
    if not session_ok(user, claims):
        raise HTTPException(status_code=401, detail="Your session has ended. Sign in again.")
    bind(db, user.org_id)
    request.state.org_id = user.org_id
    _require_second_factor(user, claims, request, db)
    _refuse_read_only(user, request)
    return user


def get_optional_user(request: Request, db: Session = Depends(get_db)):
    token = _bearer_token(request)
    if not token:
        return None
    try:
        claims = decode_token(token)
    except PyJWTError:
        return None
    sub = claims.get("sub")
    if not sub or not str(sub).isdigit():
        return None
    from app.models.models import User

    user = db.query(User).filter(User.id == int(sub)).first()
    return user if session_ok(user, claims) else None


def require_role(*roles: str):
    def _guard(user=Depends(get_current_user)):
        if user.role not in roles:
            raise HTTPException(status_code=403, detail=f"Requires role: {', '.join(roles)}")
        return user

    return _guard


def actor_of(user) -> dict:
    return {
        "actor_id": user.id,
        "actor_type": "user",
        "email": user.email,
        "role": user.role,
    }


def agent_actor(device_id: int) -> dict:
    return {"actor_id": f"agent:{device_id}", "actor_type": "agent"}


def _agent_token_from_request(request: Request) -> str | None:
    provided = request.headers.get("X-Agent-Token")
    if provided:
        return provided.strip()
    return _bearer_token(request)


def verify_agent(request: Request, db: Session, device_id: int | None = None) -> None:
    """Authenticate an agent call with that device's own secret. There is no shared token; anything else fails closed."""
    from app.models.models import Device

    presented = _agent_token_from_request(request)
    dev = db.get(Device, device_id) if device_id is not None else None
    if dev is None or not dev.secret_hash or not presented or not hmac.compare_digest(hashlib.sha256(presented.encode()).hexdigest(), dev.secret_hash):
        raise HTTPException(status_code=401, detail="invalid device token")
    bind(db, dev.org_id)
    request.state.org_id = dev.org_id



def require_agent(request: Request, db: Session = Depends(get_db)) -> None:
    """Dependency for agent endpoints; resolves device_id from path or query."""
    raw = request.path_params.get("device_id") or request.query_params.get("device_id")
    device_id: int | None = None
    if raw is not None:
        try:
            device_id = int(raw)
        except (TypeError, ValueError):
            device_id = None
    verify_agent(request, db, device_id)


class SlidingWindowLimiter:
    """Sliding-window rate limiter: shared through Redis when the push backend is on, else in-process."""

    def __init__(self, max_calls: int, window_seconds: float) -> None:
        import sys

        caller = sys._getframe(1)  # stable across processes: the module and line that defined this limiter
        self.name = f"{caller.f_globals.get('__name__', '?')}:{caller.f_lineno}"
        self.max_calls = max_calls
        self.window = window_seconds
        self._hits: dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        from app.services import push_bridge

        if push_bridge.enabled():
            shared = self._allow_shared(push_bridge.client(), key)
            if shared is not None:
                return shared
        now = time.monotonic()
        with self._lock:
            q = self._hits[key]
            while q and now - q[0] > self.window:
                q.popleft()
            if len(q) >= self.max_calls:
                return False
            q.append(now)
            return True


    def _allow_shared(self, client, key: str) -> bool | None:
        """Sliding window in a Redis sorted set, shared by every API process. None if Redis is unreachable."""
        import uuid

        name = f"proofos:rate:{self.name}:{key}"
        now = time.time()
        try:
            pipe = client.pipeline()
            pipe.zremrangebyscore(name, 0, now - self.window)
            pipe.zadd(name, {uuid.uuid4().hex: now})
            pipe.zcard(name)
            pipe.expire(name, int(self.window) + 1)
            count = pipe.execute()[2]
            return count <= self.max_calls
        except Exception:  # noqa: BLE001 - fall back to the in-process window
            return None


login_limiter = SlidingWindowLimiter(max_calls=10, window_seconds=60.0)
password_reset_limiter = SlidingWindowLimiter(max_calls=5, window_seconds=900.0)
enroll_limiter = SlidingWindowLimiter(max_calls=600, window_seconds=60.0)  # a whole office enrolling behind one address
enroll_failure_limiter = SlidingWindowLimiter(max_calls=20, window_seconds=600.0)  # wrong keys: guessing is cut off fast


def _login_rate_limit_key(request: Request) -> str:
    # Trust only the peer address resolved by the ASGI server. Raw
    # X-Forwarded-For is user-controlled unless a trusted proxy has parsed it;
    # using it directly lets an attacker rotate header values to bypass limits.
    return request.client.host if request.client else "unknown"


def rate_limit_login(request: Request) -> None:
    key = _login_rate_limit_key(request)
    if not login_limiter.allow(key):
        raise HTTPException(status_code=429, detail="too many login attempts, try again later")


def rate_limit_password_reset(request: Request) -> None:
    key = _login_rate_limit_key(request)
    if not password_reset_limiter.allow(key):
        raise HTTPException(status_code=429, detail="too many password reset attempts, try again later")


def rate_limit_enroll(request: Request) -> None:
    if not enroll_limiter.allow(_login_rate_limit_key(request)):
        raise HTTPException(status_code=429, detail="too many enrollments from this address, try again in a minute")
