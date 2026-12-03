/**
 * In-place Smooth Accordion Drawers for Agent Mount Manager (Settings, Config & Session Picker).
 * Every toggle animates via CSS Grid `.acc-wrap` / `.acc-inner` with ZERO network refetch or DOM wipe.
 */
import { buildAgentConnectionSnippet, buildAutoMemoryRuleSnippet, copyText, el, getAgentModes, helpIcon, t } from './api.js';

function roleLabel(role, zh) {
  if (role === 'reader') return zh ? '只读（仅查询）' : 'Reader (read-only)';
  if (role === 'curator') return zh ? '整理者（把草稿提炼入库，禁删库）' : 'Curator (organize inbox, no delete)';
  return zh ? '贡献者（推荐：查询 + 投递草稿）' : 'Contributor (search + capture)';
}

function wsDisplayLabel(ws, zh) {
  if (ws.scope === 'personal') return zh ? `个人通用记忆（${ws.memories_active} 条）` : `Personal (${ws.memories_active})`;
  const sess = (ws.sessions || []).length ? ` · ${ws.sessions.slice(0, 2).join(' / ')}` : '';
  return zh ? `工作区：${ws.workspace_name}${sess}（${ws.memories_active} 条）` : `Workspace: ${ws.workspace_name}${sess} (${ws.memories_active})`;
}

export function buildAgentSettingsAndConfig({ ag, ui, workspaces, extraWorkspaces, zh, lang, statusRuntime, onConnectOrUpdate }) {
  // --- Config Accordion (built first so mode selectors & toggle button can control it smoothly) ---
  const cfgModeSel = el('select', {}, getAgentModes(ag.id, lang).map((m) => {
    const o = el('option', { value: m.value, text: m.label });
    if (ui.connectMode === m.value) o.selected = true;
    return o;
  }));
  const snippetTitle = el('strong');
  const snippetPre = el('pre', { className: 'code' });
  const rulePre = el('pre', { className: 'code' });
  let curSnippet = '';
  let curRule = '';

  const refreshConfigText = () => {
    curSnippet = buildAgentConnectionSnippet(ag.id, ui.connectMode, window.location.origin, statusRuntime, ui.token, ui.format, lang);
    curRule = buildAutoMemoryRuleSnippet(ag.id, lang, ui.connectMode);
    snippetTitle.textContent = ui.token
      ? (zh ? '1) 接入配置（复制粘贴到对应 Agent 即可生效）' : '1) Connection Config')
      : (zh ? '1) 接入配置模板' : '1) Config Template');
    snippetPre.textContent = curSnippet;
    rulePre.textContent = curRule;
  };
  refreshConfigText();

  const configAcc = el('div', { className: `acc-wrap${ui.showConfig ? ' open' : ''}` }, [
    el('div', { className: 'acc-inner' }, [
      el('div', { className: 'hint-box', style: 'margin-top:10px;margin-bottom:0;' }, [
        el('div', { className: 'row', style: 'margin-bottom:8px;' }, [
          el('strong', { text: zh ? '接入模式：' : 'Connection Mode:' }),
          cfgModeSel,
          helpIcon('connectMode'),
        ]),
        el('div', { className: 'row-between', style: 'margin-bottom:4px;' }, [
          snippetTitle,
          el('div', { className: 'row' }, [
            ui.token ? el('button', { type: 'button', className: 'btn btn-sm', text: zh ? '仅复制密钥' : 'Copy Token', onClick: () => copyText(ui.token) }) : null,
            el('button', { type: 'button', className: 'btn btn-sm btn-primary', text: t('common.copy'), onClick: () => copyText(curSnippet) }),
            el('button', { type: 'button', className: 'btn btn-sm btn-ghost', text: '×', onClick: () => { ui.showConfig = false; configAcc.classList.remove('open'); } }),
          ]),
        ]),
        snippetPre,
        el('div', { className: 'row-between', style: 'margin:8px 0 4px;' }, [
          el('strong', { text: zh ? '2) 自动召回 & 自动捕获规则（让 Agent 主动查记忆 / 记决策）' : '2) Auto-Recall & Auto-Capture Rule' }),
          el('button', { type: 'button', className: 'btn btn-sm', text: zh ? '复制规则' : 'Copy Rule', onClick: () => copyText(curRule) }),
        ]),
        rulePre,
      ]),
    ]),
  ]);

  // --- Settings Accordion ---
  const roleSel = el('select', {}, ['contributor', 'curator', 'reader'].map((r) => {
    const o = el('option', { value: r, text: roleLabel(r, zh) });
    if (r === ui.role) o.selected = true;
    return o;
  }));
  roleSel.addEventListener('change', () => { ui.role = roleSel.value; });

  const modeSelectEl = el('select', {}, getAgentModes(ag.id, lang).map((m) => {
    const o = el('option', { value: m.value, text: m.label });
    if (ui.connectMode === m.value) o.selected = true;
    return o;
  }));

  const syncMode = (nextMode) => {
    ui.connectMode = nextMode;
    modeSelectEl.value = nextMode;
    cfgModeSel.value = nextMode;
    refreshConfigText();
  };
  modeSelectEl.addEventListener('change', () => syncMode(modeSelectEl.value));
  cfgModeSel.addEventListener('change', () => syncMode(cfgModeSel.value));

  const wsWrap = el('div', { className: 'row', style: 'margin-bottom:8px;' });
  const wsInputs = [];
  const appendWsPill = (ws) => {
    const b = el('input', {
      type: 'checkbox',
      checked: ui.allScopes || ui.selectedScopes.has(ws.scope),
      disabled: ui.allScopes,
      onChange: () => { if (b.checked) ui.selectedScopes.add(ws.scope); else ui.selectedScopes.delete(ws.scope); },
    });
    wsInputs.push({ scope: ws.scope, input: b });
    wsWrap.appendChild(el('label', { className: 'row ws-chip' }, [b, wsDisplayLabel(ws, zh)]));
  };
  workspaces.forEach(appendWsPill);

  const allChk = el('input', {
    type: 'checkbox',
    checked: ui.allScopes,
    onChange: () => {
      ui.allScopes = allChk.checked;
      for (const item of wsInputs) {
        item.input.disabled = ui.allScopes;
        item.input.checked = ui.allScopes || ui.selectedScopes.has(item.scope);
      }
    },
  });

  const newWsIn = el('input', { type: 'text', placeholder: zh ? '新增工作区名（如 my-app）' : 'Add workspace', style: 'width:180px;' });
  const viewCfgBtn = el('button', {
    type: 'button',
    className: 'btn btn-sm btn-ghost',
    text: ui.showConfig ? (zh ? '收起配置模板 ▴' : 'Hide Config ▴') : (zh ? '查看配置模板 ▾' : 'View Config ▾'),
    onClick: () => {
      ui.showConfig = !ui.showConfig;
      configAcc.classList.toggle('open', ui.showConfig);
      viewCfgBtn.textContent = ui.showConfig ? (zh ? '收起配置模板 ▴' : 'Hide Config ▴') : (zh ? '查看配置模板 ▾' : 'View Config ▾');
    },
  });

  const settingsAcc = el('div', { className: `acc-wrap${ui.showSettings ? ' open' : ''}` }, [
    el('div', { className: 'acc-inner' }, [
      el('div', { className: 'drawer-card' }, [
        el('div', { className: 'row', style: 'margin-bottom:8px;' }, [el('span', { className: 'muted', text: zh ? '接入模式：' : 'Mode:' }), modeSelectEl, helpIcon('connectMode')]),
        el('div', { className: 'row', style: 'margin-bottom:8px;' }, [el('span', { className: 'muted', text: zh ? '角色权限：' : 'Role:' }), roleSel, helpIcon('rbac')]),
        el('div', { className: 'row-between', style: 'margin-bottom:6px;' }, [
          el('span', { className: 'muted', text: zh ? '可见工作区范围：' : 'Allowed Workspaces:' }),
          el('label', { className: 'row', style: 'cursor:pointer;font-size:12px;' }, [allChk, zh ? '全部工作区与个人记忆' : 'All Workspaces']),
        ]),
        wsWrap,
        el('div', { className: 'row' }, [
          newWsIn,
          el('button', {
            type: 'button',
            className: 'btn btn-sm',
            text: zh ? '+ 加入工作区' : '+ Add',
            onClick: () => {
              const slug = newWsIn.value.trim().toLowerCase().replace(/[^a-z0-9._-]+/g, '-').replace(/^-+|-+$/g, '');
              if (!slug) return;
              const sc = `project:${slug}`;
              ui.allScopes = false;
              allChk.checked = false;
              ui.selectedScopes.add(sc);
              if (!extraWorkspaces.has(sc) && !wsInputs.some((x) => x.scope === sc)) {
                const wsObj = { scope: sc, workspace_name: slug, sessions: [], memories_active: 0 };
                extraWorkspaces.set(sc, wsObj);
                appendWsPill(wsObj);
              }
              for (const item of wsInputs) {
                item.input.disabled = false;
                item.input.checked = ui.selectedScopes.has(item.scope);
              }
              newWsIn.value = '';
            },
          }),
          el('button', { type: 'button', className: 'btn btn-sm btn-primary', text: zh ? '保存并生成接入配置' : 'Apply & Generate Config', onClick: onConnectOrUpdate }),
          viewCfgBtn,
        ]),
      ]),
    ]),
  ]);

  return { settingsAcc, configAcc };
}

export function buildAgentHistorySection({ ag, ui, agSessions, zh, onImport }) {
  const allHistChk = el('input', { type: 'checkbox', checked: ui.selectAllHist });
  const pickBtn = el('button', { type: 'button', className: 'btn btn-sm btn-ghost' });
  const allBadge = el('span', { className: 'pill pill-ok', text: zh ? '已全选，无需展开' : 'All selected' });
  const importBtn = el('button', {
    type: 'button',
    className: 'btn btn-sm btn-primary',
    onClick: () => onImport(ui.selectAllHist ? agSessions.map((s) => s.key) : Array.from(ui.pickedHist)),
  });

  const fIn = el('input', {
    type: 'text',
    value: ui.histFilter,
    placeholder: zh ? `筛选 ${ag.label} 的会话标题或工作区...` : `Filter ${ag.label} sessions...`,
    style: 'width:100%;margin-bottom:6px;',
  });
  const innerList = el('div', { style: 'max-height:240px;overflow-y:auto;border:1px solid var(--border);border-radius:7px;padding:4px;' });
  const histAcc = el('div', { className: `acc-wrap${ui.showHist && !ui.selectAllHist ? ' open' : ''}` }, [
    el('div', { className: 'acc-inner' }, [el('div', { style: 'margin-top:8px;' }, [fIn, innerList])]),
  ]);

  const syncControls = () => {
    const selectedCnt = ui.selectAllHist ? agSessions.length : ui.pickedHist.size;
    pickBtn.classList.toggle('hidden', ui.selectAllHist);
    allBadge.classList.toggle('hidden', !ui.selectAllHist);
    pickBtn.textContent = ui.showHist
      ? (zh ? '收起会话列表 ▴' : 'Collapse ▴')
      : (zh ? `按条挑选会话${ui.pickedHist.size ? `（已选 ${ui.pickedHist.size}）` : ''} ▾` : `Pick Sessions${ui.pickedHist.size ? ` (${ui.pickedHist.size})` : ''} ▾`);
    importBtn.classList.toggle('hidden', selectedCnt <= 0);
    importBtn.textContent = zh ? `导入选中（${selectedCnt} 个会话）` : `Import (${selectedCnt})`;
    histAcc.classList.toggle('open', ui.showHist && !ui.selectAllHist);
  };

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
          syncControls();
        },
      });
        const wsTag = s.workspace ? `${zh ? '工作区' : 'Workspace'}: ${s.workspace}` : (zh ? '个人通用' : 'Personal');
      const statusBadge = s.imported
        ? (s.has_new_turns
          ? el('span', { className: 'pill pill-warn', style: 'font-size:11px;', text: zh ? `🔄 有新发言 (+${Math.max(1, (s.user_turns || 0) - (s.imported_turns || 0))})` : `🔄 +${Math.max(1, (s.user_turns || 0) - (s.imported_turns || 0))} new` })
          : el('span', { className: 'pill pill-ok', style: 'font-size:11px;', title: s.imported_at ? `${zh ? '导入于' : 'Imported'}: ${s.imported_at}` : '', text: zh ? '✓ 已导入' : '✓ Imported' }))
        : el('span', { className: 'pill', style: 'font-size:11px;', text: zh ? '未导入' : 'New' });
      innerList.appendChild(el('label', { className: 'row', style: 'padding:6px 8px;border-bottom:1px solid var(--border);cursor:pointer;' }, [
        cb,
        el('div', { style: 'min-width:0;flex:1;' }, [
          el('div', { className: 'row', style: 'gap:6px;' }, [
            el('span', { text: s.title, style: 'font-size:13px;' }),
            statusBadge,
          ]),
          el('div', { className: 'muted', text: `${wsTag} · ${s.user_turns} ${zh ? '条发言' : 'turns'} · ${s.updated_at}` }),
        ]),
      ]));
    }
  };

  allHistChk.addEventListener('change', () => {
    ui.selectAllHist = allHistChk.checked;
    if (ui.selectAllHist) { ui.showHist = false; ui.pickedHist.clear(); }
    syncControls();
  });
  pickBtn.addEventListener('click', () => {
    ui.showHist = !ui.showHist;
    if (ui.showHist && !innerList.childElementCount) renderInner();
    syncControls();
  });
  fIn.addEventListener('input', () => { ui.histFilter = fIn.value; renderInner(); });

  if (ui.showHist && !ui.selectAllHist) renderInner();
  syncControls();

  const importedCnt = agSessions.filter((s) => s.imported).length;
  const newTurnsCnt = agSessions.filter((s) => s.has_new_turns).length;
  const importSummaryPill = importedCnt > 0
    ? el('span', {
        className: newTurnsCnt > 0 ? 'pill pill-warn' : 'pill pill-ok',
        text: newTurnsCnt > 0
          ? (zh ? `🔄 已导入 ${importedCnt}/${agSessions.length}（${newTurnsCnt} 个有新增）` : `🔄 Imported ${importedCnt}/${agSessions.length} (${newTurnsCnt} updated)`)
          : (zh ? `✓ 已导入 ${importedCnt}/${agSessions.length}` : `✓ Imported ${importedCnt}/${agSessions.length}`),
      })
    : el('span', { className: 'pill', text: zh ? '尚未导入' : 'Not imported' });

  const histBar = el('div', {
    className: 'row-between',
    style: 'margin-top:8px;padding-top:8px;border-top:1px dashed var(--border);',
  }, [
    el('div', { className: 'row' }, [
      el('label', { className: 'row', style: 'cursor:pointer;font-size:12px;' }, [
        allHistChk,
        el('span', { text: zh ? `全部历史会话（${agSessions.length} 个）` : `All History (${agSessions.length})` }),
      ]),
      importSummaryPill,
      helpIcon('histSessions'),
      pickBtn,
      allBadge,
    ]),
    importBtn,
  ]);

  return [histBar, histAcc];
}
