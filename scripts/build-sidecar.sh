#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT_DIR"

if [ ! -x "engine/.venv/bin/pyinstaller" ]; then
  echo "[sql-tools] Installing PyInstaller into engine/.venv ..."
  engine/.venv/bin/pip install pyinstaller
fi

echo "[sql-tools] Building fast --onedir macOS engine bundle..."
rm -rf "$ROOT_DIR/src-tauri/binaries/sql-tools-engine"
export PYINSTALLER_CONFIG_DIR="$ROOT_DIR/engine/build/pyi_cache"
engine/.venv/bin/pyinstaller \
  --onedir \
  --noconfirm \
  --name sql-tools-engine \
  --distpath src-tauri/binaries \
  --workpath engine/build \
  --specpath engine/build \
  --paths engine \
  --hidden-import app.main \
  --hidden-import uvicorn.logging \
  --hidden-import uvicorn.loops.auto \
  --hidden-import uvicorn.protocols.http.auto \
  --hidden-import uvicorn.lifespan.on \
  --collect-submodules sqlglot.dialects \
  --collect-submodules pg8000 \
  --collect-submodules pymysql \
  --collect-submodules oracledb \
  --collect-submodules pymongo \
  --collect-submodules redis \
  engine/run_server.py

echo "[sql-tools] Built sidecar: src-tauri/binaries/sql-tools-engine"
