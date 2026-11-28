/**
 * Shared ApiClient(baseUrl, token), i18n helper, and `?` help popover utility.
 * Reusable across Track 1 loopback daemon and future Track 2 Remote Hub.
 */
import { I18N } from './i18n.js';

export class ApiClient {
  constructor(baseUrl = '', token = '') {
    this.baseUrl = (baseUrl || '').replace(/\/+$/, '');
    this.token = (token || '').trim();
  }

  setToken(token) {
    this.token = (token || '').trim();
  }

  async request(method, path, body = undefined) {
    const headers = { Accept: 'application/json' };
    if (this.token) headers.Authorization = `Bearer ${this.token}`;
    let payload;
    if (body !== undefined) {
      headers['Content-Type'] = 'application/json';
      payload = JSON.stringify(body);
    }
    const resp = await fetch(`${this.baseUrl}${path}`, { method, headers, body: payload });
    const data = await resp.json().catch(() => ({ ok: false, error: 'invalid_json', message: `HTTP ${resp.status}` }));
    if (!resp.ok || data.ok === false) {
      const err = new Error(data.message || data.error || `HTTP ${resp.status}`);
      err.status = resp.status;
      err.code = data.error || 'error';
      throw err;
    }
    return data.data !== undefined ? data.data : data.result;
  }
}

export const state = {
  lang: localStorage.getItem('llmmem.lang') || 'zh',
  api: new ApiClient(window.location.origin, sessionStorage.getItem('llmmem.token') || ''),
  status: null,
  activeTab: 'memories',
};

export function t(path) {
  const parts = path.split('.');
  let cur = I18N[state.lang] || I18N.zh;
  for (const p of parts) {
    cur = cur && cur[p];
  }
  return cur || path;
}

export function el(tag, attrs = {}, children = []) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === 'className') node.className = v;
    else if (k === 'text') node.textContent = v;
    else if (k.startsWith('on') && typeof v === 'function') node.addEventListener(k.slice(2).toLowerCase(), v);
    else if (v !== null && v !== undefined) node.setAttribute(k, String(v));
  }
  for (const ch of Array.isArray(children) ? children : [children]) {
    if (ch === null || ch === undefined) continue;
    node.appendChild(typeof ch === 'string' ? document.createTextNode(ch) : ch);
  }
  return node;
}

export function helpIcon(helpKey) {
  const btn = el('button', {
    type: 'button',
    className: 'help-btn',
    text: '?',
    'aria-label': 'Help',
    onClick: (ev) => {
      ev.stopPropagation();
      const pop = document.getElementById('helpPopover');
      pop.textContent = t(`help.${helpKey}`);
      const rect = btn.getBoundingClientRect();
      pop.style.left = `${Math.min(window.innerWidth - 360, Math.max(12, rect.left))}px`;
      pop.style.top = `${Math.min(window.innerHeight - 160, rect.bottom + 8)}px`;
      pop.classList.remove('hidden');
    },
  });
  return btn;
}

let toastTimer = null;
export function showToast(msg) {
  const box = document.getElementById('toast');
  box.textContent = msg;
  box.classList.remove('hidden');
  if (toastTimer) clearTimeout(toastTimer);
  toastTimer = setTimeout(() => box.classList.add('hidden'), 3200);
}

export async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    showToast(t('common.copied'));
  } catch {
    showToast('Copy failed — select manually');
  }
}
