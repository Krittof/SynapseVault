/**
 * View 1: Official Memories management (search, dual-scope, CRUD, suppress/restore, forget, revisions).
 */
import { el, helpIcon, showToast, state, t } from '../lib/api.js';

export async function renderMemoriesView(root, { refreshStatus }) {
  const searchCard = el('div', { className: 'card' });
  const h3 = el('h3', {}, [t('memories.title'), helpIcon('scope')]);
  const qInput = el('input', { type: 'text', placeholder: t('memories.searchPlaceholder'), style: 'flex:1;min-width:240px;' });
  const scopeInput = el('input', { type: 'text', value: 'personal', style: 'width:150px;', placeholder: 'personal / project:...' });
  const incPersonal = el('input', { type: 'checkbox', checked: 'checked' });
  const incSup = el('input', { type: 'checkbox' });
  const listWrap = el('div');

  const loadList = async () => {
    const q = qInput.value.trim();
    const sc = scopeInput.value.trim() || 'personal';
    listWrap.innerHTML = '';
    try {
      let items;
      if (q) {
        const res = await state.api.request('POST', '/v1/search', {
          query: q, scope: sc, include_personal: incPersonal.checked, limit: 20,
        });
        items = res.results || [];
        listWrap.appendChild(el('p', { className: 'muted', text: `Tier: ${res.tier} · ${res.elapsed_ms} ms · ${res.reason}` }));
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
      const tbl = el('table');
      tbl.appendChild(el('thead', {}, el('tr', {}, [
        el('th', { text: 'ID / Ver' }), el('th', { text: 'Scope / Kind / Topic' }),
        el('th', { text: t('common.content') }), el('th', { text: 'Actions' }),
      ])));
      const tbody = el('tbody');
      for (const m of items) {
        const actions = el('div', { className: 'row' });
        actions.appendChild(el('button', {
          className: 'btn btn-sm',
          text: m.suppressed ? t('common.restore') : t('common.suppress'),
          onClick: async () => {
            try {
              await state.api.request('POST', `/v1/memories/${m.id}/${m.suppressed ? 'restore' : 'suppress'}`, {});
              await refreshStatus();
              await loadList();
            } catch (e) { showToast(e.message); }
          },
        }));
        actions.appendChild(el('button', {
          className: 'btn btn-sm',
          text: t('common.revisions'),
          onClick: async () => {
            try {
              const r = await state.api.request('GET', `/v1/memories/${m.id}/revisions`);
              alert(JSON.stringify(r.items, null, 2));
            } catch (e) { showToast(e.message); }
          },
        }));
        actions.appendChild(el('button', {
          className: 'btn btn-sm btn-danger',
          text: t('common.forget'),
          onClick: async () => {
            if (!confirm(`Permanently forget memory #${m.id}? A tombstone will block resurrection.`)) return;
            try {
              await state.api.request('POST', `/v1/memories/${m.id}/forget`, { reason: 'webui' });
              await refreshStatus();
              await loadList();
            } catch (e) { showToast(e.message); }
          },
        }));
        const metaTxt = `${m.scope} · ${m.kind}${m.topic ? ' · #' + m.topic : ''}${m.suppressed ? ' [SUPPRESSED]' : ''}`;
        const aliasesTxt = (m.search_terms || []).length ? `\nAliases: ${m.search_terms.join(', ')}` : '';
        tbody.appendChild(el('tr', {}, [
          el('td', { text: `#${m.id} v${m.version}` }),
          el('td', { className: 'muted', text: metaTxt }),
          el('td', {}, [el('div', { text: m.content }), aliasesTxt ? el('div', { className: 'muted', text: aliasesTxt }) : null]),
          el('td', {}, actions),
        ]));
      }
      tbl.appendChild(tbody);
      listWrap.appendChild(tbl);
    } catch (e) {
      listWrap.appendChild(el('p', { className: 'err', text: e.message }));
    }
  };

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
          await state.api.request('POST', '/v1/memories', {
            content: aContent.value, scope: aScope.value || 'personal',
            kind: aKind.value, topic: aTopic.value, search_terms: terms,
          });
          aContent.value = '';
          aAliases.value = '';
          showToast('Saved');
          await refreshStatus();
          await loadList();
        } catch (e) { showToast(e.message); }
      },
    }),
  );

  root.append(searchCard, addCard);
  await loadList();
}
