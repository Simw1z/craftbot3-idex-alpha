@echo off
setlocal
set "SELF=%~f0"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$t=[IO.File]::ReadAllText($env:SELF); Invoke-Expression $t.Substring($t.IndexOf('#POWER'+'SHELL'))"
echo.
pause
exit /b

#POWERSHELL
$ErrorActionPreference = 'Stop'

# Craftbot 3 IDEX Alpha: read-only check. It lists the USB name of the printer.
# It sends nothing to the printer and changes nothing.
$report = Join-Path ([Environment]::GetFolderPath('Desktop')) 'craftbot3-usb-report.txt'
$names = @{ '04D8:000A' = 'the name Craftbot firmware uses on the Flow, so probably the stock firmware'
            '03EB:6124' = 'the chip loader (the board is erased and ready to be flashed)'
            '1D50:614E' = 'Klipper is running' }
Write-Host 'Craftbot 3 IDEX Alpha: USB check (read only)' -ForegroundColor Cyan
Write-Host 'Unplug the printer''s USB cable, then press Enter.'; [void](Read-Host)
function Get-Usb { @(Get-CimInstance Win32_PnPEntity | Where-Object { $_.PNPDeviceID -match '^USB\\VID_' } | Select-Object -ExpandProperty PNPDeviceID) }
$before = Get-Usb
Write-Host 'Plug the USB cable in, switch the printer on, wait 15 seconds, then press Enter.'; [void](Read-Host)
$new = @(Get-Usb | Where-Object { $before -notcontains $_ })
$lines = @('Craftbot 3 IDEX Alpha USB report')
if (-not $new) { $lines += 'Nothing new was found. Try another cable or USB port.' }
foreach ($id in $new) {
    if ($id -match 'VID_([0-9A-F]{4})&PID_([0-9A-F]{4})') {
        $key = "$($Matches[1]):$($Matches[2])"
        $what = $names[$key]; if (-not $what) { $what = 'unknown, please report it' }
        $lines += "$key  $what"
    }
}
$lines | ForEach-Object { Write-Host $_ }
$lines | Set-Content $report
Write-Host "Saved: $report" -ForegroundColor Green
