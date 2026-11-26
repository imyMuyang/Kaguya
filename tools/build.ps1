# Build Kaguya as an onedir bundle (windowless) with PyInstaller.
# onedir is required: onefile + --noconsole pops a modal "Failed to remove
# temporary directory" warning on exit that cannot be disabled.
# Usage: powershell -ExecutionPolicy Bypass -File tools/build.ps1

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$src = Join-Path $root "src"

Write-Host "Ensuring PyInstaller is available..."
python -m pip install --quiet --upgrade pyinstaller

python -m PyInstaller `
  --noconfirm `
  --onedir `
  --noconsole `
  --name Kaguya `
  --paths "$src" `
  --collect-all pystray `
  --add-data "$root\config.toml;." `
  --add-binary "$root\vendor\SetDpi.exe;." `
  "$src\kaguya\__main__.py"

Write-Host "Build complete: $root\dist\Kaguya\Kaguya.exe (+ _internal\)"