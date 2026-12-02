"""Command vault: reviewed commands and walkthroughs for Windows, Linux and macOS.

Each command is fixed text reviewed by people, never written by the AI. `risk` decides how it may run through
ProofOS: "read" commands only look (they can run directly for admins and managers); "change" commands alter
the endpoint and always go through an approval.
"""
from __future__ import annotations

PS = "#proofos:shell=powershell\n"


def _c(cid, os_, cat, title, cmd, risk="read", note=""):
    return {"id": cid, "os": os_, "category": cat, "title": title, "command": cmd, "risk": risk, "note": note}


COMMANDS = [
    # ---------------- Windows
    _c("win.net.ipconfig", "windows", "Network", "IP configuration and DNS servers", "ipconfig /all"),
    _c("win.net.dns-flush", "windows", "Network", "Clear the DNS cache", "ipconfig /flushdns", "change", "Safe; fixes stale name lookups."),
    _c("win.net.test-port", "windows", "Network", "Test a TCP port to a host", PS + "Test-NetConnection -ComputerName <host> -Port <port>", note="Replace <host> and <port>."),
    _c("win.net.routes", "windows", "Network", "Routing table", "route print"),
    _c("win.net.listening", "windows", "Network", "Listening ports and their programs", PS + "Get-NetTCPConnection -State Listen | Sort-Object LocalPort | Select-Object LocalAddress,LocalPort,@{n='Process';e={(Get-Process -Id $_.OwningProcess).ProcessName}}"),
    _c("win.net.firewall-profiles", "windows", "Security", "Firewall on/off per profile", PS + "Get-NetFirewallProfile | Select-Object Name,Enabled,DefaultInboundAction"),
    _c("win.disk.usage", "windows", "Disk", "Free space on every drive", PS + "Get-PSDrive -PSProvider FileSystem | Select-Object Name,@{n='UsedGB';e={[math]::Round($_.Used/1GB,1)}},@{n='FreeGB';e={[math]::Round($_.Free/1GB,1)}}"),
    _c("win.disk.health", "windows", "Disk", "Physical disk health", PS + "Get-PhysicalDisk | Select-Object FriendlyName,MediaType,HealthStatus,OperationalStatus,Size"),
    _c("win.disk.chkdsk-scan", "windows", "Disk", "Check C: for file-system errors (online scan)", "chkdsk C: /scan", "change", "Runs online; no reboot."),
    _c("win.svc.stopped-auto", "windows", "Services", "Automatic services that are not running", PS + "Get-CimInstance Win32_Service -Filter \"StartMode='Auto' AND State<>'Running'\" | Select-Object Name,DisplayName,State"),
    _c("win.svc.restart", "windows", "Services", "Restart a service", PS + "Restart-Service -Name '<service>' -Force", "change", "Replace <service>."),
    _c("win.svc.spooler-reset", "windows", "Printing", "Clear stuck print jobs and restart the spooler", PS + "Stop-Service Spooler -Force; Remove-Item \"$env:windir\\System32\\spool\\PRINTERS\\*\" -Force -ErrorAction SilentlyContinue; Start-Service Spooler", "change"),
    _c("win.perf.top-cpu", "windows", "Performance", "Top 10 processes by CPU", PS + "Get-Process | Sort-Object CPU -Descending | Select-Object -First 10 Name,Id,CPU,@{n='MemMB';e={[math]::Round($_.WS/1MB)}}"),
    _c("win.perf.uptime", "windows", "Performance", "Last boot time", PS + "(Get-CimInstance Win32_OperatingSystem).LastBootUpTime"),
    _c("win.log.errors-24h", "windows", "Logs", "System errors in the last 24 hours", PS + "Get-WinEvent -FilterHashtable @{LogName='System'; Level=1,2; StartTime=(Get-Date).AddDays(-1)} -MaxEvents 50 | Select-Object TimeCreated,ProviderName,Id,Message"),
    _c("win.log.unexpected-shutdowns", "windows", "Logs", "Unexpected shutdowns and crashes", PS + "Get-WinEvent -FilterHashtable @{LogName='System'; Id=41,6008,1001} -MaxEvents 20 | Select-Object TimeCreated,Id,Message"),
    _c("win.upd.history", "windows", "Updates", "Installed updates (latest 20)", PS + "Get-HotFix | Sort-Object InstalledOn -Descending | Select-Object -First 20 HotFixID,Description,InstalledOn"),
    _c("win.upd.reset", "windows", "Updates", "Reset Windows Update components", PS + "Stop-Service wuauserv,bits -Force; Rename-Item \"$env:windir\\SoftwareDistribution\" SoftwareDistribution.old -ErrorAction SilentlyContinue; Start-Service bits,wuauserv", "change", "Fixes stuck updates; Windows rebuilds the folder."),
    _c("win.sys.sfc", "windows", "Repair", "Check and repair system files", "sfc /scannow", "change", "Takes 10-20 minutes."),
    _c("win.sys.dism", "windows", "Repair", "Repair the Windows image", "DISM /Online /Cleanup-Image /RestoreHealth", "change", "Run before sfc if sfc cannot repair."),
    _c("win.sec.defender", "windows", "Security", "Defender status and last scan", PS + "Get-MpComputerStatus | Select-Object AMServiceEnabled,RealTimeProtectionEnabled,AntivirusSignatureLastUpdated,QuickScanEndTime"),
    _c("win.sec.bitlocker", "windows", "Security", "BitLocker status", PS + "Get-BitLockerVolume | Select-Object MountPoint,VolumeStatus,ProtectionStatus,EncryptionPercentage"),
    _c("win.sec.local-admins", "windows", "Security", "Members of the local Administrators group", PS + "Get-LocalGroupMember -Group Administrators | Select-Object Name,ObjectClass,PrincipalSource"),
    _c("win.ad.locked-out", "windows", "Active Directory", "Locked-out user accounts", PS + "Search-ADAccount -LockedOut | Select-Object Name,SamAccountName,LastLogonDate", note="Needs the AD PowerShell module (domain controller or RSAT)."),
    _c("win.ad.unlock", "windows", "Active Directory", "Unlock a user account", PS + "Unlock-ADAccount -Identity '<user>'", "change", "Replace <user>."),
    _c("win.ad.dc-health", "windows", "Active Directory", "Domain controller health summary", "dcdiag /q"),
    _c("win.ad.replication", "windows", "Active Directory", "Replication status", "repadmin /replsummary"),
    _c("win.time.sync", "windows", "Time", "Time source and resync", "w32tm /query /status && w32tm /resync", "change"),
    _c("win.gpo.refresh", "windows", "Policy", "Refresh Group Policy", "gpupdate /force", "change"),
    # ---------------- Linux
    _c("lin.net.ip", "linux", "Network", "Addresses and routes", "ip -br addr; ip route"),
    _c("lin.net.dns", "linux", "Network", "DNS servers in use", "resolvectl status 2>/dev/null || cat /etc/resolv.conf"),
    _c("lin.net.listening", "linux", "Network", "Listening ports and programs", "ss -tulpn"),
    _c("lin.net.test-port", "linux", "Network", "Test a TCP port to a host", "timeout 5 bash -c '</dev/tcp/<host>/<port>' && echo open || echo closed", note="Replace <host> and <port>."),
    _c("lin.disk.usage", "linux", "Disk", "Free space per file system", "df -hT -x tmpfs -x devtmpfs"),
    _c("lin.disk.inodes", "linux", "Disk", "Inode use (full disk with free space)", "df -i -x tmpfs -x devtmpfs"),
    _c("lin.disk.big-files", "linux", "Disk", "Largest files under /var", "find /var -xdev -type f -size +200M -printf '%s %p\\n' 2>/dev/null | sort -rn | head -20"),
    _c("lin.disk.journal-vacuum", "linux", "Disk", "Trim the system journal to 14 days", "journalctl --vacuum-time=14d", "change"),
    _c("lin.disk.smart", "linux", "Disk", "Disk health (SMART)", "for d in /dev/sd? /dev/nvme?n1; do [ -e $d ] && smartctl -H $d; done", note="Needs smartmontools."),
    _c("lin.svc.failed", "linux", "Services", "Failed services", "systemctl --failed --no-pager"),
    _c("lin.svc.restart", "linux", "Services", "Restart a service", "systemctl restart <service> && systemctl status <service> --no-pager", "change", "Replace <service>."),
    _c("lin.svc.logs", "linux", "Logs", "A service's last 100 log lines", "journalctl -u <service> -n 100 --no-pager"),
    _c("lin.log.errors-24h", "linux", "Logs", "Errors in the last 24 hours", "journalctl -p err --since '24 hours ago' --no-pager | tail -100"),
    _c("lin.perf.top", "linux", "Performance", "Top processes by CPU and memory", "ps -eo pid,user,%cpu,%mem,comm --sort=-%cpu | head -15"),
    _c("lin.perf.memory", "linux", "Performance", "Memory and swap", "free -h; vmstat 1 3"),
    _c("lin.perf.oom", "linux", "Performance", "Processes killed for lack of memory", "journalctl -k --no-pager | grep -i 'out of memory' | tail -20"),
    _c("lin.upd.list", "linux", "Updates", "Pending updates", "(apt list --upgradable 2>/dev/null || dnf check-update 2>/dev/null || zypper list-updates 2>/dev/null) | head -50"),
    _c("lin.sec.ssh-failures", "linux", "Security", "Failed SSH logins (24 h)", "journalctl -u ssh -u sshd --since '24 hours ago' --no-pager | grep -i 'failed' | tail -50"),
    _c("lin.sec.sudoers", "linux", "Security", "Users with sudo rights", "getent group sudo wheel"),
    _c("lin.sec.firewall", "linux", "Security", "Firewall status", "ufw status verbose 2>/dev/null || firewall-cmd --list-all 2>/dev/null || nft list ruleset | head -60"),
    _c("lin.time.sync", "linux", "Time", "Time synchronisation", "timedatectl"),
    # ---------------- macOS
    _c("mac.net.info", "macos", "Network", "Interfaces and DNS", "ifconfig | grep -E 'flags|inet '; scutil --dns | grep nameserver | sort -u"),
    _c("mac.net.dns-flush", "macos", "Network", "Clear the DNS cache", "dscacheutil -flushcache; killall -HUP mDNSResponder", "change"),
    _c("mac.disk.usage", "macos", "Disk", "Free space", "df -h /System/Volumes/Data"),
    _c("mac.disk.verify", "macos", "Disk", "Verify the startup disk", "diskutil verifyVolume /"),
    _c("mac.perf.top", "macos", "Performance", "Top processes by CPU", "ps -Ao pid,%cpu,%mem,comm -r | head -15"),
    _c("mac.upd.list", "macos", "Updates", "Available software updates", "softwareupdate --list"),
    _c("mac.sec.status", "macos", "Security", "FileVault, firewall and Gatekeeper", "fdesetup status; /usr/libexec/ApplicationFirewall/socketfilterfw --getglobalstate; spctl --status"),
    _c("mac.log.errors", "macos", "Logs", "Errors in the last hour", "log show --last 1h --predicate 'messageType == error' --style compact | tail -100"),
]
BY_ID = {c["id"]: c for c in COMMANDS}

WALKTHROUGHS = [
    {"id": "outage", "title": "Something is down: first 15 minutes",
     "steps": ["Open Monitoring: which checks are red, since when, one endpoint or many?",
               "Many endpoints at one site: check the site's internet and the network devices page (switch, firewall).",
               "One server: Devices → the server → recent changes, patches and alerts. A change just before the outage is the first suspect.",
               "Ask Vybe: \"what changed on <server> in the last 24 hours?\"",
               "If a patch rollout caused it: Patches → the rollout → Roll back (it pauses automatically when health drops).",
               "Open a ticket (or let Vybe open one), note each step: everything you run is recorded as proof.",
               "When fixed, turn the ticket into a knowledge article so the next person is faster."]},
    {"id": "rollback", "title": "Roll back a bad update",
     "steps": ["Patches → the rollout → see which ring and endpoints received it.",
               "Choose Roll back: Windows uninstalls the KB, Linux packages go to the previous version.",
               "Rollback is staged like the rollout; watch the health checks recover.",
               "Pause the patch for the other rings so it is not installed again."]},
    {"id": "restore", "title": "Restore files from a backup",
     "steps": ["Backups → the endpoint's policy → Restore….",
               "Leave the path empty for everything, or give one folder (for example C:\\Users\\anna\\Documents).",
               "Files appear in C:\\ProofOS-Restores\\restore-<n> (or /var/lib/proofos-restores) on that endpoint; nothing is overwritten.",
               "Copy what the person needs back into place, then delete the restore folder."]},
    {"id": "backup-failed", "title": "A backup failed",
     "steps": ["Backups → Recent activity → read the error.",
               "\"wrong password\": the repository password changed; never re-create the repository, restore the old password.",
               "Network or storage errors: check the endpoint can reach the bucket (Command vault: test a TCP port to the endpoint URL on 443).",
               "\"Access denied\" on files: the agent should run as SYSTEM/root; reinstall the service with the installer.",
               "Press Back up now. If auto-fix is on, Nemotron retries once by itself."]},
    {"id": "disk-full", "title": "A disk is full",
     "steps": ["Storage → the volume → Investigate → Largest folders; drill into the biggest.",
               "Safe first: Clean up temporary files (Storage, or Nemotron auto-fix).",
               "Logs or databases growing: fix their retention rather than deleting files by hand.",
               "User data (Downloads, games, caches): agree with the user before removing anything."]},
    {"id": "new-endpoint", "title": "Bring a new endpoint under management",
     "steps": ["Devices → Install agent: copy the one-line command for the endpoint's OS.",
               "Run it as administrator/root. It installs, enrols, starts the service and checks it can reach ProofOS.",
               "Within a minute it appears online; inventory follows within the hour.",
               "Add it to a patch ring and a backup policy."]},
]


def search(q: str = "", os_name: str = "", limit: int = 100) -> list[dict]:
    words = [w for w in (q or "").lower().split() if w]
    osn = (os_name or "").lower()
    out = []
    for c in COMMANDS:
        if osn and c["os"] != osn:
            continue
        hay = f"{c['title']} {c['category']} {c['note']} {c['id']}".lower()
        if all(w in hay for w in words):
            out.append(c)
    return out[:limit]


def os_family(os_name: str | None) -> str:
    n = (os_name or "").lower()
    if n.startswith("win"):
        return "windows"
    if "mac" in n or "darwin" in n:
        return "macos"
    return "linux"
