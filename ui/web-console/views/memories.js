/**
 * View 1: Official Memories management (kind/authority/pinned filters, one-click Pin guardrail,
 * in-place Reclassify/Move, one-click Promote to Global, Multi-Select Two-Phase Bulk Remediation
 * with dry_run preview & Batch Rollback, Revisions modal, suppress/restore, forget).
 */
import { closeDialog, el, friendlyError, helpIcon, openActionMenu, openDialog, showToast, state, t } from '../lib/api.js';
import { openBatchesModal, openBatchModal } from '../lib/memories_batch_modal.js';

const AUTHORITIES = ['human_verified', 'code_observed', 'doc_extracted', 'agent_inferred'];
const KINDS = ['episode', 'user_profile', 'transient', 'persona'];

function authLabel(auth, zh) {
  const map = zh
    ? { human_verified: '✓ 人工确认', code_observed: '</> 代码实测', doc_extracted: '📄 文档摘录', agent_inferred: '🤖 Agent 推断' }
    : { human_verified: '✓ Human', code_observed: '</> Code', doc_extracted: '📄 Doc', agent_inferred: '🤖 Inferred' };
  return map[auth] || map.agent_inferred;
}

function buildSelect(values, selected, labelFn, includeAllText = '') {
  const opts = [];
  if (includeAllText) opts.push(el('option', { value: '', text: includeAllText }));
  for (const v of values) {
    const o = el('option', { value: v, text: labelFn ? labelFn(v) : v });
    if (v === selected) o.selected = true;
    opts.push(o);
  }
  return el('select', {}, opts);
}

export async function renderMemoriesView(root, { refreshStatus }) {
  const zh = state.lang === 'zh';
  const searchCard = el('div', { className: 'card' });
  const h3 = el('h3', {}, [t('memories.title'), helpIcon('scope')]);
  const qInput = el('input', { type: 'text', placeholder: t('memories.searchPlaceholder'), style: 'flex:1;min-width:210px;' });
  const moduleSel = el('select', { style: 'min-width:190px;max-width:260px;' }, [
    el('option', { value: '*', text: zh ? '全部模块（按时间倒序）' : 'All Modules (Chronological)' }),
    el('option', { value: 'personal', text: zh ? '🧠 核心常驻记忆 (personal)' : '🧠 Core Global (personal)' }),
    el('option', { value: '__custom__', text: zh ? '✏ 自定义作用域...' : '✏ Custom Scope...' }),
  ]);
  const customScopeIn = el('input', { type: 'text', value: '', className: 'hidden', style: 'width:150px;', placeholder: t('memories.scopePlaceholder') });
  const moduleLabelMap = new Map([['personal', zh ? '🧠 核心常驻记忆 (personal)' : '🧠 Core Global (personal)']]);
  const activeScope = () => (moduleSel.value === '__custom__' ? (customScopeIn.value.trim() || '*') : (moduleSel.value || '*'));
  const kindFilter = buildSelect(KINDS, '', null, zh ? '全部类型' : 'All kinds');
  const authFilter = buildSelect(AUTHORITIES, '', (a) => authLabel(a, zh), zh ? '全部权威度' : 'All authorities');
  const pinnedOnly = el('input', { type: 'checkbox' });
  const incPersonal = el('input', { type: 'checkbox', checked: true });
  const incSup = el('input', { type: 'checkbox' });
  const listWrap = el('div');
  const selectedIds = new Set();
  const bulkBar = el('div', { className: 'row', style: 'margin:8px 0;padding:8px;border:1px solid var(--border);border-radius:8px;flex-wrap:wrap;gap:8px;' });

  const openEditModal = (m, onDone) => {
    const cIn = el('textarea', { style: 'min-height:100px;' });
    cIn.value = m.content || '';
    const scIn = el('input', { type: 'text', value: m.scope || 'personal' });
    const kSel = buildSelect(KINDS, m.kind || 'episode');
    const tIn = el('input', { type: 'text', value: m.topic || '' });
    const aIn = el('input', { type: 'text', value: (m.search_terms || []).join(', ') });
    const authSel = buildSelect(AUTHORITIES, m.source_authority || 'human_verified', (a) => authLabel(a, zh));
    const impIn = el('input', { type: 'number', min: '0.1', max: '5.0', step: '0.1', value: String(m.importance ?? 1.0) });
    openDialog(`${t('memories.editTitle')} #${m.id} (v${m.version})`, [
      el('label', { className: 'field' }, [t('common.content'), cIn]),
      el('div', { className: 'grid-2' }, [
        el('label', { className: 'field' }, [t('common.scope'), scIn]),
        el('label', { className: 'field' }, [t('common.kind'), kSel]),
        el('label', { className: 'field' }, [t('common.topic'), tIn]),
        el('label', { className: 'field' }, [t('common.aliases'), aIn]),
        el('label', { className: 'field' }, [zh ? '来源权威度' : 'Source Authority', authSel]),
        el('label', { className: 'field' }, [zh ? '权重 (0.1~5.0)' : 'Importance (0.1–5.0)', impIn]),
      ]),
      el('div', { className: 'row-end' }, [
        el('button', { type: 'button', className: 'btn', text: t('common.cancel'), onClick: closeDialog }),
        el('button', {
          type: 'button',
          className: 'btn btn-primary',
          text: t('common.save'),
          onClick: async () => {
            try {
              const terms = aIn.value.split(',').map((s) => s.trim()).filter(Boolean);
              const payload = {
                expected_version: m.version,
                scope: scIn.value.trim() || 'personal', kind: kSel.value,
                topic: tIn.value.trim(), source_authority: authSel.value,
                importance: Number(impIn.value || 1.0),
              };
              if (cIn.value !== (m.content || '')) payload.content = cIn.value;
              if (JSON.stringify(terms) !== JSON.stringify(m.search_terms || [])) payload.search_terms = terms;
              await state.api.request('POST', `/v1/memories/${m.id}/reclassify`, payload);
              closeDialog();
              showToast(t('common.saved'));
              await refreshStatus();
              await onDone();
            } catch (e) { showToast(friendlyError(e)); }
          },
        }),
      ]),
    ]);
  };

  const openPromoteModal = (m, onDone) => {
    const cIn = el('textarea', { style: 'min-height:100px;' });
    cIn.value = m.content || '';
    const tIn = el('input', { type: 'text', value: m.topic || '' });
    const kSel = buildSelect(['user_profile', 'episode'], 'user_profile');
    openDialog(zh ? `⬆ 晋升 #${m.id} 为全局核心记忆 (personal)` : `⬆ Promote #${m.id} to Global (personal)`, [
      el('p', {
        className: 'muted',
        style: 'margin-top:0;font-size:12px;',
        text: zh
          ? '请先剥离客户名、仓库路径等专有细节后再保存。将写入 personal（pinned=false，按相关性触发）并自动建立 elaborates 溯源边。'
          : 'Strip client/repo specifics before saving. Writes to personal (pinned=false, recalled by relevance) with an elaborates link.',
      }),
      el('label', { className: 'field' }, [t('common.content'), cIn]),
      el('div', { className: 'grid-2' }, [
        el('label', { className: 'field' }, [t('common.kind'), kSel]),
        el('label', { className: 'field' }, [t('common.topic'), tIn]),
      ]),
      el('div', { className: 'row-end' }, [
        el('button', { type: 'button', className: 'btn', text: t('common.cancel'), onClick: closeDialog }),
        el('button', {
          type: 'button',
          className: 'btn btn-primary',
          text: zh ? '确认晋升全局' : 'Promote to Global',
          onClick: async () => {
            try {
              await state.api.request('POST', `/v1/memories/${m.id}/promote`, {
                content: cIn.value, kind: kSel.value, topic: tIn.value.trim(), source_authority: 'human_verified',
              });
              closeDialog();
              showToast(zh ? '已晋升为全局记忆 (personal)' : 'Promoted to personal');
              await refreshStatus();
              await onDone();
            } catch (e) { showToast(friendlyError(e)); }
          },
        }),
      ]),
    ]);
  };

  const openRevisionsModal = async (m) => {
    try {
      const r = await state.api.request('GET', `/v1/memories/${m.id}/revisions`);
      const items = r.items || [];
      if (!items.length) {
        openDialog(`${t('memories.revTitle')} #${m.id}`, el('p', { className: 'muted', text: t('common.noData') }));
        return;
      }
      const cards = items.map((rev) => el('div', { className: 'card', style: 'margin-bottom:8px;' }, [
        el('div', { className: 'row-between' }, [
          el('span', { className: 'pill pill-ok', text: `v${rev.version} · ${rev.action}` }),
          el('span', { className: 'muted', text: `${rev.actor || 'system'} · ${rev.created_at || ''}` }),
        ]),
        el('div', { text: rev.content, style: 'margin-top:6px;white-space:pre-wrap;' }),
      ]));
      openDialog(`${t('memories.revTitle')} #${m.id}`, cards);
    } catch (e) { showToast(friendlyError(e)); }
  };

  const renderBulkBar = () => {
    bulkBar.innerHTML = '';
    bulkBar.append(
      el('span', { className: 'muted', text: zh ? `已勾选 ${selectedIds.size} 条` : `${selectedIds.size} selected` }),
      el('button', {
        className: 'btn btn-sm btn-primary',
        text: zh ? '🛠 批量纠错 / 迁移 / 替换' : '🛠 Bulk Remediate',
        onClick: () => openBatchModal({
          zh, selectedIds, activeScope, kindFilter, authFilter, pinnedOnly, incSup, authLabel,
          kinds: KINDS, authorities: AUTHORITIES, buildSelect, refreshStatus, onDone: async () => { await loadModuleOptions(); await loadList(); },
        }),
      }),
      el('button', {
        className: 'btn btn-sm',
        text: zh ? '↩ 批次历史 / 一键回滚' : '↩ Batch Rollback',
        onClick: () => openBatchesModal({ zh, refreshStatus, onDone: async () => { await loadModuleOptions(); await loadList(); } }),
      }),
    );
    if (selectedIds.size) {
      bulkBar.appendChild(
        el('button', { className: 'btn btn-sm', text: zh ? '清空勾选' : 'Clear', onClick: () => { selectedIds.clear(); loadList(); } }),
      );
    }
  };

  let loadSeq = 0;
  const reloadAll = async () => { await loadModuleOptions(); await loadList(); };

  const loadList = async () => {
    const mySeq = ++loadSeq;
    const q = qInput.value.trim();
    const sc = activeScope();
    renderBulkBar();
    try {
      let items;
      let searchMeta = '';
      if (q) {
        const res = await state.api.request('POST', '/v1/search', {
          query: q, scope: sc, include_personal: incPersonal.checked, kind: kindFilter.value || undefined, limit: 25,
        });
        items = res.results || [];
        if (authFilter.value) items = items.filter((x) => (x.source_authority || 'agent_inferred') === authFilter.value);
        if (pinnedOnly.checked) items = items.filter((x) => Boolean(x.pinned));
        const supInfo = res.superseded_filtered ? ` · superseded_folded=${res.superseded_filtered}` : '';
        searchMeta = `Tier: ${res.tier} · ${res.elapsed_ms} ms · ${res.reason || 'ok'}${supInfo}`;
      } else {
        const qp = new URLSearchParams({ scope: sc, include_suppressed: String(incSup.checked), limit: '100' });
        if (kindFilter.value) qp.set('kind', kindFilter.value);
        if (authFilter.value) qp.set('source_authority', authFilter.value);
        if (pinnedOnly.checked) qp.set('pinned', 'true');
        const res = await state.api.request('GET', `/v1/memories?${qp.toString()}`);
        items = res.items || [];
      }
      if (mySeq !== loadSeq) return;
      listWrap.innerHTML = '';
      if (sc !== '*') {
        const modLabel = moduleLabelMap.get(sc) || sc;
        listWrap.appendChild(el('div', { className: 'row-between', style: 'margin:4px 0 8px;' }, [
          el('span', { className: 'pill pill-ok', text: zh ? `当前限定模块：${modLabel}` : `Filtered to Module: ${modLabel}` }),
          el('button', {
            type: 'button', className: 'btn btn-sm btn-ghost', text: zh ? '显示全部模块' : 'Show All Modules',
            onClick: () => { moduleSel.value = '*'; customScopeIn.classList.add('hidden'); incPersonal.checked = true; loadList(); },
          }),
        ]));
      }
      if (searchMeta) listWrap.appendChild(el('p', { className: 'muted', text: searchMeta }));
      if (!items.length) {
        listWrap.appendChild(el('p', { className: 'muted', text: t('common.noData') }));
        return;
      }
      const tbl = el('table');
      tbl.appendChild(el('thead', {}, el('tr', {}, [
        el('th', { text: '✓' }),
        el('th', { text: 'ID / Ver' }),
        el('th', { text: zh ? '作用域 / 分类 / 权威度' : 'Scope / Kind / Authority' }),
        el('th', { text: t('common.content') }),
        el('th', { text: zh ? '操作' : 'Actions' }),
      ])));
      const tbody = el('tbody');
      for (const m of items) {
        const chk = el('input', {
          type: 'checkbox',
          checked: selectedIds.has(m.id),
          onChange: () => {
            if (chk.checked) selectedIds.add(m.id); else selectedIds.delete(m.id);
            renderBulkBar();
          },
        });
        const moreBtn = el('button', {
          type: 'button',
          className: 'btn btn-sm btn-more',
          text: '⋯',
          title: zh ? '更多操作' : 'More actions',
          'aria-label': zh ? '更多操作' : 'More actions',
        });
        moreBtn.addEventListener('click', (ev) => {
          ev.stopPropagation();
          openActionMenu(moreBtn, [
            { label: `✏ ${t('common.edit')}`, onClick: () => openEditModal(m, reloadAll) },
            !m.suppressed
              ? {
                  label: m.pinned ? (zh ? '📌 取消红线' : '📌 Unpin') : (zh ? '📌 设红线' : '📌 Pin Guardrail'),
                  sub: zh ? '每轮强制带入，豁免时间衰减' : 'Always injected, exempt from decay',
                  onClick: async () => {
                    try {
                      await state.api.request('POST', `/v1/memories/${m.id}/pin`, { pinned: !m.pinned });
                      await refreshStatus();
                      await reloadAll();
                    } catch (e) { showToast(friendlyError(e)); }
                  },
                }
              : null,
            !m.suppressed && m.kind !== 'persona'
              ? {
                  label: m.kind === 'user_profile' ? (zh ? '🔓 取消永久保鲜' : '🔓 Remove Decay-Immune') : (zh ? '🔒 永久保鲜' : '🔒 Make Decay-Immune'),
                  sub: m.kind === 'user_profile'
                    ? (zh ? '恢复为普通记忆 (episode)' : 'Switch back to regular episode')
                    : (zh ? '转为 user_profile：永不衰减，仅相关时注入' : 'Set kind=user_profile: never decays, recalled on demand'),
                  onClick: async () => {
                    try {
                      const nextKind = m.kind === 'user_profile' ? 'episode' : 'user_profile';
                      await state.api.request('POST', `/v1/memories/${m.id}/reclassify`, { expected_version: m.version, kind: nextKind });
                      showToast(nextKind === 'user_profile' ? (zh ? `已设为永久保鲜 (#${m.id})` : `Marked decay-immune (#${m.id})`) : (zh ? `已取消永久保鲜 (#${m.id})` : `Reverted to episode (#${m.id})`));
                      await refreshStatus();
                      await reloadAll();
                    } catch (e) { showToast(friendlyError(e)); }
                  },
                }
              : null,
            m.scope && m.scope !== 'personal'
              ? {
                  label: zh ? '⬆ 晋升为全局记忆' : '⬆ Promote to Global',
                  sub: zh ? '剥离项目细节后写入 personal' : 'Scrub specifics into personal',
                  onClick: () => openPromoteModal(m, reloadAll),
                }
              : null,
            {
              label: m.suppressed ? `▶ ${t('common.restore')}` : `⏸ ${t('common.suppress')}`,
              onClick: async () => {
                try {
                  await state.api.request('POST', `/v1/memories/${m.id}/${m.suppressed ? 'restore' : 'suppress'}`, {});
                  if (!m.suppressed && !incSup.checked) selectedIds.delete(m.id);
                  await refreshStatus();
                  await reloadAll();
                } catch (e) { showToast(friendlyError(e)); }
              },
            },
            { label: `🕘 ${t('common.revisions')}`, onClick: () => openRevisionsModal(m) },
            { divider: true },
            {
              label: `🗑 ${t('common.forget')}`,
              danger: true,
              onClick: async () => {
                if (!confirm(t('memories.forgetConfirm').replace('{id}', String(m.id)))) return;
                try {
                  await state.api.request('POST', `/v1/memories/${m.id}/forget`, { reason: 'webui' });
                  selectedIds.delete(m.id);
                  await refreshStatus();
                  await reloadAll();
                } catch (e) { showToast(friendlyError(e)); }
              },
            },
          ]);
        });
        const actions = el('div', { style: 'text-align:right;' }, moreBtn);

        const pills = [];
        if (m.pinned) pills.push(el('span', { className: 'pill pill-ok', text: zh ? '📌 红线' : '📌 PINNED', style: 'margin-left:4px;' }));
        if (m.kind === 'user_profile') pills.push(el('span', { className: 'pill pill-rec', text: zh ? '🔒 永久保鲜' : '🔒 Decay-Immune', style: 'margin-left:4px;' }));
        const auth = m.source_authority || 'agent_inferred';
        pills.push(el('span', { className: `pill ${auth === 'human_verified' ? 'pill-ok' : ''}`, text: authLabel(auth, zh), style: 'margin-left:4px;' }));
        if (m.importance != null && Math.abs(Number(m.importance) - 1.0) > 0.05) pills.push(el('span', { className: 'pill', text: `w=${Number(m.importance).toFixed(1)}`, style: 'margin-left:4px;' }));
        if (m.suppressed) pills.push(el('span', { className: 'pill pill-warn', text: zh ? '已暂停' : 'SUPPRESSED', style: 'margin-left:4px;' }));
        if (m.score != null) pills.push(el('span', { className: 'pill pill-ok', text: `Score ${Number(m.score).toFixed(2)}`, style: 'margin-left:4px;' }));
        if ((m.contradiction_hints || []).length) pills.push(el('span', { className: 'pill pill-warn', text: `⚡ CONFLICT #${m.contradiction_hints.join(',#')}`, style: 'margin-left:4px;' }));

        const metaTxt = `${m.scope} · ${m.kind}${m.topic ? ' · #' + m.topic : ''}`;
        const aliasesTxt = (m.search_terms || []).length ? `${zh ? '别名' : 'Aliases'}: ${m.search_terms.join(', ')}` : '';
        tbody.appendChild(el('tr', {}, [
          el('td', {}, chk),
          el('td', { style: 'white-space:nowrap;' }, [`#${m.id} v${m.version}`]),
          el('td', { className: 'muted' }, [el('div', { text: metaTxt }), el('div', { style: 'margin-top:4px;' }, pills)]),
          el('td', {}, [el('div', { text: m.content }), aliasesTxt ? el('div', { className: 'muted', text: aliasesTxt }) : null]),
          el('td', {}, actions),
        ]));
      }
      tbl.appendChild(tbody);
      listWrap.appendChild(el('div', { className: 'table-wrap' }, tbl));
    } catch (e) {
      if (mySeq !== loadSeq) return;
      listWrap.innerHTML = '';
      listWrap.appendChild(el('p', { className: 'err', text: friendlyError(e) }));
    }
  };

  const loadModuleOptions = async () => {
    try {
      const m = await state.api.request('GET', '/v1/modules');
      const prev = moduleSel.value;
      moduleSel.innerHTML = '';
      moduleSel.appendChild(el('option', { value: '*', text: zh ? '全部模块（按时间倒序）' : 'All Modules (Chronological)' }));
      const coreCnt = Number(m.core?.active ?? 0);
      const coreLbl = zh ? `🧠 ${m.core?.display_name || '核心常驻记忆'} (${coreCnt})` : `🧠 ${m.core?.display_name || 'Core Global'} (${coreCnt})`;
      moduleLabelMap.set('personal', coreLbl);
      moduleSel.appendChild(el('option', { value: 'personal', text: coreLbl }));
      for (const e of (m.envs || [])) {
        const title = e.display_name || (zh ? `本机环境 (${e.name.slice(4)})` : `Env (${e.name.slice(4)})`);
        const lbl = `🖥 ${title} (${Number(e.active ?? 0)})`;
        moduleLabelMap.set(e.name, lbl);
        moduleSel.appendChild(el('option', { value: e.name, text: lbl }));
      }
      for (const p of (m.scopes || [])) {
        const title = p.display_name || (p.name.startsWith('project:') ? p.name.slice(8) : p.name);
        const lbl = `📦 ${title} (${Number(p.active ?? 0)})`;
        moduleLabelMap.set(p.name, lbl);
        moduleSel.appendChild(el('option', { value: p.name, text: lbl }));
      }
      moduleSel.appendChild(el('option', { value: '__custom__', text: zh ? '✏ 自定义作用域...' : '✏ Custom Scope...' }));
      if ([...moduleSel.options].some((o) => o.value === prev)) moduleSel.value = prev;
    } catch { /* fallback defaults remain usable */ }
  };

  qInput.addEventListener('keydown', (ev) => { if (ev.key === 'Enter') loadList(); });
  customScopeIn.addEventListener('keydown', (ev) => {
    if (ev.key === 'Enter') {
      const v = customScopeIn.value.trim();
      incPersonal.checked = (!v || v === '*' || v === 'personal');
      loadList();
    }
  });
  moduleSel.addEventListener('change', () => {
    const isCustom = moduleSel.value === '__custom__';
    customScopeIn.classList.toggle('hidden', !isCustom);
    if (isCustom) { incPersonal.checked = false; customScopeIn.focus(); return; }
    // Restricting to a concrete project/env module disables personal blending by default so only Module A shows
    incPersonal.checked = (moduleSel.value === '*' || moduleSel.value === 'personal');
    loadList();
  });
  [kindFilter, authFilter, pinnedOnly, incPersonal, incSup].forEach((n) => n.addEventListener('change', loadList));

  searchCard.append(
    h3,
    el('div', { className: 'row', 'data-tour': 'memories-filters', style: 'margin-bottom:6px;flex-wrap:wrap;' }, [
      qInput, moduleSel, customScopeIn, kindFilter, authFilter,
      el('label', { className: 'row muted' }, [pinnedOnly, zh ? '仅看红线' : 'Pinned only']),
      el('label', { className: 'row muted' }, [incPersonal, t('memories.includePersonal')]),
      el('label', { className: 'row muted' }, [incSup, t('memories.includeSuppressed')]),
      el('button', { className: 'btn btn-primary', text: t('common.search'), onClick: loadList }),
    ]),
    bulkBar,
    listWrap,
  );

  // Add Memory card
  const addCard = el('div', { className: 'card' });
  const aContent = el('textarea', { placeholder: t('common.content') });
  const aScope = el('input', { type: 'text', value: 'personal' });
  const aKind = buildSelect(KINDS, 'episode');
  const aTopic = el('input', { type: 'text', placeholder: 'e.g. architecture' });
  const aAliases = el('input', { type: 'text', placeholder: 'e.g. SQLite WAL, 零依赖' });
  const aAuth = buildSelect(AUTHORITIES, 'human_verified', (a) => authLabel(a, zh));
  const aImp = el('input', { type: 'number', min: '0.1', max: '5.0', step: '0.1', value: '1.0' });
  const aPinned = el('input', { type: 'checkbox' });

  addCard.append(
    el('h3', { text: t('memories.addTitle') }),
    el('p', {
      className: 'muted',
      style: 'margin-top:0;font-size:12px;',
      text: zh
        ? '提示：📌「每轮必注 (Pinned)」适合 1~3 条硬红线；🔒「永久保鲜」选 user_profile（不衰减，仅相关时注入）；临时记忆选 transient。'
        : 'Tip: 📌 Pinned = 1–3 hard guardrails; 🔒 Decay-immune = user_profile (recalled on demand); short-lived = transient.',
    }),
    el('div', { className: 'grid-2' }, [
      el('label', { className: 'field' }, [t('common.scope'), aScope]),
      el('label', { className: 'field' }, [t('common.kind'), aKind]),
      el('label', { className: 'field' }, [t('common.topic'), aTopic]),
      el('label', { className: 'field' }, [t('common.aliases'), aAliases]),
      el('label', { className: 'field' }, [zh ? '来源权威度' : 'Source Authority', aAuth]),
      el('label', { className: 'field' }, [zh ? '权重 (0.1~5.0)' : 'Importance (0.1–5.0)', aImp]),
    ]),
    el('label', { className: 'row muted', style: 'margin-bottom:8px;' }, [aPinned, zh ? '📌 设为每轮必注红线 (Pinned)' : '📌 Mark as Pinned Guardrail']),
    el('label', { className: 'field' }, [t('common.content'), aContent]),
    el('button', {
      className: 'btn btn-primary',
      text: t('common.add'),
      onClick: async () => {
        try {
          const terms = aAliases.value.split(',').map((s) => s.trim()).filter(Boolean);
          const sc = aScope.value.trim() || 'personal';
          await state.api.request('POST', '/v1/memories', {
            content: aContent.value, scope: sc, kind: aKind.value, topic: aTopic.value.trim(),
            search_terms: terms, source_authority: aAuth.value, importance: Number(aImp.value || 1.0), pinned: aPinned.checked,
          });
          aContent.value = '';
          aAliases.value = '';
          aPinned.checked = false;
          if (activeScope() !== '*' && activeScope() !== sc) { moduleSel.value = '*'; customScopeIn.classList.add('hidden'); incPersonal.checked = true; }
          showToast(t('common.saved'));
          await refreshStatus();
          await loadModuleOptions();
          await loadList();
        } catch (e) { showToast(friendlyError(e)); }
      },
    }),
  );

  root.append(searchCard, addCard);
  await Promise.all([loadModuleOptions(), loadList()]);
}
