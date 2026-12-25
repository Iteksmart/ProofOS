"""SCIM 2.0 endpoints for the identity provider, and the administrator's screen that connects it."""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_db
from app.core.proof import emit
from app.core.security import SlidingWindowLimiter, actor_of, get_current_user
from app.core.workspace import bind
from app.models.models import Org, ScimConnection, ScimGroup, ScimGroupMember, User
from app.services import plans, scim
from app.services.scim import ScimError

router = APIRouter()
wrong_key_limiter = SlidingWindowLimiter(max_calls=30, window_seconds=600.0)
request_limiter = SlidingWindowLimiter(max_calls=1200, window_seconds=60.0)  # a first sync sends many in a row


class ScimResponse(JSONResponse):
    media_type = "application/scim+json"


def scim_error(_request: Request, exc: ScimError) -> ScimResponse:
    body = {"schemas": ["urn:ietf:params:scim:api:messages:2.0:Error"], "status": str(exc.status), "detail": exc.detail}
    return ScimResponse({**body, "scimType": exc.kind} if exc.kind else body, status_code=exc.status,
                        headers={"WWW-Authenticate": "Bearer"} if exc.status == 401 else None)


# ------------------------------------------------------------------ for the administrator
class ConnectionIn(BaseModel):
    default_role: str = Field(default="viewer", pattern="^(viewer|auditor|engineer|manager)$")


class GroupRoleIn(BaseModel):
    role: str = Field(pattern="^(admin|manager|engineer|auditor|viewer|)$")


def _admin(db: Session = Depends(get_db), user=Depends(get_current_user)):
    if user.role != "admin":  # whoever controls provisioning controls who has access
        raise HTTPException(status_code=403, detail="Only an administrator can manage provisioning.")
    return user


def _connection(db: Session, org_id: int) -> ScimConnection:
    conn = db.query(ScimConnection).filter(ScimConnection.org_id == org_id).first()
    if conn is None:
        raise HTTPException(status_code=404, detail="No identity provider is connected.")
    return conn


@router.get("/connection")
def get_connection(db: Session = Depends(get_db), user=Depends(_admin)):
    available = plans.includes(plans.org_plan(db, user.org_id), "sso")
    conn = db.query(ScimConnection).filter(ScimConnection.org_id == user.org_id).first()
    if conn is None:
        return {"connected": False, "available": available}
    counts = dict(db.query(ScimGroupMember.group_id, func.count()).group_by(ScimGroupMember.group_id).join(
        ScimGroup, ScimGroup.id == ScimGroupMember.group_id).filter(ScimGroup.org_id == user.org_id).all())
    managed = db.query(User).filter(User.org_id == user.org_id, User.removed_at.is_(None), User.scim_state.in_(("active", "off"))).count()
    return {"connected": True, "available": available, "default_role": conn.default_role, "created_at": conn.created_at, "created_by": conn.created_by,
            "last_used_at": conn.last_used_at, "problem": conn.problem, "problem_at": conn.problem_at, "people": managed,
            "groups": [{"id": g.id, "name": g.display_name, "role": g.role, "members": counts.get(g.id, 0)}
                       for g in db.query(ScimGroup).filter(ScimGroup.org_id == user.org_id).order_by(ScimGroup.display_name)]}


@router.post("/connection", status_code=201)
def create_connection(payload: ConnectionIn, db: Session = Depends(get_db), user=Depends(_admin)):
    """Connect an identity provider, or replace its key; the old key stops working at once."""
    plans.require(db, user.org_id, "sso")
    if db.get(Org, user.org_id).kind == "home":
        raise HTTPException(status_code=400, detail="Provisioning is for business workspaces.")
    replaced = db.query(ScimConnection).filter(ScimConnection.org_id == user.org_id).first() is not None
    conn, key = scim.connect(db, user.org_id, payload.default_role, user.email)
    emit(db, "scim.key.replaced" if replaced else "scim.connected", {"default_role": conn.default_role}, actor_of(user), {"org_id": user.org_id},
         {"reason": "identity provider provisioning"})
    return {"key": key, "replaced": replaced}


@router.patch("/connection")
def change_connection(payload: ConnectionIn, db: Session = Depends(get_db), user=Depends(_admin)):
    conn = _connection(db, user.org_id)
    before, conn.default_role = conn.default_role, payload.default_role
    db.commit()
    emit(db, "scim.default_role.changed", {"from": before, "to": conn.default_role}, actor_of(user), {"org_id": user.org_id}, {"reason": "role for people added from now on"})
    return {"default_role": conn.default_role}


@router.delete("/connection/problem")
def clear_problem(db: Session = Depends(get_db), user=Depends(_admin)):
    conn = _connection(db, user.org_id)
    conn.problem, conn.problem_at = "", None
    db.commit()
    return {"ok": True}


@router.delete("/connection")
def delete_connection(db: Session = Depends(get_db), user=Depends(_admin)):
    scim.disconnect(db, _connection(db, user.org_id))
    emit(db, "scim.disconnected", {}, actor_of(user), {"org_id": user.org_id}, {"reason": "people keep their current access"})
    return {"connected": False}


@router.patch("/connection/groups/{group_id}")
def set_group_role(group_id: int, payload: GroupRoleIn, db: Session = Depends(get_db), user=Depends(_admin)):
    conn = _connection(db, user.org_id)
    g = db.query(ScimGroup).filter(ScimGroup.id == group_id, ScimGroup.org_id == user.org_id).first()
    if g is None:
        raise HTTPException(status_code=404, detail="group not found")
    members = {i for (i,) in db.query(ScimGroupMember.user_id).filter(ScimGroupMember.group_id == g.id)}
    if user.id in members and payload.role != "admin":
        others = [r for (r,) in db.query(ScimGroup.role).join(ScimGroupMember, ScimGroupMember.group_id == ScimGroup.id).filter(
            ScimGroupMember.user_id == user.id, ScimGroup.id != g.id)]
        if "admin" not in others and (payload.role or user.role_from_groups):
            raise HTTPException(status_code=400, detail="You are in this group, so this would take away your own administrator role. Ask another admin.")
    before, g.role = g.role, payload.role
    db.commit()
    emit(db, "scim.group.role", {"group": g.display_name, "from": before, "to": g.role, "members": len(members)}, actor_of(user), {"org_id": user.org_id},
         {"reason": "role given by an identity provider group"})
    scim.sync_roles(db, conn, members)
    return {"id": g.id, "role": g.role, "members": len(members)}


# ------------------------------------------------------------------ for the identity provider
def _provider(request: Request, db: Session = Depends(get_db)) -> ScimConnection:
    address = request.client.host if request.client else "unknown"
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    conn = scim.by_token(db, token.strip()) if scheme.lower() == "bearer" else None
    if conn is None:
        if not wrong_key_limiter.allow(address):
            raise ScimError(429, "too many wrong keys, try again later")
        raise ScimError(401, "invalid provisioning key")
    if not request_limiter.allow(str(conn.org_id)):
        raise ScimError(429, "too many requests, try again in a minute")
    bind(db, conn.org_id)
    return conn


async def _body(request: Request) -> dict:
    try:
        body = json.loads(await request.body())
    except ValueError as exc:
        raise ScimError(400, "the request is not valid JSON", "invalidSyntax") from exc
    if not isinstance(body, dict):
        raise ScimError(400, "expected a JSON object", "invalidSyntax")
    return body


def _base() -> str:
    return get_settings().web_url.rstrip("/") + "/v1/scim/v2"


def _list(query, out, start: int, count: int) -> ScimResponse:
    start, count = max(1, start), max(0, min(count, scim.PAGE))
    rows = query.offset(start - 1).limit(count).all() if count else []
    return ScimResponse({"schemas": ["urn:ietf:params:scim:api:messages:2.0:ListResponse"], "totalResults": query.order_by(None).count(),
                         "startIndex": start, "itemsPerPage": len(rows), "Resources": [out(r) for r in rows]})


@router.get("/v2/Users")
def list_users(filter: str = Query("", max_length=1000), startIndex: int = 1, count: int = 100, db: Session = Depends(get_db), conn=Depends(_provider)):  # noqa: A002, N803
    return _list(scim.users(db, conn, scim.filter_terms(filter)), lambda u: scim.user_out(db, u, _base()), startIndex, count)


@router.post("/v2/Users")
def create_user(body: dict = Depends(_body), db: Session = Depends(get_db), conn=Depends(_provider)):
    if not plans.includes(plans.org_plan(db, conn.org_id), "sso"):  # changes and leavers still sync on every plan
        raise ScimError(403, "this workspace's plan does not include provisioning new people")
    out = scim.user_out(db, scim.create_user(db, conn, body), _base())
    return ScimResponse(out, status_code=201, headers={"Location": out["meta"]["location"]})


@router.get("/v2/Users/{user_id}")
def read_user(user_id: str, db: Session = Depends(get_db), conn=Depends(_provider)):
    return ScimResponse(scim.user_out(db, scim.user(db, conn, user_id), _base()))


@router.put("/v2/Users/{user_id}")
def replace_user(user_id: str, body: dict = Depends(_body), db: Session = Depends(get_db), conn=Depends(_provider)):
    person = scim.user(db, conn, user_id)
    scim.put_user(db, conn, person, body)
    return ScimResponse(scim.user_out(db, person, _base()))


@router.patch("/v2/Users/{user_id}")
def patch_user(user_id: str, body: dict = Depends(_body), db: Session = Depends(get_db), conn=Depends(_provider)):
    person = scim.user(db, conn, user_id)
    scim.patch_user(db, conn, person, body)
    return ScimResponse(scim.user_out(db, person, _base()))


@router.delete("/v2/Users/{user_id}", status_code=204)
def delete_user(user_id: str, db: Session = Depends(get_db), conn=Depends(_provider)):
    scim.delete_user(db, conn, scim.user(db, conn, user_id))
    return Response(status_code=204)


def _with_members(excluded: str) -> bool:
    return "members" not in {a.strip().lower() for a in excluded.split(",")}


@router.get("/v2/Groups")
def list_groups(filter: str = Query("", max_length=1000), startIndex: int = 1, count: int = 100, excludedAttributes: str = "",  # noqa: A002, N803
                db: Session = Depends(get_db), conn=Depends(_provider)):
    return _list(scim.groups(db, conn, scim.filter_terms(filter)), lambda g: scim.group_out(db, g, _base(), _with_members(excludedAttributes)), startIndex, count)


@router.post("/v2/Groups")
def create_group(body: dict = Depends(_body), db: Session = Depends(get_db), conn=Depends(_provider)):
    out = scim.group_out(db, scim.create_group(db, conn, body), _base())
    return ScimResponse(out, status_code=201, headers={"Location": out["meta"]["location"]})


@router.get("/v2/Groups/{group_id}")
def read_group(group_id: str, excludedAttributes: str = "", db: Session = Depends(get_db), conn=Depends(_provider)):  # noqa: N803
    return ScimResponse(scim.group_out(db, scim.group(db, conn, group_id), _base(), _with_members(excludedAttributes)))


@router.put("/v2/Groups/{group_id}")
def replace_group(group_id: str, body: dict = Depends(_body), db: Session = Depends(get_db), conn=Depends(_provider)):
    g = scim.group(db, conn, group_id)
    scim.put_group(db, conn, g, body)
    return ScimResponse(scim.group_out(db, g, _base()))


@router.patch("/v2/Groups/{group_id}")
def patch_group(group_id: str, body: dict = Depends(_body), db: Session = Depends(get_db), conn=Depends(_provider)):
    g = scim.group(db, conn, group_id)
    scim.patch_group(db, conn, g, body)
    return ScimResponse(scim.group_out(db, g, _base()))


@router.delete("/v2/Groups/{group_id}", status_code=204)
def delete_group(group_id: str, db: Session = Depends(get_db), conn=Depends(_provider)):
    scim.delete_group(db, conn, scim.group(db, conn, group_id))
    return Response(status_code=204)


# What this server can do, for identity providers that ask first.
def _attribute(name: str, kind: str = "string", **more) -> dict:
    return {"name": name, "type": kind, "multiValued": False, "required": False, "caseExact": False, "mutability": "readWrite",
            "returned": "default", "uniqueness": "none", **more}


SCHEMAS = {
    scim.USER_URN: ("User", [
        _attribute("userName", required=True, uniqueness="server", description="The email address the person signs in with"),
        _attribute("displayName"), _attribute("active", "boolean"),
        _attribute("name", "complex", subAttributes=[_attribute("givenName"), _attribute("familyName")]),
        _attribute("emails", "complex", multiValued=True, mutability="readOnly", subAttributes=[_attribute("value"), _attribute("type"), _attribute("primary", "boolean")]),
        _attribute("groups", "complex", multiValued=True, mutability="readOnly", subAttributes=[_attribute("value"), _attribute("display")])]),
    scim.GROUP_URN: ("Group", [
        _attribute("displayName", required=True, uniqueness="server"),
        _attribute("members", "complex", multiValued=True, subAttributes=[_attribute("value", mutability="immutable"), _attribute("display", mutability="readOnly")])]),
}


def _schema(urn: str) -> dict:
    name, attributes = SCHEMAS[urn]
    return {"schemas": ["urn:ietf:params:scim:schemas:core:2.0:Schema"], "id": urn, "name": name, "attributes": attributes,
            "meta": {"resourceType": "Schema", "location": f"{_base()}/Schemas/{urn}"}}


def _resource_type(urn: str) -> dict:
    name = SCHEMAS[urn][0]
    return {"schemas": ["urn:ietf:params:scim:schemas:core:2.0:ResourceType"], "id": name, "name": name, "endpoint": f"/{name}s", "schema": urn,
            "meta": {"resourceType": "ResourceType", "location": f"{_base()}/ResourceTypes/{name}"}}


def _all(items: list) -> ScimResponse:
    return ScimResponse({"schemas": ["urn:ietf:params:scim:api:messages:2.0:ListResponse"], "totalResults": len(items), "startIndex": 1,
                         "itemsPerPage": len(items), "Resources": items})


@router.get("/v2/ServiceProviderConfig")
def service_provider_config(conn=Depends(_provider)):
    no = {"supported": False}
    return ScimResponse({"schemas": ["urn:ietf:params:scim:schemas:core:2.0:ServiceProviderConfig"], "patch": {"supported": True},
                         "bulk": {**no, "maxOperations": 0, "maxPayloadSize": 0}, "filter": {"supported": True, "maxResults": scim.PAGE},
                         "changePassword": no, "sort": no, "etag": no,
                         "authenticationSchemes": [{"type": "oauthbearertoken", "name": "Bearer key", "description": "The key shown once in ProofOS under Admin", "primary": True}],
                         "meta": {"resourceType": "ServiceProviderConfig", "location": f"{_base()}/ServiceProviderConfig"}})


@router.get("/v2/Schemas")
def schemas(conn=Depends(_provider)):
    return _all([_schema(urn) for urn in SCHEMAS])


@router.get("/v2/Schemas/{urn}")
def schema(urn: str, conn=Depends(_provider)):
    if urn not in SCHEMAS:
        raise ScimError(404, "no such schema")
    return ScimResponse(_schema(urn))


@router.get("/v2/ResourceTypes")
def resource_types(conn=Depends(_provider)):
    return _all([_resource_type(urn) for urn in SCHEMAS])


@router.get("/v2/ResourceTypes/{name}")
def resource_type(name: str, conn=Depends(_provider)):
    urn = next((u for u, (n, _) in SCHEMAS.items() if n == name), None)
    if urn is None:
        raise ScimError(404, "no such resource type")
    return ScimResponse(_resource_type(urn))
