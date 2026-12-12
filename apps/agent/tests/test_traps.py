"""SNMP trap receiver: decoding, source and community checks, rate limit, inform acknowledgement."""
from __future__ import annotations

from proofos_agent import traps
from proofos_agent.probes import _int, _oid, _tlv
from proofos_agent.netdev import _octets


def _vb(oid, tag_body):
    return _tlv(0x30, _oid(oid) + tag_body)


def v2c(community=b"public", kind=0xA7, oid="1.3.6.1.6.3.1.1.5.3", ifindex=7):
    binds = _tlv(0x30, _vb(traps.UPTIME_OID, _tlv(0x43, b"\x01\x00")) + _vb(traps.TRAP_OID, _oid(oid)) + _vb("1.3.6.1.2.1.2.2.1.1.%d" % ifindex, _int(ifindex)))
    return _tlv(0x30, _int(1) + _octets(community) + _tlv(kind, _int(99) + _int(0) + _int(0) + binds))


def v1(generic=2, community=b"public"):
    pdu = _tlv(0xA4, _oid("1.3.6.1.4.1.9") + _tlv(0x40, bytes([10, 0, 0, 1])) + _int(generic) + _int(0) + _tlv(0x43, b"\x05") +
               _tlv(0x30, _vb("1.3.6.1.2.1.2.2.1.1.3", _int(3))))
    return _tlv(0x30, _int(0) + _octets(community) + pdu)


def listener():
    t = traps.TrapListener()
    t.set_devices({"10.0.0.9": {"id": 5, "community": "public"}})
    return t


def test_link_down_from_a_known_device_is_queued_for_both_versions():
    t = listener()
    assert t.handle(v2c(), "10.0.0.9") is None
    assert t.handle(v1(2), "10.0.0.9") is None
    a, b = t.drain()
    assert a["nd_id"] == 5 and a["trap_oid"] == "1.3.6.1.6.3.1.1.5.3" and a["binds"]["1.3.6.1.2.1.2.2.1.1.7"] == "7"
    assert b["trap_oid"] == "1.3.6.1.6.3.1.1.5.3"  # v1 generic 2 = linkDown


def test_strangers_wrong_community_and_garbage_are_ignored():
    t = listener()
    t.handle(v2c(), "10.0.0.66")  # not a managed device
    t.handle(v2c(community=b"guess"), "10.0.0.9")  # wrong community
    t.handle(b"\x00\x01garbage", "10.0.0.9")
    t.handle(b"", "10.0.0.9")
    assert t.drain() == []


def test_a_flood_from_one_device_is_capped():
    t = listener()
    for _ in range(traps.RATE_PER_MIN + 50):
        t.handle(v2c(), "10.0.0.9")
    assert len(t.drain(1000)) == traps.RATE_PER_MIN


def test_informs_are_acknowledged_with_the_same_request_id():
    t = listener()
    ack = t.handle(v2c(kind=0xA6), "10.0.0.9")
    assert ack is not None and ack[0] == 0x30 and b"\xa2" in ack
    parsed = traps.parse(v2c(kind=0xA6))
    assert parsed["inform"] and parsed["request_id"] == 99
