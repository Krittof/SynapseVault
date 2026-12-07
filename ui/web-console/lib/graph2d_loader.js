/**
 * Graph data loader, module statistics, preset axis sync, and live filter helpers
 * extracted from views/graph2d.js with race-safe `loadSeq` cancellation.
 */
import { el, friendlyError, state } from './api.js';
import { getModuleKey } from './graph_engine.js';

export function buildModuleStats(graphData, view) {
  const counts = new Map();
  const mountedMap = new Map();
  const labelsMap = new Map();
  for (const n of graphData.nodes) {
    const k = getModuleKey(n, view.groupBy);
    counts.set(k, (counts.get(k) || 0) + 1);
    if (n.mounted === false) mountedMap.set(k, false);
    else if (!mountedMap.has(k)) mountedMap.set(k, true);
    if (view.groupBy === 'scope' && n.scope_display_name && !labelsMap.has(k)) {
      labelsMap.set(k, n.scope_display_name);
    }
  }
  graphData.modCounts = counts;
  graphData.modMounted = mountedMap;
  graphData.modLabels = labelsMap;
  if (view.lockedModule && !counts.has(view.lockedModule)) view.lockedModule = null;
}

export function syncPresetAxesHelper(graphData, view, presetSel, statusLine, zh) {
  const p = graphData.presets.find((x) => x.id === presetSel.value) || graphData.presets[0] || null;
  view.preset = p;
  const catById = new Map((graphData.catalog || []).map((c) => [c.id, c]));
  view.axisLabels = {
    x: (p && catById.get(p.x_axis)?.short_label) || 'PC1',
    y: (p && catById.get(p.y_axis)?.short_label) || 'PC2',
    z: (p && catById.get(p.z_axis)?.short_label) || 'PC3',
  };
  statusLine.innerHTML = '';
  statusLine.append(
    el('span', { text: zh ? `模式：${view.mode === '3d' ? '3D 星图' : '2D 平面'}` : `Mode: ${view.mode.toUpperCase()}` }),
    el('span', { text: `| X=${view.axisLabels.x} · Y=${view.axisLabels.y}${view.mode === '3d' ? ` · Z=${view.axisLabels.z}` : ''}` }),
    el('span', { text: zh ? '| 实线=关系边（红=冲突/蓝=升格/黄=取代） · 虚线=语义近邻' : '| Solid=relation (red=conflict) · Dashed=semantic' }),
  );
}

export function applyGraphFilter(graphData, view, filterIn, tooltip) {
  const q = filterIn.value.trim().toLowerCase();
  if (!q) {
    view.matchedIds = null;
  } else {
    const m = new Set();
    for (const n of graphData.nodes) {
      const hay = `#${n.id} ${n.scope} ${n.topic} ${n.content} ${(n.search_terms || []).join(' ')}`.toLowerCase();
      if (hay.includes(q)) m.add(n.id);
    }
    view.matchedIds = m;
  }
  view.hoveredId = null;
  tooltip.classList.add('hidden');
}

export function createGraphLoader({
  view,
  getGraphData,
  setGraphData,
  presetSel,
  inspector,
  canvas,
  zh,
  onLoaded,
}) {
  let loadSeq = 0;
  return async function loadGraph() {
    const mySeq = ++loadSeq;
    try {
      const qs = `?limit=350&include_suppressed=${view.includeSuppressed ? 'true' : 'false'}`;
      const data = await state.api.request('GET', `/v1/graph${qs}`);
      if (mySeq !== loadSeq || !canvas.isConnected) return;
      const nodes = data.points || [];
      const edges = [...(data.edges || []), ...(data.semantic_edges || [])];
      const next = {
        nodes,
        edges,
        byId: new Map(nodes.map((n) => [n.id, n])),
        presets: data.presets || [],
        catalog: data.catalog || [],
        modCounts: new Map(),
        modMounted: new Map(),
        modLabels: new Map(),
      };
      setGraphData(next);
      if (!presetSel.options.length && next.presets.length) {
        for (const p of next.presets) {
          const enLbl = String(p.id || '').replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase());
          presetSel.appendChild(el('option', { value: p.id, text: zh ? `${p.label} (${p.description})` : enLbl }));
        }
      }
      if (view.selectedId !== null && !next.byId.has(view.selectedId)) view.selectedId = null;
      onLoaded();
    } catch (e) {
      if (mySeq !== loadSeq || !canvas.isConnected) return;
      inspector.innerHTML = '';
      inspector.appendChild(el('p', { className: 'err', text: friendlyError(e) }));
    }
  };
}
