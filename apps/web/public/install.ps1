<#
  ProofOS agent installer for Windows (Windows 10/11, Server 2016 and later; PowerShell 5.1 or 7).

  One line, from any PowerShell window:
    & ([scriptblock]::Create((irm https://proofos.itechsmart.dev/install.ps1))) -EnrollKey <key>
    & ([scriptblock]::Create((irm https://proofos.itechsmart.dev/install.ps1))) -DeviceId <id> -Token <secret>

  What it does: asks for administrator rights if needed, checks it can reach ProofOS, sets up a private Python
  just for the agent in C:\ProgramData\ProofOS (a released Python already on the machine, or a silent download
  from python.org), installs the agent's packages there, downloads the signed agent, enrolls, starts the
  background task and confirms it is reporting. Nothing the user has installed can break it. Safe to run again.
  Log: C:\ProgramData\ProofOS\install.log
#>
param(
  [string]$Server = "https://proofos.itechsmart.dev",
  [string]$EnrollKey = "",
  [int]$DeviceId = 0,
  [string]$Token = "",
  [ValidateSet("", "workstation", "server", "laptop", "vm")][string]$DeviceType = "",
  [string]$ServerKey = "",
  [switch]$NoService,
  [switch]$CheckOnly
)
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"   # Invoke-WebRequest is many times faster without the progress bar
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
$Server = $Server.TrimEnd("/")
$Root = Join-Path $env:ProgramData "ProofOS"
$Log = Join-Path $Root "install.log"
$PythonVersion = "3.13.13"

function Say($m) { Write-Host "==> $m" -ForegroundColor Green; try { Add-Content -Path $Log -Value "$(Get-Date -Format o) $m" } catch {} }
function Stop-Install($m) {
  Write-Host "ProofOS install stopped: $m" -ForegroundColor Red
  try { Add-Content -Path $Log -Value "$(Get-Date -Format o) FAIL $m" } catch {}
  throw "ProofOS install stopped: $m"
}

# 0. Administrator rights: ask for them instead of failing halfway.
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin -and -not $CheckOnly) {
  Write-Host "Administrator rights are needed to install a background service. Asking Windows for them..." -ForegroundColor Yellow
  $self = Join-Path $env:TEMP "proofos-install.ps1"
  Invoke-WebRequest "$Server/install.ps1" -OutFile $self -UseBasicParsing
  $argList = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$self`"", "-Server", $Server)
  if ($EnrollKey) { $argList += @("-EnrollKey", $EnrollKey) }
  if ($DeviceId) { $argList += @("-DeviceId", $DeviceId, "-Token", $Token) }
  if ($DeviceType) { $argList += @("-DeviceType", $DeviceType) }
  if ($ServerKey) { $argList += @("-ServerKey", $ServerKey) }
  if ($NoService) { $argList += "-NoService" }
  try { Start-Process powershell.exe -Verb RunAs -ArgumentList $argList -Wait } catch { Stop-Install "Windows did not grant administrator rights. Right-click PowerShell, choose Run as administrator, and run the command again." }
  Write-Host "Finished in the administrator window. Details: $Log"
  return
}
if (-not $CheckOnly -and -not $EnrollKey -and -not ($DeviceId -and $Token) -and -not (Test-Path (Join-Path $Root "agent\config.json"))) {
  Stop-Install "give -EnrollKey <key> (Agents -> Deploy to many endpoints) or -DeviceId and -Token (the endpoint's install command)."
}
New-Item -ItemType Directory -Force -Path $Root | Out-Null
Say "ProofOS agent installer ($([Environment]::OSVersion.VersionString), $env:PROCESSOR_ARCHITECTURE)"

# 1. Can we reach ProofOS? Outbound HTTPS only; nothing needs to be opened inbound.
try { Invoke-WebRequest "$Server/health" -UseBasicParsing -TimeoutSec 20 | Out-Null }
catch { Stop-Install "cannot reach $Server over HTTPS (port 443): $($_.Exception.Message). Allow outbound HTTPS to $(([Uri]$Server).Host) in the firewall or proxy." }
Say "Server reachable"
if ($CheckOnly) {
  $found = @(Get-ChildItem -Path "C:\Python3*\python.exe", "$env:ProgramFiles\Python3*\python.exe" -ErrorAction SilentlyContinue | ForEach-Object { & $_.FullName -c "import sys; print(sys.version.split()[0], sys.version_info.releaselevel)" 2>$null })
  Say "Check only. Administrator: $isAdmin. Machine-wide Pythons: $($found -join '; ')"
  return
}

# 2. A released Python 3.10-3.14 that SYSTEM can use. Prefer our own; then a machine-wide install; else download one.
function Test-GoodPython($exe) {
  if (-not (Test-Path $exe)) { return $false }
  & $exe -c "import sys; v = sys.version_info; sys.exit(0 if (3, 10) <= v[:2] <= (3, 14) and v.releaselevel == 'final' else 1)" 2>$null
  return ($LASTEXITCODE -eq 0)
}
$PrivatePy = Join-Path $Root "python\python.exe"
$py = $null
if (Test-GoodPython $PrivatePy) { $py = $PrivatePy }
if (-not $py) {
  # Machine-wide installs only: a Python inside someone's user profile can vanish with that profile.
  foreach ($c in (Get-ChildItem -Path "C:\Python3*\python.exe", "$env:ProgramFiles\Python3*\python.exe" -ErrorAction SilentlyContinue | Sort-Object FullName -Descending)) {
    if (Test-GoodPython $c.FullName) { $py = $c.FullName; break }
  }
}
if (-not $py) {
  $arch = if ($env:PROCESSOR_ARCHITECTURE -eq "ARM64") { "arm64" } else { "amd64" }
  $installer = Join-Path $env:TEMP "python-$PythonVersion-$arch.exe"
  Say "Downloading Python $PythonVersion from python.org (about 28 MB)"
  try { Invoke-WebRequest "https://www.python.org/ftp/python/$PythonVersion/python-$PythonVersion-$arch.exe" -OutFile $installer -UseBasicParsing }
  catch { Stop-Install "could not download Python from python.org: $($_.Exception.Message). Allow outbound HTTPS to www.python.org, or install Python 3.13 for all users and run this again." }
  $sig = Get-AuthenticodeSignature $installer
  if ($sig.Status -ne "Valid" -or $sig.SignerCertificate.Subject -notmatch "Python Software Foundation") { Stop-Install "the Python installer's signature did not verify; not running it." }
  Say "Installing a private Python for the agent (silent)"
  $p = Start-Process $installer -Wait -PassThru -ArgumentList @("/quiet", "InstallAllUsers=1", "TargetDir=`"$(Join-Path $Root 'python')`"", "PrependPath=0",
    "Include_launcher=0", "Include_test=0", "Include_doc=0", "Include_tcltk=0", "Include_dev=0", "Shortcuts=0", "AssociateFiles=0")
  Remove-Item $installer -ErrorAction SilentlyContinue
  if ($p.ExitCode -ne 0 -or -not (Test-GoodPython $PrivatePy)) { Stop-Install "the Python installer finished with code $($p.ExitCode)." }
  $py = $PrivatePy
}
Say "Using Python $(& $py -c 'import sys; print(sys.version.split()[0])') at $py"

# 3. Private environment for the agent: the user's own packages and Python settings never reach it.
$env:PYTHONNOUSERSITE = "1"
$venv = Join-Path $Root "venv"
& $py -m venv --clear $venv 2>&1 | Add-Content -Path $Log
if ($LASTEXITCODE -ne 0) { Stop-Install "could not create the agent's Python environment (see $Log)." }
$vpy = Join-Path $venv "Scripts\python.exe"
& $vpy -m pip install --quiet --disable-pip-version-check --upgrade pip 2>&1 | Add-Content -Path $Log
& $vpy -m pip install --quiet --disable-pip-version-check httpx psutil websockets cryptography paramiko 2>&1 | Add-Content -Path $Log
if ($LASTEXITCODE -ne 0) { Stop-Install "could not install the agent's packages (see $Log). Check that pypi.org and files.pythonhosted.org are reachable." }
& $vpy -c "import httpx, psutil, websockets, cryptography.hazmat.bindings._rust" 2>&1 | Add-Content -Path $Log
if ($LASTEXITCODE -ne 0) { Stop-Install "the agent's packages do not load (see $Log). Installing the Microsoft Visual C++ Redistributable usually fixes this." }
Say "Agent environment ready"

# 4. The signed agent.
$pyz = Join-Path $Root "proofos-agent.pyz"
Invoke-WebRequest "$Server/v1/agent/download" -OutFile $pyz -UseBasicParsing
Say "Agent $(& $vpy $pyz version) downloaded"

# 5. Enroll (skipped when this machine is already enrolled and no new credentials were given).
if ($EnrollKey -or $Token) {
  $a = @($pyz, "enroll", "--api", $Server)
  if ($EnrollKey) { $a += @("--enroll-key", $EnrollKey) }
  if ($DeviceId) { $a += @("--device-id", $DeviceId, "--token", $Token) }
  if ($ServerKey) { $a += @("--server-key", $ServerKey) }
  $type = if ($DeviceType) { $DeviceType } elseif ((Get-CimInstance Win32_OperatingSystem).ProductType -ne 1) { "server" } else { "" }
  if ($type -and $EnrollKey) { $a += @("--device-type", $type) }
  & $vpy @a
  if ($LASTEXITCODE -ne 0) { Stop-Install "enrollment was refused (see the message above)." }
  Say "Enrolled"
}

# 6. Background task, then confirm it is running and reporting.
if ($NoService) { Say "Skipping the background task (-NoService)" }
else {
  & $vpy $pyz install-service
  if ($LASTEXITCODE -ne 0) { Stop-Install "could not install the background task (see the message above)." }
  Start-Sleep -Seconds 8
  $info = schtasks /Query /TN "ProofOS Agent" /V /FO LIST 2>$null | Select-String "Status:"
  Say "Background task: $($info -replace '\s+', ' ')"
}
& $vpy $pyz status
Say "Done. This endpoint appears in ProofOS within a minute. Log: $Log"
