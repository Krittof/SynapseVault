/**
 * Decoupled Renderer bootstrap for DSHMemory v2 3D Semantic Star Map.
 */

import { ApiClient, setDefaultApiClient } from './api-client.js';
import { mountMemorySpace3D } from './vendor/memory-space-3d.js';

const originInput = document.getElementById('origin-input');
const tokenInput = document.getElementById('token-input');
const scopeInput = document.getElementById('scope-input');
const form = document.getElementById('connect-form');
const themeBtn = document.getElementById('theme-btn');
const badge = document.getElementById('conn-badge');
const panel = document.getElementById('space3d-panel');

let client = null;
let controller = null;

function setBadge(text, cls) {
  badge.textContent = text;
  badge.className = 'd3d-badge' + (cls ? ` ${cls}` : '');
}

async function connectAndRender() {
  const origin = originInput.value.trim();
  const token = tokenInput.value.trim();
  const scope = scopeInput.value.trim() || '*';
  try {
    client = new ApiClient(origin, token);
    setDefaultApiClient(client);
  } catch (err) {
    setBadge(err.message, 'err');
    return;
  }

  setBadge('Connecting...', '');
  try {
    const status = await client.getStatus();
    const tier = status.embedding && status.embedding.active_tier ? status.embedding.active_tier : 'tier0';
    setBadge(`Connected · v${status.version || '2'} · ${tier}`, 'ok');
  } catch (err) {
    setBadge(`Error: ${err.message}`, 'err');
    return;
  }

  const loader = async (payload, signal) => {
    const req = Object.assign({}, payload || {});
    if (scope && scope !== '*') req.scope = scope;
    return client.fetchGraph3D(req, signal);
  };

  if (controller) {
    controller.destroy();
    controller = null;
  }
  controller = mountMemorySpace3D(panel, {
    loader,
    apiPath: '/api/visualize/3d',
  });
}

form.addEventListener('submit', (ev) => {
  ev.preventDefault();
  connectAndRender();
});

themeBtn.addEventListener('click', () => {
  const cur = document.documentElement.getAttribute('data-theme') || 'dark';
  document.documentElement.setAttribute('data-theme', cur === 'dark' ? 'light' : 'dark');
});

async function init() {
  let cfg = { origin: 'http://127.0.0.1:8775', token: '' };
  if (window.desktop3dBridge && typeof window.desktop3dBridge.getInitialConfig === 'function') {
    try {
      cfg = Object.assign(cfg, await window.desktop3dBridge.getInitialConfig());
    } catch {
      // Fallback to defaults
    }
  }
  originInput.value = cfg.origin || 'http://127.0.0.1:8775';
  tokenInput.value = cfg.token || '';
  if (originInput.value && tokenInput.value) {
    await connectAndRender();
  } else {
    setBadge('Enter Token & Click Connect', '');
  }
}

init();
