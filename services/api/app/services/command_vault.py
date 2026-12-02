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
    # ---------------- Network (all OSs)
    _c("win.net.trace", "windows", "Network", "Trace the route to a host", "tracert -d -w 1000 <host>", note="Replace <host>."),
    _c("win.net.dns-lookup", "windows", "Network", "Look up a name (DNS)", PS + "Resolve-DnsName -Name '<name>' | Select-Object Name,Type,IPAddress,NameHost", note="Replace <name>."),
    _c("win.net.arp", "windows", "Network", "Neighbour (ARP) table", "arp -a"),
    _c("win.net.adapters", "windows", "Network", "Adapters, link speed and status", PS + "Get-NetAdapter | Select-Object Name,InterfaceDescription,Status,LinkSpeed,MacAddress"),
    _c("win.net.adapter-errors", "windows", "Network", "Adapter errors and discards", PS + "Get-NetAdapterStatistics | Select-Object Name,ReceivedPacketErrors,OutboundPacketErrors,ReceivedDiscardedPackets,OutboundDiscardedPackets"),
    _c("win.net.wifi", "windows", "Network", "Wi-Fi signal, channel and band", "netsh wlan show interfaces"),
    _c("win.net.connections", "windows", "Network", "Established connections by remote address", PS + "Get-NetTCPConnection -State Established | Group-Object RemoteAddress | Sort-Object Count -Descending | Select-Object -First 15 Count,Name"),
    _c("win.net.proxy", "windows", "Network", "System proxy settings", "netsh winhttp show proxy"),
    _c("win.net.dhcp-renew", "windows", "Network", "Renew the DHCP lease", "ipconfig /renew", "change", "The endpoint may drop off the network for a few seconds."),
    _c("lin.net.trace", "linux", "Network", "Trace the route to a host", "tracepath -n <host> 2>/dev/null || traceroute -n <host>", note="Replace <host>."),
    _c("lin.net.dns-lookup", "linux", "Network", "Look up a name (DNS)", "dig +short <name> 2>/dev/null || getent hosts <name>", note="Replace <name>."),
    _c("lin.net.arp", "linux", "Network", "Neighbour (ARP) table", "ip neigh"),
    _c("lin.net.link", "linux", "Network", "Link speed, duplex and errors", "for i in $(ls /sys/class/net | grep -v lo); do echo \"== $i\"; ethtool $i 2>/dev/null | grep -E 'Speed|Duplex|Link detected'; ip -s link show $i | tail -4; done"),
    _c("lin.net.connections", "linux", "Network", "Established connections by remote address", "ss -tn state established | awk 'NR>1{split($4,a,\":\"); print a[1]}' | sort | uniq -c | sort -rn | head -15"),
    _c("lin.net.mtu", "linux", "Network", "Path MTU to a host", "tracepath -n <host> | tail -3", note="Replace <host>."),
    _c("mac.net.trace", "macos", "Network", "Trace the route to a host", "traceroute -n <host>", note="Replace <host>."),
    _c("mac.net.wifi", "macos", "Network", "Wi-Fi details", "system_profiler SPAirPortDataType | sed -n '1,60p'"),
    # ---------------- Certificates
    _c("win.cert.expiring", "windows", "Certificates", "Machine certificates expiring within 30 days", PS + "Get-ChildItem Cert:\\LocalMachine\\My | Where-Object { $_.NotAfter -lt (Get-Date).AddDays(30) } | Select-Object Subject,NotAfter,Thumbprint"),
    _c("lin.cert.remote", "linux", "Certificates", "A website's certificate dates", "echo | openssl s_client -servername <host> -connect <host>:443 2>/dev/null | openssl x509 -noout -subject -issuer -dates", note="Replace <host>."),
    _c("lin.cert.local", "linux", "Certificates", "Certificates on disk expiring within 30 days", "for f in /etc/ssl/certs/*.pem /etc/letsencrypt/live/*/cert.pem; do [ -f \"$f\" ] && openssl x509 -checkend 2592000 -noout -in \"$f\" >/dev/null || echo \"expiring or expired: $f\"; done 2>/dev/null | head -30"),
    # ---------------- Servers and roles
    _c("win.sys.pending-reboot", "windows", "Updates", "Is a reboot pending?", PS + "$p=@(); if (Test-Path 'HKLM:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Component Based Servicing\\RebootPending') {$p+='Component Servicing'}; if (Test-Path 'HKLM:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\WindowsUpdate\\Auto Update\\RebootRequired') {$p+='Windows Update'}; if ((Get-ItemProperty 'HKLM:\\SYSTEM\\CurrentControlSet\\Control\\Session Manager' -Name PendingFileRenameOperations -ErrorAction SilentlyContinue)) {$p+='File renames'}; if ($p) {'Reboot pending: ' + ($p -join ', ')} else {'No reboot pending'}"),
    _c("win.task.failed", "windows", "Services", "Scheduled tasks that failed last time", PS + "Get-ScheduledTask | Where-Object State -ne 'Disabled' | Get-ScheduledTaskInfo | Where-Object { $_.LastTaskResult -notin 0,267009,267011 } | Select-Object TaskName,LastRunTime,LastTaskResult -First 25"),
    _c("win.iis.pools", "windows", "Web servers", "IIS application pools and state", PS + "Import-Module WebAdministration; Get-ChildItem IIS:\\AppPools | Select-Object Name,State,ManagedRuntimeVersion", note="On IIS servers."),
    _c("win.iis.recycle", "windows", "Web servers", "Recycle an IIS application pool", PS + "Import-Module WebAdministration; Restart-WebAppPool -Name '<pool>'", "change", "Replace <pool>. Users of that site may see one slow request."),
    _c("win.hv.vms", "windows", "Virtualisation", "Hyper-V virtual machines", PS + "Get-VM | Select-Object Name,State,CPUUsage,@{n='MemGB';e={[math]::Round($_.MemoryAssigned/1GB,1)}},Uptime,Status", note="On Hyper-V hosts."),
    _c("win.sql.services", "windows", "Databases", "SQL Server services", PS + "Get-Service | Where-Object { $_.Name -like 'MSSQL*' -or $_.Name -like 'SQLAgent*' } | Select-Object Name,Status,StartType"),
    _c("lin.sys.reboot-required", "linux", "Updates", "Is a reboot pending?", "[ -f /var/run/reboot-required ] && cat /var/run/reboot-required* || (needs-restarting -r 2>/dev/null || echo 'No reboot pending')"),
    _c("lin.sys.timers", "linux", "Services", "Scheduled jobs (systemd timers and cron)", "systemctl list-timers --all --no-pager | head -30; ls /etc/cron.d 2>/dev/null; crontab -l 2>/dev/null"),
    _c("lin.web.nginx-test", "linux", "Web servers", "Check the nginx configuration", "nginx -t"),
    _c("lin.web.nginx-reload", "linux", "Web servers", "Reload nginx (no downtime)", "nginx -t && systemctl reload nginx", "change", "Only reloads if the configuration test passes."),
    # ---------------- Containers and DevOps
    _c("lin.docker.ps", "linux", "Containers", "Containers and their state", "docker ps -a --format 'table {{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Ports}}'"),
    _c("lin.docker.stats", "linux", "Containers", "Container CPU and memory", "docker stats --no-stream --format 'table {{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}\t{{.NetIO}}'"),
    _c("lin.docker.logs", "linux", "Containers", "A container's last 100 log lines", "docker logs --tail 100 <container> 2>&1", note="Replace <container>."),
    _c("lin.docker.df", "linux", "Containers", "Docker disk use", "docker system df"),
    _c("lin.docker.restart", "linux", "Containers", "Restart a container", "docker restart <container>", "change", "Replace <container>."),
    _c("lin.docker.prune", "linux", "Containers", "Remove stopped containers and dangling images", "docker container prune -f && docker image prune -f", "change", "Does not touch volumes or images in use."),
    _c("lin.k8s.unhealthy", "linux", "Kubernetes", "Pods that are not running or ready", "kubectl get pods -A --no-headers | awk '$4!=\"Running\" && $4!=\"Completed\" || $3 !~ /^([0-9]+)\\/\\1$/'", note="Needs kubectl access on the endpoint."),
    _c("lin.k8s.events", "linux", "Kubernetes", "Recent warning events", "kubectl get events -A --field-selector type=Warning --sort-by=.lastTimestamp | tail -30"),
    _c("lin.k8s.nodes", "linux", "Kubernetes", "Node status and pressure", "kubectl get nodes -o wide; kubectl top nodes 2>/dev/null"),
    _c("lin.dev.git", "linux", "Code", "Git state of a deployed checkout", "cd <path> && git status -sb && git log --oneline -5", note="Replace <path>."),
    _c("lin.dev.env", "linux", "Code", "Runtime versions", "for c in python3 node java go dotnet php ruby; do command -v $c >/dev/null && echo \"$c: $($c --version 2>&1 | head -1)\"; done"),
    _c("win.dev.env", "windows", "Code", "Runtime versions", PS + "foreach ($c in 'python','node','java','go','dotnet','git') { $p = Get-Command $c -ErrorAction SilentlyContinue; if ($p) { \"$c: $((& $c --version 2>&1 | Select-Object -First 1))\" } }"),
    # ---------------- Power (remote power on after an outage)
    _c("win.power.wol", "windows", "Power", "Wake a machine (Wake-on-LAN magic packet)",
       PS + "$mac = '<mac>' -replace '[:-]',''; $b = [byte[]](,0xFF * 6) + ((1..16) | % { [byte[]] -split ($mac -replace '..', '0x$& ') }); "
       "$u = New-Object Net.Sockets.UdpClient; $u.EnableBroadcast = $true; 1..3 | % { [void]$u.Send($b, $b.Length, '<broadcast>', 9) }; $u.Close(); 'Sent'",
       "change", "Replace <mac> (00:1a:2b:3c:4d:5e) and <broadcast> (e.g. 192.168.1.255). The target needs Wake-on-LAN on in BIOS and on the network card."),
    _c("win.power.redfish-status", "windows", "Power", "Server power state from its controller (Redfish: iDRAC, iLO…)",
       PS + "$c = Get-Credential; $s = (Invoke-RestMethod https://<bmc>/redfish/v1/Systems -Credential $c -SkipCertificateCheck).Members[0].'@odata.id'; "
       "Invoke-RestMethod https://<bmc>$s -Credential $c -SkipCertificateCheck | Select-Object PowerState, PowerRestorePolicy",
       note="PowerShell 7 (pwsh). Replace <bmc>. Asks for the controller login; never put passwords in scripts."),
    _c("win.power.redfish-on", "windows", "Power", "Power a server on through its controller (Redfish)",
       PS + "$c = Get-Credential; $s = (Invoke-RestMethod https://<bmc>/redfish/v1/Systems -Credential $c -SkipCertificateCheck).Members[0].'@odata.id'; "
       "Invoke-RestMethod -Method Post https://<bmc>$s/Actions/ComputerSystem.Reset -Credential $c -SkipCertificateCheck -ContentType application/json -Body '{\"ResetType\":\"On\"}'",
       "change", "PowerShell 7 (pwsh). Replace <bmc>. Other ResetType values: GracefulShutdown, ForceOff, GracefulRestart, PowerCycle."),
    _c("win.power.restore-after-outage", "windows", "Power", "Make a server turn itself on after a power cut (Redfish)",
       PS + "$c = Get-Credential; $s = (Invoke-RestMethod https://<bmc>/redfish/v1/Systems -Credential $c -SkipCertificateCheck).Members[0].'@odata.id'; "
       "Invoke-RestMethod -Method Patch https://<bmc>$s -Credential $c -SkipCertificateCheck -ContentType application/json -Body '{\"PowerRestorePolicy\":\"AlwaysOn\"}'",
       "change", "PowerShell 7 (pwsh). On older iDRACs set it in BIOS: System Security → AC Power Recovery → On."),
    _c("win.power.racadm-on", "windows", "Power", "Dell iDRAC: power on with racadm", "racadm -r <bmc> -u <user> -p <password> serveraction powerup",
       "change", "Needs Dell racadm installed. Status: serveraction powerstatus. Prefer the Redfish commands, which do not put the password on the command line."),
    _c("lin.power.wol", "linux", "Power", "Wake a machine (Wake-on-LAN)", "wakeonlan -i <broadcast> <mac> 2>/dev/null || etherwake -i <interface> <mac>",
       "change", "Replace <mac>, <broadcast> or <interface>. Install wakeonlan or etherwake (apt install wakeonlan)."),
    _c("lin.power.ipmi-status", "linux", "Power", "Server power state over IPMI (iDRAC, iLO, Supermicro)",
       "ipmitool -I lanplus -H <bmc> -U <user> -E chassis power status", note="Put the password in the IPMI_PASSWORD environment variable (-E) rather than on the command line."),
    _c("lin.power.ipmi-on", "linux", "Power", "Power a server on over IPMI", "ipmitool -I lanplus -H <bmc> -U <user> -E chassis power on",
       "change", "Others: chassis power soft (graceful off), off, cycle, reset."),
    _c("lin.power.ipmi-restore-policy", "linux", "Power", "Turn on automatically after a power cut (IPMI)", "ipmitool -I lanplus -H <bmc> -U <user> -E chassis policy always-on",
       "change", "Options: always-on, previous (last state), always-off."),
    _c("lin.power.redfish-on", "linux", "Power", "Power a server on through its controller (Redfish, curl)",
       "curl -sk -u <user> -H 'Content-Type: application/json' -X POST https://<bmc>/redfish/v1/Systems/<system>/Actions/ComputerSystem.Reset -d '{\"ResetType\":\"On\"}'",
       "change", "curl asks for the password. <system> is System.Embedded.1 on Dell, 1 on HPE iLO; list them at /redfish/v1/Systems."),
    _c("lin.power.wol-enable", "linux", "Power", "Turn on Wake-on-LAN for a network card", "ethtool -s <interface> wol g && ethtool <interface> | grep Wake-on",
       "change", "Lasts until reboot on some distributions; NetworkManager: nmcli connection modify <name> 802-3-ethernet.wake-on-lan magic."),
    _c("win.power.wol-enable", "windows", "Power", "Turn on Wake-on-LAN for the network cards", PS + "Get-NetAdapter -Physical | Where-Object Status -eq Up | ForEach-Object { "
       "Set-NetAdapterPowerManagement -Name $_.Name -WakeOnMagicPacket Enabled; Get-NetAdapterPowerManagement -Name $_.Name | Select-Object Name,WakeOnMagicPacket }",
       "change", "Also enable 'Wake on LAN' / 'Power On by PCI-E' in the BIOS. Turn off Fast Startup for wake from shutdown."),
    _c("mac.power.wol", "macos", "Power", "Wake a machine (Wake-on-LAN)", "python3 -c \"import socket;m=bytes.fromhex('<mac>'.replace(':',''));s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM);s.setsockopt(socket.SOL_SOCKET,socket.SO_BROADCAST,1);[s.sendto(b'\\xff'*6+m*16,('<broadcast>',9)) for _ in range(3)]\"",
       "change", "Replace <mac> and <broadcast>. Or: brew install wakeonlan; wakeonlan <mac>."),
    _c("mac.power.ipmi-on", "macos", "Power", "Power a server on over IPMI", "ipmitool -I lanplus -H <bmc> -U <user> -E chassis power on",
       "change", "brew install ipmitool. Password from the IPMI_PASSWORD environment variable."),
    _c("mac.power.restore-after-outage", "macos", "Power", "This Mac: start up after a power failure", "sudo pmset -a autorestart 1 && pmset -g | grep autorestart", "change"),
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



ROLES = {
    "sysadmin": {"label": "System administrator",
                 "starters": ["What needs my attention right now?", "Which endpoints need a reboot or are missing updates?",
                              "Which services are stopped that should be running?", "Write this week's IT report for management"],
                 "categories": ["Services", "Updates", "Disk", "Logs", "Security", "Active Directory", "Printing", "Repair", "Power"]},
    "sysengineer": {"label": "Systems engineer",
                    "starters": ["Plan a safe rollout of this month's updates with a rollback plan", "Where are we short of capacity: disk, CPU, memory?",
                                 "Review backups: what is not protected, what failed?", "Audit admin access and security posture"],
                    "categories": ["Performance", "Virtualisation", "Databases", "Web servers", "Certificates", "Updates", "Power"]},
    "netadmin": {"label": "Network administrator",
                 "starters": ["Which network devices or ports are down?", "Users at one site cannot reach the internet: what do I check?",
                              "Show me DNS and DHCP checks for a Windows client", "Is any switch port flapping or showing errors?"],
                 "categories": ["Network", "Time", "Certificates", "Power"]},
    "neteng": {"label": "Network engineer",
               "starters": ["Plan a firewall change with a rollback and a test plan", "Help me design VLANs and subnets for a new site of 120 users",
                            "Trace a slow path between two sites: which commands and where?", "Which devices expose RDP, SMB or VNC?"],
               "categories": ["Network", "Security", "Certificates"]},
    "devops": {"label": "DevOps",
               "starters": ["Which containers are unhealthy or restarting?", "Check certificates expiring in the next 30 days",
                            "Write a zero-downtime deploy runbook with rollback for a Docker service", "Why might a Kubernetes pod be in CrashLoopBackOff?"],
               "categories": ["Containers", "Kubernetes", "Web servers", "Certificates", "Logs", "Code"]},
    "coder": {"label": "Developer",
              "starters": ["Explain this error and how to fix it: (paste it)", "Convert my PowerShell script to bash",
                           "Write a script that checks an API endpoint and alerts if it is slow", "What runtime versions are on our servers?"],
              "categories": ["Code", "Containers", "Logs", "Certificates"]},
}


def search(q: str = "", os_name: str = "", limit: int = 100, role: str = "") -> list[dict]:
    words = [w for w in (q or "").lower().split() if w]
    osn = (os_name or "").lower()
    out = []
    for c in COMMANDS:
        if osn and c["os"] != osn:
            continue
        if role in ROLES and c["category"] not in ROLES[role]["categories"]:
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
