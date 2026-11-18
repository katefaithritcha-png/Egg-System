# Install named egg-farm tunnel as a Windows service (boot-time, no bat required).
# Requires Administrator. Forces http2 + IPv4 (QUIC/IPv6 flaps on this Wi-Fi).
#
# Usage (elevated):
#   powershell -NoProfile -ExecutionPolicy Bypass -File deploy\cloudflare\install-tunnel-service.ps1
#
# Uninstall:
#   powershell -NoProfile -ExecutionPolicy Bypass -File deploy\cloudflare\install-tunnel-service.ps1 -Uninstall

param(
  [switch]$Uninstall
)

$ErrorActionPreference = 'Stop'

$Cf = Join-Path $env:USERPROFILE 'cloudflared\cloudflared.exe'
$TokenFile = Join-Path $env:USERPROFILE 'cloudflared\egg-farm-backend.token'
$PublicHealth = 'https://egg-farm.eggsorting.site/health'
$ServiceName = 'cloudflared'

function Write-Step([string]$Msg) {
  Write-Host ("[{0}] {1}" -f (Get-Date -Format 'HH:mm:ss'), $Msg)
}

function Test-IsAdmin {
  $id = [Security.Principal.WindowsIdentity]::GetCurrent()
  $p = New-Object Security.Principal.WindowsPrincipal($id)
  return $p.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Get-HttpCode([string]$Url, [int]$TimeoutSec = 10) {
  try {
    return (& curl.exe -4 -s -o NUL -w '%{http_code}' --connect-timeout 3 --max-time $TimeoutSec $Url 2>$null)
  } catch { return '000' }
}

function Stop-ConsoleCloudflared {
  Get-CimInstance Win32_Process -Filter "Name='cloudflared.exe'" -ErrorAction SilentlyContinue |
    ForEach-Object {
      Write-Step ("Stopping console cloudflared pid={0}" -f $_.ProcessId)
      Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
    }
  Start-Sleep -Seconds 2
}

function Set-ServiceTunnelFlags {
  # cloudflared service install only wires --token-file. Patch ImagePath so the
  # service matches the stable console flags used by safe-restart-farm.ps1.
  $svc = Get-CimInstance Win32_Service -Filter "Name='$ServiceName'" -ErrorAction Stop
  $path = $svc.PathName
  if (-not $path) { throw 'cloudflared service PathName is empty' }

  $changed = $false
  if ($path -notmatch '--protocol(\s|=)http2') {
    $path = $path.Trim() + ' --protocol http2'
    $changed = $true
  }
  if ($path -notmatch '--edge-ip-version(\s|=)4') {
    $path = $path.Trim() + ' --edge-ip-version 4'
    $changed = $true
  }
  if ($path -notmatch '--no-autoupdate') {
    $path = $path.Trim() + ' --no-autoupdate'
    $changed = $true
  }

  if ($changed) {
    Write-Step 'Patching service ImagePath for http2 / IPv4 / no-autoupdate'
    $null = & sc.exe config $ServiceName binPath= $path
    if ($LASTEXITCODE -ne 0) {
      throw ("sc.exe config failed (exit {0})" -f $LASTEXITCODE)
    }
  } else {
    Write-Step 'Service ImagePath already has http2 / IPv4 flags'
  }
}

if (-not (Test-IsAdmin)) {
  Write-Step 'ERROR: Administrator required. Re-run elevated (UAC).'
  exit 1
}

if (-not (Test-Path $Cf)) {
  Write-Step ("ERROR: missing {0}" -f $Cf)
  exit 1
}

if ($Uninstall) {
  Write-Step 'Stopping cloudflared service...'
  try { Stop-Service -Name $ServiceName -Force -ErrorAction SilentlyContinue } catch {}
  Start-Sleep -Seconds 1
  Write-Step 'Uninstalling cloudflared Windows service...'
  & $Cf service uninstall
  Write-Step 'Uninstall done'
  exit 0
}

if (-not (Test-Path $TokenFile)) {
  Write-Step ("ERROR: missing token file {0}" -f $TokenFile)
  exit 1
}

$token = ((Get-Content -LiteralPath $TokenFile -Raw) -as [string])
if ($null -eq $token) { $token = '' }
$token = $token.Trim()
if ($token.Length -lt 40) {
  Write-Step ("ERROR: token empty/short (len={0})" -f $token.Length)
  exit 1
}

Write-Step 'Stopping any console cloudflared (service will own the tunnel)...'
Stop-ConsoleCloudflared

$existing = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
if ($existing) {
  Write-Step 'Existing cloudflared service found — uninstalling first...'
  try { Stop-Service -Name $ServiceName -Force -ErrorAction SilentlyContinue } catch {}
  Start-Sleep -Seconds 1
  & $Cf service uninstall
  Start-Sleep -Seconds 2
}

Write-Step 'Installing cloudflared Windows service (named tunnel token)...'
& $Cf service install $token
if ($LASTEXITCODE -ne 0) {
  Write-Step ("ERROR: service install failed (exit {0})" -f $LASTEXITCODE)
  exit 1
}

Set-ServiceTunnelFlags

Write-Step 'Setting service to Automatic start...'
Set-Service -Name $ServiceName -StartupType Automatic

Write-Step 'Starting cloudflared service...'
Start-Service -Name $ServiceName
Start-Sleep -Seconds 4

$svc = Get-Service -Name $ServiceName
Write-Step ("Service status: {0}  StartType: {1}" -f $svc.Status, (Get-CimInstance Win32_Service -Filter "Name='$ServiceName'").StartMode)

$code = '000'
for ($i = 0; $i -lt 20; $i++) {
  $code = Get-HttpCode $PublicHealth 10
  if ($code -eq '200') { break }
  Write-Step ("waiting public /health... try={0} code={1}" -f ($i + 1), $code)
  Start-Sleep -Seconds 3
}

Write-Step '----------------------------------------'
Write-Step ("TUNNEL SERVICE  {0}" -f $svc.Status)
Write-Step ("PUBLIC HEALTH   {0} -> HTTP {1}" -f $PublicHealth, $code)
if ($code -eq '200') {
  Write-Step 'RESULT  Named tunnel is a Windows service — no bat needed for the bridge'
} elseif ($code -eq '502') {
  Write-Step 'RESULT  Tunnel edge is up, but local :8000 origin is down (start backend separately)'
} else {
  Write-Step 'RESULT  Tunnel not healthy yet — check Event Viewer / cloudflared service logs'
}
Write-Step '----------------------------------------'
if ($code -eq '200' -or $code -eq '502') { exit 0 }
exit 1
