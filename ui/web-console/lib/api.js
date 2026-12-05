/**
 * Shared ApiClient(baseUrl, token), i18n helper, friendly error localizer, dialog & `?` help popover.
 * Reusable across Track 1 loopback daemon and future Track 2 Remote Hub.
 */
import { I18N } from './i18n.js';
export { buildAgentConnectionSnippet, buildAutoMemoryRuleSnippet, buildMcpSnippet, getAgentModes } from './snippets.js';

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
  api: new ApiClient(window.location.origin, sessionStorage.getItem('llmmem.token') || localStorage.getItem('llmmem.token') || ''),
  status: null,
  activeTab: 'agents',
  lastIssuedToken: '',
  lastIssuedClient: '',
};

export function t(path) {
  const parts = path.split('.');
  let cur = I18N[state.lang] || I18N.zh;
  for (const p of parts) {
    cur = cur && cur[p];
  }
  return cur || path;
}

export function friendlyError(err) {
  const msg = String((err && err.message) || err || '');
  const code = (err && err.code) || '';
  const zh = state.lang === 'zh';
  if (code === 'content_blocked' || msg.includes('Content blocked by safety policy')) {
    const m = msg.match(/\(([^)]+)\)/);
    const rule = m ? m[1] : 'secret';
    return zh
      ? `内容包含疑似密钥/敏感凭据（拦截规则：${rule}），已自动拒绝写入。请移除密钥或 Token 后再保存。`
      : `Blocked by safety policy (rule: ${rule}). Please remove any API key, token, or secret before saving.`;
  }
  if (err && err.status === 401) return t('common.authFailed');
  if (code === 'client_unmounted') {
    return zh ? '该 Agent 当前已在「Agent 挂载」面板暂停挂载。' : msg;
  }
  if (msg.includes('url is required')) {
    return zh ? '请先填写 Tier 1A 的 Embedding API 地址（URL）后再测试连通性。' : msg;
  }
  if (msg.includes('Embedding URL must be configured')) {
    return zh ? '当前尚未配置向量模型（Tier 1A 地址或 Tier 1B 本地路径），请先保存配置后再补齐。' : msg;
  }
  if (msg.includes('llama_server and model_path are required')) {
    return zh ? '请先填写本机 llama-server 可执行文件路径与 GGUF 模型路径。' : msg;
  }
  if (msg.includes('Failed to fetch') || msg.includes('NetworkError') || msg.includes('Load failed')) {
    return zh
      ? '无法连接到本地记忆库服务（守护进程已停止或尚未启动）。请先启动 SynapseVault 服务后刷新页面。'
      : 'Cannot reach local SynapseVault daemon (stopped or not started). Start the daemon and refresh.';
  }
  if (msg.includes('llm_url is required') || msg.includes('llm_url must be configured')) {
    return zh ? '请先填写云端/本地整理模型的 Chat Completions API 地址（例如 https://api.deepseek.com/v1/chat/completions）。' : msg;
  }
  return msg;
}

export function el(tag, attrs = {}, children = []) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === 'className') node.className = v;
    else if (k === 'text') node.textContent = v;
    else if (k === 'checked') node.checked = Boolean(v);
    else if (k === 'disabled') node.disabled = Boolean(v);
    else if (k.startsWith('on') && typeof v === 'function') node.addEventListener(k.slice(2).toLowerCase(), v);
    else if (v !== null && v !== undefined) node.setAttribute(k, String(v));
  }
  for (const ch of Array.isArray(children) ? children : [children]) {
    if (ch === null || ch === undefined) continue;
    node.appendChild(typeof ch === 'string' ? document.createTextNode(ch) : ch);
  }
  return node;
}

let activeDialogOnClose = null;

export function openDialog(title, bodyNodes, { onClose = null } = {}) {
  const modal = document.getElementById('dialogModal');
  const box = document.getElementById('dialogContent');
  activeDialogOnClose = typeof onClose === 'function' ? onClose : null;
  box.innerHTML = '';
  box.appendChild(
    el('div', { className: 'row-between', style: 'margin-bottom:10px;' }, [
      el('h3', { text: title, style: 'margin:0;' }),
      el('button', { type: 'button', className: 'btn btn-sm', text: '×', onClick: () => closeDialog() }),
    ]),
  );
  for (const n of Array.isArray(bodyNodes) ? bodyNodes : [bodyNodes]) {
    if (n) box.appendChild(n);
  }
  modal.classList.remove('hidden');
}

export function closeDialog({ silent = false } = {}) {
  const modal = document.getElementById('dialogModal');
  const wasOpen = modal && !modal.classList.contains('hidden');
  modal?.classList.add('hidden');
  const cb = activeDialogOnClose;
  activeDialogOnClose = null;
  if (wasOpen && !silent && cb) {
    try { cb(); } catch { /* ignore */ }
  }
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
      pop.style.left = `${Math.min(window.innerWidth - 375, Math.max(12, rect.left))}px`;
      pop.style.top = `${Math.min(window.innerHeight - 170, rect.bottom + 8)}px`;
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
  toastTimer = setTimeout(() => box.classList.add('hidden'), 3600);
}

export async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    showToast(t('common.copied'));
  } catch {
    showToast(t('common.copyFailed'));
  }
}

let activeMenuEl = null;
let activeMenuAnchor = null;

export function closeActionMenu() {
  if (activeMenuEl) {
    activeMenuEl.remove();
    activeMenuEl = null;
  }
  activeMenuAnchor = null;
}

document.addEventListener('click', (ev) => {
  if (activeMenuEl && !activeMenuEl.contains(ev.target) && ev.target !== activeMenuAnchor) {
    closeActionMenu();
  }
});
document.addEventListener('keydown', (ev) => {
  if (ev.key === 'Escape') closeActionMenu();
});
window.addEventListener('scroll', closeActionMenu, true);

export function openActionMenu(anchorBtn, items) {
  if (activeMenuAnchor === anchorBtn) {
    closeActionMenu();
    return;
  }
  closeActionMenu();
  const menu = el('div', { className: 'action-menu', role: 'menu' });
  for (const it of items || []) {
    if (!it) continue;
    if (it.divider) {
      menu.appendChild(el('div', { className: 'action-menu-divider' }));
      continue;
    }
    const row = el('button', {
      type: 'button',
      role: 'menuitem',
      className: `action-menu-item${it.danger ? ' action-menu-danger' : ''}`,
      onClick: (ev) => {
        ev.stopPropagation();
        closeActionMenu();
        if (typeof it.onClick === 'function') it.onClick();
      },
    }, [
      el('span', { text: it.label }),
      it.sub ? el('span', { className: 'action-menu-sub', text: it.sub }) : null,
    ]);
    menu.appendChild(row);
  }
  document.body.appendChild(menu);
  const rect = anchorBtn.getBoundingClientRect();
  const mw = menu.offsetWidth || 200;
  const mh = menu.offsetHeight || 200;
  const left = Math.max(10, Math.min(window.innerWidth - mw - 10, rect.right - mw));
  const fitsBelow = rect.bottom + 6 + mh <= window.innerHeight - 10;
  const top = fitsBelow ? rect.bottom + 6 : Math.max(10, rect.top - mh - 6);
  menu.style.left = `${left}px`;
  menu.style.top = `${top}px`;
  activeMenuEl = menu;
  activeMenuAnchor = anchorBtn;
}
