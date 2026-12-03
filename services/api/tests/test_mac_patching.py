"""macOS patching: softwareupdate output is parsed, and only the exact approved labels are installed."""
from __future__ import annotations

import types

from app.services import patch_scan, patching

SAMPLE = """Software Update Tool

Finding available software
Software Update found the following new or updated software:
* Label: macOS Sonoma 14.2.1-23C71
\tTitle: macOS Sonoma 14.2.1, Version: 14.2.1, Size: 1234567KiB, Recommended: YES, Action: restart,
* Label: Safari17.2.1SonomaAuto-17.2.1
\tTitle: Safari, Version: 17.2.1, Size: 157000KiB, Recommended: YES,
* Label: Command Line Tools for Xcode-15.1
\tTitle: Command Line Tools for Xcode, Version: 15.1, Size: 735000KiB, Recommended: NO,
"""


def test_parse_softwareupdate():
    rows = patch_scan.parse(SAMPLE)
    assert [r["name"] for r in rows] == ["macOS Sonoma 14.2.1 [mac:macOS Sonoma 14.2.1-23C71]",
        "Safari [mac:Safari17.2.1SonomaAuto-17.2.1]", "Command Line Tools for Xcode [mac:Command Line Tools for Xcode-15.1]"]
    assert rows[0]["category"] == "security" and rows[0]["available_version"] == "14.2.1"
    assert rows[2]["severity"] == "moderate"


def test_install_only_named_labels_quoted():
    mac = types.SimpleNamespace(os="macOS 14.1")
    patches = [types.SimpleNamespace(name=r["name"], available_version=r["available_version"]) for r in patch_scan.parse(SAMPLE)[:2]]
    cmd = patching.deploy_command(mac, "never", patches)
    assert cmd == "softwareupdate --install 'macOS Sonoma 14.2.1-23C71' Safari17.2.1SonomaAuto-17.2.1 --agree-to-license 2>&1"
    evil = types.SimpleNamespace(name="x [mac:a'; rm -rf /]", available_version="")
    assert patching.targets(mac, evil) is None
    assert "--restart" in patching.deploy_command(mac, "if_required", patches)


def test_scan_command_for_mac(auth_client):
    c, org_id, _ = auth_client
    dev = c.post("/v1/devices", json={"org_id": org_id, "hostname": "mbp-01", "os": "macOS 14.1"}).json()
    r = c.post(f"/v1/patches/scan?device_id={dev['id']}&org_id={org_id}")
    assert r.status_code in (200, 201), r.text
    assert "softwareupdate --list" in r.json()["command"]
    assert "|| true" not in r.json()["command"]  # failed providers cannot attest to a clean inventory
    assert patch_scan.COMPLETE_MARKER in r.json()["command"]
