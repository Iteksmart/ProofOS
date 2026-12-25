"""Passkeys: add and remove your own, and sign in with one. See services/passkeys.py."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.proof import emit
from app.core.security import SlidingWindowLimiter, actor_of, decode_token, get_current_user, user_token, verify_password
from app.models.models import Passkey
from app.schemas.schemas import TokenOut
from app.services import passkeys, saml

router = APIRouter()
_sign_in_limiter = SlidingWindowLimiter(max_calls=60, window_seconds=300.0)  # options and answers, for everyone behind one address
_password_limiter = SlidingWindowLimiter(max_calls=8, window_seconds=300.0)
NOT_AVAILABLE = "Passkeys need ProofOS to run on a named https address."


class StartIn(BaseModel):
    password: str = Field(default="", max_length=512)


class NewPasskeyIn(BaseModel):
    id: str = Field(min_length=20, max_length=1400)
    user_handle: str = Field(min_length=40, max_length=64)
    client_data: str = Field(max_length=4000)
    authenticator_data: str = Field(max_length=8000)
    public_key: str = Field(max_length=2000)
    algorithm: int
    name: str = Field(default="", max_length=120)


class SignInIn(BaseModel):
    id: str = Field(min_length=20, max_length=1400)
    client_data: str = Field(max_length=4000)
    authenticator_data: str = Field(max_length=8000)
    signature: str = Field(max_length=2000)
    user_handle: str = Field(min_length=1, max_length=100)


def _out(p: Passkey) -> dict:
    return {"id": p.id, "name": p.name, "synced": p.synced, "created_at": p.created_at, "last_used_at": p.last_used_at}


def _method(request: Request) -> str:
    return decode_token(request.headers.get("authorization", "").split(" ")[-1].strip()).get("auth_method", "password")


def _usable(db: Session, user) -> None:
    if not passkeys.available():
        raise HTTPException(status_code=400, detail=NOT_AVAILABLE)
    if saml.must_use(db, user):
        raise HTTPException(status_code=403, detail="Your workspace signs in with single sign-on, so passkeys are not used here.")


@router.get("")
def list_mine(request: Request, db: Session = Depends(get_db), user=Depends(get_current_user)):
    return {"available": passkeys.available() and not saml.must_use(db, user), "needs_password": _method(request) == "password",
            "passkeys": [_out(p) for p in passkeys.of(db, user.id)]}


@router.post("/new")
def start_adding(payload: StartIn, request: Request, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """A passkey outlives this session, so someone at an unlocked computer must not be able to add theirs: a password
    session asks for the password again. People who came in with Google, single sign-on or a passkey may have none."""
    _usable(db, user)
    if _method(request) == "password":
        if not _password_limiter.allow(f"user:{user.id}"):
            raise HTTPException(status_code=429, detail="Too many tries. Wait a few minutes.")
        if not verify_password(payload.password, user.hashed_password):
            raise HTTPException(status_code=400, detail="That password is not right.")
    try:
        return passkeys.creation_options(db, user)
    except passkeys.PasskeyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("", status_code=201)
def add(payload: NewPasskeyIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _usable(db, user)
    try:
        row = passkeys.add(db, user, payload.id, payload.user_handle, payload.client_data, payload.authenticator_data, payload.public_key, payload.algorithm, payload.name)
    except passkeys.PasskeyError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    emit(db, "auth.passkey.added", {"user_id": user.id, "passkey": row.id, "name": row.name}, actor_of(user), {"org_id": user.org_id}, {"reason": "added by the account holder"})
    return _out(row)


@router.delete("/{passkey_id}")
def remove(passkey_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    row = db.query(Passkey).filter(Passkey.id == passkey_id, Passkey.user_id == user.id).first()
    if row is None:
        raise HTTPException(status_code=404, detail="passkey not found")
    name = row.name
    db.delete(row)
    db.commit()
    emit(db, "auth.passkey.removed", {"user_id": user.id, "passkey": passkey_id, "name": name}, actor_of(user), {"org_id": user.org_id}, {"reason": "removed by the account holder"})
    return {"removed": True}


def _limit(request: Request) -> None:
    if not passkeys.available():
        raise HTTPException(status_code=400, detail=NOT_AVAILABLE)
    if not _sign_in_limiter.allow(request.client.host if request.client else "unknown"):
        raise HTTPException(status_code=429, detail="Too many sign-in attempts. Try again in a few minutes.")


@router.post("/sign-in/start")
def start_sign_in(request: Request, db: Session = Depends(get_db)):
    """The same for everyone: the device knows whose passkeys it holds, so no email is asked for and none is revealed."""
    _limit(request)
    return {"challenge": passkeys.new_challenge(db, None), "rpId": passkeys.site()[0], "userVerification": "required",
            "timeout": passkeys.CHALLENGE_MINUTES * 60_000, "allowCredentials": []}


@router.post("/sign-in", response_model=TokenOut)
def sign_in(payload: SignInIn, request: Request, db: Session = Depends(get_db)):
    _limit(request)
    try:
        user, row = passkeys.sign_in(db, payload.id, payload.client_data, payload.authenticator_data, payload.signature, payload.user_handle)
    except passkeys.PasskeyError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    if user is None or user.disabled_at is not None:
        raise HTTPException(status_code=403, detail="This account is turned off. Ask your administrator.")
    if saml.must_use(db, user):
        raise HTTPException(status_code=403, detail="Your workspace signs in with single sign-on. Choose Continue with single sign-on.")
    emit(db, "auth.passkey", {"email": user.email, "passkey": row.id}, actor_of(user), {"org_id": user.org_id}, {"reason": "passkey sign-in"})
    return {"access_token": user_token(user, "passkey"), "token_type": "bearer"}
