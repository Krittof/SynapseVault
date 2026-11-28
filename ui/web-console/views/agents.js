/**
 * View 0: Unified Agent Mount & Per-Agent Collapsible Historical Session Picker.
 * - Each agent owns its own historical sessions (collapsed by default).
 * - Checking "全部历史" selects all sessions of that agent without expanding.
 * - Clicking "挑选会话" expands only that agent's human-readable session checklist.
 */
import { buildAgentConnectionSnippet, buildAutoMemoryRuleSnippet, copyText, el, friendlyError, getAgentModes, helpIcon, showToast, state, t } from '../lib/api.js';

const PRESET_AGENTS = [
  { id: 'antigravity', label: 'Antigravity', clients: ['antigravity'], defaultRole: 'contributor', allowDshHost: false, format: 'json', defaultMode: 'both', descZh: '支持方式 A 自动注入/规则 · 方式 B 标准 MCP', descEn: 'Mode A Auto-Inject/Rules · Mode B MCP' },
  { id: 'codex', label: 'Codex', clients: ['codex'], defaultRole: 'curator', allowDshHost: false, format: 'toml', defaultMode: 'both', descZh: '支持方式 A 轻量召回 · 方式 B 标准 MCP (TOML)', descEn: 'Mode A CLI Recall · Mode B MCP (TOML)' },
  { id: 'dsh', label: 'DeepSeek Harness (dsh)', clients: ['dsh-cli', 'dsh-gui'], defaultRole: 'contributor', allowDshHost: true, format: 'dsh', defaultMode: 'auto', descZh: '支持方式 A 宿主全自动注入 · 方式 B 标准 MCP', descEn: 'Mode A Native Host Auto-Inject · Mode B MCP' },
  { id: 'claude', label: 'Claude Code / Desktop', clients: ['claude'], defaultRole: 'contributor', allowDshHost: false, format: 'json', defaultMode: 'both', descZh: '支持方式 A Hook 全自动注入 · 方式 B 标准 MCP', descEn: 'Mode A Hook Auto-Inject · Mode B MCP' },
  { id: 'cursor', label: 'Cursor', clients: ['cursor'], defaultRole: 'contributor', allowDshHost: false, format: 'json', defaultMode: 'both', descZh: '支持方式 A Hook 全自动注入 · 方式 B 标准 MCP', descEn: 'Mode A Hook Auto-Inject · Mode B MCP' },
];

function roleLabel(role, zh) {
  if (role === 'reader') return zh ? '只读（仅查询）' : 'Reader (read-only)';
  if (role === 'curator') return zh ? '整理者（把草稿提炼入库，禁删库）' : 'Curator (organize inbox, no delete)';
  return zh ? '贡献者（推荐：查询 + 投递草稿）' : 'Contributor (search + capture)';
}

function roleShort(role, zh) {
  return role === 'reader' ? (zh ? '只读' : 'reader') : role === 'curator' ? (zh ? '整理者' : 'curator') : (zh ? '贡献者' : 'contributor');
}

function wsDisplayLabel(ws, zh) {
  if (ws.scope === 'personal') return zh ? `个人通用记忆（${ws.memories_active} 条）` : `Personal (${ws.memories_active})`;
  const sess = (ws.sessions || []).length ? ` · ${ws.sessions.slice(0, 2).join(' / ')}` : '';
  return zh ? `工作区：${ws.workspace_name}${sess}（${ws.memories_active} 条）` : `Workspace: ${ws.workspace_name}${sess} (${ws.memories_active})`;
}

function scopesSummary(allowedScopes, wsByScope, zh) {
  if (!allowedScopes || !allowedScopes.length || allowedScopes.includes('*')) return zh ? '全部工作区' : 'All Workspaces';
  return allowedScopes.map((sc) => (sc === 'personal' ? (zh ? '个人通用' : 'Personal') : (wsByScope.get(sc)?.workspace_name || sc.replace(/^project:/, '')))).join('、');
}

export async function renderAgentsView(root, { refreshStatus }) {
  const zh = state.lang === 'zh';

  const mountCard = el('div', { className: 'card' });
  const toolbarRow = el('div', { className: 'row-between', style: 'margin:6px 0 12px;' });
  const summaryPills = el('div', { className: 'row' });
  const modeSel = el('select', {}, [
    el('option', { value: 'inbox', text: zh ? '历史导入去向：收件箱（推荐）' : 'Import to: Inbox (recommended)' }),
    el('option', { value: 'direct', text: zh ? '历史导入去向：直接入库' : 'Import to: Official Memories' }),
  ]);
  const listWrap = el('div');
  const customIn = el('input', { type: 'text', placeholder: t('agents.addCustomPlaceholder'), style: 'flex:1;min-width:220px;' });

  const agentUi = new Map();
  const extraWorkspaces = new Map();
  let sessionsByAgent = new Map(); // agentId -> list of discovered sessions
  let detectedRoots = {};
  let extraScanRoots = [];
  let showRootsPanel = false;
  let scannedOnce = false;
  const rootsWrap = el('div');

  const getUi = (ag, activeToks) => {
    if (!agentUi.has(ag.id)) {
      const latest = activeToks[0];
      const sc = latest?.allowed_scopes || ['*'];
      const isAll = sc.includes('*');
      agentUi.set(ag.id, {
        role: latest?.role || ag.defaultRole,
        allScopes: isAll,
        selectedScopes: new Set(isAll ? ['personal'] : sc),
        token: '',
        format: ag.format,
        connectMode: ag.defaultMode || 'both',
        showSettings: false,
        showConfig: false,
        // Per-agent historical session controls (collapsed by default!)
        selectAllHist: false,
        showHist: false,
        histFilter: '',
        pickedHist: new Set(),
      });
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
      scannedOnce = true;
      if (!silent) {
        showToast(zh ? `已只读扫描 ${(r.sessions || []).length} 个历史会话并归类到对应 Agent` : `Scanned ${(r.sessions || []).length} sessions`);
      }
    } catch (e) {
      if (!silent) showToast(friendlyError(e));
    }
  };

  const renderRootsPanel = () => {
    rootsWrap.innerHTML = '';
    if (!showRootsPanel) return;
    const agSel = el('select', {}, [
      ...PRESET_AGENTS.map((a) => el('option', { value: a.id, text: a.label })),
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
          el('button', { className: 'btn btn-sm btn-danger', text: zh ? '移除' : 'Remove', onClick: () => saveRoots(extraScanRoots.filter((_, i) => i !== idx)) }),
        ])))
      : el('div', { className: 'muted', text: zh ? '暂无额外自定义扫描目录（已自动探测系统常见路径与环境变量）。' : 'No extra custom roots configured.', style: 'margin:6px 0;' });

    rootsWrap.appendChild(el('div', { className: 'hint-box', style: 'margin-bottom:12px;' }, [
      el('div', { className: 'row-between', style: 'margin-bottom:6px;' }, [
        el('strong', { className: 'row' }, [zh ? '自定义会话扫描路径（适配不同安装目录 / 便携版 / 非默认配置）' : 'Custom Session Scan Roots (Read-Only)', helpIcon('customPaths')]),
        el('button', { className: 'btn btn-sm btn-ghost', text: '×', onClick: () => { showRootsPanel = false; renderRootsPanel(); } }),
      ]),
      el('div', { className: 'row', style: 'margin-bottom:6px;' }, [
        agSel,
        pathIn,
        el('button', {
          className: 'btn btn-sm btn-primary',
          text: zh ? '+ 添加并重新扫描' : '+ Add & Rescan',
          onClick: () => {
            const p = pathIn.value.trim();
            if (!p) return;
            saveRoots([...extraScanRoots, { agent: agSel.value, path: p }]);
          },
        }),
      ]),
      customList,
      detectedLines ? el('details', { style: 'margin-top:4px;font-size:12px;' }, [
        el('summary', { className: 'muted', text: zh ? '查看当前已自动探测到的本机路径' : 'Show auto-detected roots', style: 'cursor:pointer;' }),
        el('pre', { className: 'code', text: detectedLines, style: 'margin-top:6px;' }),
      ]) : null,
    ]));
  };

  const loadAgents = async () => {
    listWrap.innerHTML = '';
    summaryPills.innerHTML = '';
    try {
      const [govRes, tokRes] = await Promise.all([
        state.api.request('GET', '/v1/governance'),
        state.api.request('GET', '/v1/tokens'),
      ]);
      const polClients = (govRes.policy && govRes.policy.clients) || {};
      const allTokens = tokRes.tokens || [];
      const workspaces = [...(govRes.workspaces || [{ scope: 'personal', workspace_name: 'personal', sessions: [], memories_active: 0 }])];
      const wsByScope = new Map(workspaces.map((w) => [w.scope, w]));
      for (const [sc, obj] of extraWorkspaces.entries()) {
        if (!wsByScope.has(sc)) { workspaces.push(obj); wsByScope.set(sc, obj); }
      }

      const knownSet = new Set(PRESET_AGENTS.flatMap((a) => a.clients));
      const customNames = new Set();
      for (const tk of allTokens) {
        if (tk.role !== 'admin' && tk.client_name && !knownSet.has(tk.client_name)) customNames.add(tk.client_name);
      }

      const agents = [
        ...PRESET_AGENTS,
        ...Array.from(customNames).sort().map((name) => ({
          id: name, label: name, clients: [name], defaultRole: 'contributor',
          allowDshHost: false, format: 'json', descZh: '自定义 MCP Agent', descEn: 'Custom MCP Agent',
        })),
      ];

      let activeCnt = 0;
      let pausedCnt = 0;
      let unsetCnt = 0;

      const setIncluded = async (clients, included) => {
        const patch = { clients: {} };
        for (const c of clients) patch.clients[c] = { included };
        await state.api.request('PUT', '/v1/governance', patch);
      };

      for (const ag of agents) {
        const activeToks = allTokens.filter((tk) => tk.active && ag.clients.includes(tk.client_name));
        const hasCredential = activeToks.length > 0;
        const isMounted = ag.clients.every((c) => (polClients[c]?.included) !== false);
        const ui = getUi(ag, activeToks);
        const agSessions = sessionsByAgent.get(ag.id) || [];

        if (!hasCredential) unsetCnt += 1;
        else if (isMounted) activeCnt += 1;
        else pausedCnt += 1;

        const connectOrUpdate = async () => {
          const chosen = ui.allScopes ? ['*'] : Array.from(ui.selectedScopes);
          if (!chosen.length) {
            showToast(zh ? '请至少勾选一个工作区或个人通用记忆' : 'Select at least one workspace');
            return;
          }
          try {
            await setIncluded(ag.clients, true);
            const allowHost = ag.id === 'dsh' ? ui.connectMode !== 'mcp' : ag.allowDshHost;
            const issued = await state.api.request('POST', '/v1/tokens', {
              role: ui.role, client_name: ag.clients[0], machine: 'local',
              allowed_scopes: chosen, allow_dsh_host: allowHost,
              note: `Connected via Agent Mount (${ag.label} / ${ui.connectMode})`,
            });
            state.lastIssuedToken = issued.token;
            state.lastIssuedClient = ag.clients[0];
            ui.token = issued.token;
            ui.showConfig = true;
            await copyText(issued.token);
            await refreshStatus();
            await loadAgents();
          } catch (e) { showToast(friendlyError(e)); }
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
            await refreshStatus();
            await loadAgents();
          } catch (e) { showToast(friendlyError(e)); }
        };

        // Main status & action controls on the right
        const rightControls = el('div', { className: 'row' });
        if (!hasCredential) {
          rightControls.append(
            el('span', { className: 'pill', text: zh ? '未接入' : 'Not Connected' }),
            el('button', { className: 'btn btn-sm btn-primary', text: zh ? '一键接入' : 'Connect', onClick: connectOrUpdate }),
            el('button', { className: 'btn btn-sm btn-ghost', text: zh ? '权限设置' : 'Options', onClick: () => { ui.showSettings = !ui.showSettings; loadAgents(); } }),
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
          rightControls.append(
            el('label', { className: 'switch' }, [
              chk,
              el('span', { className: 'switch-track' }),
              el('span', { className: isMounted ? 'pill pill-ok' : 'pill pill-danger', text: isMounted ? (zh ? '已接入' : 'Active') : (zh ? '已暂停' : 'Paused') }),
            ]),
            el('button', { className: 'btn btn-sm', text: ui.showSettings ? (zh ? '收起设置' : 'Hide') : (zh ? '权限 / 配置' : 'Settings'), onClick: () => { ui.showSettings = !ui.showSettings; loadAgents(); } }),
          );
        }

        const subInfo = hasCredential
          ? `${roleShort(activeToks[0].role, zh)} · ${scopesSummary(activeToks[0].allowed_scopes, wsByScope, zh)}`
          : (zh ? ag.descZh : ag.descEn);

        const rowBox = el('div', { className: `agent-row${hasCredential && !isMounted ? ' unmounted' : ''}` }, [
          el('div', { className: 'row-between' }, [
            el('div', {}, [el('strong', { text: ag.label }), el('div', { className: 'muted', text: subInfo })]),
            rightControls,
          ]),
        ]);

        // Per-Agent Historical Session bar (collapsed by default; checking "全部" needs NO expand!)
        if (agSessions.length > 0) {
          const allHistChk = el('input', {
            type: 'checkbox',
            checked: ui.selectAllHist,
            onChange: () => {
              ui.selectAllHist = allHistChk.checked;
              if (ui.selectAllHist) {
                ui.showHist = false; // Selecting All keeps the list cleanly collapsed!
                ui.pickedHist.clear();
              }
              loadAgents();
            },
          });

          const selectedCnt = ui.selectAllHist ? agSessions.length : ui.pickedHist.size;
          const histBar = el('div', {
            className: 'row-between',
            style: 'margin-top:8px;padding-top:8px;border-top:1px dashed var(--border);',
          }, [
            el('div', { className: 'row' }, [
              el('label', { className: 'row', style: 'cursor:pointer;font-size:12px;' }, [
                allHistChk,
                el('span', { text: zh ? `全部历史会话（${agSessions.length} 个）` : `All History (${agSessions.length})` }),
              ]),
              helpIcon('histSessions'),
              !ui.selectAllHist
                ? el('button', {
                    className: 'btn btn-sm btn-ghost',
                    text: ui.showHist
                      ? (zh ? '收起会话列表 ▴' : 'Collapse ▴')
                      : (zh ? `按条挑选会话${ui.pickedHist.size ? `（已选 ${ui.pickedHist.size}）` : ''} ▾` : `Pick Sessions ▾`),
                    onClick: () => { ui.showHist = !ui.showHist; loadAgents(); },
                  })
                : el('span', { className: 'pill pill-ok', text: zh ? '已全选，无需展开' : 'All selected' }),
            ]),
            selectedCnt > 0
              ? el('button', {
                  className: 'btn btn-sm btn-primary',
                  text: zh ? `导入选中（${selectedCnt} 个会话）` : `Import (${selectedCnt})`,
                  onClick: () => importAgentHist(ui.selectAllHist ? agSessions.map((s) => s.key) : Array.from(ui.pickedHist)),
                })
              : null,
          ]);
          rowBox.appendChild(histBar);

          // Expanded per-agent checklist ONLY when user clicks "按条挑选会话" (and NOT when "全部" is checked)
          if (ui.showHist && !ui.selectAllHist) {
            const fIn = el('input', {
              type: 'text',
              value: ui.histFilter,
              placeholder: zh ? `筛选 ${ag.label} 的会话标题或工作区...` : `Filter ${ag.label} sessions...`,
              style: 'width:100%;margin-bottom:6px;',
            });
            const innerList = el('div', { style: 'max-height:240px;overflow-y:auto;border:1px solid var(--border);border-radius:7px;padding:4px;' });
            const renderInner = () => {
              innerList.innerHTML = '';
              const kw = ui.histFilter.trim().toLowerCase();
              const filtered = agSessions.filter((s) => !kw || s.title.toLowerCase().includes(kw) || (s.workspace || '').toLowerCase().includes(kw));
              if (!filtered.length) {
                innerList.appendChild(el('div', { className: 'muted', text: t('common.noData'), style: 'padding:6px;' }));
                return;
              }
              for (const s of filtered) {
                const cb = el('input', {
                  type: 'checkbox',
                  checked: ui.pickedHist.has(s.key),
                  onChange: () => {
                    if (cb.checked) ui.pickedHist.add(s.key); else ui.pickedHist.delete(s.key);
                    loadAgents();
                  },
                });
                const wsTag = s.workspace ? `${zh ? '工作区' : 'Workspace'}: ${s.workspace}` : (zh ? '个人通用' : 'Personal');
                innerList.appendChild(el('label', { className: 'row', style: 'padding:6px 8px;border-bottom:1px solid var(--border);cursor:pointer;' }, [
                  cb,
                  el('div', { style: 'min-width:0;' }, [
                    el('div', { text: s.title, style: 'font-size:13px;' }),
                    el('div', { className: 'muted', text: `${wsTag} · ${s.user_turns} ${zh ? '条发言' : 'turns'} · ${s.updated_at}` }),
                  ]),
                ]));
              }
            };
            fIn.addEventListener('input', () => { ui.histFilter = fIn.value; renderInner(); });
            renderInner();
            rowBox.appendChild(el('div', { style: 'margin-top:8px;' }, [fIn, innerList]));
          }
        } else if (scannedOnce) {
          rowBox.appendChild(el('div', { className: 'muted', text: zh ? '历史会话：本机暂未发现可导入的本地会话日志' : 'History: no local session logs found', style: 'margin-top:6px;' }));
        }

        // Collapsible Role & Workspace Settings Drawer
        if (ui.showSettings) {
          const roleSel = el('select', {}, ['contributor', 'curator', 'reader'].map((r) => {
            const o = el('option', { value: r, text: roleLabel(r, zh) });
            if (r === ui.role) o.selected = true;
            return o;
          }));
          roleSel.addEventListener('change', () => { ui.role = roleSel.value; });

          const allChk = el('input', { type: 'checkbox', checked: ui.allScopes, onChange: () => { ui.allScopes = allChk.checked; loadAgents(); } });
          const wsBoxes = workspaces.map((ws) => {
            const b = el('input', {
              type: 'checkbox',
              checked: ui.allScopes || ui.selectedScopes.has(ws.scope),
              disabled: ui.allScopes,
              onChange: () => { if (b.checked) ui.selectedScopes.add(ws.scope); else ui.selectedScopes.delete(ws.scope); },
            });
            return el('label', { className: 'row', style: 'padding:4px 8px;border:1px solid var(--border);border-radius:7px;background:var(--bg);cursor:pointer;font-size:12px;' }, [b, wsDisplayLabel(ws, zh)]);
          });
          const newWsIn = el('input', { type: 'text', placeholder: zh ? '新增工作区名（如 my-app）' : 'Add workspace', style: 'width:180px;' });

          const modeSelectEl = el('select', { onChange: (ev) => { ui.connectMode = ev.target.value; loadAgents(); } },
            getAgentModes(ag.id, state.lang).map((m) => { const o = el('option', { value: m.value, text: m.label }); if (ui.connectMode === m.value) o.selected = true; return o; }),
          );
          rowBox.appendChild(el('div', { className: 'card', style: 'margin-top:10px;margin-bottom:0;background:rgba(15,23,42,0.45);' }, [
            el('div', { className: 'row', style: 'margin-bottom:8px;' }, [el('span', { className: 'muted', text: zh ? '接入模式：' : 'Mode:' }), modeSelectEl, helpIcon('connectMode')]),
            el('div', { className: 'row', style: 'margin-bottom:8px;' }, [el('span', { className: 'muted', text: zh ? '角色权限：' : 'Role:' }), roleSel, helpIcon('rbac')]),
            el('div', { className: 'row-between', style: 'margin-bottom:6px;' }, [
              el('span', { className: 'muted', text: zh ? '可见工作区范围：' : 'Allowed Workspaces:' }),
              el('label', { className: 'row', style: 'cursor:pointer;font-size:12px;' }, [allChk, zh ? '全部工作区与个人记忆' : 'All Workspaces']),
            ]),
            el('div', { className: 'row', style: 'margin-bottom:8px;' }, wsBoxes),
            el('div', { className: 'row' }, [
              newWsIn,
              el('button', {
                className: 'btn btn-sm',
                text: zh ? '+ 加入工作区' : '+ Add',
                onClick: () => {
                  const slug = newWsIn.value.trim().toLowerCase().replace(/[^a-z0-9._-]+/g, '-').replace(/^-+|-+$/g, '');
                  if (!slug) return;
                  ui.allScopes = false;
                  ui.selectedScopes.add(`project:${slug}`);
                  extraWorkspaces.set(`project:${slug}`, { scope: `project:${slug}`, workspace_name: slug, sessions: [], memories_active: 0 });
                  newWsIn.value = '';
                  loadAgents();
                },
              }),
              el('button', { className: 'btn btn-sm btn-primary', text: zh ? '保存并生成接入配置' : 'Apply & Generate Config', onClick: connectOrUpdate }),
              el('button', { className: 'btn btn-sm btn-ghost', text: zh ? '查看配置模板' : 'View Config', onClick: () => { ui.showConfig = !ui.showConfig; loadAgents(); } }),
            ]),
          ]));
        }

        // Copy-ready MCP / Hook / Bridge config + Auto-Recall/Capture Rule drawer (ALL Agents!)
        if (ui.showConfig) {
          const snippet = buildAgentConnectionSnippet(ag.id, ui.connectMode, window.location.origin, state.status?.runtime, ui.token, ui.format, state.lang);
          const ruleSnippet = buildAutoMemoryRuleSnippet(ag.id, state.lang, ui.connectMode);
          const cfgModeSel = el('select', { onChange: (ev) => { ui.connectMode = ev.target.value; loadAgents(); } },
            getAgentModes(ag.id, state.lang).map((m) => { const o = el('option', { value: m.value, text: m.label }); if (ui.connectMode === m.value) o.selected = true; return o; }),
          );
          rowBox.appendChild(el('div', { className: 'hint-box', style: 'margin-top:10px;margin-bottom:0;' }, [
            el('div', { className: 'row', style: 'margin-bottom:8px;' }, [
              el('strong', { text: zh ? '接入模式：' : 'Connection Mode:' }),
              cfgModeSel,
              helpIcon('connectMode'),
            ]),
            el('div', { className: 'row-between', style: 'margin-bottom:4px;' }, [
              el('strong', { text: ui.token ? (zh ? '1) 接入配置（复制粘贴到对应 Agent 即可生效）' : '1) Connection Config') : (zh ? '1) 接入配置模板' : '1) Config Template') }),
              el('div', { className: 'row' }, [
                ui.token ? el('button', { className: 'btn btn-sm', text: zh ? '仅复制密钥' : 'Copy Token', onClick: () => copyText(ui.token) }) : null,
                el('button', { className: 'btn btn-sm btn-primary', text: t('common.copy'), onClick: () => copyText(snippet) }),
                el('button', { className: 'btn btn-sm btn-ghost', text: '×', onClick: () => { ui.showConfig = false; loadAgents(); } }),
              ]),
            ]),
            el('pre', { className: 'code', text: snippet }),
            el('div', { className: 'row-between', style: 'margin:8px 0 4px;' }, [
              el('strong', { text: zh ? '2) 自动召回 & 自动捕获规则（让 Agent 主动查记忆 / 记决策）' : '2) Auto-Recall & Auto-Capture Rule' }),
              el('button', { className: 'btn btn-sm', text: zh ? '复制规则' : 'Copy Rule', onClick: () => copyText(ruleSnippet) }),
            ]),
            el('pre', { className: 'code', text: ruleSnippet }),
          ]));
        }

        listWrap.appendChild(rowBox);
      }

      summaryPills.append(
        el('span', { className: 'pill pill-ok', text: `${zh ? '已接入' : 'Active'}: ${activeCnt}` }),
        el('span', { className: 'pill pill-danger', text: `${zh ? '已暂停' : 'Paused'}: ${pausedCnt}` }),
        el('span', { className: 'pill', text: `${zh ? '未接入' : 'Not Connected'}: ${unsetCnt}` }),
      );
    } catch (e) {
      listWrap.appendChild(el('p', { className: 'err', text: friendlyError(e) }));
    }
  };

  toolbarRow.append(
    summaryPills,
    el('div', { className: 'row' }, [
      modeSel,
      el('button', {
        className: 'btn btn-sm',
        text: zh ? '自定义扫描路径' : 'Custom Paths',
        onClick: () => { showRootsPanel = !showRootsPanel; renderRootsPanel(); },
      }),
      el('button', {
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
    rootsWrap,
    listWrap,
    el('div', { className: 'row', style: 'margin-top:10px;' }, [
      customIn,
      el('button', {
        className: 'btn btn-sm btn-primary',
        text: zh ? '+ 添加自定义 Agent' : '+ Add Custom Agent',
        onClick: async () => {
          const name = customIn.value.trim().toLowerCase().replace(/[^a-z0-9._-]+/g, '-');
          if (!name) return;
          try {
            await state.api.request('PUT', '/v1/governance', { clients: { [name]: { included: true } } });
            const issued = await state.api.request('POST', '/v1/tokens', { role: 'contributor', client_name: name, machine: 'local', allowed_scopes: ['*'] });
            customIn.value = '';
            agentUi.set(name, { role: 'contributor', allScopes: true, selectedScopes: new Set(['personal']), token: issued.token, format: 'json', connectMode: 'both', showSettings: false, showConfig: true, selectAllHist: false, showHist: false, histFilter: '', pickedHist: new Set() });
            await copyText(issued.token);
            await refreshStatus();
            await loadAgents();
          } catch (e) { showToast(friendlyError(e)); }
        },
      }),
    ]),
  );

  root.appendChild(mountCard);
  await scanLocalSessions(true);
  await loadAgents();
}
