"""Can this process serve requests properly right now? (GET /ready)

/health says the API is up and reaches its database. This also fails when the database is at another version than the
code, or when Redis is away: without it the API processes cannot pass jobs to agents connected to each other and the
schedulers stop, although pages still load.
"""
from __future__ import annotations

import logging

from app.core import db as core_db
from app.services import push_bridge

log = logging.getLogger("proofos.ready")


def _passes(name: str, check) -> bool:
    try:
        return bool(check())
    except Exception as exc:  # noqa: BLE001 - the reason goes to the log, not to the public page
        log.warning("not ready: %s: %s", name, exc)
        return False


def _schema_current() -> bool:
    actual, expected = core_db.schema_revisions()
    return actual == expected


def checks() -> dict[str, bool]:
    results = {"database": core_db.check_db()}
    if core_db.settings.is_prod:  # only production is versioned; development creates its tables directly
        results["schema"] = results["database"] and _passes("schema", _schema_current)
    if push_bridge.enabled():
        results["redis"] = _passes("redis", lambda: push_bridge.client().ping())
    return results
