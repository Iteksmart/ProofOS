"""A ConnectWise-style configuration export is understood by the device import."""
from __future__ import annotations

CSV = """Configuration Name,Company,Configuration Type,OS Type,IP Address
ACME-DC01,Acme,Managed Server,Windows Server 2022,10.0.0.5
ACME-FW,Acme,Managed Firewall,,10.0.0.1
"""


def test_configuration_columns(auth_client):
    c, _, _ = auth_client
    seen = c.post("/v1/migrate/ninja/preview", json={"csv": CSV}).json()
    assert seen["devices_new"] == 2 and seen["customers"] == ["Acme"]
    assert [r["device_type"] for r in seen["sample"]] == ["server", "network"]
    assert seen["sample"][0]["os"] == "Windows Server 2022"
