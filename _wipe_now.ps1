$ErrorActionPreference = 'Continue'
$log = 'c:\Egg System\_wipe_log.txt'
function L($m) {
  $line = "$(Get-Date -Format 'HH:mm:ss') $m"
  Add-Content -LiteralPath $log -Value $line -Encoding UTF8
}
'' | Set-Content -LiteralPath $log -Encoding UTF8
L '=== wipe_now start ==='

# 1) runs
if (Test-Path -LiteralPath 'c:\Egg System\runs') {
  L 'removing runs'
  cmd /c 'rmdir /s /q "c:\Egg System\runs"'
  L "runs_exists=$(Test-Path -LiteralPath 'c:\Egg System\runs')"
} else {
  L 'runs already gone'
}

# 2) dataset files (skip locked clean_00221.jpg in train if needed)
$root = 'c:\Egg System\datasets\egg_combined'
$deleted = 0
$failed = 0
$locked = @()
if (Test-Path -LiteralPath $root) {
  L 'removing egg_combined files'
  Get-ChildItem -LiteralPath $root -Recurse -File -Force -ErrorAction SilentlyContinue | ForEach-Object {
    try {
      [System.IO.File]::Delete($_.FullName)
      $script:deleted++
      if ($script:deleted % 500 -eq 0) { L "  deleted=$script:deleted" }
    } catch {
      $script:failed++
      $script:locked += $_.FullName
      if ($script:failed -le 20) { L "  FAIL $($_.Name)" }
    }
  }
  L "file_pass deleted=$deleted failed=$failed"

  # remove empty dirs bottom-up
  Get-ChildItem -LiteralPath $root -Recurse -Directory -Force -ErrorAction SilentlyContinue |
    Sort-Object { $_.FullName.Length } -Descending |
    ForEach-Object {
      try { $_.Delete() } catch {}
    }
  try { Remove-Item -LiteralPath $root -Force -Recurse -ErrorAction SilentlyContinue } catch {}
  L "egg_combined_exists=$(Test-Path -LiteralPath $root)"
  if (Test-Path -LiteralPath $root) {
    $left = @(Get-ChildItem -LiteralPath $root -Recurse -File -Force -ErrorAction SilentlyContinue)
    L "remaining_files=$($left.Count)"
    $left | Select-Object -First 20 | ForEach-Object { L "  LEFT $($_.FullName)" }
  }
} else {
  L 'egg_combined already gone'
}

# empty parents
foreach ($p in @('c:\Egg System\datasets', 'c:\Egg System\runs')) {
  if ((Test-Path -LiteralPath $p) -and -not (Get-ChildItem -LiteralPath $p -Force -ErrorAction SilentlyContinue)) {
    Remove-Item -LiteralPath $p -Force -ErrorAction SilentlyContinue
    L "removed empty $p"
  }
}

# verify live models untouched
$models = Get-ChildItem 'c:\Egg System\models' -Force | ForEach-Object { $_.Name }
L "models=$($models -join ',')"
$live = 'c:\Egg System\models\egg_quality_detection.tflite'
L "live_exists=$(Test-Path -LiteralPath $live)"
if (Test-Path -LiteralPath $live) {
  $h = (Get-FileHash -LiteralPath $live -Algorithm SHA256).Hash
  L "live_sha=$h"
}
L '=== wipe_now end ==='
'ok' | Set-Content -LiteralPath 'c:\Egg System\_wipe_done.flag' -Encoding UTF8
