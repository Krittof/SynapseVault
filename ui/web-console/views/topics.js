/**
 * View 2: Modular Memory Packs (Core `personal` vs Project Scopes & Topic Packs)
 * + Dynamic Topic Views & One-Click Conflict Resolution (/v1/modules & /v1/topics).
 */
import { el, friendlyError, helpIcon, showToast, state, t } from '../lib/api.js';

function authBadge(auth, zh) {
  const a = auth || 'agent_inferred';
  const labels = zh
    ? { human_verified: '✓ 人工确认', code_observed: '</> 代码实测', doc_extracted: '📄 文档摘录', agent_inferred: '🤖 推断' }
    : { human_verified: '✓ Human', code_observed: '</> Code', doc_extracted: '📄 Doc', agent_inferred: '🤖 Inferred' };
  return el('span', {
    className: `pill ${a === 'human_verified' ? 'pill-ok' : ''}`,
    text: labels[a] || a,
    style: 'margin-left:6px;',
  });
}

export async function renderTopicsView(root, { refreshStatus } = {}) {
  const zh = state.lang === 'zh';
  const modCard = el('div', { className: 'card' });
  const wrap = el('div', { className: 'grid-2' });
  const left = el('div', { className: 'card' });
  const right = el('div', { className: 'card' });

  const renderModules = async () => {
    modCard.innerHTML = '';
    modCard.appendChild(el('h3', {}, [
      zh ? '🧩 模块化记忆包（核心记忆 · 本机环境 · 项目/客户 · 专题）' : '🧩 Modular Memory Packs (Core · Machine Env · Project · Topic)',
      helpIcon('topics'),
    ]));
    modCard.appendChild(el('p', {
      className: 'muted',
      style: 'margin-top:0;font-size:12px;',
      text: zh
        ? '核心记忆 (personal)、本机环境 (env:<machine>) 与各项目/客户模块独立管理。客户或任务完成后，一键「解除挂载」即可退出后续注入且零数据丢失。'
        : 'Manage Core (personal), Machine Environment (env:<machine>), Project/Client scopes, and Topics independently. Unmount stops future recall with zero data loss.',
    }));
    try {
      const data = await state.api.request('GET', '/v1/modules');
      const runAction = async (payload, confirmMsg) => {
        if (confirmMsg && !confirm(confirmMsg)) return;
        try {
          const r = await state.api.request('POST', '/v1/modules/action', payload);
          showToast(zh ? `已完成：${r.action}${r.affected ? `（影响 ${r.affected} 条）` : ''}` : `Done: ${r.action}${r.affected ? ` (${r.affected} items)` : ''}`);
          if (refreshStatus) await refreshStatus();
          await renderModules();
        } catch (e) { showToast(friendlyError(e)); }
      };

      const renderPackRow = (pack, isCore = false) => {
        const target = pack.module_type === 'topic' ? { topic: pack.name } : { scope: pack.name };
        const btns = el('div', { className: 'row' });
        btns.appendChild(el('button', {
          className: `btn btn-sm ${pack.mounted ? '' : 'btn-primary'}`,
          text: pack.mounted ? (zh ? '解除挂载' : 'Unmount') : (zh ? '重新挂载' : 'Remount'),
          onClick: () => runAction({ action: pack.mounted ? 'unmount' : 'remount', ...target }),
        }));
        if (pack.active > 0) {
          btns.appendChild(el('button', {
            className: 'btn btn-sm',
            text: zh ? '批量归档' : 'Archive',
            onClick: () => runAction(
              { action: 'suppress', ...target },
              zh ? `确认暂停「${pack.name}」下的全部活跃记忆（不删数据，随时可恢复）？` : `Soft-archive all active memories in "${pack.name}"?`,
            ),
          }));
        }
        if (pack.suppressed > 0) {
          btns.appendChild(el('button', {
            className: 'btn btn-sm',
            text: zh ? '批量恢复' : 'Restore',
            onClick: () => runAction({ action: 'restore', ...target }),
          }));
        }
        if (!isCore && pack.total > 0) {
          btns.appendChild(el('button', {
            className: 'btn btn-sm btn-danger',
            text: zh ? '删除模块' : 'Forget Pack',
            onClick: () => runAction(
              { action: 'forget', ...target, reason: 'module_forget_webui' },
              zh ? `永久遗忘「${pack.name}」下的 ${pack.total} 条记忆并写入防复活墓碑？（不可撤销）` : `Permanently forget ${pack.total} memories in "${pack.name}" with tombstones?`,
            ),
          }));
        }
        const badge = isCore
          ? el('span', { className: 'pill pill-ok', text: zh ? '🧠 核心常驻' : '🧠 CORE' })
          : pack.module_type === 'env'
            ? el('span', {
              className: `pill ${pack.mounted ? 'pill-warn' : ''}`,
              text: pack.mounted ? (zh ? '🖥 本机环境 · 已挂载' : '🖥 ENV · Mounted') : (zh ? '🖥 本机环境 · 已卸挂' : '🖥 ENV · Unmounted'),
            })
            : el('span', {
              className: `pill ${pack.mounted ? 'pill-ok' : 'pill-warn'}`,
              text: pack.mounted ? (zh ? '🟢 已挂载' : '🟢 Mounted') : (zh ? '⚪ 已卸挂' : '⚪ Unmounted'),
            });
        const stats = zh
          ? `${pack.active} 活跃 · ${pack.suppressed} 归档 · ${pack.pinned} 红线 · ${pack.human_verified} 人工确认`
          : `${pack.active} active · ${pack.suppressed} archived · ${pack.pinned} pinned · ${pack.human_verified} human`;
        const iconPrefix = pack.module_type === 'topic' ? '#' : pack.module_type === 'env' ? '🖥 ' : isCore ? '🧠 ' : '📦 ';
        return el('tr', {}, [
          el('td', {}, [el('strong', { text: `${iconPrefix}${pack.name}` }), ' ', badge]),
          el('td', { className: 'muted', text: stats }),
          el('td', {}, btns),
        ]);
      };

      const tbl = el('table');
      tbl.appendChild(el('thead', {}, el('tr', {}, [
        el('th', { text: zh ? '模块名称 / 状态' : 'Module / Status' }),
        el('th', { text: zh ? '记忆分布' : 'Breakdown' }),
        el('th', { text: zh ? '模块化操作' : 'Module Actions' }),
      ])));
      const tbody = el('tbody');
      if (data.core) tbody.appendChild(renderPackRow(data.core, true));
      for (const ev of data.envs || []) tbody.appendChild(renderPackRow(ev, false));
      for (const sc of data.scopes || []) tbody.appendChild(renderPackRow(sc, false));
      for (const tp of data.topics || []) tbody.appendChild(renderPackRow(tp, false));
      tbl.appendChild(tbody);
      modCard.appendChild(el('div', { className: 'table-wrap' }, tbl));
    } catch (e) {
      modCard.appendChild(el('p', { className: 'err', text: friendlyError(e) }));
    }
  };

  left.appendChild(el('h3', {}, [t('topics.title'), helpIcon('topics')]));
  right.appendChild(el('p', { className: 'muted', text: t('topics.selectHint') }));

  const loadDetail = async (topicName) => {
    right.innerHTML = '';
    try {
      const view = await state.api.request('GET', `/v1/topics/${encodeURIComponent(topicName)}`);
      right.appendChild(el('h3', { text: `#${view.topic} (${view.total})` }));

      right.appendChild(el('h4', { text: `${t('topics.current')} (${view.current.length})` }));
      for (const m of view.current) {
        right.appendChild(el('div', { className: 'card', style: 'margin-bottom:8px;padding:10px;' }, [
          el('div', { className: 'muted' }, [
            `#${m.id} v${m.version} · ${m.scope} · ${m.kind} · revisions=${(m.revisions || []).length}`,
            authBadge(m.source_authority, zh),
          ]),
          el('div', { text: m.content, style: 'margin-top:4px;' }),
        ]));
      }

      if (view.superseded.length) {
        right.appendChild(el('h4', { text: `${t('topics.superseded')} (${view.superseded.length})` }));
        for (const m of view.superseded) {
          right.appendChild(el('div', { className: 'card muted', style: 'margin-bottom:8px;padding:10px;opacity:0.75;' }, [
            el('div', {}, [`[SUPERSEDED] #${m.id} v${m.version}: ${m.content}`, authBadge(m.source_authority, zh)]),
          ]));
        }
      }

      if (view.conflicts.length) {
        right.appendChild(el('h4', { className: 'err', text: `${t('topics.conflicts')} (${view.conflicts.length})` }));
        for (const pair of view.conflicts) {
          const resolveConflict = async (winnerId, loserId) => {
            try {
              await state.api.request('POST', '/v1/relations', {
                source_id: winnerId, target_id: loserId, relation_type: 'supersedes', weight: 1.0, confirmed: true,
              });
              if (pair.relation?.id) {
                await state.api.request('DELETE', `/v1/relations/${pair.relation.id}`);
              }
              showToast(zh ? `已拍板：采纳 #${winnerId}（自动折叠旧记忆 #${loserId}）` : `Resolved: adopted #${winnerId} (superseded #${loserId})`);
              await loadDetail(topicName);
            } catch (e) { showToast(friendlyError(e)); }
          };
          right.appendChild(el('div', { className: 'card', style: 'border-color:rgba(248,113,113,0.5);margin-bottom:8px;' }, [
            el('div', {}, [`#${pair.source?.id}: ${pair.source?.content || ''}`, authBadge(pair.source?.source_authority, zh)]),
            el('div', { className: 'err', style: 'margin:4px 0;', text: '⚡ contradicts' }),
            el('div', {}, [`#${pair.target?.id}: ${pair.target?.content || ''}`, authBadge(pair.target?.source_authority, zh)]),
            pair.source?.id && pair.target?.id
              ? el('div', { className: 'row', style: 'margin-top:8px;' }, [
                el('button', {
                  className: 'btn btn-sm btn-primary',
                  text: zh ? `采纳 #${pair.source.id}（取代 #${pair.target.id}）` : `Adopt #${pair.source.id} (supersede #${pair.target.id})`,
                  onClick: () => resolveConflict(pair.source.id, pair.target.id),
                }),
                el('button', {
                  className: 'btn btn-sm',
                  text: zh ? `采纳 #${pair.target.id}（取代 #${pair.source.id}）` : `Adopt #${pair.target.id} (supersede #${pair.source.id})`,
                  onClick: () => resolveConflict(pair.target.id, pair.source.id),
                }),
              ])
              : null,
          ]));
        }
      }
    } catch (e) {
      right.appendChild(el('p', { className: 'err', text: e.message }));
    }
  };

  await renderModules();
  try {
    const res = await state.api.request('GET', '/v1/topics');
    const topics = res.topics || [];
    if (!topics.length) {
      left.appendChild(el('p', { className: 'muted', text: t('common.noData') }));
    } else {
      for (const tp of topics) {
        left.appendChild(el('button', {
          className: 'nav-btn',
          onClick: () => loadDetail(tp.topic),
        }, [
          el('span', { text: `#${tp.topic}` }),
          el('span', { className: 'muted', text: `${tp.active} active · ${tp.supersedes} sup · ${tp.conflicts} conf` }),
        ]));
      }
      await loadDetail(topics[0].topic);
    }
  } catch (e) {
    left.appendChild(el('p', { className: 'err', text: e.message }));
  }

  wrap.append(left, right);
  root.append(modCard, wrap);
}
