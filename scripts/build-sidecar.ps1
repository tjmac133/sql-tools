$ErrorActionPreference = "Stop"

$RootDir = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $RootDir

$VenvPip = Join-Path $RootDir "engine\.venv\Scripts\pip.exe"
$PyInstaller = Join-Path $RootDir "engine\.venv\Scripts\pyinstaller.exe"

if (-not (Test-Path $PyInstaller)) {
    Write-Host "[sql-tools] Installing PyInstaller into engine\.venv ..." -ForegroundColor Cyan
    & $VenvPip install pyinstaller
}

Write-Host "[sql-tools] Building fast --onedir Windows engine bundle..." -ForegroundColor Green
if (Test-Path "src-tauri\binaries\sql-tools-engine") { Remove-Item -Recurse -Force "src-tauri\binaries\sql-tools-engine" }
& $PyInstaller `
    --onedir `
    --noconfirm `
    --noconsole `
    --name sql-tools-engine `
    --distpath src-tauri\binaries `
    --workpath engine\build `
    --specpath engine\build `
    --paths engine `
    --hidden-import app.main `
    --hidden-import uvicorn.logging `
    --hidden-import uvicorn.loops.auto `
    --hidden-import uvicorn.protocols.http.auto `
    --hidden-import uvicorn.lifespan.on `
    --collect-submodules sqlglot.dialects `
    --collect-submodules pg8000 `
    --collect-submodules pymysql `
    --collect-submodules oracledb `
    --collect-submodules pymongo `
    --collect-submodules redis `
    engine\run_server.py

Write-Host "[sql-tools] Built sidecar: src-tauri\binaries\sql-tools-engine.exe" -ForegroundColor Green
