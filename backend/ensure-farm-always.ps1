# Keep Egg Farm origin + tunnel alive while Windows is logged in.
# Lightweight: only full-restarts when local :8000 is dead or cloudflared is gone.
# Do NOT treat a slow/flaky named tunnel probe as farm-dead when Worker still
# reaches origin - that was thrashing safe-restart and killing the watchdog.

$ErrorActionPreference = 'Continue'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$RestartPs = Join-Path $Root 'safe-restart-farm.ps1'
$WatchPs = Join-Path $Root 'watch-egg-farm.ps1'
$LocalUrl = 'http://127.0.0.1:8000/health'
$RelayUrl = 'http://127.0.0.1:8090/health'
$RelayPs = Join-Path $Root 'start-egg-quality-relay.ps1'
$NamedUrl = 'https://egg-farm.eggsorting.site/health'
$WorkerUrl = 'https://egg-system.paghasianjustine.workers.dev/health'
$Lock = Join-Path $env:TEMP 'egg-farm-ensure.lock'
$RestartStarted = Join-Path $env:TEMP 'egg-farm-restart.started'
$Log = Join-Path $Root '_ensure_farm.log'
$Cf = Join-Path $env:USERPROFILE 'cloudflared\cloudflared.exe'
$TokenFile = Join-Path $env:USERPROFILE 'cloudflared\egg-farm-backend.token'

function Write-Log([string]$Msg) {
  $line = '[{0}] {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Msg
  try { Add-Content -Path $Log -Value $line -ErrorAction SilentlyContinue } catch {}
}

function Get-HttpCode([string]$Url, [int]$TimeoutSec = 5) {
  try {
    return (& curl.exe -4 -s -o NUL -w '%{http_code}' --connect-timeout 3 --max-time $TimeoutSec $Url 2>$null)
  } catch { return '000' }
}

function Test-HttpOk([string]$Url, [int]$TimeoutSec = 5) {
  return ((Get-HttpCode $Url $TimeoutSec) -eq '200')
}

function Test-RelayReady {
  try {
    $raw = & curl.exe -4 -s --max-time 5 $RelayUrl 2>$null
    if (-not $raw) { return $false }
    $json = ($raw -join "`n") | ConvertFrom-Json
    return ($json.ready -eq $true -or $json.ok -eq $true)
  } catch { return $false }
}

function Ensure-Relay {
  if (Test-RelayReady) { return $true }
  Write-Log 'quality relay down/not ready - starting :8090'
  if (-not (Test-Path $RelayPs)) {
    Write-Log 'WARN: start-egg-quality-relay.ps1 missing'
    return $false
  }
  & powershell -NoProfile -ExecutionPolicy Bypass -File $RelayPs |
    ForEach-Object { Write-Log ("relay: {0}" -f $_) }
  return (Test-RelayReady)
}

function Test-RecentRestart {
  if (-not (Test-Path -LiteralPath $RestartStarted)) { return $false }
  try {
    $startedMs = [long]((Get-Content -LiteralPath $RestartStarted -Raw -ErrorAction Stop).Trim())
    $ageSec = ([DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() - $startedMs) / 1000.0
    return ($ageSec -ge 0 -and $ageSec -lt 300)
  } catch { return $false }
}

function Test-QuickOk {
  $f = Join-Path $env:USERPROFILE 'cloudflared\CURRENT-URL.txt'
  if (-not (Test-Path $f)) { return $false }
  $u = ((Get-Content $f -Raw) -split "`r?`n")[0].Trim()
  if ($u -notmatch '^https://[a-z0-9-]+\.trycloudflare\.com$') { return $false }
  return (Test-HttpOk ($u + '/health') 8)
}

function Start-Watchdogs {
  $watchUp = [bool](
    Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" -ErrorAction SilentlyContinue |
      Where-Object { $_.CommandLine -and $_.CommandLine -match 'watch-egg-farm\.ps1' }
  )
  $keepAlivePs = Join-Path $env:USERPROFILE 'cloudflared\farm-keepalive-loop.ps1'
  $keepAliveBat = Join-Path $env:USERPROFILE 'cloudflared\start-farm-keepalive.bat'
  $watchBat = Join-Path $env:USERPROFILE 'cloudflared\start-watch-egg-farm.bat'
  $keepAliveUp = [bool](
    Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" -ErrorAction SilentlyContinue |
      Where-Object { $_.CommandLine -and $_.CommandLine -match 'farm-keepalive-loop\.ps1' }
  )
  # Use space-free .bat launchers - Start-Process -File "c:\Egg System\..." breaks on the space.
  if (-not $watchUp) {
    Write-Log 'starting missing watchdog'
    if (Test-Path $watchBat) {
      Start-Process -FilePath $watchBat -WindowStyle Minimized
    } elseif (Test-Path $WatchPs) {
      Start-Process -FilePath 'powershell.exe' -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File `"$WatchPs`"" -WindowStyle Minimized
    }
  }
  if (-not $keepAliveUp) {
    Write-Log 'starting missing farm-keepalive-loop'
    if (Test-Path $keepAliveBat) {
      Start-Process -FilePath $keepAliveBat -WindowStyle Minimized
    } elseif (Test-Path $keepAlivePs) {
      Start-Process -FilePath 'powershell.exe' -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File `"$keepAlivePs`"" -WindowStyle Minimized
    }
  }
}

function Soft-BounceNamedTunnel {
  Write-Log 'soft-bounce named tunnel only (origin stays up)'
  $svc = Get-Service -Name 'cloudflared' -ErrorAction SilentlyContinue
  if ($svc -and $svc.Status -eq 'Running') {
    try {
      Restart-Service -Name 'cloudflared' -Force -ErrorAction Stop
      Start-Sleep -Seconds 4
      return
    } catch {
      Write-Log ('service restart failed: {0}' -f $_.Exception.Message)
    }
  }
  if (-not ((Test-Path $Cf) -and (Test-Path $TokenFile))) { return }
  $token = ((Get-Content -LiteralPath $TokenFile -Raw -ErrorAction SilentlyContinue) -as [string])
  if ($null -eq $token) { $token = '' }
  $token = $token.Trim()
  if ($token.Length -lt 40) { return }

  Get-CimInstance Win32_Process -Filter "Name='cloudflared.exe'" -ErrorAction SilentlyContinue |
    Where-Object {
      $_.CommandLine -and ($_.CommandLine -match 'run --token|tunnel run|--token-file')
    } |
    ForEach-Object {
      Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
    }
  Start-Sleep -Seconds 2
  $namedLog = Join-Path $env:USERPROFILE 'cloudflared\named-tunnel.log'
  Start-Process -FilePath 'cmd.exe' -ArgumentList @(
    '/c',
    ('title Egg Farm Tunnel & "{0}" tunnel --no-autoupdate --protocol http2 --edge-ip-version 4 --logfile "{1}" --loglevel info run --token {2}' -f $Cf, $namedLog, $token)
  ) -WorkingDirectory (Split-Path $Cf) -WindowStyle Minimized
  Start-Sleep -Seconds 5
}

# Single-instance lock (scheduled task may overlap).
try {
  $fs = [System.IO.File]::Open($Lock, 'OpenOrCreate', 'ReadWrite', 'None')
} catch {
  Write-Log 'skip - another ensure run is active'
  exit 0
}

try {
  $localOk = Test-HttpOk $LocalUrl 4
  $cfUp = [bool](Get-Process cloudflared -ErrorAction SilentlyContinue)

  # Named can be slow on this Wi-Fi; give it more time before calling it dead.
  $namedCode = Get-HttpCode $NamedUrl 20
  $namedOk = ($namedCode -eq '200')
  # Worker 429 = rate-limit, NOT down.
  $workerCode = Get-HttpCode $WorkerUrl 12
  $workerOk = ($workerCode -eq '200' -or $workerCode -eq '429')
  $quickOk = Test-QuickOk

  Start-Watchdogs

  # Service start type is set by the elevated install script, not here —
  # Set-Service needs admin and spams "Access denied" every 60s.
  $relayOk = Ensure-Relay

  # Local origin + cloudflared process up: never full-restart for public probe flakes.
  # (curl 000 during Wi-Fi blips was thrashing safe-restart and killing the watchdog.)
  if ($localOk -and $cfUp) {
    if ($namedOk -or $workerOk -or $quickOk) {
      # Do NOT soft-bounce on a single slow named probe - that drops logins mid-flight.
      Write-Log ("ok - farm live (named={0} worker={1} relay={2})" -f $namedCode, $workerCode, $relayOk)
    } else {
      Write-Log ("public probes failed (named={0} worker={1}) but origin local OK - soft-bounce only" -f $namedCode, $workerCode)
      Soft-BounceNamedTunnel
    }
    exit 0
  }

  # Origin dead or cloudflared gone -> full safe-restart, unless one just ran.
  if (Test-RecentRestart) {
    Write-Log ("repair needed local={0} cf={1} named={2} worker={3} - skip full restart (<5m cooldown)" -f $localOk, $cfUp, $namedCode, $workerCode)
  } else {
    Write-Log ("repair needed local={0} cf={1} named={2} worker={3} - safe-restart" -f $localOk, $cfUp, $namedCode, $workerCode)
    if (Test-Path $RestartPs) {
      & powershell -NoProfile -ExecutionPolicy Bypass -File $RestartPs
    }
  }
  Start-Watchdogs
} finally {
  try { $fs.Close() } catch {}
}
