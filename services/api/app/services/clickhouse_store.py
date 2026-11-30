"""ClickHouse storage for logs, spans and metrics (PROOFOS_TELEMETRY_STORE=clickhouse).

Uses ClickHouse's HTTP interface with server-side query parameters, so no user value is ever
spliced into SQL. Tables are partitioned by month and expire through ClickHouse TTLs; every
query is scoped by org_id. Return shapes match the PostgreSQL endpoints exactly.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import threading

import httpx

from app.services import telemetry_query

_ready = False
_lock = threading.Lock()
_client: httpx.Client | None = None


def enabled() -> bool:
    return os.getenv("PROOFOS_TELEMETRY_STORE", "postgres").lower() == "clickhouse"


def _http() -> httpx.Client:
    global _client
    if _client is None:
        _client = httpx.Client(base_url=os.getenv("CLICKHOUSE_URL", "http://clickhouse:8123"), timeout=30,
            auth=(os.getenv("CLICKHOUSE_USER", "proofos"), os.getenv("CLICKHOUSE_PASSWORD", "")))
    return _client


def _retention_days() -> int:
    return max(1, min(int(os.getenv("PROOFOS_TELEMETRY_RETENTION_DAYS", "30") or 30), 400))


def _db() -> str:
    return os.getenv("CLICKHOUSE_DATABASE", "proofos")


def run(sql: str, params: dict | None = None, data: bytes | None = None) -> str:
    query = {"database": _db(), **{f"param_{k}": (v if isinstance(v, str) else json.dumps(v) if isinstance(v, list) else str(v)) for k, v in (params or {}).items()}}
    if data is None:
        r = _http().post("/", params=query, content=sql.encode())
    else:
        r = _http().post("/", params={**query, "query": sql}, content=data)
    if r.status_code != 200:
        raise RuntimeError(f"ClickHouse error {r.status_code}: {r.text[:300]}")
    return r.text


def rows(sql: str, params: dict | None = None) -> list[dict]:
    text = run(sql + " FORMAT JSONEachRow", params)
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def ensure_schema() -> None:
    global _ready
    if _ready:
        return
    with _lock:
        if _ready:
            return
        days = _retention_days()
        _http().post("/", content=f"CREATE DATABASE IF NOT EXISTS {_db()}".encode()).raise_for_status()
        run(f"""CREATE TABLE IF NOT EXISTS telemetry_events (
            id UInt64 DEFAULT rand64(), org_id UInt32, kind LowCardinality(String), service LowCardinality(String),
            trace_id String, span_id String, parent_span_id String, name String, severity LowCardinality(String),
            body String, duration_ms Float64, attributes String,
            observed_at DateTime64(6, 'UTC'), received_at DateTime64(6, 'UTC'),
            INDEX trace_idx trace_id TYPE bloom_filter GRANULARITY 4
        ) ENGINE = MergeTree PARTITION BY toYYYYMM(observed_at) ORDER BY (org_id, observed_at, service)
        TTL toDateTime(received_at) + INTERVAL {days} DAY""")
        run(f"""CREATE TABLE IF NOT EXISTS telemetry_metrics (
            org_id UInt32, service LowCardinality(String), name LowCardinality(String), kind LowCardinality(String),
            unit LowCardinality(String), value Float64, attributes String,
            observed_at DateTime64(6, 'UTC'), received_at DateTime64(6, 'UTC')
        ) ENGINE = MergeTree PARTITION BY toYYYYMM(observed_at) ORDER BY (org_id, name, service, observed_at)
        TTL toDateTime(received_at) + INTERVAL {days} DAY""")
        _ready = True


def _ts(value: dt.datetime) -> str:
    return value.astimezone(dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")


def _parse_ts(value: str) -> dt.datetime:
    return dt.datetime.fromisoformat(value.replace(" ", "T")).replace(tzinfo=dt.timezone.utc)


def insert(table: str, org_id: int, items: list[dict], received: dt.datetime) -> None:
    ensure_schema()
    lines = []
    for item in items:
        row = {**item, "org_id": org_id, "attributes": json.dumps(item["attributes"]),
               "observed_at": _ts(item["observed_at"]), "received_at": _ts(received)}
        lines.append(json.dumps(row))
    run(f"INSERT INTO {table} FORMAT JSONEachRow", data=("\n".join(lines) + "\n").encode())


def span_owners(org_id: int, trace_ids: set[str]) -> list[tuple[str, str, str]]:
    ensure_schema()
    found = rows("SELECT trace_id, span_id, service FROM telemetry_events WHERE org_id = {org:UInt32} AND kind = 'span' "
                 "AND trace_id IN {ids:Array(String)}", {"org": org_id, "ids": sorted(trace_ids)})
    return [(r["trace_id"], r["span_id"], r["service"]) for r in found]


def _event(r: dict) -> dict:
    try:
        attributes = json.loads(r.get("attributes") or "{}")
    except ValueError:
        attributes = {}
    return {"id": int(r["id"]), "kind": r["kind"], "service": r["service"], "trace_id": r["trace_id"], "span_id": r["span_id"],
            "parent_span_id": r["parent_span_id"], "name": r["name"], "severity": r["severity"], "body": r["body"],
            "duration_ms": float(r["duration_ms"]), "attributes": attributes,
            "observed_at": _parse_ts(r["observed_at"]), "received_at": _parse_ts(r["received_at"])}


def events(org_id: int, *, kind=None, service=None, severity=None, trace_id=None, q=None, query_text=None, minutes=None, limit=100) -> list[dict]:
    ensure_schema()
    params: dict = {"org": org_id, "limit": limit}
    where = ["org_id = {org:UInt32}"]
    if kind:
        params["kind"] = kind
        where.append("kind = {kind:String}")
    if service:
        params["service"] = service
        where.append("service = {service:String}")
    if severity == "errors":
        where.append("severity IN ('ERROR', 'FATAL', 'CRITICAL')")
    elif severity:
        params["sev"] = severity.upper()
        where.append("severity = {sev:String}")
    if trace_id:
        params["trace"] = trace_id.lower()
        where.append("trace_id = {trace:String}")
    if q:
        params["needle"] = q
        where.append("(positionCaseInsensitive(body, {needle:String}) > 0 OR positionCaseInsensitive(name, {needle:String}) > 0)")
    if query_text:
        clause = telemetry_query.to_clickhouse(query_text, params)
        if clause:
            where.append(clause)
    if minutes:
        params["minutes"] = minutes
        where.append("observed_at >= now64(6) - toIntervalMinute({minutes:UInt32})")
    return [_event(r) for r in rows(f"SELECT * FROM telemetry_events WHERE {' AND '.join(where)} "
                                    "ORDER BY observed_at DESC, id DESC LIMIT {limit:UInt32}", params)]


def count(org_id: int, query_text: str, minutes: int) -> int:
    ensure_schema()
    params: dict = {"org": org_id, "minutes": minutes}
    where = ["org_id = {org:UInt32}", "observed_at >= now64(6) - toIntervalMinute({minutes:UInt32})"]
    clause = telemetry_query.to_clickhouse(query_text or "", params)
    if clause:
        where.append(clause)
    found = rows(f"SELECT count() AS n FROM telemetry_events WHERE {' AND '.join(where)}", params)
    return int(found[0]["n"]) if found else 0


def services(org_id: int, minutes: int) -> list[dict]:
    ensure_schema()
    found = rows("""SELECT service,
        countIf(kind = 'span') AS spans, countIf(kind = 'span' AND severity IN ('ERROR','FATAL','CRITICAL')) AS span_errors,
        countIf(kind = 'log') AS logs, countIf(kind = 'log' AND severity IN ('ERROR','FATAL','CRITICAL')) AS log_errors,
        quantileIf(0.95)(duration_ms, kind = 'span') AS p95, max(received_at) AS last_received_at
        FROM telemetry_events WHERE org_id = {org:UInt32} AND received_at >= now64(6) - toIntervalMinute({minutes:UInt32})
        GROUP BY service ORDER BY service""", {"org": org_id, "minutes": minutes})
    out = []
    for r in found:
        spans = int(r["spans"])
        out.append({"service": r["service"], "spans": spans, "span_errors": int(r["span_errors"]), "logs": int(r["logs"]),
                    "log_errors": int(r["log_errors"]), "last_received_at": _parse_ts(r["last_received_at"]),
                    "p95_ms": round(float(r["p95"]), 2) if spans and r["p95"] is not None else None,
                    "error_rate": round(int(r["span_errors"]) / spans, 4) if spans else None})
    return out


def trace(org_id: int, trace_id: str) -> list[dict]:
    ensure_schema()
    return [_event(r) for r in rows("SELECT * FROM telemetry_events WHERE org_id = {org:UInt32} AND trace_id = {trace:String} "
                                    "ORDER BY observed_at, id LIMIT 1000", {"org": org_id, "trace": trace_id})]


def metric_names(org_id: int, minutes: int) -> list[dict]:
    ensure_schema()
    return rows("SELECT DISTINCT service, name, unit FROM telemetry_metrics WHERE org_id = {org:UInt32} "
                "AND observed_at >= now64(6) - toIntervalMinute({minutes:UInt32}) ORDER BY service, name, unit LIMIT 500",
                {"org": org_id, "minutes": minutes})


def metric_series(org_id: int, name: str, service: str | None, minutes: int, points: int) -> list[dict]:
    """Bucketed in ClickHouse: one row per bucket, not one per sample."""
    ensure_schema()
    now = dt.datetime.now(dt.timezone.utc)
    since = now - dt.timedelta(minutes=minutes)
    step = minutes * 60 / points
    params = {"org": org_id, "name": name, "since": _ts(since), "step": step, "points": points}
    where = "org_id = {org:UInt32} AND name = {name:String} AND observed_at >= toDateTime64({since:String}, 6, 'UTC')"
    if service:
        params["service"] = service
        where += " AND service = {service:String}"
    found = rows(f"""SELECT least({{points:UInt32}} - 1, toUInt32(floor(dateDiff('millisecond', toDateTime64({{since:String}}, 6, 'UTC'), observed_at) / 1000 / {{step:Float64}}))) AS bucket,
        avg(value) AS avg, min(value) AS min, max(value) AS max, count() AS count
        FROM telemetry_metrics WHERE {where} GROUP BY bucket ORDER BY bucket""", params)
    return [{"t": (since + dt.timedelta(seconds=int(r["bucket"]) * step)).isoformat(), "avg": round(float(r["avg"]), 4),
             "min": float(r["min"]), "max": float(r["max"]), "count": int(r["count"])} for r in found]
