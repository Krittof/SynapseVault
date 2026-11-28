/**
 * View 4: Pure-Canvas 2D Relation & Semantic Graph (zero CDN, crisp DPR aspect ratio,
 * node labels, color legend, zoom/reset controls, and non-destructive inspector).
 */
import { el, friendlyError, helpIcon, state, t } from '../lib/api.js';

const KIND_COLOR = {
  persona: '#c084fc',
  user_profile: '#38bdf8',
  episode: '#34d399',
  transient: '#fbbf24',
};

export async function renderGraph2dView(root) {
  const card = el('div', { className: 'card' });
  const canvas = el('canvas', { className: 'graph-canvas' });
  const legendBar = el('div', { className: 'legend-bar' }, [
    el('span', {}, [el('span', { className: 'dot', style: 'background:#c084fc;' }), 'persona']),
    el('span', {}, [el('span', { className: 'dot', style: 'background:#38bdf8;' }), 'user_profile']),
    el('span', {}, [el('span', { className: 'dot', style: 'background:#34d399;' }), 'episode']),
    el('span', {}, [el('span', { className: 'dot', style: 'background:#fbbf24;' }), 'transient']),
    el('span', { text: `| ${t('graph.legend')}` }),
  ]);
  const inspector = el('div', { className: 'hint-box muted', text: state.lang === 'zh' ? '点击画布中任意圆点查看完整记忆内容。' : 'Click any node to inspect its full memory content.' });

  let zoom = 1.0;
  let panX = 0;
  let panY = 0;
  let dragging = false;
  let moved = false;
  let lastX = 0;
  let lastY = 0;
  let selectedId = null;
  let drawFn = () => {};

  const toolbar = el('div', { className: 'row-between', style: 'margin-bottom:8px;' }, [
    el('h3', { style: 'margin:0;' }, [t('graph.title'), helpIcon('graph2d')]),
    el('div', { className: 'row' }, [
      el('button', { className: 'btn btn-sm', text: '+', onClick: () => { zoom = Math.min(5.0, zoom * 1.2); drawFn(); } }),
      el('button', { className: 'btn btn-sm', text: '−', onClick: () => { zoom = Math.max(0.4, zoom * 0.85); drawFn(); } }),
      el('button', { className: 'btn btn-sm', text: t('graph.resetBtn'), onClick: () => { zoom = 1.0; panX = 0; panY = 0; drawFn(); } }),
    ]),
  ]);

  card.append(toolbar, canvas, legendBar, inspector);
  root.appendChild(card);

  let data;
  try {
    data = await state.api.request('GET', '/v1/graph?limit=300');
  } catch (e) {
    inspector.textContent = friendlyError(e);
    return;
  }

  const nodes = data.points || [];
  const edges = [...(data.edges || []), ...(data.semantic_edges || [])];
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const ctx = canvas.getContext('2d');

  const syncCanvasSize = () => {
    const rect = canvas.getBoundingClientRect();
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const w = Math.max(300, Math.round(rect.width));
    const h = Math.max(280, Math.round(rect.height || 460));
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
    }
    return { w, h, dpr };
  };

  const toScreen = (n, w, h) => {
    const cx = w / 2;
    const cy = h / 2;
    const baseX = (n.x * 0.76 + 0.12) * w;
    const baseY = (n.y * 0.76 + 0.12) * h;
    return {
      x: cx + (baseX - cx) * zoom + panX,
      y: cy + (baseY - cy) * zoom + panY,
    };
  };

  drawFn = () => {
    const { w, h, dpr } = syncCanvasSize();
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);

    for (const e of edges) {
      const a = byId.get(e.source_id);
      const b = byId.get(e.target_id);
      if (!a || !b) continue;
      const pa = toScreen(a, w, h);
      const pb = toScreen(b, w, h);
      ctx.save();
      if (e.layer === 'relation') {
        ctx.strokeStyle = e.relation_type === 'contradicts' ? '#f87171' : '#fbbf24';
        ctx.lineWidth = 1.8;
      } else {
        ctx.strokeStyle = 'rgba(56, 189, 248, 0.35)';
        ctx.setLineDash([4, 4]);
        ctx.lineWidth = 1.1;
      }
      ctx.beginPath();
      ctx.moveTo(pa.x, pa.y);
      ctx.lineTo(pb.x, pb.y);
      ctx.stroke();
      ctx.restore();
    }

    ctx.font = '11px -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif';
    for (const n of nodes) {
      const p = toScreen(n, w, h);
      const r = selectedId === n.id ? 9 : 6;
      ctx.beginPath();
      ctx.arc(p.x, p.y, r, 0, Math.PI * 2);
      ctx.fillStyle = KIND_COLOR[n.kind] || '#94a3b8';
      ctx.fill();
      if (selectedId === n.id) {
        ctx.strokeStyle = '#ffffff';
        ctx.lineWidth = 2.2;
        ctx.stroke();
      }
      if (nodes.length <= 40 || selectedId === n.id) {
        ctx.fillStyle = '#cbd5e1';
        const lbl = `#${n.id}${n.topic && n.topic !== 'uncategorized' ? ' ' + n.topic : ''}`;
        ctx.fillText(lbl, p.x + r + 5, p.y + 4);
      }
    }
  };

  canvas.addEventListener('mousedown', (ev) => { dragging = true; moved = false; lastX = ev.clientX; lastY = ev.clientY; });
  window.addEventListener('mouseup', () => { dragging = false; });
  canvas.addEventListener('mousemove', (ev) => {
    if (!dragging) return;
    const dx = ev.clientX - lastX;
    const dy = ev.clientY - lastY;
    if (Math.abs(dx) + Math.abs(dy) > 2) moved = true;
    panX += dx;
    panY += dy;
    lastX = ev.clientX;
    lastY = ev.clientY;
    drawFn();
  });
  canvas.addEventListener('wheel', (ev) => {
    ev.preventDefault();
    zoom = Math.max(0.4, Math.min(5.0, zoom * (ev.deltaY < 0 ? 1.12 : 0.9)));
    drawFn();
  });
  canvas.addEventListener('click', (ev) => {
    if (moved) return;
    const rect = canvas.getBoundingClientRect();
    const cx = ev.clientX - rect.left;
    const cy = ev.clientY - rect.top;
    let best = null;
    let bestD = 20;
    for (const n of nodes) {
      const p = toScreen(n, rect.width, rect.height);
      const d = Math.hypot(p.x - cx, p.y - cy);
      if (d < bestD) { bestD = d; best = n; }
    }
    selectedId = best ? best.id : null;
    inspector.textContent = best
      ? `#${best.id} [${best.scope} / ${best.kind} / #${best.topic}] (${best.source_client}@${best.machine}): ${best.content}`
      : (state.lang === 'zh' ? '点击画布中任意圆点查看完整记忆内容。' : 'Click any node to inspect its full memory content.');
    drawFn();
  });

  drawFn();
}
