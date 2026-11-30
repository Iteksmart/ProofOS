"""Agent-fleet load test against a running ProofOS API.

    python scripts/load_test.py --api http://127.0.0.1:8000 --devices 1000 --sockets 500

Phases (each reports throughput, p50/p95/p99 latency and errors):
  1. enroll       create N devices in a fresh test organization
  2. heartbeat    every device sends `--rounds` heartbeats, `--concurrency` at a time
  3. connect      `--sockets` agents open the push channel at once (reconnect storm)
  4. fan-out      one bulk command to every connected agent; time until each socket receives its job notice
  5. cleanup      the test devices are deleted (skip with --keep)

Writes a JSON report to scripts/ci-reports/load-<timestamp>.json. Uses only test data it creates.
"""
from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import pathlib
import statistics
import time

import httpx
import websockets


def summarize(name: str, latencies: list[float], errors: int, seconds: float) -> dict:
    ok = sorted(latencies)

    def pct(p: float) -> float | None:
        return round(ok[min(len(ok) - 1, int(len(ok) * p))] * 1000, 1) if ok else None

    row = {"phase": name, "ok": len(ok), "errors": errors, "seconds": round(seconds, 2),
           "per_second": round(len(ok) / seconds, 1) if seconds else None,
           "p50_ms": pct(0.50), "p95_ms": pct(0.95), "p99_ms": pct(0.99),
           "mean_ms": round(statistics.fmean(ok) * 1000, 1) if ok else None}
    print(f"{name:<10} ok={row['ok']:<6} err={errors:<4} {row['per_second']}/s  p50={row['p50_ms']}ms  p95={row['p95_ms']}ms  p99={row['p99_ms']}ms")
    return row


async def gather_limited(n: int, limit: int, make):
    sem = asyncio.Semaphore(limit)
    latencies: list[float] = []
    errors: list[str] = []

    async def one(i: int):
        async with sem:
            start = time.perf_counter()
            try:
                await make(i)
                latencies.append(time.perf_counter() - start)
            except Exception as exc:  # noqa: BLE001 - counted, reported
                errors.append(f"{type(exc).__name__}: {str(exc)[:120]}")

    await asyncio.gather(*(one(i) for i in range(n)))
    return latencies, errors


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://127.0.0.1:8000")
    ap.add_argument("--devices", type=int, default=500)
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--sockets", type=int, default=250)
    ap.add_argument("--concurrency", type=int, default=50)
    ap.add_argument("--keep", action="store_true")
    args = ap.parse_args()
    report = {"started_at": dt.datetime.now(dt.timezone.utc).isoformat(), "api": args.api, "config": vars(args), "phases": []}
    limits = httpx.Limits(max_connections=args.concurrency, max_keepalive_connections=args.concurrency)
    async with httpx.AsyncClient(base_url=args.api, timeout=60, limits=limits) as http:
        auth = (await http.post("/v1/auth/bootstrap", json={"name": f"Load test {int(time.time())}"})).raise_for_status().json()
        user = {"Authorization": f"Bearer {auth['access_token']}"}
        org_id = auth["org"]["id"]
        devices: list[dict] = [None] * args.devices  # type: ignore[list-item]

        async def enroll(i: int):
            r = await http.post("/v1/devices", headers=user, json={"org_id": org_id, "hostname": f"load-{i:05d}", "os": "Ubuntu 24.04"})
            r.raise_for_status()
            devices[i] = r.json()

        t = time.perf_counter()
        lat, err = await gather_limited(args.devices, args.concurrency, enroll)
        report["phases"].append(summarize("enroll", lat, len(err), time.perf_counter() - t))
        devices = [d for d in devices if d]

        async def beat(i: int):
            d = devices[i % len(devices)]
            r = await http.post(f"/v1/devices/{d['id']}/heartbeat", headers={"X-Agent-Token": d["device_secret"]},
                                json={"cpu": 12.5, "disk": 40.0, "mem": 55.0, "agent_version": "2.3.0", "status": "online"})
            r.raise_for_status()

        t = time.perf_counter()
        lat, err = await gather_limited(len(devices) * args.rounds, args.concurrency, beat)
        report["phases"].append(summarize("heartbeat", lat, len(err), time.perf_counter() - t))
        report["heartbeat_errors_sample"] = err[:5]

        ws_base = args.api.replace("http://", "ws://").replace("https://", "wss://")
        sockets: dict[int, websockets.ClientConnection] = {}
        targets = devices[: args.sockets]

        async def connect(i: int):
            d = targets[i]
            ws = await websockets.connect(f"{ws_base}/v1/agent/ws?device_id={d['id']}", additional_headers={"X-Agent-Token": d["device_secret"]},
                                          open_timeout=30, max_size=2**20)
            assert json.loads(await asyncio.wait_for(ws.recv(), 30)) == {"type": "jobs"}
            await ws.send(json.dumps({"type": "hello", "version": "2.3.0", "capabilities": ["signed-jobs", "push"]}))
            sockets[d["id"]] = ws

        t = time.perf_counter()
        lat, err = await gather_limited(len(targets), len(targets), connect)  # everyone at once
        report["phases"].append(summarize("connect", lat, len(err), time.perf_counter() - t))
        report["connect_errors_sample"] = err[:5]

        received: dict[int, float] = {}

        async def wait_notice(device_id: int, ws):
            try:
                while True:
                    msg = json.loads(await asyncio.wait_for(ws.recv(), 60))
                    if msg.get("type") == "jobs":
                        received[device_id] = time.perf_counter()
                        return
            except Exception:  # noqa: BLE001
                return

        waiters = [asyncio.create_task(wait_notice(i, ws)) for i, ws in sockets.items()]
        ids = list(sockets)
        t = time.perf_counter()
        async def bulk(chunk):  # the bulk endpoint takes up to 200 devices per call; an operator console sends them together
            (await http.post("/v1/agent/fleet/exec", headers=user, json={"device_ids": chunk, "body": "uptime"})).raise_for_status()
        await asyncio.gather(*(bulk(ids[s:s + 200]) for s in range(0, len(ids), 200)))
        await asyncio.gather(*waiters)
        fan = [received[i] - t for i in ids if i in received]
        report["phases"].append(summarize("fan-out", fan, len(ids) - len(fan), time.perf_counter() - t))
        for ws in sockets.values():
            await ws.close()

        if not args.keep:
            async def remove(i: int):
                (await http.delete(f"/v1/devices/{devices[i]['id']}", headers=user)).raise_for_status()
            lat, err = await gather_limited(len(devices), args.concurrency, remove)
            report["cleanup"] = {"deleted": len(lat), "errors": len(err)}

    out = pathlib.Path(__file__).parent / "ci-reports" / f"load-{dt.datetime.now():%Y%m%d-%H%M%S}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"report: {out}")
    return 0 if all(p["errors"] == 0 for p in report["phases"]) else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
