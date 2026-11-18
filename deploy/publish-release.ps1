# Build Flutter web + Android APK, publish version.json, deploy Worker.
# Each run auto-bumps the Android versionCode so installed apps can OTA-update.
#
# Usage (from repo root or anywhere):
#   powershell -ExecutionPolicy Bypass -File "deploy\publish-release.ps1"

$ErrorActionPreference = 'Stop'
$deployDir = $PSScriptRoot
$cloudflareDir = Join-Path $deployDir 'cloudflare'
$root = Resolve-Path (Join-Path $deployDir '..')
$releases = Join-Path $root 'releases'
$node = 'C:\Program Files\NodeJS\node.exe'
$wrangler = Join-Path $cloudflareDir 'node_modules\wrangler\bin\wrangler.js'
$pubspec = Join-Path $root 'pubspec.yaml'

if (-not (Test-Path $node)) { throw "Node not found at $node" }
if (-not (Test-Path $wrangler)) {
  throw 'Wrangler missing - run npm install in deploy\cloudflare first.'
}

New-Item -ItemType Directory -Force -Path $releases | Out-Null

# --- bump versionCode in pubspec.yaml (keeps versionName, ++build) ---
$raw = Get-Content -Raw -Path $pubspec
if ($raw -notmatch '(?m)^version:\s*([0-9]+\.[0-9]+\.[0-9]+)\+(\d+)\s*$') {
  throw 'Could not parse pubspec.yaml version: name+code'
}
$versionName = $Matches[1]
$versionCode = [int]$Matches[2] + 1
$raw = [regex]::Replace(
  $raw,
  '(?m)^version:\s*[0-9]+\.[0-9]+\.[0-9]+\+\d+\s*$',
  "version: $versionName+$versionCode"
)
Set-Content -Path $pubspec -Value $raw -NoNewline
Write-Host ("Version -> {0}+{1}" -f $versionName, $versionCode)

Set-Location $root

# Use the real user Gradle home (avoids Cursor sandbox temp + disk blowups).
$env:GRADLE_USER_HOME = Join-Path $env:USERPROFILE '.gradle'
New-Item -ItemType Directory -Force -Path $env:GRADLE_USER_HOME | Out-Null
$env:GRADLE_OPTS = '-Dorg.gradle.daemon=false'

Write-Host 'Building Android APK (release)...'
flutter build apk --release --build-name=$versionName --build-number=$versionCode
if ($LASTEXITCODE -ne 0) { throw 'flutter build apk failed' }

$apkSrc = Join-Path $root 'build\app\outputs\flutter-apk\app-release.apk'
if (-not (Test-Path $apkSrc)) { throw "APK missing: $apkSrc" }
Copy-Item $apkSrc (Join-Path $releases 'smartsort.apk') -Force

$releasedAt = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
$versionObj = [ordered]@{
  versionName   = $versionName
  versionCode   = $versionCode
  apkPath       = '/downloads/smartsort.apk'
  apkUrl        = 'https://egg-farm.eggsorting.site/downloads/smartsort.apk'
  apkUrlWorker  = 'https://egg-system.paghasianjustine.workers.dev/downloads/smartsort.apk'
  downloadPage  = 'https://egg-system.paghasianjustine.workers.dev/downloads'
  releasedAt    = $releasedAt
  changelog     = 'Latest SMARTSORT farm build (auth, SMS OTP, live updates).'
}
$versionJson = $versionObj | ConvertTo-Json -Depth 4
Set-Content -Path (Join-Path $releases 'version.json') -Value $versionJson -Encoding utf8

Write-Host 'Building Flutter web...'
flutter build web --release --base-href / --no-wasm-dry-run --no-web-resources-cdn
if ($LASTEXITCODE -ne 0) { throw 'flutter build web failed' }

$patch = Join-Path $cloudflareDir 'patch-web-bootstrap.ps1'
if (Test-Path $patch) {
  & $patch
}

$indexSrc = Join-Path $root 'web\index.html'
$indexDst = Join-Path $root 'build\web\index.html'
$indexHtml = Get-Content -Raw -Path $indexSrc
$indexHtml = $indexHtml -replace '\$FLUTTER_BASE_HREF', '/'
Set-Content -Path $indexDst -Value $indexHtml -NoNewline

# Mirror version.json into web assets (Worker can serve metadata even if APK is proxied).
$webDownloads = Join-Path $root 'build\web\downloads'
New-Item -ItemType Directory -Force -Path $webDownloads | Out-Null
Set-Content -Path (Join-Path $webDownloads 'version.json') -Value $versionJson -Encoding utf8
Set-Content -Path (Join-Path $webDownloads 'index.html') -Value @"
<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>SMARTSORT Android</title></head>
<body style="font-family:sans-serif;background:#1A120C;color:#F7F3EA;padding:2rem;max-width:420px;margin:auto">
<h1 style="color:#E8B84A">SMARTSORT</h1>
<p>Android app version <b>$versionName</b> ($versionCode)</p>
<p><a style="color:#E8B84A;font-size:1.2rem" href="https://egg-farm.eggsorting.site/downloads/smartsort.apk">Download APK</a></p>
<p style="color:#C8BBA8;font-size:0.9rem">Installed apps check for updates automatically.</p>
</body></html>
"@ -Encoding utf8

Set-Location $cloudflareDir
Write-Host 'Deploying Cloudflare Worker...'
& $node $wrangler deploy
if ($LASTEXITCODE -ne 0) { throw 'wrangler deploy failed' }

Write-Host '----------------------------------------'
Write-Host ("Published SMARTSORT {0}+{1}" -f $versionName, $versionCode)
Write-Host 'Download page: https://egg-system.paghasianjustine.workers.dev/downloads'
Write-Host 'APK:           https://egg-farm.eggsorting.site/downloads/smartsort.apk'
Write-Host '----------------------------------------'
