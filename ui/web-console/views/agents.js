/**
 * View 0: Unified Agent Mount & Per-Agent Collapsible Historical Session Picker.
 * - All drawers (Settings, Config Template, Session Picker, Custom Paths) expand/collapse
 *   smoothly in-place via CSS Grid `.acc-wrap` with zero page flash or DOM wipe.
 */
import { copyText, el, friendlyError, helpIcon, showToast, state, t } from '../lib/api.js';
import { AUTO_INSTALLABLE_AGENTS, buildAgentHistorySection, buildAgentSettingsAndConfig } from '../lib/agent_drawers.js';
import { agentActivationHint, buildCustomAgentCreatorBar } from '../lib/custom_agent_ui.js';

const PRESET_AGENTS = [
  { id: 'antigravity', label: 'Antigravity', clients: ['antigravity'], defaultRole: 'contributor', allowDshHost: false, format: 'json', defaultMode: 'both', descZh: '支持方式 A 自动注入/规则 · 方式 B 标准 MCP', descEn: 'Mode A Auto-Inject/Rules · Mode B MCP' },
  { id: 'codex', label: 'Codex', clients: ['codex'], defaultRole: 'curator', allowDshHost: false, format: 'toml', defaultMode: 'both', descZh: '支持方式 A 轻量召回 · 方式 B 标准 MCP (TOML)', descEn: 'Mode A CLI Recall · Mode B MCP (TOML)' },
  { id: 'dsh', label: 'DeepSeek Harness (dsh)', clients: ['dsh-cli', 'dsh-gui'], defaultRole: 'contributor', allowDshHost: true, format: 'dsh', defaultMode: 'auto', descZh: '支持方式 A 宿主全自动注入 · 方式 B 标准 MCP', descEn: 'Mode A Native Host Auto-Inject · Mode B MCP' },
  { id: 'claude', label: 'Claude Code / Desktop', clients: ['claude'], defaultRole: 'contributor', allowDshHost: false, format: 'json', defaultMode: 'both', descZh: '支持方式 A Hook 全自动注入 · 方式 B 标准 MCP', descEn: 'Mode A Hook Auto-Inject · Mode B MCP' },
  { id: 'cursor', label: 'Cursor', clients: ['cursor'], defaultRole: 'contributor', allowDshHost: false, format: 'json', defaultMode: 'both', descZh: '支持方式 A Hook 全自动注入 · 方式 B 标准 MCP', descEn: 'Mode A Hook Auto-Inject · Mode B MCP' },
  { id: 'workbuddy', label: 'WorkBuddy（腾讯）', clients: ['workbuddy'], defaultRole: 'contributor', allowDshHost: false, format: 'json', defaultMode: 'mcp', descZh: '支持一键写入 ~/.workbuddy/mcp.json（写完后在连接器点「信任并启用」）', descEn: '1-click write ~/.workbuddy/mcp.json (then click Trust & Enable in WorkBuddy)' },
  { id: 'doubao', label: '豆包桌面端 (Doubao)', clients: ['doubao'], defaultRole: 'contributor', allowDshHost: false, format: 'json', defaultMode: 'mcp', descZh: '支持工作任务模式「插件/技能 -> 新建自定义连接器 (stdio)」接入 MCP', descEn: 'Work mode Plugins -> New Custom Connector (stdio) MCP integration' },
];

function roleShort(role, zh) {
  return role === 'reader' ? (zh ? '只读' : 'reader') : role === 'curator' ? (zh ? '整理者' : 'curator') : (zh ? '贡献者' : 'contributor');
}

function scopesSummary(allowedScopes, wsByScope, zh) {
  if (!allowedScopes || !allowedScopes.length || allowedScopes.includes('*')) return zh ? '全部工作区' : 'All Workspaces';
  return allowedScopes.map((sc) => (sc === 'personal' ? (zh ? '个人通用' : 'Personal') : (wsByScope.get(sc)?.workspace_name || sc.replace(/^project:/, '')))).join('、');
}

export async function renderAgentsView(root, { refreshStatus }) {
  const zh = state.lang === 'zh';

  const mountCard = el('div', { className: 'card' });
  const toolbarRow = el('div', { className: 'row-between', 'data-tour': 'agents-toolbar', style: 'margin:6px 0 12px;' });
  const summaryPills = el('div', { className: 'row' });
  const modeSel = el('select', {}, [
    el('option', { value: 'inbox', text: zh ? '历史导入去向：收件箱（推荐）' : 'Import to: Inbox (recommended)' }),
    el('option', { value: 'direct', text: zh ? '历史导入去向：直接入库' : 'Import to: Official Memories' }),
  ]);
  const listWrap = el('div', { 'data-tour': 'agents-list' });
  const customCreatorHost = el('div');

  if (!state.issuedTokensByAgent) state.issuedTokensByAgent = {};
  const agentUi = new Map();
  const extraWorkspaces = new Map();
  let sessionsByAgent = new Map();
  let detectedRoots = {};
  let extraScanRoots = [];
  let scanHints = {};
  let activeCustomNames = [];
  let showRootsPanel = false;
  let scannedOnce = false;
  const rootsBody = el('div');
  const rootsAcc = el('div', { className: 'acc-wrap' }, [el('div', { className: 'acc-inner' }, [rootsBody])]);

  const getUi = (ag, activeToks) => {
    const latest = activeToks[0];
    if (!activeToks.length) {
      delete state.issuedTokensByAgent[ag.id];
    }
    const cached = state.issuedTokensByAgent[ag.id];
    if (!agentUi.has(ag.id)) {
      const sc = latest?.allowed_scopes || ['*'];
      const isAll = sc.includes('*');
      agentUi.set(ag.id, {
        role: latest?.role || ag.defaultRole,
        allScopes: isAll,
        selectedScopes: new Set(isAll ? ['personal'] : sc),
        token: cached ? cached.token : '',
        tokenMeta: cached ? cached.meta : null,
        format: ag.format,
        connectMode: ag.defaultMode || 'both',
        showSettings: false,
        showConfig: false,
        selectAllHist: false,
        showHist: false,
        histFilter: '',
        pickedHist: new Set(),
      });
    } else if (!activeToks.length) {
      const existing = agentUi.get(ag.id);
      existing.token = '';
      existing.tokenMeta = null;
    }
    return agentUi.get(ag.id);
  };

  const scanLocalSessions = async (silent = false) => {
    try {
      const r = await state.api.request('GET', '/v1/sessions/discover?agent=all&limit=140');
      const grouped = new Map();
      for (const s of r.sessions || []) {
        const key = s.agent || 'custom';
        if (!grouped.has(key)) grouped.set(key, []);
        grouped.get(key).push(s);
      }
      sessionsByAgent = grouped;
      detectedRoots = r.detected_roots || {};
      extraScanRoots = r.extra_scan_roots || [];
      scanHints = r.scan_hints || {};
      scannedOnce = true;
      if (!silent) {
        showToast(zh ? `已只读扫描 ${(r.sessions || []).length} 个历史会话并归类到对应 Agent` : `Scanned ${(r.sessions || []).length} sessions`);
      }
    } catch (e) {
      if (!silent) showToast(friendlyError(e));
    }
  };

  const renderRootsPanel = () => {
    rootsBody.innerHTML = '';
    const agSel = el('select', {}, [
      ...PRESET_AGENTS.map((a) => el('option', { value: a.id, text: a.label })),
      ...activeCustomNames.map((n) => el('option', { value: n, text: `${n} (${zh ? '自定义客户端' : 'Custom'})` })),
      el('option', { value: 'custom', text: zh ? '其他自定义 Agent（自动识别 JSONL/JSON/MD）' : 'Custom Agent (auto JSONL/JSON/MD)' }),
    ]);
    const pathIn = el('input', { type: 'text', placeholder: zh ? '填写该软件的会话日志目录路径（只读，如 D:\\MyAgent\\sessions）' : 'Custom session log folder (read-only)', style: 'flex:1;min-width:240px;' });
    const saveRoots = async (nextList) => {
      try {
        await state.api.request('PUT', '/v1/config/automation', { extra_scan_roots: nextList });
        await scanLocalSessions(false);
        renderRootsPanel();
        await loadAgents();
      } catch (e) { showToast(friendlyError(e)); }
    };
    const detectedLines = Object.entries(detectedRoots).map(([k, arr]) => `${k}: ${(arr || []).join(' ; ')}`).join('\n');
    const customList = extraScanRoots.length
      ? el('div', { style: 'margin:8px 0;' }, extraScanRoots.map((rt, idx) => el('div', { className: 'row-between', style: 'padding:4px 0;border-bottom:1px solid var(--border);font-size:12px;' }, [
          el('span', { text: `[${rt.agent}] ${rt.path}` }),
          el('button', { type: 'button', className: 'btn btn-sm btn-danger', text: zh ? '移除' : 'Remove', onClick: () => saveRoots(extraScanRoots.filter((_, i) => i !== idx)) }),
        ])))
      : el('div', { className: 'muted', text: zh ? '暂无额外自定义扫描目录（已自动探测系统常见路径与环境变量）。' : 'No extra custom roots configured.', style: 'margin:6px 0;' });

    rootsBody.appendChild(el('div', { className: 'hint-box', style: 'margin-bottom:12px;' }, [
      el('div', { className: 'row-between', style: 'margin-bottom:6px;' }, [
        el('strong', { className: 'row' }, [zh ? '自定义会话扫描路径（适配不同安装目录 / 便携版 / 非默认配置）' : 'Custom Session Scan Roots (Read-Only)', helpIcon('customPaths')]),
        el('button', { type: 'button', className: 'btn btn-sm btn-ghost', text: '×', onClick: () => { showRootsPanel = false; rootsAcc.classList.remove('open'); } }),
      ]),
      el('div', { className: 'row', style: 'margin-bottom:6px;' }, [
        agSel,
        pathIn,
        el('button', {
          type: 'button',
          className: 'btn btn-sm btn-primary',
          text: zh ? '+ 添加并重新扫描' : '+ Add & Rescan',
          onClick: () => { const p = pathIn.value.trim(); if (p) saveRoots([...extraScanRoots, { agent: agSel.value, path: p }]); },
        }),
      ]),
      customList,
      detectedLines ? el('details', { style: 'margin-top:4px;font-size:12px;' }, [
        el('summary', { className: 'muted', text: zh ? '查看当前已自动探测到的本机路径' : 'Show auto-detected roots', style: 'cursor:pointer;' }),
        el('pre', { className: 'code', text: detectedLines, style: 'margin-top:6px;' }),
      ]) : null,
    ]));
    rootsAcc.classList.toggle('open', showRootsPanel);
  };

  let loadSeq = 0;
  let agentActionBusy = false;
  const computeAllowDshHost = (ag, ui) => (ag.id === 'dsh' ? (ui.role === 'contributor' && ui.connectMode !== 'mcp') : Boolean(ag.allowDshHost));

  const loadAgents = async () => {
    const mySeq = ++loadSeq;
    try {
      const [govRes, tokRes, targetsRes] = await Promise.all([
        state.api.request('GET', '/v1/governance'),
        state.api.request('GET', '/v1/tokens'),
        state.api.request('GET', '/v1/agents/install-target?agent=all').catch(() => ({ targets: {} })),
      ]);
      if (mySeq !== loadSeq || !listWrap.isConnected) return;
      listWrap.innerHTML = '';
      summaryPills.innerHTML = '';
      const installTargets = (targetsRes && targetsRes.targets) || {};
      const polClients = (govRes.policy && govRes.policy.clients) || {};
      const allTokens = tokRes.tokens || [];
      const workspaces = [...(govRes.workspaces || [{ scope: 'personal', workspace_name: 'personal', sessions: [], memories_active: 0 }])];
      const wsByScope = new Map(workspaces.map((w) => [w.scope, w]));
      for (const [sc, obj] of extraWorkspaces.entries()) {
        if (!wsByScope.has(sc)) { workspaces.push(obj); wsByScope.set(sc, obj); }
      }

      const knownSet = new Set(PRESET_AGENTS.flatMap((a) => [a.id, ...a.clients]));
      const customNames = new Set();
      for (const tk of allTokens) {
        if (tk.active && tk.role !== 'admin' && tk.client_name && !knownSet.has(tk.client_name)) customNames.add(tk.client_name);
      }
      for (const r of extraScanRoots || []) {
        const agName = (r.agent || '').trim().toLowerCase();
        if (agName && agName !== 'custom' && !knownSet.has(agName)) customNames.add(agName);
      }
      activeCustomNames = Array.from(customNames).sort();
      renderRootsPanel();

      const agents = [
        ...PRESET_AGENTS,
        ...Array.from(customNames).sort().map((name) => ({
          id: name, label: name, clients: [name], defaultRole: 'contributor', defaultMode: 'mcp',
          allowDshHost: false, format: 'json', isCustom: true,
          descZh: '自定义 MCP 客户端（已绑定本地日志或活跃密钥）', descEn: 'Custom MCP Client',
        })),
      ];
      customCreatorHost.innerHTML = '';
      customCreatorHost.appendChild(buildCustomAgentCreatorBar({
        presetClientSet: knownSet,
        activeCustomSet: customNames,
        zh,
        onCreate: async (name) => {
          try {
            await state.api.request('PUT', '/v1/governance', { clients: { [name]: { included: true } } });
            const issued = await state.api.request('POST', '/v1/tokens', { role: 'contributor', client_name: name, machine: 'local', allowed_scopes: ['*'] });
            state.issuedTokensByAgent[name] = { token: issued.token, meta: { role: 'contributor', allowDshHost: false } };
            agentUi.set(name, { role: 'contributor', allScopes: true, selectedScopes: new Set(['personal']), token: issued.token, tokenMeta: { role: 'contributor', allowDshHost: false }, format: 'json', connectMode: 'mcp', showSettings: false, showConfig: true, selectAllHist: false, showHist: false, histFilter: '', pickedHist: new Set() });
            await copyText(issued.token);
            await refreshStatus();
            await loadAgents();
          } catch (e) { showToast(friendlyError(e)); }
        },
      }));

      let liveCnt = 0;
      let writtenCnt = 0;
      let pendingCnt = 0;
      let pausedCnt = 0;
      let unsetCnt = 0;
      const renderSummaryPills = () => {
        summaryPills.innerHTML = '';
        summaryPills.append(el('span', { className: 'pill pill-ok', text: `${zh ? '已生效' : 'Live'}: ${liveCnt}` }));
        if (writtenCnt > 0) summaryPills.appendChild(el('span', { className: 'pill pill-rec', text: `${zh ? '已写入待重启' : 'Written'}: ${writtenCnt}` }));
        if (pendingCnt > 0) summaryPills.appendChild(el('span', { className: 'pill pill-warn', text: `${zh ? '待粘贴配置' : 'Awaiting Paste'}: ${pendingCnt}` }));
        summaryPills.append(
          el('span', { className: 'pill pill-danger', text: `${zh ? '已暂停' : 'Paused'}: ${pausedCnt}` }),
          el('span', { className: 'pill', text: `${zh ? '未接入' : 'Not Connected'}: ${unsetCnt}` }),
        );
      };

      const setIncluded = async (clients, included) => {
        const patch = { clients: {} };
        for (const c of clients) patch.clients[c] = { included };
        await state.api.request('PUT', '/v1/governance', patch);
      };

      for (const ag of agents) {
        const activeToks = allTokens.filter((tk) => tk.active && ag.clients.includes(tk.client_name));
        const hasCredential = activeToks.length > 0;
        const isMounted = ag.clients.every((c) => (polClients[c]?.included) !== false);
        const latestTok = activeToks[0] || null;
        const liveTok = activeToks.find((tk) => tk.last_used_at) || null;
        const isVerifiedLive = Boolean(liveTok);
        const installInfo = installTargets[ag.id] || null;
        const isWrittenOnDisk = Boolean(installInfo && installInfo.already_configured);
        const ui = getUi(ag, activeToks);
        const agSessions = sessionsByAgent.get(ag.id) || [];

        if (!hasCredential) unsetCnt += 1;
        else if (!isMounted) pausedCnt += 1;
        else if (isVerifiedLive) liveCnt += 1;
        else if (isWrittenOnDisk) writtenCnt += 1;
        else pendingCnt += 1;

        const connectOrUpdate = async () => {
          if (agentActionBusy) return;
          const chosen = ui.allScopes ? ['*'] : Array.from(ui.selectedScopes);
          if (!chosen.length) {
            showToast(zh ? '请至少勾选一个工作区或个人通用记忆' : 'Select at least one workspace');
            return;
          }
          agentActionBusy = true;
          try {
            await setIncluded(ag.clients, true);
            const allowHost = computeAllowDshHost(ag, ui);
            const issued = await state.api.request('POST', '/v1/tokens', {
              role: ui.role, client_name: ag.clients[0], machine: 'local',
              allowed_scopes: chosen, allow_dsh_host: allowHost,
              note: `Connected via Agent Mount (${ag.label} / ${ui.connectMode})`,
            });
            state.lastIssuedToken = issued.token;
            state.lastIssuedClient = ag.clients[0];
            const meta = { role: ui.role, allowDshHost: allowHost };
            state.issuedTokensByAgent[ag.id] = { token: issued.token, meta };
            ui.token = issued.token;
            ui.tokenMeta = meta;
            ui.showConfig = true;
            await copyText(issued.token);
            await refreshStatus();
            await loadAgents();
          } catch (e) { showToast(friendlyError(e)); }
          finally { agentActionBusy = false; }
        };

        const importAgentHist = async (keys) => {
          if (!keys.length) return;
          try {
            const res = await state.api.request('POST', '/v1/sessions/import', { keys, mode: modeSel.value });
            const cnt = res.mode === 'direct' ? res.created_memories : res.enqueued;
            showToast(zh
              ? `${ag.label} 导入完成：${res.sessions_imported} 个会话写入 ${cnt} 条（去重 ${res.duplicates}，安全拦截 ${res.blocked}）`
              : `${ag.label}: imported ${cnt} turns from ${res.sessions_imported} sessions`);
            ui.selectAllHist = false;
            ui.pickedHist.clear();
            ui.showHist = false;
            await scanLocalSessions(true);
            await refreshStatus();
            await loadAgents();
          } catch (e) { showToast(friendlyError(e)); }
        };

        let statusPillEl = null;
        const subInfoEl = el('div', { className: 'muted' });
        const actionHintEl = el('div', { className: 'hidden' });
        const syncLiveBadges = (writtenNow, writtenPath) => {
          const cfgPath = writtenPath || (installInfo && installInfo.target_path) || '';
          if (statusPillEl) {
            if (!isMounted) {
              statusPillEl.className = 'pill pill-danger';
              statusPillEl.textContent = zh ? '已暂停' : 'Paused';
            } else if (isVerifiedLive) {
              statusPillEl.className = 'pill pill-ok';
              statusPillEl.textContent = zh ? '● 已生效' : '● Live';
            } else if (writtenNow) {
              statusPillEl.className = 'pill pill-rec';
              statusPillEl.textContent = zh ? '✓ 已写入 · 待重启' : '✓ Written · Restart App';
            } else {
              statusPillEl.className = 'pill pill-warn';
              statusPillEl.textContent = zh ? '⏳ 待粘贴生效' : '⏳ Awaiting Config';
            }
          }
          const canAuto = AUTO_INSTALLABLE_AGENTS.has(ag.id);
          subInfoEl.textContent = hasCredential
            ? `${roleShort(latestTok.role, zh)} · ${scopesSummary(latestTok.allowed_scopes, wsByScope, zh)}${
                isVerifiedLive ? ` · ${zh ? `最近通信 ${liveTok.last_used_at}` : `Last seen ${liveTok.last_used_at}`}` : ''
              }`
            : (zh ? ag.descZh : ag.descEn);
          if (hasCredential && isMounted && !isVerifiedLive) {
            const accent = writtenNow ? '#38bdf8' : '#f59e0b';
            const bg = writtenNow ? 'rgba(56,189,248,0.12)' : 'rgba(245,158,11,0.12)';
            actionHintEl.className = '';
            actionHintEl.style.cssText = `margin-top:5px;padding:5px 9px;border-radius:6px;font-size:12px;font-weight:500;border-left:3px solid ${accent};background:${bg};color:var(--text);`;
            actionHintEl.textContent = `${zh ? '👉 下一步：' : '👉 Next: '}${agentActivationHint(ag.id, cfgPath, writtenNow, canAuto, zh)}`;
          } else {
            actionHintEl.className = 'hidden';
            actionHintEl.textContent = '';
          }
        };

        let curWrittenState = isWrittenOnDisk;
        const disconnectAgent = async () => {
          if (agentActionBusy) return;
          if (isVerifiedLive && !confirm(zh ? `确定断开 ${ag.label} 并撤销其全部活跃密钥？断开后将恢复为「未接入」状态。` : `Disconnect ${ag.label} and revoke all active tokens?`)) {
            return;
          }
          agentActionBusy = true;
          try {
            for (const tk of activeToks) {
              await state.api.request('POST', `/v1/tokens/${encodeURIComponent(tk.token_id)}/revoke`, {});
            }
            delete state.issuedTokensByAgent[ag.id];
            ui.token = '';
            ui.tokenMeta = null;
            ui.showSettings = false;
            ui.showConfig = false;
            const diskHint = curWrittenState
              ? (zh ? '（本地配置文件中的受管段如需清除，可点「权限设置 ▾ → 查看配置模板 → 一键卸载移除」）' : ' (Use Auto-Write -> Uninstall to also remove from local config file)')
              : '';
            showToast(`${zh ? `已取消 ${ag.label} 接入并撤销密钥` : `Disconnected ${ag.label} & revoked tokens`}${diskHint}`);
            await refreshStatus();
            await loadAgents();
          } catch (e) { showToast(friendlyError(e)); }
          finally { agentActionBusy = false; }
        };

        const reissueToken = async (revokePending) => {
          if (agentActionBusy) return;
          agentActionBusy = true;
          try {
            if (revokePending) {
              for (const tk of activeToks) {
                if (!tk.last_used_at) await state.api.request('POST', `/v1/tokens/${encodeURIComponent(tk.token_id)}/revoke`, {});
              }
            }
            const scopes = ui.allScopes ? ['*'] : Array.from(ui.selectedScopes);
            const allowDshHost = computeAllowDshHost(ag, ui);
            const issued = await state.api.request('POST', '/v1/tokens', {
              role: ui.role, client_name: ag.clients[0], machine: 'local',
              allowed_scopes: scopes.length ? scopes : ['personal'], allow_dsh_host: allowDshHost,
            });
            state.issuedTokensByAgent[ag.id] = { token: issued.token, meta: { role: ui.role, allowDshHost } };
            ui.token = issued.token;
            ui.tokenMeta = { role: ui.role, allowDshHost };
            ui.showConfig = true;
            await copyText(issued.token);
            showToast(zh ? `已为 ${ag.label} 签发新密钥并复制，请粘贴 Block 1 配置到客户端` : `Issued & copied new token for ${ag.label}`);
            await refreshStatus();
            await loadAgents();
          } catch (e) { showToast(friendlyError(e)); }
          finally { agentActionBusy = false; }
        };

        const { settingsAcc, configAcc } = buildAgentSettingsAndConfig({
          ag, ui, workspaces, extraWorkspaces, zh, lang: state.lang,
          statusRuntime: state.status?.runtime, installInfo, hasCredential, isVerifiedLive,
          extraScanRoots, scanHints,
          onConnectOrUpdate: connectOrUpdate,
          onDisconnect: disconnectAgent,
          onReissue: reissueToken,
          onSaveRoots: async (nextList) => {
            try {
              await state.api.request('PUT', '/v1/config/automation', { extra_scan_roots: nextList });
              await scanLocalSessions(false);
              renderRootsPanel();
              await loadAgents();
              return true;
            } catch (e) { showToast(friendlyError(e)); return false; }
          },
          onInstallChanged: (installedNow, p) => {
            if (hasCredential && isMounted && !isVerifiedLive && installedNow !== curWrittenState) {
              curWrittenState = installedNow;
              if (installedNow) { writtenCnt += 1; pendingCnt = Math.max(0, pendingCnt - 1); }
              else { pendingCnt += 1; writtenCnt = Math.max(0, writtenCnt - 1); }
              renderSummaryPills();
            }
            syncLiveBadges(installedNow, p);
          },
        });

        const settingsToggleBtn = el('button', {
          type: 'button',
          className: `btn btn-sm${hasCredential ? '' : ' btn-ghost'}`,
          text: ui.showSettings
            ? (zh ? '收起设置 ▴' : 'Hide ▴')
            : (hasCredential ? (zh ? '权限 / 配置 ▾' : 'Settings ▾') : (zh ? '权限设置 ▾' : 'Options ▾')),
          onClick: () => {
            ui.showSettings = !ui.showSettings;
            settingsAcc.classList.toggle('open', ui.showSettings);
            settingsToggleBtn.textContent = ui.showSettings
              ? (zh ? '收起设置 ▴' : 'Hide ▴')
              : (hasCredential ? (zh ? '权限 / 配置 ▾' : 'Settings ▾') : (zh ? '权限设置 ▾' : 'Options ▾'));
          },
        });

        const rightControls = el('div', { className: 'row' });
        if (!hasCredential) {
          rightControls.append(
            el('span', { className: 'pill', text: zh ? '未接入' : 'Not Connected' }),
            el('button', { type: 'button', className: 'btn btn-sm btn-primary', text: zh ? '一键接入' : 'Connect', onClick: connectOrUpdate }),
            settingsToggleBtn,
          );
        } else {
          const chk = el('input', {
            type: 'checkbox',
            checked: isMounted,
            onChange: async () => {
              try {
                await setIncluded(ag.clients, chk.checked);
                showToast(`${ag.label}: ${chk.checked ? (zh ? '已恢复接入' : 'Resumed') : (zh ? '已暂停接入' : 'Paused')}`);
                await loadAgents();
              } catch (e) { chk.checked = !chk.checked; showToast(friendlyError(e)); }
            },
          });
          statusPillEl = el('span', { className: 'pill' });
          rightControls.append(
            el('label', { className: 'switch' }, [
              chk,
              el('span', { className: 'switch-track' }),
              statusPillEl,
            ]),
            settingsToggleBtn,
          );
          if (!isVerifiedLive) {
            rightControls.appendChild(
              el('button', {
                type: 'button',
                className: 'btn btn-sm btn-ghost',
                text: zh ? '取消接入' : 'Cancel',
                title: zh ? '撤销刚签发的密钥，恢复为「未接入」状态' : 'Revoke issued token and return to Not Connected',
                onClick: disconnectAgent,
              }),
            );
          }
        }
        syncLiveBadges(isWrittenOnDisk, installInfo && installInfo.target_path);

        const rowBox = el('div', { className: `agent-row${hasCredential && !isMounted ? ' unmounted' : ''}` }, [
          el('div', { className: 'row-between' }, [
            el('div', {}, [el('strong', { text: ag.label }), subInfoEl, actionHintEl]),
            rightControls,
          ]),
        ]);

        if (agSessions.length > 0) {
          rowBox.append(...buildAgentHistorySection({ ag, ui, agSessions, zh, onImport: importAgentHist }));
        } else if (scannedOnce) {
          rowBox.appendChild(el('div', { className: 'muted', text: zh ? '历史会话：本机暂未发现可导入的本地会话日志' : 'History: no local session logs found', style: 'margin-top:6px;' }));
        }

        rowBox.append(settingsAcc, configAcc);
        listWrap.appendChild(rowBox);
      }

      renderSummaryPills();
    } catch (e) {
      listWrap.appendChild(el('p', { className: 'err', text: friendlyError(e) }));
    }
  };

  toolbarRow.append(
    summaryPills,
    el('div', { className: 'row' }, [
      modeSel,
      el('button', {
        type: 'button',
        className: 'btn btn-sm',
        text: zh ? '自定义扫描路径' : 'Custom Paths',
        onClick: () => {
          showRootsPanel = !showRootsPanel;
          if (!rootsBody.childElementCount) renderRootsPanel();
          rootsAcc.classList.toggle('open', showRootsPanel);
        },
      }),
      el('button', {
        type: 'button',
        className: 'btn btn-sm',
        text: zh ? '刷新本机历史会话（只读）' : 'Refresh Local History (RO)',
        onClick: async () => { await scanLocalSessions(false); renderRootsPanel(); await loadAgents(); },
      }),
    ]),
  );

  mountCard.append(
    el('h3', {}, [t('agents.title'), helpIcon('agents')]),
    el('p', { className: 'muted', text: zh ? '每个 Agent 下已归类好自己的历史会话（默认收起）：勾选「全部历史会话」无需展开即可一键导入，想单挑时再点「按条挑选会话」。严格只读，绝不改动原软件文件。' : t('agents.subtitle'), style: 'margin-top:0;' }),
    toolbarRow,
    rootsAcc,
    listWrap,
    customCreatorHost,
  );

  root.appendChild(mountCard);
  await scanLocalSessions(true);
  renderRootsPanel();
  await loadAgents();
}
