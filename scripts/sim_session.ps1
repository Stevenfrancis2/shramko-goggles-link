# Stream a monitor to the goggles for -Minutes with latency logging, restarting the capture whenever
# it stops (a game changing screen mode). One CSV per capture run: work\<Name>-<n>.csv.
# Part of Shramko Goggles Link (AGPL-3.0-or-later).
param([string] $Name = 'sim', [int] $Minutes = 10, [string] $SenderArgs = '--display=1 --low-latency')
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$end = (Get-Date).AddMinutes($Minutes); $n = 0
while ((Get-Date) -lt $end) {
    $n++
    $left = [int](($end - (Get-Date)).TotalSeconds * 100)
    & python -X utf8 eyepiece-pc\eyepiece_pc.py --quiet --frames $left --latency-log "work\$Name-$n.csv" @($SenderArgs -split ' ' | Where-Object { $_ })
    Start-Sleep -Seconds 1
}
