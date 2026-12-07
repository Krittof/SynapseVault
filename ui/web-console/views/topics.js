/**
 * View 2: Modular Memory Packs (Core `personal` vs Project Scopes & Topic Packs)
 * + Dynamic Topic Views & One-Click Conflict Resolution (/v1/modules & /v1/topics).
 */
import { closeDialog, el, friendlyError, helpIcon, openActionMenu, openDialog, showToast, state, t } from '../lib/api.js';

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
  const modCard = el('div', { className: 'card', 'data-tour': 'modules-card' });
  const wrap = el('div', { className: 'grid-2' });
  const left = el('div', { className: 'card' });
  const leftList = el('div');
  const right = el('div', { className: 'card' });
  let modSeq = 0;
  let topicsSeq = 0;
  let detailSeq = 0;

  const renderModules = async () => {
    const mySeq = ++modSeq;
    try {
      const data = await state.api.request('GET', '/v1/modules');
      if (mySeq !== modSeq || !modCard.isConnected) return;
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
      const runAction = async (payload, confirmMsg) => {
        if (confirmMsg && !confirm(confirmMsg)) return;
        try {
          const r = await state.api.request('POST', '/v1/modules/action', payload);
          showToast(zh ? `已完成：${r.action}${r.affected ? `（影响 ${r.affected} 条）` : ''}` : `Done: ${r.action}${r.affected ? ` (${r.affected} items)` : ''}`);
          if (refreshStatus) await refreshStatus();
          await renderModules();
        } catch (e) { showToast(friendlyError(e)); }
      };

      const openRenameModal = (pack) => {
        const target = pack.module_type === 'topic' ? { topic: pack.name } : { scope: pack.name };
        const nameIn = el('input', { type: 'text', value: pack.display_name || '', placeholder: zh ? '例如：Acme 客户结算系统 / 突触记忆库' : 'e.g. Acme Billing App' });
        const noteIn = el('input', { type: 'text', value: pack.note || '', placeholder: zh ? '简短备注说明（可选）' : 'Short description (optional)' });
        openDialog(zh ? `✎ 命名与备注 · ${pack.name}` : `✎ Rename Module · ${pack.name}`, [
          el('p', { className: 'muted', style: 'margin-top:0;', text: zh ? '给项目或专题起一个一眼能认出的显示名（原技术标识不变，图谱胶囊与模块页将同步展示）。' : 'Set a friendly display name for this pack (keeps underlying scope/topic unchanged).' }),
          el('label', { className: 'field' }, [zh ? '显示名称 (display_name)' : 'Display Name', nameIn]),
          el('label', { className: 'field' }, [zh ? '备注说明 (note)' : 'Note', noteIn]),
          el('div', { className: 'row-end' }, [
            el('button', { type: 'button', className: 'btn', text: t('common.cancel'), onClick: () => closeDialog() }),
            el('button', {
              type: 'button',
              className: 'btn btn-primary',
              text: t('common.save'),
              onClick: async () => {
                await runAction({ action: 'rename', ...target, display_name: nameIn.value.trim(), reason: noteIn.value.trim() });
                closeDialog();
              },
            }),
          ]),
        ]);
      };

      const defaultTitle = (pack, isCore) => {
        if (pack.display_name) return pack.display_name;
        if (isCore) return zh ? '核心常驻记忆' : 'Core Memory';
        if (pack.module_type === 'env') return zh ? `本机环境 (${pack.name.slice(4)})` : `Machine Env (${pack.name.slice(4)})`;
        if (pack.module_type === 'topic') return `#${pack.name}`;
        return pack.name.startsWith('project:') ? pack.name.slice(8) : pack.name;
      };

      const renderPackRow = (pack, isCore = false) => {
        const target = pack.module_type === 'topic' ? { topic: pack.name } : { scope: pack.name };
        const btns = el('div', { className: 'row', style: 'justify-content:flex-end;flex-wrap:nowrap;' });
        btns.appendChild(el('button', {
          className: `btn btn-sm ${pack.mounted ? '' : 'btn-primary'}`,
          text: pack.mounted ? (zh ? '解除挂载' : 'Unmount') : (zh ? '重新挂载' : 'Remount'),
          onClick: () => runAction({ action: pack.mounted ? 'unmount' : 'remount', ...target }),
        }));
        const moreBtn = el('button', {
          type: 'button',
          className: 'btn btn-sm btn-more',
          text: '⋯',
          title: zh ? '更多模块操作' : 'More module actions',
        });
        moreBtn.addEventListener('click', (ev) => {
          ev.stopPropagation();
          openActionMenu(moreBtn, [
            { label: zh ? '✎ 命名 / 备注' : '✎ Rename / Note', onClick: () => openRenameModal(pack) },
            pack.active > 0
              ? {
                  label: zh ? '📦 批量归档（暂停注入）' : '📦 Archive Active',
                  onClick: () => runAction(
                    { action: 'suppress', ...target },
                    zh ? `确认暂停「${defaultTitle(pack, isCore)}」下的全部活跃记忆（不删数据，随时可恢复）？` : `Soft-archive all active memories in "${pack.name}"?`,
                  ),
                }
              : null,
            pack.suppressed > 0
              ? { label: zh ? '▶ 批量恢复归档' : '▶ Restore Archived', onClick: () => runAction({ action: 'restore', ...target }) }
              : null,
            !isCore && pack.total > 0 ? { divider: true } : null,
            !isCore && pack.total > 0
              ? {
                  label: zh ? '🗑 永久删除模块' : '🗑 Forget Pack',
                  danger: true,
                  onClick: () => runAction(
                    { action: 'forget', ...target, reason: 'module_forget_webui' },
                    zh ? `永久遗忘「${defaultTitle(pack, isCore)} (${pack.name})」下的 ${pack.total} 条记忆并写入防复活墓碑？（不可撤销）` : `Permanently forget ${pack.total} memories in "${pack.name}" with tombstones?`,
                  ),
                }
              : null,
          ]);
        });
        btns.appendChild(moreBtn);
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
        const iconPrefix = pack.module_type === 'topic' ? '🏷 ' : pack.module_type === 'env' ? '🖥 ' : isCore ? '🧠 ' : '📦 ';
        const subParts = [];
        if (pack.workspace_path) subParts.push(`📂 ${pack.workspace_path}`);
        if (pack.note) subParts.push(pack.note);
        else if (pack.sample_excerpt) subParts.push(`“${pack.sample_excerpt}${pack.sample_excerpt.length >= 80 ? '…' : ''}”`);
        return el('tr', {}, [
          el('td', {}, [
            el('div', { className: 'row', style: 'gap:6px;' }, [
              el('strong', { text: `${iconPrefix}${defaultTitle(pack, isCore)}` }),
              el('span', { className: 'muted', text: pack.module_type === 'topic' ? '' : pack.name }),
              badge,
            ]),
            subParts.length ? el('div', { className: 'muted', style: 'margin-top:3px;', text: subParts.join(' · ') }) : null,
          ]),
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
      if (mySeq !== modSeq || !modCard.isConnected) return;
      modCard.innerHTML = '';
      modCard.appendChild(el('p', { className: 'err', text: friendlyError(e) }));
    }
  };

  left.append(el('h3', {}, [t('topics.title'), helpIcon('topics')]), leftList);
  right.appendChild(el('p', { className: 'muted', text: t('topics.selectHint') }));

  const loadTopicsList = async (selectedTopic = null) => {
    const mySeq = ++topicsSeq;
    try {
      const res = await state.api.request('GET', '/v1/topics');
      if (mySeq !== topicsSeq || !leftList.isConnected) return;
      leftList.innerHTML = '';
      const topics = res.topics || [];
      if (!topics.length) {
        leftList.appendChild(el('p', { className: 'muted', text: t('common.noData') }));
        return;
      }
      for (const tp of topics) {
        leftList.appendChild(el('button', {
          className: 'nav-btn',
          onClick: () => loadDetail(tp.topic),
        }, [
          el('span', { text: `#${tp.topic}` }),
          el('span', { className: 'muted', text: `${tp.active} active · ${tp.supersedes} sup · ${tp.conflicts} conf` }),
        ]));
      }
      if (selectedTopic === null) {
        await loadDetail(topics[0].topic);
      }
    } catch (e) {
      if (mySeq !== topicsSeq || !leftList.isConnected) return;
      leftList.innerHTML = '';
      leftList.appendChild(el('p', { className: 'err', text: friendlyError(e) }));
    }
  };

  const loadDetail = async (topicName) => {
    const mySeq = ++detailSeq;
    try {
      const view = await state.api.request('GET', `/v1/topics/${encodeURIComponent(topicName)}`);
      if (mySeq !== detailSeq || !right.isConnected) return;
      right.innerHTML = '';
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
              if (refreshStatus) await refreshStatus();
              await Promise.all([loadTopicsList(topicName), loadDetail(topicName)]);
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
      if (mySeq !== detailSeq || !right.isConnected) return;
      right.innerHTML = '';
      right.appendChild(el('p', { className: 'err', text: friendlyError(e) }));
    }
  };

  wrap.append(left, right);
  root.append(modCard, wrap);
  await Promise.all([renderModules(), loadTopicsList()]);
}
