/**
 * View 4: Pure-Canvas 2D Relation & Semantic Graph (zero CDN).
 */
import { el, state, t } from '../lib/api.js';

const KIND_COLOR = {
  persona: '#c084fc',
  user_profile: '#38bdf8',
  episode: '#34d399',
  transient: '#fbbf24',
};

export async function renderGraph2dView(root) {
  const card = el('div', { className: 'card' });
  const canvas = el('canvas', { className: 'graph-canvas', width: 1000, height: 480 });
  const inspector = el('div', { className: 'card muted', text: t('graph.legend') });
  card.append(el('h3', { text: t('graph.title') }), canvas, inspector);
  root.appendChild(card);

  let data;
  try {
    data = await state.api.request('GET', '/v1/graph?limit=300');
  } catch (e) {
    inspector.textContent = e.message;
    return;
  }

  const nodes = data.points || [];
  const edges = [...(data.edges || []), ...(data.semantic_edges || [])];
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const ctx = canvas.getContext('2d');
  let zoom = 1.0;
  let panX = 0;
  let panY = 0;
  let dragging = false;
  let lastX = 0;
  let lastY = 0;
  let selectedId = null;

  const toScreen = (n) => ({
    x: (n.x * 0.8 + 0.1) * canvas.width * zoom + panX,
    y: (n.y * 0.8 + 0.1) * canvas.height * zoom + panY,
  });

  const draw = () => {
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    for (const e of edges) {
      const a = byId.get(e.source_id);
      const b = byId.get(e.target_id);
      if (!a || !b) continue;
      const pa = toScreen(a);
      const pb = toScreen(b);
      ctx.save();
      if (e.layer === 'relation') {
        ctx.strokeStyle = e.relation_type === 'contradicts' ? '#f87171' : '#fbbf24';
        ctx.lineWidth = 1.6;
      } else {
        ctx.strokeStyle = 'rgba(56, 189, 248, 0.35)';
        ctx.setLineDash([4, 4]);
        ctx.lineWidth = 1.0;
      }
      ctx.beginPath();
      ctx.moveTo(pa.x, pa.y);
      ctx.lineTo(pb.x, pb.y);
      ctx.stroke();
      ctx.restore();
    }
    for (const n of nodes) {
      const p = toScreen(n);
      const r = selectedId === n.id ? 8 : 5;
      ctx.beginPath();
      ctx.arc(p.x, p.y, r, 0, Math.PI * 2);
      ctx.fillStyle = KIND_COLOR[n.kind] || '#94a3b8';
      ctx.fill();
      if (selectedId === n.id) {
        ctx.strokeStyle = '#fff';
        ctx.lineWidth = 2;
        ctx.stroke();
      }
    }
  };

  canvas.addEventListener('mousedown', (ev) => { dragging = true; lastX = ev.clientX; lastY = ev.clientY; });
  window.addEventListener('mouseup', () => { dragging = false; });
  canvas.addEventListener('mousemove', (ev) => {
    if (!dragging) return;
    panX += ev.clientX - lastX;
    panY += ev.clientY - lastY;
    lastX = ev.clientX;
    lastY = ev.clientY;
    draw();
  });
  canvas.addEventListener('wheel', (ev) => {
    ev.preventDefault();
    zoom = Math.max(0.4, Math.min(5.0, zoom * (ev.deltaY < 0 ? 1.12 : 0.9)));
    draw();
  });
  canvas.addEventListener('click', (ev) => {
    const rect = canvas.getBoundingClientRect();
    const cx = (ev.clientX - rect.left) * (canvas.width / rect.width);
    const cy = (ev.clientY - rect.top) * (canvas.height / rect.height);
    let best = null;
    let bestD = 18;
    for (const n of nodes) {
      const p = toScreen(n);
      const d = Math.hypot(p.x - cx, p.y - cy);
      if (d < bestD) { bestD = d; best = n; }
    }
    selectedId = best ? best.id : null;
    inspector.textContent = best
      ? `#${best.id} [${best.scope} / ${best.kind} / #${best.topic}] (${best.source_client}@${best.machine}): ${best.content}`
      : t('graph.legend');
    draw();
  });

  draw();
}
