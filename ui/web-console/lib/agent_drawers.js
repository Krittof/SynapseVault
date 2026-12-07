/**
 * In-place Smooth Accordion Drawers for Agent Mount Manager (Settings, Config & Session Picker).
 * Every toggle animates via CSS Grid `.acc-wrap` / `.acc-inner` with ZERO network refetch or DOM wipe.
 */
import { buildAgentConnectionSnippet, buildAutoMemoryRuleSnippet, copyText, el, friendlyError, getAgentModes, helpIcon, showToast, state, t } from './api.js';
import { buildCloudSafeMcpDeployPrompt, buildCloudSafeSelfConfigurePrompt, buildInlineLogRootRow, buildTokenRefreshGuardBanner } from './custom_agent_ui.js';

export const AUTO_INSTALLABLE_AGENTS = new Set(['antigravity', 'cursor', 'claude', 'codex', 'dsh', 'workbuddy']);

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

export function buildAgentSettingsAndConfig({
  ag, ui, workspaces, extraWorkspaces, zh, lang, statusRuntime, installInfo,
  hasCredential, isVerifiedLive, extraScanRoots, scanHints,
  onConnectOrUpdate, onDisconnect, onInstallChanged, onReissue, onSaveRoots,
}) {
  // --- Config Accordion (built first so mode selectors & toggle button can control it smoothly) ---
  const isCustom = Boolean(ag.isCustom);
  const useSelfConfigPrompt = isCustom || ag.id === 'doubao';
  if (isCustom) ui.connectMode = 'mcp';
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
    const effMode = isCustom ? 'mcp' : ui.connectMode;
    curSnippet = buildAgentConnectionSnippet(ag.id, effMode, window.location.origin, statusRuntime, ui.token, ui.format, lang);
    curRule = useSelfConfigPrompt
      ? buildCloudSafeSelfConfigurePrompt(ag.id, window.location.origin, statusRuntime, lang)
      : buildAutoMemoryRuleSnippet(ag.id, lang, effMode);
    snippetTitle.textContent = ui.token
      ? (zh ? '1) 接入配置（仅本地粘贴，含真实密钥）' : '1) Local Connection Config (contains token)')
      : (zh ? '1) 接入配置模板（占位符）' : '1) Config Template (placeholder)');
    snippetPre.textContent = curSnippet;
    rulePre.textContent = curRule;
  };
  refreshConfigText();

  const canAutoInstall = AUTO_INSTALLABLE_AGENTS.has(ag.id);
  const autoTargetIn = el('input', { type: 'text', value: (installInfo && installInfo.target_path) || '', placeholder: zh ? '目标配置文件路径（自动探测）' : 'Target config file path', style: 'flex:1;min-width:240px;' });
  const autoStatusEl = el('div', { className: 'muted', style: 'font-size:12px;margin:6px 0;' });
  const autoPreviewBox = el('div');
  let autoBusy = false;
  const autoConfirmBtn = el('button', {
    type: 'button',
    className: 'btn btn-sm btn-primary hidden',
    text: zh ? '✓ 确认一键写入（自动备份原文件）' : '✓ Confirm Auto-Write (Auto-Backup)',
  });
  const autoUninstallBtn = el('button', {
    type: 'button',
    className: `btn btn-sm btn-danger${installInfo && installInfo.already_configured ? '' : ' hidden'}`,
    text: zh ? '↩ 一键卸载移除' : '↩ Uninstall Entry',
  });
  const invalidateAutoPreview = () => {
    autoPreviewBox.innerHTML = '';
    autoConfirmBtn.classList.add('hidden');
  };
  autoTargetIn.addEventListener('input', invalidateAutoPreview);

  const autoPanelAcc = el('div', { className: 'acc-wrap' }, [
    el('div', { className: 'acc-inner' }, [
      el('div', { className: 'drawer-card', style: 'margin-top:8px;' }, [
        el('div', { className: 'row-between', style: 'margin-bottom:6px;' }, [
          el('strong', { text: zh ? '⚡ 一键自动写入配置（先预览 · 自动 .bak 备份 · 不覆盖现有其他插件）' : '⚡ One-Click Auto-Write (Preview · Auto .bak Backup · Safe Merge)' }),
          el('button', { type: 'button', className: 'btn btn-sm btn-ghost', text: '×', onClick: () => autoPanelAcc.classList.remove('open') }),
        ]),
        el('div', { className: 'row', style: 'margin-bottom:6px;' }, [
          autoTargetIn,
          el('button', {
            type: 'button',
            className: 'btn btn-sm btn-accent-soft',
            text: zh ? '第 1 步：预览写入内容' : 'Step 1: Preview Diff',
            onClick: () => runAutoInstall(true),
          }),
        ]),
        autoStatusEl,
        autoPreviewBox,
        el('div', { className: 'row', style: 'margin-top:8px;' }, [autoConfirmBtn, autoUninstallBtn]),
      ]),
    ]),
  ]);

  let detectedDefaultPath = (installInfo && installInfo.target_path) || '';
  const loadInstallTarget = async () => {
    try {
      const info = await state.api.request('GET', `/v1/agents/install-target?agent=${encodeURIComponent(ag.id)}`);
      detectedDefaultPath = info.target_path || detectedDefaultPath;
      if (!autoTargetIn.value.trim()) autoTargetIn.value = info.target_path || '';
      const extraCnt = Math.max(0, (info.all_targets || []).filter((x) => x.exists).length - (info.exists ? 1 : 0));
      const extraHint = extraCnt > 0 ? (zh ? `（共探测到 ${extraCnt + 1} 个配置目标）` : ` (${extraCnt + 1} targets detected)`) : '';
      autoStatusEl.textContent = info.exists
        ? (zh ? `已探测到配置文件${extraHint}（写入前会自动生成 .bak 备份）· ${info.restart_hint}` : `Config detected${extraHint} (auto .bak backup) · ${info.restart_hint}`)
        : (zh ? `文件尚未创建，写入时将自动新建${extraHint} · ${info.restart_hint}` : `Will create new config file${extraHint} · ${info.restart_hint}`);
      autoUninstallBtn.classList.toggle('hidden', !info.already_configured);
    } catch (e) {
      autoStatusEl.textContent = friendlyError(e);
    }
  };

  const runAutoInstall = async (dryRun) => {
    if (autoBusy) return;
    if (!ui.token) {
      showToast(zh ? '请先点击「一键接入」或「保存并生成接入配置」签发密钥后再一键写入' : 'Issue a token first via Connect before auto-writing');
      return;
    }
    if (ag.id === 'dsh' && ui.connectMode !== 'mcp') {
      const badRole = ui.tokenMeta && ui.tokenMeta.role !== 'contributor';
      const noHost = ui.tokenMeta && !ui.tokenMeta.allowDshHost;
      if (badRole || noHost) {
        autoPreviewBox.innerHTML = '';
        autoPreviewBox.appendChild(el('div', { className: 'err', text: zh ? '当前密钥不是 DSH 宿主模式权限（需贡献者角色且开启宿主注入），请先点击「保存并生成接入配置」重新签发密钥后再一键写入。' : 'Current token lacks DSH host permissions (needs contributor + host mode). Click Apply & Generate Config first.' }));
        autoConfirmBtn.classList.add('hidden');
        return;
      }
    }
    if (ag.id !== 'dsh' && ui.connectMode === 'auto') {
      autoPreviewBox.innerHTML = '';
      autoPreviewBox.appendChild(el('div', { className: 'err', text: zh ? `${ag.label} 的一键自动写入仅写入标准 MCP 配置，请先将上方接入模式切换为「方式 B」或「方式 A+B」。` : `Auto-write for ${ag.label} installs MCP config; switch mode to MCP or A+B first.` }));
      autoConfirmBtn.classList.add('hidden');
      return;
    }
    autoBusy = true;
    autoConfirmBtn.disabled = true;
    autoPreviewBox.innerHTML = '';
    try {
      const typedTarget = autoTargetIn.value.trim();
      const syncAll = !typedTarget || (detectedDefaultPath && typedTarget === detectedDefaultPath);
      const res = await state.api.request('POST', '/v1/agents/install', {
        agent: ag.id,
        mode: ui.connectMode,
        origin: window.location.origin,
        token: ui.token,
        target_path: syncAll ? undefined : typedTarget,
        sync_all_targets: syncAll,
        dry_run: dryRun,
      });
      const extraList = (res.additional_targets || []).map((x) => `${x.label}: ${x.target_path}`);
      if (res.companion_hooks_path) extraList.push(`Hook: ${res.companion_hooks_path}`);
      const skippedList = res.skipped_targets || [];
      if (dryRun) {
        autoPreviewBox.append(
          el('div', { className: 'muted', style: 'font-size:12px;margin-bottom:4px;', text: zh ? `将安全合并到：${res.target_path}${res.backup_path_preview ? `（自动备份至 ${res.backup_path_preview}）` : ''}` : `Will merge into: ${res.target_path}` }),
          extraList.length ? el('div', { className: 'muted', style: 'font-size:12px;margin-bottom:4px;', text: (zh ? '同时覆盖检测到的关联目标：' : 'Also updating detected targets: ') + extraList.join(' | ') }) : null,
          el('pre', { className: 'code', style: 'max-height:170px;overflow:auto;', text: res.managed_block }),
          res.companion_hooks_block ? el('pre', { className: 'code', style: 'max-height:140px;overflow:auto;margin-top:6px;', text: res.companion_hooks_block }) : null,
          skippedList.length ? el('div', { className: 'err', style: 'font-size:12px;margin-top:6px;', text: (zh ? '以下关联目标已跳过（请手动合并）：' : 'Skipped targets (merge manually): ') + skippedList.map((s) => `${s.label} (${s.target_path}): ${s.error}`).join(' ; ') }) : null,
        );
        autoConfirmBtn.classList.remove('hidden');
      } else {
        autoConfirmBtn.classList.add('hidden');
        autoUninstallBtn.classList.remove('hidden');
        const extraNote = extraList.length ? (zh ? `；并同步写入 ${extraList.length} 个关联目标` : `; synced ${extraList.length} additional target(s)`) : '';
        autoPreviewBox.appendChild(el('div', {
          className: 'ok-banner',
          text: zh
            ? `✓ 已安全写入 ${res.target_path}${extraNote}${res.backup_path ? `（原文件已备份至 ${res.backup_path}）` : ''}。${res.restart_hint}`
            : `✓ Installed to ${res.target_path}${extraNote}. ${res.restart_hint}`,
        }));
        if (skippedList.length) {
          autoPreviewBox.appendChild(el('div', { className: 'err', style: 'font-size:12px;margin-top:6px;', text: (zh ? '部分关联目标已跳过：' : 'Some targets skipped: ') + skippedList.map((s) => `${s.label}: ${s.error}`).join(' ; ') }));
        }
        showToast(zh ? `${ag.label} 已写入配置！重启该软件后自动握手变为「● 已生效」` : `${ag.label} config installed! Restart app to auto-handshake Live.`);
        if (onInstallChanged) onInstallChanged(true, res.target_path);
      }
    } catch (e) {
      autoPreviewBox.appendChild(el('div', { className: 'err', text: friendlyError(e) }));
    } finally {
      autoBusy = false;
      autoConfirmBtn.disabled = false;
    }
  };

  autoConfirmBtn.addEventListener('click', () => runAutoInstall(false));
  autoUninstallBtn.addEventListener('click', async () => {
    if (autoBusy) return;
    autoBusy = true;
    try {
      const typedTarget = autoTargetIn.value.trim();
      const syncAll = !typedTarget || (detectedDefaultPath && typedTarget === detectedDefaultPath);
      const r = await state.api.request('POST', '/v1/agents/uninstall', {
        agent: ag.id, target_path: syncAll ? undefined : typedTarget, sync_all_targets: syncAll, dry_run: false,
      });
      if (r.removed) {
        const extraRemoved = (r.additional_targets || []).filter((x) => x.removed).length;
        const extraTxt = extraRemoved > 0 ? (zh ? `（含 ${extraRemoved} 个关联目标）` : ` (+${extraRemoved} additional target(s))`) : '';
        showToast(zh ? `已从 ${r.target_path}${extraTxt} 卸载 SynapseVault 配置（原文件已备份）` : `Removed SynapseVault config from ${r.target_path}${extraTxt}`);
        autoUninstallBtn.classList.add('hidden');
        invalidateAutoPreview();
        if (onInstallChanged) onInstallChanged(false, r.target_path);
      } else {
        showToast(zh ? '未在目标文件中找到由本工具托管的配置段' : 'No managed entry found');
      }
    } catch (e) { showToast(friendlyError(e)); }
    finally { autoBusy = false; }
  });

  let syncViewCfgLabel = () => {};
  const tokenGuardBanner = onReissue
    ? buildTokenRefreshGuardBanner({ hasCredential, hasToken: Boolean(ui.token), isVerifiedLive, zh, onReissue })
    : null;
  const copyBlocked = hasCredential && !ui.token;
  const inlineLogRow = (isCustom && onSaveRoots)
    ? buildInlineLogRootRow({ agentId: ag.id, extraScanRoots, scanHints, zh, onSaveRoots })
    : null;
  const configAcc = el('div', { className: `acc-wrap${ui.showConfig ? ' open' : ''}` }, [
    el('div', { className: 'acc-inner' }, [
      el('div', { className: 'hint-box', style: 'margin-top:10px;margin-bottom:0;' }, [
        !isCustom
          ? el('div', { className: 'row', style: 'margin-bottom:8px;' }, [
              el('strong', { text: zh ? '接入模式：' : 'Connection Mode:' }),
              cfgModeSel,
              helpIcon('connectMode'),
            ])
          : null,
        el('div', { className: 'row-between', style: 'margin-bottom:4px;gap:6px;flex-wrap:wrap;' }, [
          el('div', { className: 'row', style: 'gap:6px;' }, [
            isCustom ? el('span', { className: 'pill pill-warn', style: 'font-size:11px;', text: zh ? '必做' : 'Required' }) : null,
            snippetTitle,
          ]),
          el('div', { className: 'row' }, [
            canAutoInstall
              ? el('button', {
                  type: 'button',
                  className: 'btn btn-sm btn-accent-soft',
                  text: zh ? '⚡ 一键自动写入配置' : '⚡ Auto-Write Config',
                  onClick: () => {
                    const willOpen = !autoPanelAcc.classList.contains('open');
                    autoPanelAcc.classList.toggle('open', willOpen);
                    if (willOpen) loadInstallTarget();
                  },
                })
              : null,
            isCustom
              ? el('button', {
                  type: 'button',
                  className: 'btn btn-sm btn-accent-soft',
                  title: zh ? '不含真实密钥，可安全发给你常用的编程 AI 助手（如 Antigravity / Claude Code / Codex / Cursor 等有本地文件权限的 Agent）帮你写入配置' : 'No secret token — safe to send to your local coding AI agent (e.g. Antigravity, Claude Code, Codex, Cursor) to write the MCP config',
                  text: zh ? '✨ AI 一句话部署（无密钥）' : '✨ AI 1-Line Deploy (No Secret)',
                  onClick: () => copyText(buildCloudSafeMcpDeployPrompt(ag.id, window.location.origin, statusRuntime, lang)),
                })
              : null,
            ui.token ? el('button', { type: 'button', className: 'btn btn-sm', text: zh ? '仅复制密钥' : 'Copy Token', onClick: () => copyText(ui.token) }) : null,
            el('button', {
              type: 'button',
              className: 'btn btn-sm btn-primary',
              disabled: copyBlocked,
              style: copyBlocked ? 'opacity:0.45;cursor:not-allowed;' : '',
              title: copyBlocked ? (zh ? '刷新后密钥已脱敏，防止误粘贴占位符触发 401' : 'Token redacted after refresh to prevent 401') : '',
              text: t('common.copy'),
              onClick: () => copyText(curSnippet),
            }),
            el('button', { type: 'button', className: 'btn btn-sm btn-ghost', text: '×', onClick: () => { ui.showConfig = false; configAcc.classList.remove('open'); syncViewCfgLabel(); } }),
          ]),
        ]),
        !canAutoInstall
          ? el('div', { className: 'muted', style: 'font-size:11px;margin-bottom:4px;', text: zh ? '通用客户端无固定配置路径：知道路径可直接复制下方纯 JSON 粘贴；不知道路径可点「✨ AI 一句话部署（无密钥）」发给你常用的编程 AI 助手（如 Antigravity / Claude Code / Codex / Cursor）写好结构后，再点「仅复制密钥」本地填入占位符。' : 'Generic client: paste the pure JSON below, or send AI 1-Line Deploy (No Secret) to your local coding AI agent (e.g. Antigravity, Claude Code, Codex, Cursor) to write the config structure, then fill your token locally.' })
          : null,
        tokenGuardBanner,
        autoPanelAcc,
        snippetPre,
        el('div', { className: 'row-between', style: 'margin:8px 0 4px;gap:6px;flex-wrap:wrap;' }, [
          el('div', { className: 'row', style: 'gap:6px;' }, [
            isCustom ? el('span', { className: 'pill pill-rec', style: 'font-size:11px;', text: zh ? '推荐' : 'Recommended' }) : null,
            el('strong', {
              text: useSelfConfigPrompt
                ? (zh ? '2) AI 一句话自配 Hook / 规则提示词' : '2) AI One-Sentence Self-Configure Prompt')
                : (zh ? '2) 自动召回 & 自动捕获规则（让 Agent 主动查记忆 / 记决策）' : '2) Auto-Recall & Auto-Capture Rule'),
            }),
            useSelfConfigPrompt
              ? el('span', { className: 'pill pill-ok', style: 'font-size:11px;', text: zh ? '不含真实密钥 · 可安全粘贴给云端 AI' : 'No secret token · Cloud-AI safe' })
              : null,
          ]),
          el('button', { type: 'button', className: 'btn btn-sm', text: useSelfConfigPrompt ? (zh ? '复制提示词' : 'Copy Prompt') : (zh ? '复制规则' : 'Copy Rule'), onClick: () => copyText(curRule) }),
        ]),
        rulePre,
        inlineLogRow,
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
    invalidateAutoPreview();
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
    onClick: () => {
      ui.showConfig = !ui.showConfig;
      configAcc.classList.toggle('open', ui.showConfig);
      syncViewCfgLabel();
    },
  });
  syncViewCfgLabel = () => {
    viewCfgBtn.textContent = ui.showConfig ? (zh ? '收起配置模板 ▴' : 'Hide Config ▴') : (zh ? '查看配置模板 ▾' : 'View Config ▾');
  };
  syncViewCfgLabel();

  const settingsAcc = el('div', { className: `acc-wrap${ui.showSettings ? ' open' : ''}` }, [
    el('div', { className: 'acc-inner' }, [
      el('div', { className: 'drawer-card' }, [
        !isCustom
          ? el('div', { className: 'row', style: 'margin-bottom:8px;' }, [el('span', { className: 'muted', text: zh ? '接入模式：' : 'Mode:' }), modeSelectEl, helpIcon('connectMode')])
          : null,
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
          hasCredential && onDisconnect
            ? el('button', { type: 'button', className: 'btn btn-sm btn-danger', text: zh ? '断开接入（撤销密钥）' : 'Disconnect & Revoke', onClick: onDisconnect })
            : null,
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
