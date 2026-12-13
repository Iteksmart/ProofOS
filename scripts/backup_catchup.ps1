# Starts the nightly backup when it was missed (this PC was off or signed out at 2:45 AM). Run from the 15-minute WAL
# shipping task. It starts the scheduled task itself, so Windows never runs two copies at once; a failing backup is
# retried at most every two hours. -WhatIf prints the decision without starting anything.
param([int]$MaxAgeHours = 26, [string]$Dir = (Join-Path (Split-Path -Parent $PSScriptRoot) 'backups'), [switch]$WhatIf)
$task = 'ProofOS Offsite Backup'
$newest = Get-ChildItem (Join-Path $Dir '*.tar.enc') -ErrorAction SilentlyContinue | Sort-Object LastWriteTime | Select-Object -Last 1
if ($newest -and ((Get-Date) - $newest.LastWriteTime).TotalHours -lt $MaxAgeHours) { if ($WhatIf) { 'backup is recent' }; return }
$marker = Join-Path $Dir 'catchup.last'
if ((Test-Path $marker) -and ((Get-Date) - (Get-Item $marker).LastWriteTime).TotalHours -lt 2) { if ($WhatIf) { 'already tried recently' }; return }
if ($WhatIf) { 'would start the nightly backup'; return }
New-Item -ItemType Directory -Force $Dir | Out-Null
Set-Content $marker (Get-Date -Format o) -Encoding ascii
"=== $(Get-Date -Format o) nightly backup was missed; starting it" | Add-Content (Join-Path $Dir 'offsite-backup.log')
Start-ScheduledTask -TaskName $task
