# Start local Egg Quality Detection TFLite relay (Option A).
$ErrorActionPreference = 'Continue'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Repo = Split-Path -Parent $Root
$Py = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python311\python.exe'
if (-not (Test-Path $Py)) { $Py = 'python' }
$Model = Join-Path $Repo 'models\egg_quality_detection.tflite'
$Health = 'http://127.0.0.1:8090/health'

function Write-Step([string]$Msg) {
  Write-Host ("[{0}] {1}" -f (Get-Date -Format 'HH:mm:ss'), $Msg)
}

function Test-RelayOk {
  try {
    $code = & curl.exe -4 -s -o NUL -w '%{http_code}' --connect-timeout 1 --max-time 2 $Health 2>$null
    return ($code -eq '200')
  } catch { return $false }
}

if (-not (Test-Path $Model)) {
  Write-Step ("ERROR: missing model {0}" -f $Model)
  exit 1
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

Write-Step 'Starting Egg Quality relay window...'
Start-Process -FilePath 'cmd.exe' -ArgumentList @(
  '/k',
  ('title Egg Quality Relay & "{0}" -u egg_quality_relay.py' -f $Py)
) -WorkingDirectory $Root -WindowStyle Normal

$ok = $false
for ($i = 0; $i -lt 90; $i++) {
  if (Test-RelayOk) { $ok = $true; break }
  if (($i % 10) -eq 0) { Write-Step ("waiting relay /health... {0}s" -f $i) }
  Start-Sleep -Seconds 1
}
if (-not $ok) {
  Write-Step 'ERROR: relay /health never became 200'
  exit 1
}
Write-Step 'RELAY LIVE — http://127.0.0.1:8090/health'
Write-Step ("model {0}" -f $Model)
exit 0
