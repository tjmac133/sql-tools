const { app, BrowserWindow, dialog } = require('electron');
const { execSync, spawn } = require('child_process');
const fs = require('fs');
const http = require('http');
const path = require('path');

const ENGINE_HOST = '127.0.0.1';
const ENGINE_PORT = 18765;
const ENGINE_URL = `http://${ENGINE_HOST}:${ENGINE_PORT}`;

let mainWindow = null;
let engineProc = null;

function resolveEngineLaunch() {
  const isWin = process.platform === 'win32';
  const binName = isWin ? 'sql-tools-engine.exe' : 'sql-tools-engine';

  // 1. Packaged app: bundled standalone PyInstaller sidecar in Resources/engine/
  if (app.isPackaged) {
    const packagedBin = path.join(process.resourcesPath, 'engine', binName);
    if (fs.existsSync(packagedBin)) {
      return { cmd: packagedBin, args: [] };
    }
  }

  // 2. Local pre-built standalone binary in src-tauri/binaries/
  const localBuilt = path.join(__dirname, '..', 'src-tauri', 'binaries', binName);
  if (fs.existsSync(localBuilt)) {
    return { cmd: localBuilt, args: [] };
  }

  // 3. Dev fallback: local Python venv
  const venvPy = isWin
    ? path.join(__dirname, '..', 'engine', '.venv', 'Scripts', 'python.exe')
    : path.join(__dirname, '..', 'engine', '.venv', 'bin', 'python3');
  const script = path.join(__dirname, '..', 'engine', 'run_server.py');
  if (fs.existsSync(venvPy)) {
    return { cmd: venvPy, args: [script] };
  }

  return { cmd: isWin ? 'python' : 'python3', args: [script] };
}

function cleanupStaleEngine() {
  try {
    if (process.platform === 'win32') {
      execSync('taskkill /F /IM sql-tools-engine.exe', { stdio: 'ignore' });
    } else {
      execSync('pkill -f sql-tools-engine', { stdio: 'ignore' });
    }
  } catch {
    // no stale engine running
  }
}

function startEngine() {
  cleanupStaleEngine();
  const { cmd, args } = resolveEngineLaunch();
  const dataDir = path.join(app.getPath('userData'), 'data');
  fs.mkdirSync(dataDir, { recursive: true });

  engineProc = spawn(cmd, args, {
    env: {
      ...process.env,
      SQL_TOOLS_HOST: ENGINE_HOST,
      SQL_TOOLS_PORT: String(ENGINE_PORT),
      SQL_TOOLS_DATA_DIR: dataDir,
    },
    stdio: ['ignore', 'pipe', 'pipe'],
    windowsHide: true,
  });

  engineProc.stderr?.on('data', (d) => {
    process.stderr.write(`[engine] ${d}`);
  });
}

function stopEngine() {
  if (engineProc && !engineProc.killed) {
    try {
      engineProc.kill();
    } catch {
      // ignore
    }
    engineProc = null;
  }
}

function waitForEngine(timeoutMs = 20000) {
  const deadline = Date.now() + timeoutMs;
  return new Promise((resolve) => {
    const poll = () => {
      const req = http.get(`${ENGINE_URL}/api/health`, (res) => {
        res.resume();
        if (res.statusCode === 200) return resolve(true);
        retry();
      });
      req.on('error', retry);
      req.setTimeout(1500, () => {
        req.destroy();
        retry();
      });
    };
    const retry = () => {
      if (Date.now() > deadline) return resolve(false);
      setTimeout(poll, 300);
    };
    poll();
  });
}

async function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1440,
    height: 900,
    minWidth: 1100,
    minHeight: 700,
    title: 'sql-tools — AI 数据库工作台',
    backgroundColor: '#020617',
    webPreferences: {
      preload: path.join(__dirname, 'preload.cjs'),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });

  const devUrl = process.env.SQL_TOOLS_DEV_URL;
  if (devUrl) {
    await mainWindow.loadURL(devUrl);
  } else {
    const indexHtml = path.join(__dirname, '..', 'dist', 'index.html');
    await mainWindow.loadFile(indexHtml);
  }

  mainWindow.on('closed', () => {
    mainWindow = null;
  });
}

app.whenReady().then(async () => {
  startEngine();
  const ready = await waitForEngine(45000);
  if (!ready) {
    dialog.showErrorBox(
      'sql-tools 引擎启动超时',
      '内置 Python 核心引擎未能及时就绪，请检查端口 18765 是否被占用。'
    );
  }
  await createWindow();

  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});

app.on('before-quit', () => {
  stopEngine();
});

app.on('window-all-closed', () => {
  stopEngine();
  if (process.platform !== 'darwin') app.quit();
});
