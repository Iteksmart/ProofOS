"""NetFlow v5, v9 and IPFIX parsing and totals (packets built by hand)."""
from __future__ import annotations

import socket
import struct

from proofos_agent import netflow

SRC, DST = socket.inet_aton("10.0.0.5"), socket.inet_aton("93.184.216.34")


def v5(bytes_: int = 5000) -> bytes:
    head = struct.pack("!HHIIIIBBH", 5, 1, 0, 0, 0, 0, 0, 0, 0)
    record = SRC + DST + b"\0" * 8 + struct.pack("!IIIIHHBBBBHHBBH", 10, bytes_, 0, 0, 51000, 443, 0, 0, 6, 0, 0, 0, 0, 0, 0)
    return head + record


FIELDS = [(8, 4), (12, 4), (7, 2), (11, 2), (4, 1), (1, 4), (2, 4)]
RECORD = SRC + DST + struct.pack("!HHBII", 443, 52000, 6, 7000, 5)


def v9(template: bool, data: bool) -> bytes:
    out = struct.pack("!HHIIII", 9, 2, 0, 0, 1, 7)
    if template:
        body = struct.pack("!HH", 256, len(FIELDS)) + b"".join(struct.pack("!HH", *f) for f in FIELDS)
        out += struct.pack("!HH", 0, len(body) + 4) + body
    if data:
        out += struct.pack("!HH", 256, len(RECORD) + 4) + RECORD
    return out


def ipfix() -> bytes:
    tmpl = struct.pack("!HH", 300, len(FIELDS)) + b"".join(struct.pack("!HH", *f) for f in FIELDS)
    sets = struct.pack("!HH", 2, len(tmpl) + 4) + tmpl + struct.pack("!HH", 300, len(RECORD) + 4) + RECORD
    return struct.pack("!HHIII", 10, 16 + len(sets), 0, 1, 0) + sets


def test_v5_totals_only_from_managed_devices():
    f = netflow.FlowListener()
    f.set_devices({"192.0.2.1": 3})
    assert f.handle(v5(), "198.51.100.9") == 0  # not a managed device
    assert f.handle(v5(5000), "192.0.2.1") == 1 and f.handle(v5(1000), "192.0.2.1") == 1
    (s,) = f.drain()
    assert s["nd_id"] == 3 and s["bytes"] == 6000 and s["flows"] == 2
    assert s["top"] == [{"src": "10.0.0.5", "dst": "93.184.216.34", "proto": 6, "port": 443, "bytes": 6000, "flows": 2}]
    assert f.drain() == []


def test_v9_needs_its_template_and_ipfix():
    f = netflow.FlowListener()
    f.set_devices({"192.0.2.1": 3})
    assert f.handle(v9(False, True), "192.0.2.1") == 0  # data before the template
    assert f.handle(v9(True, False), "192.0.2.1") == 0
    assert f.handle(v9(False, True), "192.0.2.1") == 1
    assert f.handle(ipfix(), "192.0.2.1") == 1
    (s,) = f.drain()
    assert s["bytes"] == 14000 and s["top"][0]["port"] == 443


def test_junk_is_ignored():
    f = netflow.FlowListener()
    f.set_devices({"192.0.2.1": 3})
    for junk in (b"", b"\0\x05" + b"\xff" * 20, b"\0\x09" + b"\xff" * 60, b"\0\x0a" + b"\0" * 40):
        f.handle(junk, "192.0.2.1")
    assert f.drain() == []
