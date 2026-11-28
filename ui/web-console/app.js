/**
 * Thin modular shell router for DSHMemory v2 Web Console (zero CDN).
 */
import { el, showToast, state, t } from './lib/api.js';
import { renderMemoriesView } from './views/memories.js';
import { renderTopicsView } from './views/topics.js';
import { renderInboxView } from './views/inbox.js';
import { renderGraph2dView } from './views/graph2d.js';
import { renderGovernanceView } from './views/governance.js';
import { renderSettingsView } from './views/settings.js';

const TABS = [
  { id: 'memories', render: renderMemoriesView },
  { id: 'topics', render: renderTopicsView },
  { id: 'inbox', render: renderInboxView },
  { id: 'graph2d', render: renderGraph2dView },
  { id: 'governance', render: renderGovernanceView },
  { id: 'settings', render: renderSettingsView },
];

document.addEventListener('click', () => {
  document.getElementById('helpPopover')?.classList.add('hidden');
});

function renderChrome() {
  document.getElementById('tokenBtn').textContent = t('common.tokenBtn');
  document.getElementById('authTitle').textContent = t('common.connect');
  document.getElementById('authDesc').textContent = t('common.authDesc');
  document.getElementById('authConnectBtn').textContent = t('common.connect');

  const nav = document.getElementById('navTabs');
  nav.innerHTML = '';
  for (const tab of TABS) {
    nav.appendChild(
      el('button', {
        type: 'button',
        className: `nav-btn${state.activeTab === tab.id ? ' active' : ''}`,
        text: t(`nav.${tab.id}`),
        onClick: () => {
          state.activeTab = tab.id;
          renderChrome();
          renderActiveView();
        },
      }),
    );
  }
}

function renderStatusBar() {
  const pills = document.getElementById('statusPills');
  const pauseBtn = document.getElementById('pauseBtn');
  pills.innerHTML = '';
  if (!state.status) {
    pauseBtn.textContent = t('common.pauseOff');
    return;
  }
  const s = state.status;
  pills.appendChild(el('span', { className: 'pill pill-ok', text: `Role: ${s.token_role}` }));
  pills.appendChild(el('span', { className: 'pill', text: `Active: ${s.counts?.active ?? 0}` }));
  pills.appendChild(el('span', { className: 'pill', text: `Inbox: ${s.counts?.inbox_pending ?? 0}` }));
  pills.appendChild(el('span', { className: 'pill', text: `Rev: ${s.global_revision}` }));
  if (s.rss_mb != null) pills.appendChild(el('span', { className: 'pill', text: `RAM: ${s.rss_mb} MB` }));
  if (s.global_pause) pills.appendChild(el('span', { className: 'pill pill-danger', text: 'PAUSED' }));
  pauseBtn.textContent = s.global_pause ? t('common.pauseOn') : t('common.pauseOff');
  pauseBtn.className = s.global_pause ? 'btn btn-sm btn-danger' : 'btn btn-sm';
}

export async function refreshStatus() {
  try {
    state.status = await state.api.request('GET', '/v1/status');
    renderStatusBar();
    document.getElementById('authModal').classList.add('hidden');
    return true;
  } catch (err) {
    if (err.status === 401) {
      document.getElementById('authModal').classList.remove('hidden');
      return false;
    }
    showToast(err.message);
    return false;
  }
}

export async function renderActiveView() {
  const main = document.getElementById('mainView');
  const tab = TABS.find((x) => x.id === state.activeTab) || TABS[0];
  main.innerHTML = '';
  try {
    await tab.render(main, { refreshStatus });
  } catch (err) {
    main.appendChild(el('div', { className: 'card err', text: err.message }));
  }
}

async function boot() {
  // Support optional URL hash token `#token=...` (immediately scrubbed from URL)
  const hash = new URLSearchParams(window.location.hash.replace(/^#/, ''));
  if (hash.get('token')) {
    state.api.setToken(hash.get('token'));
    sessionStorage.setItem('llmmem.token', state.api.token);
    window.history.replaceState(null, '', window.location.pathname + window.location.search);
  }

  document.getElementById('langBtn').addEventListener('click', () => {
    state.lang = state.lang === 'zh' ? 'en' : 'zh';
    localStorage.setItem('llmmem.lang', state.lang);
    renderChrome();
    renderStatusBar();
    renderActiveView();
  });

  document.getElementById('tokenBtn').addEventListener('click', () => {
    document.getElementById('authModal').classList.remove('hidden');
  });

  document.getElementById('pauseBtn').addEventListener('click', async () => {
    if (!state.status) return;
    try {
      await state.api.request('POST', '/v1/pause', { paused: !state.status.global_pause });
      await refreshStatus();
      showToast(state.status.global_pause ? 'Paused' : 'Resumed');
    } catch (err) {
      showToast(err.message);
    }
  });

  document.getElementById('authConnectBtn').addEventListener('click', async () => {
    const val = document.getElementById('authTokenInput').value.trim();
    const errEl = document.getElementById('authErr');
    errEl.classList.add('hidden');
    state.api.setToken(val);
    sessionStorage.setItem('llmmem.token', val);
    const ok = await refreshStatus();
    if (ok) {
      renderActiveView();
    } else {
      errEl.textContent = 'Authentication failed (HTTP 401)';
      errEl.classList.remove('hidden');
    }
  });

  renderChrome();
  if (state.api.token) {
    const ok = await refreshStatus();
    if (ok) await renderActiveView();
  } else {
    document.getElementById('authModal').classList.remove('hidden');
  }
}

boot();
