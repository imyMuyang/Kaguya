# Build Kaguya as an onedir bundle (windowless) with PyInstaller.
# onedir is required: onefile + --noconsole pops a modal "Failed to remove
# temporary directory" warning on exit that cannot be disabled.
# Usage: powershell -ExecutionPolicy Bypass -File tools/build.ps1

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$src = Join-Path $root "src"

# PyInstaller writes build/, dist/ and the .spec relative to the current
# directory, so anchor it to the repo regardless of where the script was
# launched from.
Set-Location $root

Write-Host "Ensuring PyInstaller is available..."
# The default `python` is 3.13 without pystray; the project builds with 3.14.
py -3.14 -m pip install --quiet --upgrade pyinstaller

# Dist path is disposable: PyInstaller wipes it on each build, and the
# sandbox may confirm bulk deletes. Build into a fresh timestamped folder,
# then copy only the exe and _internal into the deploy dir (config kept).
$distDir = Join-Path $root ("dist\Kaguya-" + (Get-Date -Format "yyyyMMdd-HHmmss"))

py -3.14 -m PyInstaller `
  --noconfirm `
  --onedir `
  --noconsole `
  --name Kaguya `
  --distpath "$distDir" `
  --paths "$src" `
  --collect-all pystray `
  --add-data "$root\config.toml;." `
  --add-binary "$root\vendor\SetDpi.exe;." `
  "$src\kaguya\__main__.py"

Write-Host "Build complete: $distDir\Kaguya.exe (+ _internal\)"