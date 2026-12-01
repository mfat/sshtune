# Build the Windows app folder, and with -Installer the NSIS installer, with
# -Portable a zip of the app folder. Adapted from SSH Pilot's build.ps1.
#
#   powershell -ExecutionPolicy Bypass -File packaging\windows\build.ps1 [-Installer] [-Portable] [-Python <python.exe>]
#
# Needs vendor\gtk (scripts\fetch-gtk.py) and PyInstaller in that Python,
# with the PyGObject and pycairo wheels from vendor\gtk\wheels. The result is
# build\windows\dist\sshtune\ with sshtune.exe and sshtune-cli.exe.

param([switch]$Installer, [switch]$Portable, [string]$Python = "python")

$ErrorActionPreference = "Stop"
$root = Resolve-Path (Join-Path $PSScriptRoot "..\..")
Set-Location $root
$env:PATH = "$root\vendor\gtk\bin;$env:PATH"

& $Python -m PyInstaller --noconfirm --clean `
    --distpath build\windows\dist --workpath build\windows\work `
    packaging\windows\sshtune.spec
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }

& $Python packaging\windows\verify_bundle.py build\windows\dist\sshtune
if ($LASTEXITCODE -ne 0) { throw "bundle verification failed" }

if ($Installer -or $Portable) {
    $version = & $Python -c "import sys; sys.path.insert(0, 'src'); from sshtune import __version__; print(__version__)"
    $machine = & $Python -c "import platform; print(platform.machine())"
    $arch = @{ "AMD64" = "x86_64"; "ARM64" = "arm64" }[$machine]
    if (-not $arch) { throw "unknown Windows architecture: $machine" }
}

if ($Installer) {
    $makensis = (Get-Command makensis.exe -ErrorAction SilentlyContinue).Source
    if (-not $makensis) { $makensis = "${env:ProgramFiles(x86)}\NSIS\makensis.exe" }
    if (-not (Test-Path $makensis)) { throw "NSIS (makensis.exe) is not installed" }
    # Absolute script path: makensis changes into the script's directory.
    & $makensis "/DVERSION=$version" "/DSOURCE=$root\build\windows\dist\sshtune" "/DOUTFILE=$root\build\windows\sshtune-$version-windows-$arch-setup.exe" "$PSScriptRoot\installer.nsi"
    if ($LASTEXITCODE -ne 0) { throw "makensis failed" }
}

if ($Portable) {
    # Unpack anywhere and run sshtune.exe: no shortcut, no registry entries.
    $zip = "$root\build\windows\sshtune-$version-windows-$arch-portable.zip"
    if (Test-Path $zip) { Remove-Item $zip }
    # tar (bsdtar), not Compress-Archive: PowerShell 5.1 writes backslashes.
    tar.exe -a -c -f $zip -C "$root\build\windows\dist" sshtune
    if ($LASTEXITCODE -ne 0) { throw "zipping the portable build failed" }
}
