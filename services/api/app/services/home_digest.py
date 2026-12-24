from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Callable

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models.models import Org, User

log = logging.getLogger("proofos.home")


LABELS = {"good": "all good", "warn": "worth a look", "bad": "needs help now"}


def text(summary: dict, household: str) -> str:
    totals = summary.get("totals", {})
    digest = summary.get("digest", {})
    people = summary.get("people", [])

    lines: list[str] = [
        "Hi,",
        f"Here is your weekly home digest for {household}.",
        "",
        (
            f"Devices: {totals.get('devices', 0)} total — "
            f"{totals.get('good', 0)} good, "
            f"{totals.get('warn', 0)} worth a look, "
            f"{totals.get('bad', 0)} need help now."
        ),
        "",
    ]

    if people:
        lines.append("People:")
        for person in people:
            name = person.get("name", "Someone")
            status = person.get("status", "unknown")
            lines.append(f"- {name}: {LABELS.get(status, status)}")
            devices = person.get("devices", [])
            if devices:
                lines.append("  Devices:")
                for device in devices:
                    device_name = device.get("name", "unnamed device")
                    reasons = device.get("reasons", [])
                    if reasons:
                        lines.append(f"    - {device_name}: {', '.join(reasons)}")
                    else:
                        lines.append(f"    - {device_name}: no issues listed")
        lines.append("")

    lines.append("Digest:")
    lines.append(f"- Updates installed: {digest.get('updates_installed', 0)}")
    lines.append(f"- Updates waiting: {digest.get('updates_waiting', 0)}")
    lines.append(f"- Threats noticed: {digest.get('threats_noticed', 0)}")
    lines.append(f"- Backups OK: {digest.get('backups_ok', 0)}")
    lines.append(f"- Backups failed: {digest.get('backups_failed', 0)}")
    lines.append(f"- Alerts open: {digest.get('alerts_open', 0)}")
    lines.append("")
    lines.append("Thanks,")
    lines.append("ProofOS Home")
    lines.append("You can switch this email off on your Home page.")

    return "\n".join(lines)


def sweep(
    db: Session,
    summarise: Callable[[Session, int], dict],
    send: Callable[[str, str, str], None],
    now: datetime | None = None,
) -> int:
    if now is None:
        current = datetime.now(timezone.utc)
    elif now.tzinfo is not None:
        current = now.astimezone(timezone.utc)
    else:
        current = now

    cutoff = current - timedelta(days=7)

    stmt = select(Org).where(
        Org.kind == "home",
        Org.weekly_digest.is_(True),
        or_(
            Org.digest_sent_at.is_(None),
            Org.digest_sent_at <= cutoff,
        ),
    )
    orgs = db.execute(stmt).scalars().all()

    sent = 0
    for org in orgs:
        org.digest_sent_at = current
        db.commit()

        summary = summarise(db, org.id)
        body = text(summary, org.name)
        subject = f"Weekly home digest for {org.name}"

        user_stmt = select(User).where(
            User.org_id == org.id, User.disabled_at.is_(None),
            User.role == "admin",
        )
        users = db.execute(user_stmt).scalars().all()
        for user in users:
            try:
                send(user.email, subject, body)
                sent += 1
            except Exception as exc:  # noqa: BLE001 - one bad address must not stop the rest
                log.warning("home digest to org %s failed: %s", org.id, type(exc).__name__)

    return sent
