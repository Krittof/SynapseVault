/**
 * Pure-Canvas 2D & 3D Perspective Graph Engine (zero CDN, zero WebGL, crisp DPR).
 * Provides deterministic module palettes, 2D Convex Hull module outlines, 3D yaw/pitch
 * orbit projection with painter's Z-sorting, hover same-module highlighting, and hit-testing.
 */

export const KIND_COLORS = {
  persona: '#c084fc',
  user_profile: '#38bdf8',
  episode: '#34d399',
  transient: '#fbbf24',
};

const MODULE_PALETTE = [
  '#34d399', '#a78bfa', '#f472b6', '#60a5fa', '#2dd4bf',
  '#fb7185', '#facc15', '#818cf8', '#4ade80', '#fb923c',
];

function hashStr(str) {
  let h = 2166136261;
  const s = String(str || '');
  for (let i = 0; i < s.length; i += 1) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return Math.abs(h);
}

export function getModuleKey(node, groupBy) {
  if (groupBy === 'topic') return node.topic || 'uncategorized';
  if (groupBy === 'kind') return node.kind || 'episode';
  return node.scope || 'personal';
}

export function getModuleColor(key, groupBy) {
  if (groupBy === 'kind') return KIND_COLORS[key] || '#94a3b8';
  if (groupBy === 'scope') {
    if (key === 'personal') return '#38bdf8';
    if (String(key).startsWith('env:')) return '#f59e0b';
  }
  return MODULE_PALETTE[hashStr(key) % MODULE_PALETTE.length];
}

export function hexToRgba(hex, alpha) {
  const clean = String(hex || '#94a3b8').replace('#', '');
  const n = parseInt(clean.length === 3 ? clean.split('').map((c) => c + c).join('') : clean, 16);
  const r = (n >> 16) & 255;
  const g = (n >> 8) & 255;
  const b = n & 255;
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

export function getNodeAxisCoords(node, preset) {
  const nm = node.normalized || node.metrics_normalized || {};
  const ax = (preset && preset.x_axis) || 'semantic_pc1';
  const ay = (preset && preset.y_axis) || 'semantic_pc2';
  const az = (preset && preset.z_axis) || 'semantic_pc3';
  return {
    nx: nm[ax] !== undefined ? Number(nm[ax]) : Number(node.x ?? 0.5),
    ny: nm[ay] !== undefined ? Number(nm[ay]) : Number(node.y ?? 0.5),
    nz: nm[az] !== undefined ? Number(nm[az]) : Number(node.z ?? 0.5),
  };
}

export function projectPoint3D(nx, ny, nz, view, w, h) {
  const x0 = (nx - 0.5) * 2.0;
  const y0 = (ny - 0.5) * 2.0;
  const z0 = (nz - 0.5) * 2.0;
  const cy = Math.cos(view.yaw);
  const sy = Math.sin(view.yaw);
  const cp = Math.cos(view.pitch);
  const sp = Math.sin(view.pitch);
  const xr = x0 * cy - z0 * sy;
  const zr1 = x0 * sy + z0 * cy;
  const yr = y0 * cp - zr1 * sp;
  const zr = y0 * sp + zr1 * cp;
  const camDist = 3.25;
  const denom = Math.max(0.45, camDist - zr);
  const fov = Math.min(w, h) * 0.62 * view.zoom;
  const scale = fov / denom;
  return {
    x: w / 2 + xr * scale + view.panX,
    y: h / 2 - yr * scale + view.panY,
    depth: zr,
    scale: Math.max(0.58, Math.min(1.55, 2.3 / denom)),
  };
}

export function projectNode(node, view, w, h) {
  const { nx, ny, nz } = getNodeAxisCoords(node, view.preset);
  if (view.mode === '3d') {
    return projectPoint3D(nx, ny, nz, view, w, h);
  }
  const cx = w / 2;
  const cy = h / 2;
  const baseX = (nx * 0.78 + 0.11) * w;
  const baseY = (ny * 0.76 + 0.12) * h;
  return {
    x: cx + (baseX - cx) * view.zoom + view.panX,
    y: cy + (baseY - cy) * view.zoom + view.panY,
    depth: 0,
    scale: 1,
  };
}

export function computeConvexHull(pts) {
  if (pts.length <= 2) return pts.slice();
  const sorted = pts.slice().sort((a, b) => (a.x === b.x ? a.y - b.y : a.x - b.x));
  const cross = (o, a, b) => (a.x - o.x) * (b.y - o.y) - (a.y - o.y) * (b.x - o.x);
  const lower = [];
  for (const p of sorted) {
    while (lower.length >= 2 && cross(lower[lower.length - 2], lower[lower.length - 1], p) <= 0) lower.pop();
    lower.push(p);
  }
  const upper = [];
  for (let i = sorted.length - 1; i >= 0; i -= 1) {
    const p = sorted[i];
    while (upper.length >= 2 && cross(upper[upper.length - 2], upper[upper.length - 1], p) <= 0) upper.pop();
    upper.push(p);
  }
  lower.pop();
  upper.pop();
  return lower.concat(upper);
}

function dedupePoints(pts, eps = 1.5) {
  const out = [];
  for (const p of pts) {
    if (!out.some((q) => Math.hypot(q.x - p.x, q.y - p.y) < eps)) out.push(p);
  }
  return out;
}

function drawModuleHull2D(ctx, rawPts, color, label, w, h) {
  const pts = dedupePoints(rawPts);
  if (!pts.length) return;
  const anyVisible = pts.some((p) => p.x >= -30 && p.x <= w + 30 && p.y >= -30 && p.y <= h + 30);
  if (!anyVisible) return;

  ctx.save();
  const hull = pts.length >= 3 ? computeConvexHull(pts) : pts;
  if (hull.length <= 1) {
    ctx.beginPath();
    ctx.arc(hull[0].x, hull[0].y, 26, 0, Math.PI * 2);
  } else if (hull.length === 2) {
    const [a, b] = hull;
    const ang = Math.atan2(b.y - a.y, b.x - a.x);
    ctx.beginPath();
    ctx.arc(a.x, a.y, 22, ang + Math.PI / 2, ang + (Math.PI * 3) / 2);
    ctx.arc(b.x, b.y, 22, ang - Math.PI / 2, ang + Math.PI / 2);
    ctx.closePath();
  } else {
    const cx = hull.reduce((s, p) => s + p.x, 0) / hull.length;
    const cy = hull.reduce((s, p) => s + p.y, 0) / hull.length;
    const padded = hull.map((p) => {
      const dx = p.x - cx;
      const dy = p.y - cy;
      const len = Math.hypot(dx, dy) || 1;
      return { x: p.x + (dx / len) * 22, y: p.y + (dy / len) * 22 };
    });
    ctx.beginPath();
    const last = padded[padded.length - 1];
    ctx.moveTo((last.x + padded[0].x) / 2, (last.y + padded[0].y) / 2);
    for (let i = 0; i < padded.length; i += 1) {
      const cur = padded[i];
      const nxt = padded[(i + 1) % padded.length];
      ctx.quadraticCurveTo(cur.x, cur.y, (cur.x + nxt.x) / 2, (cur.y + nxt.y) / 2);
    }
    ctx.closePath();
  }
  ctx.fillStyle = hexToRgba(color, 0.11);
  ctx.fill();
  ctx.strokeStyle = hexToRgba(color, 0.58);
  ctx.lineWidth = 1.6;
  ctx.setLineDash([6, 4]);
  ctx.stroke();
  ctx.setLineDash([]);
  const isLight = typeof document !== 'undefined' && document.documentElement?.dataset?.theme === 'light';
  const topPt = hull.reduce((best, p) => (p.y < best.y ? p : best), hull[0]);
  ctx.font = '600 11px -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif';
  const tw = ctx.measureText(label).width;
  const lx = Math.max(8, Math.min(w - tw - 10, topPt.x + 14));
  const ly = Math.max(18, Math.min(h - 10, topPt.y - 24));
  if (isLight) {
    ctx.fillStyle = 'rgba(255, 255, 255, 0.92)';
    ctx.fillRect(lx - 4, ly - 11, tw + 8, 15);
    ctx.strokeStyle = hexToRgba(color, 0.72);
    ctx.lineWidth = 1;
    ctx.strokeRect(lx - 4, ly - 11, tw + 8, 15);
    ctx.fillStyle = '#0f172a';
  } else {
    ctx.fillStyle = hexToRgba(color, 0.92);
  }
  ctx.fillText(label, lx, ly);
  ctx.restore();
}

function drawAxes3D(ctx, view, w, h, isLight) {
  const o = projectPoint3D(0.5, 0.5, 0.5, view, w, h);
  const axes = [
    { end: projectPoint3D(1.02, 0.5, 0.5, view, w, h), label: view.axisLabels?.x || 'X', color: isLight ? 'rgba(2,132,199,0.62)' : 'rgba(56,189,248,0.45)' },
    { end: projectPoint3D(0.5, 1.02, 0.5, view, w, h), label: view.axisLabels?.y || 'Y', color: isLight ? 'rgba(5,150,105,0.62)' : 'rgba(52,211,153,0.45)' },
    { end: projectPoint3D(0.5, 0.5, 1.02, view, w, h), label: view.axisLabels?.z || 'Z', color: isLight ? 'rgba(217,119,6,0.65)' : 'rgba(251,191,36,0.45)' },
  ];
  ctx.save();
  ctx.font = '10px -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif';
  for (const ax of axes) {
    ctx.strokeStyle = ax.color;
    ctx.lineWidth = 1.1;
    ctx.setLineDash([3, 3]);
    ctx.beginPath();
    ctx.moveTo(o.x, o.y);
    ctx.lineTo(ax.end.x, ax.end.y);
    ctx.stroke();
    ctx.setLineDash([]);
    ctx.fillStyle = ax.color;
    ctx.fillText(ax.label, ax.end.x + 5, ax.end.y + 3);
  }
  ctx.restore();
}

export function renderGraphFrame(ctx, w, h, dpr, graphData, view) {
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);

  const isLight = typeof document !== 'undefined' && document.documentElement?.dataset?.theme === 'light';
  const nodes = graphData.nodes || [];
  const edges = graphData.edges || [];
  const projected = new Map();
  if (!nodes.length) {
    ctx.save();
    ctx.fillStyle = isLight ? '#475569' : '#94a3b8';
    ctx.font = '13px -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif';
    ctx.textAlign = 'center';
    ctx.fillText(view.emptyText || 'No memories to display in graph yet.', w / 2, h / 2);
    ctx.restore();
    return projected;
  }
  for (const n of nodes) {
    projected.set(n.id, projectNode(n, view, w, h));
  }

  const activeMod = view.activeModule;
  const searchSet = view.matchedIds;
  const isNodeFocused = (n) => {
    if (searchSet && !searchSet.has(n.id)) return false;
    if (!activeMod) return true;
    return getModuleKey(n, view.groupBy) === activeMod;
  };

  if (view.mode === '3d') drawAxes3D(ctx, view, w, h, isLight);

  // 2D Convex Hull for active hovered/locked module
  if (view.mode === '2d' && activeMod) {
    const modPts = nodes
      .filter((n) => getModuleKey(n, view.groupBy) === activeMod && (!searchSet || searchSet.has(n.id)))
      .map((n) => projected.get(n.id))
      .filter(Boolean);
    const col = getModuleColor(activeMod, view.groupBy);
    const hullLabel = graphData.modLabels?.get(activeMod) || activeMod;
    drawModuleHull2D(ctx, modPts, col, `${hullLabel} (${modPts.length})`, w, h);
  }

  // Edges
  const byId = graphData.byId;
  for (const e of edges) {
    if (e.layer === 'semantic' && !view.showSemantic) continue;
    const a = byId.get(e.source_id);
    const b = byId.get(e.target_id);
    if (!a || !b) continue;
    const pa = projected.get(a.id);
    const pb = projected.get(b.id);
    if (!pa || !pb) continue;
    const fa = isNodeFocused(a);
    const fb = isNodeFocused(b);
    const bothFocused = fa && fb;
    const crossImportant = (fa || fb) && (e.relation_type === 'contradicts' || e.relation_type === 'elaborates' || e.relation_type === 'supersedes');
    const isDim = (activeMod || searchSet) && !bothFocused && !crossImportant;

    ctx.save();
    if (e.layer === 'relation') {
      const baseColor = isLight
        ? (e.relation_type === 'contradicts' ? '#dc2626' : e.relation_type === 'elaborates' ? '#0284c7' : '#b45309')
        : (e.relation_type === 'contradicts' ? '#f87171' : e.relation_type === 'elaborates' ? '#38bdf8' : '#fbbf24');
      ctx.strokeStyle = hexToRgba(baseColor, isDim ? 0.1 : (bothFocused ? 0.92 : 0.72));
      ctx.lineWidth = bothFocused && activeMod ? 2.2 : 1.5;
    } else {
      ctx.strokeStyle = isLight
        ? `rgba(2, 132, 199, ${isDim ? 0.08 : (bothFocused && activeMod ? 0.56 : 0.30)})`
        : `rgba(56, 189, 248, ${isDim ? 0.05 : (bothFocused && activeMod ? 0.48 : 0.24)})`;
      ctx.setLineDash([4, 4]);
      ctx.lineWidth = 1.05;
    }
    ctx.beginPath();
    ctx.moveTo(pa.x, pa.y);
    ctx.lineTo(pb.x, pb.y);
    ctx.stroke();
    ctx.restore();
  }

  // Sort back-to-front in 3D, with focused/hovered/selected drawn on top
  const drawOrder = nodes.slice().sort((a, b) => {
    const pa = projected.get(a.id);
    const pb = projected.get(b.id);
    const za = (pa ? pa.depth : 0) + (a.id === view.hoveredId ? 20 : a.id === view.selectedId ? 15 : isNodeFocused(a) ? 5 : 0);
    const zb = (pb ? pb.depth : 0) + (b.id === view.hoveredId ? 20 : b.id === view.selectedId ? 15 : isNodeFocused(b) ? 5 : 0);
    return za - zb;
  });

  ctx.font = '11px -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif';
  let labelsDrawn = 0;
  const placedLabels = [];
  const labelCollides = (x1, y1, x2, y2) => placedLabels.some((b) => !(x2 < b[0] || x1 > b[2] || y2 < b[1] || y1 > b[3]));

  for (const n of drawOrder) {
    const p = projected.get(n.id);
    if (!p) continue;
    const focused = isNodeFocused(n);
    const isHov = n.id === view.hoveredId;
    const isSel = n.id === view.selectedId;
    const modKey = getModuleKey(n, view.groupBy);
    const col = getModuleColor(modKey, view.groupBy);
    const baseR = (n.pinned ? 7.4 : 5.8) * p.scale;
    const r = isHov ? baseR + 3.2 : isSel ? baseR + 2.4 : (activeMod && focused ? baseR + 1.4 : baseR);
    const depthAlpha = view.mode === '3d' ? Math.max(0.45, Math.min(1.0, 0.72 + p.depth * 0.28)) : 1.0;
    const alpha = (!focused && (activeMod || searchSet)) ? 0.16 : depthAlpha;

    ctx.save();
    if ((isHov || isSel || (activeMod && focused)) && alpha > 0.3) {
      ctx.beginPath();
      ctx.arc(p.x, p.y, r + 5.5, 0, Math.PI * 2);
      ctx.fillStyle = hexToRgba(col, isHov ? 0.32 : 0.18);
      ctx.fill();
    }

    ctx.beginPath();
    ctx.arc(p.x, p.y, r, 0, Math.PI * 2);
    ctx.fillStyle = hexToRgba(col, n.mounted === false ? alpha * 0.55 : alpha);
    ctx.fill();

    if (n.mounted === false) {
      ctx.strokeStyle = hexToRgba('#94a3b8', alpha);
      ctx.setLineDash([2, 2]);
      ctx.lineWidth = 1.4;
      ctx.stroke();
      ctx.setLineDash([]);
    } else if (isHov || isSel) {
      ctx.strokeStyle = isLight ? '#0f172a' : '#ffffff';
      ctx.lineWidth = 2.2;
      ctx.stroke();
    } else if (n.source_authority === 'human_verified' && focused) {
      ctx.strokeStyle = hexToRgba(isLight ? '#0f172a' : '#e2e8f0', (isLight ? 0.62 : 0.75) * alpha);
      ctx.lineWidth = 1.25;
      ctx.stroke();
    } else if (isLight && focused) {
      ctx.strokeStyle = hexToRgba('#0f172a', 0.24 * alpha);
      ctx.lineWidth = 1.0;
      ctx.stroke();
    }

    const showLabel = isHov || isSel
      || (activeMod && focused && labelsDrawn < 18)
      || (!activeMod && !searchSet && nodes.length <= 32)
      || (searchSet && focused && labelsDrawn < 22);
    if (showLabel) {
      const shortTp = n.topic && n.topic !== 'uncategorized' ? ` ${n.topic}` : '';
      const lbl = `#${n.id}${shortTp}`;
      const tw = ctx.measureText(lbl).width;
      const lx = Math.max(6, Math.min(w - tw - 8, p.x + r + 5));
      const ly = Math.max(14, Math.min(h - 6, p.y + 4));
      const box = [lx - 3, ly - 10, lx + tw + 3, ly + 4];
      if (isHov || isSel || !labelCollides(box[0], box[1], box[2], box[3])) {
        labelsDrawn += 1;
        placedLabels.push(box);
        ctx.fillStyle = isLight ? 'rgba(255, 255, 255, 0.90)' : 'rgba(8, 12, 20, 0.82)';
        ctx.fillRect(box[0], box[1], tw + 6, 14);
        if (isLight) {
          ctx.strokeStyle = 'rgba(15, 23, 42, 0.14)';
          ctx.lineWidth = 0.8;
          ctx.strokeRect(box[0], box[1], tw + 6, 14);
        }
        ctx.fillStyle = isLight ? '#0f172a' : (isHov || isSel ? '#ffffff' : '#dbeafe');
        ctx.fillText(lbl, lx, ly);
      }
    }
    ctx.restore();
  }

  return projected;
}

export function hitTestNode(nodes, projectedMap, mx, my, radius = 16, view = null) {
  let best = null;
  let bestScore = Infinity;
  const activeMod = view && view.activeModule;
  const searchSet = view && view.matchedIds;
  const groupBy = (view && view.groupBy) || 'scope';
  for (let i = nodes.length - 1; i >= 0; i -= 1) {
    const n = nodes[i];
    const p = projectedMap.get(n.id);
    if (!p) continue;
    const d = Math.hypot(p.x - mx, p.y - my);
    if (d <= radius) {
      const focused = (!searchSet || searchSet.has(n.id)) && (!activeMod || getModuleKey(n, groupBy) === activeMod);
      const priorityBonus = (focused ? 4.0 : 0) + (view && n.id === view.selectedId ? 3.0 : 0) + (p.depth * 3.0);
      const score = d - priorityBonus;
      if (score < bestScore) {
        bestScore = score;
        best = n;
      }
    }
  }
  return best;
}
