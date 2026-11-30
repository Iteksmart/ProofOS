"""A small search language for logs and spans.

    service:checkout severity:error kind:span trace:4bf9... duration>500 -service:health "payment failed" timeout

Terms are ANDed. `field:value` filters exactly, `-` negates, `duration` takes > >= < <= in ms,
`attr.<key>:value` matches an attribute, and anything else is free text over the message and span name.
"""
from __future__ import annotations

import re

from sqlalchemy import and_, not_, or_

from app.models.models import TelemetryEvent

FIELDS = {"service": TelemetryEvent.service, "kind": TelemetryEvent.kind, "trace": TelemetryEvent.trace_id,
          "name": TelemetryEvent.name}
ERRORS = ("ERROR", "FATAL", "CRITICAL")
_TOKEN = re.compile(r'(-?)(?:"([^"]*)"|(\S+))')
_DURATION = re.compile(r"^duration(>=|<=|>|<)(\d+(?:\.\d+)?)$")


class QueryError(ValueError):
    pass


def _like(value: str) -> str:
    return "%" + value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _term(field: str | None, value: str):
    if field is None:
        needle = _like(value)
        return or_(TelemetryEvent.body.ilike(needle, escape="\\"), TelemetryEvent.name.ilike(needle, escape="\\"))
    if field == "severity":
        return TelemetryEvent.severity.in_(ERRORS) if value.lower() in {"error", "errors"} else TelemetryEvent.severity == value.upper()
    if field.startswith("attr."):
        key = field[5:]
        if not re.fullmatch(r"[A-Za-z0-9_.\-]{1,120}", key):
            raise QueryError(f"invalid attribute name {key!r}")
        # Attributes are stored as compact JSON; match the exact "key": "value" pair.
        import json

        pair = json.dumps({key: value})[1:-1]
        return TelemetryEvent.attributes.ilike(_like(pair), escape="\\")
    column = FIELDS.get(field)
    if column is None:
        raise QueryError(f"unknown field {field!r}; use service, severity, kind, trace, name, duration or attr.<key>")
    return column == (value.lower() if field in {"trace", "kind"} else value)


def parse(text: str):
    """Return a SQLAlchemy condition for the query text, or None for an empty query."""
    if len(text) > 500:
        raise QueryError("query is too long")
    conditions = []
    for negate, quoted, bare in _TOKEN.findall(text or ""):
        if not bare:
            if not quoted:
                continue
            condition = _term(None, quoted)
        else:
            token = bare
            match = _DURATION.match(token)
            if match:
                op, number = match.group(1), float(match.group(2))
                column = TelemetryEvent.duration_ms
                condition = {">": column > number, ">=": column >= number, "<": column < number, "<=": column <= number}[op]
            elif ":" in token and not token.startswith(":"):
                field, value = token.split(":", 1)
                if not value:
                    raise QueryError(f"{field}: needs a value")
                condition = _term(field.lower(), value)
            else:
                condition = _term(None, token)
        conditions.append(not_(condition) if negate else condition)
    if len(conditions) > 20:
        raise QueryError("at most 20 terms")
    return and_(*conditions) if conditions else None
