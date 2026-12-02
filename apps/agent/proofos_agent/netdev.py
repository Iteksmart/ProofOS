"""Agentless network devices polled by this agent (the "collector"): switches, routers, firewalls, printers.

SNMP v2c (community) and SNMP v3 (USM, RFC 3414) with SHA-1 (HMAC-96) or SHA-256 (HMAC-192, RFC 7860)
authentication and AES-128 privacy (RFC 3826). MD5 and DES are not offered: both are broken. Reads the
system group and the interface table; never writes (no SET is ever sent).
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import socket
import time

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms

try:  # AES-CFB lives in the "decrepit" module in newer cryptography releases; SNMP v3 (RFC 3826) requires it.
    from cryptography.hazmat.decrepit.ciphers.modes import CFB
except ImportError:  # pragma: no cover - older cryptography
    from cryptography.hazmat.primitives.ciphers.modes import CFB

from proofos_agent.probes import ProbeBlocked, _int, _oid, _read, _tlv, _decode_oid, ping, resolve_allowed

SYSTEM = {"descr": "1.3.6.1.2.1.1.1.0", "object_id": "1.3.6.1.2.1.1.2.0", "uptime": "1.3.6.1.2.1.1.3.0",
          "contact": "1.3.6.1.2.1.1.4.0", "name": "1.3.6.1.2.1.1.5.0", "location": "1.3.6.1.2.1.1.6.0"}
IF_COLUMNS = {"name": "1.3.6.1.2.1.2.2.1.2", "speed": "1.3.6.1.2.1.2.2.1.5", "admin": "1.3.6.1.2.1.2.2.1.7",
              "oper": "1.3.6.1.2.1.2.2.1.8", "alias": "1.3.6.1.2.1.31.1.1.1.18", "high_speed": "1.3.6.1.2.1.31.1.1.1.15"}
STATUS = {1: "up", 2: "down", 3: "testing", 4: "unknown", 5: "dormant", 6: "notPresent", 7: "lowerLayerDown"}
MAX_INTERFACES = 512
AUTH = {"SHA": (hashlib.sha1, 12), "SHA256": (hashlib.sha256, 24)}


class SnmpError(Exception):
    pass


# ----------------------------------------------------------------------------------------- BER bits
def _octets(b: bytes) -> bytes:
    return _tlv(0x04, b)


def _children(body: bytes) -> list[tuple[int, bytes]]:
    out, i = [], 0
    while i < len(body):
        tag, value, i = _read(body, i)
        out.append((tag, value))
    return out


def _as_int(body: bytes) -> int:
    return int.from_bytes(body, "big", signed=True) if body else 0


def _value(tag: int, body: bytes):
    if tag in (0x02,):
        return _as_int(body)
    if tag in (0x41, 0x42, 0x43, 0x46):  # Counter32, Gauge32, TimeTicks, Counter64
        return int.from_bytes(body, "big")
    if tag == 0x04:
        try:
            return body.decode("utf-8")
        except UnicodeDecodeError:
            return body.hex()
    if tag == 0x06:
        return _decode_oid(body)
    if tag == 0x40 and len(body) == 4:
        return ".".join(str(b) for b in body)
    if tag == 0x05:
        return None
    if tag in (0x80, 0x81, 0x82):
        return {0x80: "noSuchObject", 0x81: "noSuchInstance", 0x82: "endOfMibView"}[tag]
    return body.hex()


def _pdu(kind: int, request_id: int, oids: list[str], repetitions: int = 0) -> bytes:
    # An entry may be (oid, integer) for SET; plain OIDs are read with a NULL value.
    varbinds = b"".join(_tlv(0x30, _oid(o[0]) + _int(o[1])) if isinstance(o, tuple) else _tlv(0x30, _oid(o) + _tlv(0x05, b"")) for o in oids)
    second, third = (0, repetitions) if kind == 0xA5 else (0, 0)  # GETBULK: non-repeaters, max-repetitions
    return _tlv(kind, _int(request_id) + _int(second) + _int(third) + _tlv(0x30, varbinds))


def _parse_pdu(pdu: bytes) -> tuple[int, int, list[tuple[str, int, object]]]:
    parts = _children(pdu)
    request_id, error_status = _as_int(parts[0][1]), _as_int(parts[1][1])
    binds = []
    for _, vb in _children(parts[3][1]):
        (_, oid_body), (vtag, vbody) = _children(vb)
        binds.append((_decode_oid(oid_body), vtag, _value(vtag, vbody)))
    return request_id, error_status, binds


# ----------------------------------------------------------------------------------------- transports
class V2c:
    def __init__(self, community: str):
        self.community = community.encode()

    def request(self, sock, addr, kind: int, oids: list[str], repetitions: int = 0):
        rid = secrets.randbelow(2**31 - 1)
        msg = _tlv(0x30, _int(1) + _octets(self.community) + _pdu(kind, rid, oids, repetitions))
        sock.sendto(msg, addr)
        while True:
            data, _ = sock.recvfrom(65535)
            parts = _children(_read(data, 0)[1])
            ptag, pbody = parts[2]
            got_rid, err, binds = _parse_pdu(pbody)
            if got_rid == rid:
                if err:
                    raise SnmpError(f"SNMP error status {err}")
                return binds


def _password_to_key(password: str, digest) -> bytes:
    pw = password.encode()
    if len(pw) < 8:
        raise SnmpError("SNMP v3 passwords must be at least 8 characters")
    h, count, buf = digest(), 0, (pw * (64 // len(pw) + 2))
    while count < 1048576:
        chunk = buf[count % len(pw):count % len(pw) + 64]
        h.update(chunk)
        count += 64
    return h.digest()


def _localize(key: bytes, engine_id: bytes, digest) -> bytes:
    return digest(key + engine_id + key).digest()


class V3:
    """User-based security model: discover the engine, then authenticated (and optionally encrypted) requests."""

    def __init__(self, user: str, auth_protocol: str, auth_password: str, priv_protocol: str = "AES", priv_password: str = ""):
        if auth_protocol not in AUTH:
            raise SnmpError("SNMP v3 authentication must be SHA or SHA256")
        if priv_protocol not in ("AES", "none"):
            raise SnmpError("SNMP v3 privacy must be AES or none")
        self.user, self.auth = user.encode(), auth_protocol
        self.digest, self.mac_len = AUTH[auth_protocol]
        self.auth_ku = _password_to_key(auth_password, self.digest)
        self.priv = priv_protocol == "AES" and bool(priv_password)
        self.priv_ku = _password_to_key(priv_password, self.digest) if self.priv else b""
        self.engine_id, self.boots, self.time_base, self.discovered_at = b"", 0, 0, 0.0

    def _discover(self, sock, addr) -> None:
        rid = secrets.randbelow(2**31 - 1)
        params = _tlv(0x30, _octets(b"") + _int(0) + _int(0) + _octets(b"") + _octets(b"") + _octets(b""))
        scoped = _tlv(0x30, _octets(b"") + _octets(b"") + _pdu(0xA0, rid, []))
        header = _tlv(0x30, _int(rid) + _int(65507) + _octets(b"\x04") + _int(3))
        sock.sendto(_tlv(0x30, _int(3) + header + _octets(params) + scoped), addr)
        data, _ = sock.recvfrom(65535)
        engine, boots, etime = self._security(data)[:3]
        if not engine:
            raise SnmpError("the device did not report its SNMP engine ID")
        self.engine_id, self.boots, self.time_base, self.discovered_at = engine, boots, etime, time.monotonic()
        self.auth_key = _localize(self.auth_ku, engine, self.digest)
        self.priv_key = _localize(self.priv_ku, engine, self.digest)[:16] if self.priv else b""

    @staticmethod
    def _security(data: bytes):
        parts = _children(_read(data, 0)[1])
        sp = _children(_read(parts[2][1], 0)[1])
        return (sp[0][1], _as_int(sp[1][1]), _as_int(sp[2][1]), sp[4][1], sp[5][1], parts)

    def request(self, sock, addr, kind: int, oids: list[str], repetitions: int = 0):
        if not self.engine_id:
            self._discover(sock, addr)
        rid = secrets.randbelow(2**31 - 1)
        etime = self.time_base + int(time.monotonic() - self.discovered_at)
        scoped = _tlv(0x30, _octets(self.engine_id) + _octets(b"") + _pdu(kind, rid, oids, repetitions))
        salt = secrets.token_bytes(8) if self.priv else b""
        if self.priv:
            iv = self.boots.to_bytes(4, "big") + etime.to_bytes(4, "big") + salt
            enc = Cipher(algorithms.AES(self.priv_key), CFB(iv)).encryptor()
            data_part = _octets(enc.update(scoped) + enc.finalize())
        else:
            data_part = scoped
        flags = b"\x07" if self.priv else b"\x05"  # reportable + auth (+ priv)

        def build(mac: bytes) -> bytes:
            params = _tlv(0x30, _octets(self.engine_id) + _int(self.boots) + _int(etime) + _octets(self.user) + _octets(mac) + _octets(salt))
            header = _tlv(0x30, _int(rid) + _int(65507) + _octets(flags) + _int(3))
            return _tlv(0x30, _int(3) + header + _octets(params) + data_part)

        placeholder = b"\x00" * self.mac_len
        whole = build(placeholder)
        mac = hmac.new(self.auth_key, whole, self.digest).digest()[:self.mac_len]
        sock.sendto(build(mac), addr)
        while True:
            data, _ = sock.recvfrom(65535)
            engine, boots, rtime, rmac, rsalt, parts = self._security(data)
            if rmac:  # verify the device's signature on its answer
                check = data.replace(rmac, b"\x00" * len(rmac), 1)
                if not hmac.compare_digest(hmac.new(self.auth_key, check, self.digest).digest()[:self.mac_len], rmac):
                    raise SnmpError("the device's answer failed authentication")
            body_tag, body = parts[3]
            if body_tag == 0x04:  # encrypted scoped PDU
                if not self.priv:
                    raise SnmpError("the device encrypted its answer but no privacy password is configured")
                iv = boots.to_bytes(4, "big") + rtime.to_bytes(4, "big") + rsalt
                dec = Cipher(algorithms.AES(self.priv_key), CFB(iv)).decryptor()
                body = _read(dec.update(body) + dec.finalize(), 0)[1]
            ptag, pbody = _children(body)[2]
            got_rid, err, binds = _parse_pdu(pbody)
            if ptag == 0xA8:  # report: wrong user, wrong password, not in time window, ...
                reason = {"1.3.6.1.6.3.15.1.1.3.0": "unknown user", "1.3.6.1.6.3.15.1.1.5.0": "wrong authentication password",
                          "1.3.6.1.6.3.15.1.1.6.0": "wrong privacy password", "1.3.6.1.6.3.15.1.1.2.0": "not in time window",
                          "1.3.6.1.6.3.15.1.1.1.0": "unsupported security level"}.get(binds[0][0] if binds else "", "report")
                if reason == "not in time window":
                    self.engine_id = b""
                raise SnmpError(f"SNMP v3: {reason}")
            if got_rid == rid:
                if err:
                    raise SnmpError(f"SNMP error status {err}")
                return binds


# ----------------------------------------------------------------------------------------- polling
def _walk(transport, sock, addr, column: str, limit: int) -> dict[str, object]:
    out, current = {}, column
    while len(out) < limit:
        binds = transport.request(sock, addr, 0xA5, [current], repetitions=25)
        if not binds:
            break
        progressed = False
        for oid, tag, value in binds:
            if not oid.startswith(column + ".") or tag == 0x82:
                return out
            out[oid[len(column) + 1:]] = value
            current, progressed = oid, True
        if not progressed:
            break
    return out


# LLDP-MIB (IEEE 802.1AB): which device and port is connected to each of this device's ports.
LLDP_REM = "1.0.8802.1.1.2.1.4.1.1"   # lldpRemTable, index: timeMark.localPortNum.remIndex
LLDP_REM_COLUMNS = {"chassis": "5", "port": "7", "port_desc": "8", "name": "9", "descr": "10"}
LLDP_LOC_PORT = "1.0.8802.1.1.2.1.3.7.1"  # lldpLocPortTable, index: localPortNum
MAX_NEIGHBOURS = 256


def _printable(value) -> str:
    s = "" if value is None else str(value)
    return s if s.isprintable() else s.encode("utf-8", "replace").hex()


def lldp(transport, sock, addr) -> list[dict]:
    """Neighbours seen by this device over LLDP. Empty when the device does not support or expose LLDP."""
    rem = {k: _walk(transport, sock, addr, f"{LLDP_REM}.{c}", MAX_NEIGHBOURS) for k, c in LLDP_REM_COLUMNS.items()}
    if not any(rem.values()):
        return []
    local = {k: _walk(transport, sock, addr, f"{LLDP_LOC_PORT}.{c}", MAX_NEIGHBOURS) for k, c in {"id": "3", "desc": "4"}.items()}
    out = []
    for idx in list(rem["name"] or rem["chassis"])[:MAX_NEIGHBOURS]:
        parts = idx.split(".")
        local_num = parts[1] if len(parts) >= 3 else ""
        out.append({"local_port": _printable(local["desc"].get(local_num) or local["id"].get(local_num) or local_num),
                    "remote_name": _printable(rem["name"].get(idx)), "remote_port": _printable(rem["port_desc"].get(idx) or rem["port"].get(idx)),
                    "remote_chassis": _printable(rem["chassis"].get(idx)), "remote_descr": _printable(rem["descr"].get(idx))[:200]})
    return out


def transport_for(creds: dict):
    version = str(creds.get("version", "2c"))
    if version == "3":
        return V3(creds["user"], creds.get("auth_protocol", "SHA256"), creds["auth_password"],
                  creds.get("priv_protocol", "AES"), creds.get("priv_password", ""))
    return V2c(creds.get("community") or "public")


def poll(item: dict, timeout: float = 2.5) -> dict:
    """One network device: reachability, system group and interfaces. Returns a result for the server."""
    host, port = item["host"], int(item.get("port") or 161)
    started = time.perf_counter()
    try:
        ip = resolve_allowed(host)
    except ProbeBlocked as exc:
        return {"reachable": False, "error": f"blocked: {exc}"}
    reach = ping(host)
    result = {"reachable": reach.status == "ok", "latency_ms": reach.latency_ms, "error": ""}
    creds = item.get("snmp") or {}
    if creds.get("version") in (None, "", "none"):
        return result
    family = socket.AF_INET6 if ":" in ip else socket.AF_INET
    try:
        transport = transport_for(creds)
        with socket.socket(family, socket.SOCK_DGRAM) as sock:
            sock.settimeout(timeout)
            addr = (ip, port)
            binds = transport.request(sock, addr, 0xA0, list(SYSTEM.values()))
            values = {oid: value for oid, _, value in binds}
            system = {k: values.get(o) for k, o in SYSTEM.items()}
            columns = {k: _walk(transport, sock, addr, o, MAX_INTERFACES) for k, o in IF_COLUMNS.items()}
            try:
                neighbours = lldp(transport, sock, addr)
            except (socket.timeout, SnmpError, ValueError, IndexError, OSError):
                neighbours = []  # LLDP is optional: never fail the poll because of it
        interfaces = []
        for idx in sorted(columns["name"], key=lambda x: int(x) if x.isdigit() else 0)[:MAX_INTERFACES]:
            high = columns["high_speed"].get(idx)
            speed = int(high) * 1_000_000 if isinstance(high, int) and high else columns["speed"].get(idx)
            interfaces.append({"index": idx, "name": str(columns["name"][idx]), "alias": str(columns["alias"].get(idx) or ""),
                               "admin": STATUS.get(columns["admin"].get(idx), "unknown"), "oper": STATUS.get(columns["oper"].get(idx), "unknown"),
                               "speed_bps": speed if isinstance(speed, int) else None})
        result.update(snmp_ok=True, system=system, interfaces=interfaces, lldp=neighbours, reachable=True,
                      latency_ms=result["latency_ms"] or round((time.perf_counter() - started) * 1000, 1))
    except socket.timeout:
        result.update(snmp_ok=False, error=f"no SNMP answer from {host}:{port}. Check that SNMP is enabled for this collector's address and the " + ("v3 privacy (AES) password: a wrong one makes the device stay silent." if str(creds.get("version")) == "3" else "community string."))
    except ConnectionResetError:  # the device answered "port unreachable": nothing is listening for SNMP
        result.update(snmp_ok=False, error=f"nothing is listening for SNMP on {host}:{port}. Enable SNMP on the device or check the port.")
    except (SnmpError, KeyError, ValueError, IndexError, OSError) as exc:
        result.update(snmp_ok=False, error=f"SNMP: {exc}"[:300])
    return result
