/**
 * Thin modular shell router for SynapseVault Web Console (zero CDN).
 */
import { closeDialog, copyText, el, friendlyError, showToast, state, t } from './lib/api.js';
import { maybeAutoPromptEnvReview, openEnvReviewModal } from './lib/env_review_modal.js';
import { openUpdateModal, triggerDaemonRestart } from './lib/update_panel.js';
import { isTourActive, refreshTourLanguage, startSpotlightTour, stopSpotlightTour } from './lib/tour.js';
import { renderAgentsView } from './views/agents.js';
import { renderMemoriesView } from './views/memories.js';
import { renderTopicsView } from './views/topics.js';
import { renderInboxView } from './views/inbox.js';
import { renderGraph2dView } from './views/graph2d.js';
import { renderGovernanceView } from './views/governance.js';
import { renderSettingsView } from './views/settings.js';

const TABS = [
  { id: 'agents', icon: '⚡', render: renderAgentsView },
  { id: 'memories', icon: '🧠', render: renderMemoriesView },
  { id: 'topics', icon: '🗂', render: renderTopicsView },
  { id: 'inbox', icon: '📥', render: renderInboxView },
  { id: 'graph2d', icon: '🕸', render: renderGraph2dView },
  { id: 'governance', icon: '🔐', render: renderGovernanceView },
  { id: 'settings', icon: '⚙', render: renderSettingsView },
];

state.theme = localStorage.getItem('llmmem.theme') === 'light' ? 'light' : 'dark';
document.documentElement.dataset.theme = state.theme;
state.sidebarCollapsed = localStorage.getItem('llmmem.sidebarCollapsed') === '1';

function syncSidebarLayout() {
  const layout = document.querySelector('.layout');
  if (layout) layout.classList.toggle('sidebar-collapsed', Boolean(state.sidebarCollapsed));
}

function toggleSidebar() {
  state.sidebarCollapsed = !state.sidebarCollapsed;
  localStorage.setItem('llmmem.sidebarCollapsed', state.sidebarCollapsed ? '1' : '0');
  syncSidebarLayout();
  renderSidebar();
}

function syncThemeButton() {
  const btn = document.getElementById('themeBtn');
  if (!btn) return;
  const zh = state.lang === 'zh';
  const isLight = state.theme === 'light';
  btn.textContent = isLight ? (zh ? '🌙 深色' : '🌙 Dark') : (zh ? '☀ 浅色' : '☀ Light');
  btn.title = isLight ? (zh ? '切换为深色主题' : 'Switch to Dark Theme') : (zh ? '切换为浅色主题' : 'Switch to Light Theme');
}

function toggleTheme() {
  state.theme = state.theme === 'light' ? 'dark' : 'light';
  localStorage.setItem('llmmem.theme', state.theme);
  document.documentElement.dataset.theme = state.theme;
  syncThemeButton();
  window.dispatchEvent(new CustomEvent('sv-theme-change', { detail: { theme: state.theme } }));
}

document.addEventListener('click', () => {
  document.getElementById('helpPopover')?.classList.add('hidden');
});

document.addEventListener('keydown', (ev) => {
  if (ev.key === 'Escape') {
    closeGuideAndDialog();
    closeAuthModalIfConnected();
  }
});

function closeAuthModalIfConnected() {
  if (!state.status) return;
  document.getElementById('authModal')?.classList.add('hidden');
  document.getElementById('authErr')?.classList.add('hidden');
}

function syncAuthDismissControls() {
  const canDismiss = Boolean(state.status);
  document.getElementById('authCloseBtn')?.classList.toggle('hidden', !canDismiss);
  document.getElementById('authCancelBtn')?.classList.toggle('hidden', !canDismiss);
}

async function navigateTo(tabId) {
  state.activeTab = tabId;
  renderChrome();
  await renderActiveView();
}

function closeGuideAndDialog() {
  stopSpotlightTour();
  closeDialog();
}

function openBeginnerGuideModal() {
  const authVisible = !document.getElementById('authModal')?.classList.contains('hidden');
  if (!state.status || authVisible) return;
  closeDialog({ silent: true });
  startSpotlightTour({ navigateTo });
}

function renderChrome() {
  const zh = state.lang === 'zh';
  const refBtn = document.getElementById('refreshBtn');
  if (refBtn) {
    refBtn.textContent = zh ? '⟳ 刷新' : '⟳ Refresh';
    refBtn.title = zh ? '刷新当前页面与状态（也可按 F5 / Ctrl+R）' : 'Refresh view & status (or press F5 / Ctrl+R)';
  }
  syncThemeButton();
  document.getElementById('guideBtn').textContent = zh ? '? 新手引导' : '? Quick Guide';
  document.getElementById('brandSub').textContent = zh ? '本地多 Agent 统一记忆库 · 127.0.0.1' : 'Local Multi-Agent Memory · 127.0.0.1';
  document.getElementById('tokenBtn').textContent = t('common.tokenBtn');
  document.getElementById('authTitle').textContent = t('common.connect');
  document.getElementById('authDesc').textContent = t('common.authDesc');
  document.getElementById('authCmdLabel').textContent = t('common.authCmdLabel');
  document.getElementById('authCopyCmdBtn').textContent = t('common.copy');
  document.getElementById('authConnectBtn').textContent = t('common.connect');
  const cancelBtn = document.getElementById('authCancelBtn');
  if (cancelBtn) cancelBtn.textContent = t('common.cancel');
  const remLbl = document.getElementById('authRememberLabel');
  if (remLbl) remLbl.textContent = zh ? '在此浏览器记住 Token（关闭标签页免重输）' : 'Remember token in this browser (skip re-entry on new tabs)';
  const asLbl = document.getElementById('authAutostartLabel');
  if (asLbl) asLbl.textContent = zh ? '同时开启开机后台自启（免管理员、无黑框）' : 'Enable background autostart on login (no admin required)';
  const scLbl = document.getElementById('authShortcutLabel');
  if (scLbl) scLbl.textContent = zh ? '同时创建桌面快捷方式（之后直接双击打开独立窗口 + 托盘守护）' : 'Create Desktop shortcut (launch isolated app window + tray with one click)';
  const asWarn = document.getElementById('authAutostartWarn');
  if (asWarn) {
    asWarn.textContent = zh
      ? '💡 提示：v2.2+ 的 MCP / CLI 已支持停机时自动直连本地 SQLite 离线兜底；但开启开机自启可保持 Web 控制台、定时自动整理与毫秒级热召回随时就绪（仅占 ~17–25 MB 内存、0 显存，推荐开启）。'
      : '💡 Tip: v2.2+ MCP/CLI auto-falls back to direct SQLite offline if the daemon is stopped, but keeping autostart enabled (~17–25 MB RAM, 0 VRAM) keeps the Web Console, auto-curator, and warm recall ready.';
  }
  syncAuthDismissControls();
  syncSidebarLayout();
  renderSidebar();
}

function renderSidebar() {
  const zh = state.lang === 'zh';
  const nav = document.getElementById('navTabs');
  if (!nav) return;
  nav.innerHTML = '';
  const counts = state.status?.counts || {};
  const badgeMap = {
    memories: counts.active != null ? { text: String(counts.active), warn: false } : null,
    inbox: counts.inbox_pending > 0 ? { text: String(counts.inbox_pending), warn: true } : null,
  };
  for (const tab of TABS) {
    const label = t(`nav.${tab.id}`);
    const badge = badgeMap[tab.id];
    const children = [
      el('span', { text: tab.icon }),
      el('span', { className: 'nav-label', text: label }),
    ];
    if (badge) {
      children.push(el('span', {
        className: `nav-badge${badge.warn ? ' nav-badge-warn' : ''}`,
        text: badge.text,
      }));
    }
    nav.appendChild(
      el('button', {
        type: 'button',
        className: `nav-btn${state.activeTab === tab.id ? ' active' : ''}`,
        title: label,
        onClick: () => navigateTo(tab.id),
      }, children),
    );
  }
  nav.appendChild(el('div', { className: 'sidebar-spacer' }));
  const ver = state.status?.version ? `v${state.status.version}` : '';
  const footer = el('div', { className: 'sidebar-footer' }, [
    el('div', {
      className: 'sidebar-meta',
      title: zh ? '支持守护进程停机时自动切换 Direct-DB 离线兜底' : 'Direct-DB offline fallback ready when daemon is stopped',
      text: `${ver ? `${ver} · ` : ''}${zh ? '离线兜底就绪' : 'Offline-Ready'}`,
    }),
    el('button', {
      type: 'button',
      className: 'sidebar-collapse-btn',
      title: state.sidebarCollapsed ? (zh ? '展开侧边栏' : 'Expand sidebar') : (zh ? '收起侧边栏' : 'Collapse sidebar'),
      text: state.sidebarCollapsed ? '»' : (zh ? '« 收起侧栏' : '« Collapse'),
      onClick: toggleSidebar,
    }),
  ]);
  nav.appendChild(footer);
}

function renderStatusBar() {
  const pills = document.getElementById('statusPills');
  const pauseBtn = document.getElementById('pauseBtn');
  const restartBtn = document.getElementById('restartBtn');
  pills.innerHTML = '';
  if (!state.status) {
    pauseBtn.classList.add('hidden');
    restartBtn?.classList.add('hidden');
    return;
  }
  pauseBtn.classList.remove('hidden');
  const s = state.status;
  const zh = state.lang === 'zh';
  if (restartBtn) {
    restartBtn.classList.toggle('hidden', s.token_role !== 'admin');
    restartBtn.textContent = zh ? '↻ 重启服务' : '↻ Restart';
    restartBtn.title = zh ? '热重启本地 SynapseVault 后台守护进程（无黑框，自动重连）' : 'Restart local SynapseVault daemon (headless, auto-reconnect)';
  }
  const activeCnt = s.counts?.active ?? 0;
  const inboxCnt = s.counts?.inbox_pending ?? 0;
  pills.appendChild(el('span', { className: 'pill pill-ok', text: `${zh ? '角色' : 'Role'}: ${s.token_role}` }));
  pills.appendChild(
    el('button', {
      type: 'button',
      className: 'pill pill-link',
      title: zh ? '点击直达「记忆库」查看全部活跃记忆' : 'Jump to Official Memories',
      text: `${zh ? '活跃记忆' : 'Active'}: ${activeCnt}`,
      onClick: () => navigateTo('memories'),
    }),
  );
  pills.appendChild(
    el('button', {
      type: 'button',
      className: `pill pill-link${inboxCnt > 0 ? ' pill-link-warm' : ''}`,
      title: zh ? '点击直达「收件箱 & 整理」处理待整理草稿' : 'Jump to Staging Inbox',
      text: `${zh ? '收件箱' : 'Inbox'}: ${inboxCnt}`,
      onClick: () => navigateTo('inbox'),
    }),
  );
  pills.appendChild(
    el('span', {
      className: 'pill pill-info',
      title: zh ? '全局单调版本号：每次增删改记忆或回滚自动 +1，用于多 Agent 缓存即时同步与防并发覆盖' : 'Global monotonic revision: increments on every write/rollback for multi-agent cache invalidation',
      text: `Rev: ${s.global_revision}`,
    }),
  );
  if (s.rss_mb != null) {
    pills.appendChild(
      el('span', {
        className: 'pill pill-info',
        title: zh ? '本机守护进程当前内存占用（默认 Tier 0 零显存轻量常驻）' : 'Current local daemon RAM usage (Tier 0 zero-VRAM default)',
        text: `RAM: ${s.rss_mb} MB`,
      }),
    );
  }
  const pr = s.pending_reviews || {};
  const prTotal = Number(pr.total || 0);
  const prConflicts = Number(pr.conflicts || 0);
  const prEnv = prTotal - prConflicts;
  if (prTotal > 0 && s.token_role === 'admin') {
    const revText = prConflicts > 0 && prEnv > 0
      ? (zh ? `⚡ 冲突/配置待确认 (${prTotal})` : `⚡ Conflicts & Env (${prTotal})`)
      : prConflicts > 0
        ? (zh ? `⚡ 记忆冲突待裁决 (${prConflicts})` : `⚡ Pending Conflicts (${prConflicts})`)
        : (zh ? `🖥 待确认本机配置 (${prTotal})` : `🖥 Pending Env Review (${prTotal})`);
    pills.appendChild(
      el('button', {
        type: 'button',
        className: 'pill pill-review',
        text: revText,
        onClick: () => openEnvReviewModal({ refreshStatus, onChanged: renderActiveView }),
      }),
    );
  }
  if (s.token_role === 'admin' && s.update?.available && !s.update?.skipped) {
    const ver = s.update.latest_version;
    pills.appendChild(
      el('button', {
        type: 'button',
        className: 'pill pill-update',
        title: zh ? `发现 SynapseVault 新版本 v${ver}，点击查看更新日志并一键备份升级` : `SynapseVault v${ver} is available. Click to view notes and upgrade.`,
        text: zh ? `↑ 新版本 v${ver}` : `↑ Update v${ver}`,
        onClick: () => openUpdateModal({ refreshStatus }),
      }),
    );
  }
  if (s.global_pause) pills.appendChild(el('span', { className: 'pill pill-danger', text: zh ? '已暂停' : 'PAUSED' }));
  pauseBtn.textContent = s.global_pause ? t('common.pauseOn') : t('common.pauseOff');
  pauseBtn.className = s.global_pause ? 'btn btn-sm btn-danger' : 'btn btn-sm';
  renderSidebar();
}

export async function refreshStatus({ suppressAutoReview = false } = {}) {
  try {
    state.status = await state.api.request('GET', '/v1/status');
    renderStatusBar();
    document.getElementById('authModal').classList.add('hidden');
    if (!suppressAutoReview) {
      maybeAutoPromptEnvReview({ refreshStatus, onChanged: renderActiveView });
    }
    return true;
  } catch (err) {
    if (err.status === 401) {
      state.status = null;
      sessionStorage.removeItem('llmmem.token');
      localStorage.removeItem('llmmem.token');
      renderStatusBar();
      document.getElementById('authModal').classList.remove('hidden');
      return false;
    }
    showToast(friendlyError(err));
    return false;
  }
}

let activeViewCleanup = null;
let renderSeq = 0;

export async function renderActiveView() {
  const mySeq = ++renderSeq;
  if (typeof activeViewCleanup === 'function') {
    try { activeViewCleanup(); } catch { /* ignore */ }
    activeViewCleanup = null;
  }
  const main = document.getElementById('mainView');
  const tab = TABS.find((x) => x.id === state.activeTab) || TABS[0];
  const slot = el('div');
  main.innerHTML = '';
  main.appendChild(slot);
  try {
    const cleanup = await tab.render(slot, { refreshStatus });
    if (mySeq !== renderSeq) {
      slot.remove();
      if (typeof cleanup === 'function') {
        try { cleanup(); } catch { /* ignore */ }
      }
      return;
    }
    if (typeof cleanup === 'function') {
      activeViewCleanup = cleanup;
    }
  } catch (err) {
    if (mySeq === renderSeq) {
      slot.innerHTML = '';
      slot.appendChild(el('div', { className: 'card err', text: friendlyError(err) }));
    } else {
      slot.remove();
    }
  }
}

async function toggleLanguage() {
  state.lang = state.lang === 'zh' ? 'en' : 'zh';
  localStorage.setItem('llmmem.lang', state.lang);
  renderChrome();
  renderStatusBar();
  if (state.status) await renderActiveView();
  if (isTourActive()) refreshTourLanguage();
}

async function probeTokenStatus(token) {
  const res = await fetch(`${state.api.baseUrl}/v1/status`, {
    method: 'GET',
    cache: 'no-store',
    headers: { Authorization: `Bearer ${token}`, Accept: 'application/json' },
  });
  let payload = {};
  try { payload = await res.json(); } catch { payload = {}; }
  if (!res.ok || !payload.ok) {
    const err = new Error(payload.message || payload.error || `HTTP ${res.status}`);
    err.status = res.status;
    throw err;
  }
  return payload.data || payload.result || {};
}

async function boot() {
  const hash = new URLSearchParams(window.location.hash.replace(/^#/, ''));
  const hashToken = (hash.get('token') || '').trim();
  if (hashToken) {
    window.history.replaceState(null, '', window.location.pathname + window.location.search);
  }

  document.getElementById('themeBtn')?.addEventListener('click', toggleTheme);
  document.getElementById('guideBtn').addEventListener('click', openBeginnerGuideModal);
  document.getElementById('langBtn').addEventListener('click', toggleLanguage);
  document.getElementById('authLangBtn').addEventListener('click', toggleLanguage);

  document.getElementById('authCopyCmdBtn').addEventListener('click', () => {
    copyText(document.getElementById('authCmdText').textContent.trim());
  });

  document.getElementById('tokenBtn').addEventListener('click', () => {
    document.getElementById('authErr').classList.add('hidden');
    document.getElementById('authTokenInput').value = '';
    const asChk = document.getElementById('authAutostartChk');
    if (asChk) asChk.checked = !state.status;
    syncAuthDismissControls();
    document.getElementById('authModal').classList.remove('hidden');
  });
  document.getElementById('authCloseBtn').addEventListener('click', closeAuthModalIfConnected);
  document.getElementById('authCancelBtn').addEventListener('click', closeAuthModalIfConnected);
  document.getElementById('authModal').addEventListener('click', (ev) => {
    if (ev.target === ev.currentTarget) closeAuthModalIfConnected();
  });

  document.getElementById('dialogModal').addEventListener('click', (ev) => {
    if (ev.target === ev.currentTarget) closeGuideAndDialog();
  });

  document.getElementById('pauseBtn').addEventListener('click', async () => {
    if (!state.status) return;
    try {
      await state.api.request('POST', '/v1/pause', { paused: !state.status.global_pause });
      await refreshStatus();
      showToast(state.status.global_pause ? t('common.pausedToast') : t('common.resumedToast'));
    } catch (err) {
      showToast(friendlyError(err));
    }
  });

  document.getElementById('refreshBtn')?.addEventListener('click', async (ev) => {
    const btn = ev.currentTarget;
    if (btn) btn.disabled = true;
    try {
      await refreshStatus({ suppressAutoReview: true });
      await renderActiveView();
    } finally {
      if (btn) btn.disabled = false;
    }
  });

  document.getElementById('restartBtn')?.addEventListener('click', (ev) => {
    if (!state.status || state.status.token_role !== 'admin') return;
    triggerDaemonRestart(ev.currentTarget);
  });

  let connecting = false;
  const doConnect = async () => {
    if (connecting) return;
    const val = document.getElementById('authTokenInput').value.trim();
    const errEl = document.getElementById('authErr');
    const connectBtn = document.getElementById('authConnectBtn');
    errEl.classList.add('hidden');
    if (!val) {
      errEl.textContent = t('common.emptyTokenErr');
      errEl.classList.remove('hidden');
      return;
    }
    const wasConnected = Boolean(state.status);
    connecting = true;
    if (connectBtn) connectBtn.disabled = true;
    try {
      const nextStatus = await probeTokenStatus(val);
      state.api.setToken(val);
      state.status = nextStatus;
      state.issuedTokensByAgent = {};
      sessionStorage.setItem('llmmem.token', val);
      const remember = Boolean(document.getElementById('authRememberChk')?.checked);
      if (remember) localStorage.setItem('llmmem.token', val);
      else localStorage.removeItem('llmmem.token');
      renderStatusBar();
      document.getElementById('authModal').classList.add('hidden');
      const wantAutostart = !wasConnected && Boolean(document.getElementById('authAutostartChk')?.checked);
      if (wantAutostart && state.status?.token_role === 'admin') {
        state.api.request('PUT', '/v1/config/autostart', { enabled: true }).catch(() => {});
      }
      const wantShortcut = !wasConnected && Boolean(document.getElementById('authShortcutChk')?.checked);
      if (wantShortcut && state.status?.token_role === 'admin') {
        state.api.request('PUT', '/v1/config/shortcut', { installed: true }).catch(() => {});
      }
      syncAuthDismissControls();
      await renderActiveView();
    } catch {
      syncAuthDismissControls();
      errEl.textContent = t('common.authFailed');
      errEl.classList.remove('hidden');
    } finally {
      connecting = false;
      if (connectBtn) connectBtn.disabled = false;
    }
  };

  document.getElementById('authConnectBtn').addEventListener('click', doConnect);
  document.getElementById('authTokenInput').addEventListener('keydown', (ev) => {
    if (ev.key === 'Enter') doConnect();
  });

  renderChrome();
  renderStatusBar();
  fetch(`${state.api.baseUrl}/v1/health`, { cache: 'no-store' })
    .then((r) => (r.ok ? r.json() : null))
    .then((j) => {
      const cmd = j?.data?.token_cmd;
      const elCmd = document.getElementById('authCmdText');
      if (cmd && elCmd) elCmd.textContent = cmd;
    })
    .catch(() => {});
  if (hashToken) {
    try {
      const nextStatus = await probeTokenStatus(hashToken);
      state.api.setToken(hashToken);
      state.status = nextStatus;
      sessionStorage.setItem('llmmem.token', hashToken);
      renderStatusBar();
      document.getElementById('authModal').classList.add('hidden');
      await renderActiveView();
      maybeAutoPromptEnvReview({ refreshStatus, onChanged: renderActiveView });
      return;
    } catch {
      // Fall through to existing stored token or auth modal without wiping stored credentials.
    }
  }
  if (state.api.token) {
    const ok = await refreshStatus();
    if (ok) await renderActiveView();
  } else {
    document.getElementById('authModal').classList.remove('hidden');
  }
}

boot();
