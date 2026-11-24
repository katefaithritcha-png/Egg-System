# Start local Egg Quality Detection TFLite relay (Option A).
$ErrorActionPreference = 'Continue'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Repo = Split-Path -Parent $Root
$Py = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python311\python.exe'
if (-not (Test-Path $Py)) { $Py = 'python' }
$Model = Join-Path $Repo 'models\egg_quality_detection.tflite'
$Health = 'http://127.0.0.1:8090/health'
$Lock = Join-Path $env:TEMP 'egg-quality-relay-start.lock'

function Write-Step([string]$Msg) {
  Write-Host ("[{0}] {1}" -f (Get-Date -Format 'HH:mm:ss'), $Msg)
}

function Test-RelayOk {
  # HTTP 200 is not enough: /health returns 200 while the TFLite model loads.
  # Only "ready":true means the backend can actually classify through :8090.
  try {
    $raw = & curl.exe -4 -s --max-time 3 $Health 2>$null
    if (-not $raw) { return $false }
    $json = ($raw -join "`n") | ConvertFrom-Json
    $ready = ($json.ready -eq $true)
    $ok = ($json.ok -eq $true -and [string]::IsNullOrEmpty([string]$json.error))
    return ($ready -or $ok)
  } catch { return $false }
}

# Single-instance guard: watchdog + ensure + manual start can overlap.
# PID-based so a force-killed starter cannot leave a permanent stale lock.
$ownerPid = 0
if (Test-Path -LiteralPath $Lock) {
  $rawOwner = (Get-Content -LiteralPath $Lock -Raw -ErrorAction SilentlyContinue).Trim()
  if ($rawOwner -match '^\d+$') { $ownerPid = [int]$rawOwner }
}
if ($ownerPid -gt 0) {
  $owner = Get-Process -Id $ownerPid -ErrorAction SilentlyContinue
  if ($owner -and $owner.ProcessName -match '^(powershell|pwsh)$') {
    Write-Step "another relay start is already running (pid=$ownerPid) - skipping"
    exit 0
  }
  Remove-Item -LiteralPath $Lock -Force -ErrorAction SilentlyContinue
}
Set-Content -LiteralPath $Lock -Value ([string]$PID) -Encoding ascii

try {
  if (-not (Test-Path $Model)) {
    Write-Step ("ERROR: missing model {0}" -f $Model)
    exit 1
  }

  if (Test-RelayOk) {
    Write-Step 'RELAY ALREADY READY — http://127.0.0.1:8090/health'
    exit 0
  }

  # Stop old relay consoles only (not farm backend).
  Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
    Where-Object {
      $_.Name -match '^(cmd\.exe|python\.exe)$' -and
      $_.CommandLine -and
      $_.CommandLine -match 'egg_quality_relay\.py'
    } |
    ForEach-Object {
      Write-Step ("Stopping old relay pid={0}" -f $_.ProcessId)
      Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
    }

  # Free port 8090 if something else holds it.
  Get-NetTCPConnection -LocalPort 8090 -State Listen -ErrorAction SilentlyContinue |
    ForEach-Object {
      if ($_.OwningProcess) {
        Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue
      }
    }
  Start-Sleep -Seconds 1

  $env:EGG_QUALITY_TFLITE = $Model
  $env:EGG_QUALITY_RELAY_HOST = '127.0.0.1'
  $env:EGG_QUALITY_RELAY_PORT = '8090'
  $env:PYTHONUNBUFFERED = '1'
  $env:TF_ENABLE_ONEDNN_OPTS = '0'

  Write-Step 'Starting Egg Quality Relay window...'
  Start-Process -FilePath 'cmd.exe' -ArgumentList @(
    '/k',
    ('title Egg Quality Relay & "{0}" -u egg_quality_relay.py' -f $Py)
  ) -WorkingDirectory $Root -WindowStyle Normal

  $ok = $false
  for ($i = 0; $i -lt 90; $i++) {
    if (Test-RelayOk) { $ok = $true; break }
    if (($i % 10) -eq 0) { Write-Step ("waiting relay ready... {0}s" -f $i) }
    Start-Sleep -Seconds 1
  }
  if (-not $ok) {
    Write-Step 'ERROR: relay never became ready at http://127.0.0.1:8090/health'
    exit 1
  }
  Write-Step 'RELAY LIVE — http://127.0.0.1:8090/health (ready=true)'
  Write-Step ("model {0}" -f $Model)
  exit 0
} finally {
  try {
    $raw = (Get-Content -LiteralPath $Lock -Raw -ErrorAction SilentlyContinue).Trim()
    if ($raw -eq [string]$PID) {
      Remove-Item -LiteralPath $Lock -Force -ErrorAction SilentlyContinue
    }
  } catch {}
}
