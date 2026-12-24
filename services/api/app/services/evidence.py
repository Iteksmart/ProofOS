"""Evidence reporting service for cyber-insurance reports."""

from __future__ import annotations

import base64
import io
import json
import re
from datetime import datetime, timezone, timedelta
from xml.sax.saxutils import escape

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.proof import verify
from app.models.models import (
    Alert,
    BackupAssignment,
    BackupRun,
    Device,
    Patch,
    ProofRecord,
    User,
)
from app.services.patch_stats import success_rates

from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


def _esc(text: object) -> str:
    if text is None:
        return ""
    return escape(str(text))


def build(db: Session, org_id: int, days: int = 90) -> dict:
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=days)

    # Patch status counts and install success rate within the lookback window.
    patch_rows = db.execute(
        select(Patch.status, func.count(Patch.id))
        .where(Patch.org_id == org_id, Patch.created_at >= cutoff)
        .group_by(Patch.status)
    ).all()
    if patch_rows:
        status_counts = {str(status): int(count) for status, count in patch_rows}
        installed = status_counts.get("installed", 0)
        failed = status_counts.get("failed", 0)
        attempts = installed + failed
        rate = (installed / attempts * 100.0) if attempts else None
        patches: dict | str = {
            "status_counts": status_counts,
            "install_success_rate": None if rate is None else round(rate, 2),
        }
    else:
        patches = "No data"

    # MFA coverage of users (current state).
    total_users = db.execute(
        select(func.count(User.id)).where(User.org_id == org_id, User.disabled_at.is_(None))
    ).scalar() or 0
    if total_users:
        mfa_enabled = db.execute(
            select(func.count(User.id))
            .where(User.org_id == org_id, User.disabled_at.is_(None), User.totp_enabled.is_(True))
        ).scalar() or 0
        mfa: dict | str = {
            "total_users": int(total_users),
            "mfa_enabled": int(mfa_enabled),
            "coverage_percent": round(mfa_enabled / total_users * 100.0, 2),
        }
    else:
        mfa = "No data"

    # Backup run status within the lookback window.
    backup_rows = db.execute(
        select(BackupRun.status, func.count(BackupRun.id))
        .where(BackupRun.org_id == org_id, BackupRun.created_at >= cutoff)
        .group_by(BackupRun.status)
    ).all()
    if backup_rows:
        backups: dict | str = {
            "status_counts": {str(status): int(count) for status, count in backup_rows}
        }
    else:
        backups = "No data"

    # Open and acknowledged alerts within the lookback window.
    total_alerts = db.execute(
        select(func.count(Alert.id))
        .where(Alert.org_id == org_id, Alert.created_at >= cutoff)
    ).scalar() or 0
    if total_alerts:
        open_alerts = db.execute(
            select(func.count(Alert.id))
            .where(
                Alert.org_id == org_id,
                Alert.created_at >= cutoff,
                Alert.acked.is_(False),
            )
        ).scalar() or 0
        acked_alerts = db.execute(
            select(func.count(Alert.id))
            .where(
                Alert.org_id == org_id,
                Alert.created_at >= cutoff,
                Alert.acked.is_(True),
            )
        ).scalar() or 0
        alerts: dict | str = {
            "open": int(open_alerts),
            "acknowledged": int(acked_alerts),
        }
    else:
        alerts = "No data"

    # Endpoint count (current state).
    endpoint_count = db.execute(
        select(func.count(Device.id)).where(Device.org_id == org_id)
    ).scalar() or 0
    endpoints: int | str = int(endpoint_count) if endpoint_count else "No data"

    # Latest 15 signed receipts for the org within the lookback window.
    receipt_rows = db.execute(
        select(ProofRecord)
        .where(ProofRecord.org_id == org_id, ProofRecord.created_at >= cutoff)
        .order_by(ProofRecord.created_at.desc())
        .limit(15)
    ).scalars().all()
    if receipt_rows:
        receipts = []
        for record in receipt_rows:
            verified = False
            try:
                result = verify(record)
                if isinstance(result, dict):
                    verified = bool(result.get("verified", False))
            except Exception:
                verified = False
            receipts.append(
                {
                    "id": record.id,
                    "what": record.what,
                    "created_at": record.created_at.isoformat()
                    if record.created_at
                    else None,
                    "verified": verified,
                }
            )
    else:
        receipts = "No data"

    return {
        "org_id": org_id,
        "generated_at": now.strftime("%Y-%m-%d %H:%M"),
        "by_client": success_rates(db, org_id),
        "period_days": days,
        "patches": patches,
        "mfa": mfa,
        "backups": backups,
        "restore_tests": restore_tests(db, org_id),
        "alerts": alerts,
        "endpoints": endpoints,
        "receipts": receipts,
    }


def restore_tests(db: Session, org_id: int) -> list[dict]:
    """The newest finished restore test of every protected computer, with the signed record that proves it."""
    records: dict[int, str] = {}
    for rid, body in db.execute(select(ProofRecord.id, ProofRecord.canonical_bytes).where(
            ProofRecord.org_id == org_id, ProofRecord.what.like("backup.restore_test.%"))).all():
        found = re.search(r'"run_id":\s*(\d+)', base64.urlsafe_b64decode(body).decode("utf-8", "replace"))
        if found:
            records[int(found.group(1))] = rid
    rows = []
    for a, hostname in db.execute(select(BackupAssignment, Device.hostname).join(Device, Device.id == BackupAssignment.device_id)
                                  .where(BackupAssignment.org_id == org_id).order_by(Device.hostname)).all():
        run = db.execute(select(BackupRun).where(BackupRun.assignment_id == a.id, BackupRun.kind == "restore_test", BackupRun.finished_at.is_not(None))
                         .order_by(BackupRun.id.desc()).limit(1)).scalar_one_or_none()
        stats = json.loads(run.stats or "{}") if run else {}
        rows.append({"device": hostname,
                     "tested_at": run.finished_at.strftime("%Y-%m-%d") if run else "",
                     "result": ("Passed" if run.status == "success" else "FAILED") if run else "Never tested",
                     "files": f"{stats.get('files_verified', 0)} of {stats.get('files_sampled', 0)}" if run else "",
                     "record": records.get(run.id, "") if run else ""})
    return rows


def pdf(data: dict, verify_base: str) -> bytes:
    styles = getSampleStyleSheet()
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer, pagesize=letter, title="Cyber-Insurance Evidence Report"
    )
    story = []

    story.append(
        Paragraph(_esc("Cyber-Insurance Evidence Report"), styles["Title"])
    )
    story.append(Spacer(1, 8))
    story.append(
        Paragraph(_esc(f"Organization ID: {data.get('org_id')}"), styles["Normal"])
    )
    story.append(
        Paragraph(
            _esc(f"Generated at: {data.get('generated_at')} UTC"), styles["Normal"]
        )
    )
    story.append(
        Paragraph(
            _esc(f"Report period (days): {data.get('period_days')}"),
            styles["Normal"],
        )
    )
    story.append(Spacer(1, 8))
    story.append(
        Paragraph(
            _esc("Items with no data are reported as 'No data'."), styles["Normal"]
        )
    )
    story.append(Spacer(1, 12))

    newest_receipts = data.get("receipts")
    if newest_receipts != "No data" and newest_receipts:
        qr_url = f"{verify_base}/verify/{newest_receipts[0].get('id', '')}"
        qr = QrCodeWidget(qr_url)
        x0, y0, x1, y1 = qr.getBounds()
        drawing = Drawing(96, 96, transform=[96 / (x1 - x0), 0, 0, 96 / (y1 - y0), 0, 0])
        drawing.add(qr)
        drawing.hAlign = "LEFT"
        story.append(Paragraph(_esc("Scan to check the newest signed receipt. If anyone edits history, verification fails."), styles["Normal"]))
        story.append(drawing)
        story.append(Paragraph(f'<link href="{_esc(qr_url)}">{_esc(qr_url)}</link>', styles["Normal"]))
        story.append(Spacer(1, 12))

    def _section(title: str) -> None:
        story.append(Paragraph(_esc(title), styles["Heading2"]))
        story.append(Spacer(1, 4))

    _table_style = TableStyle(
        [
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#dddddd")),
            ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#888888")),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("TOPPADDING", (0, 0), (-1, -1), 3),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ]
    )

    # Patch status
    _section("Patch Status")
    patches = data.get("patches")
    if patches == "No data":
        story.append(Paragraph(_esc("Patch Status: No data"), styles["Normal"]))
    else:
        counts = patches.get("status_counts", {})
        rows = [["Status", "Count"]] + [
            [_esc(k), str(v)] for k, v in sorted(counts.items())
        ]
        table = Table(rows)
        table.setStyle(_table_style)
        story.append(table)
        rate = patches.get("install_success_rate")
        story.append(Paragraph(_esc("Install success rate: " + ("No data (no install attempts)" if rate is None else f"{rate:.2f}%")), styles["Normal"]))
    if data.get("by_client"):
        story.append(Spacer(1, 6))
        table = Table([["Client", "Installed", "Failed", "Pending", "Success"]] + [
            [Paragraph(_esc(r["customer"]), styles["BodyText"]), r["installed"], r["failed"], r["pending"],
             "No data" if r["success_percent"] is None else f"{r['success_percent']}%"] for r in data["by_client"]])
        table.setStyle(_table_style)
        story.append(table)
    story.append(Spacer(1, 10))

    # MFA coverage
    _section("MFA Coverage")
    mfa = data.get("mfa")
    if mfa == "No data":
        story.append(Paragraph(_esc("MFA Coverage: No data"), styles["Normal"]))
    else:
        story.append(
            Paragraph(
                _esc(f"Total users: {mfa.get('total_users', 0)}"), styles["Normal"]
            )
        )
        story.append(
            Paragraph(
                _esc(f"MFA enabled: {mfa.get('mfa_enabled', 0)}"), styles["Normal"]
            )
        )
        story.append(
            Paragraph(
                _esc(f"Coverage: {mfa.get('coverage_percent', 0.0):.2f}%"),
                styles["Normal"],
            )
        )
    story.append(Spacer(1, 10))

    # Backup run status
    _section("Backup Run Status")
    backups = data.get("backups")
    if backups == "No data":
        story.append(
            Paragraph(_esc("Backup Run Status: No data"), styles["Normal"])
        )
    else:
        counts = backups.get("status_counts", {})
        rows = [["Status", "Count"]] + [
            [_esc(k), str(v)] for k, v in sorted(counts.items())
        ]
        table = Table(rows)
        table.setStyle(_table_style)
        story.append(table)
    story.append(Spacer(1, 10))

    _section("Restore Tests (backups read back and checked)")
    tests = data.get("restore_tests")
    if not tests:
        story.append(Paragraph(_esc("No computers have backups set up."), styles["Normal"]))
    else:
        table = Table([["Computer", "Last test", "Result", "Sample files verified", "Signed record"]] + [
            [Paragraph(_esc(r["device"]), styles["BodyText"]), r["tested_at"], r["result"], r["files"],
             Paragraph(f'<link href="{_esc(verify_base)}/verify/{_esc(r["record"])}">{_esc(r["record"][:12])}</link>', styles["BodyText"]) if r["record"] else ""]
            for r in tests], repeatRows=1)
        table.setStyle(_table_style)
        story.append(table)
    story.append(Spacer(1, 10))

    # Alerts
    _section("Alerts")
    alerts = data.get("alerts")
    if alerts == "No data":
        story.append(Paragraph(_esc("Alerts: No data"), styles["Normal"]))
    else:
        story.append(
            Paragraph(_esc(f"Open: {alerts.get('open', 0)}"), styles["Normal"])
        )
        story.append(
            Paragraph(
                _esc(f"Acknowledged: {alerts.get('acknowledged', 0)}"),
                styles["Normal"],
            )
        )
    story.append(Spacer(1, 10))

    # Endpoint count
    _section("Endpoint Count")
    endpoints = data.get("endpoints")
    story.append(Paragraph(_esc(str(endpoints)), styles["Normal"]))
    story.append(Spacer(1, 10))

    # Signed receipts
    _section("Signed Receipts (latest 15)")
    receipts = data.get("receipts")
    if receipts == "No data":
        story.append(
            Paragraph(_esc("Signed Receipts: No data"), styles["Normal"])
        )
    else:
        small = styles["BodyText"].clone("small", fontSize=7, leading=9)
        rows = [["Recorded (UTC)", "What", "Signature", "Check it yourself"]]
        for r in receipts:
            url = _esc(f"{verify_base}/verify/{r.get('id', '')}")
            rows.append([
                Paragraph(_esc(str(r.get("created_at") or "")[:16].replace("T", " ")), small),
                Paragraph(_esc(r.get("what", "")), small),
                "Verified" if r.get("verified") else "FAILED",
                Paragraph(f'<link href="{url}">{url}</link>', small),
            ])
        table = Table(rows, repeatRows=1, colWidths=[75, 110, 55, 228])
        table.setStyle(_table_style)
        story.append(table)

    story.append(Spacer(1, 16))

    story.append(
        Paragraph(
            _esc("If anyone edits history, verification fails."), styles["Normal"]
        )
    )

    doc.build(story)
    return buffer.getvalue()
