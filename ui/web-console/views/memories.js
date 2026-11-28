/**
 * View 1: Official Memories management (all-scope default, search score badges,
 * inline Edit/Correct dialog, readable Revisions modal, suppress/restore, forget).
 */
import { closeDialog, el, friendlyError, helpIcon, openDialog, showToast, state, t } from '../lib/api.js';

export async function renderMemoriesView(root, { refreshStatus }) {
  const searchCard = el('div', { className: 'card' });
  const h3 = el('h3', {}, [t('memories.title'), helpIcon('scope')]);
  const qInput = el('input', { type: 'text', placeholder: t('memories.searchPlaceholder'), style: 'flex:1;min-width:280px;' });
  const scopeInput = el('input', { type: 'text', value: '*', style: 'width:190px;', placeholder: t('memories.scopePlaceholder') });
  const incPersonal = el('input', { type: 'checkbox', checked: true });
  const incSup = el('input', { type: 'checkbox' });
  const listWrap = el('div');

  const openEditModal = (m, onDone) => {
    const cIn = el('textarea', { style: 'min-height:110px;' });
    cIn.value = m.content || '';
    const tIn = el('input', { type: 'text', value: m.topic || '' });
    const aIn = el('input', { type: 'text', value: (m.search_terms || []).join(', ') });
    openDialog(`${t('memories.editTitle')} #${m.id} (v${m.version})`, [
      el('label', { className: 'field' }, [t('common.content'), cIn]),
      el('div', { className: 'grid-2' }, [
        el('label', { className: 'field' }, [t('common.topic'), tIn]),
        el('label', { className: 'field' }, [t('common.aliases'), aIn]),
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
          query: q, scope: sc, include_personal: incPersonal.checked, limit: 20,
        });
        items = res.results || [];
        listWrap.appendChild(el('p', { className: 'muted', text: `Tier: ${res.tier} · ${res.elapsed_ms} ms · ${res.reason || 'ok'}` }));
      } else {
        const res = await state.api.request(
          'GET',
          `/v1/memories?scope=${encodeURIComponent(sc)}&include_suppressed=${incSup.checked}&limit=100`,
        );
        items = res.items || [];
      }
      if (!items.length) {
        listWrap.appendChild(el('p', { className: 'muted', text: t('common.noData') }));
        return;
      }
      const zh = state.lang === 'zh';
      const tbl = el('table');
      tbl.appendChild(el('thead', {}, el('tr', {}, [
        el('th', { text: 'ID / Ver' }),
        el('th', { text: zh ? '作用域 / 类型 / 主题' : 'Scope / Kind / Topic' }),
        el('th', { text: t('common.content') }),
        el('th', { text: zh ? '操作' : 'Actions' }),
      ])));
      const tbody = el('tbody');
      for (const m of items) {
        const actions = el('div', { className: 'row' });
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

        const scorePill = m.score != null
          ? el('span', { className: 'pill pill-ok', text: `Score ${Number(m.score).toFixed(2)}`, style: 'margin-left:6px;' })
          : null;
        const supPill = m.suppressed
          ? el('span', { className: 'pill pill-warn', text: zh ? '已暂停' : 'SUPPRESSED', style: 'margin-left:6px;' })
          : null;
        const metaTxt = `${m.scope} · ${m.kind}${m.topic ? ' · #' + m.topic : ''}`;
        const aliasesTxt = (m.search_terms || []).length ? `${zh ? '别名' : 'Aliases'}: ${m.search_terms.join(', ')}` : '';
        tbody.appendChild(el('tr', {}, [
          el('td', { style: 'white-space:nowrap;' }, [`#${m.id} v${m.version}`]),
          el('td', { className: 'muted' }, [metaTxt, supPill, scorePill]),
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

  searchCard.append(
    h3,
    el('div', { className: 'row', style: 'margin-bottom:10px;' }, [
      qInput, scopeInput,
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

  addCard.append(
    el('h3', { text: t('memories.addTitle') }),
    el('div', { className: 'grid-2' }, [
      el('label', { className: 'field' }, [t('common.scope'), aScope]),
      el('label', { className: 'field' }, [t('common.kind'), aKind]),
      el('label', { className: 'field' }, [t('common.topic'), aTopic]),
      el('label', { className: 'field' }, [t('common.aliases'), aAliases]),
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
          });
          aContent.value = '';
          aAliases.value = '';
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
