/**
 * View 1: Official Memories management (kind/authority/pinned filters, one-click Pin guardrail,
 * in-place Reclassify/Move, one-click Promote to Global, Multi-Select Two-Phase Bulk Remediation
 * with dry_run preview & Batch Rollback, Revisions modal, suppress/restore, forget).
 */
import { closeDialog, el, friendlyError, helpIcon, openActionMenu, openDialog, showToast, state, t } from '../lib/api.js';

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
  const scopeInput = el('input', { type: 'text', value: '*', style: 'width:150px;', placeholder: t('memories.scopePlaceholder') });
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

  const openBatchModal = (onDone) => {
    const actSel = buildSelect(
      ['move_scope', 'reclassify', 'replace', 'supersede', 'suppress', 'restore', 'forget'],
      'move_scope',
      (a) => (zh ? {
        move_scope: '批量迁移作用域 (move_scope)',
        reclassify: '批量改类型/主题/权威度 (reclassify)',
        replace: '批量搜索替换文本 (replace)',
        supersede: '批量取代旧记忆 (supersede)',
        suppress: '批量暂停 (suppress)',
        restore: '批量恢复 (restore)',
        forget: '批量永久遗忘 (forget)',
      }[a] : a),
    );
    const idsNote = el('p', {
      className: 'muted',
      style: 'margin-top:0;font-size:12px;',
      text: selectedIds.size
        ? (zh ? `已勾选 ${selectedIds.size} 条记忆（将仅作用于勾选 ID）` : `Selected ${selectedIds.size} IDs (scoped to selection)`)
        : (zh ? '未勾选单条：将按当前筛选栏（作用域/类型/权威度）+ 下方关键词筛选' : 'No rows checked: will use current filters + keyword below'),
    });
    const kwIn = el('input', { type: 'text', placeholder: zh ? '正文包含关键词（可选）' : 'Content contains (optional)' });
    const pTargetSc = el('input', { type: 'text', placeholder: 'personal / project:slug' });
    const pFind = el('input', { type: 'text', placeholder: zh ? '查找文本 (replace)' : 'Find text (replace)' });
    const pRepl = el('input', { type: 'text', placeholder: zh ? '替换为 (replace)' : 'Replace with' });
    const pRegex = el('input', { type: 'checkbox' });
    const pWin = el('input', { type: 'number', min: '1', placeholder: zh ? '新真理记忆 ID (supersede)' : 'Winner ID (supersede)' });
    const pKind = buildSelect(KINDS, '', null, zh ? '不修改类型' : 'Keep kind');
    const pTopic = el('input', { type: 'text', placeholder: zh ? '新主题 (reclassify 可选)' : 'New topic (reclassify)' });
    const pAuth = buildSelect(AUTHORITIES, '', (a) => authLabel(a, zh), zh ? '不修改权威度' : 'Keep authority');
    const previewBox = el('div');

    const buildReq = () => {
      const wantIncSup = actSel.value === 'restore' ? true : incSup.checked;
      const filt = selectedIds.size
        ? { ids: [...selectedIds], include_suppressed: wantIncSup }
        : {
          scope: scopeInput.value.trim() || '*',
          kind: kindFilter.value || undefined,
          source_authority: authFilter.value || undefined,
          query_contains: kwIn.value.trim() || undefined,
          include_suppressed: wantIncSup,
        };
      const params = {};
      if (pTargetSc.value.trim()) params.target_scope = pTargetSc.value.trim();
      if (pFind.value) { params.find = pFind.value; params.replace = pRepl.value; if (pRegex.checked) params.regex = true; }
      if (pWin.value) params.winner_id = Number(pWin.value);
      if (pKind.value) params.kind = pKind.value;
      if (pTopic.value.trim()) params.topic = pTopic.value.trim();
      if (pAuth.value) params.source_authority = pAuth.value;
      return { action: actSel.value, filter: filt, params };
    };

    const runPreview = async () => {
      previewBox.innerHTML = '';
      try {
        const req = buildReq();
        const r = await state.api.request('POST', '/v1/memories/batch', { ...req, dry_run: true });
        previewBox.appendChild(el('p', {
          text: zh ? `预览命中 ${r.matched_count} 条（以下展示前 ${r.preview.length} 条）：` : `Dry-run matched ${r.matched_count} items:`,
        }));
        const pre = el('pre', { className: 'code', style: 'max-height:180px;overflow:auto;', text: JSON.stringify(r.preview, null, 2) });
        previewBox.appendChild(pre);
        if (r.matched_count > 0) {
          previewBox.appendChild(el('button', {
            type: 'button',
            className: req.action === 'forget' ? 'btn btn-danger' : 'btn btn-primary',
            text: zh ? `确认执行（影响 ${r.matched_count} 条，可按批次号回滚）` : `Confirm Execute (${r.matched_count} items)`,
            onClick: async () => {
              try {
                const ex = await state.api.request('POST', '/v1/memories/batch', { ...req, dry_run: false, confirm_token: r.confirm_token });
                closeDialog();
                selectedIds.clear();
                const errNote = (ex.errors || []).length
                  ? (zh ? `，跳过冲突 ${ex.errors.length} 条` : `, ${ex.errors.length} skipped`)
                  : '';
                showToast(zh ? `批量完成：影响 ${ex.affected} 条${errNote}（批次 ${ex.batch_id}）` : `Batch done: ${ex.affected} affected${errNote} (${ex.batch_id})`);
                await refreshStatus();
                await onDone();
              } catch (e) { showToast(friendlyError(e)); }
            },
          }));
        }
      } catch (e) { previewBox.appendChild(el('p', { className: 'err', text: friendlyError(e) })); }
    };

    openDialog(zh ? '🛠 大规模批量纠错（两阶段预览确认）' : '🛠 Bulk Remediation (Two-Phase Dry-Run)', [
      idsNote,
      el('div', { className: 'grid-2' }, [
        el('label', { className: 'field' }, [zh ? '批量操作' : 'Action', actSel]),
        el('label', { className: 'field' }, [zh ? '关键词过滤' : 'Keyword Filter', kwIn]),
        el('label', { className: 'field' }, [zh ? '目标作用域 (move_scope)' : 'Target Scope', pTargetSc]),
        el('label', { className: 'field' }, [zh ? '新类型 (reclassify)' : 'New Kind', pKind]),
        el('label', { className: 'field' }, [zh ? '新权威度 (reclassify)' : 'New Authority', pAuth]),
        el('label', { className: 'field' }, [zh ? '查找文本 (replace)' : 'Find Text', pFind]),
        el('label', { className: 'field' }, [zh ? '替换为 (replace)' : 'Replace With', pRepl]),
        el('label', { className: 'field' }, [zh ? '新主题 (reclassify)' : 'New Topic', pTopic]),
        el('label', { className: 'field' }, [zh ? '胜出 ID (supersede)' : 'Winner ID', pWin]),
      ]),
      el('label', { className: 'row muted', style: 'margin:4px 0;' }, [pRegex, zh ? '使用正则替换 (regex)' : 'Use Regex (replace)']),
      el('div', { className: 'row', style: 'margin:8px 0;' }, [
        el('button', { type: 'button', className: 'btn btn-primary', text: zh ? '第 1 步：Dry-Run 预览影响' : 'Step 1: Dry-Run Preview', onClick: runPreview }),
        el('button', { type: 'button', className: 'btn', text: t('common.cancel'), onClick: closeDialog }),
      ]),
      previewBox,
    ]);
  };

  const openBatchesModal = async (onDone) => {
    try {
      const res = await state.api.request('GET', '/v1/batches?limit=25');
      const items = res.batches || [];
      if (!items.length) {
        openDialog(zh ? '批次记录与一键回滚' : 'Batch History & Rollback', el('p', { className: 'muted', text: t('common.noData') }));
        return;
      }
      const rows = items.map((b) => el('div', { className: 'card', style: 'margin-bottom:8px;padding:10px;' }, [
        el('div', { className: 'row-between' }, [
          el('strong', { text: `${b.batch_id} · ${b.action} (${b.affected})` }),
          b.rolled_back_at
            ? el('span', { className: 'pill pill-warn', text: zh ? '已回滚' : 'Rolled back' })
            : (b.action !== 'forget'
              ? el('button', {
                className: 'btn btn-sm btn-danger',
                text: zh ? '一键回滚' : 'Rollback',
                onClick: async () => {
                  try {
                    const rb = await state.api.request('POST', `/v1/batches/${encodeURIComponent(b.batch_id)}/rollback`, {});
                    closeDialog();
                    showToast(zh ? `已回滚 ${rb.reverted} 条记忆` : `Reverted ${rb.reverted} memories`);
                    await refreshStatus();
                    await onDone();
                  } catch (e) { showToast(friendlyError(e)); }
                },
              })
              : el('span', { className: 'muted', text: zh ? '不可撤销' : 'Permanent' })),
        ]),
        el('div', { className: 'muted', text: `${b.actor} · ${b.created_at}` }),
      ]));
      openDialog(zh ? '批次记录与一键回滚（含自动整理批次）' : 'Batch History & 1-Click Rollback', rows);
    } catch (e) { showToast(friendlyError(e)); }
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
      el('button', { className: 'btn btn-sm btn-primary', text: zh ? '🛠 批量纠错 / 迁移 / 替换' : '🛠 Bulk Remediate', onClick: () => openBatchModal(loadList) }),
      el('button', { className: 'btn btn-sm', text: zh ? '↩ 批次历史 / 一键回滚' : '↩ Batch Rollback', onClick: () => openBatchesModal(loadList) }),
    );
    if (selectedIds.size) {
      bulkBar.appendChild(
        el('button', { className: 'btn btn-sm', text: zh ? '清空勾选' : 'Clear', onClick: () => { selectedIds.clear(); loadList(); } }),
      );
    }
  };

  const loadList = async () => {
    const q = qInput.value.trim();
    const sc = scopeInput.value.trim() || '*';
    listWrap.innerHTML = '';
    renderBulkBar();
    try {
      let items;
      if (q) {
        const res = await state.api.request('POST', '/v1/search', {
          query: q, scope: sc, include_personal: incPersonal.checked, kind: kindFilter.value || undefined, limit: 25,
        });
        items = res.results || [];
        if (authFilter.value) items = items.filter((x) => (x.source_authority || 'agent_inferred') === authFilter.value);
        if (pinnedOnly.checked) items = items.filter((x) => Boolean(x.pinned));
        const supInfo = res.superseded_filtered ? ` · superseded_folded=${res.superseded_filtered}` : '';
        listWrap.appendChild(el('p', { className: 'muted', text: `Tier: ${res.tier} · ${res.elapsed_ms} ms · ${res.reason || 'ok'}${supInfo}` }));
      } else {
        const qp = new URLSearchParams({ scope: sc, include_suppressed: String(incSup.checked), limit: '100' });
        if (kindFilter.value) qp.set('kind', kindFilter.value);
        if (authFilter.value) qp.set('source_authority', authFilter.value);
        if (pinnedOnly.checked) qp.set('pinned', 'true');
        const res = await state.api.request('GET', `/v1/memories?${qp.toString()}`);
        items = res.items || [];
      }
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
            { label: `✏ ${t('common.edit')}`, onClick: () => openEditModal(m, loadList) },
            {
              label: m.pinned ? (zh ? '📌 取消红线' : '📌 Unpin') : (zh ? '📌 设红线' : '📌 Pin Guardrail'),
              sub: zh ? '每轮强制带入，豁免时间衰减' : 'Always injected, exempt from decay',
              onClick: async () => {
                try {
                  await state.api.request('POST', `/v1/memories/${m.id}/pin`, { pinned: !m.pinned });
                  await refreshStatus();
                  await loadList();
                } catch (e) { showToast(friendlyError(e)); }
              },
            },
            m.scope && m.scope !== 'personal'
              ? {
                  label: zh ? '⬆ 晋升为全局记忆' : '⬆ Promote to Global',
                  sub: zh ? '剥离项目细节后写入 personal' : 'Scrub specifics into personal',
                  onClick: () => openPromoteModal(m, loadList),
                }
              : null,
            {
              label: m.suppressed ? `▶ ${t('common.restore')}` : `⏸ ${t('common.suppress')}`,
              onClick: async () => {
                try {
                  await state.api.request('POST', `/v1/memories/${m.id}/${m.suppressed ? 'restore' : 'suppress'}`, {});
                  await refreshStatus();
                  await loadList();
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
                  await refreshStatus();
                  await loadList();
                } catch (e) { showToast(friendlyError(e)); }
              },
            },
          ]);
        });
        const actions = el('div', { style: 'text-align:right;' }, moreBtn);

        const pills = [];
        if (m.pinned) pills.push(el('span', { className: 'pill pill-ok', text: zh ? '📌 红线' : '📌 PINNED', style: 'margin-left:4px;' }));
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
    } catch (e) { listWrap.appendChild(el('p', { className: 'err', text: friendlyError(e) })); }
  };

  qInput.addEventListener('keydown', (ev) => { if (ev.key === 'Enter') loadList(); });
  scopeInput.addEventListener('keydown', (ev) => { if (ev.key === 'Enter') loadList(); });
  [kindFilter, authFilter, pinnedOnly].forEach((n) => n.addEventListener('change', loadList));

  searchCard.append(
    h3,
    el('div', { className: 'row', style: 'margin-bottom:6px;flex-wrap:wrap;' }, [
      qInput, scopeInput, kindFilter, authFilter,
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
          if (scopeInput.value.trim() !== '*' && scopeInput.value.trim() !== sc) scopeInput.value = '*';
          showToast(t('common.saved'));
          await refreshStatus();
          await loadList();
        } catch (e) { showToast(friendlyError(e)); }
      },
    }),
  );

  root.append(searchCard, addCard);
  await loadList();
}
