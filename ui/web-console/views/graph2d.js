/**
 * View 4: Module-Aware 2D / 3D Pure-Canvas Relation & Semantic Graph (zero CDN, zero WebGL).
 * - Hover any node to highlight all nodes in the same module (Scope / Topic / Kind),
 *   draw 2D Convex Hull module boundary, and show a viewport-clamped floating Tooltip.
 * - One-click switch between 2D Plane & 3D Star Map (yaw/pitch orbit + 4 backend presets).
 * - Interactive Module Capsule Bar (hover to preview, click to lock-focus) + Rich Inspector
 *   with clickable neighbor jump list and live keyword filter.
 */
import { copyText, el, friendlyError, helpIcon, state, t } from '../lib/api.js';
import { getModuleColor, getModuleKey, hitTestNode, renderGraphFrame } from '../lib/graph_engine.js';

function authText(auth, zh) {
  const m = zh
    ? { human_verified: '✓ 人工确认', code_observed: '</> 代码实测', doc_extracted: '📄 文档摘录', agent_inferred: '🤖 推断' }
    : { human_verified: '✓ Human', code_observed: '</> Code', doc_extracted: '📄 Doc', agent_inferred: '🤖 Inferred' };
  return m[auth] || m.agent_inferred;
}

function modulePrefix(key, groupBy) {
  if (groupBy === 'topic') return '#';
  if (groupBy === 'scope') {
    if (key === 'personal') return '🧠 ';
    if (String(key).startsWith('env:')) return '🖥 ';
    if (String(key).startsWith('project:')) return '📦 ';
  }
  return '';
}

function relIcon(rtype) {
  return { contradicts: '⚡', supersedes: '⬆', elaborates: '↗', depends_on: '⛓', related: '🔗', semantic_neighbor: '≈' }[rtype] || '•';
}

export async function renderGraph2dView(root) {
  const zh = state.lang === 'zh';
  const card = el('div', { className: 'card graph-card' });
  const stageWrap = el('div', { className: 'graph-layout', 'data-tour': 'graph-stage' });
  const stagePane = el('div', { className: 'graph-stage-pane' });
  const canvasBox = el('div', { className: 'graph-canvas-wrap' });
  const canvas = el('canvas', { className: 'graph-canvas' });
  const tooltip = el('div', { className: 'graph-tooltip hidden' });
  const inspector = el('div', { className: 'graph-inspector' });
  const capsuleBar = el('div', { className: 'module-capsule-bar' });
  const statusLine = el('div', { className: 'legend-bar' });

  const view = {
    mode: '2d',
    groupBy: 'scope',
    zoom: 1.0,
    panX: 0,
    panY: 0,
    yaw: 0.52,
    pitch: 0.34,
    showSemantic: true,
    includeSuppressed: false,
    hoveredId: null,
    selectedId: null,
    hoverCapsuleMod: null,
    lockedModule: null,
    activeModule: null,
    matchedIds: null,
    preset: null,
    axisLabels: { x: 'PC1', y: 'PC2', z: 'PC3' },
    emptyText: zh ? '当前作用域暂无记忆节点，先添加或导入记忆即可生成图谱。' : 'No memories in this view yet.',
  };

  let graphData = { nodes: [], edges: [], byId: new Map(), presets: [], catalog: [], modCounts: new Map(), modMounted: new Map(), modLabels: new Map() };
  let projectedMap = new Map();
  let dragging = false;
  let panDrag = false;
  let moved = false;
  let dragStartX = 0;
  let dragStartY = 0;
  let lastX = 0;
  let lastY = 0;

  const btn2d = el('button', { type: 'button', className: 'seg-btn active', text: zh ? '2D 平面' : '2D Plane' });
  const btn3d = el('button', { type: 'button', className: 'seg-btn', text: zh ? '3D 星图' : '3D Star Map' });
  const presetSel = el('select', { className: 'graph-ctrl', title: zh ? '切换坐标轴视角预设' : 'Projection Preset' });
  const groupSel = el('select', { className: 'graph-ctrl' }, [
    el('option', { value: 'scope', text: zh ? '按模块 (Scope)' : 'Group: Scope' }),
    el('option', { value: 'topic', text: zh ? '按专题 (Topic)' : 'Group: Topic' }),
    el('option', { value: 'kind', text: zh ? '按类型 (Kind)' : 'Group: Kind' }),
  ]);
  const filterIn = el('input', {
    type: 'text',
    className: 'graph-ctrl',
    style: 'min-width:150px;flex:1;max-width:240px;',
    placeholder: zh ? '筛选节点关键词 / #ID...' : 'Filter nodes / #ID...',
  });
  const semChk = el('input', { type: 'checkbox', checked: true });
  const supChk = el('input', { type: 'checkbox', checked: false });

  const ctx = canvas.getContext('2d');

  const syncCanvasSize = () => {
    const rect = canvas.getBoundingClientRect();
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const w = Math.max(320, Math.round(rect.width));
    const h = Math.max(340, Math.round(rect.height || 500));
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
    }
    return { w, h, dpr };
  };

  const computeActiveModule = () => {
    if (view.hoverCapsuleMod) return view.hoverCapsuleMod;
    if (view.hoveredId !== null) {
      const hn = graphData.byId.get(view.hoveredId);
      if (hn) return getModuleKey(hn, view.groupBy);
    }
    return view.lockedModule;
  };

  const draw = () => {
    if (!canvas.isConnected) return;
    view.activeModule = computeActiveModule();
    const { w, h, dpr } = syncCanvasSize();
    projectedMap = renderGraphFrame(ctx, w, h, dpr, graphData, view);
  };

  const resetCamera = () => {
    view.zoom = 1.0;
    view.panX = 0;
    view.panY = 0;
    view.yaw = 0.52;
    view.pitch = 0.34;
    draw();
  };

  const modLabel = (modKey) => {
    const custom = graphData.modLabels?.get(modKey);
    return custom ? `${custom} (${modKey})` : modKey;
  };

  const updateTooltip = (node, mx, my, stageW, stageH) => {
    if (!node) {
      tooltip.classList.add('hidden');
      return;
    }
    const modKey = getModuleKey(node, view.groupBy);
    const modCol = getModuleColor(modKey, view.groupBy);
    const modCnt = graphData.modCounts.get(modKey) || 1;
    const mounted = node.mounted !== false;
    tooltip.innerHTML = '';
    tooltip.append(
      el('div', { className: 'row-between', style: 'gap:8px;margin-bottom:4px;' }, [
        el('span', { className: 'row', style: 'gap:6px;' }, [
          el('span', { className: 'dot', style: `background:${modCol};margin:0;` }),
          el('strong', { text: `${modulePrefix(modKey, view.groupBy)}${modLabel(modKey)}` }),
        ]),
        el('span', { className: `pill ${mounted ? 'pill-ok' : 'pill-warn'}`, text: mounted ? (zh ? '已挂载' : 'Mounted') : (zh ? '已卸挂' : 'Unmounted') }),
      ]),
      el('div', {
        className: 'muted',
        style: 'margin-bottom:5px;',
        text: zh
          ? `#${node.id} · 同模块共 ${modCnt} 条 · ${authText(node.source_authority, true)}${node.pinned ? ' · 📌 红线' : ''}`
          : `#${node.id} · ${modCnt} in module · ${authText(node.source_authority, false)}${node.pinned ? ' · 📌 Pinned' : ''}`,
      }),
      el('div', { className: 'graph-tooltip-body', text: (node.content || '').slice(0, 140) + ((node.content || '').length > 140 ? '…' : '') }),
    );
    tooltip.style.left = '0px';
    tooltip.style.top = '0px';
    tooltip.classList.remove('hidden');
    const tw = Math.min(310, tooltip.offsetWidth || 270);
    const th = tooltip.offsetHeight || 110;
    const left = mx + 16 + tw > stageW ? Math.max(8, mx - tw - 14) : mx + 16;
    const top = my + 16 + th > stageH ? Math.max(8, my - th - 14) : my + 16;
    tooltip.style.left = `${left}px`;
    tooltip.style.top = `${top}px`;
  };

  const renderInspector = () => {
    inspector.innerHTML = '';
    const n = view.selectedId !== null ? graphData.byId.get(view.selectedId) : null;
    if (!n) {
      const tip = view.mode === '3d'
        ? (zh ? '左键拖拽 360° 旋转星图，Shift+拖拽平移，滚轮缩放。悬停任意节点立即标出同模块全部记忆，点击查看完整详情。' : 'Drag to orbit 3D Star Map, Shift+drag to pan, scroll to zoom. Hover any node to highlight its module.')
        : (zh ? '悬停任意节点即可高亮同模块全部记忆并勾勒模块边界；点击节点查看详情与关联跳转。' : 'Hover any node to highlight its entire module with a boundary outline; click to inspect.');
      inspector.append(
        el('h4', { text: zh ? '🔎 节点详情检查器' : '🔎 Node Inspector' }),
        el('p', { className: 'muted', text: tip, style: 'margin:0 0 10px;' }),
        el('div', { className: 'hint-box', style: 'margin:0;' }, [
          el('div', { className: 'muted', text: zh ? `当前画布：${graphData.nodes.length} 条记忆 · ${graphData.edges.length} 条关联边 · ${graphData.modCounts.size} 个模块` : `Canvas: ${graphData.nodes.length} nodes · ${graphData.edges.length} edges · ${graphData.modCounts.size} modules` }),
        ]),
      );
      return;
    }

    const modKey = getModuleKey(n, view.groupBy);
    const modCol = getModuleColor(modKey, view.groupBy);
    const mounted = n.mounted !== false;
    const neighbors = [];
    for (const e of graphData.edges) {
      if (e.layer === 'semantic' && !view.showSemantic) continue;
      if (e.source_id === n.id && graphData.byId.has(e.target_id)) {
        neighbors.push({ edge: e, other: graphData.byId.get(e.target_id), dir: '→' });
      } else if (e.target_id === n.id && graphData.byId.has(e.source_id)) {
        neighbors.push({ edge: e, other: graphData.byId.get(e.source_id), dir: '←' });
      }
    }

    inspector.append(
      el('div', { className: 'row-between', style: 'margin-bottom:8px;' }, [
        el('strong', { text: `#${n.id} · v${n.version}` }),
        el('div', { className: 'row' }, [
          el('button', {
            type: 'button',
            className: 'btn btn-sm btn-accent-soft',
            text: view.lockedModule === modKey ? (zh ? '解除模块锁定' : 'Unlock Module') : (zh ? '🎯 聚焦同模块' : '🎯 Focus Module'),
            onClick: () => {
              view.lockedModule = view.lockedModule === modKey ? null : modKey;
              renderCapsules();
              renderInspector();
              draw();
            },
          }),
          el('button', { type: 'button', className: 'btn btn-sm', text: t('common.copy'), onClick: () => copyText(n.content || '') }),
        ]),
      ]),
      el('div', { className: 'row', style: 'margin-bottom:8px;gap:6px;' }, [
        el('span', { className: 'pill', style: `border-color:${modCol};color:var(--text);` }, [
          el('span', { className: 'dot', style: `background:${modCol};margin-right:3px;` }),
          `${modulePrefix(n.scope, 'scope')}${n.scope}`,
        ]),
        el('span', { className: `pill ${mounted ? 'pill-ok' : 'pill-warn'}`, text: mounted ? (zh ? '🟢 已挂载' : '🟢 Mounted') : (zh ? '⚪ 已卸挂' : '⚪ Unmounted') }),
        el('span', { className: `pill ${n.source_authority === 'human_verified' ? 'pill-ok' : ''}`, text: authText(n.source_authority, zh) }),
        n.pinned ? el('span', { className: 'pill pill-warn', text: zh ? '📌 红线' : '📌 Pinned' }) : null,
      ]),
      el('div', { className: 'muted', style: 'margin-bottom:8px;', text: `${n.kind} · #${n.topic} · ${n.source_client}@${n.machine}` }),
      el('div', { className: 'inspector-content', text: n.content || '' }),
    );

    if ((n.search_terms || []).length) {
      inspector.appendChild(
        el('div', { className: 'row', style: 'margin:8px 0;gap:5px;' }, n.search_terms.map((kw) => el('span', { className: 'pill', text: kw }))),
      );
    }

    inspector.appendChild(el('h4', { style: 'margin:10px 0 6px;font-size:13px;', text: zh ? `关联记忆 (${neighbors.length})` : `Connected (${neighbors.length})` }));
    if (!neighbors.length) {
      inspector.appendChild(el('div', { className: 'muted', text: zh ? '暂无直连关系边' : 'No direct edges' }));
    } else {
      const nbList = el('div', { className: 'neighbor-list' });
      for (const { edge, other, dir } of neighbors.slice(0, 12)) {
        const isConf = edge.relation_type === 'contradicts';
        nbList.appendChild(
          el('button', {
            type: 'button',
            className: `neighbor-item${isConf ? ' neighbor-conflict' : ''}`,
            onClick: () => {
              view.selectedId = other.id;
              renderInspector();
              draw();
            },
          }, [
            el('span', { className: 'muted', text: `${relIcon(edge.relation_type)} ${edge.relation_type} ${dir} #${other.id} (${other.scope})` }),
            el('div', { text: (other.content || '').slice(0, 72) }),
          ]),
        );
      }
      inspector.appendChild(nbList);
    }
  };

  const renderCapsules = () => {
    view.hoverCapsuleMod = null;
    capsuleBar.innerHTML = '';
    const entries = [...graphData.modCounts.entries()].sort((a, b) => b[1] - a[1]);
    if (!entries.length) return;
    if (view.lockedModule) {
      capsuleBar.appendChild(
        el('button', {
          type: 'button',
          className: 'capsule-pill capsule-clear',
          text: zh ? `✕ 解除锁定 (${view.lockedModule})` : `✕ Unlock (${view.lockedModule})`,
          onClick: () => {
            view.hoverCapsuleMod = null;
            view.lockedModule = null;
            renderCapsules();
            renderInspector();
            draw();
          },
        }),
      );
    }
    for (const [modKey, count] of entries.slice(0, 24)) {
      const col = getModuleColor(modKey, view.groupBy);
      const isLocked = view.lockedModule === modKey;
      const mounted = graphData.modMounted.get(modKey) !== false;
      const btn = el('button', {
        type: 'button',
        className: `capsule-pill${isLocked ? ' active' : ''}`,
        style: isLocked ? `border-color:${col};background:${col}26;color:var(--text);` : '',
        onMouseenter: () => { view.hoverCapsuleMod = modKey; draw(); },
        onMouseleave: () => { view.hoverCapsuleMod = null; draw(); },
        onClick: () => {
          view.hoverCapsuleMod = null;
          view.lockedModule = view.lockedModule === modKey ? null : modKey;
          renderCapsules();
          renderInspector();
          draw();
        },
      }, [
        el('span', { className: 'dot', style: `background:${col};margin:0;` }),
        el('span', { text: `${modulePrefix(modKey, view.groupBy)}${graphData.modLabels?.get(modKey) || modKey}` }),
        el('span', { className: 'muted', text: `(${count})${mounted ? '' : ' ⚪'}` }),
      ]);
      capsuleBar.appendChild(btn);
    }
  };
  capsuleBar.addEventListener('mouseleave', () => {
    if (view.hoverCapsuleMod !== null) {
      view.hoverCapsuleMod = null;
      draw();
    }
  });

  const rebuildModuleStats = () => {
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
    renderCapsules();
  };

  const syncPresetAxes = () => {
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
  };

  const applyFilter = () => {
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
  };

  const loadGraph = async () => {
    try {
      const qs = `?limit=350&include_suppressed=${view.includeSuppressed ? 'true' : 'false'}`;
      const data = await state.api.request('GET', `/v1/graph${qs}`);
      const nodes = data.points || [];
      const edges = [...(data.edges || []), ...(data.semantic_edges || [])];
      graphData = {
        nodes,
        edges,
        byId: new Map(nodes.map((n) => [n.id, n])),
        presets: data.presets || [],
        catalog: data.catalog || [],
        modCounts: new Map(),
        modMounted: new Map(),
      };
      if (!presetSel.options.length && graphData.presets.length) {
        for (const p of graphData.presets) {
          const enLbl = String(p.id || '').replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase());
          presetSel.appendChild(el('option', { value: p.id, text: zh ? `${p.label} (${p.description})` : enLbl }));
        }
      }
      if (view.selectedId !== null && !graphData.byId.has(view.selectedId)) view.selectedId = null;
      syncPresetAxes();
      rebuildModuleStats();
      applyFilter();
      renderInspector();
      draw();
    } catch (e) {
      inspector.innerHTML = '';
      inspector.appendChild(el('p', { className: 'err', text: friendlyError(e) }));
    }
  };

  btn2d.addEventListener('click', () => {
    view.mode = '2d';
    btn2d.classList.add('active');
    btn3d.classList.remove('active');
    syncPresetAxes();
    resetCamera();
    renderInspector();
  });
  btn3d.addEventListener('click', () => {
    view.mode = '3d';
    btn3d.classList.add('active');
    btn2d.classList.remove('active');
    syncPresetAxes();
    resetCamera();
    renderInspector();
  });
  presetSel.addEventListener('change', () => { syncPresetAxes(); draw(); });
  groupSel.addEventListener('change', () => { view.groupBy = groupSel.value; rebuildModuleStats(); renderInspector(); draw(); });
  semChk.addEventListener('change', () => { view.showSemantic = semChk.checked; renderInspector(); draw(); });
  supChk.addEventListener('change', () => { view.includeSuppressed = supChk.checked; loadGraph(); });
  filterIn.addEventListener('input', () => { applyFilter(); draw(); });

  canvas.addEventListener('contextmenu', (ev) => { if (view.mode === '3d') ev.preventDefault(); });
  canvas.addEventListener('mousedown', (ev) => {
    if (view.mode === '2d' && ev.button !== 0) return;
    if (view.mode === '3d' && ev.button !== 0 && ev.button !== 2) return;
    dragging = true;
    panDrag = view.mode === '2d' || ev.shiftKey || ev.button === 2;
    moved = false;
    dragStartX = ev.clientX;
    dragStartY = ev.clientY;
    lastX = ev.clientX;
    lastY = ev.clientY;
    canvas.style.cursor = 'grabbing';
  });
  const onDragEnd = () => {
    if (!dragging) return;
    dragging = false;
    canvas.style.cursor = view.hoveredId !== null ? 'pointer' : 'grab';
  };
  const onWinMouseMove = (ev) => {
    if (!dragging) return;
    const dx = ev.clientX - lastX;
    const dy = ev.clientY - lastY;
    if (Math.hypot(ev.clientX - dragStartX, ev.clientY - dragStartY) > 4) moved = true;
    if (panDrag) {
      view.panX += dx;
      view.panY += dy;
    } else {
      view.yaw += dx * 0.009;
      view.pitch = Math.max(-1.35, Math.min(1.35, view.pitch + dy * 0.009));
    }
    lastX = ev.clientX;
    lastY = ev.clientY;
    tooltip.classList.add('hidden');
    draw();
  };
  const onResize = () => { tooltip.classList.add('hidden'); draw(); };
  window.addEventListener('mouseup', onDragEnd);
  window.addEventListener('blur', onDragEnd);
  window.addEventListener('mousemove', onWinMouseMove);
  window.addEventListener('resize', onResize);

  canvas.addEventListener('mousemove', (ev) => {
    if (dragging) return;
    const rect = canvas.getBoundingClientRect();
    const mx = ev.clientX - rect.left;
    const my = ev.clientY - rect.top;
    const hit = hitTestNode(graphData.nodes, projectedMap, mx, my, 16, view);
    const nextHover = hit ? hit.id : null;
    if (nextHover !== view.hoveredId) {
      view.hoveredId = nextHover;
      canvas.style.cursor = hit ? 'pointer' : 'grab';
      draw();
    }
    updateTooltip(hit, mx, my, rect.width, rect.height);
  });

  canvas.addEventListener('mouseleave', () => {
    if (view.hoveredId !== null) {
      view.hoveredId = null;
      draw();
    }
    tooltip.classList.add('hidden');
  });

  canvas.addEventListener('wheel', (ev) => {
    ev.preventDefault();
    view.zoom = Math.max(0.4, Math.min(5.0, view.zoom * (ev.deltaY < 0 ? 1.12 : 0.9)));
    tooltip.classList.add('hidden');
    draw();
  }, { passive: false });

  canvas.addEventListener('dblclick', () => { tooltip.classList.add('hidden'); resetCamera(); });

  canvas.addEventListener('click', (ev) => {
    if (moved) return;
    const rect = canvas.getBoundingClientRect();
    const hit = hitTestNode(graphData.nodes, projectedMap, ev.clientX - rect.left, ev.clientY - rect.top, 20, view);
    view.selectedId = hit ? hit.id : null;
    renderInspector();
    draw();
  });

  const toolbar = el('div', { className: 'graph-toolbar' }, [
    el('div', { className: 'row' }, [
      el('h3', { style: 'margin:0;' }, [zh ? '🕸 关系与模块图谱' : '🕸 Module & Relation Graph', helpIcon('graph2d')]),
      el('div', { className: 'seg-group' }, [btn2d, btn3d]),
    ]),
    el('div', { className: 'row', style: 'flex:1;justify-content:flex-end;' }, [
      groupSel,
      presetSel,
      filterIn,
      el('label', { className: 'row muted', style: 'cursor:pointer;gap:4px;' }, [semChk, zh ? '语义线' : 'Semantic']),
      el('label', { className: 'row muted', style: 'cursor:pointer;gap:4px;' }, [supChk, zh ? '含归档' : 'Archived']),
      el('button', { type: 'button', className: 'btn btn-sm', text: '+', onClick: () => { tooltip.classList.add('hidden'); view.zoom = Math.min(5.0, view.zoom * 1.2); draw(); } }),
      el('button', { type: 'button', className: 'btn btn-sm', text: '−', onClick: () => { tooltip.classList.add('hidden'); view.zoom = Math.max(0.4, view.zoom * 0.85); draw(); } }),
      el('button', { type: 'button', className: 'btn btn-sm', text: t('graph.resetBtn'), onClick: () => { tooltip.classList.add('hidden'); resetCamera(); } }),
    ]),
  ]);

  canvasBox.append(canvas, tooltip);
  stagePane.append(capsuleBar, canvasBox, statusLine);
  stageWrap.append(stagePane, inspector);
  card.append(toolbar, stageWrap);
  root.appendChild(card);

  const onThemeChange = () => draw();
  window.addEventListener('sv-theme-change', onThemeChange);
  await loadGraph();
  return () => {
    window.removeEventListener('mouseup', onDragEnd);
    window.removeEventListener('blur', onDragEnd);
    window.removeEventListener('mousemove', onWinMouseMove);
    window.removeEventListener('resize', onResize);
    window.removeEventListener('sv-theme-change', onThemeChange);
  };
}
