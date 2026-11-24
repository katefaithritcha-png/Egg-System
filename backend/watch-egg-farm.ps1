# LIVE Cloudflare farm watchdog.
# Keeps private tunnel origin :8000 + cloudflared up.
# Public backend = Cloudflare only (Worker + egg-farm.eggsorting.site).
# ESP32-CAM + users never use localhost FastAPI.

$ErrorActionPreference = 'Continue'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Py = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python311\python.exe'
if (-not (Test-Path $Py)) { $Py = 'python' }
$Cf = Join-Path $env:USERPROFILE 'cloudflared\cloudflared.exe'
$TokenFile = Join-Path $env:USERPROFILE 'cloudflared\egg-farm-backend.token'
$PublicUrl = 'https://egg-farm.eggsorting.site/health'
$LocalUrl = 'http://127.0.0.1:8000/health'
$RelayUrl = 'http://127.0.0.1:8090/health'
$RelayPs = Join-Path $Root 'start-egg-quality-relay.ps1'
$Log = Join-Path $Root '_watchdog.log'

function Write-Log([string]$Msg) {
  $line = "[{0}] {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Msg
  Write-Host $line
  try { Add-Content -Path $Log -Value $line -ErrorAction SilentlyContinue } catch {}
}

function Test-HttpOk([string]$Url, [int]$TimeoutSec = 6) {
  try {
    $code = & curl.exe -s -o NUL -w '%{http_code}' --max-time $TimeoutSec $Url 2>$null
    return ($code -eq '200')
  } catch { return $false }
}

function Test-LocalHealth {
  return (Test-HttpOk $LocalUrl 3)
}

# A single 200 can be a dying origin or a front door that has not bound the
# inner uvicorn yet. Require several clean probes before attaching cloudflared.
function Test-LocalStable([int]$Samples = 3, [int]$GapSec = 2) {
  for ($i = 0; $i -lt $Samples; $i++) {
    if (-not (Test-HttpOk $LocalUrl 3)) { return $false }
    if ($i -lt ($Samples - 1)) { Start-Sleep -Seconds $GapSec }
  }
  return $true
}

function Test-RelayHealth {
  try {
    $raw = & curl.exe -4 -s --max-time 4 $RelayUrl 2>$null
    if (-not $raw) { return $false }
    $json = ($raw -join "`n") | ConvertFrom-Json
    return ($json.ready -eq $true -or $json.ok -eq $true)
  } catch { return $false }
}

function Start-Relay {
  if (-not (Test-Path $RelayPs)) {
    Write-Log 'relay starter missing - cannot restart :8090'
    return
  }
  Write-Log 'starting local quality relay (:8090)'
  & powershell -NoProfile -ExecutionPolicy Bypass -File $RelayPs | ForEach-Object {
    Write-Log ("relay: {0}" -f $_)
  }
}

function Ensure-Listen([int]$Port) {
  return [bool](Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
}

function Stop-App {
  # Also drop leftover bat/cmd launchers that would stack on a re-run.
  Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
    Where-Object {
      $_.Name -match '^(cmd\.exe|powershell\.exe)$' -and
      $_.CommandLine -and
      $_.CommandLine -match 'start-egg-farm|start-egg-tunnel|start-egg-named-tunnel'
    } |
    ForEach-Object {
      if ($_.ProcessId -ne $PID) {
        Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
      }
    }
  Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
    Where-Object {
      $_.CommandLine -and (
        $_.CommandLine -match 'live_inspection|farm_gateway' -or
        $_.CommandLine -match 'multiprocessing\.spawn|spawn_main'
      )
    } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
  foreach ($port in 8000, 8001) {
    Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue |
      ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }
  }
  Start-Sleep -Seconds 2
}

function Set-AppEnv {
  $env:FARM_APP_PORT = '8000'
  $env:FARM_APP_HOST = '0.0.0.0'
  $env:FARM_INNER_PORT = '8001'
  $env:CAM_PUSH_ONLY = '1'
  $env:TF_ENABLE_ONEDNN_OPTS = '0'
  $env:CLASSIFY_ENABLED = '1'
  $env:CLASSIFY_TF = '1'
  $env:CLASSIFY_SLEEP_SEC = '0.01'
  $env:CLASSIFY_HEAVY_SLEEP_SEC = '0.04'
  $env:TFLITE_THREADS = '4'
  $env:AWAIT_WEIGHT_TIMEOUT_SEC = '25'
  $env:SCAN_SEC = '5.0'
  $env:SCAN_EARLY_SEC = '5.0'
  # Same shared bar as safe-restart-farm  -  never bias Dirty easier than Crack.
  $env:DEFECT_SCORE_MIN = '68'
  $env:DEFECT_MARGIN = '12'
  $env:DEFECT_AVG_MIN = '58'
  $env:CRACK_SCORE_MIN = '68'
  $env:DIRTY_SCORE_MIN = '68'
  $env:CRACK_OVER_DIRTY = '12'
  $env:DIRTY_OVER_CRACK = '12'
  $env:CRACK_AVG_MIN = '58'
  $env:DIRTY_AVG_MIN = '58'
  $env:SHELL_CONFIRM_MIN = '42'
  $env:YOLO_CONF_MIN = '0.40'
  $env:EGG_CONFIRM_FRAMES = '2'
  $env:TRACK_MISS_MAX = '12'
  $env:TRACK_MISS_AFTER_RESULT = '8'
  $env:EGG_LOST_GRACE = '6'
  $env:FOV_CLEAR_SEC = '0.55'
  $env:COUNT_COOLDOWN_SEC = '2.0'
  $env:SCAN_SEC = '5.0'
  $env:SCAN_EARLY_SEC = '5.0'
  $env:GATE_HOLD_SEC = '15.0'
  # Grading must stay on the local TFLite relay, never through the public tunnel.
  $env:QUALITY_RELAY_URL = 'http://127.0.0.1:8090'
  $env:QUALITY_RELAY = '1'
  $env:QUALITY_ENGINE = 'tflite_relay'
  $env:PYTHONUNBUFFERED = '1'
  $env:PYTHONIOENCODING = 'utf-8'
}

function Stop-ListenPorts {
  foreach ($port in 8000, 8001) {
    Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue |
      ForEach-Object {
        Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue
      }
  }
  Start-Sleep -Seconds 2
}

function Start-App {
  Write-Log 'starting detection engine (origin :8000)'
  Set-AppEnv
  Stop-ListenPorts
  Start-Process -FilePath 'cmd.exe' -ArgumentList @(
    '/k',
    ('title Egg Farm Backend & "{0}" -u live_inspection_backend.py' -f $Py)
  ) -WorkingDirectory $Root -WindowStyle Normal
}

function Wait-LocalUp([int]$MaxSec = 120) {
  $deadline = (Get-Date).AddSeconds($MaxSec)
  while ((Get-Date) -lt $deadline) {
    if (Test-LocalHealth) { return $true }
    Start-Sleep -Seconds 2
  }
  return $false
}

function Test-QuickTunnelHealth {
  $urlFile = Join-Path $env:USERPROFILE 'cloudflared\CURRENT-URL.txt'
  if (-not (Test-Path $urlFile)) { return $false }
  $raw = (Get-Content $urlFile -Raw -ErrorAction SilentlyContinue)
  if (-not $raw) { return $false }
  $u = ($raw -split "`r?`n")[0].Trim()
  if ($u -notmatch '^https://[a-z0-9-]+\.trycloudflare\.com$') { return $false }
  return (Test-HttpOk ($u + '/health') 8)
}

function Test-CloudflaredService {
  $svc = Get-Service -Name 'cloudflared' -ErrorAction SilentlyContinue
  if (-not $svc) { return $false }
  # Service start type is set by the elevated install script, not here —
  # Set-Service needs admin and spams "Access denied" every watchdog tick.
  if ($svc.Status -ne 'Running') {
    try { Start-Service -Name 'cloudflared' -ErrorAction SilentlyContinue } catch {}
    Start-Sleep -Seconds 2
    $svc = Get-Service -Name 'cloudflared' -ErrorAction SilentlyContinue
  }
  return ($svc -and $svc.Status -eq 'Running')
}

function Get-TunnelKinds {
  $named = $false
  $quick = $false
  $service = Test-CloudflaredService
  if ($service) { $named = $true }
  Get-CimInstance Win32_Process -Filter "Name='cloudflared.exe'" -ErrorAction SilentlyContinue |
    ForEach-Object {
      $cmd = $_.CommandLine
      if (-not $cmd) {
        # Service process often has empty CommandLine  -  treat as named if service is up.
        if ($service) { $named = $true }
        return
      }
      if ($cmd -match 'run --token|tunnel run|--token-file') { $named = $true }
      elseif ($cmd -match '--url') { $quick = $true }
    }
  return @{ Named = $named; Quick = $quick; Service = $service }
}

function Get-ServiceCloudflaredPid {
  try {
    return [int]((Get-CimInstance Win32_Service -Filter "Name='cloudflared'" -ErrorAction SilentlyContinue).ProcessId)
  } catch { return 0 }
}

function Start-NamedConsoleTunnel {
  if (-not (Test-Path $TokenFile)) {
    Write-Log 'named token missing  -  cannot start egg-farm host'
    return
  }
  $token = ((Get-Content -LiteralPath $TokenFile -Raw -ErrorAction SilentlyContinue) -as [string])
  if ($null -eq $token) { $token = '' }
  $token = $token.Trim()
  if ($token.Length -lt 40) {
    Write-Log 'named token short  -  cannot start egg-farm host'
    return
  }
  Write-Log 'starting named cloudflared console (http2/IPv4)'
  $namedLog = Join-Path $env:USERPROFILE 'cloudflared\named-tunnel.log'
  Start-Process -FilePath 'cmd.exe' -ArgumentList @(
    '/k',
    ('title Egg Farm Tunnel & "{0}" tunnel --no-autoupdate --protocol http2 --edge-ip-version 4 --logfile "{1}" --loglevel info run --token {2}' -f $Cf, $namedLog, $token)
  ) -WorkingDirectory (Split-Path $Cf) -WindowStyle Minimized
}

function Restart-NamedTunnel {
  # cloudflared can stay alive while edge is dead (Error 1033). Bounce it.
  Write-Log 'restarting named tunnel (edge path heal)'
  $svc = Get-Service -Name 'cloudflared' -ErrorAction SilentlyContinue
  if ($svc -and $svc.Status -eq 'Running') {
    try {
      Restart-Service -Name 'cloudflared' -Force -ErrorAction Stop
      Write-Log 'Windows cloudflared service restarted'
      Start-Sleep -Seconds 4
      return
    } catch {
      Write-Log ("service restart failed: {0}  -  falling back to console" -f $_.Exception.Message)
    }
  }

  $svcPid = Get-ServiceCloudflaredPid
  Get-CimInstance Win32_Process -Filter "Name='cloudflared.exe'" -ErrorAction SilentlyContinue |
    Where-Object {
      -not ($svcPid -gt 0 -and $_.ProcessId -eq $svcPid) -and
      (
        -not $_.CommandLine -or
        $_.CommandLine -match 'run --token|tunnel run|--token-file'
      )
    } |
    ForEach-Object {
      Write-Log ("stopping named console cloudflared pid={0}" -f $_.ProcessId)
      Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
    }
  Start-Sleep -Seconds 2
  Start-NamedConsoleTunnel
  Start-Sleep -Seconds 4
}

function Start-Tunnel {
  if (-not (Test-Path $Cf)) {
    Write-Log 'cloudflared missing  -  cannot start tunnel'
    return
  }
  $kinds = Get-TunnelKinds
  $stableOk = Test-HttpOk $PublicUrl 8

  # Prefer Windows service (boot-time). Do not spawn a competing console named tunnel.
  if ($kinds.Service) {
    Write-Log 'named tunnel via Windows service cloudflared'
  } elseif (-not $kinds.Named) {
    Start-NamedConsoleTunnel
    Start-Sleep -Seconds 3
    $kinds = Get-TunnelKinds
  }

  if ($stableOk) {
    # Stable DNS works  -  drop quick tunnel if any (never touch service PID).
    $svcPid = Get-ServiceCloudflaredPid
    Get-CimInstance Win32_Process -Filter "Name='cloudflared.exe'" -ErrorAction SilentlyContinue |
      Where-Object {
        $_.CommandLine -match '--url' -and
        -not ($svcPid -gt 0 -and $_.ProcessId -eq $svcPid)
      } |
      ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Write-Log 'stable egg-farm host healthy  -  named only'
    return
  }

  # DNS parked: keep named + ensure quick for Worker.
  if (-not $kinds.Quick) {
    Write-Log 'starting quick cloudflared (stable DNS down; keep named)'
    $log = Join-Path $env:USERPROFILE 'cloudflared\tunnel-latest.log'
    Remove-Item $log -Force -ErrorAction SilentlyContinue
    Start-Process -FilePath 'cmd.exe' -ArgumentList @(
      '/k',
      ('title Egg Farm Tunnel Quick & "{0}" tunnel --url http://127.0.0.1:8000 --protocol http2 --edge-ip-version 4 --logfile "{1}" --loglevel info' -f $Cf, $log)
    ) -WorkingDirectory (Split-Path $Cf) -WindowStyle Minimized
    $upd = Join-Path $env:USERPROFILE 'cloudflared\update-farm-origin.ps1'
    if (Test-Path $upd) {
      Start-Process powershell -ArgumentList @(
        '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $upd
      ) -WindowStyle Hidden
    }
  }
}

Write-Log 'LIVE farm watchdog started (origin + tunnel)'
$failStreak = 0

while ($true) {
  $localOk = Test-LocalHealth
  if (-not $localOk) {
    Write-Log 'origin :8000 down or not healthy  -  restart detection engine'
    # Do not kill a healthy listen that is still booting TF models.
    if (-not (Ensure-Listen 8000)) {
      Start-App
    } else {
      # Listening but /health fails  -  hard bounce.
      Stop-App
      Start-App
    }
    if (-not (Wait-LocalUp 70)) {
      Write-Log 'origin failed to become healthy'
    } else {
      Write-Log 'origin healthy again'
    }
  }

  # Public /health can stay green while grading is dead. Watch the relay too.
  if (-not (Test-RelayHealth)) {
    Start-Relay
    if (Test-RelayHealth) {
      Write-Log 'quality relay healthy again'
    } else {
      Write-Log 'quality relay still not ready - backend grading degraded'
    }
  }

  $cfUp = [bool](Get-Process cloudflared -ErrorAction SilentlyContinue) -or (Test-CloudflaredService)
  if (-not $cfUp) {
    # Only attach tunnel after the origin is stably up - avoids CF "connection refused".
    if (Test-LocalStable) {
      Start-Tunnel
      Start-Sleep -Seconds 6
    } else {
      Write-Log 'skip tunnel start  -  origin not stable yet'
    }
  } elseif (Test-CloudflaredService) {
    # Service owns the named bridge  -  ensure it stays Running.
    $null = Test-CloudflaredService
  }

  if (Test-LocalHealth) {
    $stableOk = Test-HttpOk $PublicUrl 12
    $quickOk = Test-QuickTunnelHealth
    if ($stableOk -or $quickOk) {
      $failStreak = 0
    } else {
      $failStreak++
      Write-Log ("public path fail streak={0} (stable={1} quick={2})" -f $failStreak, $stableOk, $quickOk)
      if ($failStreak -ge 2) {
        Write-Log 'public dead while origin up  -  hard-bounce named tunnel (Error 1033 heal)'
        Restart-NamedTunnel
        Start-Sleep -Seconds 8
        if (-not (Test-HttpOk $PublicUrl 12)) {
          Write-Log 'named still down  -  Start-Tunnel (+ quick backup if needed)'
          Start-Tunnel
          Start-Sleep -Seconds 10
        }
        if (-not (Test-HttpOk $PublicUrl 12) -and -not (Test-QuickTunnelHealth)) {
          Write-Log 'public still down  -  bounce origin + tunnel'
          Stop-App
          Start-App
          [void](Wait-LocalUp 70)
          Restart-NamedTunnel
          Start-Tunnel
          Start-Sleep -Seconds 10
        }
        $failStreak = 0
      }
    }
  }

  Start-Sleep -Seconds 8
}
