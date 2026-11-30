"""Network probes for monitors: ICMP ping, TCP connect, HTTP, and SNMP v2c GET.

SNMP is implemented directly (BER encoding over UDP) so a single OID can be polled without
extra dependencies. Every probe returns a ProbeResult; none raises for an unreachable target.
"""
from __future__ import annotations

import dataclasses
import ipaddress
import os
import platform
import re
import secrets
import socket
import subprocess
import time

import httpx

DENY_DEFAULT = "169.254.0.0/16,fe80::/10,100.100.100.200/32"  # link-local / cloud metadata endpoints


@dataclasses.dataclass
class ProbeResult:
    status: str  # ok | critical | unknown
    latency_ms: float = 0.0
    detail: str = ""
    value: str | None = None


class ProbeBlocked(ValueError):
    pass


def _denied_networks():
    raw = os.getenv("PROOFOS_MONITOR_DENY_CIDRS", DENY_DEFAULT)
    return [ipaddress.ip_network(c.strip(), strict=False) for c in raw.split(",") if c.strip()]


def resolve_allowed(host: str) -> str:
    """Resolve a host and refuse addresses in denied ranges (cloud metadata by default)."""
    host = (host or "").strip()
    if not host or not re.fullmatch(r"[A-Za-z0-9.\-:\[\]_]+", host):
        raise ProbeBlocked("invalid host")
    try:
        infos = socket.getaddrinfo(host.strip("[]"), None)
    except socket.gaierror as exc:
        raise ProbeBlocked(f"cannot resolve {host}") from exc
    denied = _denied_networks()
    for info in infos:
        addr = ipaddress.ip_address(info[4][0])
        if any(addr in net for net in denied):
            raise ProbeBlocked(f"{host} resolves to a blocked address range")
    return infos[0][4][0]


# ----------------------------------------------------------------------------- ping

def ping(host: str, timeout: float = 2.0, count: int = 3) -> ProbeResult:
    ip = resolve_allowed(host)
    windows = platform.system() == "Windows"
    cmd = ["ping", "-n", str(count), "-w", str(int(timeout * 1000)), ip] if windows else \
        ["ping", "-c", str(count), "-W", str(max(1, int(timeout))), ip]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout * count + 5).stdout
    except (subprocess.TimeoutExpired, FileNotFoundError) as exc:
        return ProbeResult("critical", detail=f"ping failed: {type(exc).__name__}")
    times = [float(t) for t in re.findall(r"time[=<]\s*([\d.]+)\s*ms", out)]
    received = len(times) if windows else len(re.findall(r"bytes from", out))
    loss = round(100 * (count - received) / count)
    if not times:
        return ProbeResult("critical", detail=f"no reply from {host} ({loss}% loss)")
    return ProbeResult("ok", round(sum(times) / len(times), 1), f"{received}/{count} replies, {loss}% loss")


# ----------------------------------------------------------------------------- tcp / http

def tcp(host: str, port: int, timeout: float = 3.0) -> ProbeResult:
    ip = resolve_allowed(host)
    start = time.perf_counter()
    try:
        with socket.create_connection((ip, int(port)), timeout=timeout):
            return ProbeResult("ok", round((time.perf_counter() - start) * 1000, 1), f"port {port} open")
    except OSError as exc:
        return ProbeResult("critical", detail=f"port {port}: {type(exc).__name__}")


def http(url: str, timeout: float = 5.0, expect_status: int | None = None) -> ProbeResult:
    m = re.match(r"^https?://([^/:?#]+|\[[^\]]+\])", url or "")
    if not m:
        return ProbeResult("unknown", detail="URL must start with http:// or https://")
    resolve_allowed(m.group(1))
    start = time.perf_counter()
    try:
        r = httpx.get(url, timeout=timeout, follow_redirects=False)
    except httpx.HTTPError as exc:
        return ProbeResult("critical", detail=f"{type(exc).__name__}")
    ms = round((time.perf_counter() - start) * 1000, 1)
    ok = (r.status_code == expect_status) if expect_status else r.status_code < 400
    return ProbeResult("ok" if ok else "critical", ms, f"HTTP {r.status_code}")


# ----------------------------------------------------------------------------- SNMP v2c

def _len(n: int) -> bytes:
    if n < 0x80:
        return bytes([n])
    body = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(body)]) + body


def _tlv(tag: int, body: bytes) -> bytes:
    return bytes([tag]) + _len(len(body)) + body


def _int(v: int) -> bytes:
    body = v.to_bytes(max(1, (v.bit_length() + 8) // 8), "big", signed=True)
    return _tlv(0x02, body)


def _oid(oid: str) -> bytes:
    parts = [int(p) for p in oid.strip(".").split(".")]
    if len(parts) < 2:
        raise ValueError("OID needs at least two arcs")
    body = bytearray([parts[0] * 40 + parts[1]])
    for arc in parts[2:]:
        chunk = [arc & 0x7F]
        arc >>= 7
        while arc:
            chunk.insert(0, 0x80 | (arc & 0x7F))
            arc >>= 7
        body.extend(chunk)
    return _tlv(0x06, bytes(body))


def snmp_get_request(community: str, oid: str, request_id: int) -> bytes:
    varbind = _tlv(0x30, _oid(oid) + _tlv(0x05, b""))
    pdu = _tlv(0xA0, _int(request_id) + _int(0) + _int(0) + _tlv(0x30, varbind))
    return _tlv(0x30, _int(1) + _tlv(0x04, community.encode()) + pdu)


def _read(buf: bytes, i: int) -> tuple[int, bytes, int]:
    tag = buf[i]
    n = buf[i + 1]
    i += 2
    if n & 0x80:
        width = n & 0x7F
        n = int.from_bytes(buf[i:i + width], "big")
        i += width
    return tag, buf[i:i + n], i + n


def _decode_oid(body: bytes) -> str:
    arcs = [body[0] // 40, body[0] % 40]
    value = 0
    for b in body[1:]:
        value = (value << 7) | (b & 0x7F)
        if not b & 0x80:
            arcs.append(value)
            value = 0
    return ".".join(map(str, arcs))


def _decode_value(tag: int, body: bytes) -> str:
    if tag in (0x02, 0x41, 0x42, 0x43, 0x46):
        return str(int.from_bytes(body, "big", signed=(tag == 0x02)))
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
        return ""
    raise LookupError({0x80: "noSuchObject", 0x81: "noSuchInstance", 0x82: "endOfMibView"}.get(tag, f"unsupported type 0x{tag:02x}"))


def parse_snmp_response(data: bytes, request_id: int) -> str:
    _, msg, _ = _read(data, 0)
    _, _version, i = _read(msg, 0)
    _, _community, i = _read(msg, i)
    tag, pdu, _ = _read(msg, i)
    if tag != 0xA2:
        raise ValueError("not an SNMP response")
    _, rid, j = _read(pdu, 0)
    if int.from_bytes(rid, "big", signed=True) != request_id:
        raise ValueError("request id mismatch")
    _, err, j = _read(pdu, j)
    _, _idx, j = _read(pdu, j)
    if int.from_bytes(err, "big"):
        raise LookupError(f"SNMP error-status {int.from_bytes(err, 'big')}")
    _, varbinds, _ = _read(pdu, j)
    _, vb, _ = _read(varbinds, 0)
    _, _oid_body, k = _read(vb, 0)
    vtag, vbody, _ = _read(vb, k)
    return _decode_value(vtag, vbody)


def snmp_get(host: str, oid: str, community: str = "public", port: int = 161, timeout: float = 2.0, retries: int = 1) -> ProbeResult:
    ip = resolve_allowed(host)
    request_id = secrets.randbelow(2**31 - 1)
    packet = snmp_get_request(community, oid, request_id)
    family = socket.AF_INET6 if ":" in ip else socket.AF_INET
    with socket.socket(family, socket.SOCK_DGRAM) as s:
        s.settimeout(timeout)
        for _ in range(retries + 1):
            start = time.perf_counter()
            try:
                s.sendto(packet, (ip, int(port)))
                data, _ = s.recvfrom(65535)
                value = parse_snmp_response(data, request_id)
                return ProbeResult("ok", round((time.perf_counter() - start) * 1000, 1), f"{oid} = {value}"[:300], value)
            except socket.timeout:
                continue
            except (LookupError, ValueError, IndexError) as exc:
                return ProbeResult("critical", detail=f"SNMP: {exc}")
    return ProbeResult("critical", detail=f"no SNMP response from {host}:{port}")
