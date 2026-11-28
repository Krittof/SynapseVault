/**
 * View 2: Dynamic Topic Views (/v1/topics & /v1/topics/{topic}).
 * Replaces v1.0 heavy claim_groups/topic_pages sidecars.
 */
import { el, helpIcon, state, t } from '../lib/api.js';

export async function renderTopicsView(root) {
  const wrap = el('div', { className: 'grid-2' });
  const left = el('div', { className: 'card' });
  const right = el('div', { className: 'card' });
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
          el('div', { className: 'muted', text: `#${m.id} v${m.version} · ${m.scope} · ${m.kind} · revisions=${(m.revisions || []).length}` }),
          el('div', { text: m.content }),
        ]));
      }

      if (view.superseded.length) {
        right.appendChild(el('h4', { text: `${t('topics.superseded')} (${view.superseded.length})` }));
        for (const m of view.superseded) {
          right.appendChild(el('div', { className: 'card muted', style: 'margin-bottom:8px;padding:10px;opacity:0.75;' }, [
            el('div', { text: `[SUPERSEDED] #${m.id} v${m.version}: ${m.content}` }),
          ]));
        }
      }

      if (view.conflicts.length) {
        right.appendChild(el('h4', { className: 'err', text: `${t('topics.conflicts')} (${view.conflicts.length})` }));
        for (const pair of view.conflicts) {
          right.appendChild(el('div', { className: 'card', style: 'border-color:rgba(248,113,113,0.5);' }, [
            el('div', { text: `#${pair.source?.id}: ${pair.source?.content || ''}` }),
            el('div', { className: 'err', text: '⚡ contradicts' }),
            el('div', { text: `#${pair.target?.id}: ${pair.target?.content || ''}` }),
          ]));
        }
      }
    } catch (e) {
      right.appendChild(el('p', { className: 'err', text: e.message }));
    }
  };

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
  root.appendChild(wrap);
}
