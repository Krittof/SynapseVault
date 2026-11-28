/**
 * View 3: Staging Inbox with human-friendly Promote-to-Memory & Discard controls,
 * plus collapsible Agent Work-Packet JSON preview.
 */
import { closeDialog, el, friendlyError, helpIcon, openDialog, showToast, state, t } from '../lib/api.js';

export async function renderInboxView(root, { refreshStatus }) {
  const capCard = el('div', { className: 'card' });
  const cText = el('textarea', { placeholder: t('inbox.capturePlaceholder') });
  const cScope = el('input', { type: 'text', value: 'personal' });

  const qCard = el('div', { className: 'card' });
  const qList = el('div');
  const pullBox = el('pre', { className: 'code hidden' });

  const openPromoteDialog = (ev, onDone) => {
    const contentIn = el('textarea', { style: 'min-height:100px;' });
    contentIn.value = ev.content || '';
    const scopeIn = el('input', { type: 'text', value: ev.scope || 'personal' });
    const kindSel = el('select', {}, ['episode', 'user_profile', 'transient'].map((k) => el('option', { value: k, text: k })));
    const topicIn = el('input', { type: 'text', placeholder: 'e.g. lifestyle / architecture' });
    const aliasesIn = el('input', { type: 'text', placeholder: 'e.g. coffee, 冰美式' });

    openDialog(`${t('inbox.promoteTitle')} #${ev.id}`, [
      el('div', { className: 'grid-2' }, [
        el('label', { className: 'field' }, [t('common.scope'), scopeIn]),
        el('label', { className: 'field' }, [t('common.kind'), kindSel]),
        el('label', { className: 'field' }, [t('common.topic'), topicIn]),
        el('label', { className: 'field' }, [t('common.aliases'), aliasesIn]),
      ]),
      el('label', { className: 'field' }, [t('common.content'), contentIn]),
      el('div', { className: 'row-end' }, [
        el('button', { type: 'button', className: 'btn', text: t('common.cancel'), onClick: closeDialog }),
        el('button', {
          type: 'button',
          className: 'btn btn-primary',
          text: t('inbox.promoteBtn'),
          onClick: async () => {
            try {
              const terms = aliasesIn.value.split(',').map((s) => s.trim()).filter(Boolean);
              const res = await state.api.request('POST', '/v1/consolidate/commit', {
                scope: scopeIn.value.trim() || 'personal',
                inbox_ids: [ev.id],
                memories: [
                  {
                    scope: scopeIn.value.trim() || 'personal',
                    kind: kindSel.value,
                    topic: topicIn.value.trim(),
                    search_terms: terms,
                    content: contentIn.value.trim(),
                    source_client: ev.source_client || 'webui',
                    machine: ev.machine || 'local',
                  },
                ],
              });
              if (res.rejected && res.rejected.length) {
                showToast(friendlyError({ message: res.rejected[0].message || 'Rejected' }));
                return;
              }
              closeDialog();
              showToast(t('inbox.promotedToast'));
              await refreshStatus();
              await onDone();
            } catch (e) { showToast(friendlyError(e)); }
          },
        }),
      ]),
    ]);
  };

  const discardItem = async (ev, onDone) => {
    try {
      await state.api.request('POST', '/v1/consolidate/commit', {
        scope: ev.scope || 'personal',
        skip_inbox_ids: [ev.id],
        memories: [],
      });
      showToast(t('inbox.discardedToast'));
      await refreshStatus();
      await onDone();
    } catch (e) { showToast(friendlyError(e)); }
  };

  const loadInbox = async () => {
    qList.innerHTML = '';
    try {
      const res = await state.api.request('GET', '/v1/inbox?status=all&limit=100');
      const items = res.items || [];
      if (!items.length) {
        qList.appendChild(el('p', { className: 'muted', text: t('common.noData') }));
        return;
      }
      const zh = state.lang === 'zh';
      const tbl = el('table');
      tbl.appendChild(el('thead', {}, el('tr', {}, [
        el('th', { text: 'ID' }),
        el('th', { text: zh ? '状态 / 作用域' : 'Status / Scope' }),
        el('th', { text: zh ? '来源' : 'Source' }),
        el('th', { text: t('common.content') }),
        el('th', { text: zh ? '操作' : 'Actions' }),
      ])));
      const tbody = el('tbody');
      for (const ev of items) {
        const isPending = ev.status === 'pending' || ev.status === 'claimed';
        const pillCls = ev.status === 'consolidated' ? 'pill pill-ok' : ev.status === 'skipped' ? 'pill' : 'pill pill-warn';
        const actCell = isPending
          ? el('div', { className: 'row' }, [
              el('button', {
                className: 'btn btn-sm btn-primary',
                text: t('inbox.promoteBtn'),
                onClick: () => openPromoteDialog(ev, loadInbox),
              }),
              el('button', {
                className: 'btn btn-sm btn-danger',
                text: t('inbox.discardBtn'),
                onClick: () => discardItem(ev, loadInbox),
              }),
            ])
          : el('span', { className: 'muted', text: '—' });

        tbody.appendChild(el('tr', {}, [
          el('td', { text: `#${ev.id}` }),
          el('td', {}, [el('span', { className: pillCls, text: ev.status }), el('div', { className: 'muted', text: ev.scope })]),
          el('td', { className: 'muted', text: `${ev.source_client}@${ev.machine}` }),
          el('td', { text: ev.content }),
          el('td', {}, actCell),
        ]));
      }
      tbl.appendChild(tbody);
      qList.appendChild(tbl);
    } catch (e) {
      qList.appendChild(el('p', { className: 'err', text: friendlyError(e) }));
    }
  };

  capCard.append(
    el('h3', {}, [t('inbox.captureTitle'), helpIcon('inbox')]),
    el('label', { className: 'field' }, [t('common.scope'), cScope]),
    el('label', { className: 'field' }, [t('common.content'), cText]),
    el('button', {
      className: 'btn btn-primary',
      text: t('inbox.captureBtn'),
      onClick: async () => {
        try {
          await state.api.request('POST', '/v1/inbox/capture', { content: cText.value, scope: cScope.value.trim() || 'personal' });
          cText.value = '';
          showToast(t('common.saved'));
          await refreshStatus();
          await loadInbox();
        } catch (e) { showToast(friendlyError(e)); }
      },
    }),
  );

  qCard.append(
    el('div', { className: 'row-between', style: 'margin-bottom:8px;' }, [
      el('h3', { text: t('inbox.title'), style: 'margin:0;' }),
      el('div', { className: 'row' }, [
        el('button', {
          className: 'btn btn-sm',
          text: t('inbox.pullBtn'),
          onClick: async () => {
            if (!pullBox.classList.contains('hidden')) {
              pullBox.classList.add('hidden');
              return;
            }
            try {
              const pack = await state.api.request('POST', '/v1/consolidate/pull', { scope: '*', claim: false });
              pullBox.textContent = JSON.stringify(pack, null, 2);
              pullBox.classList.remove('hidden');
            } catch (e) { showToast(friendlyError(e)); }
          },
        }),
        el('button', { className: 'btn btn-sm', text: t('common.refresh'), onClick: loadInbox }),
      ]),
    ]),
    pullBox,
    qList,
  );

  root.append(capCard, qCard);
  await loadInbox();
}
