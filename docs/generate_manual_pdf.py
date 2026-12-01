"""Render the ProofOS manuals to PDF with reportlab (no external tools needed).

    python docs/generate_manual_pdf.py           # both: Operations Manual and User Guide
    python docs/generate_manual_pdf.py user      # only the User Guide
"""
import re
import sys
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    PageBreak,
    Paragraph,
    Preformatted,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

HERE = Path(__file__).resolve().parent
DOCS = {
    "ops": (HERE / "MANUAL.md", HERE / "ProofOS-Manual.pdf", "Production Operations Manual — iTechSmart ProofOS", "ProofOS Operations Manual"),
    "user": (HERE / "USER_GUIDE.md", HERE / "ProofOS-User-Guide.pdf", "User Guide — how to run your IT with ProofOS", "ProofOS User Guide"),
    "deploy": (HERE / "DEPLOYMENT_GUIDE.md", HERE / "ProofOS-Deployment-Guide.pdf", "Deployment Guide — putting ProofOS into your environment", "ProofOS Deployment Guide"),
}

styles = getSampleStyleSheet()
title_s = ParagraphStyle("TitleS", parent=styles["Title"], fontSize=26, spaceAfter=6, textColor=colors.HexColor("#0f172a"))
subtitle_s = ParagraphStyle("SubS", parent=styles["Normal"], fontSize=12, textColor=colors.HexColor("#475569"), alignment=TA_CENTER, spaceAfter=18)
h1 = ParagraphStyle("H1", parent=styles["Heading1"], fontSize=16, spaceBefore=14, spaceAfter=6, textColor=colors.HexColor("#065f46"))
h2 = ParagraphStyle("H2", parent=styles["Heading2"], fontSize=13, spaceBefore=10, spaceAfter=4, textColor=colors.HexColor("#0f766e"))
body = ParagraphStyle("Body", parent=styles["Normal"], fontSize=9.5, leading=14, spaceAfter=5)
bullet = ParagraphStyle("Bullet", parent=body, leftIndent=14, bulletIndent=4, spaceAfter=2)
code = ParagraphStyle("Code", parent=styles["Code"], fontSize=8, leading=10.5, backColor=colors.HexColor("#f1f5f9"), borderPadding=5, spaceAfter=6)

BOLD_RE = re.compile(r"\*\*(.+?)\*\*")
INLINE_CODE_RE = re.compile(r"`([^`]+)`")


def inline(text: str) -> str:
    # Escape first, then add markup; escaping afterwards would print the tags literally.
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    text = BOLD_RE.sub(r"<b>\1</b>", text)
    return INLINE_CODE_RE.sub(r'<font face="Courier" color="#0f3d6e">\1</font>', text)


def build(src: Path, out: Path, subtitle: str, doc_title: str):
    lines = src.read_text(encoding="utf-8").splitlines()
    story = [Paragraph("ProofOS", title_s), Paragraph(subtitle, subtitle_s), Spacer(1, 6)]

    i = 0
    in_code = False
    code_buf: list[str] = []
    table_buf: list[list[str]] = []
    para: list[str] = []
    para_kind = ""
    note_s = ParagraphStyle("note", parent=body, textColor=colors.HexColor("#334155"), leftIndent=10, borderPadding=6, backColor=colors.HexColor("#ecfdf5"))

    def flush_para():
        nonlocal para, para_kind
        if para:
            story.append(Paragraph(inline(" ".join(para)), note_s if para_kind == "note" else body))
        para, para_kind = [], ""

    def flush_table():
        nonlocal table_buf
        if not table_buf:
            return
        t = Table(table_buf, hAlign="LEFT")
        t.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0f766e")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), 3),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ("LEFTPADDING", (0, 0), (-1, -1), 5),
            ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ]))
        story.append(t)
        story.append(Spacer(1, 6))
        table_buf = []

    while i < len(lines):
        line = lines[i]
        s = line.strip()

        if not in_code and (not s or not (s.startswith("> ") or (s and s[0].isalnum() or s.startswith(("(", "\"", "*", "`")))
                                             ) or re.match(r"^\d+\.\s", s) or s.startswith(("|", "#", "- ", "```"))):
            flush_para()
        if s.startswith("```"):
            if in_code:
                story.append(Preformatted("\n".join(code_buf), code))
                code_buf = []
                in_code = False
            else:
                flush_table()
                in_code = True
            i += 1
            continue
        if in_code:
            code_buf.append(line)
            i += 1
            continue

        if s.startswith("|") and s.count("|") >= 2:
            cells = [c.strip() for c in s.strip("|").split("|")]
            if not all(re.fullmatch(r":?-{2,}:?", c) for c in cells):
                table_buf.append([Paragraph(inline(c), ParagraphStyle("cell", parent=body, fontSize=8, leading=11)) for c in cells])
            i += 1
            continue
        else:
            flush_table()

        if not s:
            i += 1
            continue
        if s == "---":
            i += 1
            continue
        if s.startswith("### "):
            story.append(Paragraph(inline(s[4:]), h2))
        elif s.startswith("## "):
            story.append(Paragraph(inline(s[3:]), h1))
        elif s.startswith("# "):
            story.append(PageBreak())
            story.append(Paragraph(inline(s[2:]), h1))
        elif re.match(r"^\d+\.\s", s):
            number = s.split(".", 1)[0]
            story.append(Paragraph(inline(s[len(number) + 1:].strip()), bullet, bulletText=f"{number}."))
        elif line.startswith("   - ") or line.startswith("  - "):
            story.append(Paragraph(inline("◦ " + s[2:]), ParagraphStyle("sub", parent=bullet, leftIndent=28)))
        elif s.startswith("- "):
            story.append(Paragraph(inline("• " + s[2:]), bullet))
        elif s.startswith("> "):
            if para_kind != "note":
                flush_para()
            para_kind = "note"
            para.append(s[2:])
        else:
            if para_kind == "note":
                flush_para()
            para_kind = "text"
            para.append(s)
        i += 1

    flush_para()
    flush_table()

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColor(colors.HexColor("#64748b"))
        canvas.drawString(18 * mm, 9 * mm, doc_title)
        canvas.drawRightString(A4[0] - 18 * mm, 9 * mm, f"Page {doc.page}")
        canvas.restoreState()

    doc = SimpleDocTemplate(str(out), pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm, bottomMargin=16 * mm, title=doc_title)
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    print(f"Wrote {out} ({out.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    for key in (sys.argv[1:] or list(DOCS)):
        build(*DOCS[key])
