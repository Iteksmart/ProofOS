"""Helpers for spreadsheet-safe CSV exports."""
from __future__ import annotations


def safe_cell(value: object) -> str:
    """Neutralize leading formula characters so CSV cells cannot execute in spreadsheets."""
    text = "" if value is None else str(value)
    if text.lstrip().startswith(("=", "+", "-", "@")) or text.startswith(("\t", "\r", "\n")):
        return "'" + text
    return text
