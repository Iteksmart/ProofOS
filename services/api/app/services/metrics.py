"""Operating measurements for Prometheus (GET /metrics).

The API runs as several processes and a scrape reaches only one of them, so each process counts in memory and adds its
counts to one shared Redis hash every few seconds. Any process can then report the total for all of them, and the totals
survive a restart. Without Redis (one process, tests) the totals stay in memory.
"""
from __future__ import annotations

import datetime as dt
import logging
import threading
import time

from app.services import push_bridge

log = logging.getLogger("proofos.metrics")

COUNTS_KEY = "proofos:metrics:v1:counts"
TIMES_KEY = "proofos:metrics:v1:times"
FLUSH_SECONDS = 5
BUCKETS = (0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 90)
METHODS = {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"}

REQUESTS = "proofos_http_requests_total"
ROUTE_SECONDS = "proofos_http_request_seconds_total"
DURATION = "proofos_http_request_duration_seconds"
JOB_ERRORS = "proofos_background_job_errors_total"
JOB_LAST = "proofos_background_job_last_run_timestamp_seconds"

_lock = threading.Lock()
_pending: dict[str, float] = {}  # counted here, not yet in the shared totals
_pending_times: dict[str, float] = {}
_totals: dict[str, float] = {}  # used only without Redis
_times: dict[str, float] = {}
_flusher: threading.Thread | None = None


def _sample(name: str, **labels: str) -> str:
    if not labels:
        return name
    quoted = (str(v).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") for v in labels.values())
    return name + "{" + ",".join(f'{k}="{v}"' for k, v in zip(labels, quoted)) + "}"


def route_name(scope: dict) -> str:
    """The route's template ("/v1/tickets/{ticket_id}"), never the address itself, so ids do not each become a series.

    Newer FastAPI versions report the template without the prefix the router was included under; the prefix is then what
    comes before the part of the address that the template matches.
    """
    route = scope.get("route")
    template, regex = getattr(route, "path", None), getattr(route, "path_regex", None)
    if template is None or regex is None:
        return "unmatched"
    path = scope.get("path", "")
    for i in [n for n, ch in enumerate(path) if ch == "/"] + [len(path)]:
        if regex.match(path[i:]):
            return path[:i] + template
    return template


def request_done(method: str, route: str, status: int, seconds: float) -> None:
    method = method if method in METHODS else "OTHER"  # the client chooses this text
    adds = {_sample(REQUESTS, method=method, route=route, status=str(status)): 1.0,
            _sample(ROUTE_SECONDS, method=method, route=route): seconds,
            f"{DURATION}_sum": seconds, f"{DURATION}_count": 1.0}
    adds.update({_sample(f"{DURATION}_bucket", le=str(b)): 1.0 for b in BUCKETS if seconds <= b})
    with _lock:
        for key, amount in adds.items():
            _pending[key] = _pending.get(key, 0.0) + amount


def job_ran(job: str) -> None:
    with _lock:
        _pending_times[_sample(JOB_LAST, job=job)] = time.time()


def job_failed(job: str) -> None:
    key = _sample(JOB_ERRORS, job=job)
    with _lock:
        _pending[key] = _pending.get(key, 0.0) + 1


def flush() -> bool:
    """Move this process's counts into the totals. If Redis is away they are kept for the next try."""
    global _pending, _pending_times
    with _lock:
        counts, times = _pending, _pending_times
        _pending, _pending_times = {}, {}
        if not push_bridge.enabled():
            for key, amount in counts.items():
                _totals[key] = _totals.get(key, 0.0) + amount
            _times.update(times)
            return True
    if not counts and not times:
        return True
    try:
        pipe = push_bridge.client().pipeline(transaction=True)
        for key, amount in counts.items():
            pipe.hincrbyfloat(COUNTS_KEY, key, amount)
        if times:
            pipe.hset(TIMES_KEY, mapping=times)
        pipe.execute()
        return True
    except Exception as exc:  # noqa: BLE001 - measuring must never stop the API
        log.warning("metrics could not be shared: %s", exc)
        with _lock:
            for key, amount in counts.items():
                _pending[key] = _pending.get(key, 0.0) + amount
            _pending_times = {**times, **_pending_times}
        return False


def start() -> None:
    """Share this process's counts every few seconds. Needed only when several processes share totals."""
    global _flusher
    if _flusher or not push_bridge.enabled():
        return

    def loop() -> None:
        while True:
            time.sleep(FLUSH_SECONDS)
            flush()

    _flusher = threading.Thread(target=loop, name="metrics", daemon=True)
    _flusher.start()


def _shared() -> tuple[dict[str, float], dict[str, float]] | None:
    """Totals for every process, or None when they cannot be read."""
    if not flush():
        return None
    if not push_bridge.enabled():
        with _lock:
            return dict(_totals), dict(_times)
    try:
        client = push_bridge.client()
        return tuple({k.decode(): float(v) for k, v in client.hgetall(key).items()} for key in (COUNTS_KEY, TIMES_KEY))
    except Exception as exc:  # noqa: BLE001
        log.warning("shared metrics could not be read: %s", exc)
        return None


def _platform(add) -> None:
    """Counts across every workspace, read at the time of the scrape. No names or ids."""
    from sqlalchemy import func

    from app.core.db import SessionLocal
    from app.models.models import Alert, Device, ScriptRun

    unfinished = ("pending", "running", "cancelling")
    with SessionLocal() as db:
        devices = db.query(Device.status, func.count()).group_by(Device.status).all()
        runs = dict(db.query(ScriptRun.status, func.count()).filter(ScriptRun.status.in_(unfinished)).group_by(ScriptRun.status).all())
        alerts = db.query(Alert.severity, func.count()).filter(Alert.acked.is_(False)).group_by(Alert.severity).all()
    add("proofos_devices", "gauge", "Computers by status.", {_sample("proofos_devices", status=s): n for s, n in devices})
    add("proofos_script_runs", "gauge", "Script runs that have not finished.",
        {_sample("proofos_script_runs", status=s): runs.get(s, 0) for s in unfinished})
    add("proofos_alerts_unacknowledged", "gauge", "Alerts nobody has acknowledged.",
        {_sample("proofos_alerts_unacknowledged", severity=s): n for s, n in alerts})


def render() -> str:
    """The Prometheus text format. Whatever cannot be measured is left out, never reported as zero."""
    from app.services import readiness

    lines: list[str] = []

    def add(name: str, kind: str, about: str, samples: dict[str, float]) -> None:
        if samples:
            lines.extend((f"# HELP {name} {about}", f"# TYPE {name} {kind}"))
            lines.extend(f"{key} {int(v) if float(v).is_integer() else repr(float(v))}" for key, v in samples.items())

    checks = readiness.checks()
    add("proofos_dependency_up", "gauge", "1 if ProofOS can use what it depends on.",
        {_sample("proofos_dependency_up", dependency=k): int(ok) for k, ok in checks.items()})
    if checks["database"]:
        try:
            _platform(add)
        except Exception as exc:  # noqa: BLE001 - the rest is still worth reporting
            log.warning("platform metrics could not be read: %s", exc)
    shared = _shared()
    if shared:
        counts, times = shared

        def starting(name: str) -> dict[str, float]:
            return {k: counts[k] for k in sorted(counts) if k.partition("{")[0] == name}

        add(REQUESTS, "counter", "Requests answered, by route and status.", starting(REQUESTS))
        add(ROUTE_SECONDS, "counter", "Time spent until the response started, by route.", starting(ROUTE_SECONDS))
        if counts.get(f"{DURATION}_count"):
            histogram = {_sample(f"{DURATION}_bucket", le=str(b)): counts.get(_sample(f"{DURATION}_bucket", le=str(b)), 0) for b in BUCKETS}
            histogram[_sample(f"{DURATION}_bucket", le="+Inf")] = counts[f"{DURATION}_count"]
            histogram.update({f"{DURATION}_{part}": counts[f"{DURATION}_{part}"] for part in ("sum", "count")})
            add(DURATION, "histogram", "Time until the response started, all routes.", histogram)
        add(JOB_LAST, "gauge", "When each background job last finished a pass.", dict(sorted(times.items())))
        add(JOB_ERRORS, "counter", "Background job passes that failed.", starting(JOB_ERRORS))
    add("proofos_metrics_rendered_timestamp_seconds", "gauge", "When this page was made.",
        {"proofos_metrics_rendered_timestamp_seconds": round(dt.datetime.now(dt.timezone.utc).timestamp(), 3)})
    return "\n".join(lines) + "\n"
