from __future__ import annotations

import io
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import (
    SimpleDocTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.models import Device


def pdf(db: Session, org_id: int, items: list, contact: str) -> bytes:
    styles = getSampleStyleSheet()
    title_style = styles["Title"]
    heading_style = styles["Heading2"]
    normal_style = styles["Normal"]

    cell_style = ParagraphStyle(
        "cell",
        parent=normal_style,
        fontSize=9,
        leading=12,
    )
    heading_cell_style = ParagraphStyle(
        "heading_cell",
        parent=cell_style,
        fontName="Helvetica-Bold",
    )

    story: list = []

    story.append(Paragraph("Household Inventory", title_style))
    story.append(Spacer(1, 12))
    story.append(Paragraph("This document never contains passwords.", normal_style))
    story.append(Spacer(1, 12))

    # Emergency contact section
    story.append(Paragraph("Emergency Contact", heading_style))
    story.append(Spacer(1, 6))
    story.append(Paragraph(escape(contact), normal_style))
    story.append(Spacer(1, 12))

    # Devices section
    story.append(Paragraph("Devices", heading_style))
    story.append(Spacer(1, 6))

    stmt = select(Device).where(Device.org_id == org_id)
    devices = db.execute(stmt).scalars().all()

    device_rows = [
        [
            Paragraph("Name", heading_cell_style),
            Paragraph("Who uses it", heading_cell_style),
            Paragraph("System", heading_cell_style),
            Paragraph("Purchase year", heading_cell_style),
        ]
    ]
    for dev in devices:
        purchase_year = dev.purchase_year or 0
        year_text = str(purchase_year) if purchase_year else "Not recorded"
        device_rows.append([
            Paragraph(escape(dev.hostname), cell_style),
            Paragraph(escape(dev.person), cell_style),
            Paragraph(escape(dev.os), cell_style),
            Paragraph(escape(year_text), cell_style),
        ])

    device_table = Table(
        device_rows,
        colWidths=[2.2 * inch, 1.6 * inch, 1.6 * inch, 1.2 * inch],
    )
    device_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.whitesmoke]),
            ]
        )
    )
    story.append(device_table)
    story.append(Spacer(1, 12))

    # Items grouped by kind
    story.append(Paragraph("Items", heading_style))
    story.append(Spacer(1, 6))

    kind_order = ["account", "document", "subscription", "other"]
    grouped: dict[str, list] = {kind: [] for kind in kind_order}
    for item in items:
        kind = getattr(item, "kind", "other")
        if kind not in grouped:
            grouped[kind] = []
        grouped[kind].append(item)

    for kind in kind_order:
        group_items = grouped.get(kind, [])
        if not group_items:
            continue

        story.append(
            Paragraph(
                kind.capitalize(),
                ParagraphStyle(
                    "kind_heading",
                    parent=heading_style,
                    fontSize=11,
                    spaceBefore=8,
                    spaceAfter=4,
                ),
            )
        )

        item_rows = [
            [
                Paragraph("Title", heading_cell_style),
                Paragraph("Notes", heading_cell_style),
            ]
        ]
        for item in group_items:
            item_rows.append([
                Paragraph(escape(getattr(item, "title", "")), cell_style),
                Paragraph(escape(getattr(item, "notes", "")), cell_style),
            ])

        item_table = Table(item_rows, colWidths=[2.5 * inch, 4.0 * inch])
        item_table.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
                    ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ]
            )
        )
        story.append(item_table)
        story.append(Spacer(1, 8))

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=letter,
        leftMargin=0.75 * inch,
        rightMargin=0.75 * inch,
        topMargin=0.75 * inch,
        bottomMargin=0.75 * inch,
    )
    doc.build(story)
    return buffer.getvalue()
