/**
 * View 3: Staging Inbox with human-friendly Promote-to-Memory & Discard controls,
 * plus collapsible Agent Work-Packet JSON preview.
 */
import { closeDialog, el, friendlyError, helpIcon, openDialog, showToast, state, t } from '../lib/api.js';
import { openEnvReviewModal } from '../lib/env_review_modal.js';
import { createReflectPanel } from '../lib/reflect_panel.js';

export async function renderInboxView(root, { refreshStatus }) {
  const zh = state.lang === 'zh';
  const reviewBanner = el('div');
  const capCard = el('div', { className: 'card' });
  const cText = el('textarea', { placeholder: t('inbox.capturePlaceholder') });
  const cScope = el('input', { type: 'text', value: 'personal' });

  const qCard = el('div', { className: 'card', 'data-tour': 'inbox-queue' });
  const qList = el('div');
  const statusSel = el('select', { style: 'width:auto;min-width:110px;' }, [
    el('option', { value: 'pending', text: zh ? '仅待整理 (pending)' : 'Pending only' }),
    el('option', { value: 'all', text: zh ? '全部记录 (all)' : 'All statuses' }),
  ]);
  const pullBox = el('pre', { className: 'code' });
  const pullAcc = el('div', { className: 'acc-wrap' }, [el('div', { className: 'acc-inner' }, [pullBox])]);
  let inboxSeq = 0;
  let reviewSeq = 0;
  let actionBusy = false;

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
          onClick: async (clickEv) => {
            if (actionBusy) return;
            const btn = clickEv.currentTarget;
            actionBusy = true;
            if (btn) btn.disabled = true;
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
            finally {
              actionBusy = false;
              if (btn) btn.disabled = false;
            }
          },
        }),
      ]),
    ]);
  };

  const discardItem = async (ev, onDone, btn) => {
    if (actionBusy) return;
    actionBusy = true;
    if (btn) btn.disabled = true;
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
    finally {
      actionBusy = false;
      if (btn) btn.disabled = false;
    }
  };

  const refreshReviewBanner = async () => {
    const mySeq = ++reviewSeq;
    if (state.status?.token_role !== 'admin') {
      reviewBanner.innerHTML = '';
      return;
    }
    try {
      const pr = await state.api.request('GET', '/v1/reviews/pending?limit=100');
      if (mySeq !== reviewSeq || !reviewBanner.isConnected) return;
      reviewBanner.innerHTML = '';
      const cnt = Number(pr.count || ((pr.items || []).length + (pr.conflicts || []).length) || 0);
      const cCnt = (pr.conflicts || []).length;
      if (cnt > 0) {
        reviewBanner.appendChild(
          el('div', { className: 'hint-box row-between', style: 'margin-bottom:14px;' }, [
            el('div', {}, [
              el('strong', {
                text: cCnt > 0
                  ? (zh ? `⚡ 有 ${cnt} 项待确认决策（含 ${cCnt} 组记忆冲突 + ${(pr.items || []).length} 条环境配置）` : `⚡ ${cnt} pending decisions (${cCnt} conflicts + ${(pr.items || []).length} env items)`)
                  : (zh ? `🖥 有 ${cnt} 条本机配置 / 升格候选待你逐条确认` : `🖥 ${cnt} machine-env / promotion candidates awaiting your review`),
              }),
              el('div', { className: 'muted', text: zh ? '支持逐条决定（含系统默认推荐），也支持一键按默认处理或一键全部允许（可回滚）。' : 'Review one by one with smart defaults, or apply in one click.' }),
            ]),
            el('button', {
              type: 'button',
              className: 'btn btn-primary btn-sm',
              text: zh ? '立即打开逐条审核弹窗' : 'Open Review Modal',
              onClick: () => openEnvReviewModal({ refreshStatus, onChanged: loadInbox }),
            }),
          ]),
        );
      }
    } catch { /* non-blocking */ }
  };

  const loadInbox = async () => {
    const mySeq = ++inboxSeq;
    await refreshReviewBanner();
    try {
      const st = encodeURIComponent(statusSel.value || 'pending');
      const res = await state.api.request('GET', `/v1/inbox?status=${st}&limit=100`);
      if (mySeq !== inboxSeq || !qList.isConnected) return;
      qList.innerHTML = '';
      const items = res.items || [];
      if (!items.length) {
        qList.appendChild(el('p', { className: 'muted', text: t('common.noData') }));
        return;
      }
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
        const isStagedReview = Boolean(ev.metadata && ev.metadata.requires_human_confirm);
        const pillCls = ev.status === 'consolidated' ? 'pill pill-ok' : ev.status === 'skipped' ? 'pill' : 'pill pill-warn';
        const actCell = isPending
          ? (isStagedReview
            ? (ev.status === 'pending'
              ? el('button', {
                  className: 'btn btn-sm btn-accent-soft',
                  text: zh ? '🖥 审核决定' : '🖥 Review',
                  onClick: () => openEnvReviewModal({ refreshStatus, onChanged: loadInbox, focusEventId: ev.id }),
                })
              : el('span', { className: 'muted', text: zh ? '处理中' : 'claimed' }))
            : el('div', { className: 'row' }, [
                el('button', {
                  className: 'btn btn-sm btn-primary',
                  text: t('inbox.promoteBtn'),
                  onClick: () => openPromoteDialog(ev, loadInbox),
                }),
                el('button', {
                  className: 'btn btn-sm btn-danger',
                  text: t('inbox.discardBtn'),
                  onClick: (clickEv) => discardItem(ev, loadInbox, clickEv.currentTarget),
                }),
              ]))
          : el('span', { className: 'muted', text: '—' });

        tbody.appendChild(el('tr', {}, [
          el('td', { text: `#${ev.id}` }),
          el('td', {}, [
            el('span', { className: pillCls, text: isStagedReview && isPending ? (zh ? '待确认' : 'review') : ev.status }),
            el('div', { className: 'muted', text: ev.scope }),
          ]),
          el('td', { className: 'muted', text: `${ev.source_client}@${ev.machine}` }),
          el('td', { text: ev.content }),
          el('td', {}, actCell),
        ]));
      }
      tbl.appendChild(tbody);
      qList.appendChild(el('div', { className: 'table-wrap' }, tbl));
    } catch (e) {
      if (mySeq !== inboxSeq || !qList.isConnected) return;
      qList.innerHTML = '';
      qList.appendChild(el('p', { className: 'err', text: friendlyError(e) }));
    }
  };
  statusSel.addEventListener('change', loadInbox);

  capCard.append(
    el('h3', {}, [t('inbox.captureTitle'), helpIcon('inbox')]),
    el('label', { className: 'field' }, [t('common.scope'), cScope]),
    el('label', { className: 'field' }, [t('common.content'), cText]),
    el('button', {
      className: 'btn btn-primary',
      text: t('inbox.captureBtn'),
      onClick: async (clickEv) => {
        if (actionBusy) return;
        const btn = clickEv.currentTarget;
        actionBusy = true;
        if (btn) btn.disabled = true;
        try {
          await state.api.request('POST', '/v1/inbox/capture', { content: cText.value, scope: cScope.value.trim() || 'personal' });
          cText.value = '';
          showToast(t('common.saved'));
          await refreshStatus();
          await loadInbox();
        } catch (e) { showToast(friendlyError(e)); }
        finally {
          actionBusy = false;
          if (btn) btn.disabled = false;
        }
      },
    }),
  );

  qCard.append(
    el('div', { className: 'row-between', style: 'margin-bottom:8px;' }, [
      el('h3', { text: t('inbox.title'), style: 'margin:0;' }),
      el('div', { className: 'row' }, [
        statusSel,
        el('button', {
          className: 'btn btn-sm',
          text: t('inbox.pullBtn'),
          onClick: async () => {
            if (pullAcc.classList.contains('open')) {
              pullAcc.classList.remove('open');
              return;
            }
            try {
              const pack = await state.api.request('POST', '/v1/consolidate/pull', { scope: '*', claim: false });
              pullBox.textContent = JSON.stringify(pack, null, 2);
              pullAcc.classList.add('open');
            } catch (e) { showToast(friendlyError(e)); }
          },
        }),
        el('button', { className: 'btn btn-sm', text: t('common.refresh'), onClick: loadInbox }),
      ]),
    ]),
    pullAcc,
    qList,
  );

  const canReflect = ['admin', 'curator'].includes(state.status?.token_role || '');
  if (canReflect) {
    root.append(reviewBanner, createReflectPanel({ refreshStatus, onChanged: loadInbox }), capCard, qCard);
  } else {
    root.append(reviewBanner, capCard, qCard);
  }
  await loadInbox();
}
