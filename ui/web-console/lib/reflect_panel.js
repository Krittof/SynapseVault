/**
 * Inline 0-Token Reflection & Hygiene Card for the Inbox & Curation view.
 * No extra modal queue: runs deterministic duplicate/conflict/stale-transient preview,
 * applies selected actions as a single rollbackable `reflect_apply` batch, and offers 1-click Undo.
 */
import { el, friendlyError, showToast, state } from './api.js';

export function createReflectPanel({ refreshStatus, onChanged }) {
  const zh = state.lang === 'zh';
  const role = state.status?.token_role || '';
  const isAdmin = role === 'admin';
  const card = el('div', { className: 'card' });
  const body = el('div');
  const acc = el('div', { className: 'acc-wrap' }, [el('div', { className: 'acc-inner' }, [body])]);
  let lastPreview = null;
  let lastBatchId = null;

  const renderBody = () => {
    body.innerHTML = '';
    if (lastBatchId && isAdmin) {
      const undoBtn = el('button', {
        type: 'button',
        className: 'btn btn-sm btn-danger',
        text: zh ? '↩ 撤销本次反思' : '↩ Undo Batch',
        onClick: async () => {
          undoBtn.disabled = true;
          try {
            const r = await state.api.request('POST', `/v1/batches/${encodeURIComponent(lastBatchId)}/rollback`, {});
            showToast(zh ? `已回滚 ${r.reverted} 项变更` : `Reverted ${r.reverted} changes`);
            lastBatchId = null;
            lastPreview = null;
            if (refreshStatus) await refreshStatus({ suppressAutoReview: true });
            if (onChanged) await onChanged();
            renderBody();
          } catch (e) {
            showToast(friendlyError(e));
            undoBtn.disabled = false;
          }
        },
      });
      body.appendChild(
        el('div', { className: 'ok-banner row-between' }, [
          el('span', { text: zh ? `已应用反思批次 ${lastBatchId}（支持一键回滚）` : `Applied batch ${lastBatchId} (1-click rollback)` }),
          undoBtn,
        ]),
      );
    }
    if (!lastPreview) return;
    const dups = lastPreview.duplicate_clusters || [];
    const cfs = lastPreview.conflict_candidates || [];
    const stales = lastPreview.stale_transients || [];
    const total = dups.length + cfs.length + stales.length;

    body.appendChild(
      el('div', { className: 'row', style: 'margin:6px 0 10px;gap:6px;flex-wrap:wrap;' }, [
        el('span', { className: 'pill pill-info', text: `${zh ? '扫描记忆' : 'Scanned'}: ${lastPreview.scanned_memories}` }),
        el('span', { className: `pill ${dups.length ? 'pill-warn' : ''}`, text: `${zh ? '重复簇' : 'Duplicates'}: ${dups.length}` }),
        el('span', { className: `pill ${cfs.length ? 'pill-danger' : ''}`, text: `${zh ? '极性/数值冲突' : 'Conflicts'}: ${cfs.length}` }),
        el('span', { className: `pill ${stales.length ? 'pill-warn' : ''}`, text: `${zh ? '过期临时碎片' : 'Stale Transient'}: ${stales.length}` }),
      ]),
    );
    if (lastPreview.stale_transient_gate_ok === false) {
      const reasonTxt = lastPreview.stale_transient_gate_reason === 'recall_trace_disabled'
        ? (zh ? '已关闭召回审计，过期临时碎片清理已自动暂停以防误删。' : 'Recall tracing is disabled; stale transient pruning is safely paused.')
        : (zh ? '尚无召回审计记录，过期临时碎片清理已自动暂停以防误删。' : 'No recall trace history yet; stale transient pruning is safely paused.');
      body.appendChild(el('div', { className: 'muted', style: 'font-size:12px;margin-bottom:8px;', text: `ℹ ${reasonTxt}` }));
    }
    if (!total) {
      body.appendChild(el('div', { className: 'muted', text: zh ? '记忆库很干净，未发现需要合并的重复簇、未标注冲突或过期临时碎片。' : 'Vault is clean: no duplicates, conflicts, or stale transients found.' }));
      return;
    }

    for (const cl of dups.slice(0, 6)) {
      body.appendChild(
        el('div', { className: 'hint-box', style: 'margin-bottom:6px;font-size:12px;' }, [
          el('strong', { text: `${zh ? '重复簇' : 'Duplicate'} (${cl.scope} / #${cl.topic}) · ${zh ? '保留' : 'Keep'} #${cl.winner_id} → ${zh ? '停用' : 'Suppress'} ${cl.duplicate_ids.map((x) => '#' + x).join(', ')}` }),
          el('div', { className: 'muted', text: cl.winner_preview }),
        ]),
      );
    }
    if (dups.length > 6) body.appendChild(el('div', { className: 'muted', style: 'font-size:11px;margin-bottom:6px;', text: zh ? `… 另有 ${dups.length - 6} 组重复簇` : `… +${dups.length - 6} more duplicate clusters` }));

    for (const cf of cfs.slice(0, 6)) {
      body.appendChild(
        el('div', { className: 'hint-box', style: 'margin-bottom:6px;font-size:12px;border-color:rgba(248,113,113,0.45);' }, [
          el('strong', { text: `${zh ? '待建冲突边' : 'Conflict'} (#${cf.source_id} ↔ #${cf.target_id} · ${cf.reason})` }),
          el('div', { className: 'muted', text: `A: ${cf.source_preview}` }),
          el('div', { className: 'muted', text: `B: ${cf.target_preview}` }),
        ]),
      );
    }
    if (cfs.length > 6) body.appendChild(el('div', { className: 'muted', style: 'font-size:11px;margin-bottom:6px;', text: zh ? `… 另有 ${cfs.length - 6} 组冲突候选` : `… +${cfs.length - 6} more conflict pairs` }));

    for (const st of stales.slice(0, 6)) {
      body.appendChild(
        el('div', { className: 'hint-box', style: 'margin-bottom:6px;font-size:12px;border-color:rgba(251,191,36,0.45);' }, [
          el('strong', { text: `${zh ? '过期临时碎片' : 'Stale Transient'} #${st.id} (${st.scope}${st.topic ? ' / #' + st.topic : ''} · ${st.created_at})` }),
          el('div', { className: 'muted', text: st.content }),
        ]),
      );
    }
    if (stales.length > 6) body.appendChild(el('div', { className: 'muted', style: 'font-size:11px;margin-bottom:6px;', text: zh ? `… 另有 ${stales.length - 6} 条过期临时碎片` : `… +${stales.length - 6} more stale transients` }));

    if (!isAdmin) {
      body.appendChild(el('div', { className: 'muted', style: 'font-size:12px;margin-top:8px;', text: zh ? '当前为只读/整理者令牌，应用精简需管理员（admin）令牌。' : 'Admin token required to apply reflection hygiene actions.' }));
      return;
    }

    const applyBtn = el('button', {
      type: 'button',
      className: 'btn btn-sm btn-primary',
      text: zh ? `⚡ 应用以上精简（共 ${total} 项 · 可一键回滚）` : `⚡ Apply Hygiene (${total} items · Rollbackable)`,
      onClick: async () => {
        applyBtn.disabled = true;
        try {
          const res = await state.api.request('POST', '/v1/reflect/apply', {
            duplicate_merges: dups.map((x) => ({ winner_id: x.winner_id, duplicate_ids: x.duplicate_ids })),
            conflict_pairs: cfs.map((x) => ({ source_id: x.source_id, target_id: x.target_id })),
            stale_transient_ids: stales.map((x) => x.id),
          });
          lastBatchId = res.batch_id || null;
          lastPreview = null;
          showToast(
            zh
              ? `反思完成：合并去重 ${res.merged_count} 条、建冲突边 ${res.conflicts_linked} 组、停用过期碎片 ${res.stale_suppressed} 条`
              : `Reflected: merged ${res.merged_count}, linked ${res.conflicts_linked} conflicts, pruned ${res.stale_suppressed}`,
          );
          if (refreshStatus) await refreshStatus({ suppressAutoReview: true });
          if (onChanged) await onChanged();
          renderBody();
        } catch (e) {
          showToast(friendlyError(e));
          applyBtn.disabled = false;
        }
      },
    });
    body.appendChild(el('div', { className: 'row-end', style: 'margin-top:8px;' }, [applyBtn]));
  };

  const scanBtn = el('button', {
    type: 'button',
    className: 'btn btn-sm btn-accent-soft',
    text: zh ? '运行 0-Token 体检' : 'Run Hygiene Scan',
    onClick: async () => {
      scanBtn.disabled = true;
      try {
        lastPreview = await state.api.request('POST', '/v1/reflect/preview', { stale_days: 30 });
        acc.classList.add('open');
        renderBody();
      } catch (e) {
        showToast(friendlyError(e));
      } finally {
        scanBtn.disabled = false;
      }
    },
  });

  card.append(
    el('div', { className: 'row-between' }, [
      el('div', {}, [
        el('h3', { style: 'margin:0;', text: zh ? '🌙 反思体检与去重（0-Token 确定性）' : '🌙 Reflection Hygiene Scan (0-Token)' }),
        el('div', { className: 'muted', style: 'font-size:12px;', text: zh ? '极性+标识符双门控去重、冲突自动分流与过期 transient 清理，全程可一键回滚。' : 'Polarity & identifier-gated dedup, conflict routing, and stale transient cleanup with 1-click rollback.' }),
      ]),
      scanBtn,
    ]),
    acc,
  );
  return card;
}
