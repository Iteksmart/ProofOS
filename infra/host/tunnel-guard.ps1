# Keeps the Cloudflare tunnel connected, not just running. On 24 Dec 2026 cloudflared stayed alive with no connections
# and every public address was down until someone noticed.
#
# Runs once a minute from the scheduled task "iTechSmart Tunnel Guard"; start-host-services.ps1 calls it too, so this is
# the only code that starts or stops the tunnel.
#
#   not running                       start it now
#   running, connected                nothing to do
#   running, not connected            restart after 3 failed checks spread over 2 minutes
#   Cloudflare can't be reached       leave it alone: a restart can't fix the internet line, and cloudflared reconnects
#
# "Connected" means its own /ready answer is 200, and the public address does not return 530 (Cloudflare's "no tunnel").
# Other errors, such as 502, mean the service behind the tunnel is at fault, so they never cause a restart.
param(
  [string]$Exe = 'C:\rebuild\cloudflared\cloudflared.exe',
  [string]$Config = "$env:USERPROFILE\.cloudflared\config.yml",
  [string]$LogDir = 'C:\rebuild\host-services\logs',
  [string]$PublicUrl = 'https://proofos.itechsmart.dev/health',
  [string[]]$Edge = @('region1.v2.argotunnel.com:7844', 'region2.v2.argotunnel.com:7844'),
  [int[]]$Ports = @(20241, 20242, 20243, 20244, 20245),
  [int]$FailChecks = 3,
  [int]$FailSeconds = 110,
  [int]$CooldownSeconds = 300,
  [int]$GraceSeconds = 45
)
$ErrorActionPreference = 'Stop'
New-Item -ItemType Directory -Force $LogDir | Out-Null
$log = Join-Path $LogDir 'tunnel-guard.log'
$stateFile = Join-Path $LogDir 'tunnel-guard.json'
$now = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()

function Write-GuardLog($text) {
  if ((Test-Path $log) -and (Get-Item $log).Length -gt 1MB) { Move-Item $log "$log.old" -Force }
  Add-Content $log ("{0} {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $text) -Encoding utf8
  Write-Output "[tunnel-guard] $text"
}

function Get-Tunnel {
  @(Get-CimInstance Win32_Process -Filter "Name='$(Split-Path $Exe -Leaf)'" |
    Where-Object { $_.CommandLine -and $_.CommandLine.Contains($Config) })
}

function Get-HttpCode($url, $seconds) {
  $code = & "$env:SystemRoot\System32\curl.exe" -s -o NUL -m $seconds -w '%{http_code}' $url
  if ($code) { [int]$code } else { 0 }
}

function Test-Ready($tunnel) {
  # cloudflared takes the first free port from 20241 up; ask Windows which one, and try the usual ones if it won't say.
  $own = @()
  foreach ($p in $tunnel) {
    $own += @(Get-NetTCPConnection -OwningProcess $p.ProcessId -State Listen -ErrorAction SilentlyContinue | ForEach-Object LocalPort)
  }
  if (-not $own) { $own = $Ports }
  foreach ($port in $own) { if ((Get-HttpCode "http://127.0.0.1:$port/ready" 5) -eq 200) { return $true } }
  return $false
}

function Test-Edge {
  foreach ($e in $Edge) {
    $name, $port = $e -split ':'
    $c = New-Object Net.Sockets.TcpClient
    try { if ($c.ConnectAsync($name, [int]$port).Wait(4000) -and $c.Connected) { return $true } } catch { } finally { $c.Dispose() }
  }
  return $false
}

function Start-Tunnel {
  $arguments = @('tunnel', '--config', "`"$Config`"", '--log-directory', "`"$LogDir`"", 'run')
  Start-Process -FilePath $Exe -ArgumentList $arguments -WindowStyle Hidden
  foreach ($i in 1..12) {
    Start-Sleep -Seconds 2
    $t = Get-Tunnel
    if ($t -and (Test-Ready $t)) { Write-GuardLog "connected (pid $($t[0].ProcessId))"; return }
  }
  Write-GuardLog 'started, but not connected yet'
}

function Save-State($fails, $since, $restarted) {
  @{ fails = $fails; since = $since; checked = $now; restarted = $restarted } | ConvertTo-Json -Compress | Set-Content $stateFile -Encoding ascii
}

# Two guards at once could start two tunnels.
$sha = [Security.Cryptography.SHA1]::Create()
$id = [BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($Config.ToLower()))).Replace('-', '').Substring(0, 12)
$mutex = New-Object Threading.Mutex($false, "Local\itechsmart-tunnel-guard-$id")
$held = $false
try { $held = $mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $held = $true }
if (-not $held) { Write-Output '[tunnel-guard] another check is running'; exit 0 }

try {
  $s = $null
  if (Test-Path $stateFile) { try { $s = Get-Content $stateFile -Raw | ConvertFrom-Json } catch { } }
  # Old failures say nothing about now, for example after the PC was asleep.
  if (-not $s) { $s = [pscustomobject]@{ fails = 0; since = 0; checked = 0; restarted = 0 } }
  elseif ($now - $s.checked -gt 900) { $s.fails = 0; $s.since = 0 }

  $tunnel = Get-Tunnel
  if (-not $tunnel) {
    Write-GuardLog 'tunnel is not running, starting it'
    Save-State 0 0 $now
    Start-Tunnel
    exit 0
  }

  $age = ((Get-Date) - ($tunnel | Sort-Object CreationDate | Select-Object -First 1).CreationDate).TotalSeconds
  if ($age -lt $GraceSeconds) { Write-Output '[tunnel-guard] just started, giving it time'; exit 0 }

  $why = $null
  if (-not (Test-Ready $tunnel)) { $why = 'cloudflared reports no connection to Cloudflare' }
  elseif ((Get-HttpCode $PublicUrl 10) -eq 530) { $why = 'the public address returns 530' }

  if (-not $why) {
    if ($s.fails -gt 0) { Write-GuardLog "connected again after $($s.fails) failed checks" }
    Save-State 0 0 $s.restarted
    Write-Output '[tunnel-guard] connected'
    exit 0
  }

  $fails = $s.fails + 1
  $since = if ($s.fails -gt 0) { $s.since } else { $now }
  Save-State $fails $since $s.restarted
  $down = $now - $since
  if ($fails -lt $FailChecks -or $down -lt $FailSeconds) { Write-GuardLog "failed check $fails`: $why"; exit 0 }
  if (-not (Test-Edge)) { Write-GuardLog "failed check $fails`: Cloudflare can't be reached from this PC, not restarting"; exit 0 }
  if ($now - $s.restarted -lt $CooldownSeconds) { Write-GuardLog "failed check $fails`: restarted less than $CooldownSeconds s ago, waiting"; exit 0 }

  Write-GuardLog "restarting after $fails failed checks: $why"
  Save-State 0 0 $now
  foreach ($p in $tunnel) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }
  Start-Sleep -Seconds 2
  Start-Tunnel
}
catch { Write-GuardLog "check failed: $($_.Exception.Message)"; exit 1 }
finally { $mutex.ReleaseMutex(); $mutex.Dispose() }
