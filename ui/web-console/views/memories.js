/**
 * View 1: Official Memories management (all-scope default, kind/authority/pinned filters,
 * one-click Pin guardrail toggle, inline Edit/Correct dialog with authority & importance,
 * readable Revisions modal, suppress/restore, forget).
 */
import { closeDialog, el, friendlyError, helpIcon, openDialog, showToast, state, t } from '../lib/api.js';

const AUTHORITIES = ['human_verified', 'code_observed', 'doc_extracted', 'agent_inferred'];

function authLabel(auth, zh) {
  const map = zh
    ? {
      human_verified: '✓ 人工确认',
      code_observed: '</> 代码实测',
      doc_extracted: '📄 文档摘录',
      agent_inferred: '🤖 Agent 推断',
    }
    : {
      human_verified: '✓ Human',
      code_observed: '</> Code',
      doc_extracted: '📄 Doc',
      agent_inferred: '🤖 Inferred',
    };
  return map[auth] || map.agent_inferred;
}

function buildAuthSelect(selected, zh, includeAll = false) {
  const opts = [];
  if (includeAll) opts.push(el('option', { value: '', text: zh ? '全部权威度' : 'All authorities' }));
  for (const a of AUTHORITIES) {
    const o = el('option', { value: a, text: authLabel(a, zh) });
    if (a === selected) o.selected = true;
    opts.push(o);
  }
  return el('select', {}, opts);
}

export async function renderMemoriesView(root, { refreshStatus }) {
  const zh = state.lang === 'zh';
  const searchCard = el('div', { className: 'card' });
  const h3 = el('h3', {}, [t('memories.title'), helpIcon('scope')]);
  const qInput = el('input', { type: 'text', placeholder: t('memories.searchPlaceholder'), style: 'flex:1;min-width:220px;' });
  const scopeInput = el('input', { type: 'text', value: '*', style: 'width:160px;', placeholder: t('memories.scopePlaceholder') });
  const kindFilter = el('select', {}, [
    el('option', { value: '', text: zh ? '全部类型' : 'All kinds' }),
    ...['episode', 'user_profile', 'transient', 'persona'].map((k) => el('option', { value: k, text: k })),
  ]);
  const authFilter = buildAuthSelect('', zh, true);
  const pinnedOnly = el('input', { type: 'checkbox' });
  const incPersonal = el('input', { type: 'checkbox', checked: true });
  const incSup = el('input', { type: 'checkbox' });
  const listWrap = el('div');

  const openEditModal = (m, onDone) => {
    const cIn = el('textarea', { style: 'min-height:110px;' });
    cIn.value = m.content || '';
    const tIn = el('input', { type: 'text', value: m.topic || '' });
    const aIn = el('input', { type: 'text', value: (m.search_terms || []).join(', ') });
    const authSel = buildAuthSelect(m.source_authority || 'human_verified', zh, false);
    const impIn = el('input', { type: 'number', min: '0.1', max: '5.0', step: '0.1', value: String(m.importance ?? 1.0) });
    openDialog(`${t('memories.editTitle')} #${m.id} (v${m.version})`, [
      el('label', { className: 'field' }, [t('common.content'), cIn]),
      el('div', { className: 'grid-2' }, [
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
              await state.api.request('POST', `/v1/memories/${m.id}/correct`, {
                content: cIn.value,
                expected_version: m.version,
                topic: tIn.value.trim(),
                search_terms: terms,
                source_authority: authSel.value,
                importance: Number(impIn.value || 1.0),
              });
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

  const loadList = async () => {
    const q = qInput.value.trim();
    const sc = scopeInput.value.trim() || '*';
    listWrap.innerHTML = '';
    try {
      let items;
      if (q) {
        const res = await state.api.request('POST', '/v1/search', {
          query: q, scope: sc, include_personal: incPersonal.checked,
          kind: kindFilter.value || undefined, limit: 25,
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
        el('th', { text: 'ID / Ver' }),
        el('th', { text: zh ? '作用域 / 分类 / 权威度' : 'Scope / Kind / Authority' }),
        el('th', { text: t('common.content') }),
        el('th', { text: zh ? '操作' : 'Actions' }),
      ])));
      const tbody = el('tbody');
      for (const m of items) {
        const actions = el('div', { className: 'row' });
        actions.appendChild(el('button', {
          className: `btn btn-sm ${m.pinned ? 'btn-primary' : ''}`,
          text: m.pinned ? (zh ? '📌 取消红线' : '📌 Unpin') : (zh ? '📌 设红线' : '📌 Pin'),
          title: zh ? '每轮必注红线保障位（建议 ≤ 3 条）' : 'Guaranteed per-turn guardrail slot (keep <= 3)',
          onClick: async () => {
            try {
              await state.api.request('POST', `/v1/memories/${m.id}/pin`, { pinned: !m.pinned });
              await refreshStatus();
              await loadList();
            } catch (e) { showToast(friendlyError(e)); }
          },
        }));
        actions.appendChild(el('button', {
          className: 'btn btn-sm btn-primary',
          text: t('common.edit'),
          onClick: () => openEditModal(m, loadList),
        }));
        actions.appendChild(el('button', {
          className: 'btn btn-sm',
          text: m.suppressed ? t('common.restore') : t('common.suppress'),
          onClick: async () => {
            try {
              await state.api.request('POST', `/v1/memories/${m.id}/${m.suppressed ? 'restore' : 'suppress'}`, {});
              await refreshStatus();
              await loadList();
            } catch (e) { showToast(friendlyError(e)); }
          },
        }));
        actions.appendChild(el('button', {
          className: 'btn btn-sm',
          text: t('common.revisions'),
          onClick: () => openRevisionsModal(m),
        }));
        actions.appendChild(el('button', {
          className: 'btn btn-sm btn-danger',
          text: t('common.forget'),
          onClick: async () => {
            if (!confirm(t('memories.forgetConfirm').replace('{id}', String(m.id)))) return;
            try {
              await state.api.request('POST', `/v1/memories/${m.id}/forget`, { reason: 'webui' });
              await refreshStatus();
              await loadList();
            } catch (e) { showToast(friendlyError(e)); }
          },
        }));

        const pills = [];
        if (m.pinned) pills.push(el('span', { className: 'pill pill-ok', text: zh ? '📌 红线' : '📌 PINNED', style: 'margin-left:4px;' }));
        const auth = m.source_authority || 'agent_inferred';
        pills.push(el('span', {
          className: `pill ${auth === 'human_verified' ? 'pill-ok' : ''}`,
          text: authLabel(auth, zh),
          style: 'margin-left:4px;',
        }));
        if (m.importance != null && Math.abs(Number(m.importance) - 1.0) > 0.05) {
          pills.push(el('span', { className: 'pill', text: `w=${Number(m.importance).toFixed(1)}`, style: 'margin-left:4px;' }));
        }
        if (m.suppressed) pills.push(el('span', { className: 'pill pill-warn', text: zh ? '已暂停' : 'SUPPRESSED', style: 'margin-left:4px;' }));
        if (m.score != null) pills.push(el('span', { className: 'pill pill-ok', text: `Score ${Number(m.score).toFixed(2)}`, style: 'margin-left:4px;' }));
        if ((m.contradiction_hints || []).length) {
          pills.push(el('span', { className: 'pill pill-warn', text: `⚡ CONFLICT #${m.contradiction_hints.join(',#')}`, style: 'margin-left:4px;' }));
        }

        const metaTxt = `${m.scope} · ${m.kind}${m.topic ? ' · #' + m.topic : ''}`;
        const aliasesTxt = (m.search_terms || []).length ? `${zh ? '别名' : 'Aliases'}: ${m.search_terms.join(', ')}` : '';
        tbody.appendChild(el('tr', {}, [
          el('td', { style: 'white-space:nowrap;' }, [`#${m.id} v${m.version}`]),
          el('td', { className: 'muted' }, [el('div', { text: metaTxt }), el('div', { style: 'margin-top:4px;' }, pills)]),
          el('td', {}, [el('div', { text: m.content }), aliasesTxt ? el('div', { className: 'muted', text: aliasesTxt }) : null]),
          el('td', {}, actions),
        ]));
      }
      tbl.appendChild(tbody);
      listWrap.appendChild(tbl);
    } catch (e) {
      listWrap.appendChild(el('p', { className: 'err', text: friendlyError(e) }));
    }
  };

  qInput.addEventListener('keydown', (ev) => { if (ev.key === 'Enter') loadList(); });
  scopeInput.addEventListener('keydown', (ev) => { if (ev.key === 'Enter') loadList(); });
  kindFilter.addEventListener('change', loadList);
  authFilter.addEventListener('change', loadList);
  pinnedOnly.addEventListener('change', loadList);

  searchCard.append(
    h3,
    el('div', { className: 'row', style: 'margin-bottom:8px;flex-wrap:wrap;' }, [
      qInput, scopeInput, kindFilter, authFilter,
      el('label', { className: 'row muted' }, [pinnedOnly, zh ? '仅看红线' : 'Pinned only']),
      el('label', { className: 'row muted' }, [incPersonal, t('memories.includePersonal')]),
      el('label', { className: 'row muted' }, [incSup, t('memories.includeSuppressed')]),
      el('button', { className: 'btn btn-primary', text: t('common.search'), onClick: loadList }),
    ]),
    listWrap,
  );

  // Add Memory card
  const addCard = el('div', { className: 'card' });
  const aContent = el('textarea', { placeholder: t('common.content') });
  const aScope = el('input', { type: 'text', value: 'personal' });
  const aKind = el('select', {}, ['episode', 'user_profile', 'transient', 'persona'].map((k) => el('option', { value: k, text: k })));
  const aTopic = el('input', { type: 'text', placeholder: 'e.g. architecture' });
  const aAliases = el('input', { type: 'text', placeholder: 'e.g. SQLite WAL, 零依赖' });
  const aAuth = buildAuthSelect('human_verified', zh, false);
  const aImp = el('input', { type: 'number', min: '0.1', max: '5.0', step: '0.1', value: '1.0' });
  const aPinned = el('input', { type: 'checkbox' });

  addCard.append(
    el('h3', { text: t('memories.addTitle') }),
    el('p', {
      className: 'muted',
      style: 'margin-top:0;font-size:12px;',
      text: zh
        ? '提示：📌「每轮必注 (Pinned)」适合 1~3 条硬红线（占红线保障位）；🔒「永久保鲜」选类型 user_profile（不随时间衰减，相关时按需召回、平时 0 Token 消耗）；临时记忆选 transient（14 天快衰减）。'
        : 'Tip: 📌 Pinned = guaranteed per-turn guardrail (best for 1–3 hard rules); 🔒 Decay-immune = kind user_profile (never decays, recalled on demand at 0 idle tokens); short-lived = transient (14-day half-life).',
    }),
    el('div', { className: 'grid-2' }, [
      el('label', { className: 'field' }, [t('common.scope'), aScope]),
      el('label', { className: 'field' }, [t('common.kind'), aKind]),
      el('label', { className: 'field' }, [t('common.topic'), aTopic]),
      el('label', { className: 'field' }, [t('common.aliases'), aAliases]),
      el('label', { className: 'field' }, [zh ? '来源权威度' : 'Source Authority', aAuth]),
      el('label', { className: 'field' }, [zh ? '权重 (0.1~5.0)' : 'Importance (0.1–5.0)', aImp]),
    ]),
    el('label', { className: 'row muted', style: 'margin-bottom:8px;' }, [
      aPinned, zh ? '📌 设为每轮必注红线 (Pinned Guardrail)' : '📌 Mark as per-turn Pinned Guardrail',
    ]),
    el('label', { className: 'field' }, [t('common.content'), aContent]),
    el('button', {
      className: 'btn btn-primary',
      text: t('common.add'),
      onClick: async () => {
        try {
          const terms = aAliases.value.split(',').map((s) => s.trim()).filter(Boolean);
          const sc = aScope.value.trim() || 'personal';
          await state.api.request('POST', '/v1/memories', {
            content: aContent.value, scope: sc,
            kind: aKind.value, topic: aTopic.value.trim(), search_terms: terms,
            source_authority: aAuth.value, importance: Number(aImp.value || 1.0),
            pinned: aPinned.checked,
          });
          aContent.value = '';
          aAliases.value = '';
          aPinned.checked = false;
          if (scopeInput.value.trim() !== '*' && scopeInput.value.trim() !== sc) {
            scopeInput.value = '*';
          }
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
