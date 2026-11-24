# Start named tunnel as the bridge: public Worker/UI <-> local backend :8000
# Opens a real cloudflared console so tunnel output is visible.
$ErrorActionPreference = 'Continue'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Repo = Split-Path -Parent $Root
$DeployDir = Join-Path $Repo 'deploy\cloudflare'
$Cf = Join-Path $env:USERPROFILE 'cloudflared\cloudflared.exe'
$TokenFile = Join-Path $env:USERPROFILE 'cloudflared\egg-farm-backend.token'
$UrlFile = Join-Path $env:USERPROFILE 'cloudflared\CURRENT-URL.txt'
$TunnelLog = Join-Path $env:USERPROFILE 'cloudflared\tunnel-latest.log'
$NamedLog = Join-Path $env:USERPROFILE 'cloudflared\named-tunnel.log'
$LocalUrl = 'http://127.0.0.1:8000/health'
$Stable = 'https://egg-farm.eggsorting.site'
$WorkerHealth = 'https://egg-system.paghasianjustine.workers.dev/health'
$WorkerOrigin = 'https://egg-system.paghasianjustine.workers.dev/__farm_origin'
$Node = 'C:\Program Files\NodeJS\node.exe'
if (-not (Test-Path $Node)) { $Node = 'C:\Program Files\nodejs\node.exe' }
$Wrangler = Join-Path $DeployDir 'node_modules\wrangler\bin\wrangler.js'

function Write-Step([string]$Msg) {
  Write-Host ("[{0}] {1}" -f (Get-Date -Format 'HH:mm:ss'), $Msg)
}

function Test-HttpOk([string]$Url, [int]$TimeoutSec = 3) {
  try {
    $code = & curl.exe -4 -s -o NUL -w '%{http_code}' --connect-timeout 2 --max-time $TimeoutSec $Url 2>$null
    return ($code -eq '200')
  } catch { return $false }
}

# One 200 is not enough: wait for several clean probes before bridging traffic.
function Test-LocalStable([int]$Samples = 3, [int]$GapSec = 2) {
  for ($i = 0; $i -lt $Samples; $i++) {
    if (-not (Test-HttpOk $LocalUrl 3)) { return $false }
    if ($i -lt ($Samples - 1)) { Start-Sleep -Seconds $GapSec }
  }
  return $true
}

function Get-CloudflaredKind {
  $named = $false
  $quick = $false
  if (Test-CloudflaredService) { $named = $true }
  Get-CimInstance Win32_Process -Filter "Name='cloudflared.exe'" -ErrorAction SilentlyContinue |
    ForEach-Object {
      $cmd = $_.CommandLine
      if (-not $cmd) { if (Test-CloudflaredService) { $named = $true }; return }
      if ($cmd -match 'run --token|tunnel run|--token-file') { $named = $true }
      elseif ($cmd -match '--url') { $quick = $true }
    }
  return @{ Named = $named; Quick = $quick }
}

function Test-CloudflaredService {
  $svc = Get-Service -Name 'cloudflared' -ErrorAction SilentlyContinue
  if (-not $svc) { return $false }
  # Service start type is set by the elevated install script, not here.
  if ($svc.Status -ne 'Running') {
    try { Start-Service -Name 'cloudflared' -ErrorAction SilentlyContinue } catch {}
    Start-Sleep -Seconds 2
    $svc = Get-Service -Name 'cloudflared' -ErrorAction SilentlyContinue
  }
  return ($svc -and $svc.Status -eq 'Running')
}

function Stop-AllCloudflared {
  # Prefer keeping Windows service; only kill console connectors.
  $svcPid = 0
  try {
    $svcPid = [int]((Get-CimInstance Win32_Service -Filter "Name='cloudflared'" -ErrorAction SilentlyContinue).ProcessId)
  } catch { $svcPid = 0 }
  Get-CimInstance Win32_Process -Filter "Name='cloudflared.exe'" -ErrorAction SilentlyContinue |
    ForEach-Object {
      if ($svcPid -gt 0 -and $_.ProcessId -eq $svcPid) { return }
      Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
    }
  Start-Sleep -Seconds 1
}

function Update-WorkerOrigin([string]$Origin) {
  $origin = $Origin.TrimEnd('/')
  Set-Content -Path $UrlFile -Value $origin -NoNewline
  Write-Step ("Worker FARM_ORIGIN -> {0}" -f $origin)
  if (-not ((Test-Path $Node) -and (Test-Path $Wrangler) -and (Test-Path $DeployDir))) {
    Write-Step 'WARN: wrangler missing — Worker not updated'
    return $false
  }
  $toml = @(
    'name = "egg-system"',
    'main = "src/worker.js"',
    'compatibility_date = "2026-10-01"',
    'workers_dev = true',
    '',
    '[assets]',
    'directory = "../../build/web"',
    'binding = "ASSETS"',
    'not_found_handling = "single-page-application"',
    'html_handling = "auto-trailing-slash"',
    'run_worker_first = true',
    '',
    '[vars]',
    ('FARM_ORIGIN = "{0}"' -f $origin),
    ('LIVE_WATCH_URL = "{0}/watch"' -f $origin)
  ) -join "`r`n"
  Set-Content -Path (Join-Path $DeployDir 'wrangler.toml') -Value $toml -Encoding ascii
  Push-Location $DeployDir
  try {
    & $Node $Wrangler deploy 2>&1 | Out-Host
  } finally {
    Pop-Location
  }
  Start-Sleep -Seconds 4
  for ($i = 0; $i -lt 12; $i++) {
    if (Test-HttpOk $WorkerHealth 12) {
      Write-Step 'Worker /health OK (proxied through named tunnel)'
      return $true
    }
    Start-Sleep -Seconds 3
  }
  Write-Step 'WARN: Worker deploy done but /health not 200 yet'
  return $false
}

if (-not (Test-HttpOk $LocalUrl 3)) {
  Write-Step 'Backend not ready — starting detection engine first...'
  $BackendPs = Join-Path $Root 'start-egg-backend.ps1'
  if (Test-Path $BackendPs) {
    & powershell -NoProfile -ExecutionPolicy Bypass -File $BackendPs
  }
  $ready = $false
  for ($i = 0; $i -lt 90; $i++) {
    if (Test-HttpOk $LocalUrl 3) { $ready = $true; break }
    if (($i % 10) -eq 0) { Write-Step ("waiting backend /health... {0}" -f $i) }
    Start-Sleep -Seconds 1
  }
  if (-not $ready) {
    Write-Step 'ERROR: backend still not ready at http://127.0.0.1:8000/health'
    Write-Step 'Run start-egg-farm.bat (starts backend + tunnel + Worker)'
    exit 1
  }
}
if (-not (Test-LocalStable)) {
  Write-Step 'ERROR: origin at http://127.0.0.1:8000 is not stable - refusing to attach tunnel'
  exit 1
}
Write-Step 'Origin stable - attaching tunnel'
if (-not (Test-Path $Cf)) {
  Write-Step ("ERROR: cloudflared.exe missing at {0}" -f $Cf)
  exit 1
}
if (-not (Test-Path $TokenFile)) {
  Write-Step 'ERROR: missing egg-farm-backend.token'
  exit 1
}

# Boot-time Windows service owns the named bridge when installed.
if (Test-CloudflaredService) {
  Write-Step 'Windows service cloudflared is Running — skipping console tunnel'
  Stop-AllCloudflared
  $namedOk = $false
  for ($i = 0; $i -lt 20; $i++) {
    if (Test-HttpOk ($Stable + '/health') 8) { $namedOk = $true; break }
    Write-Step ("waiting egg-farm.eggsorting.site/health (service)... {0}" -f $i)
    Start-Sleep -Seconds 2
  }
  if ($namedOk) {
    Write-Step 'Named tunnel UP via Windows service — bridge local :8000 <-> Cloudflare edge'
    Update-WorkerOrigin $Stable | Out-Null
    Write-Step ("API bridge: {0}  ->  http://127.0.0.1:8000" -f $Stable)
    exit 0
  }
  Write-Step 'WARN: service up but public health not 200 — falling back to console named tunnel'
}

Write-Step 'Stopping old console cloudflared processes (service left alone)...'
Stop-AllCloudflared

$token = (Get-Content $TokenFile -Raw).Trim()
if ([string]::IsNullOrWhiteSpace($token)) {
  Write-Step 'ERROR: egg-farm-backend.token is empty'
  exit 1
}

Remove-Item $NamedLog -Force -ErrorAction SilentlyContinue
Set-Content -Path $NamedLog -Value ("[{0}] named tunnel start`r`n" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss')) -Encoding UTF8

# Visible cloudflared console = live bridge output. Also keep a file log.
Write-Step 'Starting named tunnel egg-farm-backend (visible console)...'
Write-Step 'Tip: prefer boot-time service — deploy\cloudflare\install-tunnel-service.ps1'
Start-Process -FilePath 'cmd.exe' -ArgumentList @(
  '/k',
  ('title Egg Farm Named Tunnel (egg-farm-backend) & "{0}" tunnel --no-autoupdate --protocol http2 --edge-ip-version 4 --logfile "{1}" --loglevel info run --token "{2}"' -f $Cf, $NamedLog, $token)
) -WindowStyle Normal

$namedUp = $false
for ($i = 0; $i -lt 30; $i++) {
  Start-Sleep -Seconds 2
  $kind = Get-CloudflaredKind
  if ($kind.Named) { $namedUp = $true; break }
  Write-Step ("waiting named tunnel process... {0}" -f $i)
}
if (-not $namedUp) {
  Write-Step 'ERROR: named tunnel failed to start — check named-tunnel.log'
  if (Test-Path $NamedLog) { Get-Content $NamedLog -Tail 40 | Out-Host }
  exit 1
}
Write-Step 'Named tunnel UP — bridge local :8000 <-> Cloudflare edge'

$stableOk = $false
for ($i = 0; $i -lt 15; $i++) {
  if (Test-HttpOk ($Stable + '/health') 8) { $stableOk = $true; break }
  Write-Step ("probing egg-farm.eggsorting.site/health... {0}" -f $i)
  Start-Sleep -Seconds 2
}

if ($stableOk) {
  Write-Step ("Stable host OK: {0}" -f $Stable)
  Update-WorkerOrigin $Stable | Out-Null
  if (Test-HttpOk $WorkerOrigin 12) {
    $originJson = & curl.exe -4 -s --max-time 12 $WorkerOrigin 2>$null
    Write-Step ("Worker origin: {0}" -f $originJson)
  }
  Write-Step 'TUNNEL LIVE — named bridge only'
  Write-Step ("API bridge: {0}  ->  http://127.0.0.1:8000" -f $Stable)
  Write-Step 'UI / local relay: https://egg-system.paghasianjustine.workers.dev'
  exit 0
}

Write-Step 'egg-farm.eggsorting.site not reachable yet — starting quick tunnel fallback'
Remove-Item $TunnelLog -Force -ErrorAction SilentlyContinue
Set-Content -Path $TunnelLog -Value ("[{0}] quick tunnel start`r`n" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss')) -Encoding UTF8

Start-Process -FilePath 'cmd.exe' -ArgumentList @(
  '/k',
  ('title Egg Farm Quick Tunnel (fallback bridge) & "{0}" tunnel --url http://127.0.0.1:8000 --protocol http2 --edge-ip-version 4 --logfile "{1}" --loglevel info' -f $Cf, $TunnelLog)
) -WindowStyle Normal

$quickUrl = $null
for ($i = 0; $i -lt 90; $i++) {
  if (Test-Path $TunnelLog) {
    $m = Select-String -Path $TunnelLog -Pattern 'https://[a-z0-9-]+\.trycloudflare\.com' -AllMatches -ErrorAction SilentlyContinue |
      ForEach-Object { $_.Matches } | Select-Object -Last 1
    if ($m) { $quickUrl = $m.Value; break }
  }
  if (($i % 5) -eq 0) { Write-Step ("waiting quick tunnel URL... {0}s" -f $i) }
  Start-Sleep -Seconds 1
}
if (-not $quickUrl) {
  Write-Step 'ERROR: no quick tunnel URL'
  exit 1
}
Write-Step ("Quick tunnel: {0}" -f $quickUrl)

$tunOk = $false
for ($i = 0; $i -lt 60; $i++) {
  if (Test-HttpOk ($quickUrl.TrimEnd('/') + '/health') 10) { $tunOk = $true; break }
  if (($i % 5) -eq 0) { Write-Step ("waiting quick /health... {0}" -f $i) }
  Start-Sleep -Seconds 2
}
if (-not $tunOk) {
  Write-Step 'ERROR: quick tunnel /health failed'
  exit 1
}

Update-WorkerOrigin $quickUrl | Out-Null
Write-Step 'TUNNEL LIVE — named (dashboard) + quick (app bridge)'
Write-Step 'UI: https://egg-system.paghasianjustine.workers.dev'
Write-Step 'Keep the tunnel console window(s) open'
exit 0
