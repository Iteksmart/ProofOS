"""SNMP trap receiver for a collector: network devices tell ProofOS at once when a port goes down or the device restarts.

Only traps from devices ProofOS manages are accepted, and only with that device's own community string, so a stranger on
the network cannot make noise. Each device is limited to a few traps a minute. Understands SNMP v1 and v2c traps and
informs (informs are acknowledged so the device stops resending). SNMP v3 traps are not supported yet.
"""
from __future__ import annotations

import collections
import datetime as dt
import hmac
import logging
import socket
import threading
import time

from proofos_agent.netdev import _as_int, _children, _octets, _parse_pdu, _value
from proofos_agent.probes import _decode_oid, _read, _tlv

log = logging.getLogger("proofos-agent")

TRAP_OID = "1.3.6.1.6.3.1.1.4.1.0"
UPTIME_OID = "1.3.6.1.2.1.1.3.0"
STD = "1.3.6.1.6.3.1.1.5."
RATE_PER_MIN = 30
MAX_QUEUE = 1000
PORTS = (162, 1162)


def parse(data: bytes) -> dict | None:
    """Decode one trap or inform. Returns None for anything else (never raises on garbage)."""
    try:
        _, body, _ = _read(data, 0)
        parts = _children(body)
        version, community = _as_int(parts[0][1]), parts[1][1]
        tag, pdu = parts[2]
        if version == 0 and tag == 0xA4:  # v1 trap
            f = _children(pdu)
            enterprise, generic, specific = _decode_oid(f[0][1]), _as_int(f[2][1]), _as_int(f[3][1])
            binds = []
            for _, vb in _children(f[5][1]):
                (_, ob), (vt, vbody) = _children(vb)
                binds.append((_decode_oid(ob), _value(vt, vbody)))
            oid = f"{STD}{generic + 1}" if generic < 6 else f"{enterprise}.0.{specific}"
            return {"version": 1, "community": community, "inform": False, "trap_oid": oid, "binds": binds, "pdu": pdu, "request_id": 0}
        if version == 1 and tag in (0xA7, 0xA6):  # v2c trap / inform
            rid, _, raw = _parse_pdu(pdu)
            binds = [(o, v) for o, _, v in raw]
            oid = next((str(v) for o, v in binds if o == TRAP_OID), "")
            if not oid:
                return None
            return {"version": 2, "community": community, "inform": tag == 0xA6, "trap_oid": oid, "binds": binds, "pdu": pdu, "request_id": rid}
    except (IndexError, ValueError, TypeError):
        return None
    return None


def acknowledgement(msg: dict) -> bytes:
    """The GetResponse that tells a device its inform arrived (same request id and bindings)."""
    return _tlv(0x30, _tlv(0x02, b"\x01") + _octets(msg["community"]) + _tlv(0xA2, msg["pdu"]))


def source_ip(host: str) -> str | None:
    """The address traps from this device will come from: the host itself if it is an address, else what its name resolves to."""
    try:
        socket.inet_aton(host)
        return host
    except OSError:
        pass
    try:
        return socket.gethostbyname(host)
    except OSError:
        return None


class TrapListener:
    def __init__(self) -> None:
        self.devices: dict[str, dict] = {}  # source address -> {"id", "community"}
        self.events: collections.deque = collections.deque(maxlen=MAX_QUEUE)
        self.port = 0
        self._sock: socket.socket | None = None
        self._stop = threading.Event()
        self._seen: dict[str, collections.deque] = {}

    def set_devices(self, devices: dict[str, dict]) -> None:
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
            threading.Thread(target=self._loop, name="snmp-traps", daemon=True).start()
            log.info("listening for SNMP traps on UDP %d", port)
            return True
        log.warning("cannot listen for SNMP traps (ports %s are busy or not allowed)", PORTS)
        return False

    def stop(self) -> None:
        self._stop.set()
        if self._sock is not None:
            self._sock.close()
            self._sock = None

    def _allowed(self, ip: str) -> bool:
        q = self._seen.setdefault(ip, collections.deque())
        now = time.monotonic()
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= RATE_PER_MIN:
            return False
        q.append(now)
        return True

    def handle(self, data: bytes, ip: str) -> bytes | None:
        """Process one datagram from `ip`; returns an acknowledgement to send back for informs."""
        dev = self.devices.get(ip)
        if dev is None or not self._allowed(ip):
            return None
        msg = parse(data)
        if msg is None or not hmac.compare_digest(msg["community"], dev["community"].encode()):
            return None
        uptime = next((v for o, v in msg["binds"] if o == UPTIME_OID), None)
        self.events.append({"nd_id": dev["id"], "trap_oid": msg["trap_oid"], "uptime": uptime if isinstance(uptime, int) else None,
                            "binds": {o: str(v)[:120] for o, v in msg["binds"][:12] if o not in (TRAP_OID, UPTIME_OID)},
                            "at": dt.datetime.now(dt.timezone.utc).isoformat()})
        return acknowledgement(msg) if msg["inform"] else None

    def _loop(self) -> None:
        while not self._stop.is_set() and self._sock is not None:
            try:
                data, (ip, _port) = self._sock.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                return
            try:
                ack = self.handle(data, ip)
                if ack and self._sock is not None:
                    self._sock.sendto(ack, (ip, _port))
            except Exception as exc:  # noqa: BLE001 - one bad packet must never stop the receiver
                log.debug("trap ignored: %s", exc)

    def drain(self, limit: int = 100) -> list[dict]:
        out = []
        while self.events and len(out) < limit:
            out.append(self.events.popleft())
        return out
