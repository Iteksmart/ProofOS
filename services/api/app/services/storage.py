"""Storage management: every volume of every endpoint, how fast it fills, and the disks underneath.

Fed by the agent's hourly inventory. Alerts open on a condition and clear when it goes away:
  storage.full      a volume at 85% (warning) or 95% (critical)
  storage.forecast  a volume on course to be full within 14 days (warning), from its growth over 2 weeks
  storage.health    a physical disk the operating system reports as failing (critical) or degraded (warning)
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re

from sqlalchemy.orm import Session

from app.models.models import Alert, Device, DeviceInventory, StorageSample
from app.services.monitoring import fingerprint, raise_alert, resolve_alert

WARN_PCT, CRIT_PCT, FORECAST_DAYS = 85.0, 95.0, 14
READ_ONLY_FS = {"erofs", "squashfs", "iso9660", "cdfs", "fuse.snapfuse"}
SKIP_FS = READ_ONLY_FS | {"tmpfs", "devtmpfs", "overlay", "udf", "proc", "sysfs", "nsfs"}
SKIP_PREFIX = ("/snap/", "/run", "/sys", "/proc", "/dev", "/var/lib/docker/", "/boot/efi")
MIN_BYTES = 1 << 30  # capacity includes small volumes; alerts retain the existing threshold
NON_VOLUME_FS = {"tmpfs", "devtmpfs", "overlay", "proc", "sysfs", "nsfs"}


def now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def aware(v):
    return v if v is None or v.tzinfo else v.replace(tzinfo=dt.timezone.utc)


def _identity(disk: dict) -> tuple[str, str | None, str]:
    device = disk.get("device") or ""
    if device.startswith("/dev/") and (disk.get("filesystem") or "").lower() == "btrfs":
        device = re.sub(r"\[/[^\]]*\]$", "", device)  # psutil can include a btrfs subvolume suffix
    uuid = (disk.get("fs_uuid") or "").strip() or None
    # Separate loop device paths can share an image. The report has no reliable backing-file identity.
    identity = ["device", device, uuid] if device else ["mountpoint", disk.get("mountpoint") or "", uuid]
    return device, uuid, hashlib.sha256(json.dumps(identity).encode()).hexdigest()


def unique_volumes(disks: list[dict]) -> list[dict]:
    """Retain a single capacity reading and all distinct mountpoints per volume."""
    groups = {}
    readings = []
    observed_uuids = {}
    for disk in sorted(disks, key=lambda d: d.get("mountpoint") or ""):
        fs = (disk.get("filesystem") or "").lower()
        if not disk.get("total_bytes") or fs in NON_VOLUME_FS:
            continue
        device, uuid, key = _identity(disk)
        source = (device, fs, disk["total_bytes"])
        if device and uuid:
            observed_uuids.setdefault(source, set()).add(uuid)
        readings.append((disk, fs, device, uuid, key, source))
    for disk, fs, device, uuid, key, source in readings:
        candidates = observed_uuids.get(source, ())
        # A covered or unreadable alias can lack a UUID while its other mounts report one.
        if not uuid and len(candidates) == 1:
            device, uuid, key = _identity({**disk, "fs_uuid": next(iter(candidates))})
        volume = groups.setdefault(key, {**disk, "device": device, "fs_uuid": uuid,
                                         "volume_key": key, "read_only": fs in READ_ONLY_FS,
                                         "mountpoints": []})
        mountpoint = disk.get("mountpoint")
        if mountpoint and mountpoint not in volume["mountpoints"]:
            volume["mountpoints"].append(mountpoint)
    return list(groups.values())


def totals(volumes: list[dict]) -> dict:
    total = sum(v["total_bytes"] for v in volumes)
    free = sum(min(v["total_bytes"], v["free_bytes"]) for v in volumes)
    used = total - free
    return {"total_bytes": total, "used_bytes": used, "free_bytes": free,
            "used_percent": round(100 * used / total, 1) if total else 0.0}


def inventory_storage(disks: list[dict]) -> dict:
    volumes = unique_volumes(disks)
    return {"volumes": [{**volume, **totals([volume])} for volume in volumes], "totals": totals(volumes)}


def _alert_mount(disk: dict) -> str | None:
    if disk["total_bytes"] < MIN_BYTES or (disk.get("filesystem") or "").lower() in SKIP_FS:
        return None
    return min((mount for mount in disk["mountpoints"] if not mount.startswith(SKIP_PREFIX)),
               key=lambda mount: (len(mount), mount), default=None)


def resolve_read_only_alerts(db: Session, device: Device, volumes: list[dict]) -> list[int]:
    """Close prior space alerts for inherently read-only volumes in this snapshot."""
    read_only_mounts = {mount for volume in volumes if volume["read_only"] for mount in volume["mountpoints"]}
    # An overmount can leave the same path in a writable volume's inventory.
    other_mounts = {mount for volume in volumes if not volume["read_only"] for mount in volume["mountpoints"]}
    fingerprints = {
        fingerprint(device.org_id, device.id, kind, f"{prefix}:{device.id}:{mount}")
        for mount in read_only_mounts - other_mounts
        for kind, prefix in (("storage.full", "storage"), ("storage.forecast", "forecast"))
    }
    if not fingerprints:
        return []
    alerts = (db.query(Alert).filter(Alert.org_id == device.org_id, Alert.device_id == device.id,
                                   Alert.acked.is_(False), Alert.fingerprint.in_(fingerprints))
              .order_by(Alert.id).with_for_update().all())
    for alert in alerts:
        alert.acked = True
    return [alert.id for alert in alerts]


def _sample_query(db: Session, device_id: int, disk: dict):
    return db.query(StorageSample).filter(
        StorageSample.device_id == device_id,
        StorageSample.volume_key == disk["volume_key"],
    )


def growth(samples: list[StorageSample]) -> float | None:
    """Bytes per day by least squares over the samples, or None without at least 6 hours of history."""
    if len(samples) < 3:
        return None
    t0 = aware(samples[0].at)
    xs = [(aware(s.at) - t0).total_seconds() / 86400 for s in samples]
    if xs[-1] - xs[0] < 0.25:
        return None
    ys = [s.used_bytes for s in samples]
    n, mx, my = len(xs), sum(xs) / len(xs), sum(ys) / len(ys)
    den = sum((x - mx) ** 2 for x in xs)
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den if den else None


def volume_view(db: Session, device: Device, disk: dict) -> dict:
    usage = totals([disk])
    monitor = _alert_mount(disk) is not None
    rate = None
    if monitor:
        since = now() - dt.timedelta(days=14)
        samples = (_sample_query(db, device.id, disk).filter(StorageSample.at >= since)
                   .order_by(StorageSample.at, StorageSample.mountpoint, StorageSample.id))
        by_timestamp = {}
        for sample in samples:
            by_timestamp.setdefault(sample.at, sample)
        rate = growth(list(by_timestamp.values()))
    days_left = round(usage["free_bytes"] / rate, 1) if rate and rate > 0 else None
    pct = usage["used_percent"]
    status = "ok"
    if monitor and (pct >= WARN_PCT or (days_left is not None and days_left < FORECAST_DAYS)):
        status = "critical" if pct >= CRIT_PCT else "warning"
    return {"device_id": device.id, "hostname": device.hostname, **disk, **usage, "monitored": monitor,
            "growth_bytes_per_day": round(rate) if rate is not None else None, "days_to_full": days_left, "status": status}


def record(db: Session, device: Device, disks: list[dict], health: list[dict]) -> list[dict]:
    """Store a sample per volume (at most one per 50 minutes), then raise or clear storage alerts."""
    t = now()
    views = []
    volumes = unique_volumes(disks)
    resolve_read_only_alerts(db, device, volumes)
    mount_choices = ((disk, _alert_mount(disk)) for disk in volumes)
    monitored = [(disk, mount) for disk, mount in mount_choices if mount is not None]
    for disk, monitor_mount in monitored[:64]:
        last = _sample_query(db, device.id, disk).order_by(StorageSample.at.desc()).first()
        if last is None or t - aware(last.at) >= dt.timedelta(minutes=50):
            usage = totals([disk])
            db.add(StorageSample(org_id=device.org_id, device_id=device.id, mountpoint=disk["mountpoint"],
                                 volume_key=disk["volume_key"], total_bytes=usage["total_bytes"], used_bytes=usage["used_bytes"], at=t))
            db.flush()
        v = volume_view(db, device, disk)
        views.append(v)
        key = f"storage:{device.id}:{monitor_mount}"
        if v["used_percent"] >= WARN_PCT:
            raise_alert(db, device.org_id, device.id, "storage.full", "critical" if v["used_percent"] >= CRIT_PCT else "warning",
                        f"{device.hostname} {monitor_mount} is {v['used_percent']}% full ({_gb(v['free_bytes'])} free)", key, recurring=True)
        else:
            resolve_alert(db, device.org_id, device.id, "storage.full", key)
        fkey = f"forecast:{device.id}:{monitor_mount}"
        if v["days_to_full"] is not None and v["days_to_full"] < FORECAST_DAYS and v["used_percent"] < CRIT_PCT:
            raise_alert(db, device.org_id, device.id, "storage.forecast", "warning",
                        f"{device.hostname} {monitor_mount} will be full in about {v['days_to_full']:g} days "
                        f"(growing {_gb(v['growth_bytes_per_day'])} a day)", fkey, recurring=True)
        else:
            resolve_alert(db, device.org_id, device.id, "storage.forecast", fkey)
    for d in health[:32]:
        key = f"diskhealth:{device.id}:{d.get('name', '')}"
        state = (d.get("health") or "unknown").lower()
        if state in ("unhealthy", "warning"):
            raise_alert(db, device.org_id, device.id, "storage.health", "critical" if state == "unhealthy" else "warning",
                        f"{device.hostname}: disk {d.get('model') or d.get('name')} reports {state}{': ' + d['detail'] if d.get('detail') else ''}. Back it up and plan a replacement.", key, recurring=True)
        elif state == "healthy":
            resolve_alert(db, device.org_id, device.id, "storage.health", key)
    if t.minute < 5:  # keep about 60 days of history
        db.query(StorageSample).filter(StorageSample.device_id == device.id, StorageSample.at < t - dt.timedelta(days=60)).delete(synchronize_session=False)
    db.commit()
    return views


def _gb(n) -> str:
    n = float(n or 0)
    return f"{n / (1 << 40):.1f} TB" if n >= 1 << 40 else f"{n / (1 << 30):.1f} GB" if n >= 1 << 30 else f"{n / (1 << 20):.0f} MB"


def fleet(db: Session, org_id: int) -> dict:
    devices = {d.id: d for d in db.query(Device).filter(Device.org_id == org_id).all()}
    volumes, disks = [], []
    by_endpoint = {}
    for inv in db.query(DeviceInventory).filter(DeviceInventory.org_id == org_id).all():
        dev = devices.get(inv.device_id)
        if dev is None or dev.status == "retired":
            continue
        payload = json.loads(inv.payload or "{}")
        current = [volume_view(db, dev, d) for d in unique_volumes(payload.get("disks") or [])]
        by_endpoint[dev.id] = current
        volumes.extend(current)
        disks += [{"device_id": dev.id, "hostname": dev.hostname, **d} for d in payload.get("disk_health") or []]
    order = {"critical": 0, "warning": 1, "ok": 2}
    volumes.sort(key=lambda v: (order[v["status"]], -(v["used_percent"])))
    return {"volumes": volumes, "disks": disks, "endpoint_totals": [
        {"device_id": device_id, "hostname": devices[device_id].hostname, **totals(current)}
        for device_id, current in by_endpoint.items()
    ], "totals": {
        **totals(volumes),
        "critical": sum(1 for v in volumes if v["status"] == "critical"), "warning": sum(1 for v in volumes if v["status"] == "warning"),
        "failing_disks": sum(1 for d in disks if (d.get("health") or "").lower() in ("unhealthy", "warning"))},
        "thresholds": {"warning_percent": WARN_PCT, "critical_percent": CRIT_PCT, "forecast_days": FORECAST_DAYS}}


PS = "#proofos:shell=powershell\n"  # the agent's default on Windows is cmd.exe


# Fixed, reviewed commands only: nothing typed by a user reaches the endpoint's shell.
def largest_folders_command(os_name: str, path: str) -> str:
    if is_windows(os_name):
        p = path.replace("'", "''")
        return (PS + "$ErrorActionPreference='SilentlyContinue'; Get-ChildItem -LiteralPath '" + p + "' -Directory -Force | ForEach-Object { "
                "$s = (Get-ChildItem -LiteralPath $_.FullName -Recurse -File -Force | Measure-Object Length -Sum).Sum; "
                "[pscustomobject]@{Bytes=[int64]$s; Path=$_.FullName} } | Sort-Object Bytes -Descending | Select-Object -First 20 | "
                "ForEach-Object { 'FOLDER|' + $_.Bytes + '|' + $_.Path }")
    q = "'" + path.replace("'", "'\\''") + "'"
    return f"du -x -b --max-depth=1 {q} 2>/dev/null | sort -rn | head -21 | awk -F'\\t' '{{print \"FOLDER|\" $1 \"|\" $2}}'"


def parse_folders(output: str) -> list[dict]:
    out = []
    for line in (output or "").splitlines():
        parts = line.strip().split("|", 2)
        if len(parts) == 3 and parts[0] == "FOLDER" and parts[1].isdigit():
            out.append({"bytes": int(parts[1]), "path": parts[2]})
    return out


CLEANUPS = {
    "windows": {
        "temp": ("Temporary files older than 7 days", PS + "$c=(Get-Date).AddDays(-7); $f=Get-PSDrive C | Select-Object -Expand Free; "
                 "Get-ChildItem -Path $env:windir\\Temp, C:\\Users\\*\\AppData\\Local\\Temp -Recurse -Force -File -ErrorAction SilentlyContinue | "
                 "Where-Object { $_.LastWriteTime -lt $c } | Remove-Item -Force -ErrorAction SilentlyContinue; "
                 "'FREED|' + ((Get-PSDrive C | Select-Object -Expand Free) - $f)"),
        "update_cache": ("Windows Update download cache", PS + "$f=Get-PSDrive C | Select-Object -Expand Free; Stop-Service wuauserv -Force; "
                         "Remove-Item -Path $env:windir\\SoftwareDistribution\\Download\\* -Recurse -Force -ErrorAction SilentlyContinue; "
                         "Start-Service wuauserv; 'FREED|' + ((Get-PSDrive C | Select-Object -Expand Free) - $f)"),
        "recycle_bin": ("Recycle bins", PS + "$f=Get-PSDrive C | Select-Object -Expand Free; Clear-RecycleBin -Force -ErrorAction SilentlyContinue; "
                        "'FREED|' + ((Get-PSDrive C | Select-Object -Expand Free) - $f)"),
    },
    "posix": {
        "temp": ("Files in /tmp not used for 7 days", "b=$(df -B1 --output=avail / | tail -1); find /tmp -xdev -type f -atime +7 -delete 2>/dev/null; "
                 "echo FREED\\|$(( $(df -B1 --output=avail / | tail -1) - b ))"),
        "journal": ("System journal older than 14 days", "b=$(df -B1 --output=avail / | tail -1); journalctl --vacuum-time=14d >/dev/null 2>&1; "
                    "echo FREED\\|$(( $(df -B1 --output=avail / | tail -1) - b ))"),
        "package_cache": ("Package manager cache", "b=$(df -B1 --output=avail / | tail -1); (apt-get clean || dnf clean all || yum clean all || apk cache clean) >/dev/null 2>&1; "
                          "echo FREED\\|$(( $(df -B1 --output=avail / | tail -1) - b ))"),
    },
}


def is_windows(os_name: str | None) -> bool:
    """Agents report "Windows Server 2022", "Win 11" and similar."""
    return (os_name or "").strip().lower().startswith("win")


def cleanup_options(os_name: str) -> dict:
    return CLEANUPS["windows" if is_windows(os_name) else "posix"]
