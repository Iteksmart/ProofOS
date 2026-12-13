"""The agent runtime: heartbeat, inventory, push channel, verified job execution and result delivery."""
from __future__ import annotations

import concurrent.futures
import json
import logging
import pathlib
import sys
import threading
import time

import httpx

from proofos_agent import __version__, backups, executor, inventory, jobs, defence, monitors, netconfig, netdev, netflow, power, security, traps, updater
from proofos_agent.config import Config
from proofos_agent.state import State

log = logging.getLogger("proofos-agent")
CAPABILITIES = ["signed-jobs", "push", "stream-output", "cancel", "spool", "self-update", "lockdown", "terminal", "monitors", "network-collector", "backups", "netconfig", "power", "security", "defence", "snmp-traps", "netflow",
                "shell:sh", "shell:bash", "shell:cmd", "shell:powershell", "shell:pwsh", "shell:python"]


class Agent:
    def __init__(self, cfg: Config) -> None:
        from proofos_agent.network import prepare_proxy_environment

        prepare_proxy_environment()
        self.cfg = cfg
        self.state = State(cfg.state)
        self.http = httpx.Client(base_url=cfg.api.rstrip("/"), timeout=20, verify=cfg.verify(),
            headers={"X-Agent-Token": cfg.token, "User-Agent": f"proofos-agent/{__version__}"})
        self.wake = threading.Event()
        self.update_now = threading.Event()
        self.stop = threading.Event()
        self.pool = concurrent.futures.ThreadPoolExecutor(max_workers=max(1, cfg.max_concurrency), thread_name_prefix="job")
        self.backup_pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="backup")  # never competes with jobs
        self.running: dict[int, executor.Running] = {}
        self.terminals: dict = {}
        self._ws = None
        self._ws_lock = threading.Lock()
        self.exit_code = 0

    # ---------------------------------------------------------------- push
    def _ws_url(self) -> str:
        base = self.cfg.api.rstrip("/")
        base = "wss://" + base[8:] if base.startswith("https://") else "ws://" + base.removeprefix("http://")
        return f"{base}/v1/agent/ws?device_id={self.cfg.device_id}"

    def push_loop(self) -> None:
        from websockets.sync.client import connect

        delay = 2
        while not self.stop.is_set():
            try:
                ssl_ctx = None
                if self.cfg.api.startswith("https://"):
                    import ssl

                    ssl_ctx = ssl.create_default_context(cafile=self.cfg.ca_bundle or None)
                with connect(self._ws_url(), additional_headers={"X-Agent-Token": self.cfg.token}, ssl=ssl_ctx,
                             open_timeout=15, close_timeout=5, max_size=2**20) as ws:
                    with self._ws_lock:
                        self._ws = ws
                    ws.send(json.dumps({"type": "hello", "version": __version__, "capabilities": CAPABILITIES}))
                    log.info("push channel connected")
                    delay = 2
                    last_ping = time.monotonic()
                    while not self.stop.is_set():
                        try:
                            raw = ws.recv(timeout=5)
                        except TimeoutError:
                            raw = None
                        if raw:
                            self._on_push(json.loads(raw))
                        if time.monotonic() - last_ping > 25:
                            ws.send(json.dumps({"type": "ping"}))
                            last_ping = time.monotonic()
            except Exception as exc:  # noqa: BLE001 - reconnect forever with backoff; polling covers the gap
                log.info("push channel unavailable (%s); retrying in %ss", type(exc).__name__, delay)
            finally:
                with self._ws_lock:
                    self._ws = None
            self.stop.wait(delay)
            delay = min(delay * 2, 60)

    def _on_push(self, msg: dict) -> None:
        if msg.get("type") == "jobs":
            self.wake.set()
        elif msg.get("type") == "update":
            log.info("update check requested by the server")
            self.update_now.set()
            self.wake.set()
        elif msg.get("type") == "cancel" and isinstance(msg.get("run_id"), int):
            handle = self.running.get(msg["run_id"])
            if handle:
                log.info("cancel requested run=%s", msg["run_id"])
                handle.cancelled.set()
        elif str(msg.get("type", "")).startswith("term."):
            self._on_terminal(msg)

    # ---------------------------------------------------------------- terminal
    def _push(self, payload: dict) -> None:
        with self._ws_lock:
            ws = self._ws
        if ws is not None:
            ws.send(json.dumps(payload))

    def _on_terminal(self, msg: dict) -> None:
        from proofos_agent.terminal import TerminalSession

        kind, sid = msg.get("type"), msg.get("session")
        if kind == "term.open":
            env_sid = (msg.get("envelope") or {}).get("session_id")
            try:
                env = jobs.check_terminal(msg, public_key_hex=self.cfg.server_key, device_id=self.cfg.device_id)
                blocked = jobs.policy_block("", allow_commands=self.cfg.allow_commands, deny_patterns=[], locked=self.state.locked)
                if blocked:
                    raise jobs.Rejected(blocked)
            except jobs.Rejected as exc:
                log.warning("terminal refused session=%s: %s", env_sid, exc)
                self._push({"type": "term.exit", "session": env_sid, "code": None, "reason": f"refused by agent: {exc}"})
                return
            log.info("terminal opened session=%s for %s", env["session_id"], env.get("requested_by"))
            self.terminals[env["session_id"]] = TerminalSession(env["session_id"], self._push,
                                                                 int(env.get("cols") or 120), int(env.get("rows") or 32))
            return
        session = self.terminals.get(sid) if isinstance(sid, int) else None
        if session is None:
            return
        if kind == "term.input" and isinstance(msg.get("data"), str):
            session.write(msg["data"][:8192])
        elif kind == "term.resize":
            session.resize(int(msg.get("cols") or 120), int(msg.get("rows") or 32))
        elif kind == "term.close":
            session.close("closed by operator")
            self.terminals.pop(sid, None)

    def _send_output(self, run_id: int, chunk: str) -> None:
        with self._ws_lock:
            ws = self._ws
        if ws is not None:
            try:
                ws.send(json.dumps({"type": "output", "run_id": run_id, "chunk": chunk[:60000]}))
                return
            except Exception:  # noqa: BLE001
                pass
        r = self.http.post(f"/v1/agent/runs/{run_id}/output", json={"chunk": chunk[:60000]})
        if r.status_code == 200 and r.json().get("cancel") and run_id in self.running:
            self.running[run_id].cancelled.set()

    # ---------------------------------------------------------------- jobs
    def fetch_jobs(self) -> None:
        r = self.http.get("/v1/agent/jobs", params={"device_id": self.cfg.device_id})
        r.raise_for_status()
        for job in r.json().get("jobs", []):
            run_id = (job.get("envelope") or {}).get("run_id")
            if run_id in self.running:
                continue
            try:
                env = jobs.check(job, public_key_hex=self.cfg.server_key, device_id=self.cfg.device_id, seen=self.state.seen)
            except jobs.Rejected as exc:
                log.warning("rejected job run=%s: %s", run_id, exc)
                if isinstance(run_id, int) and run_id not in self.state.seen:
                    self.state.mark_seen(run_id)
                    self._deliver(run_id, f"[ProofOS agent refused this job: {exc}]", 126)
                continue
            self.state.mark_seen(env["run_id"])
            self.running[env["run_id"]] = executor.Running()
            self.pool.submit(self._execute, env)

    def _execute(self, env: dict) -> None:
        run_id = env["run_id"]
        handle = self.running[run_id]
        try:
            blocked = jobs.policy_block(env["body"], allow_commands=self.cfg.allow_commands,
                deny_patterns=self.cfg.deny_patterns, locked=self.state.locked)
            if blocked:
                log.warning("run=%s blocked: %s", run_id, blocked)
                self._deliver(run_id, f"[ProofOS agent: {blocked}]", 126)
                return
            start = self.http.post(f"/v1/agent/runs/{run_id}/start")
            if start.status_code == 409:
                log.info("run=%s no longer wanted: %s", run_id, start.text[:200])
                return
            start.raise_for_status()
            log.info("exec run=%s name=%s timeout=%ss", run_id, env.get("name"), env.get("timeout_s"))
            output, code = executor.run(env["body"], timeout=int(env.get("timeout_s") or 600), workdir=str(self.state.work),
                on_output=lambda chunk: self._send_output(run_id, chunk), handle=handle)
            self._deliver(run_id, output, code)
            log.info("run=%s finished exit=%s", run_id, code)
        except Exception as exc:  # noqa: BLE001
            log.exception("run=%s failed in the agent", run_id)
            self._deliver(run_id, f"[ProofOS agent error: {exc}]", 1)
        finally:
            self.running.pop(run_id, None)

    def _deliver(self, run_id: int, output: str, exit_code: int) -> None:
        """Report the result, or keep it on disk until the server is reachable."""
        try:
            r = self.http.post(f"/v1/scripts/runs/{run_id}/complete", json={"output": output, "exit_code": exit_code})
            if r.status_code in {200, 404, 409}:
                return
        except httpx.HTTPError:
            pass
        self.state.spool_result(run_id, output, exit_code)
        log.warning("result for run=%s spooled for later delivery", run_id)

    def flush_spool(self) -> None:
        for path in self.state.spooled():
            data = json.loads(path.read_text(encoding="utf-8"))
            r = self.http.post(f"/v1/scripts/runs/{data['run_id']}/complete", json={"output": data["output"], "exit_code": data["exit_code"]})
            if r.status_code in {200, 404, 409}:
                path.unlink()
                log.info("delivered spooled result run=%s", data["run_id"])
            else:
                break

    # ---------------------------------------------------------------- monitors
    def run_monitors(self) -> None:
        r = self.http.get("/v1/agent/monitors", params={"device_id": self.cfg.device_id})
        if r.status_code == 404:  # older server
            return
        r.raise_for_status()
        try:
            due = jobs.check_monitors(r.json(), public_key_hex=self.cfg.server_key, device_id=self.cfg.device_id)
        except jobs.Rejected as exc:
            log.warning("monitor list rejected: %s", exc)
            return
        for item in due:
            result = monitors.run(item)
            self.http.post(f"/v1/agent/monitors/{item['id']}/result", json={"status": result.status,
                "latency_ms": result.latency_ms, "detail": result.detail[:300],
                "value": None if result.value is None else str(result.value)[:300]})
        self.run_netpolls()
        try:
            self.run_power()
        except Exception as exc:  # noqa: BLE001 - never let power control stop monitoring
            log.warning("power tasks failed: %s", exc)
        try:
            self.run_defence()
        except Exception as exc:  # noqa: BLE001 - containment must never stop monitoring
            log.warning("containment tasks failed: %s", exc)

    # ---------------------------------------------------------------- backups
    def _security_step(self) -> None:
        try:
            self.run_security()
        except Exception as exc:  # noqa: BLE001 - telemetry must never disturb the agent
            log.warning("security telemetry failed: %s", exc)

    def _backups_and_configs(self) -> None:
        for step in (self.run_backups, self.run_netconfigs, self.run_traps):
            try:
                step()
            except Exception as exc:  # noqa: BLE001 - one failing step must not stop the other
                log.warning("%s failed: %s", step.__name__, exc)

    def run_backups(self) -> None:
        r = self.http.get("/v1/agent/backup-tasks", params={"device_id": self.cfg.device_id})
        if r.status_code == 404:  # older server
            return
        r.raise_for_status()
        try:
            tasks = jobs.check_backups(r.json(), public_key_hex=self.cfg.server_key, device_id=self.cfg.device_id)
        except jobs.Rejected as exc:
            log.warning("backup task list rejected: %s", exc)
            return
        for task in tasks:
            self.backup_busy = True
            try:
                log.info("backup task run=%s kind=%s", task["run_id"], task.get("kind"))
                result = backups.run_task(task, self.cfg.state / "backup")
                self.http.post(f"/v1/agent/backup-tasks/{task['run_id']}/result", params={"device_id": self.cfg.device_id}, json=result, timeout=60)
            finally:
                self.backup_busy = False

    # ---------------------------------------------------------------- network config backups (collector)
    def run_netconfigs(self) -> None:
        r = self.http.get("/v1/agent/netconfig-tasks", params={"device_id": self.cfg.device_id})
        if r.status_code == 404:  # older server
            return
        r.raise_for_status()
        try:
            tasks = jobs.check_netconfig(r.json(), public_key_hex=self.cfg.server_key, device_id=self.cfg.device_id)
        except jobs.Rejected as exc:
            log.warning("config backup task list rejected: %s", exc)
            return
        for task in tasks:
            log.info("config backup task=%s host=%s", task["task_id"], task.get("host"))
            result = netconfig.run_task(task)
            self.http.post(f"/v1/agent/netconfig-tasks/{task['task_id']}/result", params={"device_id": self.cfg.device_id}, json=result, timeout=60)

    # ---------------------------------------------------------------- containment
    def run_defence(self) -> None:
        if getattr(self, "_defence", None) is None:
            self._defence = defence.Defence(self.cfg.state, self.cfg.api)
        self._defence.tick()  # isolation always ends by itself when its time is up
        r = self.http.get("/v1/agent/defence-tasks", params={"device_id": self.cfg.device_id})
        if r.status_code == 404:  # older server
            return
        r.raise_for_status()
        try:
            tasks = jobs.check_defence(r.json(), public_key_hex=self.cfg.server_key, device_id=self.cfg.device_id)
        except jobs.Rejected as exc:
            log.warning("defence task list rejected: %s", exc)
            return
        for task in tasks:
            log.warning("containment task=%s action=%s", task["task_id"], task.get("action"))
            result = self._defence.run_task(task)
            self.http.post(f"/v1/agent/defence-tasks/{task['task_id']}/result", params={"device_id": self.cfg.device_id}, json=result, timeout=60)

    # ---------------------------------------------------------------- security telemetry
    def run_security(self) -> None:
        """Fetch the signed policy, look at the machine, send only what is new."""
        if getattr(self, "_collector", None) is None:
            agent_files = [str(p) for p in (self.cfg.state / "config.json", pathlib.Path(sys.argv[0])) if p and pathlib.Path(p).exists()]
            self._collector = security.Collector(self.cfg.state, agent_files)
        r = self.http.get("/v1/agent/security-policy", params={"device_id": self.cfg.device_id})
        if r.status_code == 404:  # older server
            return
        r.raise_for_status()
        try:
            policy = jobs.check_secpolicy(r.json(), public_key_hex=self.cfg.server_key, device_id=self.cfg.device_id)
        except jobs.Rejected as exc:
            log.warning("security policy rejected: %s", exc)
            return
        if not policy["enabled"]:
            return
        events = self._collector.look(policy)
        for i in range(0, len(events), security.MAX_EVENTS):
            self.http.post("/v1/agent/security-events", params={"device_id": self.cfg.device_id}, json={"events": events[i:i + security.MAX_EVENTS]}, timeout=30).raise_for_status()

    # ---------------------------------------------------------------- SNMP traps (collector)
    def run_traps(self) -> None:
        r = self.http.get("/v1/agent/trap-config", params={"device_id": self.cfg.device_id})
        if r.status_code == 404:  # older server
            return
        r.raise_for_status()
        try:
            devices = jobs.check_traps(r.json(), public_key_hex=self.cfg.server_key, device_id=self.cfg.device_id)
        except jobs.Rejected as exc:
            log.warning("trap source list rejected: %s", exc)
            return
        self._run_flows(jobs.flow_sources(r.json()))
        listener = getattr(self, "_traps", None)
        if listener is None:
            if not devices:
                return  # nothing assigned: do not open a port
            listener = self._traps = traps.TrapListener()
        mapping = {}
        for d in devices:
            ip = traps.source_ip(d["host"])
            if ip:
                mapping[ip] = {"id": d["id"], "community": d["community"]}
        listener.set_devices(mapping)
        if devices and not listener.start():
            return
        events = listener.drain()
        if events:
            try:
                self.http.post("/v1/agent/network-traps", params={"device_id": self.cfg.device_id}, json={"events": events}, timeout=30).raise_for_status()
            except Exception:
                listener.events.extendleft(reversed(events))  # keep them for the next try
                raise

    def _run_flows(self, sources: list[dict]) -> None:
        """NetFlow/IPFIX from the same signed list: listen, and send the totals every five minutes."""
        listener = getattr(self, "_flows", None)
        if listener is None:
            if not sources:
                return
            listener = self._flows = netflow.FlowListener()
            self._flows_sent = time.monotonic()
        listener.set_devices({ip: d["id"] for d in sources if (ip := traps.source_ip(d["host"]))})
        if sources and not listener.start():
            return
        if time.monotonic() - self._flows_sent < 300:
            return
        self._flows_sent = time.monotonic()
        summaries = listener.drain()
        if summaries:  # a failed send loses that window: flow totals are a trend, not a ledger
            self.http.post("/v1/agent/network-flows", params={"device_id": self.cfg.device_id}, json={"summaries": summaries}, timeout=30).raise_for_status()

    # ---------------------------------------------------------------- remote power (collector)
    def run_power(self) -> None:
        r = self.http.get("/v1/agent/power-tasks", params={"device_id": self.cfg.device_id})
        if r.status_code == 404:  # older server
            return
        r.raise_for_status()
        try:
            tasks = jobs.check_power(r.json(), public_key_hex=self.cfg.server_key, device_id=self.cfg.device_id)
        except jobs.Rejected as exc:
            log.warning("power task list rejected: %s", exc)
            return
        for task in tasks:
            log.info("power task=%s method=%s action=%s", task["task_id"], task.get("method"), task.get("action"))
            result = power.run_task(task)
            self.http.post(f"/v1/agent/power-tasks/{task['task_id']}/result", params={"device_id": self.cfg.device_id}, json=result, timeout=60)

    # ---------------------------------------------------------------- network devices (collector)
    def run_netpolls(self) -> None:
        r = self.http.get("/v1/agent/netpolls", params={"device_id": self.cfg.device_id})
        if r.status_code == 404:  # older server
            return
        r.raise_for_status()
        try:
            due = jobs.check_netpolls(r.json(), public_key_hex=self.cfg.server_key, device_id=self.cfg.device_id)
        except jobs.Rejected as exc:
            log.warning("network poll list rejected: %s", exc)
            return
        for item in due:
            try:
                result = netdev.poll(item)
            except Exception as exc:  # noqa: BLE001 - one device must not stop the rest
                result = {"reachable": False, "error": f"poll error: {type(exc).__name__}"}
            self.http.post(f"/v1/agent/netpolls/{item['id']}/result", params={"device_id": self.cfg.device_id}, json=result)

    # ---------------------------------------------------------------- loop
    def heartbeat(self) -> None:
        data = inventory.inventory()
        self.http.post(f"/v1/devices/{self.cfg.device_id}/heartbeat", json={"cpu": data["cpu"], "disk": data["disk"],
            "mem": data["mem"], "status": "online", "agent_version": __version__,
            "reboot_required": inventory.reboot_required(), "agent_locked": self.state.locked,
            "agent_spooled": len(self.state.spooled())}).raise_for_status()

    def run_forever(self) -> int:
        log.info("ProofOS agent %s device=%s api=%s", __version__, self.cfg.device_id, self.cfg.api)
        threading.Thread(target=self.push_loop, name="push", daemon=True).start()
        next_beat = next_inventory = next_poll = next_monitors = next_backups = next_security = 0.0
        monitor_run = backup_run = security_run = None
        next_update = time.monotonic() + 300
        backoff = self.cfg.interval
        while not self.stop.is_set():
            now = time.monotonic()
            try:
                if now >= next_beat:
                    self.heartbeat()
                    next_beat = now + self.cfg.interval
                if now >= next_monitors and (monitor_run is None or monitor_run.done()):
                    monitor_run = self.pool.submit(self.run_monitors)  # off the loop: probes can take seconds
                    next_monitors = now + 30
                if now >= next_security and (security_run is None or security_run.done()):
                    security_run = self.backup_pool.submit(self._security_step)  # its own track: never delays jobs or monitoring
                    next_security = now + 60
                if now >= next_backups and (backup_run is None or backup_run.done()):
                    backup_run = self.backup_pool.submit(self._backups_and_configs)  # its own track: never delays monitoring
                    next_backups = now + 60
                if now >= next_inventory:
                    try:
                        self.http.post(f"/v1/devices/{self.cfg.device_id}/inventory", json=inventory.detailed_inventory(), timeout=60).raise_for_status()
                        next_inventory = now + 3600
                    except Exception as exc:  # noqa: BLE001
                        log.warning("inventory upload failed: %s", exc)
                        next_inventory = now + 300
                if self.wake.is_set() or now >= next_poll:
                    self.wake.clear()
                    self.fetch_jobs()
                    # With a live push channel, polling is only a safety net.
                    next_poll = now + (120 if self._ws is not None else self.cfg.interval)
                self.flush_spool()
                if (self.cfg.auto_update and now >= next_update) or self.update_now.is_set():
                    self.update_now.clear()
                    next_update = now + 6 * 3600
                    if not getattr(self, "backup_busy", False) and updater.apply_if_newer(self.http, self.cfg.server_key) and not self.running:
                        log.info("update installed; exiting so the service manager restarts the new version")
                        self.exit_code = updater.RESTART_EXIT
                        self.stop.set()
                backoff = self.cfg.interval
            except Exception as exc:  # noqa: BLE001
                log.warning("cycle failed: %s (retry in %ss)", exc, backoff)
                self.wake.wait(backoff)
                backoff = min(backoff * 2, 300)
                continue
            self.wake.wait(1.0 if self.running else 2.0)
        if getattr(self, "_collector", None) is not None:
            if getattr(self, "_traps", None) is not None:
                self._traps.stop()
            if getattr(self, "_flows", None) is not None:
                self._flows.stop()
            self._collector.stop()  # a clean stop: so an unclean one (kill, crash, power loss) is noticed at the next start
        self.pool.shutdown(wait=True, cancel_futures=False)
        return self.exit_code
