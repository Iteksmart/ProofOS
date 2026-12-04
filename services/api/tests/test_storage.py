"""Storage management: per-volume alerts, growth forecast, disk health, largest folders and cleanups."""
from __future__ import annotations

import datetime as dt

GB = 1 << 30


def _dev(c, org_id, name="file-srv-01", os_name="Windows Server 2022"):
    d = c.post("/v1/devices", json={"org_id": org_id, "hostname": name, "os": os_name, "device_type": "server"}).json()
    agent = {"X-Agent-Token": d["device_secret"]}
    c.post(f"/v1/devices/{d['id']}/heartbeat", headers=agent, json={"status": "online", "agent_version": "2.6.0"})
    return d, agent


def _inv(c, d, agent, disks, health=None):
    r = c.post(f"/v1/devices/{d['id']}/inventory", headers=agent, json={"hostname": d["hostname"], "os": "Windows", "disks": disks,
                                                                        "disk_health": health or [], "software_status": "unavailable"})
    assert r.status_code == 200, r.text


def _alerts(c, org_id, kind):
    return [a for a in c.get(f"/v1/monitor/alerts?org_id={org_id}").json() if a["kind"] == kind and not a.get("acked")]


def test_volume_thresholds_health_and_overview(auth_client):
    c, org_id, _ = auth_client
    d, agent = _dev(c, org_id)
    disks = [{"device": "C:", "mountpoint": "C:\\", "filesystem": "NTFS", "total_bytes": 100 * GB, "free_bytes": 50 * GB},
             {"device": "D:", "mountpoint": "D:\\", "filesystem": "NTFS", "total_bytes": 1000 * GB, "free_bytes": 80 * GB},
             {"device": "E:", "mountpoint": "E:\\", "filesystem": "FAT32", "total_bytes": 100 * (1 << 20), "free_bytes": 1 << 20}]  # tiny: counted, not monitored
    _inv(c, d, agent, disks, [{"name": "Disk 0", "model": "Samsung 870", "health": "warning", "detail": "Predictive failure"}])
    full = _alerts(c, org_id, "storage.full")
    assert len(full) == 1 and full[0]["severity"] == "warning" and "D:\\ is 92.0% full" in full[0]["message"]
    health = _alerts(c, org_id, "storage.health")
    assert len(health) == 1 and "Samsung 870 reports warning" in health[0]["message"]

    disks[1]["free_bytes"] = 30 * GB  # 97%: critical, same alert, not a second one
    _inv(c, d, agent, disks, [{"name": "Disk 0", "model": "Samsung 870", "health": "healthy"}])
    full = _alerts(c, org_id, "storage.full")
    assert len(full) == 1 and full[0]["severity"] == "critical"
    assert _alerts(c, org_id, "storage.health") == []  # cleared

    over = c.get("/v1/storage").json()
    assert over["volumes"][0]["mountpoint"] == "D:\\"  # monitored critical volumes first
    assert {v["mountpoint"] for v in over["volumes"]} == {"D:\\", "C:\\", "E:\\"}
    assert over["volumes"][0]["status"] == "critical" and over["totals"]["critical"] == 1

    disks[1]["free_bytes"] = 500 * GB
    _inv(c, d, agent, disks)
    assert _alerts(c, org_id, "storage.full") == []


def test_read_only_storage_keeps_capacity_and_clears_false_alerts(auth_client):
    from app.core.db import SessionLocal
    from app.models.models import Alert, StorageSample
    from app.services.monitoring import raise_alert

    c, org_id, _ = auth_client
    endpoint, agent = _dev(c, org_id, "htch-runtime", "Ubuntu 24.04")
    device_id = endpoint["id"]
    fs_uuid = "34a2a435-d426-489f-9fa7-b5e34241d4d1"
    erofs_uuid = "34a2a435-d426-489f-9fa7-b5e34241d4d2"
    erofs = {"device": "/dev/vdc1", "filesystem": "erofs", "total_bytes": 4618940416, "free_bytes": 0}
    disks = [
        {**erofs, "mountpoint": "/etc/hosts", "fs_uuid": erofs_uuid}, {**erofs, "mountpoint": "/home/hatch"},
        {"device": "/dev/mapper/rv", "mountpoint": "/home/hatch", "filesystem": "btrfs",
         "fs_uuid": fs_uuid, "total_bytes": 161042399232, "free_bytes": 2 * GB},
        {"device": "/dev/vdc4", "mountpoint": "/opt/hatch-private/configs", "filesystem": "squashfs",
         "total_bytes": 94765056, "free_bytes": 0},
    ]
    with SessionLocal() as db:
        false_alert, _ = raise_alert(db, org_id, device_id, "storage.full", "critical", "Read-only image reported full",
                                     f"storage:{device_id}:/etc/hosts")
        false_forecast, _ = raise_alert(db, org_id, device_id, "storage.forecast", "warning", "Read-only image forecast",
                                        f"forecast:{device_id}:/etc/hosts")
        writable_alert, _ = raise_alert(db, org_id, device_id, "storage.full", "critical", "Writable Btrfs is almost full",
                                         f"storage:{device_id}:/home/hatch")
        db.commit()
        false_ids = [false_alert.id, false_forecast.id]
        writable_id = writable_alert.id

    _inv(c, endpoint, agent, disks)
    for _ in range(2):
        assert [alert["id"] for alert in _alerts(c, org_id, "storage.full")] == [writable_id]
        assert _alerts(c, org_id, "storage.forecast") == []
        _inv(c, endpoint, agent, disks)
    with SessionLocal() as db:
        assert all(db.get(Alert, alert_id).acked for alert_id in false_ids)
        assert [sample.mountpoint for sample in db.query(StorageSample).filter_by(device_id=device_id)] == ["/home/hatch"]

    endpoint_storage = c.get(f"/v1/devices/{device_id}/inventory").json()["storage"]
    fleet = c.get("/v1/storage").json()
    assert len(endpoint_storage["volumes"]) == len(fleet["volumes"]) == 3
    assert endpoint_storage["totals"]["total_bytes"] == fleet["totals"]["total_bytes"] == 165756104704
    assert fleet["totals"]["critical"] == 1
    for volumes in (endpoint_storage["volumes"], fleet["volumes"]):
        by_device = {v["device"]: v for v in volumes}
        assert by_device["/dev/vdc1"]["read_only"] and by_device["/dev/vdc1"]["used_percent"] == 100
        assert by_device["/dev/vdc1"]["fs_uuid"] == erofs_uuid
        assert by_device["/dev/vdc1"]["mountpoints"] == ["/etc/hosts", "/home/hatch"]
        assert by_device["/dev/vdc4"]["fs_uuid"] is None
        assert by_device["/dev/mapper/rv"]["fs_uuid"] == fs_uuid
    assert next(v for v in fleet["volumes"] if v["device"] == "/dev/vdc1")["monitored"] is False


def test_growth_forecast(auth_client):
    c, org_id, _ = auth_client
    d, agent = _dev(c, org_id, "db-srv-01")
    from app.core.db import SessionLocal
    from app.models.models import StorageSample
    from app.services import storage

    t = dt.datetime.now(dt.timezone.utc)
    disk = {"device": "/dev/sdb1", "mountpoint": "/data", "filesystem": "xfs",
            "total_bytes": 1000 * GB, "free_bytes": 330 * GB}
    volume_key = storage.unique_volumes([disk])[0]["volume_key"]
    with SessionLocal() as db:  # 7 days of history growing 10 GB a day on a 1 TB volume
        for i in range(8):
            db.add(StorageSample(org_id=org_id, device_id=d["id"], mountpoint="/data", volume_key=volume_key, total_bytes=1000 * GB,
                                 used_bytes=(600 + 10 * i) * GB, at=t - dt.timedelta(days=7 - i, hours=1)))
        db.commit()
    _inv(c, d, agent, [disk])
    vol = next(v for v in c.get("/v1/storage").json()["volumes"] if v["mountpoint"] == "/data")
    assert 9.5 * GB < vol["growth_bytes_per_day"] < 10.5 * GB and 30 < vol["days_to_full"] < 36
    assert _alerts(c, org_id, "storage.forecast") == []  # over a month away: no alert

    _inv(c, d, agent, [{**disk, "free_bytes": 100 * GB}])

    with SessionLocal() as db:  # same rate, 100 GB free: about 10 days left
        db.query(StorageSample).filter(StorageSample.device_id == d["id"]).order_by(StorageSample.id.desc()).first().at = t - dt.timedelta(hours=3)
        db.commit()
    _inv(c, d, agent, [{"device": "/dev/sdb1", "mountpoint": "/data", "filesystem": "xfs", "total_bytes": 1000 * GB, "free_bytes": 100 * GB}])
    fc = _alerts(c, org_id, "storage.forecast")
    assert len(fc) == 1 and "will be full in about" in fc[0]["message"]
    assert storage.growth([]) is None


def test_largest_folders_and_cleanups(auth_client):
    c, org_id, _ = auth_client
    d, agent = _dev(c, org_id)
    assert c.post(f"/v1/storage/devices/{d['id']}/largest-folders", json={"path": "C:\\; Remove-Item x"}).status_code == 422
    r = c.post(f"/v1/storage/devices/{d['id']}/largest-folders", json={"path": "C:\\Users"})
    assert r.status_code == 202
    job = c.get(f"/v1/agent/jobs?device_id={d['id']}", headers=agent).json()["jobs"][0]["envelope"]
    assert "Get-ChildItem -LiteralPath 'C:\\Users'" in job["body"]
    c.post(f"/v1/agent/runs/{job['run_id']}/start", headers=agent)
    c.post(f"/v1/scripts/runs/{job['run_id']}/complete", headers=agent, json={"exit_code": 0,
           "output": "FOLDER|52000000000|C:\\Users\\dana\nFOLDER|1200|C:\\Users\\Public\nnoise"})
    res = c.get(f"/v1/storage/runs/{r.json()['run_id']}").json()
    assert res["folders"] == [{"bytes": 52000000000, "path": "C:\\Users\\dana"}, {"bytes": 1200, "path": "C:\\Users\\Public"}]

    opts = {o["key"] for o in c.get(f"/v1/storage/devices/{d['id']}/cleanups").json()["options"]}
    assert opts == {"temp", "update_cache", "recycle_bin"}
    assert c.post(f"/v1/storage/devices/{d['id']}/cleanup", json={"action": "journal"}).status_code == 422  # Linux-only
    run = c.post(f"/v1/storage/devices/{d['id']}/cleanup", json={"action": "temp"}).json()
    job = c.get(f"/v1/agent/jobs?device_id={d['id']}", headers=agent).json()["jobs"][0]["envelope"]
    c.post(f"/v1/agent/runs/{job['run_id']}/start", headers=agent)
    c.post(f"/v1/scripts/runs/{job['run_id']}/complete", headers=agent, json={"exit_code": 0, "output": "FREED|4294967296"})
    assert c.get(f"/v1/storage/runs/{run['run_id']}").json()["freed_bytes"] == 4294967296


def test_windows_commands_run_in_powershell():
    from app.services import storage
    for os_name in ("Win 11", "Windows Server 2022"):
        assert storage.largest_folders_command(os_name, "C:\\").startswith("#proofos:shell=powershell\n")
        assert all(v[1].startswith("#proofos:shell=powershell\n") for v in storage.cleanup_options(os_name).values())
    assert "du -x" in storage.largest_folders_command("Ubuntu 24.04", "/")


def test_history_cleanup_at_the_top_of_the_hour(auth_client, monkeypatch):
    """The 60-day clean-up runs in the first minutes of an hour; it once crashed there and failed the inventory upload."""
    from app.core.db import SessionLocal
    from app.models.models import StorageSample
    from app.services import storage

    real = storage.now
    monkeypatch.setattr(storage, "now", lambda: real().replace(minute=2))
    c, org_id, _ = auth_client
    d, agent = _dev(c, org_id, "old-srv")
    with SessionLocal() as db:
        db.add(StorageSample(org_id=org_id, device_id=d["id"], mountpoint="C:\\", total_bytes=100 * GB, used_bytes=10 * GB,
                             at=dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=90)))
        db.commit()
    r = _inv(c, d, agent, [{"device": "C:", "mountpoint": "C:\\", "filesystem": "NTFS", "total_bytes": 100 * GB, "free_bytes": 60 * GB}])
    with SessionLocal() as db:
        ages = [storage.aware(s.at) for s in db.query(StorageSample).filter(StorageSample.device_id == d["id"])]
    assert ages and all(a > dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=61) for a in ages)  # the 90-day-old sample is gone


def test_htch_runtime_inventory_and_workspace_use_the_same_distinct_volume_totals(auth_client):
    c, org_id, _ = auth_client
    endpoint, agent = _dev(c, org_id, "htch-runtime", "Ubuntu 24.04")
    rv = [
        "/home/hatch", "/run/hatch/resume", "/home/hatch", "/var/lib/hatch/os-intent",
        "/var/cache/apt/archives", "/var/lib/hatch/git", "/var/lib/hatch/catalog_search_media",
        "/var/lib/hatch/ticketmaster",
    ]
    squashfs = [
        "/etc/hosts", "/etc/resolv.conf", "/home/hatch/assets", "/opt/hatch",
        "/opt/hatch/bin/expedia", "/opt/hatch/bin/dreamrender-connector-cli",
        "/opt/muse/assets", "/opt/muse/skills", "/home/hatch/assets",
        "/opt/hatch/bin/hatch", "/opt/hatch/templates",
    ]
    private = ["/opt/hatch-private/configs", "/opt/hatch-private/prompts"]
    capacities = [161042399232, 1353056256, 94765056]
    free = 159197331456
    mounts = [
        {"device": f"/dev/mapper/{path}", "filesystem": fs, "mountpoint": mount,
         "total_bytes": capacity, "free_bytes": available}
        for path, fs, capacity, available, paths in [
            ("rv", "btrfs", capacities[0], free, rv),
            ("opt_hatch", "squashfs", capacities[1], 0, squashfs),
            ("opt_hatch_private", "squashfs", capacities[2], 0, private),
        ]
        for mount in paths
    ]
    _inv(c, endpoint, agent, mounts)
    snapshot = c.get(f"/v1/devices/{endpoint['id']}/inventory").json()
    assert len(snapshot["inventory"]["disks"]) == 21
    volumes = snapshot["storage"]["volumes"]
    assert len(volumes) == 3
    by_device = {v["device"]: v for v in volumes}
    assert by_device["/dev/mapper/rv"]["mountpoints"] == sorted(set(rv))
    assert by_device["/dev/mapper/opt_hatch"]["mountpoints"] == sorted(set(squashfs))
    assert by_device["/dev/mapper/opt_hatch_private"]["mountpoints"] == sorted(set(private))
    total = sum(capacities)
    endpoint_totals = snapshot["storage"]["totals"]
    assert endpoint_totals == {"total_bytes": total, "used_bytes": total - free,
                               "free_bytes": free, "used_percent": round(100 * (total - free) / total, 1)}
    fleet = c.get("/v1/storage").json()
    assert len(fleet["volumes"]) == 3
    assert fleet["endpoint_totals"] == [{"device_id": endpoint["id"], "hostname": "htch-runtime", **endpoint_totals}]
    assert all(fleet["totals"][key] == value for key, value in endpoint_totals.items())
    assert fleet["totals"]["critical"] == 0  # read-only squashfs reporting zero free is expected
    assert _alerts(c, org_id, "storage.full") == []

    second, second_agent = _dev(c, org_id, "second-device", "Ubuntu 24.04")
    _inv(c, second, second_agent, mounts[:2])
    fleet = c.get("/v1/storage").json()
    assert len(fleet["volumes"]) == 4
    assert fleet["totals"]["total_bytes"] == total + capacities[0]


def test_volume_identity_uses_uuid_with_device_fallback():
    from app.services.storage import inventory_storage

    def disk(device, mount, fs="btrfs", uuid=None, total=100, free=10):
        return {"device": device, "mountpoint": mount, "filesystem": fs, "fs_uuid": uuid,
                "total_bytes": total, "free_bytes": free}

    volumes = inventory_storage([
        disk("/dev/mapper/rv[/@]", "/z", uuid="a", free=12),
        disk("/dev/mapper/rv[/@home]", "/a", uuid="a"),
        disk("/dev/mapper/rv", "/b", uuid="b"),
        disk("/dev/mapper/rv", "/ambiguous"),
        disk("/dev/sdb", "/c", uuid="a"),
        disk("server:/export", "/nfs", fs="nfs"),
        disk("server:/export", "/nfs-bind", fs="nfs"),
        disk("//server/share", "/smb", fs="cifs"),
        disk("/dev/loop0", "/image1", fs="squashfs"),
        disk("/dev/loop0", "/image1-bind", fs="squashfs"),
        disk("/dev/loop1", "/image2", fs="squashfs"),
        disk("proc", "/proc", "proc", total=0, free=0),
    ])["volumes"]
    assert len(volumes) == 8
    rv = next(v for v in volumes if v["device"] == "/dev/mapper/rv" and v["fs_uuid"] == "a")
    assert rv["mountpoints"] == ["/a", "/z"] and rv["used_bytes"] == 90
    assert next(v for v in volumes if v["device"] == "/dev/mapper/rv" and v["fs_uuid"] is None)["mountpoints"] == ["/ambiguous"]
    assert next(v for v in volumes if v["device"] == "server:/export")["mountpoints"] == ["/nfs", "/nfs-bind"]
    assert next(v for v in volumes if v["device"] == "/dev/loop0")["mountpoints"] == ["/image1", "/image1-bind"]
