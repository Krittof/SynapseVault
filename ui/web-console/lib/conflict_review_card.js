/**
 * Conflict Resolution Step Card for the unified Human Review Modal.
 * Renders Side A vs Side B conflicting memories with a highlighted Default Recommended
 * winner (`human_verified > code_observed > doc_extracted > agent_inferred` > pinned > newer),
 * per-item decision buttons, and 1-click "Resolve All Conflicts with Defaults".
 */
import { closeDialog, el } from './api.js';

function authBadgeText(auth, zh) {
  const map = zh
    ? { human_verified: '✓ 人工确认', code_observed: '</> 代码实测', doc_extracted: '📄 文档摘录', agent_inferred: '🤖 Agent 推断' }
    : { human_verified: '✓ Human', code_observed: '</> Code', doc_extracted: '📄 Doc', agent_inferred: '🤖 Inferred' };
  return map[auth] || map.agent_inferred;
}

function reasonLabel(reason, zh) {
  const r = String(reason || '');
  if (r.startsWith('higher_authority')) return zh ? '来源权威度更高' : 'Higher source authority';
  if (r === 'pinned_guardrail') return zh ? '已设为每轮必注红线' : 'Pinned guardrail priority';
  return zh ? '更新时间更新' : 'More recently updated';
}

function renderSideCard(mem, { isRec, sideTag, zh }) {
  const auth = mem.source_authority || 'agent_inferred';
  const badges = [
    el('span', { className: `pill ${auth === 'human_verified' ? 'pill-ok' : ''}`, text: authBadgeText(auth, zh) }),
  ];
  if (mem.pinned) badges.push(el('span', { className: 'pill pill-ok', text: zh ? '📌 红线' : '📌 Pinned' }));
  if (isRec) badges.push(el('span', { className: 'pill pill-rec', text: zh ? '★ 推荐默认' : '★ Default Pick' }));

  return el('div', { className: `conflict-side${isRec ? ' conflict-side-rec' : ''}` }, [
    el('div', { className: 'row-between', style: 'margin-bottom:6px;' }, [
      el('strong', { text: `${sideTag} · #${mem.id}` }),
      el('span', { className: 'muted', style: 'font-size:11px;', text: mem.scope || 'personal' }),
    ]),
    el('div', { className: 'row', style: 'margin-bottom:8px;gap:5px;' }, badges),
    el('div', { className: 'conflict-body', text: mem.content || '' }),
    el('div', {
      className: 'muted',
      style: 'margin-top:8px;font-size:11px;',
      text: `${mem.topic ? '#' + mem.topic + ' · ' : ''}${zh ? '更新于' : 'Updated'}: ${mem.updated_at || '-'}`,
    }),
  ]);
}

export function buildConflictReviewNodes({
  conflict,
  cursor,
  totalCount,
  conflictCount,
  zh,
  onDecide,
  onResolveAllDefaults,
  onRejectAllConflicts,
  onPrev,
  onSkip,
}) {
  const src = conflict.source || {};
  const dst = conflict.target || {};
  const recWinId = Number(conflict.recommended_winner_id);
  const recLoseId = Number(conflict.recommended_loser_id);
  const pct = Math.round(((cursor + 1) / Math.max(1, totalCount)) * 100);

  const progressBar = el('div', { className: 'review-progress' }, [
    el('div', { className: 'row-between', style: 'margin-bottom:5px;' }, [
      el('strong', { text: zh ? `高影响决策 · 第 ${cursor + 1} / ${totalCount} 条` : `Decision ${cursor + 1} of ${totalCount}` }),
      el('span', {
        className: 'pill pill-danger',
        text: zh ? `⚡ 记忆冲突待裁决（共 ${conflictCount} 组）` : `⚡ Conflicts (${conflictCount})`,
      }),
    ]),
    el('div', { className: 'progress-track' }, [el('div', { className: 'progress-fill', style: `width:${pct}%;` })]),
  ]);

  const hintBanner = el('div', { className: 'hint-box', style: 'margin-bottom:10px;' }, [
    el('div', { className: 'row-between' }, [
      el('strong', {
        text: zh
          ? `系统默认建议：采纳 #${recWinId} 取代 #${recLoseId}`
          : `Default Recommendation: Adopt #${recWinId} over #${recLoseId}`,
      }),
      el('span', { className: 'pill pill-rec', text: `★ ${reasonLabel(conflict.recommendation_reason, zh)}` }),
    ]),
    el('div', {
      className: 'muted',
      style: 'margin-top:4px;font-size:12px;',
      text: zh
        ? '两条活跃记忆互相矛盾，可能严重影响 AI 决策。采纳胜出方后会自动建立 supersedes 取代关系并将胜出方标为「人工确认」；旧记忆保留在历史版本中不丢失。'
        : 'Two active memories contradict each other and can mislead AI decisions. Adopting a winner links supersedes and marks it human_verified without losing history.',
    }),
  ]);

  const compareGrid = el('div', { className: 'grid-2', style: 'margin-bottom:10px;' }, [
    renderSideCard(src, { isRec: Number(src.id) === recWinId, sideTag: zh ? '方案 A' : 'Side A', zh }),
    renderSideCard(dst, { isRec: Number(dst.id) === recWinId, sideTag: zh ? '方案 B' : 'Side B', zh }),
  ]);

  const actionsRow = el('div', { className: 'row', style: 'margin-top:8px;gap:8px;' }, [
    el('button', {
      type: 'button',
      className: 'btn btn-primary',
      text: zh ? `✓ 采纳推荐默认（#${recWinId} 取代 #${recLoseId}）` : `✓ Adopt Default (#${recWinId} wins)`,
      onClick: () => onDecide('adopt_default', recWinId),
    }),
    el('button', {
      type: 'button',
      className: 'btn',
      text: zh ? `改采纳另一方（#${recLoseId} 取代 #${recWinId}）` : `Adopt Other (#${recLoseId} wins)`,
      onClick: () => onDecide('adopt_winner', recLoseId),
    }),
    el('button', {
      type: 'button',
      className: 'btn btn-accent-soft',
      text: zh ? '🤝 保留双方共存（解除冲突）' : '🤝 Keep Both (Clear Conflict)',
      onClick: () => onDecide('keep_both', null),
    }),
    el('button', {
      type: 'button',
      className: 'btn btn-danger',
      title: zh ? '软抑制双方记忆并解除冲突，后续不再召回（可在记忆库随时恢复）' : 'Soft-suppress both memories and clear conflict (reversible in Memories)',
      text: zh ? '🗑 两方都不要（同时停用）' : '🗑 Reject Both (Suppress Both)',
      onClick: () => onDecide('reject_both', null),
    }),
    totalCount > 1
      ? el('button', {
          type: 'button',
          className: 'btn btn-ghost',
          text: zh ? '⏮ 上一条' : '⏮ Prev',
          onClick: onPrev,
        })
      : null,
    totalCount > 1
      ? el('button', {
          type: 'button',
          className: 'btn btn-ghost',
          text: zh ? '⏭ 跳过看下一条' : '⏭ Skip Next',
          onClick: onSkip,
        })
      : null,
  ]);

  const confirmAcc = el('div', { className: 'acc-wrap' }, [
    el('div', { className: 'acc-inner' }, [
      el('div', { className: 'review-confirm-strip' }, [
        el('div', {
          text: zh
            ? `确认按系统推荐默认方案一次性裁决全部 ${conflictCount} 组冲突？每组均由权威度/红线/最新胜出方取代旧方，不删除原始数据。`
            : `Resolve all ${conflictCount} conflicts using each pair's default recommendation? Original rows remain preserved in history.`,
        }),
        el('div', { className: 'row', style: 'margin-top:8px;' }, [
          el('button', {
            type: 'button',
            className: 'btn btn-sm btn-primary',
            text: zh ? `确认一键按默认处理 (${conflictCount} 组)` : `Confirm Resolve Defaults (${conflictCount})`,
            onClick: onResolveAllDefaults,
          }),
          el('button', {
            type: 'button',
            className: 'btn btn-sm',
            text: zh ? '取消' : 'Cancel',
            onClick: () => confirmAcc.classList.remove('open'),
          }),
        ]),
      ]),
    ]),
  ]);

  const rejectConfirmAcc = el('div', { className: 'acc-wrap' }, [
    el('div', { className: 'acc-inner' }, [
      el('div', { className: 'review-confirm-strip' }, [
        el('div', {
          text: zh
            ? `确认一键拒绝全部 ${conflictCount} 组冲突？所有冲突涉及的双方记忆均会被软抑制（不再召回注入，但保留在记忆库中随时可恢复）。`
            : `Reject all ${conflictCount} conflicts? Both sides of every conflict will be soft-suppressed (reversible anytime in Memories).`,
        }),
        el('div', { className: 'row', style: 'margin-top:8px;' }, [
          el('button', {
            type: 'button',
            className: 'btn btn-sm btn-danger',
            text: zh ? `确认一键全拒绝 (${conflictCount} 组)` : `Confirm Reject All (${conflictCount})`,
            onClick: onRejectAllConflicts,
          }),
          el('button', {
            type: 'button',
            className: 'btn btn-sm',
            text: zh ? '取消' : 'Cancel',
            onClick: () => rejectConfirmAcc.classList.remove('open'),
          }),
        ]),
      ]),
    ]),
  ]);

  const footerBar = el('div', { className: 'row-between', style: 'margin-top:14px;padding-top:12px;border-top:1px solid var(--border);gap:8px;' }, [
    el('div', { className: 'row', style: 'gap:8px;' }, [
      el('button', {
        type: 'button',
        className: 'btn btn-sm btn-accent-soft',
        text: zh ? `⚡ 一键按推荐默认处理全部冲突（共 ${conflictCount} 组）` : `⚡ Resolve All by Default (${conflictCount})`,
        onClick: () => {
          rejectConfirmAcc.classList.remove('open');
          confirmAcc.classList.toggle('open');
        },
      }),
      el('button', {
        type: 'button',
        className: 'btn btn-sm btn-danger',
        text: zh ? `🗑 一键全拒绝（共 ${conflictCount} 组）` : `🗑 Reject All (${conflictCount})`,
        onClick: () => {
          confirmAcc.classList.remove('open');
          rejectConfirmAcc.classList.toggle('open');
        },
      }),
    ]),
    el('button', {
      type: 'button',
      className: 'btn btn-sm',
      text: zh ? '稍后再看' : 'Review Later',
      onClick: () => closeDialog(),
    }),
  ]);

  return [progressBar, hintBanner, compareGrid, actionsRow, footerBar, confirmAcc, rejectConfirmAcc];
}
