/**
 * Two-Phase Bulk Remediation (dry_run -> confirm_token) & Batch History Rollback modals
 * for the Official Memories view.
 */
import { closeDialog, el, friendlyError, openDialog, showToast, state, t } from './api.js';

export function openBatchModal({ zh, selectedIds, activeScope, kindFilter, authFilter, pinnedOnly, incSup, authLabel, kinds, authorities, buildSelect, refreshStatus, onDone }) {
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
      : (zh ? '未勾选单条：将按当前筛选栏（模块/类型/权威度）+ 下方关键词筛选' : 'No rows checked: will use current filters + keyword below'),
  });
  const kwIn = el('input', { type: 'text', placeholder: zh ? '正文包含关键词（可选）' : 'Content contains (optional)' });
  const pTargetSc = el('input', { type: 'text', placeholder: 'personal / project:slug' });
  const pFind = el('input', { type: 'text', placeholder: zh ? '查找文本 (replace)' : 'Find text (replace)' });
  const pRepl = el('input', { type: 'text', placeholder: zh ? '替换为 (replace)' : 'Replace with' });
  const pRegex = el('input', { type: 'checkbox' });
  const pWin = el('input', { type: 'number', min: '1', placeholder: zh ? '新真理记忆 ID (supersede)' : 'Winner ID (supersede)' });
  const pKind = buildSelect(kinds, '', null, zh ? '不修改类型' : 'Keep kind');
  const pTopic = el('input', { type: 'text', placeholder: zh ? '新主题 (reclassify 可选)' : 'New topic (reclassify)' });
  const pAuth = buildSelect(authorities, '', (a) => authLabel(a, zh), zh ? '不修改权威度' : 'Keep authority');
  const previewBox = el('div');

  const buildReq = () => {
    const wantIncSup = actSel.value === 'restore' ? true : incSup.checked;
    const filt = selectedIds.size
      ? { ids: [...selectedIds], include_suppressed: wantIncSup }
      : {
        scope: activeScope(),
        kind: kindFilter.value || undefined,
        source_authority: authFilter.value || undefined,
        pinned: pinnedOnly && pinnedOnly.checked ? true : undefined,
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
      previewBox.appendChild(el('pre', { className: 'code', style: 'max-height:180px;overflow:auto;', text: JSON.stringify(r.preview, null, 2) }));
      if (r.matched_count > 0) {
        let execBusy = false;
        previewBox.appendChild(el('button', {
          type: 'button',
          className: req.action === 'forget' ? 'btn btn-danger' : 'btn btn-primary',
          text: zh ? `确认执行（影响 ${r.matched_count} 条，可按批次号回滚）` : `Confirm Execute (${r.matched_count} items)`,
          onClick: async (clickEv) => {
            if (execBusy) return;
            const btn = clickEv.currentTarget;
            execBusy = true;
            if (btn) btn.disabled = true;
            try {
              const ex = await state.api.request('POST', '/v1/memories/batch', { ...req, dry_run: false, confirm_token: r.confirm_token });
              closeDialog();
              selectedIds.clear();
              const errNote = (ex.errors || []).length ? (zh ? `，跳过冲突 ${ex.errors.length} 条` : `, ${ex.errors.length} skipped`) : '';
              showToast(zh ? `批量完成：影响 ${ex.affected} 条${errNote}（批次 ${ex.batch_id}）` : `Batch done: ${ex.affected} affected${errNote} (${ex.batch_id})`);
              await refreshStatus();
              await onDone();
            } catch (e) {
              showToast(friendlyError(e));
              execBusy = false;
              if (btn) btn.disabled = false;
            }
          },
        }));
      }
    } catch (e) { previewBox.appendChild(el('p', { className: 'err', text: friendlyError(e) })); }
  };

  const fScope = el('label', { className: 'field' }, [zh ? '目标作用域 (move_scope)' : 'Target Scope', pTargetSc]);
  const fKind = el('label', { className: 'field' }, [zh ? '新类型 (reclassify)' : 'New Kind', pKind]);
  const fAuth = el('label', { className: 'field' }, [zh ? '新权威度 (reclassify)' : 'New Authority', pAuth]);
  const fFind = el('label', { className: 'field' }, [zh ? '查找文本 (replace)' : 'Find Text', pFind]);
  const fRepl = el('label', { className: 'field' }, [zh ? '替换为 (replace)' : 'Replace With', pRepl]);
  const fTopic = el('label', { className: 'field' }, [zh ? '新主题 (reclassify)' : 'New Topic', pTopic]);
  const fWin = el('label', { className: 'field' }, [zh ? '胜出 ID (supersede)' : 'Winner ID', pWin]);
  const fRegex = el('label', { className: 'row muted', style: 'margin:4px 0;' }, [pRegex, zh ? '使用正则替换 (regex)' : 'Use Regex (replace)']);

  const syncActionFields = () => {
    const a = actSel.value;
    fScope.classList.toggle('hidden', a !== 'move_scope');
    fKind.classList.toggle('hidden', a !== 'reclassify');
    fAuth.classList.toggle('hidden', a !== 'reclassify');
    fTopic.classList.toggle('hidden', a !== 'reclassify');
    fFind.classList.toggle('hidden', a !== 'replace');
    fRepl.classList.toggle('hidden', a !== 'replace');
    fRegex.classList.toggle('hidden', a !== 'replace');
    fWin.classList.toggle('hidden', a !== 'supersede');
  };
  actSel.addEventListener('change', syncActionFields);
  syncActionFields();

  openDialog(zh ? '🛠 大规模批量纠错（两阶段预览确认）' : '🛠 Bulk Remediation (Two-Phase Dry-Run)', [
    idsNote,
    el('div', { className: 'grid-2' }, [
      el('label', { className: 'field' }, [zh ? '批量操作' : 'Action', actSel]),
      el('label', { className: 'field' }, [zh ? '关键词过滤' : 'Keyword Filter', kwIn]),
      fScope, fKind, fAuth, fFind, fRepl, fTopic, fWin,
    ]),
    fRegex,
    el('div', { className: 'row', style: 'margin:8px 0;' }, [
      el('button', { type: 'button', className: 'btn btn-primary', text: zh ? '第 1 步：Dry-Run 预览影响' : 'Step 1: Dry-Run Preview', onClick: runPreview }),
      el('button', { type: 'button', className: 'btn', text: t('common.cancel'), onClick: closeDialog }),
    ]),
    previewBox,
  ]);
}

export async function openBatchesModal({ zh, refreshStatus, onDone }) {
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
}
