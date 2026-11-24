# Flash ESP32-CAM firmware (EGG_DEVKIT=0). Do NOT use this on DevKit COM5.
# Sensor-aware profile: OV5640/OV2640/OV3660 HW JPEG; GC2145 soft QVGA/Q20.
# GET http://<cam-ip>:82/sensor reports the detected sensor PID and frame profile.
# Usage:
#   1) Unplug DevKit (COM5) if the FTDI adapter shares the hub; plug ESP32-CAM USB
#   2) powershell -ExecutionPolicy Bypass -File .\flash-esp32-cam.ps1 -Port COM8
#   3) After upload, power CAM on Wi-Fi; Live should brighten + SCAN on egg.

param(
  [Parameter(Mandatory = $true)][string]$Port
)

$ErrorActionPreference = 'Stop'
$Cli = 'C:\Program Files\Arduino IDE\resources\app\lib\backend\resources\arduino-cli.exe'
if (-not (Test-Path $Cli)) { throw "arduino-cli not found at $Cli" }

# Refuse DevKit CP210x - CAM firmware on COM5 kills gate/scale.
$ports = @(Get-CimInstance Win32_SerialPort -EA SilentlyContinue)
foreach ($p in $ports) {
  if ($p.DeviceID -eq $Port -and ($p.Description -match 'CP210|Silicon Labs')) {
    throw "Refusing $Port ($($p.Description)) - that is DevKit. Plug CAM FTDI/CH340 (usually COM8)."
  }
}

$SketchDir = Join-Path (Split-Path -Parent $PSScriptRoot) 'firmware\esp32_cam_egg_station'
$Ino = Join-Path $SketchDir 'esp32_cam_egg_station.ino'
if (-not (Test-Path $Ino)) { throw "Sketch missing: $Ino" }

# AI Thinker ESP32-CAM (PSRAM). Do not use plain esp32 Dev Module FQBN here.
# The esp32cam board definition already enables 4MB quad PSRAM; keep this FQBN.
$Fqbn = 'esp32:esp32:esp32cam'
Write-Host "Flashing CAM firmware to $Port (EGG_DEVKIT=0, sensor-aware camera profile)..."

# Preserve the sketch bytes exactly: Set-Content -Encoding utf8 rewrites line
# endings and can corrupt the existing comment encoding in this large .ino.
$originalBytes = [IO.File]::ReadAllBytes($Ino)
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
$raw = $utf8NoBom.GetString($originalBytes)
if ($raw -notmatch '(?m)^#define EGG_DEVKIT 1\s*$' -and $raw -notmatch '(?m)^#define EGG_DEVKIT 0\s*$') {
  throw 'Could not find #define EGG_DEVKIT in sketch'
}
$cam = [regex]::Replace($raw, '(?m)^#define EGG_DEVKIT [01]\s*$', '#define EGG_DEVKIT 0')
[IO.File]::WriteAllBytes($Ino, $utf8NoBom.GetBytes($cam))

# Arduino CLI's default cache can reuse an old preprocessed sketch and report
# "No changed sectors found" even after the .ino changed. Always compile into a
# fresh build directory and upload that exact binary.
$BuildPath = Join-Path $env:TEMP ("smartsort-cam-build-" + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Force -Path $BuildPath | Out-Null
$FirmwareBin = Join-Path $BuildPath 'esp32_cam_egg_station.ino.bin'

try {
  & $Cli compile --fqbn $Fqbn --library (Join-Path $env:USERPROFILE 'Documents\Arduino\libraries') --build-path $BuildPath $SketchDir
  if ($LASTEXITCODE -ne 0) { throw "compile failed ($LASTEXITCODE)" }
  if (-not (Test-Path $FirmwareBin)) { throw "compiled binary missing: $FirmwareBin" }

  $binText = [Text.Encoding]::ASCII.GetString([IO.File]::ReadAllBytes($FirmwareBin))
  if (-not $binText.Contains('FW 2026-11-24cam')) {
    throw 'Refusing upload: compiled binary is stale (missing FW 2026-11-24cam)'
  }
  if (-not $binText.Contains('CAM OV5640 gain ceiling')) {
    throw 'Refusing upload: compiled binary is stale (missing OV5640 exposure fix)'
  }
  Write-Host "Verified fresh binary: $FirmwareBin"

  & $Cli upload -p $Port --fqbn $Fqbn --build-path $BuildPath $SketchDir
  if ($LASTEXITCODE -ne 0) { throw "upload failed ($LASTEXITCODE)" }
  Write-Host 'CAM flash OK. Power the board on Wi-Fi, then open http://<cam-ip>:82/sensor to confirm PID/profile.'
}
finally {
  [IO.File]::WriteAllBytes($Ino, $originalBytes)
  Write-Host 'Restored sketch bytes exactly.'
}
