'use strict';

/**
 * Decoupled Electron 3D Star Map Main Process.
 *
 * CRITICAL LIFECYCLE INVARIANT:
 * - This process NEVER spawns, manages, or terminates the Python llm-memory daemon.
 * - Closing this desktop window leaves the background daemon, WebUI, and all MCP/dsh
 *   clients completely unaffected.
 */

const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

function resolveDefaultDataDir() {
  const envDir = (process.env.LLM_MEMORY_DATA_DIR || '').trim();
  if (envDir) return path.resolve(envDir);
  if (process.platform === 'win32') {
    const base = (process.env.LOCALAPPDATA || '').trim() || path.join(os.homedir(), 'AppData', 'Local');
    return path.join(base, 'llm-memory');
  }
  if (process.platform === 'darwin') {
    return path.join(os.homedir(), 'Library', 'Application Support', 'llm-memory');
  }
  const xdg = (process.env.XDG_DATA_HOME || '').trim() || path.join(os.homedir(), '.local', 'share');
  return path.join(xdg, 'llm-memory');
}

function parseCliArgs(argv) {
  const out = { origin: '', token: '', tokenFile: '', dataDir: '' };
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if ((arg === '--origin' || arg === '--hub') && argv[i + 1]) {
      out.origin = String(argv[++i]).trim();
    } else if (arg === '--token' && argv[i + 1]) {
      out.token = String(argv[++i]).trim();
    } else if (arg === '--token-file' && argv[i + 1]) {
      out.tokenFile = String(argv[++i]).trim();
    } else if (arg === '--data-dir' && argv[i + 1]) {
      out.dataDir = String(argv[++i]).trim();
    }
  }
  return out;
}

function readConnectionDefaults(argv) {
  const cli = parseCliArgs(argv || process.argv.slice(2));
  const dataDir = cli.dataDir ? path.resolve(cli.dataDir) : resolveDefaultDataDir();
  const connFile = path.join(dataDir, 'daemon_connection.json');

  let origin = cli.origin || (process.env.LLM_MEMORY_ORIGIN || '').trim() || 'http://127.0.0.1:8775';
  let token = cli.token || (process.env.LLM_MEMORY_TOKEN || '').trim();
  let tokenHint = '';

  if (fs.existsSync(connFile)) {
    try {
      const parsed = JSON.parse(fs.readFileSync(connFile, 'utf8'));
      if (!cli.origin && !process.env.LLM_MEMORY_ORIGIN && typeof parsed.origin === 'string' && parsed.origin) {
        origin = parsed.origin;
      }
      if (typeof parsed.token_path === 'string' && parsed.token_path) {
        tokenHint = parsed.token_path;
      }
    } catch {
      // Ignore malformed connection file; user can specify origin in UI.
    }
  }

  const candidateFile = cli.tokenFile || (tokenHint && !tokenHint.endsWith('.dpapi') ? tokenHint : '');
  if (!token && candidateFile && fs.existsSync(candidateFile)) {
    try {
      token = fs.readFileSync(candidateFile, 'utf8').trim();
    } catch {
      // Token may be DPAPI-encrypted or restricted; user can paste a reader/admin token in UI.
    }
  }

  return { origin, token, dataDir, connectionFile: connFile };
}

function start() {
  const { app, BrowserWindow, ipcMain } = require('electron');
  const initialConfig = readConnectionDefaults(process.argv.slice(2));

  ipcMain.handle('desktop3d:get-config', () => initialConfig);

  function createWindow() {
    const win = new BrowserWindow({
      width: 1360,
      height: 880,
      minWidth: 960,
      minHeight: 640,
      backgroundColor: '#0b1020',
      title: 'DSHMemory v2 · 3D Semantic Star Map',
      webPreferences: {
        preload: path.join(__dirname, 'preload.cjs'),
        contextIsolation: true,
        nodeIntegration: false,
        sandbox: true,
      },
    });
    win.loadFile(path.join(__dirname, 'index.html'));
  }

  app.whenReady().then(() => {
    createWindow();
    app.on('activate', () => {
      if (BrowserWindow.getAllWindows().length === 0) createWindow();
    });
  });

  // Closing the 3D viewer ONLY quits the viewer window — NEVER touches the daemon.
  app.on('window-all-closed', () => {
    if (process.platform !== 'darwin') app.quit();
  });
}

module.exports = {
  resolveDefaultDataDir,
  parseCliArgs,
  readConnectionDefaults,
  start,
};

if (require.main === module) {
  start();
}
