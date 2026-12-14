"""Runs the optional billing automation, at most once an hour."""
from __future__ import annotations

import time
from email.message import EmailMessage

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.services import recurring

_last = 0.0


def _send(to: str, subject: str, body: str) -> None:
    from app.services.password_reset import deliver

    settings = get_settings()
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = subject, settings.smtp_from or settings.smtp_user, to
    msg.set_content(body)
    deliver(msg)


def sweep(db: Session) -> None:
    global _last
    if _last and time.monotonic() - _last < 3600:
        return
    _last = time.monotonic()
    from app.api.billing import issue

    actor = {"actor_id": "billing", "actor_type": "system"}
    recurring.issue_due(db, issue=lambda d, org_id, customer, period: issue(d, org_id, customer, period, actor))
    if get_settings().smtp_host:  # without mail set up, nothing is marked as sent
        recurring.sweep(db, _send)
