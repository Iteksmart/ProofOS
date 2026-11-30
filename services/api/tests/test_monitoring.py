"""Real probes (ping, TCP, SNMP), scheduled monitors, alert deduplication, recovery and mutes."""
from __future__ import annotations

import socket
import threading

from app.services import probes


def _snmp_responder(value: bytes, tag: int = 0x04):
    """A one-shot fake SNMP agent on localhost that answers a GET with the given value."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))
    sock.settimeout(5)

    def serve():
        try:
            data, addr = sock.recvfrom(65535)
        except OSError:
            return
        _, msg, _ = probes._read(data, 0)
        _, _v, i = probes._read(msg, 0)
        _, community, i = probes._read(msg, i)
        _, pdu, _ = probes._read(msg, i)
        _, rid, j = probes._read(pdu, 0)
        _, _e, j = probes._read(pdu, j)
        _, _x, j = probes._read(pdu, j)
        _, vbl, _ = probes._read(pdu, j)
        _, vb, _ = probes._read(vbl, 0)
        tag_oid, oid_body, _ = probes._read(vb, 0)
        varbind = probes._tlv(0x30, probes._tlv(0x06, oid_body) + probes._tlv(tag, value))
        rpdu = probes._tlv(0xA2, probes._tlv(0x02, rid) + probes._int(0) + probes._int(0) + probes._tlv(0x30, varbind))
        sock.sendto(probes._tlv(0x30, probes._int(1) + probes._tlv(0x04, community) + rpdu), addr)

    threading.Thread(target=serve, daemon=True).start()
    return sock


def test_snmp_get_round_trip_and_errors():
    sock = _snmp_responder(b"core-switch-01")
    r = probes.snmp_get("127.0.0.1", "1.3.6.1.2.1.1.5.0", port=sock.getsockname()[1])
    assert r.status == "ok" and r.value == "core-switch-01"
    sock.close()
    counter = _snmp_responder((123456).to_bytes(3, "big"), tag=0x43)  # TimeTicks
    assert probes.snmp_get("127.0.0.1", "1.3.6.1.2.1.1.3.0", port=counter.getsockname()[1]).value == "123456"
    counter.close()
    missing = _snmp_responder(b"", tag=0x81)  # noSuchInstance
    r = probes.snmp_get("127.0.0.1", "1.3.6.1.2.1.99.0", port=missing.getsockname()[1])
    assert r.status == "critical" and "noSuchInstance" in r.detail
    missing.close()
    silent = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    silent.bind(("127.0.0.1", 0))
    assert probes.snmp_get("127.0.0.1", "1.3.6.1.2.1.1.5.0", port=silent.getsockname()[1], timeout=0.3).status == "critical"
    silent.close()


def test_ping_tcp_and_metadata_block():
    assert probes.ping("127.0.0.1", count=1).status == "ok"
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    assert probes.tcp("127.0.0.1", listener.getsockname()[1]).status == "ok"
    listener.close()
    try:
        probes.tcp("169.254.169.254", 80)
        raise AssertionError("metadata address must be blocked")
    except probes.ProbeBlocked:
        pass


def test_monitor_alerts_once_counts_repeats_resolves_and_mutes(auth_client):
    c, org_id, _ = auth_client
    dev = c.post("/v1/devices", json={"org_id": org_id, "hostname": "mon-host", "ip": "127.0.0.1"}).json()
    closed = socket.socket()
    closed.bind(("127.0.0.1", 0))
    port = closed.getsockname()[1]
    closed.close()  # nothing listens here now
    m = c.post("/v1/monitor/definitions", json={"name": "app port", "kind": "tcp", "device_id": dev["id"], "host": "127.0.0.1",
                                                "port": port, "failures_to_alert": 2}).json()
    first = c.post(f"/v1/monitor/definitions/{m['id']}/run").json()
    assert first["status"] == "critical" and first["alert"] == "none"  # below the failure threshold
    assert c.post(f"/v1/monitor/definitions/{m['id']}/run").json()["alert"] == "new"
    assert c.post(f"/v1/monitor/definitions/{m['id']}/run").json()["alert"] == "repeat"
    alerts = [a for a in c.get(f"/v1/monitor/alerts?org_id={org_id}").json() if a["kind"] == "monitor.tcp"]
    assert len(alerts) == 1 and alerts[0]["occurrences"] == 2 and not alerts[0]["acked"]

    listener = socket.socket()
    listener.bind(("127.0.0.1", port))
    listener.listen()
    recovered = c.post(f"/v1/monitor/definitions/{m['id']}/run").json()
    assert recovered["status"] == "ok" and recovered["alert"] == "resolved"
    listener.close()

    mute = c.post("/v1/monitor/mutes", json={"device_id": dev["id"], "reason": "planned reboot", "minutes": 30}).json()
    for _ in range(3):
        c.post(f"/v1/monitor/definitions/{m['id']}/run")
    assert [a for a in c.get(f"/v1/monitor/alerts?org_id={org_id}").json() if a["kind"] == "monitor.tcp" and not a["acked"]] == []
    mutes = c.get("/v1/monitor/mutes").json()
    assert mutes[0]["active"] and mutes[0]["suppressed"] >= 2
    assert c.post(f"/v1/monitor/mutes/{mute['id']}/end").json()["suppressed"] >= 2

    assert c.post("/v1/monitor/definitions", json={"name": "bad", "kind": "snmp", "host": "10.0.0.1"}).status_code == 422
    assert c.post("/v1/monitor/definitions", json={"name": "bad", "kind": "http", "url": "ftp://x"}).status_code == 422
    blocked = c.post("/v1/monitor/definitions", json={"name": "meta", "kind": "http", "url": "http://169.254.169.254/latest"}).json()
    assert c.post(f"/v1/monitor/definitions/{blocked['id']}/run").json()["detail"].startswith("blocked")


def test_sweep_uses_ping_and_dedupes(auth_client):
    c, org_id, _ = auth_client
    c.post("/v1/devices", json={"org_id": org_id, "hostname": "sweep-local", "ip": "127.0.0.1"})
    c.post("/v1/devices", json={"org_id": org_id, "hostname": "sweep-noip"})
    res = c.post(f"/v1/monitor/run?org_id={org_id}").json()["results"]
    by_host = {r["hostname"]: r for r in res}
    assert by_host["sweep-local"]["status"] == "ok" and by_host["sweep-noip"]["status"] == "unknown"
    assert c.post(f"/v1/monitor/run?org_id={org_id}&kind=tcp").status_code == 422
