# Safe single-instance farm restart (backend + Cloudflare tunnel + Worker link).
# Named tunnel prefers the Windows cloudflared service (boot-time). Console
# tunnel windows are only used as fallback when the service is missing.

$ErrorActionPreference = 'Continue'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Repo = Split-Path -Parent $Root
$DeployDir = Join-Path $Repo 'deploy\cloudflare'
$Py = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python311\python.exe'
if (-not (Test-Path $Py)) { $Py = 'python' }
$Cf = Join-Path $env:USERPROFILE 'cloudflared\cloudflared.exe'
$TokenFile = Join-Path $env:USERPROFILE 'cloudflared\egg-farm-backend.token'
$UrlFile = Join-Path $env:USERPROFILE 'cloudflared\CURRENT-URL.txt'
$TunnelLog = Join-Path $env:USERPROFILE 'cloudflared\tunnel-latest.log'
$UpdateOriginPs = Join-Path $env:USERPROFILE 'cloudflared\update-farm-origin.ps1'
$WatchPs = Join-Path $Root 'watch-egg-farm.ps1'
$PublicUrl = 'https://egg-farm.eggsorting.site/health'
$WorkerHealth = 'https://egg-system.paghasianjustine.workers.dev/health'
$LocalUrl = 'http://127.0.0.1:8000/health'

# Single-instance guard: the 60s keepalive / watchdog and a manual restart can
# overlap. Two concurrent restarts kill each other's backend/tunnel mid-start.
# The OS releases this file handle automatically when the owning process exits,
# so a crashed run never leaves a stale lock behind.
$RestartLock = Join-Path $env:TEMP 'egg-farm-restart.lock'
$RestartStarted = Join-Path $env:TEMP 'egg-farm-restart.started'
try {
  $lockHandle = [System.IO.File]::Open($RestartLock, 'OpenOrCreate', 'ReadWrite', 'None')
}
catch {
  Write-Step 'another farm restart is already running - skipping'
  exit 0
}
# Cooldown marker: ensure-farm must not launch a second full restart right after
# a manual one (it killed the START ALL batch window mid-flight).
Set-Content -LiteralPath $RestartStarted -Value ([string][DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()) -Encoding ascii

$Node = 'C:\Program Files\NodeJS\node.exe'
if (-not (Test-Path $Node)) { $Node = 'C:\Program Files\nodejs\node.exe' }
$Wrangler = Join-Path $DeployDir 'node_modules\wrangler\bin\wrangler.js'

function Write-Step([string]$Msg) {
  Write-Host ("[{0}] {1}" -f (Get-Date -Format 'HH:mm:ss'), $Msg)
}

function Test-HttpOk([string]$Url, [int]$TimeoutSec = 3) {
  try {
    $code = & curl.exe -4 -s -o NUL -w '%{http_code}' --connect-timeout 2 --max-time $TimeoutSec $Url 2>$null
    return ($code -eq '200')
  }
  catch { return $false }
}

# A launcher may wrap this script in an extra powershell.exe whose command line
# also contains "safe-restart-farm". Protect the whole parent chain, or cleanup
# kills the caller and aborts the restart halfway through.
function Get-ProtectedPids {
  $protected = @{}
  $current = [int]$PID
  for ($i = 0; $i -lt 5 -and $current -gt 0; $i++) {
    $protected[$current] = $true
    try {
      $proc = Get-CimInstance Win32_Process -Filter "ProcessId=$current" -ErrorAction Stop
      $current = [int]$proc.ParentProcessId
    }
    catch { break }
  }
  return $protected
}

# Do not attach cloudflared to a front door that just answered once while
# uvicorn is still binding - that produced "actively refused" origin errors.
function Test-LocalStable([int]$Samples = 3, [int]$GapSec = 2) {
  for ($i = 0; $i -lt $Samples; $i++) {
    if (-not (Test-HttpOk $LocalUrl 3)) { return $false }
    if ($i -lt ($Samples - 1)) { Start-Sleep -Seconds $GapSec }
  }
  return $true
}

function Test-CloudflaredService {
  $svc = Get-Service -Name 'cloudflared' -ErrorAction SilentlyContinue
  if (-not $svc) { return $false }
  # Service start type is set by the elevated install script, not here —
  # Set-Service needs admin and fails on a normal user session.
  if ($svc.Status -ne 'Running') {
    try { Start-Service -Name 'cloudflared' -ErrorAction SilentlyContinue } catch {}
    Start-Sleep -Seconds 2
    $svc = Get-Service -Name 'cloudflared' -ErrorAction SilentlyContinue
  }
  return ($svc -and $svc.Status -eq 'Running')
}

function Stop-ConsoleCloudflaredOnly {
  # Never kill the Windows service process — only interactive/console connectors.
  $svcPid = 0
  try {
    $svcPid = [int]((Get-CimInstance Win32_Service -Filter "Name='cloudflared'" -ErrorAction SilentlyContinue).ProcessId)
  }
  catch { $svcPid = 0 }
  Get-CimInstance Win32_Process -Filter "Name='cloudflared.exe'" -ErrorAction SilentlyContinue |
  ForEach-Object {
    if ($svcPid -gt 0 -and $_.ProcessId -eq $svcPid) { return }
    Write-Step ("Stopping console cloudflared pid={0}" -f $_.ProcessId)
    Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
  }
}

function Stop-ListenPorts {
  foreach ($port in 8000, 8001) {
    Get-NetTCPConnection -LocalPort $port -State Listen, Established -ErrorAction SilentlyContinue |
    ForEach-Object {
      if ($_.OwningProcess -and $_.OwningProcess -ne 0) {
        Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue
      }
    }
  }
}

function Stop-OldFarmBatWindows {
  $keep = Get-ProtectedPids

  $batPat = (
    'start-egg-farm-auto\.bat|' +
    'start-egg-tunnel|start-egg-named-tunnel|start-egg-quality-relay|' +
    'watch-egg-farm|safe-restart-farm'
  )
  Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
  Where-Object {
    $_.Name -match '^(cmd\.exe|powershell\.exe|pwsh\.exe)$' -and
    $_.CommandLine -and
    $_.CommandLine -match $batPat
  } |
  ForEach-Object {
    if ($keep.ContainsKey([int]$_.ProcessId)) { return }
    Write-Step ("Removing old run: pid={0} {1}" -f $_.ProcessId, $_.Name)
    Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
  }

  foreach ($title in @(
      'Egg Farm Backend*',
      'Egg Farm Tunnel*',
      'Egg Farm - LIVE*',
      'Restart Egg Farm App*',
      'cloudflared*'
    )) {
    & taskkill.exe /F /FI "WINDOWTITLE eq $title" /T 2>$null | Out-Null
  }
}

function Stop-FarmPythonTree {
  Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
  Where-Object {
    $_.CommandLine -and (
      $_.CommandLine -match 'live_inspection|farm_gateway|egg_quality_relay' -or
      $_.CommandLine -match 'multiprocessing\.spawn|spawn_main'
    )
  } |
  ForEach-Object {
    Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
  }
}

function Start-QuickTunnel {
  if (-not (Test-Path $Cf)) {
    Write-Step 'ERROR: cloudflared.exe missing'
    return $false
  }
  # Keep named Windows service; only drop leftover console quick tunnels.
  Stop-ConsoleCloudflaredOnly
  Start-Sleep -Seconds 1
  Remove-Item $TunnelLog -Force -ErrorAction SilentlyContinue
  Start-Process -FilePath 'cmd.exe' -ArgumentList @(
    '/k',
    ('title Egg Farm Tunnel Quick & "{0}" tunnel --url http://127.0.0.1:8000 --protocol http2 --edge-ip-version 4 --logfile "{1}" --loglevel info' -f $Cf, $TunnelLog)
  ) -WindowStyle Normal
  return $true
}

function Wait-QuickTunnelUrl([int]$MaxSec = 60) {
  $deadline = (Get-Date).AddSeconds($MaxSec)
  while ((Get-Date) -lt $deadline) {
    if (Test-Path $TunnelLog) {
      $m = Select-String -Path $TunnelLog -Pattern 'https://[a-z0-9-]+\.trycloudflare\.com' -AllMatches -ErrorAction SilentlyContinue |
      ForEach-Object { $_.Matches } | Select-Object -Last 1
      if ($m) { return $m.Value }
    }
    Start-Sleep -Seconds 1
  }
  return $null
}

function Wait-UrlHealth([string]$Url, [int]$Tries = 40) {
  for ($i = 0; $i -lt $Tries; $i++) {
    if (Test-HttpOk ($Url.TrimEnd('/') + '/health') 8) { return $true }
    Start-Sleep -Seconds 2
  }
  return $false
}

function Update-WorkerOrigin([string]$Url) {
  $origin = $Url.TrimEnd('/')
  Set-Content -Path $UrlFile -Value $origin -NoNewline
  Write-Step ("CURRENT-URL={0}" -f $origin)

  # Sticky path: wrangler.toml [vars] + deploy (secret-only updates were flaky).
  if ((Test-Path $Node) -and (Test-Path $Wrangler) -and (Test-Path $DeployDir)) {
    $toml = @(
      'name = "egg-system"',
      'main = "src/worker.js"',
      'compatibility_date = "2026-10-01"',
      'workers_dev = true',
      '',
      '[assets]',
      'directory = "../../build/web"',
      'binding = "ASSETS"',
      'not_found_handling = "single-page-application"',
      'html_handling = "auto-trailing-slash"',
      'run_worker_first = true',
      '',
      '[vars]',
      ('FARM_ORIGIN = "{0}"' -f $origin),
      ('LIVE_WATCH_URL = "{0}/watch"' -f $origin)
    ) -join "`r`n"
    Set-Content -Path (Join-Path $DeployDir 'wrangler.toml') -Value $toml -Encoding ascii
    Write-Step 'Deploying Worker with FARM_ORIGIN vars...'
    Push-Location $DeployDir
    try {
      & $Node $Wrangler deploy 2>&1 | Out-Host
    }
    finally {
      Pop-Location
    }
  }
  elseif (Test-Path $UpdateOriginPs) {
    Write-Step 'Falling back to update-farm-origin.ps1 (secret put)...'
    powershell -NoProfile -ExecutionPolicy Bypass -File $UpdateOriginPs
  }
  else {
    Write-Step 'WARN: cannot update Worker FARM_ORIGIN (node/wrangler missing)'
    return $false
  }

  Start-Sleep -Seconds 4
  for ($i = 0; $i -lt 12; $i++) {
    if (Test-HttpOk $WorkerHealth 12) {
      Write-Step 'Worker /health OK'
      return $true
    }
    Write-Step ("waiting Worker health... {0}" -f $i)
    Start-Sleep -Seconds 3
  }
  Write-Step 'WARN: Worker /health not 200 yet (tunnel may still settle)'
  return $false
}

Write-Step 'Stopping old farm processes (bat / backend / console tunnel / watchdog)...'
$protected = Get-ProtectedPids
Stop-OldFarmBatWindows
Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" -ErrorAction SilentlyContinue |
Where-Object { $_.CommandLine -match 'watch-egg-farm|safe-restart-farm|update-farm-origin' } |
ForEach-Object {
  if (-not $protected.ContainsKey([int]$_.ProcessId)) {
    Write-Step ("Removing old watchdog/restart pid={0}" -f $_.ProcessId)
    Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
  }
}
Stop-FarmPythonTree
Stop-ConsoleCloudflaredOnly
Stop-ListenPorts
Start-Sleep -Seconds 1
Stop-OldFarmBatWindows
Stop-FarmPythonTree
Stop-ConsoleCloudflaredOnly
Stop-ListenPorts
Start-Sleep -Seconds 1
Write-Step 'Old farm runs cleared (Windows cloudflared service left running if present)'

# Env for detection engine
$env:FARM_APP_PORT = '8000'
$env:FARM_APP_HOST = '0.0.0.0'
$env:FARM_INNER_PORT = '8001'
$env:TF_ENABLE_ONEDNN_OPTS = '0'
$env:CLASSIFY_ENABLED = '1'
$env:CLASSIFY_TF = '1'
$env:TFLITE_THREADS = '4'
$env:AWAIT_WEIGHT_TIMEOUT_SEC = '25'
$env:SCAN_SEC = '5.0'
$env:SCAN_EARLY_SEC = '5.0'
$env:DEFECT_SCORE_MIN = '68'
$env:DEFECT_MARGIN = '10'
$env:DEFECT_AVG_MIN = '56'
$env:CRACK_SCORE_MIN = '68'
$env:DIRTY_SCORE_MIN = '68'
$env:CRACK_OVER_DIRTY = '10'
$env:DIRTY_OVER_CRACK = '10'
$env:CRACK_AVG_MIN = '56'
$env:DIRTY_AVG_MIN = '56'
$env:SHELL_CONFIRM_MIN = '54'
$env:CRACK_MIN_CONTRAST = '26'
$env:CRACK_MIN_LEN_FRAC = '0.18'
$env:CRACK_MIN_ELONG = '3.8'
$env:EGG_CONFIRM_FRAMES = '2'
$env:TRACK_MISS_MAX = '8'
$env:TRACK_MISS_AFTER_RESULT = '6'
$env:TRACK_MATCH_PX = '400'
$env:TRACK_SEARCH_PAD = '1.25'
$env:TRACK_COAST_DECAY = '0.92'
$env:LIVE_FOLLOW_EGG = '0'
$env:LIVE_FOLLOW_KEEP = '0.92'
$env:LIVE_FOLLOW_LEAD = '1.8'
$env:FOV_CLEAR_SEC = '0.50'
$env:FOV_CLEAR_AFTER_RESULT_SEC = '0.85'
$env:EGG_LOST_GRACE = '6'
$env:COUNT_COOLDOWN_SEC = '1.2'
$env:SAME_EGG_HOLD_SEC = '12.0'
# Shorter SCAN so a moving conveyor egg finishes before leaving FOV.
$env:SCAN_SEC = '5.0'
$env:SCAN_EARLY_SEC = '5.0'
$env:YOLO_CONF_MIN = '0.25'
$env:YOLO_IMG_SIZE = '320'
$env:YOLO_CLOUD = '0'
# Dedicated LED setup: keep camera exposure stable without host HTTP overrides.
$env:CAM_AEC_ENABLE = '0'
$env:CAM_AEC_MIN = '8'
$env:CAM_AEC_MAX = '80'
$env:CAM_AEC_DEFAULT = '16'
$env:CAM_AEC_TARGET_LUMA = '105'
$env:CAM_DEGLARE_ENABLE = '0'
$env:CAM_AEC_HTTP = '0'
# Do not pulse COM8: opening the CAM FTDI hard-resets the ESP32 and reboot-loops it.
$env:CAM_SERIAL_WAKE = '0'
$env:CAM_PUSH_ONLY = '0'
# Pull LAN :82 immediately when push pauses so Live stays fluid (~25-30 FPS).
$env:CAM_LAN_PULL_AGE_SEC = '0.035'
$env:LIVE_MJPEG_MIN_GAP_SEC = '0.020'
$env:LIVE_MJPEG_TUNNEL_GAP_SEC = '0.095'
$env:LIVE_TUNNEL_MAX_W = '480'
$env:LIVE_TUNNEL_JPEG_Q = '70'
$env:ESP32_STREAM_URL = ''
$env:LIVE_VIEW_MAX_AGE_SEC = '45'
$env:LIVE_VIEW_HOLD_SEC = '900'
$env:LIVE_PREVIEW_MAX_EDGE = '640'
$env:LIVE_PREVIEW_Q = '78'
$env:LIVE_MOTION_MAX_EDGE = '640'
$env:LIVE_MOTION_Q = '76'
$env:CLASSIFY_SLEEP_SEC = '0.025'
$env:CLASSIFY_HEAVY_SLEEP_SEC = '0.050'
# Normal 100% scope (no digital zoom / no re-encode blur).
$env:LIVE_ZOOM_PCT = '100'
$env:LIVE_DARKEN_ALPHA = '1.00'
$env:LIVE_DARKEN_BETA = '0'
$env:LIVE_SHELL_RECOVER = '0'
$env:LIVE_SPECULAR_ROLL = '0'
$env:LIVE_FIX_CHROMA = '0'
# 1 = untouched crisp OV5640 hardware JPEG pass-through (zero 400px downscale / zero OpenCV lag).
$env:LIVE_RAW_ONLY = '1'
$env:LIVE_SHELL_DETAIL = '0'
# LED glare compression after gain (lower knee = stronger suppression).
$env:LIVE_GLARE_KNEE = '188'
$env:LIVE_GLARE_STRENGTH = '0.18'
# Long enough for DevKit tunnel HB to fetch Dirty/Crack before cue expires.
$env:GATE_HOLD_SEC = '20.0'
$env:PYTHONUNBUFFERED = '1'
$env:PYTHONIOENCODING = 'utf-8'
# Option A: local TFLite egg quality relay (clean/crack/dirty).
$env:QUALITY_RELAY_URL = 'http://127.0.0.1:8090'
$env:QUALITY_RELAY = '1'
$env:CLASSIFY_TF = '1'
# Prefer relay over Ultralytics .pt for grading.
$env:QUALITY_ENGINE = 'tflite_relay'

Write-Step 'Starting Egg Quality Detection relay (:8090)...'
$RelayPs = Join-Path $Root 'start-egg-quality-relay.ps1'
if (Test-Path $RelayPs) {
  & powershell -NoProfile -ExecutionPolicy Bypass -File $RelayPs
  if ($LASTEXITCODE -ne 0) {
    Write-Step 'WARN: quality relay failed to start — backend may fall back'
  }
}
else {
  Write-Step 'WARN: start-egg-quality-relay.ps1 missing'
}

Write-Step 'Starting detection engine (origin :8000) - LIVE window...'
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$BootOut = Join-Path $Root ("farm_boot.out.{0}.log" -f $stamp)
$BootErr = Join-Path $Root ("farm_boot.err.{0}.log" -f $stamp)
$BootOutLatest = Join-Path $Root 'farm_boot.out.log'
$BootErrLatest = Join-Path $Root 'farm_boot.err.log'
Set-Content -Path $BootOutLatest -Value ("[{0}] farm origin start (see Egg Farm Backend window)`r`n" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss')) -Encoding UTF8
Set-Content -Path $BootErrLatest -Value '' -Encoding UTF8
# Visible console so you can watch backend output live (no stdout redirect = not blank).
Start-Process -FilePath 'cmd.exe' -ArgumentList @(
  '/k',
  ('title Egg Farm Backend & "{0}" -u live_inspection_backend.py' -f $Py)
) -WorkingDirectory $Root -WindowStyle Normal
Write-Step 'Backend window: Egg Farm Backend'

$localOk = $false
$localT0 = Get-Date
Start-Sleep -Seconds 8
# TF YOLO + SavedModel boot often takes 2–4 minutes before :8000 binds.
for ($i = 0; $i -lt 240; $i++) {
  if (Test-HttpOk $LocalUrl 2) {
    Write-Step ("Local origin ready @{0}s" -f [int]((Get-Date) - $localT0).TotalSeconds)
    $localOk = $true
    break
  }
  if ($i -gt 0 -and ($i % 20) -eq 0) {
    Write-Step ("waiting local /health... {0}s (TF still loading)" -f [int]((Get-Date) - $localT0).TotalSeconds)
  }
  Start-Sleep -Seconds 1
}
if (-not $localOk) {
  Write-Step 'ERROR: local :8000/health never became 200 (TF boot timeout)'
  exit 1
}

# Gate the tunnel on a STABLE origin, not a single lucky /health probe.
$stableOrigin = Test-LocalStable
if (-not $stableOrigin) {
  Write-Step 'Origin flapping - waiting before attaching cloudflared...'
  Start-Sleep -Seconds 5
  $stableOrigin = Test-LocalStable
}
if ($stableOrigin) {
  Write-Step 'Origin stable across consecutive /health probes'
}
else {
  Write-Step 'WARN: origin still flapping - cloudflared may log temporary origin refusals'
}

# Named tunnel FIRST via Windows service (boot-time). Console tunnel is fallback only.
# NEVER kill named if health is slow — keep it and add quick as relay backup.
$useNamed = $false
$workerOrigin = $null
$tunnelViaService = Test-CloudflaredService
if ($tunnelViaService) {
  Write-Step 'Named tunnel via Windows service cloudflared (no console window)'
  for ($i = 0; $i -lt 20; $i++) {
    if (Test-HttpOk $PublicUrl 8) {
      $useNamed = $true
      Write-Step ("Named tunnel service OK after {0}s" -f ($i * 2))
      break
    }
    if (($i % 3) -eq 0) {
      Write-Step ("waiting egg-farm.eggsorting.site/health (service)... {0}" -f $i)
    }
    Start-Sleep -Seconds 2
  }
  if ($useNamed) {
    $workerOrigin = 'https://egg-farm.eggsorting.site'
  }
  else {
    Write-Step 'Service running but public not 200 yet — keeping service; may add quick relay'
  }
}
elseif ((Test-Path $Cf) -and (Test-Path $TokenFile)) {
  Write-Step 'No cloudflared service — starting named tunnel console (http2/IPv4) -> local :8000'
  Write-Step 'Tip: install boot-time service with deploy\cloudflare\install-tunnel-service.ps1'
  $token = ((Get-Content -LiteralPath $TokenFile -Raw -ErrorAction Stop) -as [string])
  if ($null -eq $token) { $token = '' }
  $token = $token.Trim()
  if ($token.Length -lt 40) {
    Write-Step ("ERROR: egg-farm-backend.token empty/short (len={0})" -f $token.Length)
    exit 1
  }
  # QUIC+IPv6 flaps on this Wi-Fi ("unreachable network") -> 1033/502. Force http2/IPv4.
  $namedLog = Join-Path $env:USERPROFILE 'cloudflared\named-tunnel.log'
  Set-Content -LiteralPath $namedLog -Value ("[{0}] named start`r`n" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss')) -Encoding UTF8
  Start-Process -FilePath 'cmd.exe' -ArgumentList @(
    '/k',
    ('title Egg Farm Tunnel & "{0}" tunnel --no-autoupdate --protocol http2 --edge-ip-version 4 --logfile "{1}" --loglevel info run --token {2}' -f $Cf, $namedLog, $token)
  ) -WorkingDirectory (Split-Path $Cf) -WindowStyle Normal
  Write-Step 'Tunnel window: Egg Farm Tunnel'
  for ($i = 0; $i -lt 30; $i++) {
    Start-Sleep -Seconds 2
    if (Test-HttpOk $PublicUrl 8) {
      $useNamed = $true
      Write-Step ("Named tunnel OK after {0}s" -f (($i + 1) * 2))
      break
    }
    if (($i % 3) -eq 0) {
      Write-Step ("waiting egg-farm.eggsorting.site/health... {0}" -f $i)
    }
  }
  if ($useNamed) {
    $workerOrigin = 'https://egg-farm.eggsorting.site'
  }
  else {
    Write-Step 'Named still settling - keeping named process; adding quick tunnel for Worker'
  }
}

if (-not $useNamed) {
  # Start quick WITHOUT killing named (named must stay for egg-farm hostname).
  Write-Step 'Starting quick tunnel bridge (Worker relay backup)...'
  if (-not (Test-Path $Cf)) {
    Write-Step 'ERROR: cloudflared.exe missing'
    exit 1
  }
  Remove-Item $TunnelLog -Force -ErrorAction SilentlyContinue
  Start-Process -FilePath 'cmd.exe' -ArgumentList @(
    '/k',
    ('title Egg Farm Tunnel Quick & "{0}" tunnel --url http://127.0.0.1:8000 --protocol http2 --edge-ip-version 4 --logfile "{1}" --loglevel info' -f $Cf, $TunnelLog)
  ) -WindowStyle Normal
  $quickUrl = Wait-QuickTunnelUrl 60
  if (-not $quickUrl) {
    Write-Step 'ERROR: no trycloudflare URL in tunnel log'
    exit 1
  }
  Write-Step ("Quick tunnel URL: {0}" -f $quickUrl)
  if (-not (Wait-UrlHealth $quickUrl 40)) {
    Write-Step 'ERROR: quick tunnel /health never became 200'
    exit 1
  }
  Write-Step 'Quick tunnel health OK'
  if (-not $workerOrigin) { $workerOrigin = $quickUrl }
  # Named may have become healthy while quick came up.
  if (Test-HttpOk $PublicUrl 8) {
    $useNamed = $true
    $workerOrigin = 'https://egg-farm.eggsorting.site'
    Write-Step 'Named tunnel became healthy - Worker will use egg-farm host'
  }
}

if ($workerOrigin) {
  Update-WorkerOrigin $workerOrigin | Out-Null
}

if (Test-Path $WatchPs) {
  Write-Step 'Starting single watchdog...'
  Start-Process powershell -ArgumentList @(
    '-NoProfile', '-ExecutionPolicy', 'Bypass', '-WindowStyle', 'Hidden', '-File', $WatchPs
  ) -WindowStyle Hidden
}

Write-Step '----------------------------------------'
$localCode = '000'
$namedCode = '000'
try { $localCode = & curl.exe -4 -s -o NUL -w '%{http_code}' --connect-timeout 3 --max-time 8 $LocalUrl 2>$null } catch {}
try { $namedCode = & curl.exe -4 -s -o NUL -w '%{http_code}' --connect-timeout 3 --max-time 10 $PublicUrl 2>$null } catch {}
$pyN = @(Get-Process python -ErrorAction SilentlyContinue).Count
$cfN = @(Get-Process cloudflared -ErrorAction SilentlyContinue).Count
Write-Step ("BACKEND  http://127.0.0.1:8000/health              -> HTTP {0}" -f $localCode)
Write-Step ("TUNNEL   https://egg-farm.eggsorting.site/health   -> HTTP {0}" -f $namedCode)
Write-Step ("PROCESS  python={0}  cloudflared={1}  named={2}  service={3}" -f $pyN, $cfN, $(if ($useNamed) { 'YES' } else { 'NO' }), $(if ($tunnelViaService) { 'YES' } else { 'NO' }))
if ($localCode -eq '200' -and ($namedCode -eq '200' -or $useNamed -eq $false)) {
  Write-Step 'RESULT   FARM LIVE - backend + tunnel OK'
}
elseif ($localCode -eq '200') {
  Write-Step 'RESULT   BACKEND OK - tunnel still settling / check named token'
}
else {
  Write-Step 'RESULT   NOT READY - see farm_boot.out.log'
}
Write-Step 'UI:      https://egg-system.paghasianjustine.workers.dev'
Write-Step 'API:     https://egg-farm.eggsorting.site'
if ($tunnelViaService) {
  Write-Step 'TUNNEL:   Windows service cloudflared (survives reboot; bat not required)'
}
Write-Step '----------------------------------------'
exit 0
