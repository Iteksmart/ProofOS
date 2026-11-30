"""Redis push bridge: messages for a socket on another process are published, and delivered by the holder."""
from __future__ import annotations

import json

from app.services import agent_jobs, push_bridge


class FakeRedis:
    def __init__(self):
        self.kv, self.published = {}, []

    def set(self, k, v, ex=None):
        self.kv[k] = v

    def get(self, k):
        return self.kv.get(k)

    def delete(self, k):
        self.kv.pop(k, None)

    def exists(self, k):
        return int(k in self.kv)

    def publish(self, channel, data):
        self.published.append(json.loads(data))


def test_bridge_routes_to_the_process_holding_the_socket(monkeypatch):
    fake = FakeRedis()
    monkeypatch.setenv("PROOFOS_PUSH_BACKEND", "redis")
    monkeypatch.setattr(push_bridge, "_client", fake)
    hub = agent_jobs.AgentHub()

    assert hub.connected(4242) is False and hub.notify(4242, {"type": "jobs"}) is False
    fake.kv["proofos:agent:present:4242"] = "other-process"  # agent is connected to another API process
    assert hub.connected(4242) is True
    assert hub.notify(4242, {"type": "jobs"}) is True
    assert fake.published[-1]["kind"] == "agent" and fake.published[-1]["payload"] == {"device_id": 4242, "message": {"type": "jobs"}}

    sent = []
    monkeypatch.setattr(agent_jobs, "hub", hub)
    monkeypatch.setattr(hub, "notify", lambda d, m: sent.append((d, m)) or True)
    agent_jobs._deliver_from_bridge({"device_id": 4242, "message": {"type": "jobs"}})
    assert sent == []  # not held here: ignored
    hub._sockets[4242] = object()
    agent_jobs._deliver_from_bridge({"device_id": 4242, "message": {"type": "jobs"}})
    assert sent == [(4242, {"type": "jobs"})]


def test_memory_backend_is_default(monkeypatch):
    monkeypatch.delenv("PROOFOS_PUSH_BACKEND", raising=False)
    assert push_bridge.enabled() is False and push_bridge.publish("agent", {}) is False
