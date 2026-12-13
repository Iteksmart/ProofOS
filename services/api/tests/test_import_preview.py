"""The import preview says which columns it used and what it will add; counts and the import itself are unchanged."""
from __future__ import annotations

from app.api.migrate import parse, parse_tickets

TICKETS = """Ticket ID,Summary,Company,Contact,Status,Priority,Date Entered,Owner
T-1,Printer offline,Acme Dental,Jane Roe,New,High,12/01/2026,Sam
T-2,Email not syncing,Acme Dental,Jane Roe,Open,Medium,12/02/2026,Sam
T-3,VPN drops,Harbor Legal,Lee Park,In Progress,High,12/03/2026,Ana
T-4,New laptop,Harbor Legal,Lee Park,Resolved,Low,12/04/2026,Ana
T-5,Password reset,River Accounting,Kim Lo,Closed,Low,12/05/2026,Sam
T-6,Slow server,River Accounting,Kim Lo,Waiting,Critical,12/06/2026,Ana
"""
DEVICES = """Device Name,Company,Device Type,Operating System,IP Address,Last Seen,Serial Number
AD-FRONT,Acme Dental,Workstation,Windows 11,10.0.0.5,12/12/2026,SN1
AD-SRV,Acme Dental,Server,Windows Server 2022,10.0.0.6,12/12/2026,SN2
HL-LAP,Harbor Legal,Laptop,macOS 15,10.0.1.5,12/11/2026,SN3
RA-FW,River Accounting,Firewall,FortiOS,10.0.2.1,12/10/2026,SN4
"""


def _pairs(found):
    return {(m["csv_header"], m["field"]) for m in found}


def test_headers_match_aliases_ignoring_case_spaces_and_underscores():
    p = parse(" COMPUTER_NAME ,Account,device_type\nPC-1,Acme,Server\n")
    assert _pairs(p["matched_columns"]) == {(" COMPUTER_NAME ", "hostname"), ("Account", "customer"), ("device_type", "role")}
    t = parse_tickets("ID,Subject,Client,Technician,Created,Assigned_To\n1,x,Acme,Sam,2026-12-01,\n")
    assert {("ID", "number"), ("Client", "customer"), ("Technician", "assignee"), ("Created", "created")} <= _pairs(t["matched_columns"])
    assert t["ignored_columns"] == ["Assigned_To"]  # recognised but empty, so nothing came from it


def test_ticket_preview_of_the_sample_file(auth_client):
    c, _, _ = auth_client
    r = c.post("/v1/migrate/tickets/preview", json={"csv": TICKETS}).json()
    assert (r["tickets_new"], r["tickets_already_here"]) == (6, 0)
    assert r["by_status"] == {"open": 2, "in_progress": 1, "closed": 2, "pending": 1}
    assert {("Company", "customer"), ("Owner", "assignee"), ("Ticket ID", "number"), ("Date Entered", "created")} <= _pairs(r["matched_columns"])
    assert r["ignored_columns"] == ["Contact"]  # names only: the import saves email addresses
    assert "requester" in r["missing_recommended"]
    assert r["contacts_detected"] == {"count": 3, "with_email": 0, "values": ["Jane Roe", "Kim Lo", "Lee Park"]}
    assert [(x["name"], x["count"]) for x in r["clients_detected"]] == [("Acme Dental", 2), ("Harbor Legal", 2), ("River Accounting", 2)]
    assert {("Resolved", "closed", 1), ("Waiting", "pending", 1)} <= {(m["from"], m["to"], m["count"]) for m in r["status_mapping"]}
    assert c.post("/v1/migrate/tickets/preview", json={"csv": TICKETS}).json()["tickets_new"] == 6  # preview changes nothing
    assert c.post("/v1/migrate/tickets/import", json={"csv": TICKETS}).json()["tickets_added"] == 6
    again = c.post("/v1/migrate/tickets/preview", json={"csv": TICKETS}).json()
    assert (again["tickets_new"], again["tickets_already_here"], again["status_mapping"]) == (0, 6, [])


def test_device_preview_of_the_sample_file(auth_client):
    c, _, _ = auth_client
    r = c.post("/v1/migrate/ninja/preview", json={"csv": DEVICES}).json()
    assert (r["devices_new"], r["devices_already_here"], len(r["customers"])) == (4, 0, 3)
    assert r["ignored_columns"] == ["Last Seen", "Serial Number"] and r["missing_recommended"] == []
    assert ("Device Type", "role") in _pairs(r["matched_columns"])
    assert [(x["name"], x["count"]) for x in r["clients_detected"]] == [("Acme Dental", 2), ("Harbor Legal", 1), ("River Accounting", 1)]
    assert r["rows_total"] == 4 and r["rows"][0] == {"name": "AD-FRONT", "client": "Acme Dental", "os": "Windows 11"}
    assert c.post("/v1/migrate/ninja/import", json={"csv": DEVICES}).json()["devices_added"] == 4


def test_row_preview_stops_at_ten(auth_client):
    c, _, _ = auth_client
    r = c.post("/v1/migrate/ninja/preview", json={"csv": "hostname\n" + "".join(f"pc{i}\n" for i in range(25))}).json()
    assert len(r["rows"]) == 10 and r["rows_total"] == 25 and r["devices_new"] == 25


def test_two_clients_may_use_the_same_device_name(auth_client):
    c, org_id, _ = auth_client
    csv = "Device Name,Company\nSERVER01,Acme\nSERVER01,Harbor\n"
    assert c.post("/v1/migrate/ninja/preview", json={"csv": csv}).json()["devices_new"] == 2
    assert c.post("/v1/migrate/ninja/import", json={"csv": csv}).json()["devices_added"] == 2
    again = c.post("/v1/migrate/ninja/preview", json={"csv": csv}).json()
    assert (again["devices_new"], again["devices_already_here"]) == (0, 2)
    assert c.post("/v1/migrate/ninja/import", json={"csv": "Device Name\nSERVER01\n"}).json()["devices_added"] == 0
    tickets = "Summary,Company,Device\nDisk full,Harbor,SERVER01\nWho is it,,SERVER01\n"
    assert c.post("/v1/migrate/tickets/import", json={"csv": tickets}).json()["tickets_added"] == 2
    from app.core.db import SessionLocal
    from app.models.models import Customer, Device, Ticket

    with SessionLocal() as db:
        linked = {t.title: t.device_id for t in db.query(Ticket).filter(Ticket.org_id == org_id)}
        harbor = db.query(Device).join(Customer, Customer.id == Device.customer_id).filter(Device.org_id == org_id, Customer.name == "Harbor").one()
    assert linked == {"Disk full": harbor.id, "Who is it": None}  # ambiguous names are left unlinked


def test_an_enrolled_device_without_a_client_is_not_added_twice(auth_client):
    c, org_id, _ = auth_client
    c.post("/v1/devices", json={"org_id": org_id, "hostname": "PC-7", "os": "Windows 11"})
    r = c.post("/v1/migrate/ninja/import", json={"csv": "Device Name,Company\nPC-7,Acme\n"}).json()
    assert r["devices_added"] == 0


def test_enrollment_does_not_guess_between_two_devices_of_one_name(auth_client):
    c, org_id, _ = auth_client
    assert c.post("/v1/migrate/ninja/import", json={"csv": "Device Name,Company\nSERVER01,Acme\nSERVER01,Harbor\n"}).json()["devices_added"] == 2
    key = c.post("/v1/agent/enrollment-key").json()["enroll_key"]
    r = c.post("/v1/agent/enroll", json={"enroll_key": key, "hostname": "SERVER01"})
    assert r.status_code == 409 and "More than one endpoint" in r.json()["detail"]


def test_blank_client_rows_and_twin_headers(auth_client):
    c, _, _ = auth_client
    r = c.post("/v1/migrate/ninja/preview", json={"csv": "Host Name,Company,OS,os \nsrv01,Acme,Windows 11,\nsrv01,,,\n"}).json()
    assert (r["devices_in_file"], r["devices_new"], r["devices_already_here"]) == (1, 1, 0)
    assert r["rows"][0]["os"] == "Windows 11" and len(r["skipped"]) == 1
