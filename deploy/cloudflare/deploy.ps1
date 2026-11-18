# Web-only deploy. For Android APK + OTA version bump, use publish-release.ps1.
# Uses Program Files Node so Firebase's PATH shim does not hijack wrangler.

$ErrorActionPreference = "Stop"
$root = Resolve-Path (Join-Path $PSScriptRoot "..\..")
$node = "C:\Program Files\NodeJS\node.exe"
$wrangler = Join-Path $PSScriptRoot "node_modules\wrangler\bin\wrangler.js"

if (-not (Test-Path $node)) {
  throw "Node not found at $node"
}
if (-not (Test-Path $wrangler)) {
  throw "Wrangler missing - run npm install in deploy\cloudflare first."
}

Set-Location $root
flutter build web --release --base-href / --no-wasm-dry-run --no-web-resources-cdn
if ($LASTEXITCODE -ne 0) { throw "flutter build failed" }

& (Join-Path $PSScriptRoot "patch-web-bootstrap.ps1")

# Keep SW/cache purge in shipped index.html (flutter rebuild overwrites build/web/index.html).
$indexSrc = Join-Path $root "web\index.html"
$indexDst = Join-Path $root "build\web\index.html"
$indexHtml = Get-Content -Raw -Path $indexSrc
$indexHtml = $indexHtml -replace '\$FLUTTER_BASE_HREF', '/'
Set-Content -Path $indexDst -Value $indexHtml -NoNewline

# Keep download landing page in sync when a release already exists.
$releasesVersion = Join-Path $root 'releases\version.json'
$webDownloads = Join-Path $root 'build\web\downloads'
if (Test-Path $releasesVersion) {
  New-Item -ItemType Directory -Force -Path $webDownloads | Out-Null
  Copy-Item $releasesVersion (Join-Path $webDownloads 'version.json') -Force
}

Set-Location $PSScriptRoot
& $node $wrangler deploy
Write-Host 'Tip: run deploy\publish-release.ps1 to bump version + publish Android APK OTA.'
