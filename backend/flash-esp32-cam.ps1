# Flash ESP32-CAM firmware (EGG_DEVKIT=0). Do NOT use this on DevKit COM5.
# Usage:
#   1) Unplug DevKit if needed; plug ESP32-CAM USB
#   2) powershell -ExecutionPolicy Bypass -File .\flash-esp32-cam.ps1 -Port COM8
#   3) After upload, power CAM on DITO_8A9DA9 (5V). Live should go LIVE.

param(
  [Parameter(Mandatory = $true)][string]$Port
)

$ErrorActionPreference = 'Stop'
$Cli = 'C:\Program Files\Arduino IDE\resources\app\lib\backend\resources\arduino-cli.exe'
if (-not (Test-Path $Cli)) { throw "arduino-cli not found at $Cli" }

$SketchDir = Join-Path (Split-Path -Parent $PSScriptRoot) 'Egg System\firmware\esp32_cam_egg_station'
$Ino = Join-Path $SketchDir 'esp32_cam_egg_station.ino'
if (-not (Test-Path $Ino)) { throw "Sketch missing: $Ino" }

$Fqbn = 'esp32:esp32:esp32:FlashSize=4M'
Write-Host "Flashing CAM firmware to $Port (EGG_DEVKIT temporarily 0)..."

$raw = Get-Content -Raw -Path $Ino
if ($raw -notmatch '(?m)^#define EGG_DEVKIT 1\s*$' -and $raw -notmatch '(?m)^#define EGG_DEVKIT 0\s*$') {
  throw 'Could not find #define EGG_DEVKIT in sketch'
}
$backup = $raw
$cam = [regex]::Replace($raw, '(?m)^#define EGG_DEVKIT [01]\s*$', '#define EGG_DEVKIT 0')
Set-Content -Path $Ino -Value $cam -NoNewline -Encoding utf8

try {
  & $Cli compile --fqbn $Fqbn --library (Join-Path $env:USERPROFILE 'Documents\Arduino\libraries') $SketchDir
  if ($LASTEXITCODE -ne 0) { throw "compile failed ($LASTEXITCODE)" }
  & $Cli upload -p $Port --fqbn $Fqbn $SketchDir
  if ($LASTEXITCODE -ne 0) { throw "upload failed ($LASTEXITCODE)" }
  Write-Host 'CAM flash OK. Power the board on DITO_8A9DA9 and wait for LIVE.'
}
finally {
  Set-Content -Path $Ino -Value $backup -NoNewline -Encoding utf8
  Write-Host 'Restored sketch EGG_DEVKIT flag.'
}
