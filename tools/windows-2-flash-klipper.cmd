@echo off
setlocal
set "SELF=%~f0"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$t=[IO.File]::ReadAllText($env:SELF); Invoke-Expression $t.Substring($t.IndexOf('#POWER'+'SHELL'))"
echo.
pause
exit /b

#POWERSHELL
$ErrorActionPreference = 'Stop'

# Craftbot 3 IDEX Alpha: writes Klipper to a Pr3Dator v4.x board (ATSAM3X8E).
# It only works after you have erased the board yourself with the ERASE button.
$sha = '4D9A95345A31B1A499CDB1AD41F32FD368795F97161F86D1D40CD53CE754B3FB'

function Find-Loader {
    @(Get-CimInstance Win32_PnPEntity -ErrorAction SilentlyContinue |
        Where-Object { $_.PNPDeviceID -match 'VID_03EB&PID_6124' -and $_.Name -match '\((COM\d+)\)' } |
        ForEach-Object { [void]($_.Name -match '\((COM\d+)\)'); $Matches[1] })
}

# Asks the chip's loader for its identity register.
function Get-ChipId($port) {
    $s = New-Object IO.Ports.SerialPort $port, 115200
    $s.ReadTimeout = 2000; $s.WriteTimeout = 2000
    $s.Open()
    try {
        $s.Write('N#'); Start-Sleep -Milliseconds 200; $s.DiscardInBuffer()
        $s.Write('w400E0940,4#')
        $v = [long]0
        for ($i = 0; $i -lt 4; $i++) { $v += [long]$s.ReadByte() * [long][math]::Pow(256, $i) }
        return $v
    } finally { $s.Dispose() }
}

# 0x285E0A60 is the ATSAM3X8E; the last 5 bits are only the chip revision.
function Test-Chip([long]$id) { return (($id - ($id % 32)) -eq 0x285E0A60) }

function Main {
    $here = Split-Path $env:SELF
    $bossac = Join-Path $here 'bossac.exe'
    $image = Join-Path (Split-Path $here) 'firmware\klipper-craftbot3-sam3x8e.bin'
    foreach ($f in $bossac, $image) { if (-not (Test-Path $f)) { throw 'Files are missing. Right-click the zip, choose Extract All, and start this from the extracted folder.' } }
    if ((Get-FileHash -Algorithm SHA256 $image).Hash -ne $sha) { throw 'The firmware file is damaged. Download the zip again.' }

    Write-Host 'Craftbot 3 IDEX Alpha: write Klipper to the mainboard' -ForegroundColor Cyan
    Write-Host 'This is an ALPHA. The printer cannot print afterwards: the pins are not known yet.' -ForegroundColor Yellow
    Write-Host 'The touch screen will stop working while Klipper is on the board.' -ForegroundColor Yellow
    if ("$(Read-Host 'Have you already put the stock firmware back once with CraftPrint, as the guide asks? Type YES')".Trim() -cne 'YES') { throw 'Nothing was done. Do that first: it is your way back.' }
    if ("$(Read-Host 'Are the BED plug and both head cables unplugged from the mainboard? Type YES')".Trim() -cne 'YES') { throw 'Nothing was done. Switch off and unplug them first.' }

    $ports = @(Find-Loader)
    if ($ports.Count -eq 0) { throw 'The chip loader was not found. Erase the board with the ERASE button first (guide, step 4).' }
    if ($ports.Count -gt 1) { throw 'More than one loader was found. Connect only the Craftbot 3.' }
    $port = $ports[0]
    $id = Get-ChipId $port
    Write-Host ('Found a chip on {0}, id {1:X8}.' -f $port, $id)
    if (-not (Test-Chip $id)) { throw 'This is not an ATSAM3X8E, so this firmware does not fit. Nothing was written. Please report the id.' }

    if ("$(Read-Host 'The chip is right. Write Klipper now? Type YES')".Trim() -cne 'YES') { throw 'Stopped. Nothing was written.' }
    $ErrorActionPreference = 'Continue'
    $out = @(& $bossac -p $port -U -e -w -v -b -R $image 2>&1 | ForEach-Object { Write-Host "  $_"; "$_" })
    $code = $LASTEXITCODE
    $ErrorActionPreference = 'Stop'
    if ($code -ne 0 -or -not ($out -match 'Verify successful')) { throw 'Writing did not finish. The board can be written again: erase it and run this once more.' }
    Write-Host 'DONE. Switch the printer off, wait 10 seconds and switch it on again.' -ForegroundColor Green
}
if (-not $env:CB3_TEST) { try { Main } catch { Write-Host "STOPPED: $($_.Exception.Message)" -ForegroundColor Red } }
