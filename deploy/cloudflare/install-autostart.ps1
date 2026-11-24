# Install Windows always-on auto-start for Egg Farm (backend + tunnel + watchdog).
# - Startup shortcut on logon (no admin)
# - Repeating ensure task every 5 minutes (keeps farm up while logged in)
# - Optional ONLOGON scheduled task if permitted
$ErrorActionPreference = 'Continue'

$RestartPs = 'c:\Egg System\backend\safe-restart-farm.ps1'
$EnsurePs = 'c:\Egg System\backend\ensure-farm-always.ps1'
if (-not (Test-Path $RestartPs)) {
  throw "Missing $RestartPs"
}
if (-not (Test-Path $EnsurePs)) {
  throw "Missing $EnsurePs"
}

$cfDir = Join-Path $env:USERPROFILE 'cloudflared'
if (-not (Test-Path $cfDir)) {
  New-Item -ItemType Directory -Path $cfDir -Force | Out-Null
}

$Launcher = Join-Path $cfDir 'start-egg-farm-auto.bat'
@(
  '@echo off'
  'REM Auto-start launcher — runs farm on Windows logon, then keep-alive loop.'
  'start "" /MIN powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Minimized -File "c:\Egg System\backend\safe-restart-farm.ps1"'
  'timeout /t 90 /nobreak >nul'
  'start "" /MIN powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Minimized -File "c:\Egg System\backend\ensure-farm-always.ps1"'
  'exit /b 0'
) | Set-Content -Path $Launcher -Encoding ASCII

$EnsureBat = Join-Path $cfDir 'ensure-egg-farm.bat'
@(
  '@echo off'
  'powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Minimized -File "c:\Egg System\backend\ensure-farm-always.ps1"'
) | Set-Content -Path $EnsureBat -Encoding ASCII

# Startup-folder shortcut (works without admin).
$startup = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\Startup'
$lnkPath = Join-Path $startup 'Egg System Farm.lnk'
$ws = New-Object -ComObject WScript.Shell
$lnkOk = $false
try {
  $lnk = $ws.CreateShortcut($lnkPath)
  $lnk.TargetPath = $Launcher
  $lnk.WorkingDirectory = $cfDir
  $lnk.WindowStyle = 7
  $lnk.Description = 'Start Egg Farm backend + Cloudflare tunnel + watchdog'
  $lnk.Save()
  $lnkOk = $true
} catch {
  Write-Host ("WARN: could not save startup shortcut: {0}" -f $_.Exception.Message)
  Write-Host 'Run this script elevated (or allow writes to the Startup folder).'
}

# Use no-space bat paths in /TR — schtasks splits on spaces inside "c:\Egg System\...".
$taskOk = $false
$taskName = 'EggSystemFarm'
$out = & schtasks.exe /Create /F /TN $taskName /SC ONLOGON /RL LIMITED /TR $Launcher /DELAY 0000:20 2>&1
if ($LASTEXITCODE -eq 0) {
  $taskOk = $true
} else {
  Write-Host ("WARN: ONLOGON task not created: {0}" -f ($out | Out-String).Trim())
  if ($lnkOk) { Write-Host 'Startup shortcut still auto-runs at logon.' }
}

# Repeating keep-alive every 5 minutes via space-free bat launcher.
$ensureTask = 'EggSystemFarmEnsure'
$ensureOut = & schtasks.exe /Create /F /TN $ensureTask /SC MINUTE /MO 5 /RL LIMITED /TR $EnsureBat 2>&1
$ensureOk = ($LASTEXITCODE -eq 0)
if (-not $ensureOk) {
  Write-Host ("WARN: 5-min ensure task not created: {0}" -f ($ensureOut | Out-String).Trim())
}

Write-Host ''
Write-Host 'Auto-start install result:'
Write-Host "  Launcher: $Launcher  (created)"
if ($lnkOk) {
  Write-Host "  Startup shortcut: $lnkPath  (created)"
} else {
  Write-Host "  Startup shortcut: FAILED - run elevated to install"
}
if ($taskOk) {
  Write-Host "  Scheduled task: $taskName  (ONLOGON)"
} else {
  Write-Host "  Scheduled task: $taskName  FAILED - run elevated"
}
if ($ensureOk) {
  Write-Host "  Scheduled task: $ensureTask  (every 5 min)"
} else {
  Write-Host "  Scheduled task: $ensureTask  FAILED - run elevated"
}
Write-Host ''
if ($lnkOk -or $taskOk -or $ensureOk) {
  Write-Host 'Farm auto-start is partially installed. Run elevated for full coverage.'
} else {
  Write-Host 'Farm auto-start was NOT installed. Run elevated and retry.'
}
Write-Host 'UI:  https://egg-system.paghasianjustine.workers.dev'
Write-Host ''
Write-Host 'To remove later:'
if ($lnkOk) { Write-Host "  Remove-Item `"$lnkPath`"" }
Write-Host "  Remove-Item `"$Launcher`""
if ($taskOk) { Write-Host "  schtasks /Delete /F /TN $taskName" }
if ($ensureOk) { Write-Host "  schtasks /Delete /F /TN $ensureTask" }
