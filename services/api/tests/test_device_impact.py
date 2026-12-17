"""What breaks if a computer goes down: direct services, what depends on them, who uses them, and nothing from other workspaces."""


def _device(c, org_id, host, customer_id=None):
    r = c.post("/v1/devices", json={"org_id": org_id, "hostname": host, "os": "Windows Server 2022", "customer_id": customer_id})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _service(c, name, device_id=None, people=0):
    r = c.post("/v1/topology/services", json={"name": name, "device_id": device_id, "people": people})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _needs(c, source, target):
    assert c.post("/v1/topology/dependencies", json={"source_id": source, "target_id": target}).status_code == 201


def _impact(c, *ids):
    r = c.get("/v1/topology/device-impact", params={"device_id": list(ids)})
    assert r.status_code == 200, r.text
    return r.json()


def test_follows_dependencies_and_names_the_client_and_people(auth_client):
    c, org_id, _ = auth_client
    acme = c.post("/v1/customers", json={"name": "Harbor Dental"}).json()["id"]
    files = _device(c, org_id, "FILES-01", acme)
    app = _device(c, org_id, "APP-01", acme)
    share = _service(c, "File share", files)
    books = _service(c, "QuickBooks", app, people=6)
    reports = _service(c, "Month-end reports", people=2)
    _needs(c, books, share)
    _needs(c, reports, books)
    d = _impact(c, files)
    assert d["summary"] == "If FILES-01 goes down, 3 services are affected, including QuickBooks (6 people at Harbor Dental)."
    by = {s["name"]: s for s in d["services"]}
    assert by["File share"]["direct"] and by["QuickBooks"]["because"] == ["File share"]
    assert by["Month-end reports"]["because"] == ["QuickBooks", "File share"]
    assert d["clients"] == ["Harbor Dental"]


def test_it_is_one_way(auth_client):
    c, org_id, _ = auth_client
    files, app = _device(c, org_id, "FILES-01"), _device(c, org_id, "APP-01")
    _needs(c, _service(c, "QuickBooks", app), _service(c, "File share", files))
    assert [s["name"] for s in _impact(c, app)["services"]] == ["QuickBooks"]


def test_unmapped_says_so_without_claiming_it_is_safe(auth_client):
    c, org_id, _ = auth_client
    d = _impact(c, _device(c, org_id, "LONE-01"))
    assert d["services"] == [] and "may only mean it has not been mapped" in d["summary"]


def test_a_dependency_loop_ends(auth_client):
    c, org_id, _ = auth_client
    pc = _device(c, org_id, "A-01")
    a, b = _service(c, "Service A", pc), _service(c, "Service B")
    _needs(c, a, b)
    _needs(c, b, a)
    assert len(_impact(c, pc)["services"]) == 2


def test_several_computers(auth_client):
    c, org_id, _ = auth_client
    one, two = _device(c, org_id, "A-01"), _device(c, org_id, "B-01")
    _service(c, "Payroll", one, people=1)
    _service(c, "Phones", two)
    assert _impact(c, one, two)["summary"] == "If these 2 computers go down, 2 services are affected, including Payroll (1 person)."


def test_people_is_kept_unless_sent(auth_client):
    c, _, _ = auth_client
    sid = _service(c, "Phones", people=9)
    assert c.patch(f"/v1/topology/services/{sid}", json={"name": "Phones", "description": "VoIP"}).json()["people"] == 9
    assert c.patch(f"/v1/topology/services/{sid}", json={"name": "Phones", "people": 4}).json()["people"] == 4


def test_another_workspace_is_refused(auth_client):
    c, org_id, _ = auth_client
    pc = _device(c, org_id, "A-01")
    _service(c, "Payroll", pc)
    b = c.post("/v1/auth/bootstrap", json={"name": "Workspace B"}).json()
    h = {"Authorization": f"Bearer {b['access_token']}"}
    r = c.get("/v1/topology/device-impact", params={"device_id": [pc]}, headers=h)
    assert r.status_code == 404 and "Payroll" not in r.text
