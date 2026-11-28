/**
 * View 3: Staging Inbox & Consolidation Work-Packet Queue.
 */
import { el, helpIcon, showToast, state, t } from '../lib/api.js';

export async function renderInboxView(root, { refreshStatus }) {
  const capCard = el('div', { className: 'card' });
  const cText = el('textarea', { placeholder: 'Drop raw notes or session summary...' });
  const cScope = el('input', { type: 'text', value: 'personal' });

  const qCard = el('div', { className: 'card' });
  const qList = el('div');
  const pullBox = el('pre', { className: 'code hidden' });

  const loadInbox = async () => {
    qList.innerHTML = '';
    try {
      const res = await state.api.request('GET', '/v1/inbox?status=all&limit=100');
      const items = res.items || [];
      if (!items.length) {
        qList.appendChild(el('p', { className: 'muted', text: t('common.noData') }));
        return;
      }
      const tbl = el('table');
      tbl.appendChild(el('thead', {}, el('tr', {}, [
        el('th', { text: 'ID' }), el('th', { text: 'Status / Scope' }),
        el('th', { text: 'Source' }), el('th', { text: t('common.content') }),
      ])));
      const tbody = el('tbody');
      for (const ev of items) {
        tbody.appendChild(el('tr', {}, [
          el('td', { text: `#${ev.id}` }),
          el('td', { text: `${ev.status} · ${ev.scope}` }),
          el('td', { className: 'muted', text: `${ev.source_client}@${ev.machine}` }),
          el('td', { text: ev.content }),
        ]));
      }
      tbl.appendChild(tbody);
      qList.appendChild(tbl);
    } catch (e) {
      qList.appendChild(el('p', { className: 'err', text: e.message }));
    }
  };

  capCard.append(
    el('h3', {}, [t('inbox.captureTitle'), helpIcon('inbox')]),
    el('label', { className: 'field' }, [t('common.scope'), cScope]),
    el('label', { className: 'field' }, [t('common.content'), cText]),
    el('button', {
      className: 'btn btn-primary',
      text: 'Capture (<5ms)',
      onClick: async () => {
        try {
          await state.api.request('POST', '/v1/inbox/capture', { content: cText.value, scope: cScope.value || 'personal' });
          cText.value = '';
          showToast('Captured to Staging Inbox');
          await refreshStatus();
          await loadInbox();
        } catch (e) { showToast(e.message); }
      },
    }),
  );

  qCard.append(
    el('div', { className: 'row-between' }, [
      el('h3', { text: t('inbox.title') }),
      el('div', { className: 'row' }, [
        el('button', {
          className: 'btn btn-sm',
          text: t('inbox.pullBtn'),
          onClick: async () => {
            try {
              const pack = await state.api.request('POST', '/v1/consolidate/pull', { scope: '*', claim: false });
              pullBox.textContent = JSON.stringify(pack, null, 2);
              pullBox.classList.remove('hidden');
            } catch (e) { showToast(e.message); }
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
