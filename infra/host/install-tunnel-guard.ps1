# Installs tunnel-guard.ps1 on this PC: copies it, points the host supervisor at it, and runs it every minute.
# Safe to run again. To undo: Unregister-ScheduledTask 'iTechSmart Tunnel Guard', then restore the .before-tunnel-guard file.
param(
  [string]$Dir = 'C:\rebuild\host-services',
  [switch]$FilesOnly
)
$ErrorActionPreference = 'Stop'
$guard = Join-Path $Dir 'tunnel-guard.ps1'
$supervisor = Join-Path $Dir 'start-host-services.ps1'
Copy-Item (Join-Path $PSScriptRoot 'tunnel-guard.ps1') $guard -Force

# Keep every other byte of the supervisor as it is, whatever its encoding.
$latin = [Text.Encoding]::GetEncoding(28591)
$text = $latin.GetString([IO.File]::ReadAllBytes($supervisor))
if ($text.Contains('tunnel-guard.ps1')) { 'supervisor already uses the guard' }
else {
  $pattern = '(?s)\$cfRunning = Get-Process cloudflared.*?\[cloudflared\] already running"\r?\n\}'
  if ([regex]::Matches($text, $pattern).Count -ne 1) { throw 'the tunnel section of the supervisor is not as expected; nothing changed there' }
  $new = "# The guard is the only code that starts or restarts the tunnel; it also runs every minute on its own.`r`n" +
         "try { & '$guard' } catch { Write-Output `"[tunnel-guard] failed: `$(`$_.Exception.Message)`" }"
  $text = [regex]::Replace($text, $pattern, [Text.RegularExpressions.MatchEvaluator] { param($m) $new })
  $errors = $null
  [void][Management.Automation.Language.Parser]::ParseInput($text, [ref]$null, [ref]$errors)
  if ($errors) { throw "edited supervisor does not parse: $($errors[0].Message)" }
  Copy-Item $supervisor "$supervisor.before-tunnel-guard"
  [IO.File]::WriteAllBytes($supervisor, $latin.GetBytes($text))
  'supervisor now uses the guard'
}
if ($FilesOnly) { return }

# conhost --headless: no window flashing up every minute.
$action = New-ScheduledTaskAction -Execute "$env:SystemRoot\System32\conhost.exe" `
  -Argument "--headless powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$guard`""
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 1)
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 3) `
  -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable
$me = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName 'iTechSmart Tunnel Guard' -Action $action -Trigger $trigger -Settings $settings -Principal $me -Force `
  -Description 'Every minute: restarts the Cloudflare tunnel if it is running but not connected.' | Out-Null
'task registered'
