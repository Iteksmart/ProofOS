"""Storage management: every volume of every endpoint, how fast it fills, and the disks underneath.

Fed by the agent's hourly inventory. Alerts open on a condition and clear when it goes away:
  storage.full      a volume at 85% (warning) or 95% (critical)
  storage.forecast  a volume on course to be full within 14 days (warning), from its growth over 2 weeks
  storage.health    a physical disk the operating system reports as failing (critical) or degraded (warning)
"""
from __future__ import annotations

import datetime as dt
import json

from sqlalchemy.orm import Session

from app.models.models import Device, DeviceInventory, StorageSample
from app.services.monitoring import raise_alert, resolve_alert

WARN_PCT, CRIT_PCT, FORECAST_DAYS = 85.0, 95.0, 14
SKIP_FS = {"squashfs", "tmpfs", "devtmpfs", "overlay", "iso9660", "udf", "cdfs", "proc", "sysfs", "nsfs", "fuse.snapfuse"}
SKIP_PREFIX = ("/snap/", "/run", "/sys", "/proc", "/dev", "/var/lib/docker/", "/boot/efi")
MIN_BYTES = 1 << 30  # ignore volumes under 1 GiB (EFI, recovery partitions)


def now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def aware(v):
    return v if v is None or v.tzinfo else v.replace(tzinfo=dt.timezone.utc)


def counted(disk: dict) -> bool:
    fs, mount = (disk.get("filesystem") or "").lower(), disk.get("mountpoint") or ""
    return disk.get("total_bytes", 0) >= MIN_BYTES and fs not in SKIP_FS and not mount.startswith(SKIP_PREFIX)


def unique_volumes(disks: list[dict]) -> list[dict]:
    """Bind mounts and btrfs subvolumes share capacity with their backing device."""
    volumes = {}
    for disk in sorted(disks, key=lambda d: (len(d.get("mountpoint", "")), d.get("mountpoint", ""))):
        if not counted(disk):
            continue
        source = str(disk.get("device") or "").split("[", 1)[0]
        key = (source, disk.get("filesystem")) if source else ("mount", disk.get("mountpoint"))
        volumes.setdefault(key, disk)
    return list(volumes.values())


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
    total, free = int(disk.get("total_bytes") or 0), int(disk.get("free_bytes") or 0)
    used = max(0, total - free)
    pct = round(used / total * 100, 1) if total else 0.0
    since = now() - dt.timedelta(days=14)
    samples = db.query(StorageSample).filter(StorageSample.device_id == device.id, StorageSample.mountpoint == disk["mountpoint"],
                                             StorageSample.at >= since).order_by(StorageSample.at).all()
    rate = growth(samples)
    days_left = round(free / rate, 1) if rate and rate > 0 else None
    status = "critical" if pct >= CRIT_PCT else "warning" if pct >= WARN_PCT or (days_left is not None and days_left < FORECAST_DAYS) else "ok"
    return {"device_id": device.id, "hostname": device.hostname, "mountpoint": disk["mountpoint"], "filesystem": disk.get("filesystem", ""),
            "total_bytes": total, "used_bytes": used, "free_bytes": free, "used_percent": pct,
            "growth_bytes_per_day": round(rate) if rate is not None else None, "days_to_full": days_left, "status": status}


def record(db: Session, device: Device, disks: list[dict], health: list[dict]) -> list[dict]:
    """Store a sample per volume (at most one per 50 minutes), then raise or clear storage alerts."""
    t = now()
    views = []
    for disk in unique_volumes(disks)[:64]:
        last = db.query(StorageSample).filter(StorageSample.device_id == device.id, StorageSample.mountpoint == disk["mountpoint"]).order_by(
            StorageSample.at.desc()).first()
        if last is None or t - aware(last.at) >= dt.timedelta(minutes=50):
            db.add(StorageSample(org_id=device.org_id, device_id=device.id, mountpoint=disk["mountpoint"][:1024],
                                 total_bytes=int(disk["total_bytes"]), used_bytes=max(0, int(disk["total_bytes"]) - int(disk["free_bytes"])), at=t))
            db.flush()
        v = volume_view(db, device, disk)
        views.append(v)
        key = f"storage:{device.id}:{disk['mountpoint']}"
        if v["used_percent"] >= WARN_PCT:
            raise_alert(db, device.org_id, device.id, "storage.full", "critical" if v["used_percent"] >= CRIT_PCT else "warning",
                        f"{device.hostname} {disk['mountpoint']} is {v['used_percent']}% full ({_gb(v['free_bytes'])} free)", key)
        else:
            resolve_alert(db, device.org_id, device.id, "storage.full", key)
        fkey = f"forecast:{device.id}:{disk['mountpoint']}"
        if v["days_to_full"] is not None and v["days_to_full"] < FORECAST_DAYS and v["used_percent"] < CRIT_PCT:
            raise_alert(db, device.org_id, device.id, "storage.forecast", "warning",
                        f"{device.hostname} {disk['mountpoint']} will be full in about {v['days_to_full']:g} days "
                        f"(growing {_gb(v['growth_bytes_per_day'])} a day)", fkey)
        else:
            resolve_alert(db, device.org_id, device.id, "storage.forecast", fkey)
    for d in health[:32]:
        key = f"diskhealth:{device.id}:{d.get('name', '')}"
        state = (d.get("health") or "unknown").lower()
        if state in ("unhealthy", "warning"):
            raise_alert(db, device.org_id, device.id, "storage.health", "critical" if state == "unhealthy" else "warning",
                        f"{device.hostname}: disk {d.get('model') or d.get('name')} reports {state}{': ' + d['detail'] if d.get('detail') else ''}. Back it up and plan a replacement.", key)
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
    for inv in db.query(DeviceInventory).filter(DeviceInventory.org_id == org_id).all():
        dev = devices.get(inv.device_id)
        if dev is None or dev.status == "retired":
            continue
        payload = json.loads(inv.payload or "{}")
        volumes += [volume_view(db, dev, d) for d in unique_volumes(payload.get("disks") or [])]
        disks += [{"device_id": dev.id, "hostname": dev.hostname, **d} for d in payload.get("disk_health") or []]
    order = {"critical": 0, "warning": 1, "ok": 2}
    volumes.sort(key=lambda v: (order[v["status"]], -(v["used_percent"])))
    return {"volumes": volumes, "disks": disks, "totals": {
        "total_bytes": sum(v["total_bytes"] for v in volumes), "used_bytes": sum(v["used_bytes"] for v in volumes),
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
