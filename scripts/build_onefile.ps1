# Build the single-file installer installer-out\onefile-dist\ShramkoGogglesLink-SteFPV-Setup-<version>.exe.
# ASCII only. Run from anywhere:
#   powershell -ExecutionPolicy Bypass -File scripts\build_onefile.ps1
# The version comes from __version__ in shramko_goggles_link.py and ends up in the file name,
# in the file properties and in the first line the program prints.
# Needs Python 3.11 with PyInstaller 6.x, pyusb and Pillow (set SHRAMKO_PY to pick the interpreter),
# goggles-mods\dist built by goggles-mods\build.sh, and the programs named in packaging\*.spec.
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$py = $env:SHRAMKO_PY
if (-not $py) { $py = 'python' }
$m = Select-String -Path (Join-Path $root 'shramko_goggles_link.py') -Pattern "^__version__ = '(\d+\.\d+\.\d+)'"
if (-not $m) { throw 'no __version__ in shramko_goggles_link.py' }
$ver = $m.Matches[0].Groups[1].Value
$ico = Join-Path $root 'packaging\icon\shramko-goggles-link.ico'
if (-not (Test-Path $ico)) {
    & $py (Join-Path $root 'packaging\icon\make_icon.py')
    if ($LASTEXITCODE -ne 0) { throw 'the icon could not be drawn' }
}
& $py -m PyInstaller --noconfirm --clean `
    --distpath (Join-Path $root 'installer-out\onefile-dist') `
    --workpath (Join-Path $root 'installer-out\onefile-build') `
    (Join-Path $root 'packaging\ShramkoGogglesLink-Setup.spec')
if ($LASTEXITCODE -ne 0) { throw ('PyInstaller failed with code {0}' -f $LASTEXITCODE) }
$exe = Join-Path $root ('installer-out\onefile-dist\ShramkoGogglesLink-SteFPV-Setup-{0}.exe' -f $ver)
if (-not (Test-Path $exe)) { throw ('expected {0}' -f $exe) }
$hash = (Get-FileHash -Algorithm SHA256 $exe).Hash.ToLower()
Write-Host ('built {0} ({1} bytes)' -f $exe, (Get-Item $exe).Length)
Write-Host ('version {0}' -f $ver)
Write-Host ('SHA256 {0}' -f $hash)
