#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT_DIR"

# Auto-detect Node >= 18 (checking nvm if default node is older)
if command -v node >/dev/null 2>&1; then
  NODE_MAJOR="$(node -p 'process.versions.node.split(".")[0]' 2>/dev/null || echo 0)"
else
  NODE_MAJOR=0
fi

if [ "$NODE_MAJOR" -lt 18 ] && [ -d "$HOME/.nvm/versions/node" ]; then
  BEST_NODE_DIR="$(ls -d "$HOME/.nvm/versions/node"/v18* "$HOME/.nvm/versions/node"/v20* "$HOME/.nvm/versions/node"/v22* 2>/dev/null | sort -V | tail -n 1 || true)"
  if [ -n "$BEST_NODE_DIR" ]; then
    export PATH="$BEST_NODE_DIR/bin:$PATH"
  fi
fi

PYTHON_BIN="${PYTHON_BIN:-$(command -v python3 || echo /usr/bin/python3)}"

if [ ! -d "engine/.venv" ]; then
  echo "[sql-tools] Creating Python virtual environment using $PYTHON_BIN ..."
  "$PYTHON_BIN" -m venv engine/.venv
  engine/.venv/bin/pip install -r engine/requirements.txt
fi

if [ ! -d "node_modules" ]; then
  echo "[sql-tools] Installing frontend dependencies..."
  npm install
fi

echo "[sql-tools] Starting Python core engine on http://127.0.0.1:18765 ..."
engine/.venv/bin/python engine/run_server.py &
ENGINE_PID=$!

cleanup() {
  echo "[sql-tools] Stopping core engine (PID=$ENGINE_PID)..."
  kill "$ENGINE_PID" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

sleep 1
echo "[sql-tools] Starting React workbench UI on http://localhost:5173 ..."
npm run dev
