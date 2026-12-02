"""Collector: LLDP neighbour parsing, config clean-up, signed config-backup task lists."""
from __future__ import annotations

import base64
import datetime as dt
import pathlib
import sys

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from proofos_agent import jobs, netconfig, netdev  # noqa: E402

KEY = Ed25519PrivateKey.generate()
PUB = KEY.public_key().public_bytes_raw().hex()
NOW = dt.datetime(2026, 12, 2, 12, tzinfo=dt.timezone.utc)


def _signed(env, key=KEY):
    return {"envelope": env, "signature": base64.b64encode(key.sign(jobs.canonical(env))).decode()}


def test_signed_netconfig_list():
    env = {"purpose": jobs.NETCONFIG_PURPOSE, "device_id": 7, "expires_at": (NOW + dt.timedelta(minutes=5)).isoformat(),
           "tasks": [{"task_id": 3, "host": "10.0.0.2"}]}
    assert jobs.check_netconfig(_signed(env), public_key_hex=PUB, device_id=7, now=NOW)[0]["task_id"] == 3
    with pytest.raises(jobs.Rejected):
        jobs.check_netconfig(_signed(env), public_key_hex=PUB, device_id=8, now=NOW)  # someone else's list
    with pytest.raises(jobs.Rejected):
        jobs.check_netconfig(_signed(env, Ed25519PrivateKey.generate()), public_key_hex=PUB, device_id=7, now=NOW)  # forged
    with pytest.raises(jobs.Rejected):
        jobs.check_netconfig(_signed({**env, "purpose": jobs.BACKUP_PURPOSE}), public_key_hex=PUB, device_id=7, now=NOW)
    with pytest.raises(jobs.Rejected):
        jobs.check_netconfig(_signed(env), public_key_hex=PUB, device_id=7, now=NOW + dt.timedelta(hours=1))  # expired


def test_config_cleanup_drops_lines_that_change_every_read():
    raw = ("Building configuration...\r\n\r\nCurrent configuration : 1234 bytes\r\n! Last configuration change at 10:01:02 UTC Tue Dec 1 2026\r\n"
           "hostname core-sw-01\r\nntp clock-period 36028797\r\nend\r\n")
    assert netconfig.clean(raw) == "hostname core-sw-01\nend\n"


def test_lldp_neighbours_from_snmp_columns(monkeypatch):
    rem = {"5": {"0.24.1": "a0b1c2d3e4f5"}, "7": {"0.24.1": "Gi0/48"}, "8": {"0.24.1": "uplink to core"},
           "9": {"0.24.1": "access-sw-02"}, "10": {"0.24.1": "Cisco IOS Software"}}
    loc = {"3": {"24": "Gi1/0/24"}, "4": {"24": "GigabitEthernet1/0/24"}}

    def fake_walk(transport, sock, addr, column, limit):
        base, col = column.rsplit(".", 1)
        return (rem if base == netdev.LLDP_REM else loc).get(col, {})

    monkeypatch.setattr(netdev, "_walk", fake_walk)
    n = netdev.lldp(None, None, None)
    assert n == [{"local_port": "GigabitEthernet1/0/24", "remote_name": "access-sw-02", "remote_port": "uplink to core",
                  "remote_chassis": "a0b1c2d3e4f5", "remote_descr": "Cisco IOS Software"}]
    monkeypatch.setattr(netdev, "_walk", lambda *a, **k: {})
    assert netdev.lldp(None, None, None) == []  # no LLDP: nothing, no error
