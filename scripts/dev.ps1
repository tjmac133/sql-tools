$ErrorActionPreference = "Stop"

$RootDir = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $RootDir

# Detect Python 3
$PythonCmd = $null
if (Get-Command py -ErrorAction SilentlyContinue) {
    $PythonCmd = @("py", "-3")
} elseif (Get-Command python -ErrorAction SilentlyContinue) {
    $PythonCmd = @("python")
} else {
    Write-Error "未检测到 Python 3，请先安装 Python 3.9+ 并勾选 Add to PATH。"
    exit 1
}

$VenvPython = Join-Path $RootDir "engine\.venv\Scripts\python.exe"
$VenvPip = Join-Path $RootDir "engine\.venv\Scripts\pip.exe"

if (-not (Test-Path $VenvPython)) {
    Write-Host "[sql-tools] Creating Python virtual environment..." -ForegroundColor Cyan
    if ($PythonCmd.Count -eq 2) {
        & $PythonCmd[0] $PythonCmd[1] -m venv engine\.venv
    } else {
        & $PythonCmd[0] -m venv engine\.venv
    }
    & $VenvPip install -r engine\requirements.txt
}

if (-not (Test-Path (Join-Path $RootDir "node_modules"))) {
    Write-Host "[sql-tools] Installing frontend dependencies..." -ForegroundColor Cyan
    npm install
}

Write-Host "[sql-tools] Starting Python core engine on http://127.0.0.1:18765 ..." -ForegroundColor Green
$EngineProc = Start-Process -FilePath $VenvPython -ArgumentList "engine\run_server.py" -NoNewWindow -PassThru

try {
    Start-Sleep -Seconds 2
    Write-Host "[sql-tools] Starting React workbench UI on http://localhost:5173 ..." -ForegroundColor Green
    npm run dev
} finally {
    if ($EngineProc -and -not $EngineProc.HasExited) {
        Write-Host "[sql-tools] Stopping core engine (PID=$($EngineProc.Id))..." -ForegroundColor Yellow
        Stop-Process -Id $EngineProc.Id -Force -ErrorAction SilentlyContinue
    }
}
