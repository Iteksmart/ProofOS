"""A small search language for logs and spans.

    service:checkout severity:error kind:span trace:4bf9... duration>500 -service:health "payment failed" timeout

Terms are ANDed. `field:value` filters exactly, `-` negates, `duration` takes > >= < <= in ms,
`attr.<key>:value` matches an attribute, and anything else is free text over the message and span name.

`terms()` parses once; `parse()` builds a SQLAlchemy condition (PostgreSQL store) and
`to_clickhouse()` builds a parameterized ClickHouse WHERE clause (ClickHouse store).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass

from sqlalchemy import and_, not_, or_

from app.models.models import TelemetryEvent

FIELDS = ("service", "kind", "trace", "name", "severity")
ERRORS = ("ERROR", "FATAL", "CRITICAL")
_TOKEN = re.compile(r'(-?)(?:"([^"]*)"|(\S+))')
_DURATION = re.compile(r"^duration(>=|<=|>|<)(\d+(?:\.\d+)?)$")
_ATTR_KEY = re.compile(r"[A-Za-z0-9_.\-]{1,120}")


class QueryError(ValueError):
    pass


@dataclass(frozen=True)
class Term:
    negate: bool
    kind: str  # text | field | attr | duration
    field: str = ""
    value: str = ""
    op: str = ""
    number: float = 0.0


def terms(text: str) -> list[Term]:
    if len(text or "") > 500:
        raise QueryError("query is too long")
    out: list[Term] = []
    for negate, quoted, bare in _TOKEN.findall(text or ""):
        neg = bool(negate)
        if not bare:
            if quoted:
                out.append(Term(neg, "text", value=quoted))
            continue
        match = _DURATION.match(bare)
        if match:
            out.append(Term(neg, "duration", op=match.group(1), number=float(match.group(2))))
        elif ":" in bare and not bare.startswith(":"):
            field, value = bare.split(":", 1)
            field = field.lower()
            if not value:
                raise QueryError(f"{field}: needs a value")
            if field.startswith("attr."):
                if not _ATTR_KEY.fullmatch(field[5:]):
                    raise QueryError(f"invalid attribute name {field[5:]!r}")
                out.append(Term(neg, "attr", field=field[5:], value=value))
            elif field in FIELDS:
                out.append(Term(neg, "field", field=field, value=value))
            else:
                raise QueryError(f"unknown field {field!r}; use service, severity, kind, trace, name, duration or attr.<key>")
        else:
            out.append(Term(neg, "text", value=bare))
    if len(out) > 20:
        raise QueryError("at most 20 terms")
    return out


def _like(value: str) -> str:
    return "%" + value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _attr_pair(key: str, value: str) -> str:
    return json.dumps({key: value})[1:-1]  # attributes are stored as compact JSON: "key": "value"


# ----------------------------------------------------------------------------- PostgreSQL

def _sa(term: Term):
    if term.kind == "text":
        needle = _like(term.value)
        return or_(TelemetryEvent.body.ilike(needle, escape="\\"), TelemetryEvent.name.ilike(needle, escape="\\"))
    if term.kind == "duration":
        c = TelemetryEvent.duration_ms
        return {">": c > term.number, ">=": c >= term.number, "<": c < term.number, "<=": c <= term.number}[term.op]
    if term.kind == "attr":
        return TelemetryEvent.attributes.ilike(_like(_attr_pair(term.field, term.value)), escape="\\")
    if term.field == "severity":
        return TelemetryEvent.severity.in_(ERRORS) if term.value.lower() in {"error", "errors"} else TelemetryEvent.severity == term.value.upper()
    column = {"service": TelemetryEvent.service, "kind": TelemetryEvent.kind, "trace": TelemetryEvent.trace_id, "name": TelemetryEvent.name}[term.field]
    return column == (term.value.lower() if term.field in {"trace", "kind"} else term.value)


def parse(text: str):
    """SQLAlchemy condition for the query text, or None for an empty query."""
    conditions = [not_(_sa(t)) if t.negate else _sa(t) for t in terms(text)]
    return and_(*conditions) if conditions else None


# ----------------------------------------------------------------------------- ClickHouse

def to_clickhouse(text: str, params: dict) -> str:
    """A WHERE fragment using ClickHouse query parameters ({name:Type}); values go into `params`, never the SQL."""
    parts = []
    for t in terms(text):
        n = f"q{len(params)}"
        if t.kind == "text":
            params[n] = t.value
            sql = f"(positionCaseInsensitive(body, {{{n}:String}}) > 0 OR positionCaseInsensitive(name, {{{n}:String}}) > 0)"
        elif t.kind == "duration":
            params[n] = t.number
            sql = f"duration_ms {t.op} {{{n}:Float64}}"
        elif t.kind == "attr":
            params[n] = _attr_pair(t.field, t.value)
            sql = f"positionCaseInsensitive(attributes, {{{n}:String}}) > 0"
        elif t.field == "severity" and t.value.lower() in {"error", "errors"}:
            sql = "severity IN ('ERROR', 'FATAL', 'CRITICAL')"
        else:
            column = {"service": "service", "kind": "kind", "trace": "trace_id", "name": "name", "severity": "severity"}[t.field]
            value = t.value.upper() if t.field == "severity" else t.value.lower() if t.field in {"trace", "kind"} else t.value
            params[n] = value
            sql = f"{column} = {{{n}:String}}"
        parts.append(f"NOT ({sql})" if t.negate else sql)
    return " AND ".join(parts)
