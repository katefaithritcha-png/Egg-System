#Requires -RunAsAdministrator
$ErrorActionPreference = "Continue"
Write-Host "Cleaning unused serial ports..." -ForegroundColor Cyan

# 1) Disable Bluetooth serial (COM6/COM7 junk)
Get-PnpDevice -Class Ports -EA SilentlyContinue | Where-Object {
  $_.FriendlyName -match "Bluetooth" -or $_.InstanceId -match "BTHENUM"
} | ForEach-Object {
  Write-Host "Disable BT: $($_.FriendlyName)"
  Disable-PnpDevice -InstanceId $_.InstanceId -Confirm:$false -EA SilentlyContinue
  pnputil /disable-device "$($_.InstanceId)" | Out-Null
}

# 2) Remove ghost / disconnected USB COM ports (Unknown = not plugged)
Get-PnpDevice -Class Ports -EA SilentlyContinue | Where-Object {
  $_.Status -eq "Unknown" -or $_.Status -eq "Error"
} | Where-Object {
  $_.FriendlyName -notmatch "Bluetooth"
} | ForEach-Object {
  Write-Host "Remove ghost: $($_.FriendlyName)"
  pnputil /remove-device "$($_.InstanceId)" | Out-Null
}

Start-Sleep 1
Write-Host "`nRemaining ports:" -ForegroundColor Green
Get-PnpDevice -Class Ports | Select-Object Status, FriendlyName | Format-Table -AutoSize
Write-Host "Arduino should only show the live USB port (COM8)."
pause
