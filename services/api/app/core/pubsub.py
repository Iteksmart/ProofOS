"""Pub/sub for WebSocket live events.

Events are queued locally for this process's browsers and, when the Redis push backend is on,
published so browsers connected to other API processes receive them too.
"""
from __future__ import annotations

import queue

_events: queue.Queue = queue.Queue()


def publish(event: dict) -> None:
    _events.put(event)
    from app.services import push_bridge

    push_bridge.publish("event", event)


def deliver_local(event: dict) -> None:
    _events.put(event)


def drain() -> list[dict]:
    out: list[dict] = []
    while True:
        try:
            out.append(_events.get_nowait())
        except queue.Empty:
            break
    return out
