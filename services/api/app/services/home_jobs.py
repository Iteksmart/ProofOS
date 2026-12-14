"""Home workspaces: the Wi-Fi watch and the weekly email."""
from __future__ import annotations

import time

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.services import bedtime, home, home_digest, network_watch

_last = 0.0


def sweep(db: Session) -> None:
    global _last
    bedtime.sweep(db)
    if _last and time.monotonic() - _last < 900:
        return
    _last = time.monotonic()
    network_watch.sweep(db)
    if get_settings().smtp_host:  # without mail set up, nothing is marked as sent
        from app.services.billing_jobs import _send

        home_digest.sweep(db, home.summary, _send)
