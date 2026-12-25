"""Emergency execution kill switch (fail-closed). Each workspace has its own; the KILL_SWITCH setting stops all of them."""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.models import KillSwitch

settings = get_settings()


class KillSwitchEngaged(Exception):
    """Raised when the execution kill switch is engaged."""


def engaged(db: Session, org_id: int) -> bool:
    """True if this workspace's automation is halted. Fail-closed: any read error returns True (halt)."""
    if settings.kill_switch:  # env override — immediate stop, for every workspace
        return True
    try:
        row = db.get(KillSwitch, org_id, populate_existing=True)
        return bool(row.engaged) if row else False
    except Exception:
        return True


def require_disengaged(db: Session, org_id: int) -> None:
    if engaged(db, org_id):
        raise KillSwitchEngaged("execution kill switch engaged — agent actions are halted")
