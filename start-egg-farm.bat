@echo off
setlocal EnableExtensions
title Egg Farm - START ALL
cd /d "%~dp0"
color 0A
mode con cols=100 lines=40 >nul 2>&1

echo.
echo  ========================================
echo   Egg Farm - START ALL
echo  ========================================
echo.
echo  Starting relay + backend (+ tunnel only if Windows service is missing)...
echo  LIVE windows:
echo    - Egg Quality Relay  (TFLite clean/crack/dirty on :8090)
echo    - Egg Farm Backend   (python detection / Live Camera)
echo  Named tunnel prefers Windows service "cloudflared" (no bat needed).
echo  This START window stays open for STATUS CHECK.
echo.

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0backend\safe-restart-farm.ps1"
set ERR=%ERRORLEVEL%

echo.
echo  ========================================
echo   STATUS CHECK
echo  ========================================

for /f "usebackq tokens=1,* delims==" %%A in (`findstr /b "FARM_DEVICE_TOKEN=" "%~dp0backend\.env"`) do set "FARMTOKEN=%%B"

curl.exe -4 -s -o NUL -w "  Relay    :8090              HTTP %%{http_code}\n" --connect-timeout 3 --max-time 8 http://127.0.0.1:8090/health
if errorlevel 1 echo  Relay    :8090              FAIL (no response)

curl.exe -4 -s -o NUL -w "  Backend  :8000              HTTP %%{http_code}\n" --connect-timeout 3 --max-time 8 http://127.0.0.1:8000/health
if errorlevel 1 echo  Backend  :8000              FAIL (no response)

curl.exe -4 -s -o NUL -w "  Tunnel   egg-farm.site     HTTP %%{http_code}\n" --connect-timeout 3 --max-time 10 https://egg-farm.eggsorting.site/health
if errorlevel 1 echo  Tunnel   egg-farm.site     FAIL (no response)

curl.exe -4 -s -o NUL -w "  API      /api/ping          HTTP %%{http_code}\n" --connect-timeout 3 --max-time 6 -H "X-Farm-Device-Token: %FARMTOKEN%" https://egg-farm.eggsorting.site/api/ping
if errorlevel 1 echo  API      /api/ping          FAIL

echo.
echo  Processes:
powershell -NoProfile -Command "$py=@(Get-Process python -EA SilentlyContinue).Count; $cf=@(Get-Process cloudflared -EA SilentlyContinue).Count; $svc=Get-Service cloudflared -EA SilentlyContinue; $named=$false; if ($svc -and $svc.Status -eq 'Running') { $named=$true }; Get-CimInstance Win32_Process -Filter 'Name=''cloudflared.exe''' -EA SilentlyContinue | ForEach-Object { if ($_.CommandLine -match '--token|--token-file|tunnel run') { $named=$true } }; Write-Host ('  python      : ' + $py + ' process(es)'); Write-Host ('  cloudflared : ' + $cf + ' process(es)'); if ($svc) { Write-Host ('  cf service  : ' + $svc.Status + ' / ' + $svc.StartType) } else { Write-Host '  cf service  : NOT INSTALLED' }; if ($named) { Write-Host '  named tunnel: YES' } else { Write-Host '  named tunnel: NO' }"

echo.
if %ERR% NEQ 0 (
  color 0C
  echo  START FAILED  exit=%ERR%
  echo  Logs:
  echo    %~dp0backend\farm_boot.out.log
  echo    %~dp0backend\farm_boot.err.log
  echo    %USERPROFILE%\cloudflared\named-err.log
) else (
  echo  FARM LIVE if Backend and Tunnel show HTTP 200 above.
  echo  Dashboard: https://egg-farm.eggsorting.site
  echo  Worker UI: https://egg-system.paghasianjustine.workers.dev
  echo.
  echo  Logs - detail:
  echo    %~dp0backend\farm_boot.out.log
  echo    %USERPROFILE%\cloudflared\named-tunnel.log
)
echo.
echo  ========================================
echo   Farm keeps running after you close this.
echo   Press any key to close this window...
echo  ========================================
pause
exit /b %ERR%
