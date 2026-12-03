/**
 * Thin modular shell router for SynapseVault Web Console (zero CDN).
 */
import { closeDialog, copyText, el, friendlyError, helpIcon, openDialog, showToast, state, t } from './lib/api.js';
import { maybeAutoPromptEnvReview, openEnvReviewModal } from './lib/env_review_modal.js';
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

function navigateTo(tabId) {
  state.activeTab = tabId;
  renderChrome();
  renderActiveView();
}

let guideModalOpen = false;

function closeGuideAndDialog() {
  guideModalOpen = false;
  closeDialog();
}

function openBeginnerGuideModal() {
  guideModalOpen = true;
  const zh = state.lang === 'zh';
  const steps = zh
    ? [
        { num: '1', helpKey: 'guideStep1', title: '一键接入你的 AI 助手', desc: '在「Agent 挂载」选择 Antigravity / Cursor / Codex / Claude / dsh，选好接入模式（方式 A 自动注入、方式 B 标准 MCP、或 A+B 同时启用），点击「一键接入」复制配置粘贴即可。', tab: 'agents', btn: '去 Agent 挂载' },
        { num: '2', helpKey: 'guideStep2', title: '只读导入旧会话（可选）', desc: '每个 Agent 卡片下方已自动归类本机历史会话（默认收起）。勾选「全部历史会话」无需展开即可导入，或点「按条挑选会话」精挑细选，全程严格只读不改原文件。', tab: 'agents', btn: '查看历史会话' },
        { num: '3', helpKey: 'guideStep3', title: '开启全自动增量监听与整理（推荐）', desc: '在「三档检索 & 设置」里可开启后台只读增量监听，并配置任意 OpenAI 兼容 LLM API 自动提炼收件箱草稿，实现“聊天即记住、换软件不断片”。', tab: 'settings', btn: '去自动化设置' },
        { num: '4', helpKey: 'guideStep4', title: '随时检索、编辑与可视化图谱', desc: '在「记忆库」中英混合秒查、编辑修订或永久遗忘；在「2D 关系图谱」里直观浏览跨 Agent 知识脉络；所有数据只存你本机 SQLite。', tab: 'graph2d', btn: '看 2D 关系图谱' },
      ]
    : [
        { num: '1', helpKey: 'guideStep1', title: 'Connect Your AI Agents', desc: 'Go to Agent Mounts, pick Mode A (Auto-Inject), Mode B (MCP), or Mode A+B for Cursor / Codex / Claude / dsh / Antigravity, then click Connect and paste the snippet.', tab: 'agents', btn: 'Open Agent Mounts' },
        { num: '2', helpKey: 'guideStep2', title: 'Import Historical Sessions (Read-Only)', desc: 'Local history is auto-grouped under each Agent (collapsed by default). Check All History or pick individual sessions — source files are never modified.', tab: 'agents', btn: 'Inspect History' },
        { num: '3', helpKey: 'guideStep3', title: 'Enable Auto-Watch & LLM Auto-Curation', desc: 'In 3-Tier & Settings, turn on the read-only incremental watcher and configure any OpenAI-compatible Chat API to distill drafts automatically.', tab: 'settings', btn: 'Open Settings' },
        { num: '4', helpKey: 'guideStep4', title: 'Search, Curate & Explore 2D Graph', desc: 'Use Memories for bilingual search/edit/forget and 2D Graph to explore cross-Agent memory clusters. Everything stays 100% local in SQLite.', tab: 'graph2d', btn: 'Open 2D Graph' },
      ];

  openDialog(zh ? 'SynapseVault 突触记忆库 · 新手 4 步引导' : 'SynapseVault · 4-Step Quick Start Guide', [
    el('div', { className: 'row-between', style: 'margin-bottom:10px;' }, [
      el('p', { className: 'muted', text: zh ? '默认 Tier 0 零显存开箱即用（约 17–25 MB 内存）。点击各步骤旁的「?」可查看详细解释：' : 'Zero-VRAM Tier 0 default (~17–25 MB RAM). Click any "?" badge below for step details:', style: 'margin:0;' }),
      el('button', { className: 'btn btn-sm', text: 'EN / 中文', onClick: toggleLanguage }),
    ]),
    el('div', { className: 'grid-2' }, steps.map((st) => el('div', { className: 'guide-step' }, [
      el('div', { className: 'row' }, [el('span', { className: 'guide-badge', text: st.num }), el('strong', { text: st.title }), helpIcon(st.helpKey)]),
      el('div', { className: 'muted', text: st.desc }),
      el('div', { style: 'margin-top:auto;padding-top:6px;' }, [
        el('button', { className: 'btn btn-sm btn-accent-soft', text: st.btn, onClick: () => { closeGuideAndDialog(); navigateTo(st.tab); } }),
      ]),
    ]))),
    el('div', { className: 'row-end', style: 'margin-top:14px;' }, [
      el('button', { className: 'btn btn-primary', text: zh ? '我知道了，开始使用' : 'Got it, let’s start', onClick: closeGuideAndDialog }),
    ]),
  ]);
}

function renderChrome() {
  const zh = state.lang === 'zh';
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
  syncAuthDismissControls();

  const nav = document.getElementById('navTabs');
  nav.innerHTML = '';
  for (const tab of TABS) {
    nav.appendChild(
      el('button', {
        type: 'button',
        className: `nav-btn${state.activeTab === tab.id ? ' active' : ''}`,
        onClick: () => navigateTo(tab.id),
      }, [el('span', { text: tab.icon }), el('span', { text: t(`nav.${tab.id}`) })]),
    );
  }
}

function renderStatusBar() {
  const pills = document.getElementById('statusPills');
  const pauseBtn = document.getElementById('pauseBtn');
  pills.innerHTML = '';
  if (!state.status) {
    pauseBtn.classList.add('hidden');
    return;
  }
  pauseBtn.classList.remove('hidden');
  const s = state.status;
  const zh = state.lang === 'zh';
  pills.appendChild(el('span', { className: 'pill pill-ok', text: `${zh ? '角色' : 'Role'}: ${s.token_role}` }));
  pills.appendChild(el('span', { className: 'pill', text: `${zh ? '活跃记忆' : 'Active'}: ${s.counts?.active ?? 0}` }));
  pills.appendChild(el('span', { className: 'pill', text: `${zh ? '收件箱' : 'Inbox'}: ${s.counts?.inbox_pending ?? 0}` }));
  pills.appendChild(el('span', { className: 'pill', text: `Rev: ${s.global_revision}` }));
  if (s.rss_mb != null) pills.appendChild(el('span', { className: 'pill', text: `RAM: ${s.rss_mb} MB` }));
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
  if (s.global_pause) pills.appendChild(el('span', { className: 'pill pill-danger', text: zh ? '已暂停' : 'PAUSED' }));
  pauseBtn.textContent = s.global_pause ? t('common.pauseOn') : t('common.pauseOff');
  pauseBtn.className = s.global_pause ? 'btn btn-sm btn-danger' : 'btn btn-sm';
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
  main.innerHTML = '';
  try {
    const cleanup = await tab.render(main, { refreshStatus });
    if (typeof cleanup === 'function') {
      if (mySeq !== renderSeq) {
        try { cleanup(); } catch { /* ignore */ }
      } else {
        activeViewCleanup = cleanup;
      }
    }
  } catch (err) {
    if (mySeq === renderSeq) {
      main.appendChild(el('div', { className: 'card err', text: friendlyError(err) }));
    }
  }
}

function toggleLanguage() {
  state.lang = state.lang === 'zh' ? 'en' : 'zh';
  localStorage.setItem('llmmem.lang', state.lang);
  renderChrome();
  renderStatusBar();
  if (state.status) renderActiveView();
  const modalVisible = !document.getElementById('dialogModal')?.classList.contains('hidden');
  if (guideModalOpen && modalVisible) openBeginnerGuideModal();
}

async function boot() {
  const hash = new URLSearchParams(window.location.hash.replace(/^#/, ''));
  if (hash.get('token')) {
    state.api.setToken(hash.get('token'));
    sessionStorage.setItem('llmmem.token', state.api.token);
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

  const doConnect = async () => {
    const val = document.getElementById('authTokenInput').value.trim();
    const errEl = document.getElementById('authErr');
    errEl.classList.add('hidden');
    if (!val) {
      errEl.textContent = t('common.emptyTokenErr');
      errEl.classList.remove('hidden');
      return;
    }
    const prevTok = state.api.token;
    const prevStatus = state.status;
    state.api.setToken(val);
    const ok = await refreshStatus();
    if (ok) {
      sessionStorage.setItem('llmmem.token', val);
      syncAuthDismissControls();
      renderActiveView();
    } else {
      if (prevStatus && prevTok) {
        state.api.setToken(prevTok);
        state.status = prevStatus;
        renderStatusBar();
      }
      syncAuthDismissControls();
      errEl.textContent = t('common.authFailed');
      errEl.classList.remove('hidden');
    }
  };

  document.getElementById('authConnectBtn').addEventListener('click', doConnect);
  document.getElementById('authTokenInput').addEventListener('keydown', (ev) => {
    if (ev.key === 'Enter') doConnect();
  });

  renderChrome();
  renderStatusBar();
  if (state.api.token) {
    const ok = await refreshStatus();
    if (ok) await renderActiveView();
  } else {
    document.getElementById('authModal').classList.remove('hidden');
  }
}

boot();
