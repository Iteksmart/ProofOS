"""NetFlow v5 / v9 and IPFIX receiver on a collector: who is talking to whom through your routers, switches and firewalls.

Only datagrams from managed network devices are read. Records are added up in memory into conversations (source,
destination, protocol, service port) and only those totals go to ProofOS; packet contents are never involved. Sampled
exports are reported as sent (not multiplied up).
"""
from __future__ import annotations

import collections
import ipaddress
import logging
import socket
import struct
import threading

log = logging.getLogger("proofos-agent")
PORTS = (2055, 9995)
MAX_KEYS = 5000  # conversations held per device between flushes; the rest is counted under "other"
TOP = 100
IN_BYTES, IN_PKTS, PROTO, SRC_PORT, SRC4, DST_PORT, DST4, SRC6, DST6, OCTETS_TOTAL = 1, 2, 4, 7, 8, 11, 12, 27, 28, 85
WANTED = {IN_BYTES, IN_PKTS, PROTO, SRC_PORT, SRC4, DST_PORT, DST4, SRC6, DST6, OCTETS_TOTAL}


def _addr(raw: bytes) -> str:
    try:
        return str(ipaddress.ip_address(raw))
    except ValueError:
        return ""


def parse_v5(data: bytes) -> list[dict]:
    if len(data) < 24:
        return []
    count = min(struct.unpack_from("!H", data, 2)[0], 30)
    out = []
    for i in range(count):
        off = 24 + i * 48
        if off + 48 > len(data):
            break
        src, dst = data[off:off + 4], data[off + 4:off + 8]
        pkts, octets = struct.unpack_from("!II", data, off + 16)
        sport, dport = struct.unpack_from("!HH", data, off + 32)
        out.append({"src": _addr(src), "dst": _addr(dst), "proto": data[off + 38], "sport": sport, "dport": dport, "bytes": octets, "packets": pkts})
    return out


def _record(fields: list[tuple[int, int]], data: bytes, off: int) -> tuple[dict | None, int]:
    values: dict[int, bytes] = {}
    for ftype, length in fields:
        if length == 0xFFFF:  # IPFIX variable length
            if off >= len(data):
                return None, len(data)
            length = data[off]
            off += 1
            if length == 255:
                length = int.from_bytes(data[off:off + 2], "big")
                off += 2
        if off + length > len(data):
            return None, len(data)
        if ftype in WANTED:
            values[ftype] = data[off:off + length]
        off += length
    num = lambda t: int.from_bytes(values.get(t, b""), "big")  # noqa: E731
    src, dst = values.get(SRC4) or values.get(SRC6), values.get(DST4) or values.get(DST6)
    if not src or not dst:
        return None, off
    return {"src": _addr(src), "dst": _addr(dst), "proto": num(PROTO), "sport": num(SRC_PORT), "dport": num(DST_PORT),
            "bytes": num(IN_BYTES) or num(OCTETS_TOTAL), "packets": num(IN_PKTS)}, off


def parse_templated(data: bytes, ip: str, templates: dict) -> list[dict]:
    """NetFlow v9 (version 9) and IPFIX (version 10). Data is only readable once its template has arrived."""
    version = struct.unpack_from("!H", data, 0)[0]
    if version == 9:
        off, template_set, domain_at = 20, 0, 16
    else:
        off, template_set, domain_at = 16, 2, 12
    if len(data) < off:
        return []
    domain = struct.unpack_from("!I", data, domain_at)[0]
    out: list[dict] = []
    while off + 4 <= len(data):
        set_id, length = struct.unpack_from("!HH", data, off)
        if length < 4 or off + length > len(data):
            break
        body = data[off + 4:off + length]
        off += length
        if set_id == template_set:
            p = 0
            while p + 4 <= len(body):
                tid, n = struct.unpack_from("!HH", body, p)
                p += 4
                if tid < 256 or not 0 < n <= 100:
                    break
                fields = []
                for _ in range(n):
                    if p + 4 > len(body):
                        break
                    ftype, flen = struct.unpack_from("!HH", body, p)
                    p += 4
                    if version == 10 and ftype & 0x8000:  # vendor field: skip its enterprise number, never match it
                        ftype, p = 0, p + 4
                    fields.append((ftype, flen))
                if len(fields) == n and (len(templates) < 2000 or (ip, domain, tid) in templates):
                    templates[(ip, domain, tid)] = fields
        elif set_id >= 256:
            fields = templates.get((ip, domain, set_id))
            if not fields:
                continue
            smallest = sum(1 if f[1] == 0xFFFF else f[1] for f in fields)
            p = 0
            while smallest and p + smallest <= len(body) and len(out) < 2000:
                record, p = _record(fields, body, p)
                if record:
                    out.append(record)
    return out


class FlowListener:
    def __init__(self) -> None:
        self.devices: dict[str, int] = {}  # source address -> network device id
        self.port = 0
        self.templates: dict = {}
        self._totals: dict[int, dict] = {}
        self._lock = threading.Lock()
        self._sock: socket.socket | None = None
        self._stop = threading.Event()

    def set_devices(self, devices: dict[str, int]) -> None:
        self.devices = devices

    def start(self) -> bool:
        if self._sock is not None:
            return True
        for port in PORTS:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                s.bind(("0.0.0.0", port))
            except OSError:
                s.close()
                continue
            s.settimeout(1.0)
            self._sock, self.port = s, port
            threading.Thread(target=self._loop, name="netflow", daemon=True).start()
            log.info("listening for NetFlow/IPFIX on UDP %d", port)
            return True
        log.warning("cannot listen for NetFlow (ports %s are busy or not allowed)", PORTS)
        return False

    def stop(self) -> None:
        self._stop.set()
        if self._sock is not None:
            self._sock.close()
            self._sock = None

    def handle(self, data: bytes, ip: str) -> int:
        nd_id = self.devices.get(ip)
        if nd_id is None or len(data) < 16:
            return 0
        version = struct.unpack_from("!H", data, 0)[0]
        records = parse_v5(data) if version == 5 else parse_templated(data, ip, self.templates) if version in (9, 10) else []
        with self._lock:
            total = self._totals.setdefault(nd_id, {"bytes": 0, "flows": 0, "keys": collections.defaultdict(lambda: [0, 0])})
            for r in records:
                # the service is the lower port: replies from 443 and requests to 443 are the same conversation kind
                port = min(p for p in (r["sport"], r["dport"]) if p) if (r["sport"] or r["dport"]) else 0
                key = (r["src"], r["dst"], r["proto"], port)
                if key not in total["keys"] and len(total["keys"]) >= MAX_KEYS:
                    key = ("other", "other", 0, 0)
                total["keys"][key][0] += r["bytes"]
                total["keys"][key][1] += 1
                total["bytes"] += r["bytes"]
                total["flows"] += 1
        return len(records)

    def _loop(self) -> None:
        while not self._stop.is_set() and self._sock is not None:
            try:
                data, (ip, _port) = self._sock.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                return
            try:
                self.handle(data, ip)
            except Exception as exc:  # noqa: BLE001 - one bad packet must never stop the receiver
                log.debug("flow packet ignored: %s", exc)

    def drain(self) -> list[dict]:
        with self._lock:
            totals, self._totals = self._totals, {}
        out = []
        for nd_id, t in totals.items():
            if not t["flows"]:
                continue
            top = sorted(t["keys"].items(), key=lambda kv: kv[1][0], reverse=True)[:TOP]
            out.append({"nd_id": nd_id, "bytes": t["bytes"], "flows": t["flows"],
                        "top": [{"src": k[0], "dst": k[1], "proto": k[2], "port": k[3], "bytes": v[0], "flows": v[1]} for k, v in top]})
        return out
