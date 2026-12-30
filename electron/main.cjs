const { app, BrowserWindow, Menu, dialog, ipcMain } = require('electron');
const { execSync, spawn } = require('child_process');
const fs = require('fs');
const http = require('http');
const path = require('path');

const ENGINE_HOST = '127.0.0.1';
const ENGINE_PORT = 18765;
const ENGINE_URL = `http://${ENGINE_HOST}:${ENGINE_PORT}`;

let mainWindow = null;
let engineProc = null;
let isQuitting = false;

function resolveEngineLaunch() {
  const isWin = process.platform === 'win32';
  const binName = isWin ? 'sql-tools-engine.exe' : 'sql-tools-engine';

  // 1. Packaged app: prefer fast --onedir bundle, fallback to --onefile binary
  if (app.isPackaged) {
    const packagedOnedir = path.join(process.resourcesPath, 'engine', 'sql-tools-engine', binName);
    if (fs.existsSync(packagedOnedir)) {
      return { cmd: packagedOnedir, args: [] };
    }
    const packagedOnefile = path.join(process.resourcesPath, 'engine', binName);
    if (fs.existsSync(packagedOnefile) && fs.statSync(packagedOnefile).isFile()) {
      return { cmd: packagedOnefile, args: [] };
    }
  }

  // 2. Local pre-built bundle in src-tauri/binaries/
  const localOnedir = path.join(__dirname, '..', 'src-tauri', 'binaries', 'sql-tools-engine', binName);
  if (fs.existsSync(localOnedir)) {
    return { cmd: localOnedir, args: [] };
  }
  const localBuilt = path.join(__dirname, '..', 'src-tauri', 'binaries', binName);
  if (fs.existsSync(localBuilt) && fs.statSync(localBuilt).isFile()) {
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
  if (process.platform === 'win32') {
    cleanupStaleEngine();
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
    minWidth: 900,
    minHeight: 620,
    title: 'sql-tools — AI 数据库工作台',
    backgroundColor: '#020617',
    webPreferences: {
      preload: path.join(__dirname, 'preload.cjs'),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });

  mainWindow.webContents.on('context-menu', (_event, params) => {
    const hasSelection = Boolean(params.selectionText && params.selectionText.trim());
    if (!hasSelection && !params.isEditable) return;

    const template = [];
    if (params.isEditable) {
      template.push({ label: '剪切', role: 'cut', enabled: params.editFlags.canCut });
    }
    if (hasSelection || params.isEditable) {
      template.push({ label: '复制', role: 'copy', enabled: params.editFlags.canCopy });
    }
    if (params.isEditable) {
      template.push({ label: '粘贴', role: 'paste', enabled: params.editFlags.canPaste });
      template.push({ type: 'separator' });
      template.push({ label: '全选', role: 'selectAll', enabled: params.editFlags.canSelectAll });
    }
    if (template.length > 0) {
      Menu.buildFromTemplate(template).popup({ window: mainWindow });
    }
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
  // Start backend engine and show the window IMMEDIATELY (zero splash blocking!)
  startEngine();
  await createWindow();

  waitForEngine(30000).then((ready) => {
    if (!ready && mainWindow && !mainWindow.isDestroyed()) {
      dialog.showErrorBox(
        'sql-tools 引擎启动超时',
        '内置 Python 核心引擎未能及时就绪，请检查端口 18765 是否被占用。'
      );
    }
  });

  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});

ipcMain.handle('dialog:pickDirectory', async (_event, defaultPath) => {
  const res = await dialog.showOpenDialog(mainWindow || undefined, {
    title: '选择同步目录（例如百度网盘同步空间文件夹）',
    defaultPath: defaultPath || undefined,
    properties: ['openDirectory', 'createDirectory'],
  });
  if (res.canceled || !res.filePaths || res.filePaths.length === 0) return null;
  return res.filePaths[0];
});

function triggerAutoExitSync(timeoutMs = 1800) {
  return new Promise((resolve) => {
    const req = http.request(
      `${ENGINE_URL}/api/sync/auto-exit`,
      { method: 'POST', headers: { 'Content-Type': 'application/json' } },
      (res) => {
        res.resume();
        res.on('end', resolve);
      }
    );
    req.on('error', resolve);
    req.setTimeout(timeoutMs, () => {
      req.destroy();
      resolve();
    });
    req.end();
  });
}

app.on('before-quit', (e) => {
  if (!isQuitting && engineProc && !engineProc.killed) {
    e.preventDefault();
    isQuitting = true;
    triggerAutoExitSync(1800).finally(() => {
      stopEngine();
      app.quit();
    });
    return;
  }
  stopEngine();
});

app.on('window-all-closed', () => {
  stopEngine();
  if (process.platform !== 'darwin') app.quit();
});
