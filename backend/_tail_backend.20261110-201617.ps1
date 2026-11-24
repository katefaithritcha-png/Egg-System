$Host.UI.RawUI.WindowTitle = 'Egg Farm Backend (live logs)'
Write-Host 'Egg Farm backend live log'
Write-Host 'Out: C:\Egg System\backend\farm_boot.out.20261110-201617.log'
Write-Host 'Err: C:\Egg System\backend\farm_boot.err.20261110-201617.log'
Write-Host 'Leave this window open to watch detection output.'
Write-Host ''
$out = 'C:\Egg System\backend\farm_boot.out.20261110-201617.log'
$err = 'C:\Egg System\backend\farm_boot.err.20261110-201617.log'
# Wait until log files exist, then tail both.
while (-not (Test-Path -LiteralPath $out)) { Start-Sleep -Milliseconds 200 }
Get-Content -LiteralPath $out -Wait -Tail 80
