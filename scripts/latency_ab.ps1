# A/B latency runs on live goggles with moving content on screen (Shramko Goggles Link, AGPL-3.0-or-later).
# Shows FFmpeg's 100 fps test picture full screen (closes itself), streams it to the goggles for
# -Frames frames per run and writes work/<name>.csv for scripts/latency_report.py.
#   powershell -File scripts\latency_ab.ps1 -Name ab-base -Frames 6000
#   powershell -File scripts\latency_ab.ps1 -Name ab-flv -Frames 6000 -SenderArgs '--capture-rate=240 --container=flv'
param(
    [Parameter(Mandatory)] [string] $Name,
    [int] $Frames = 6000,
    [string] $SenderArgs = '',
    [string] $Ffplay = 'platform-tools\ff9\ffplay.exe',
    [string] $At = '',         # 'left,top' of the monitor to show the picture on (borderless window); '' = main, full screen
    [int] $Rate = 100           # test picture frame rate (above the monitor rate = like an uncapped game)
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
New-Item -ItemType Directory -Force work | Out-Null
$seconds = [int]($Frames / 100) + 20
$where = @('-fs')
if ($At) { $x, $y = $At -split ','; $where = @('-noborder', '-alwaysontop', '-left', $x, '-top', $y, '-x', '1920', '-y', '1080') }
$play = Start-Process (Resolve-Path $Ffplay).Path -PassThru -ArgumentList (@(
    '-hide_banner', '-loglevel', 'error', '-autoexit') + $where + @('-f', 'lavfi',
    "testsrc2=size=1920x1080:rate=$($Rate):duration=$seconds"))
Start-Sleep -Seconds 2
try {
    & python -X utf8 eyepiece-pc\eyepiece_pc.py --quiet --frames $Frames --latency-log "work\$Name.csv" @($SenderArgs -split ' ' | Where-Object { $_ })
} finally {
    if (-not $play.HasExited) { $play.CloseMainWindow() | Out-Null }
}
python scripts\latency_report.py "work\$Name.csv"
