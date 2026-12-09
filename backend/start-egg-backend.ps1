# Start detection engine only (no tunnel).
# Opens a real console window so stdout/stderr stream live (no PowerShell pipe —
# piping breaks multiprocessing on Windows).
$ErrorActionPreference = 'Continue'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Py = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python311\python.exe'
if (-not (Test-Path $Py)) { $Py = 'python' }
$LocalUrl = 'http://127.0.0.1:8000/health'

function Write-Step([string]$Msg) {
  Write-Host ("[{0}] {1}" -f (Get-Date -Format 'HH:mm:ss'), $Msg)
}

function Test-HttpOk([string]$Url, [int]$TimeoutSec = 3) {
  try {
    $code = & curl.exe -4 -s -o NUL -w '%{http_code}' --connect-timeout 2 --max-time $TimeoutSec $Url 2>$null
    return ($code -eq '200')
  } catch { return $false }
}

function Stop-ListenPorts {
  foreach ($port in 8000, 8001) {
    Get-NetTCPConnection -LocalPort $port -State Listen,Established -ErrorAction SilentlyContinue |
      ForEach-Object {
        if ($_.OwningProcess -and $_.OwningProcess -ne 0) {
          Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue
        }
      }
  }
}

function Stop-FarmPythonTree {
  Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
    Where-Object {
      $_.CommandLine -and (
        $_.CommandLine -match 'live_inspection|farm_gateway' -or
        $_.CommandLine -match 'multiprocessing\.spawn|spawn_main'
      )
    } |
    ForEach-Object {
      Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
    }
}

Write-Step 'Stopping old backend...'
Stop-FarmPythonTree
Stop-ListenPorts
Start-Sleep -Seconds 1
Stop-FarmPythonTree
Stop-ListenPorts

$env:FARM_APP_PORT = '8000'
$env:FARM_APP_HOST = '0.0.0.0'
$env:FARM_INNER_PORT = '8001'
$env:CLASSIFY_ENABLED = '1'
$env:CLASSIFY_TF = '1'
$env:SCAN_SEC = '5.0'
$env:SCAN_EARLY_SEC = '5.0'
$env:DEFECT_SCORE_MIN = '68'
$env:DEFECT_MARGIN = '10'
$env:DEFECT_AVG_MIN = '55'
$env:CRACK_SCORE_MIN = '64'
$env:DIRTY_SCORE_MIN = '66'
$env:CRACK_OVER_DIRTY = '8'
$env:DIRTY_OVER_CRACK = '8'
$env:CRACK_AVG_MIN = '52'
$env:DIRTY_AVG_MIN = '54'
$env:SHELL_CONFIRM_MIN = '48'
$env:CRACK_MIN_CONTRAST = '14'
$env:CRACK_MIN_LEN_FRAC = '0.08'
$env:CRACK_MIN_ELONG = '2.2'
$env:EGG_CONFIRM_FRAMES = '1'
$env:TRACK_MISS_MAX = '8'
$env:TRACK_MISS_AFTER_RESULT = '6'
$env:TRACK_MATCH_PX = '400'
$env:TRACK_SEARCH_PAD = '1.25'
$env:TRACK_COAST_DECAY = '0.92'
$env:LIVE_FOLLOW_EGG = '0'
$env:LIVE_FOLLOW_KEEP = '0.92'
$env:LIVE_FOLLOW_LEAD = '1.8'
$env:LIVE_MJPEG_MIN_GAP_SEC = '0.020'
$env:LIVE_MJPEG_TUNNEL_GAP_SEC = '0.095'
$env:LIVE_TUNNEL_MAX_W = '480'
$env:LIVE_TUNNEL_JPEG_Q = '70'
# Prefer fresh LAN frames for sharp Live + SCAN (~25-30 FPS fluid motion).
$env:CAM_LAN_PULL_AGE_SEC = '0.035'
# Auto-adopt ESP32-CAM LAN IP on active Wi-Fi (heartbeat jpgUrl + subnet scan).
$env:ESP32_STREAM_URL = ''
$env:FOV_CLEAR_SEC = '0.35'
$env:FOV_CLEAR_AFTER_RESULT_SEC = '0.45'
$env:EGG_LOST_GRACE = '6'
$env:COUNT_COOLDOWN_SEC = '0.8'
$env:YOLO_CONF_MIN = '0.25'
$env:YOLO_IMG_SIZE = '320'
$env:YOLO_CLOUD = '0'
$env:CAM_AEC_ENABLE = '0'
$env:CAM_AEC_MIN = '8'
$env:CAM_AEC_MAX = '80'
$env:CAM_AEC_DEFAULT = '16'
# Dedicated LED setup: keep camera exposure stable without host HTTP overrides.
$env:CAM_AEC_TARGET_LUMA = '105'
$env:CAM_AEC_HTTP = '0'
$env:CAM_DEGLARE_ENABLE = '0'
$env:LIVE_DARKEN_ALPHA = '1.0'
$env:LIVE_DARKEN_BETA = '0'
$env:LIVE_RAW_ONLY = '1'
$env:LIVE_SHELL_DETAIL = '0'
$env:CAM_PUSH_ONLY = '0'
# Tolerate brief Wi-Fi / tunnel / sensor re-init hiccups without flashing offline.
$env:LIVE_VIEW_MAX_AGE_SEC = '25'
$env:LIVE_VIEW_HOLD_SEC = '40'
$env:LIVE_PREVIEW_MAX_EDGE = '800'
$env:LIVE_PREVIEW_Q = '86'
$env:LIVE_MOTION_MAX_EDGE = '800'
$env:LIVE_MOTION_Q = '86'
$env:CLASSIFY_SLEEP_SEC = '0.025'
$env:CLASSIFY_HEAVY_SLEEP_SEC = '0.050'
$env:LIVE_ZOOM_PCT = '100'
$env:LIVE_SHELL_RECOVER = '0'
$env:LIVE_SPECULAR_ROLL = '0'
$env:LIVE_FIX_CHROMA = '0'
$env:GATE_HOLD_SEC = '20.0'
$env:QUALITY_RELAY_URL = 'http://127.0.0.1:8090'
$env:QUALITY_RELAY = '1'
$env:QUALITY_ENGINE = 'tflite_relay'
$env:PYTHONUNBUFFERED = '1'
$env:PYTHONIOENCODING = 'utf-8'

$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$BootOut = Join-Path $Root ("farm_boot.out.{0}.log" -f $stamp)
$BootErr = Join-Path $Root ("farm_boot.err.{0}.log" -f $stamp)
$BootOutLatest = Join-Path $Root 'farm_boot.out.log'
$BootErrLatest = Join-Path $Root 'farm_boot.err.log'
Set-Content -Path $BootOut -Value ("[{0}] farm origin start`r`n" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss')) -Encoding UTF8
Set-Content -Path $BootErr -Value '' -Encoding UTF8

Write-Step 'Starting detection engine in visible console...'
# Native console (no PS pipeline around python) — required for multiprocessing.
Start-Process -FilePath 'cmd.exe' -ArgumentList @(
  '/k',
  ('title Egg Farm Backend (live output) & cd /d "{0}" & "{1}" -u live_inspection_backend.py' -f $Root, $Py)
) -WindowStyle Normal

Set-Content -Path $BootOutLatest -Value ("Visible console started {0}`r`nSee window: Egg Farm Backend (live output)`r`n" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss')) -Encoding UTF8
Copy-Item -Path $BootErr -Destination $BootErrLatest -Force -ErrorAction SilentlyContinue

$localT0 = Get-Date
Write-Step 'Waiting for http://127.0.0.1:8000/health ...'
$localOk = $false
for ($i = 0; $i -lt 90; $i++) {
  if (Test-HttpOk $LocalUrl 2) {
    Write-Step ("Backend ready @{0}s" -f [int]((Get-Date) - $localT0).TotalSeconds)
    $localOk = $true
    break
  }
  if ($i -gt 0 -and ($i % 10) -eq 0) {
    Write-Step ("waiting /health... {0}s" -f [int]((Get-Date) - $localT0).TotalSeconds)
  }
  Start-Sleep -Seconds 1
}

if (-not $localOk) {
  Write-Step 'ERROR: :8000/health never became 200'
  Write-Step 'See the Backend console window'
  exit 1
}

Write-Step 'BACKEND LIVE — http://127.0.0.1:8000/health'
Write-Step 'Evidence gallery (separate localhost page): http://127.0.0.1:8000/snapshots'
Write-Step 'Live output: window titled "Egg Farm Backend (live output)"'
Write-Step 'Next: run start-egg-tunnel.bat'
exit 0
