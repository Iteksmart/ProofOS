"""SCIM 2.0 (RFC 7643/7644): a workspace's identity provider adds people, changes their role through groups, and turns
them off when they leave.

Rules that keep a mistake at the identity provider from doing harm here:
- the last active administrator is never turned off or demoted;
- someone an administrator turned off by hand stays off until an administrator turns them on;
- a SCIM delete turns the account off. Only an administrator can remove a person for good.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import os
import re
import secrets

from email_validator import EmailNotValidError, validate_email
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.proof import emit
from app.core.security import hash_password
from app.core.workspace import whole_platform
from app.models.models import Org, ScimConnection, ScimGroup, ScimGroupMember, Ticket, User
from app.services import people

ROLES = ("viewer", "auditor", "engineer", "manager", "admin")  # least to most
WHO = {"actor_id": "scim", "actor_type": "integration"}
BY = "identity provider"
USER_URN = "urn:ietf:params:scim:schemas:core:2.0:User"
GROUP_URN = "urn:ietf:params:scim:schemas:core:2.0:Group"
PAGE = 200
HIDDEN = ("deleted", "gone")  # deleted at the identity provider, so it no longer sees them


class ScimError(Exception):
    def __init__(self, status: int, detail: str, kind: str = ""):
        super().__init__(detail)
        self.status, self.detail, self.kind = status, detail, kind


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


# ------------------------------------------------------------------ the connection (managed by an administrator)
def connect(db: Session, org_id: int, default_role: str, by: str) -> tuple[ScimConnection, str]:
    """Create the connection, or replace its key. The key is shown once; only its hash is stored."""
    key = "pscim_" + secrets.token_urlsafe(40)
    conn = db.query(ScimConnection).filter(ScimConnection.org_id == org_id).first()
    if conn is None:
        conn = ScimConnection(org_id=org_id)
        db.add(conn)
    conn.token_sha256, conn.created_at, conn.created_by = hashlib.sha256(key.encode()).hexdigest(), _now(), by
    conn.default_role, conn.last_used_at, conn.problem, conn.problem_at = default_role, None, "", None
    db.commit()
    return conn, key


def disconnect(db: Session, conn: ScimConnection) -> None:
    """People keep the access they have now; administrators manage them by hand again."""
    ids = [i for (i,) in db.query(ScimGroup.id).filter(ScimGroup.org_id == conn.org_id)]
    db.query(ScimGroupMember).filter(ScimGroupMember.group_id.in_(ids)).delete(synchronize_session=False)
    db.query(ScimGroup).filter(ScimGroup.org_id == conn.org_id).delete(synchronize_session=False)
    db.query(User).filter(User.org_id == conn.org_id).update(
        {User.scim_state: "", User.scim_external_id: "", User.role_from_groups: False}, synchronize_session=False)
    db.delete(conn)
    db.commit()


def by_token(db: Session, token: str) -> ScimConnection | None:
    if not token.startswith("pscim_"):
        return None
    conn = db.query(ScimConnection).filter(ScimConnection.token_sha256 == hashlib.sha256(token.encode()).hexdigest()).first()
    if conn:
        used = conn.last_used_at
        if used is None or _now() - (used if used.tzinfo else used.replace(tzinfo=dt.timezone.utc)) > dt.timedelta(minutes=1):
            conn.last_used_at = _now()
            db.commit()
    return conn


def _refuse(db: Session, conn: ScimConnection, status: int, detail: str, kind: str = "") -> ScimError:
    """An error for the identity provider that the administrator should also see in ProofOS."""
    db.rollback()
    _note(db, conn, detail)
    return ScimError(status, detail, kind)


def _note(db: Session, conn: ScimConnection, detail: str) -> None:
    conn.problem, conn.problem_at = detail[:500], _now()
    db.commit()


def _lock(db: Session, conn: ScimConnection) -> None:
    """The same lock the administrator's screen takes, so both cannot remove the last administrator at once."""
    db.query(Org).filter(Org.id == conn.org_id).with_for_update().one()


def _last_admin(db: Session, user: User) -> bool:
    return user.role == "admin" and user.disabled_at is None and not db.query(User.id).filter(
        User.org_id == user.org_id, User.id != user.id, User.role == "admin", User.disabled_at.is_(None)).first()


# ------------------------------------------------------------------ reading what identity providers send
def _flag(value) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.lower() in ("true", "false"):  # Entra ID sends "True" and "False"
        return value.lower() == "true"
    raise ScimError(400, "active must be true or false", "invalidValue")


def _text(value, limit: int) -> str:
    if value is None:
        return ""
    if not isinstance(value, (str, int)) or isinstance(value, bool):
        raise ScimError(400, "expected text", "invalidValue")
    return str(value).strip()[:limit]


def _bare(path: str) -> str:
    """The attribute without its schema prefix, in lower case (SCIM names ignore case)."""
    return re.sub(r"^urn:[\w:.\-]+:(user|group):", "", path.strip().lower())


def _take(changes: dict, key: str, value) -> None:
    """Note one user attribute. Attributes ProofOS does not keep (phone, department, ...) are accepted and ignored."""
    key = _bare(key)
    if key == "active":
        changes["active"] = _flag(value)
    elif key == "username":
        changes["email"] = _email(value)
    elif key == "externalid":
        changes["scim_external_id"] = _text(value, 255)
    elif key == "displayname":
        changes["display_name"] = _text(value, 255)
    elif key == "name.givenname":
        changes["given_name"] = _text(value, 120)
    elif key == "name.familyname":
        changes["family_name"] = _text(value, 120)
    elif key == "name" and isinstance(value, dict):
        for part, text in value.items():
            _take(changes, f"name.{part}", text)


def _email(value) -> str:
    try:
        return validate_email(str(value or "").strip(), check_deliverability=False, test_environment=True).normalized.lower()
    except EmailNotValidError as exc:
        raise ScimError(400, "userName must be the person's email address", "invalidValue") from exc


def _operations(body: dict) -> list[tuple[str, str, object]]:
    found = next((v for k, v in body.items() if k.lower() == "operations"), None)
    if not isinstance(found, list) or not found:
        raise ScimError(400, "Operations is missing", "invalidSyntax")
    out = []
    for item in found:
        if not isinstance(item, dict):
            raise ScimError(400, "each operation must be an object", "invalidSyntax")
        item = {k.lower(): v for k, v in item.items()}
        op, path = str(item.get("op", "")).lower(), item.get("path") or ""
        if op not in ("add", "replace", "remove") or not isinstance(path, str):
            raise ScimError(400, "op must be add, replace or remove", "invalidSyntax")
        if not path and (op == "remove" or not isinstance(item.get("value"), dict)):
            raise ScimError(400, "this operation needs a path", "noTarget")
        out.append((op, path, item.get("value")))
    return out


_TERM = re.compile(r'\s*([A-Za-z][\w:.\-]*)\s+eq\s+"((?:[^"\\]|\\.)*)"\s*(and\b|$)', re.I)


def filter_terms(text: str) -> list[tuple[str, str]]:
    """`a eq "x" and b eq "y"`: the filters Entra ID, Okta and others use to look people and groups up."""
    text = re.sub(r'emails\[type eq "\w+"\]\.value', "emails.value", text.strip(), flags=re.I)
    terms, at = [], 0
    while at < len(text):
        m = _TERM.match(text, at)
        if not m or (m[3] and m.end() >= len(text)):
            raise ScimError(400, 'only filters like: userName eq "a@example.com" are supported', "invalidFilter")
        terms.append((_bare(m[1]), re.sub(r"\\(.)", r"\1", m[2])))
        at = m.end()
    return terms


def _number(text: str) -> int:
    return int(text) if re.fullmatch(r"\d{1,9}", text) else -1


# ------------------------------------------------------------------ people
def users(db: Session, conn: ScimConnection, terms: list[tuple[str, str]] = ()):
    q = db.query(User).filter(User.org_id == conn.org_id, User.removed_at.is_(None), User.scim_state.notin_(HIDDEN))
    for key, value in terms:
        if key in ("username", "emails", "emails.value"):
            q = q.filter(func.lower(User.email) == value.lower())
        elif key == "externalid":
            q = q.filter(User.scim_external_id == value)
        elif key == "id":
            q = q.filter(User.id == _number(value))
        elif key == "displayname":
            q = q.filter(func.lower(User.display_name) == value.lower())
        else:
            raise ScimError(400, f"people cannot be filtered by {key}", "invalidFilter")
    return q.order_by(User.id)


def user(db: Session, conn: ScimConnection, user_id: str) -> User:
    found = users(db, conn, [("id", user_id)]).first()
    if found is None:
        raise ScimError(404, "no such user")
    return found


def _check_email(db: Session, conn: ScimConnection, email: str, own_id: int | None = None) -> User | None:
    """Refuse an address that cannot be used. Returns a person this identity provider deleted earlier, to be brought back."""
    operators = {e.strip().lower() for e in os.getenv("PROOFOS_PLATFORM_ADMINS", "").split(",") if e.strip()}
    with whole_platform(db):
        taken = db.query(User).filter(func.lower(User.email) == email).first()
    if taken is not None and taken.id == own_id:
        return None
    if taken is not None and own_id is None and taken.org_id == conn.org_id and taken.scim_state in HIDDEN:
        return taken
    if taken is not None or email in operators:
        raise _refuse(db, conn, 409, f"{email} already has a ProofOS account", "uniqueness")
    return None


def create_user(db: Session, conn: ScimConnection, body: dict) -> User:
    changes: dict = {}
    for key, value in body.items():
        _take(changes, key, value)
    if "email" not in changes:
        raise ScimError(400, "userName is missing", "invalidValue")
    active = changes.pop("active", True)
    _lock(db, conn)
    back = _check_email(db, conn, changes["email"])
    if back is not None:
        update_user(db, conn, back, {**changes, "active": active})
        return back
    person = User(org_id=conn.org_id, role=conn.default_role, scim_state="active" if active else "off", disabled_at=None if active else _now(),
                  hashed_password=hash_password(secrets.token_urlsafe(32)), **changes)  # nobody knows this password
    db.add(person)
    try:
        db.commit()
    except IntegrityError as exc:
        raise _refuse(db, conn, 409, f"{changes['email']} already has a ProofOS account", "uniqueness") from exc
    emit(db, "user.created", {"email": person.email, "id": person.id, "role": person.role}, WHO, {"org_id": conn.org_id}, {"reason": "added by the identity provider"})
    return person


def put_user(db: Session, conn: ScimConnection, person: User, body: dict) -> None:
    changes: dict = {}
    for key, value in body.items():
        _take(changes, key, value)
    update_user(db, conn, person, changes)


def patch_user(db: Session, conn: ScimConnection, person: User, body: dict) -> None:
    changes: dict = {}
    for op, path, value in _operations(body):
        if not path:
            for key, item in value.items():
                _take(changes, key, item)
        elif op == "remove":
            if _bare(path) in ("active", "username"):
                raise ScimError(400, f"{path} cannot be removed", "mutability")
            _take(changes, path, None)
        else:
            _take(changes, path, value)
    update_user(db, conn, person, changes)


def update_user(db: Session, conn: ScimConnection, person: User, changes: dict) -> None:
    active = changes.pop("active", None)
    _lock(db, conn)
    db.refresh(person)
    if active is False and _last_admin(db, person):
        raise _refuse(db, conn, 409, f"{person.email} is the last administrator, so ProofOS did not turn them off. Make someone else an administrator first.", "mutability")
    email = changes.pop("email", person.email)
    before = person.email
    if email != before.lower():
        _check_email(db, conn, email, person.id)
        person.email = email
        people.end_sessions(person)
        db.query(Ticket).filter(Ticket.org_id == person.org_id, func.lower(Ticket.assignee) == before.lower()).update({Ticket.assignee: email}, synchronize_session=False)
        org = db.get(Org, person.org_id)
        if org.escalate_email.lower() == before.lower():
            org.escalate_email = email
    for key, value in changes.items():
        setattr(person, key, value)
    was, turning_off = person.scim_state, active is False and person.disabled_at is None
    if was in ("", "gone"):
        person.scim_state = "active"  # added by hand and now also known to the identity provider, or back again
    if turning_off or (was == "deleted" and active is False):
        person.scim_state = "off"
    if turning_off:
        person.disabled_at = _now()  # before the commit below lets go of the lock
    db.commit()
    if email != before.lower():
        emit(db, "user.email.changed", {"id": person.id, "from": before, "to": email}, WHO, {"org_id": person.org_id}, {"reason": "changed by the identity provider"})
    if turning_off:
        people.deactivate(db, person, WHO, BY, "turned off by the identity provider")
    elif active is True and was in ("off", "deleted"):  # turned off by hand ("active" or "gone") stays off
        if was == "deleted" and person.role != conn.default_role:  # they left and came back: old privileges do not
            people.change_role(db, person, conn.default_role, WHO, BY, "added again by the identity provider")
        person.scim_state = "active"
        people.activate(db, person, WHO, "turned on by the identity provider")


def delete_user(db: Session, conn: ScimConnection, person: User) -> None:
    _lock(db, conn)
    db.refresh(person)
    if _last_admin(db, person):
        raise _refuse(db, conn, 409, f"{person.email} is the last administrator, so ProofOS did not turn them off. Make someone else an administrator first.", "mutability")
    db.query(ScimGroupMember).filter(ScimGroupMember.user_id == person.id).delete(synchronize_session=False)
    person.scim_external_id, person.role_from_groups = "", False
    if person.disabled_at is None:
        person.scim_state = "deleted"
        people.deactivate(db, person, WHO, BY, "deleted by the identity provider")
    else:
        person.scim_state = "deleted" if person.scim_state == "off" else "gone"
        db.commit()


# ------------------------------------------------------------------ groups, which decide roles
def groups(db: Session, conn: ScimConnection, terms: list[tuple[str, str]] = ()):
    q = db.query(ScimGroup).filter(ScimGroup.org_id == conn.org_id)
    for key, value in terms:
        if key == "displayname":
            q = q.filter(func.lower(ScimGroup.display_name) == value.lower())
        elif key == "externalid":
            q = q.filter(ScimGroup.external_id == value)
        elif key == "id":
            q = q.filter(ScimGroup.id == _number(value))
        elif key in ("members", "members.value"):
            q = q.filter(ScimGroup.id.in_(db.query(ScimGroupMember.group_id).filter(ScimGroupMember.user_id == _number(value))))
        else:
            raise ScimError(400, f"groups cannot be filtered by {key}", "invalidFilter")
    return q.order_by(ScimGroup.id)


def group(db: Session, conn: ScimConnection, group_id: str) -> ScimGroup:
    found = groups(db, conn, [("id", group_id)]).first()
    if found is None:
        raise ScimError(404, "no such group")
    return found


def _member_ids(value) -> set[int]:
    if value is None:
        return set()
    items = value if isinstance(value, list) else [value]
    if any(not isinstance(i, dict) or "value" not in i for i in items):
        raise ScimError(400, 'members must be a list like [{"value": "12"}]', "invalidValue")
    return {_number(str(i["value"])) for i in items}


def _current(db: Session, g: ScimGroup) -> set[int]:
    return {i for (i,) in db.query(ScimGroupMember.user_id).filter(ScimGroupMember.group_id == g.id)}


def _set_group(db: Session, conn: ScimConnection, g: ScimGroup, name: str | None, external: str | None, wanted: set[int] | None) -> None:
    if name is not None:
        if not name:
            raise ScimError(400, "displayName is missing", "invalidValue")
        if db.query(ScimGroup.id).filter(ScimGroup.org_id == conn.org_id, func.lower(ScimGroup.display_name) == name.lower(), ScimGroup.id != g.id).first():
            raise ScimError(409, "a group with this name already exists", "uniqueness")
        g.display_name = name
    if external is not None:
        g.external_id = external
    added = removed = set()
    if wanted is not None:
        have = _current(db, g)
        added, removed = wanted - have, have - wanted
        known = {i for (i,) in db.query(User.id).filter(User.org_id == conn.org_id, User.id.in_(added), User.removed_at.is_(None), User.scim_state.notin_(HIDDEN))}
        if added - known:
            db.rollback()
            raise ScimError(400, "a member is not a person in this workspace", "invalidValue")
        db.query(ScimGroupMember).filter(ScimGroupMember.group_id == g.id, ScimGroupMember.user_id.in_(removed)).delete(synchronize_session=False)
        db.add_all(ScimGroupMember(group_id=g.id, user_id=i) for i in added)
    db.commit()
    if added or removed:
        emit(db, "scim.group.members", {"group": g.display_name, "added": sorted(added), "removed": sorted(removed)}, WHO, {"org_id": conn.org_id},
             {"reason": "changed by the identity provider"})
        sync_roles(db, conn, added | removed)


def create_group(db: Session, conn: ScimConnection, body: dict) -> ScimGroup:
    body = {_bare(k): v for k, v in body.items()}
    _lock(db, conn)
    name = _text(body.get("displayname"), 255)
    if not name:
        raise ScimError(400, "displayName is missing", "invalidValue")
    if groups(db, conn, [("displayname", name)]).first():
        raise ScimError(409, "a group with this name already exists", "uniqueness")
    g = ScimGroup(org_id=conn.org_id, display_name=name)
    db.add(g)
    db.flush()
    _set_group(db, conn, g, None, _text(body.get("externalid"), 255), _member_ids(body.get("members")))
    return g


def put_group(db: Session, conn: ScimConnection, g: ScimGroup, body: dict) -> None:
    body = {_bare(k): v for k, v in body.items()}
    _lock(db, conn)
    _set_group(db, conn, g, _text(body.get("displayname"), 255), _text(body["externalid"], 255) if "externalid" in body else None, _member_ids(body.get("members")))


def patch_group(db: Session, conn: ScimConnection, g: ScimGroup, body: dict) -> None:
    operations = _operations(body)
    _lock(db, conn)
    name = external = None
    members = _current(db, g)
    before = set(members)
    for op, path, value in operations:
        parts = {_bare(k): v for k, v in value.items()} if not path else {_bare(path): value}
        for key, item in parts.items():
            one = re.fullmatch(r'members\[value eq "(\d+)"\]', key)
            if one and op == "remove":
                members.discard(_number(one[1]))
            elif key == "members":
                ids = _member_ids(item)
                if op == "remove":
                    members = members - ids if ids else set()
                else:
                    members = ids if op == "replace" else members | ids
            elif key == "displayname" and op != "remove":
                name = _text(item, 255)
            elif key == "externalid":
                external = "" if op == "remove" else _text(item, 255)
            elif key not in ("id", "schemas", "meta"):
                raise ScimError(400, f"{key} is not an attribute of a group", "invalidPath")
    _set_group(db, conn, g, name, external, members if members != before else None)


def delete_group(db: Session, conn: ScimConnection, g: ScimGroup) -> None:
    _lock(db, conn)
    ids, name = _current(db, g), g.display_name
    db.query(ScimGroupMember).filter(ScimGroupMember.group_id == g.id).delete(synchronize_session=False)
    db.delete(g)
    db.commit()
    emit(db, "scim.group.deleted", {"group": name}, WHO, {"org_id": conn.org_id}, {"reason": "deleted by the identity provider"})
    sync_roles(db, conn, ids)


def sync_roles(db: Session, conn: ScimConnection, user_ids: set[int]) -> None:
    """Give each person the highest role of their groups. Leaving every group that has a role returns them to the default."""
    for user_id in sorted(user_ids):
        _lock(db, conn)
        person = db.query(User).filter(User.id == user_id, User.org_id == conn.org_id, User.removed_at.is_(None)).with_for_update().first()
        if person is None:
            continue
        roles = [r for (r,) in db.query(ScimGroup.role).join(ScimGroupMember, ScimGroupMember.group_id == ScimGroup.id)
                 .filter(ScimGroupMember.user_id == user_id, ScimGroup.org_id == conn.org_id, ScimGroup.role != "")]
        if not roles and not person.role_from_groups:
            db.commit()
            continue
        role = max(roles, key=ROLES.index) if roles else conn.default_role
        if role != person.role and _last_admin(db, person):
            _note(db, conn, f"{person.email} is the last administrator, so ProofOS did not change their role to {role}. Make someone else an administrator first.")
            continue
        person.role_from_groups = bool(roles)
        if role != person.role:
            people.change_role(db, person, role, WHO, BY, "groups at the identity provider")
        else:
            db.commit()


# ------------------------------------------------------------------ what we answer
def _meta(kind: str, row, base: str) -> dict:
    created = row.created_at if row.created_at.tzinfo else row.created_at.replace(tzinfo=dt.timezone.utc)
    return {"resourceType": kind, "created": created.isoformat(), "location": f"{base}/{kind}s/{row.id}"}


def user_out(db: Session, row: User, base: str) -> dict:
    member_of = db.query(ScimGroup).join(ScimGroupMember, ScimGroupMember.group_id == ScimGroup.id).filter(ScimGroupMember.user_id == row.id).order_by(ScimGroup.id).all()
    out = {"schemas": [USER_URN], "id": str(row.id), "userName": row.email, "active": row.disabled_at is None,
           "emails": [{"value": row.email, "type": "work", "primary": True}],
           "groups": [{"value": str(g.id), "display": g.display_name} for g in member_of], "meta": _meta("User", row, base)}
    if row.scim_external_id:
        out["externalId"] = row.scim_external_id
    if row.display_name:
        out["displayName"] = row.display_name
    name = {k: v for k, v in (("givenName", row.given_name), ("familyName", row.family_name)) if v}
    return {**out, "name": name} if name else out


def group_out(db: Session, row: ScimGroup, base: str, members: bool = True) -> dict:
    out = {"schemas": [GROUP_URN], "id": str(row.id), "displayName": row.display_name, "meta": _meta("Group", row, base)}
    if row.external_id:
        out["externalId"] = row.external_id
    if members:
        out["members"] = [{"value": str(i), "display": email} for i, email in db.query(User.id, User.email).join(
            ScimGroupMember, ScimGroupMember.user_id == User.id).filter(ScimGroupMember.group_id == row.id).order_by(User.id)]
    return out
