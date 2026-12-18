"""Documentation linked to computers and services: shows where it is needed, never across clients or workspaces."""
from app.core.db import SessionLocal
from app.core.security import create_access_token
from app.models.models import User


def _client(c, name):
    return c.post("/v1/customers", json={"name": name}).json()["id"]


def _device(c, org_id, host, customer_id=None):
    r = c.post("/v1/devices", json={"org_id": org_id, "hostname": host, "os": "Windows Server 2022", "customer_id": customer_id})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _doc(c, client_id, title="Restore the file server"):
    r = c.post(f"/v1/client-docs/clients/{client_id}", json={"title": title, "body": "Call the owner first, then restore from last night."})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _service(c, name, device_id=None):
    r = c.post("/v1/topology/services", json={"name": name, "device_id": device_id})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _link(c, doc, devices=(), services=(), sites=()):
    return c.put(f"/v1/client-docs/{doc}/links", json={"devices": list(devices), "services": list(services), "sites": list(sites)})


def _site(c, client_id, name):
    r = c.post(f"/v1/customers/{client_id}/sites", json={"name": name})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _move(c, client_id, device, site):
    r = c.put(f"/v1/customers/{client_id}/devices/{device}/site", json={"site_id": site})
    assert r.status_code == 200, r.text


def test_a_site_page_shows_on_every_computer_at_that_site_only(auth_client):
    c, org_id, _ = auth_client
    acme = _client(c, "Acme")
    north, south = _site(c, acme, "North office"), _site(c, acme, "South office")
    a, b = _device(c, org_id, "A-01", acme), _device(c, org_id, "B-01", acme)
    _move(c, acme, a, north)
    _move(c, acme, b, south)
    doc = _doc(c, acme, "North office Wi-Fi")
    assert _link(c, doc, sites=[north]).json()["links"]["sites"] == [{"id": north, "name": "North office"}]
    assert c.get(f"/v1/client-docs/computers/{a}").json()["docs"][0]["because"] == ["linked to the site North office"]
    assert c.get(f"/v1/client-docs/computers/{b}").json()["docs"] == []
    _move(c, acme, b, north)
    assert len(c.get(f"/v1/client-docs/computers/{b}").json()["docs"]) == 1


def test_another_clients_site_is_refused_and_removing_a_site_drops_its_links(auth_client):
    c, org_id, _ = auth_client
    acme, globex = _client(c, "Acme"), _client(c, "Globex")
    mine, theirs = _site(c, acme, "Main"), _site(c, globex, "Their office")
    doc = _doc(c, acme)
    assert _link(c, doc, sites=[theirs]).status_code == 422
    assert _link(c, doc, sites=[mine]).status_code == 200
    assert c.delete(f"/v1/customers/{acme}/sites/{mine}").status_code in (200, 204)
    assert c.get(f"/v1/client-docs/clients/{acme}").json()["docs"][0]["links"]["sites"] == []


def test_a_page_shows_on_its_computer_and_on_services_running_there(auth_client):
    c, org_id, _ = auth_client
    acme = _client(c, "Acme")
    files, app = _device(c, org_id, "FILES-01", acme), _device(c, org_id, "APP-01", acme)
    books = _service(c, "QuickBooks", app)
    runbook, books_doc = _doc(c, acme, "Restore the file server"), _doc(c, acme, "QuickBooks support")
    assert _link(c, runbook, devices=[files]).status_code == 200
    assert _link(c, books_doc, services=[books]).status_code == 200
    on_files = c.get(f"/v1/client-docs/computers/{files}").json()["docs"]
    assert [d["title"] for d in on_files] == ["Restore the file server"] and on_files[0]["because"] == ["linked to FILES-01"]
    on_app = c.get(f"/v1/client-docs/computers/{app}").json()["docs"]
    assert [d["title"] for d in on_app] == ["QuickBooks support"] and on_app[0]["because"] == ["linked to the service QuickBooks"]
    assert [d["title"] for d in c.get(f"/v1/client-docs/services/{books}").json()["docs"]] == ["QuickBooks support"]


def test_the_ticket_lists_pages_for_its_computer_first(auth_client):
    c, org_id, _ = auth_client
    acme = _client(c, "Acme")
    files = _device(c, org_id, "FILES-01", acme)
    _doc(c, acme, "Alarm codes")
    mine = _doc(c, acme, "Zebra: restore the file server")
    _link(c, mine, devices=[files])
    t = c.post("/v1/tickets", json={"org_id": org_id, "title": "Files will not open", "customer_id": acme, "device_id": files}).json()
    docs = c.get(f"/v1/client-docs/tickets/{t['id']}").json()["docs"]
    assert [(d["title"], d["relevant"]) for d in docs] == [("Zebra: restore the file server", True), ("Alarm codes", False)]
    assert docs[0]["links"]["devices"] == [{"id": files, "name": "FILES-01"}]


def test_linking_replaces_and_can_be_cleared(auth_client):
    c, org_id, _ = auth_client
    acme = _client(c, "Acme")
    a, b = _device(c, org_id, "A-01", acme), _device(c, org_id, "B-01", acme)
    doc = _doc(c, acme)
    _link(c, doc, devices=[a])
    assert _link(c, doc, devices=[b]).json()["links"]["devices"] == [{"id": b, "name": "B-01"}]
    assert c.get(f"/v1/client-docs/computers/{a}").json()["docs"] == []
    assert _link(c, doc).json()["links"] == {"devices": [], "services": [], "sites": []}


def test_cannot_link_to_another_clients_computer_or_service(auth_client):
    c, org_id, _ = auth_client
    acme, globex = _client(c, "Acme"), _client(c, "Globex")
    theirs = _device(c, org_id, "GLOBEX-1", globex)
    their_service = _service(c, "Globex ERP", theirs)
    doc = _doc(c, acme)
    for r in (_link(c, doc, devices=[theirs]), _link(c, doc, services=[their_service])):
        assert r.status_code == 422 and "Acme" in r.text
    assert c.get(f"/v1/client-docs/clients/{acme}").json()["targets"] == {"devices": [], "services": [], "sites": []}


def test_deleting_a_page_removes_its_links(auth_client):
    c, org_id, _ = auth_client
    acme = _client(c, "Acme")
    pc = _device(c, org_id, "A-01", acme)
    doc = _doc(c, acme)
    _link(c, doc, devices=[pc])
    assert c.delete(f"/v1/client-docs/{doc}").status_code == 204
    assert c.get(f"/v1/client-docs/computers/{pc}").json()["docs"] == []


def test_readers_can_see_but_not_change_links(auth_client):
    c, org_id, _ = auth_client
    acme = _client(c, "Acme")
    pc = _device(c, org_id, "A-01", acme)
    doc = _doc(c, acme)
    _link(c, doc, devices=[pc])
    with SessionLocal() as db:
        u = User(org_id=org_id, email="viewer@msp.test", role="viewer", hashed_password="not-a-login")
        db.add(u)
        db.commit()
        uid = u.id
    h = {"Authorization": f"Bearer {create_access_token(str(uid), {'email': 'viewer@msp.test', 'role': 'viewer', 'org_id': org_id})}"}
    assert c.get(f"/v1/client-docs/computers/{pc}", headers=h).status_code == 403
    assert c.put(f"/v1/client-docs/{doc}/links", json={"devices": [], "services": []}, headers=h).status_code == 403


def test_another_workspace_sees_and_changes_nothing(auth_client):
    c, org_id, _ = auth_client
    acme = _client(c, "Acme")
    pc = _device(c, org_id, "A-01", acme)
    svc = _service(c, "Payroll", pc)
    doc = _doc(c, acme)
    _link(c, doc, devices=[pc])
    b = c.post("/v1/auth/bootstrap", json={"name": "Workspace B"}).json()
    h = {"Authorization": f"Bearer {b['access_token']}"}
    assert c.get(f"/v1/client-docs/computers/{pc}", headers=h).status_code == 404
    assert c.get(f"/v1/client-docs/services/{svc}", headers=h).status_code == 404
    assert c.put(f"/v1/client-docs/{doc}/links", json={"devices": [], "services": []}, headers=h).status_code == 404
