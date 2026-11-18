# Keep Egg Farm origin + tunnel alive while Windows is logged in.
# Lightweight: only restarts when local :8000 or named tunnel is actually down.
# Do NOT treat Cloudflare Worker 429 (rate-limit) as farm-dead — that was
# bouncing safe-restart-farm every ~5–10 min while egg-farm was healthy.

$ErrorActionPreference = 'Continue'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$RestartPs = Join-Path $Root 'safe-restart-farm.ps1'
$WatchPs = Join-Path $Root 'watch-egg-farm.ps1'
$LocalUrl = 'http://127.0.0.1:8000/health'
$NamedUrl = 'https://egg-farm.eggsorting.site/health'
$WorkerUrl = 'https://egg-system.paghasianjustine.workers.dev/health'
$Lock = Join-Path $env:TEMP 'egg-farm-ensure.lock'
$Log = Join-Path $Root '_ensure_farm.log'

function Write-Log([string]$Msg) {
  $line = '[{0}] {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Msg
  try { Add-Content -Path $Log -Value $line -ErrorAction SilentlyContinue } catch {}
}

function Get-HttpCode([string]$Url, [int]$TimeoutSec = 5) {
  try {
    return (& curl.exe -4 -s -o NUL -w '%{http_code}' --connect-timeout 2 --max-time $TimeoutSec $Url 2>$null)
  } catch { return '000' }
}

function Test-HttpOk([string]$Url, [int]$TimeoutSec = 5) {
  return ((Get-HttpCode $Url $TimeoutSec) -eq '200')
}

function Test-QuickOk {
  $f = Join-Path $env:USERPROFILE 'cloudflared\CURRENT-URL.txt'
  if (-not (Test-Path $f)) { return $false }
  $u = ((Get-Content $f -Raw) -split "`r?`n")[0].Trim()
  if ($u -notmatch '^https://[a-z0-9-]+\.trycloudflare\.com$') { return $false }
  return (Test-HttpOk ($u + '/health') 8)
}

# Single-instance lock (scheduled task may overlap).
try {
  $fs = [System.IO.File]::Open($Lock, 'OpenOrCreate', 'ReadWrite', 'None')
} catch {
  Write-Log 'skip — another ensure run is active'
  exit 0
}

try {
  $localOk = Test-HttpOk $LocalUrl 3
  $cfUp = [bool](Get-Process cloudflared -ErrorAction SilentlyContinue)
  $watchUp = [bool](
    Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" -ErrorAction SilentlyContinue |
      Where-Object { $_.CommandLine -and $_.CommandLine -match 'watch-egg-farm\.ps1' }
  )

  # Named tunnel host is the real public API (DevKit + Live).
  $namedCode = Get-HttpCode $NamedUrl 12
  $namedOk = ($namedCode -eq '200')
  # Worker 429 = rate-limit, NOT down. Only 5xx/000 means Worker path is broken.
  $workerCode = Get-HttpCode $WorkerUrl 12
  $workerOk = ($workerCode -eq '200' -or $workerCode -eq '429')
  $quickOk = Test-QuickOk
  $publicOk = $namedOk -or $workerOk -or $quickOk

  if ($localOk -and $cfUp -and ($namedOk -or $quickOk)) {
    if (-not $watchUp -and (Test-Path $WatchPs)) {
      Write-Log 'origin+tunnel OK — starting missing watchdog'
      Start-Process powershell -ArgumentList @(
        '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $WatchPs
      ) -WindowStyle Minimized
    }
    Write-Log ("ok — farm live (named={0} worker={1})" -f $namedCode, $workerCode)
    exit 0
  }

  # Local healthy + named healthy → never full restart for Worker-only flakiness.
  if ($localOk -and $cfUp -and $namedOk) {
    Write-Log ("ok — skip restart (named 200; worker={0})" -f $workerCode)
    exit 0
  }

  Write-Log ("repair needed local={0} cf={1} named={2} worker={3} — safe-restart" -f $localOk, $cfUp, $namedCode, $workerCode)
  if (Test-Path $RestartPs) {
    & powershell -NoProfile -ExecutionPolicy Bypass -File $RestartPs
  }
} finally {
  try { $fs.Close() } catch {}
}
