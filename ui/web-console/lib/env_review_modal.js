/**
 * Unified One-by-One Human Review Modal for High-Impact Decisions:
 *   1) Unresolved Memory Conflicts (`contradicts`) with deterministic Default Pick
 *      + 1-click "Resolve All Conflicts by Default".
 *   2) Machine-Env Configs (`env:<machine>`) & Staged Promotions with per-item
 *      decisions AND 1-click Approve All (bound to expected_ids, atomic rollback).
 */
import { closeDialog, el, friendlyError, openDialog, showToast, state } from './api.js';
import { buildConflictReviewNodes } from './conflict_review_card.js';

const DISMISSED_KEY = 'llmmem.reviewDismissedSig';
let autoPromptInFlight = false;

function canonicalEnvScope(machine) {
  const slug = String(machine || 'local')
    .trim().toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 96);
  return `env:${slug || 'local'}`;
}

function queueSignature(queue) {
  return queue.map((q) => (q.entryType === 'conflict' ? `c:${q.relation_id}` : `e:${q.id}`)).join(',');
}

function buildQueue(items, conflicts) {
  const q = [];
  for (const c of (conflicts || [])) q.push({ ...c, entryType: 'conflict' });
  for (const it of (items || [])) q.push({ ...it, entryType: 'review' });
  return q;
}

function signalBadge(sig, zh) {
  const code = (sig && sig.code) || 'machine_env_scope';
  const match = (sig && sig.match) || '';
  const labels = zh
    ? { local_abs_path: '📁 本机路径', private_ip: '🌐 私网 IP', internal_host: '🏢 内网域名', loopback_port: '🔌 本机端口', machine_env_scope: '🖥 机器环境' }
    : { local_abs_path: '📁 Local Path', private_ip: '🌐 Private IP', internal_host: '🏢 Internal Host', loopback_port: '🔌 Local Port', machine_env_scope: '🖥 Machine Env' };
  const prefix = labels[code] || `🖥 ${code}`;
  return el('span', { className: 'pill pill-warn', title: match || prefix, text: match ? `${prefix}: ${match}` : prefix });
}

export async function openEnvReviewModal({
  refreshStatus,
  onChanged,
  reviewKind = null,
  initialItems = null,
  initialConflicts = null,
  isAuto = false,
  focusEventId = null,
} = {}) {
  const zh = state.lang === 'zh';
  let queue = (Array.isArray(initialItems) || Array.isArray(initialConflicts))
    ? buildQueue(initialItems || [], initialConflicts || [])
    : [];
  let cursor = 0;
  let busy = false;
  let closed = false;
  const drafts = new Map();

  const syncDismissed = () => {
    if (queue.length) sessionStorage.setItem(DISMISSED_KEY, queueSignature(queue));
    else sessionStorage.removeItem(DISMISSED_KEY);
  };

  const fetchQueue = async () => {
    const qs = reviewKind ? `?review_kind=${encodeURIComponent(reviewKind)}&limit=100` : '?limit=100';
    const res = await state.api.request('GET', `/v1/reviews/pending${qs}`);
    queue = buildQueue(res.items || [], reviewKind ? [] : (res.conflicts || []));
    if (cursor >= queue.length) cursor = Math.max(0, queue.length - 1);
  };

  if (!Array.isArray(initialItems) && !Array.isArray(initialConflicts)) {
    try {
      await fetchQueue();
    } catch (e) {
      showToast(friendlyError(e));
      return;
    }
  }

  if (focusEventId != null) {
    const idx = queue.findIndex((x) => x.entryType === 'review' && x.id === Number(focusEventId));
    if (idx >= 0) cursor = idx;
  }

  if (isAuto) {
    const dialogVisible = !document.getElementById('dialogModal')?.classList.contains('hidden');
    const authVisible = !document.getElementById('authModal')?.classList.contains('hidden');
    if (dialogVisible || authVisible || !queue.length) return;
  }

  const recordDismissed = () => {
    closed = true;
    syncDismissed();
  };

  const renderStep = () => {
    if (closed) return;
    if (!queue.length) {
      sessionStorage.removeItem(DISMISSED_KEY);
      openDialog(
        zh ? '⚡ 高影响记忆决策 & 本机配置审核' : '⚡ Memory Decisions & Env Review',
        [
          el('div', { className: 'ok-banner', text: zh ? '所有待裁决的记忆冲突与本机配置均已处理完毕。' : 'All pending conflicts and machine-env reviews have been resolved.' }),
          el('div', { className: 'row-end' }, [
            el('button', { type: 'button', className: 'btn btn-primary', text: zh ? '完成关闭' : 'Done', onClick: () => closeDialog({ silent: true }) }),
          ]),
        ],
      );
      return;
    }

    const entry = queue[cursor];
    if (entry.entryType === 'conflict') {
      const conflictItems = queue.filter((x) => x.entryType === 'conflict');
      const runConflictDecision = async (decision, winnerId) => {
        if (busy) return;
        busy = true;
        const targetRelId = entry.relation_id;
        try {
          const payload = { decision };
          if (winnerId != null) payload.winner_id = winnerId;
          const r = await state.api.request('POST', `/v1/reviews/conflicts/${targetRelId}/decide`, payload);
          showToast(
            decision === 'keep_both'
              ? (zh ? '已解除冲突，保留双方共存' : 'Conflict cleared; both kept')
              : decision === 'reject_both'
                ? (zh ? '已两方都不要，两条记忆均已软抑制（可在记忆库随时恢复）' : 'Rejected both; both memories soft-suppressed')
                : (zh ? `已裁决：#${r.winner_id} 取代 #${r.loser_id}` : `Resolved: #${r.winner_id} supersedes #${r.loser_id}`),
          );
          const rmIdx = queue.findIndex((x) => x.entryType === 'conflict' && x.relation_id === targetRelId);
          if (rmIdx >= 0) queue.splice(rmIdx, 1);
          if (cursor >= queue.length) cursor = Math.max(0, queue.length - 1);
          if (closed) syncDismissed();
          if (refreshStatus) await refreshStatus({ suppressAutoReview: true });
          if (onChanged) await onChanged();
          renderStep();
        } catch (e) {
          showToast(friendlyError(e));
          if (e && (e.status === 404 || e.status === 409)) {
            await fetchQueue().catch(() => {});
            if (closed) syncDismissed();
            if (refreshStatus) await refreshStatus({ suppressAutoReview: true });
            if (onChanged) await onChanged();
            renderStep();
          }
        } finally {
          busy = false;
        }
      };

      const runResolveAllConflicts = async () => {
        if (busy || !conflictItems.length) return;
        busy = true;
        try {
          const r = await state.api.request('POST', '/v1/reviews/conflicts/resolve-defaults', {
            expected_relation_ids: conflictItems.map((x) => x.relation_id),
          });
          const errCnt = (r.errors || []).length;
          const errSuffix = errCnt ? (zh ? `，${errCnt} 组失败` : `, ${errCnt} failed`) : '';
          showToast(zh ? `已按默认推荐处理 ${r.resolved} 组冲突${errSuffix}` : `Resolved ${r.resolved} conflicts${errSuffix}`);
          await fetchQueue();
          if (closed) syncDismissed();
          if (refreshStatus) await refreshStatus({ suppressAutoReview: true });
          if (onChanged) await onChanged();
          renderStep();
        } catch (e) {
          showToast(friendlyError(e));
        } finally {
          busy = false;
        }
      };

      const runRejectAllConflicts = async () => {
        if (busy || !conflictItems.length) return;
        busy = true;
        try {
          const r = await state.api.request('POST', '/v1/reviews/conflicts/reject-all', {
            expected_relation_ids: conflictItems.map((x) => x.relation_id),
          });
          const errCnt = (r.errors || []).length;
          const errSuffix = errCnt ? (zh ? `，${errCnt} 组失败` : `, ${errCnt} failed`) : '';
          showToast(
            zh
              ? `已一键拒绝 ${r.rejected} 组冲突（共停用 ${r.suppressed_count ?? 0} 条记忆，可随时恢复）${errSuffix}`
              : `Rejected ${r.rejected} conflicts (${r.suppressed_count ?? 0} memories suppressed)${errSuffix}`,
          );
          await fetchQueue();
          if (closed) syncDismissed();
          if (refreshStatus) await refreshStatus({ suppressAutoReview: true });
          if (onChanged) await onChanged();
          renderStep();
        } catch (e) {
          showToast(friendlyError(e));
        } finally {
          busy = false;
        }
      };

      openDialog(
        zh ? '⚡ 记忆冲突仲裁 · 逐条确认（含默认推荐）' : '⚡ Conflict Resolution · Default Recommended',
        buildConflictReviewNodes({
          conflict: entry,
          cursor,
          totalCount: queue.length,
          conflictCount: conflictItems.length,
          zh,
          onDecide: runConflictDecision,
          onResolveAllDefaults: runResolveAllConflicts,
          onRejectAllConflicts: runRejectAllConflicts,
          onPrev: () => { if (busy) return; cursor = (cursor - 1 + queue.length) % queue.length; renderStep(); },
          onSkip: () => { if (busy) return; cursor = (cursor + 1) % queue.length; renderStep(); },
        }),
        { onClose: recordDismissed },
      );
      return;
    }

    const item = entry;
    const isEnv = item.review_kind === 'machine_env_candidate';
    const envTarget = item.suggested_scope && item.suggested_scope.startsWith('env:')
      ? canonicalEnvScope(item.suggested_scope.slice(4))
      : canonicalEnvScope(item.machine);
    const reviewItems = queue.filter((x) => x.entryType === 'review');
    const envItems = reviewItems.filter((x) => x.review_kind === 'machine_env_candidate');
    const sameKindItems = reviewItems.filter((x) => x.review_kind === item.review_kind);
    const distinctEnvTargets = [...new Set(sameKindItems.map((x) => (
      x.suggested_scope && x.suggested_scope.startsWith('env:')
        ? canonicalEnvScope(x.suggested_scope.slice(4))
        : canonicalEnvScope(x.machine)
    )))];
    const pct = Math.round(((cursor + 1) / queue.length) * 100);

    const draft = drafts.get(item.id) || {};
    const contentIn = el('textarea', { style: 'min-height:92px;' });
    contentIn.value = draft.content != null ? draft.content : (item.content || '');
    const topicIn = el('input', { type: 'text', value: draft.topic != null ? draft.topic : (item.topic || ''), placeholder: zh ? '专题标签（如 network / toolchain）' : 'Topic slug (e.g. network)' });
    const kindSel = el('select', {}, ['episode', 'user_profile', 'transient'].map((k) => {
      const o = el('option', { value: k, text: k });
      if (k === (draft.kind || item.kind || 'episode')) o.selected = true;
      return o;
    }));
    const saveDraft = () => drafts.set(item.id, { content: contentIn.value, topic: topicIn.value, kind: kindSel.value });
    contentIn.addEventListener('input', saveDraft);
    topicIn.addEventListener('input', saveDraft);
    kindSel.addEventListener('change', saveDraft);

    const runDecision = async (decision) => {
      if (busy) return;
      busy = true;
      const targetId = item.id;
      try {
        const body = { decision, content: contentIn.value.trim() || item.content, topic: topicIn.value.trim(), kind: kindSel.value };
        if (decision === 'approve_env') body.target_scope = envTarget;
        const r = await state.api.request('POST', `/v1/reviews/${targetId}/decide`, body);
        const label = zh
          ? {
              approve_env: `已允许写入本机环境 (${r.target_scope})`,
              keep_project: `已保留在原项目 (${r.target_scope})`,
              promote_personal: '已升格为纯全局记忆 (personal)',
              discard: '已忽略该候选条目',
            }[decision]
          : `Resolved: ${decision}`;
        showToast(label);
        drafts.delete(targetId);
        const rmIdx = queue.findIndex((x) => x.entryType === 'review' && x.id === targetId);
        if (rmIdx >= 0) queue.splice(rmIdx, 1);
        if (cursor >= queue.length) cursor = Math.max(0, queue.length - 1);
        if (closed) syncDismissed();
        if (refreshStatus) await refreshStatus({ suppressAutoReview: true });
        if (onChanged) await onChanged();
        renderStep();
      } catch (e) {
        showToast(friendlyError(e));
        if (e && (e.status === 404 || e.status === 409)) {
          await fetchQueue().catch(() => {});
          renderStep();
        }
      } finally {
        busy = false;
      }
    };

    const runApproveAll = async () => {
      if (busy || !sameKindItems.length) return;
      busy = true;
      try {
        const r = await state.api.request('POST', '/v1/reviews/approve-all', {
          review_kind: item.review_kind,
          expected_ids: sameKindItems.map((x) => x.id),
        });
        const errCnt = (r.errors || []).length;
        const errSuffix = errCnt ? (zh ? `，${errCnt} 条失败` : `, ${errCnt} failed`) : '';
        showToast(
          zh
            ? `已一键允许 ${r.approved} 条${errSuffix}（批次 ${r.batch_id || '-'}，可在「批次历史」随时一键回滚）`
            : `Approved ${r.approved} items${errSuffix} (batch ${r.batch_id || '-'}, rollback supported)`,
        );
        await fetchQueue();
        if (closed) syncDismissed();
        if (refreshStatus) await refreshStatus({ suppressAutoReview: true });
        if (onChanged) await onChanged();
        renderStep();
      } catch (e) {
        showToast(friendlyError(e));
      } finally {
        busy = false;
      }
    };

    const signalsRow = el(
      'div',
      { className: 'row', style: 'margin:8px 0;' },
      (item.detected_signals || []).length
        ? item.detected_signals.map((s) => signalBadge(s, zh))
        : [el('span', { className: 'pill pill-ok', text: zh ? '✨ 通用升格候选' : '✨ Promotion Candidate' })],
    );

    const progressBar = el('div', { className: 'review-progress' }, [
      el('div', { className: 'row-between', style: 'margin-bottom:5px;' }, [
        el('strong', { text: zh ? `逐条确认 · 第 ${cursor + 1} / ${queue.length} 条` : `Item ${cursor + 1} of ${queue.length}` }),
        el('span', {
          className: 'muted',
          text: isEnv
            ? (zh ? `本机配置候选 (${envItems.length} 条待决)` : `Machine-env candidates (${envItems.length})`)
            : (zh ? '通用经验升格确认' : 'Staged global promotion'),
        }),
      ]),
      el('div', { className: 'progress-track' }, [el('div', { className: 'progress-fill', style: `width:${pct}%;` })]),
    ]);

    const routeBanner = el('div', { className: 'hint-box', style: 'margin-bottom:10px;' }, [
      el('div', { className: 'row-between' }, [
        el('span', { text: zh ? `来源：${item.source_scope} · 客户端：${item.source_client}@${item.machine}` : `From: ${item.source_scope} · ${item.source_client}@${item.machine}` }),
        el('span', { className: 'pill pill-rec', text: isEnv ? `★ 默认 → ${envTarget}` : '★ 默认 → personal' }),
      ]),
      signalsRow,
      el('div', {
        className: 'muted',
        text: isEnv
          ? (zh
            ? `检测到本机路径/网络/端口等环境配置。默认推荐写入「${envTarget}」，本机全项目共享、换机自动隔离，并可在「模块 & 动态主题」一键卸载。`
            : `Machine-bound config detected. Recommended target ${envTarget} shares locally while isolating across machines.`)
          : (zh
            ? '确认写入后将进入全局 personal（不强制置顶，按相关性与时间自然触发）。'
            : 'Approving writes this memory to global personal (pinned=false, recalled by relevance).'),
      }),
    ]);

    const primaryActions = el('div', { className: 'row', style: 'margin-top:10px;gap:8px;' }, [
      isEnv
        ? el('button', { type: 'button', className: 'btn btn-primary', text: zh ? `✓ 采纳默认 → 本机环境 (${envTarget})` : `✓ Allow Default → ${envTarget}`, onClick: () => runDecision('approve_env') })
        : el('button', { type: 'button', className: 'btn btn-primary', text: zh ? '✓ 采纳默认 → 升格全局 (personal)' : '✓ Promote Default → personal', onClick: () => runDecision('promote_personal') }),
      item.source_scope && item.source_scope !== 'personal' && !item.source_scope.startsWith('env:')
        ? el('button', { type: 'button', className: 'btn', text: zh ? `📁 留在原项目 (${item.source_scope})` : `📁 Keep in ${item.source_scope}`, onClick: () => runDecision('keep_project') })
        : null,
      isEnv
        ? el('button', { type: 'button', className: 'btn btn-accent-soft', text: zh ? '🌍 升格纯全局 (personal)' : '🌍 Promote → personal', onClick: () => runDecision('promote_personal') })
        : null,
      el('button', { type: 'button', className: 'btn btn-danger', text: zh ? '🗑 忽略丢弃' : '🗑 Discard', onClick: () => runDecision('discard') }),
      queue.length > 1
        ? el('button', { type: 'button', className: 'btn btn-ghost', text: zh ? '⏮ 上一条' : '⏮ Prev', onClick: () => { if (busy) return; saveDraft(); cursor = (cursor - 1 + queue.length) % queue.length; renderStep(); } })
        : null,
      queue.length > 1
        ? el('button', { type: 'button', className: 'btn btn-ghost', text: zh ? '⏭ 跳过看下一条' : '⏭ Skip Next', onClick: () => { if (busy) return; saveDraft(); cursor = (cursor + 1) % queue.length; renderStep(); } })
        : null,
    ]);

    const envTargetSummary = distinctEnvTargets.length > 1 ? distinctEnvTargets.join(' / ') : envTarget;
    const confirmAcc = el('div', { className: 'acc-wrap' }, [
      el('div', { className: 'acc-inner' }, [
        el('div', { className: 'review-confirm-strip' }, [
          el('div', {
            text: zh
              ? `确认将当前队列全部 ${sameKindItems.length} 条一次性写入对应「${isEnv ? envTargetSummary : 'personal'}」？执行后生成审计批次，支持在「记忆库 → 批次历史」一键回滚。`
              : `Approve all ${sameKindItems.length} items into "${isEnv ? envTargetSummary : 'personal'}"? Recorded in Batch History with 1-click rollback.`,
          }),
          el('div', { className: 'row', style: 'margin-top:8px;' }, [
            el('button', { type: 'button', className: 'btn btn-sm btn-primary', text: zh ? `确认一键允许 (${sameKindItems.length} 条)` : `Confirm Approve All (${sameKindItems.length})`, onClick: runApproveAll }),
            el('button', { type: 'button', className: 'btn btn-sm', text: zh ? '取消' : 'Cancel', onClick: () => confirmAcc.classList.remove('open') }),
          ]),
        ]),
      ]),
    ]);

    const footerBar = el('div', { className: 'row-between', style: 'margin-top:14px;padding-top:12px;border-top:1px solid var(--border);' }, [
      el('button', {
        type: 'button',
        className: 'btn btn-sm btn-accent-soft',
        text: isEnv
          ? (zh ? `⚡ 一键全部允许 → 各自本机环境（共 ${sameKindItems.length} 条）` : `⚡ Approve All → Machine Env (${sameKindItems.length})`)
          : (zh ? `⚡ 一键全部允许 → personal（共 ${sameKindItems.length} 条）` : `⚡ Approve All → personal (${sameKindItems.length})`),
        onClick: () => confirmAcc.classList.toggle('open'),
      }),
      el('button', { type: 'button', className: 'btn btn-sm', text: zh ? '稍后再看' : 'Review Later', onClick: () => closeDialog() }),
    ]);

    openDialog(
      zh ? '🖥 本机环境与升格配置 · 逐条确认' : '🖥 Machine-Env & Promotion Review',
      [
        progressBar,
        routeBanner,
        el('label', { className: 'field' }, [zh ? '记忆内容（可微调后再决定）' : 'Memory Content (editable before saving)', contentIn]),
        el('div', { className: 'grid-2' }, [
          el('label', { className: 'field' }, [zh ? '专题 (topic)' : 'Topic', topicIn]),
          el('label', { className: 'field' }, [zh ? '类型 (kind)' : 'Kind', kindSel]),
        ]),
        primaryActions,
        footerBar,
        confirmAcc,
      ],
      { onClose: recordDismissed },
    );
  };

  renderStep();
}

export async function maybeAutoPromptEnvReview({ refreshStatus, onChanged } = {}) {
  const s = state.status;
  if (!s || s.token_role !== 'admin' || autoPromptInFlight) return;
  const pr = s.pending_reviews || {};
  if (!pr.total || pr.total <= 0) return;
  const dialogVisible = !document.getElementById('dialogModal')?.classList.contains('hidden');
  const authVisible = !document.getElementById('authModal')?.classList.contains('hidden');
  if (dialogVisible || authVisible) return;
  autoPromptInFlight = true;
  try {
    const res = await state.api.request('GET', '/v1/reviews/pending?limit=100');
    const items = res.items || [];
    const conflicts = res.conflicts || [];
    const q = buildQueue(items, conflicts);
    if (!q.length) return;
    const sig = queueSignature(q);
    if (sessionStorage.getItem(DISMISSED_KEY) === sig) return;
    await openEnvReviewModal({ refreshStatus, onChanged, initialItems: items, initialConflicts: conflicts, isAuto: true });
  } catch {
    // Non-blocking background check
  } finally {
    autoPromptInFlight = false;
  }
}
