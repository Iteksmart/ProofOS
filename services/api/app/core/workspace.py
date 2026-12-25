"""PostgreSQL row rules: a second barrier between workspaces.

Every query already filters by workspace. If one ever forgets, the database itself now hides and refuses the rows of
other workspaces. A session that is bound to a workspace (as soon as we know who is calling) runs each transaction as
the role `proofos_workspace`, which owns nothing and sees only rows of the workspace named in `proofos.org_id`. Both
settings are local to the transaction, so nothing carries over when a connection is reused.

Not covered: scheduled jobs and sign-in itself work across workspaces and stay unbound; telemetry kept in ClickHouse is
filtered by the application; and code that can run any SQL could switch the role back, so this guards against mistakes
in queries, not against someone who controls the server.

SQLite (development, tests) has no row rules. bind() and whole_platform() then do nothing.
"""
from __future__ import annotations

import hashlib
import logging
import os
from contextlib import contextmanager

from sqlalchemy import event, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

log = logging.getLogger("proofos.workspace")

ROLE = "proofos_workspace"
_LOCK_KEY = 20261224
CURRENT = "(SELECT NULLIF(current_setting('proofos.org_id', true), '')::integer)"

# Tables without an org_id of their own, and how a row finds its workspace.
_THROUGH = {
    "orgs": f"id = {CURRENT}",
    "passkeys": "user_id IN (SELECT id FROM users)",  # users has its own rule, which applies inside this one
    "scim_group_members": "group_id IN (SELECT id FROM scim_groups)",
}
# Shared by everyone and holding no customer data: what a workspace session may do with them.
_SHARED = {"passkey_challenges": "SELECT, INSERT, DELETE", "proof_anchors": "SELECT, INSERT", "web_push_keys": "SELECT, INSERT"}
# ProofOS's own records. A workspace session cannot touch them at all.
PLATFORM_ONLY = {"sales_leads", "sales_emails", "proof_ledger_records", "alembic_version"}


def enabled() -> bool:
    """Off only for the emergency setting PROOFOS_WORKSPACE_RULES=off, or without PostgreSQL."""
    from app.core import db as core_db

    return core_db.engine.dialect.name == "postgresql" and os.getenv("PROOFOS_WORKSPACE_RULES", "on").strip().lower() != "off"


def rule_for(table) -> tuple[str | None, str]:
    """(row rule or None, privileges) for a table. A new table nobody thought about gets no access at all."""
    if table.name in PLATFORM_ONLY:
        return None, ""
    if table.name in _SHARED:
        return None, _SHARED[table.name]
    if table.name in _THROUGH:
        return _THROUGH[table.name], "SELECT, INSERT, UPDATE, DELETE"
    if "org_id" in table.c:
        return f"org_id = {CURRENT}", "SELECT, INSERT, UPDATE, DELETE"
    return None, ""


# ------------------------------------------------------------------------------------------- setting the rules up
def install(engine) -> int:
    """Create the role and bring every table's rule up to date. Runs at each start, so a restored backup or a new table is
    covered too. Changes nothing when all is in place. Returns how many tables changed."""
    from app.core.db import Base

    if not enabled():
        if engine.dialect.name == "postgresql":
            log.warning("PROOFOS_WORKSPACE_RULES=off: the database does not separate workspaces, only the application does")
        return 0
    changed = 0
    with engine.begin() as c:
        c.execute(text("SET LOCAL lock_timeout = '30s'"))
        c.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _LOCK_KEY})  # several API processes start at once
        if not c.scalar(text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": ROLE}):
            # Roles belong to the server, not the database: another ProofOS database on it may be creating the same one.
            c.execute(text(f"DO $$ BEGIN CREATE ROLE {ROLE} NOLOGIN NOSUPERUSER NOBYPASSRLS NOINHERIT; "
                           "EXCEPTION WHEN duplicate_object OR unique_violation THEN NULL; END $$"))
        elif c.scalar(text("SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = :r"), {"r": ROLE}):
            raise RuntimeError(f"database role {ROLE} may skip row rules; run: ALTER ROLE {ROLE} NOSUPERUSER NOBYPASSRLS")
        if not c.scalar(text("SELECT pg_has_role(current_user, :r, 'MEMBER')"), {"r": ROLE}):
            c.execute(text(f"GRANT {ROLE} TO CURRENT_USER"))
        c.execute(text(f"GRANT USAGE ON SCHEMA public TO {ROLE}"))
        c.execute(text(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {ROLE}"))
        rows = c.execute(text("SELECT c.relname, c.relrowsecurity FROM pg_class c WHERE c.relnamespace = 'public'::regnamespace AND c.relkind = 'r'"))
        protected = dict(rows.tuples().all())
        policies: dict[str, set[str]] = {}
        for name, policy in c.execute(text("SELECT tablename, policyname FROM pg_policies WHERE schemaname = 'public'")).tuples():
            policies.setdefault(name, set()).add(policy)
        held: dict[str, set[str]] = {}
        for name, privilege in c.execute(text("SELECT table_name, privilege_type FROM information_schema.role_table_grants "
                                              "WHERE table_schema = 'public' AND grantee = :r"), {"r": ROLE}).tuples():
            held.setdefault(name, set()).add(privilege)
        for table in Base.metadata.sorted_tables:
            if table.name not in protected:
                continue
            rule, privileges = rule_for(table)
            wanted = {p.strip() for p in privileges.split(",") if p.strip()}
            touched = False
            if held.get(table.name, set()) != wanted:
                c.execute(text(f'REVOKE ALL ON "{table.name}" FROM {ROLE}'))
                if privileges:
                    c.execute(text(f'GRANT {privileges} ON "{table.name}" TO {ROLE}'))
                touched = True
            policy = {f"workspace_{hashlib.sha256(rule.encode()).hexdigest()[:12]}"} if rule else set()
            if policies.get(table.name, set()) != policy or protected[table.name] != bool(rule):
                for old in policies.get(table.name, set()):
                    c.execute(text(f'DROP POLICY "{old}" ON "{table.name}"'))
                for new in policy:
                    c.execute(text(f'CREATE POLICY "{new}" ON "{table.name}" FOR ALL TO PUBLIC USING ({rule}) WITH CHECK ({rule})'))
                c.execute(text(f'ALTER TABLE "{table.name}" {"ENABLE" if rule else "DISABLE"} ROW LEVEL SECURITY'))
                touched = True
            changed += touched
    if changed:
        log.info("workspace rules set on %s tables", changed)
    return changed


# ------------------------------------------------------------------------------------------- using them
def _enter(connection, org_id: int) -> None:
    connection.execute(text("SELECT set_config('proofos.org_id', :org, true), set_config('role', :role, true)"),
                       {"org": str(org_id), "role": ROLE})


def _leave(connection) -> None:
    connection.execute(text("SELECT set_config('role', 'none', true)"))


@event.listens_for(Session, "after_begin")
def _each_transaction(session, transaction, connection) -> None:
    org_id = session.info.get("workspace")
    if org_id is not None and not session.info.get("whole_platform") and not transaction.nested and enabled():
        _enter(connection, org_id)


def bind(db: Session, org_id: int) -> None:
    """From here on this session can only see and change this workspace. Call it as soon as the caller is known."""
    current = db.info.get("workspace")
    if current is not None and current != org_id:
        raise RuntimeError("this database session already belongs to another workspace")
    if current == org_id:
        return
    db.info["workspace"] = int(org_id)
    if enabled() and db.in_transaction():
        _enter(db.connection(), org_id)


def unbind(db: Session) -> None:
    """For the ProofOS operator's own screens only, after checking that it is the operator."""
    if db.info.pop("workspace", None) is not None and enabled() and db.in_transaction():
        _leave(db.connection())


@contextmanager
def whole_platform(db: Session):
    """The few checks that must look across workspaces (is this email address taken? what is the last proof record?).
    Keep the block small, and never return another workspace's rows from it."""
    if db.info.get("workspace") is None or db.info.get("whole_platform") or not enabled():
        yield
        return
    db.info["whole_platform"] = True
    try:
        if db.in_transaction():
            _leave(db.connection())
        yield
    finally:
        db.info.pop("whole_platform", None)
        if db.in_transaction() and db.is_active:
            try:
                _enter(db.connection(), db.info["workspace"])
            except DBAPIError:
                # Only a transaction that already failed refuses this. It can do nothing more until it is rolled
                # back, and the next one starts inside the workspace again.
                log.debug("transaction already failed; the workspace applies from the next one")
