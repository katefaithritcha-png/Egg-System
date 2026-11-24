$Host.UI.RawUI.WindowTitle = 'Egg Farm Backend (live logs)'
Set-Location -LiteralPath 'C:\Egg System\backend'
$env:FARM_APP_PORT='8000'; $env:FARM_APP_HOST='0.0.0.0'; $env:FARM_INNER_PORT='8001'
$env:CLASSIFY_ENABLED='1'; $env:CLASSIFY_TF='1'; $env:SCAN_SEC='5.0'
$env:CAM_AEC_ENABLE='0'; $env:CAM_AEC_DEFAULT='16'
$env:LIVE_RAW_ONLY='1'; $env:LIVE_DARKEN_ALPHA='1.0'; $env:LIVE_DARKEN_BETA='0'
$env:CAM_PUSH_ONLY='0'; $env:CAM_LAN_PULL_AGE_SEC='0.12'
$env:LIVE_MOTION_MAX_EDGE='480'; $env:LIVE_MOTION_Q='72'
$env:CLASSIFY_SLEEP_SEC='0.001'; $env:CLASSIFY_HEAVY_SLEEP_SEC='0.003'
$env:PYTHONUNBUFFERED='1'; $env:PYTHONIOENCODING='utf-8'; $env:GATE_HOLD_SEC='20.0'
$out = 'C:\Egg System\backend\farm_boot.out.20261110-200956.log'
$err = 'C:\Egg System\backend\farm_boot.err.20261110-200956.log'
Write-Host 'Egg Farm backend starting...'
Write-Host ("Log: " + $out)
& 'C:\Users\ADMIN\AppData\Local\Programs\Python\Python311\python.exe' -u live_inspection_backend.py 2>&1 |
  ForEach-Object {
    $_ | Tee-Object -FilePath $out -Append
  }
Write-Host 'Backend process exited. Press Enter to close.'
Read-Host
