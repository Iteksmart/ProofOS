"""Collector remote power: Wake-on-LAN packet, Redfish power on against a simulated iDRAC."""
from __future__ import annotations

import pathlib
import sys

import httpx

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from proofos_agent import power  # noqa: E402


def test_magic_packet():
    pkt = power.magic_packet("00:1a:2b:3c:4d:5e")
    assert len(pkt) == 102 and pkt[:6] == b"\xff" * 6 and pkt[6:12] == bytes.fromhex("001a2b3c4d5e") and pkt.count(bytes.fromhex("001a2b3c4d5e")) == 16
    assert power.run_task({"method": "wol", "action": "off", "mac": "00:1a:2b:3c:4d:5e"})["status"] == "failed"
    assert power.wake_on_lan("zz")["status"] == "failed"


def test_redfish_power_on(monkeypatch):
    state = {"power": "Off", "posted": None}

    def handler(request: httpx.Request):
        p = request.url.path
        if p == "/redfish/v1/Systems":
            return httpx.Response(200, json={"Members": [{"@odata.id": "/redfish/v1/Systems/System.Embedded.1"}]})
        if p == "/redfish/v1/Systems/System.Embedded.1" and request.method == "GET":
            return httpx.Response(200, json={"PowerState": state["power"], "PowerRestorePolicy": "AlwaysOff",
                                             "Actions": {"#ComputerSystem.Reset": {"target": "/redfish/v1/Systems/System.Embedded.1/Actions/ComputerSystem.Reset"}}})
        if p.endswith("ComputerSystem.Reset"):
            state["posted"] = request.content
            state["power"] = "On"
            return httpx.Response(204)
        return httpx.Response(404)

    real = httpx.Client
    monkeypatch.setattr(power.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler), **{k: v for k, v in kw.items() if k != "verify"}))
    monkeypatch.setattr(power, "resolve_allowed", lambda h: "10.0.0.50")
    monkeypatch.setattr(power.time, "sleep", lambda s: None)
    r = power.redfish({"host": "10.0.0.50", "username": "u", "password": "p", "action": "status"})
    assert r == {"status": "success", "power_state": "off", "detail": "restore policy: AlwaysOff"}
    r = power.redfish({"host": "10.0.0.50", "username": "u", "password": "p", "action": "on"})
    assert r["status"] == "success" and r["power_state"] == "on" and b'"ResetType":"On"' in state["posted"].replace(b" ", b"")
