"""SNMP trap receiver: decoding, source and community checks, rate limit, inform acknowledgement."""
from __future__ import annotations

from proofos_agent import netdev, traps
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


V3DEV = {"id": 6, "user": "proofos", "auth_protocol": "SHA256", "auth_password": "auth-pass-123", "priv_protocol": "AES", "priv_password": "priv-pass-123"}
ENGINE = b"\x80\x00\x00\x09\x03switch1"


def v3(auth_password="auth-pass-123", encrypt=True, user=b"proofos", etime=1000, boots=3):
    """A v3 trap as a device would send it (RFC 3414 and 3826)."""
    import hashlib
    import hmac

    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms

    binds = _tlv(0x30, _vb(traps.TRAP_OID, _oid("1.3.6.1.6.3.1.1.5.3")))
    scoped = _tlv(0x30, _octets(ENGINE) + _octets(b"") + _tlv(0xA7, _int(5) + _int(0) + _int(0) + binds))
    salt = b""
    if encrypt:
        salt = b"12345678"
        key = netdev._localize(netdev._password_to_key("priv-pass-123", hashlib.sha256), ENGINE, hashlib.sha256)[:16]
        enc = Cipher(algorithms.AES(key), traps.CFB(boots.to_bytes(4, "big") + etime.to_bytes(4, "big") + salt)).encryptor()
        scoped = _octets(enc.update(scoped) + enc.finalize())

    def build(mac):
        params = _tlv(0x30, _octets(ENGINE) + _int(boots) + _int(etime) + _octets(user) + _octets(mac) + _octets(salt))
        header = _tlv(0x30, _int(77) + _int(65507) + _octets(b"\x03" if encrypt else b"\x01") + _int(3))
        return _tlv(0x30, _int(3) + header + _octets(params) + scoped)

    akey = netdev._localize(netdev._password_to_key(auth_password, hashlib.sha256), ENGINE, hashlib.sha256)
    return build(hmac.new(akey, build(b"\0" * 24), hashlib.sha256).digest()[:24])


def v3_listener():
    t = traps.TrapListener()
    t.set_devices({"10.0.0.9": V3DEV})
    return t


def test_v3_trap_is_authenticated_decrypted_and_not_replayed():
    t = v3_listener()
    good = v3()
    t.handle(good, "10.0.0.9")
    t.handle(good, "10.0.0.9")  # replay
    t.handle(v3(etime=100), "10.0.0.9")  # stale clock
    (e,) = t.drain()
    assert e["nd_id"] == 6 and e["trap_oid"] == "1.3.6.1.6.3.1.1.5.3"


def test_v3_forgeries_and_downgrades_are_refused():
    t = v3_listener()
    t.handle(v3(auth_password="wrong-pass-123"), "10.0.0.9")
    t.handle(v3(user=b"intruder"), "10.0.0.9")
    t.handle(v3(encrypt=False), "10.0.0.9")  # privacy is configured, so clear text is refused
    t.handle(v2c(), "10.0.0.9")  # a v2c trap from a v3 device
    assert t.drain() == []
