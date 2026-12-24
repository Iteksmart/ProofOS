"""Cross-process delivery for agent push messages and terminal relays, over Redis pub/sub.

With PROOFOS_PUSH_BACKEND=redis, several API processes can run behind one load balancer:
an agent's WebSocket lives on one process, but any process can queue a job, open a terminal
or cancel a run. Messages for a socket held elsewhere are published to Redis and delivered by
the process that holds it. Presence ("is this agent connected anywhere?") is a Redis key with a
short TTL, refreshed while the socket is open.

Without the setting, everything stays in-process (single API process, tests).
"""
from __future__ import annotations

import json
import logging
import os
import threading
import uuid

log = logging.getLogger("proofos.push")

CHANNEL = "proofos:push"
PRESENCE_TTL = 90  # seconds; refreshed every 30 s by the holding process
PROCESS_ID = uuid.uuid4().hex[:12]

_client = None
_started = False
_handlers: dict[str, callable] = {}


def enabled() -> bool:
    return os.getenv("PROOFOS_PUSH_BACKEND", "memory").lower() == "redis"


def client():
    global _client
    if _client is None:
        import redis

        _client = redis.Redis.from_url(os.getenv("REDIS_URL", "redis://localhost:6379/0"), socket_timeout=5,
                                       socket_connect_timeout=5, health_check_interval=30)
    return _client


def on(kind: str, handler) -> None:
    """Register a local handler for a message kind published by any process."""
    _handlers[kind] = handler


def publish(kind: str, payload: dict) -> bool:
    if not enabled():
        return False
    try:
        client().publish(CHANNEL, json.dumps({"kind": kind, "from": PROCESS_ID, "payload": payload}))
        return True
    except Exception as exc:  # noqa: BLE001 - Redis outage degrades to local-only delivery
        log.warning("push bridge publish failed: %s", exc)
        return False


def mark_present(device_id: int) -> None:
    if enabled():
        try:
            client().set(f"proofos:agent:present:{device_id}", PROCESS_ID, ex=PRESENCE_TTL)
        except Exception as exc:  # noqa: BLE001
            log.warning("presence update failed: %s", exc)


def mark_absent(device_id: int) -> None:
    if enabled():
        try:
            key = f"proofos:agent:present:{device_id}"
            if client().get(key) in (PROCESS_ID, PROCESS_ID.encode()):
                client().delete(key)
        except Exception as exc:  # noqa: BLE001
            log.warning("presence clear failed: %s", exc)


def present_elsewhere(device_id: int) -> bool:
    if not enabled():
        return False
    try:
        return bool(client().exists(f"proofos:agent:present:{device_id}"))
    except Exception:  # noqa: BLE001
        return False


def start() -> None:
    """Start the subscriber thread once per process."""
    global _started
    if _started or not enabled():
        return
    _started = True

    def listen() -> None:
        import time

        while True:
            try:
                import redis

                # Its own connection with no read timeout: an idle subscription is normal, not a failure.
                listener = redis.Redis.from_url(os.getenv("REDIS_URL", "redis://localhost:6379/0"), socket_connect_timeout=5,
                                                socket_keepalive=True, health_check_interval=30)
                sub = listener.pubsub(ignore_subscribe_messages=True)
                sub.subscribe(CHANNEL)
                log.info("push bridge subscribed (process %s)", PROCESS_ID)
                for item in sub.listen():
                    try:
                        msg = json.loads(item["data"])
                    except (TypeError, ValueError):
                        continue
                    if msg.get("from") == PROCESS_ID:
                        continue
                    handler = _handlers.get(msg.get("kind"))
                    if handler:
                        try:
                            handler(msg.get("payload") or {})
                        except Exception as exc:  # noqa: BLE001
                            log.warning("push bridge handler %s failed: %s", msg.get("kind"), exc)
            except Exception as exc:  # noqa: BLE001 - reconnect forever
                log.warning("push bridge subscriber lost Redis (%s); retrying", exc)
                time.sleep(2)

    threading.Thread(target=listen, name="push-bridge", daemon=True).start()


LEADER_KEY = "proofos:scheduler:leader"
LEADER_TTL = 60


def try_lead() -> bool:
    """True when this process should run the schedulers. Always true without Redis (single process)."""
    if not enabled():
        return True
    try:
        c = client()
        if c.set(LEADER_KEY, PROCESS_ID, nx=True, ex=LEADER_TTL):
            return True
        if c.get(LEADER_KEY) in (PROCESS_ID, PROCESS_ID.encode()):
            c.expire(LEADER_KEY, LEADER_TTL)
            return True
    except Exception as exc:  # noqa: BLE001
        log.warning("scheduler leader check failed: %s", exc)
    return False


def stop_leading() -> None:
    """Give the scheduler lock back at shutdown, but only if this process still holds it."""
    if not enabled():
        return
    try:
        client().eval("if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) end return 0", 1, LEADER_KEY, PROCESS_ID)
    except Exception as exc:  # noqa: BLE001 - it expires by itself
        log.warning("scheduler lock was not released: %s", exc)


def _deliver_event(payload: dict) -> None:
    from app.core import pubsub

    pubsub.deliver_local(payload)


on("event", _deliver_event)
