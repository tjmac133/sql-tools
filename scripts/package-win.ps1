$ErrorActionPreference = "Stop"

$RootDir = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $RootDir

Write-Host "[sql-tools] 1/4 Preparing Python virtual environment..." -ForegroundColor Cyan
if (-not (Test-Path "engine\.venv\Scripts\python.exe")) {
    python -m venv engine\.venv
}
& "engine\.venv\Scripts\pip.exe" install -r engine\requirements.txt

Write-Host "[sql-tools] 2/4 Building fast --onedir Windows Python engine..." -ForegroundColor Cyan
& "$RootDir\scripts\build-sidecar.ps1"

Write-Host "[sql-tools] 3/4 Installing frontend dependencies & building UI..." -ForegroundColor Cyan
npm install
npm run typecheck
npm run build

Write-Host "[sql-tools] 4/4 Packaging Windows NSIS installer & Portable .exe..." -ForegroundColor Green
$env:CSC_IDENTITY_AUTO_DISCOVERY = "false"
npx electron-builder --win

Write-Host "[sql-tools] Done! Installers are in: $RootDir\release\" -ForegroundColor Green
Get-ChildItem "$RootDir\release\*.exe" | Format-Table Name, Length, LastWriteTime
