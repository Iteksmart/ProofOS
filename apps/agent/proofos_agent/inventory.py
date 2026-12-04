"""Hardware, OS and software inventory collected on the endpoint."""
from __future__ import annotations

import datetime as dt
import json
import os
import platform
import shutil
import socket
import subprocess
import sys

def software_inventory() -> list[dict]:
    """Use native package databases; never invoke Win32_Product (it repairs MSI)."""
    packages = {}
    if platform.system() == "Windows":
        import winreg
        path = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
                try:
                    with winreg.OpenKey(hive, path, 0, winreg.KEY_READ | view) as root:
                        for index in range(winreg.QueryInfoKey(root)[0]):
                            try:
                                with winreg.OpenKey(root, winreg.EnumKey(root, index)) as item:
                                    def value(name):
                                        try:
                                            return str(winreg.QueryValueEx(item, name)[0])
                                        except OSError:
                                            return ""
                                    name, version = value("DisplayName"), value("DisplayVersion")
                                    if name:
                                        packages[(name, version)] = {"name": name[:500], "version": version[:255], "publisher": value("Publisher")[:500]}
                            except OSError:
                                continue
                except OSError:
                    continue
    else:
        if shutil.which("dpkg-query"):
            cmd = ["dpkg-query", "-W", "-f=${Package}\t${Version}\t${Maintainer}\t\t${source:Package}\t${source:Version}\n"]
        elif shutil.which("rpm"):
            cmd = ["rpm", "-qa", "--qf", "%{NAME}\t%{VERSION}-%{RELEASE}\t%{VENDOR}\t%{PACKAGER}\n"]
        elif platform.system() == "Darwin":
            cmd = ["system_profiler", "SPApplicationsDataType", "-json"]
        else:
            raise RuntimeError("No supported native software inventory provider")
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=30, check=True)
        if platform.system() == "Darwin":
            for app in json.loads(result.stdout).get("SPApplicationsDataType", []):
                name, version = app.get("_name", ""), app.get("version", "")
                if name:
                    packages[(name, version)] = {"name": name[:500], "version": version[:255], "publisher": ""}
        else:
            for line in result.stdout.splitlines():
                name, version, vendor, packager, source, source_version = (line.split("\t", 5) + [""] * 6)[:6]
                if not name:
                    continue
                publisher = vendor if vendor and vendor != "(none)" else packager
                # A Debian maintainer or RPM packager may include a contact address.
                publisher = publisher.split("<", 1)[0].strip() if publisher != "(none)" else ""
                packages[(name, version)] = {"name": name[:500], "version": version[:255], "publisher": publisher[:500],
                    "source": source[:255], "source_version": source_version[:255]}
    return sorted(packages.values(), key=lambda p: p["name"].lower())


def os_release() -> dict:
    """Distribution id and version from /etc/os-release, used to match OSV advisories."""
    try:
        with open("/etc/os-release", encoding="utf-8") as handle:
            pairs = dict(line.rstrip("\n").split("=", 1) for line in handle if "=" in line)
    except OSError:
        return {}
    return {key.lower(): pairs[key].strip('"')[:100] for key in ("ID", "VERSION_ID") if key in pairs}


_WIN_POSTURE = r"""
$o = [ordered]@{}
try { $v = (New-Object -ComObject Shell.Application).NameSpace($env:SystemDrive).Self.ExtendedProperty('System.Volume.BitLockerProtection')
      $o.disk_encryption = if ($v -in 1,3,5) { 'on' } elseif ($v -eq 2) { 'off' } else { 'unknown' } } catch { $o.disk_encryption = 'unknown' }
try { $p = Get-NetFirewallProfile -ErrorAction Stop; $o.firewall = if (@($p | Where-Object { -not $_.Enabled }).Count -eq 0) { 'on' } else { 'off' } } catch { $o.firewall = 'unknown' }
try { $m = Get-MpComputerStatus -ErrorAction Stop; $o.antivirus = if ($m.RealTimeProtectionEnabled) { 'on' } else { 'off' }; $o.antivirus_signature_age_days = [int]$m.AntivirusSignatureAge } catch { $o.antivirus = 'unknown' }
# Third-party antivirus registered with Windows Security Center (Defender is passive when one is active).
try { $av = Get-CimInstance -Namespace root/SecurityCenter2 -ClassName AntiVirusProduct -ErrorAction Stop
      # productState middle byte: 0x10/0x20 = real-time scanning on, 0x00/0x01 = off or snoozed.
      $active = @($av | Where-Object { $_.displayName -ne 'Windows Defender' -and ((([int]$_.productState -shr 8) -band 0xF0) -ne 0) })
      if ($active.Count -eq 0 -and $m -and "$($m.AMRunningMode)" -match 'Passive') { $active = @($av | Where-Object { $_.displayName -ne 'Windows Defender' }) }
      if ($active.Count -gt 0) { $o.antivirus = 'on'; $o.antivirus_products = ($active.displayName -join ', ') } } catch { }
$o | ConvertTo-Json -Compress
"""


def _run(cmd: list[str], timeout: int = 20) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _linux_volume_uuids() -> dict[tuple[str, str], str]:
    """Read filesystem UUIDs once per inventory, including device-mapper aliases."""
    raw = _run(["lsblk", "--json", "--list", "--paths", "--output", "PATH,FSTYPE,UUID"], timeout=5)
    try:
        devices = json.loads(raw).get("blockdevices", [])
    except (ValueError, AttributeError):
        return {}
    if not isinstance(devices, list):
        return {}
    return {
        (os.path.realpath(device["path"]), device["fstype"].lower()): device["uuid"][:255]
        for device in devices
        if isinstance(device, dict) and all(isinstance(device.get(field), str) and device[field]
                                            for field in ("path", "fstype", "uuid"))
    }


def posture() -> dict:
    """Security posture facts: disk encryption, firewall, antivirus / platform protection. 'unknown' when not determinable."""
    system = platform.system()
    if system == "Windows":
        try:
            return json.loads(_run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _WIN_POSTURE], 60) or "{}")
        except ValueError:
            return {"disk_encryption": "unknown", "firewall": "unknown", "antivirus": "unknown"}
    if system == "Darwin":
        fv = _run(["fdesetup", "status"])
        fw = _run(["/usr/libexec/ApplicationFirewall/socketfilterfw", "--getglobalstate"])
        gk = _run(["spctl", "--status"])
        return {"disk_encryption": "on" if "FileVault is On" in fv else "off" if "FileVault is Off" in fv else "unknown",
                "firewall": "on" if "enabled" in fw.lower() else "off" if "disabled" in fw.lower() else "unknown",
                "antivirus": "on" if "assessments enabled" in gk else "off" if "disabled" in gk else "unknown"}
    types = _run(["lsblk", "-rno", "TYPE"])
    ufw = _run(["ufw", "status"])
    firewalld = _run(["firewall-cmd", "--state"])
    nft = _run(["nft", "list", "ruleset"])
    firewall = "on" if ("Status: active" in ufw or firewalld.strip() == "running" or "chain" in nft) else         "off" if (ufw or firewalld or nft) else "unknown"
    return {"disk_encryption": "on" if "crypt" in types.split() else "off" if types else "unknown",
            "firewall": firewall, "antivirus": "not_applicable"}


def detailed_inventory() -> dict:
    import psutil
    system = platform.system()
    volume_uuids = _linux_volume_uuids() if system == "Linux" else {}
    data = {"hostname": socket.gethostname(), "os": platform.platform(), "hardware": {
        "processor": platform.processor(), "architecture": platform.machine(),
        "physical_cores": psutil.cpu_count(logical=False), "logical_cores": psutil.cpu_count(),
        "memory_bytes": psutil.virtual_memory().total,
        "boot_time": dt.datetime.fromtimestamp(psutil.boot_time(), dt.timezone.utc).isoformat()},
        "disks": [], "networks": [], "software": [], "errors": [], "software_status": "unavailable", "os_release": os_release(),
        "posture": posture()}
    if system == "Linux":
        from pathlib import Path
        for field, filename in (("manufacturer", "sys_vendor"), ("model", "product_name")):
            try:
                data["hardware"][field] = Path(f"/sys/class/dmi/id/{filename}").read_text().strip()[:255]
            except OSError:
                pass
    elif system == "Windows":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\BIOS") as key:
                for field, name in (("manufacturer", "SystemManufacturer"), ("model", "SystemProductName")):
                    data["hardware"][field] = str(winreg.QueryValueEx(key, name)[0])[:255]
        except OSError:
            data["errors"].append("System manufacturer/model unavailable")
    for disk in psutil.disk_partitions()[:256]:
        try:
            usage = psutil.disk_usage(disk.mountpoint)
            fs_uuid = None
            if volume_uuids and disk.device.startswith("/dev/"):
                filesystem = disk.fstype.lower()
                # btrfs may report /dev/dm-0[/subvolume] as the mount source.
                source = disk.device.partition("[/")[0] if filesystem == "btrfs" else disk.device
                fs_uuid = volume_uuids.get((os.path.realpath(source), filesystem))
            data["disks"].append({"device": disk.device[:255], "mountpoint": disk.mountpoint[:1024],
                "filesystem": disk.fstype[:100], "fs_uuid": fs_uuid, "total_bytes": usage.total, "free_bytes": usage.free})
        except OSError:
            continue
    for name, addresses in psutil.net_if_addrs().items():
        for address in addresses:
            data["networks"].append({"name": name[:255], "address": address.address[:255], "family": str(address.family)[:40]})
    data["networks"] = data["networks"][:1024]
    try:
        data["disk_health"] = disk_health()
    except Exception as exc:  # noqa: BLE001 - health is optional
        data["disk_health"] = []
        data["errors"].append(f"Disk health unavailable: {type(exc).__name__}")
    try:
        software = software_inventory()
        data["software"] = software[:5000]
        data["software_status"] = "partial" if len(software) > 5000 else "complete"
    except Exception as exc:
        data["errors"].append(f"Software collection unavailable: {type(exc).__name__}")
    return data


def inventory() -> dict:
    try:
        import psutil

        cpu = float(psutil.cpu_percent(interval=0.1))
        mem = float(psutil.virtual_memory().percent)
        try:
            disk = float(psutil.disk_usage("C:/" if platform.system() == "Windows" else "/").percent)
        except OSError:
            disk = 0.0
    except Exception:
        cpu = mem = disk = 0.0
    try:
        ip = socket.gethostbyname(socket.gethostname())
    except OSError:
        ip = ""
    return {
        "hostname": socket.gethostname(),
        "os": platform.system() + " " + platform.release(),
        "ip": ip,
        "status": "online",
        "cpu": cpu,
        "disk": disk,
        "mem": mem,
    }


def reboot_required() -> bool | None:
    """True when the OS reports a pending reboot; None when it cannot be determined."""
    try:
        if sys.platform.startswith("win"):
            import winreg

            for key in (r"SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending",
                        r"SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired"):
                try:
                    winreg.CloseKey(winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key))
                    return True
                except OSError:
                    continue
            return False
        if sys.platform.startswith("linux"):
            return os.path.exists("/var/run/reboot-required")
    except Exception:  # noqa: BLE001 - never let detection break the heartbeat
        return None
    return None


def disk_health() -> list[dict]:
    """Physical disks and the health the operating system or the drive itself reports. Never guesses."""
    if platform.system() == "Windows":
        cmd = ("Get-PhysicalDisk | Select-Object FriendlyName, MediaType, Size, HealthStatus, "
               "@{n='Op';e={($_.OperationalStatus -join ', ')}} | ConvertTo-Json -Compress")
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd], capture_output=True, text=True, timeout=60)
        rows = json.loads(out.stdout or "[]") if out.returncode == 0 and out.stdout.strip() else []
        rows = [rows] if isinstance(rows, dict) else rows
        result = []
        for r in rows[:32]:
            h = str(r.get("HealthStatus") or "Unknown").lower()
            result.append({"name": str(r.get("FriendlyName") or "")[:255], "model": str(r.get("FriendlyName") or "")[:255],
                           "media": str(r.get("MediaType") or "")[:40], "size_bytes": int(r.get("Size") or 0) or None,
                           "health": h if h in ("healthy", "warning", "unhealthy") else "unknown", "detail": str(r.get("Op") or "")[:300]})
        return result
    smart = shutil.which("smartctl")
    if not smart:
        return []
    scan = subprocess.run([smart, "--scan-open", "-j"], capture_output=True, text=True, timeout=60)
    devices = (json.loads(scan.stdout or "{}").get("devices") or [])[:32]
    result = []
    for d in devices:
        info = subprocess.run([smart, "-H", "-i", "-j", d["name"]], capture_output=True, text=True, timeout=60)
        try:
            j = json.loads(info.stdout or "{}")
        except ValueError:
            continue
        passed = (j.get("smart_status") or {}).get("passed")
        result.append({"name": d["name"][:255], "model": str(j.get("model_name") or j.get("model_family") or "")[:255],
                       "media": "SSD" if j.get("rotation_rate") == 0 else "HDD" if j.get("rotation_rate") else "",
                       "size_bytes": (j.get("user_capacity") or {}).get("bytes"),
                       "health": "healthy" if passed is True else "unhealthy" if passed is False else "unknown",
                       "detail": "SMART overall-health self-assessment " + ("passed" if passed else "FAILED" if passed is False else "not available")})
    return result
