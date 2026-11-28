import { apiRequest } from '../api-client.js';

const STORAGE_KEY = 'dsh.viz3d.axes.v1';
const DEFAULT_API_PATH = '/api/visualize/3d';
const MORPH_MS = 450;
const AXIS_KEYS = ['x', 'y', 'z'];
const AXIS_CAPTIONS = { x: 'X 轴含义', y: 'Y 轴含义', z: 'Z 轴含义' };
const DEFAULT_DIMENSIONS = { x: 'semantic_pc1', y: 'semantic_pc2', z: 'semantic_pc3' };
const SCALE_OPTIONS = [
  ['linear', '线性'],
  ['log', '对数'],
  ['rank', '排名百分位'],
];

// Dense-cloud polish thresholds.  Kept as named constants so the behaviour is
// explicit and the frozen UI contract can assert on it.
const DENSITY_SCALE_POINTS = 50;
const DENSE_CLOUD_POINTS = 80;
const DENSITY_RADIUS_FLOOR = 1.8;
const DENSE_PROMINENT_RADIUS = 4.8;
const DENSE_ALPHA_BACK = 0.42;
const DENSE_ALPHA_FRONT = 0.88;
const CRISP_ALPHA = 0.98;
const DENSE_LABEL_POINTS = 40;
const DENSE_LABEL_LIMIT = 5;
const DENSE_LABEL_CANDIDATES = 12;
const LABEL_COLLISION_MARGIN = 8;
const ROBUST_SPREAD_POINTS = 40;
const ROBUST_INNER_LIMIT = 0.86;
const ROBUST_OUTER_LIMIT = 0.98;
const ROBUST_OUTLIER_RATIO = 1.35;

// WO-VIZ3D-04 selected primary-chain highlighting thresholds.
const PRIMARY_CHAIN_MAX_NODES = 9;
const PRIMARY_CHAIN_MAX_HOPS = 4;
const PRIMARY_CHAIN_DIM_NODE_ALPHA = 0.16;

// WO-VIZ3D-04 deeper 3D camera magnification and node-size safety caps.
const CAMERA_MIN_DISTANCE = 0.35;
const CAMERA_MAX_DISTANCE = 10.0;
const CAMERA_NEAR_CLIP = 0.08;
const CAMERA_PAN_LIMIT = 3.5;
const NODE_MAX_RADIUS = 18;

// WO-VIZ3D-05B heroic observatory framing.  A closer default distance lets the
// star cloud fill roughly 72% of the canvas without clipping the orbit cube.
const CAMERA_DEFAULT_DISTANCE = 2.55;
const NEBULA_HUE_MIN = 188;
const NEBULA_HUE_MAX = 348;
const BACKDROP_STAR_COUNT = 55;

const FALLBACK_CATALOG = [
  ['semantic_pc1', '语义主轴 1', '语义1', '主成分', 'continuous'],
  ['semantic_pc2', '语义主轴 2', '语义2', '主成分', 'continuous'],
  ['semantic_pc3', '语义主轴 3', '语义3', '主成分', 'continuous'],
  ['time_created', '创建时间轴', '创建', '天', 'continuous'],
  ['time_updated', '更新时间轴', '更新', '天', 'continuous'],
  ['age_days', '记忆龄期', '龄期', '天', 'continuous'],
  ['importance', '重要度权重', '重要度', '0-1', 'continuous'],
  ['decay', '时间衰减系数', '衰减', '0-1', 'continuous'],
  ['activation', '综合活跃度', '活跃', '0-1', 'continuous'],
  ['query_similarity', '查询相关性', '相关', '0-1', 'continuous'],
  ['association_degree', '关联度 (一跳边数)', '关联', '条', 'continuous'],
  ['token_count', 'Token 占用量', 'Token', 'tokens', 'continuous'],
  ['content_length', '文本字数', '字数', '字', 'continuous'],
  ['kind_layer', '记忆类型层级', '类型层', '级', 'categorical'],
  ['version_depth', '修订版本深度', '版本', '版', 'continuous'],
  ['confidence_tier', '证据/授权层级', '证据', '0-1', 'categorical'],
  ['topic_cluster', '主题簇编号', '主题', '簇', 'categorical'],
].map(function (row) {
  return {
    id: row[0],
    label: row[1],
    short_label: row[2],
    unit: row[3],
    kind: row[4],
    description: row[1],
  };
});

const FALLBACK_PRESETS = [
  {
    id: 'semantic_galaxy', label: '语义星图', short_label: '语义星图',
    description: '三轴语义主成分 · 类型着色 · 重要度大小',
    x_axis: 'semantic_pc1', y_axis: 'semantic_pc2', z_axis: 'semantic_pc3',
    color_by: 'kind', size_by: 'importance',
  },
  {
    id: 'spacetime_decay', label: '时空衰减场', short_label: '时空衰减',
    description: '创建时间 · 语义主轴 · 综合活跃度',
    x_axis: 'time_created', y_axis: 'semantic_pc1', z_axis: 'activation',
    color_by: 'kind', size_by: 'association_degree',
  },
  {
    id: 'recall_radar', label: '检索雷达', short_label: '检索雷达',
    description: '查询相关性 · 重要度 · 衰减',
    x_axis: 'query_similarity', y_axis: 'importance', z_axis: 'decay',
    color_by: 'confidence_tier', size_by: 'token_count',
  },
  {
    id: 'knowledge_evolution', label: '知识演进', short_label: '知识演进',
    description: '类型层级 · 版本深度 · 关联度',
    x_axis: 'kind_layer', y_axis: 'version_depth', z_axis: 'association_degree',
    color_by: 'topic_cluster', size_by: 'importance',
  },
];

const KIND_META = {
  persona: { label: '人格', light: '#7a5aa8', dark: '#c8b6e4' },
  user_profile: { label: '用户画像', light: '#2b6fae', dark: '#79b8ef' },
  episode: { label: '事件', light: '#2f8f71', dark: '#66c9a8' },
  transient: { label: '瞬时', light: '#a8752f', dark: '#e2b26b' },
};

const CONFIDENCE_META = [
  [1.0, 'explicit · 1.0', '#2f8f71', '#66c9a8'],
  [0.8, 'auto_write · 0.8', '#2b6fae', '#79b8ef'],
  [0.5, 'inferred · 0.5', '#a8752f', '#e2b26b'],
  [0.2, 'disputed · 0.2', '#b4483f', '#ef8b82'],
];

const KIND_LAYER_META = [
  [3, 'persona · 3', '#7a5aa8', '#c8b6e4'],
  [2, 'user_profile · 2', '#2b6fae', '#79b8ef'],
  [1, 'episode · 1', '#2f8f71', '#66c9a8'],
  [0, 'transient · 0', '#a8752f', '#e2b26b'],
];

const CATEGORICAL_PALETTE = ['#4b7bec', '#2f8f71', '#a8752f', '#b4483f', '#7a5aa8', '#2b6fae', '#7d8a2f', '#b0568a'];

// WO-VIZ3D-05B cosmic jewel palettes.  Categorical dimensions now read as
// luminous observatory stars in dark mode and as saturated ink in light mode.
const COSMIC_DARK_PALETTE = ['#38bdf8', '#a78bfa', '#34d399', '#fbbf24', '#fb7185', '#60a5fa', '#2dd4bf', '#f472b6'];
const COSMIC_LIGHT_PALETTE = ['#0284c7', '#7c3aed', '#059669', '#d97706', '#e11d48', '#2563eb', '#0d9488', '#db2777'];

const instances = new WeakMap();
let activeController = null;

function el(tag, className) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  return node;
}

function textEl(tag, className, value) {
  const node = el(tag, className);
  node.textContent = value == null ? '' : String(value);
  return node;
}

function clearNode(node) {
  while (node.firstChild) node.removeChild(node.firstChild);
}

function clamp(value, low, high) {
  return value < low ? low : value > high ? high : value;
}

function easeCubic(value) {
  if (value <= 0) return 0;
  if (value >= 1) return 1;
  return value < 0.5
    ? 4 * value * value * value
    : 1 - Math.pow(-2 * value + 2, 3) / 2;
}

function finite(value, fallback) {
  const number = Number(value);
  return Number.isFinite(number) ? number : fallback;
}

function clip(value, limit) {
  const raw = value == null ? '' : String(value);
  return raw.length <= limit ? raw : raw.slice(0, limit) + '…';
}

function formatNumber(value) {
  const number = Number(value);
  if (!Number.isFinite(number)) return '—';
  if (Math.abs(number) >= 1000) return number.toFixed(0);
  if (Math.abs(number) >= 10) return number.toFixed(2);
  return number.toFixed(3);
}

function prefersReducedMotion() {
  try {
    return window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  } catch (error) {
    return false;
  }
}

function hashString(value) {
  const raw = String(value);
  let hash = 2166136261;
  for (let index = 0; index < raw.length; index += 1) {
    hash ^= raw.charCodeAt(index);
    hash = Math.imul(hash, 16777619);
  }
  return hash >>> 0;
}

function readStoredConfig() {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === 'object' ? parsed : null;
  } catch (error) {
    return null;
  }
}

function writeStoredConfig(value) {
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(value));
  } catch (error) {
    /* localStorage can be unavailable in sandboxed windows; customization still works. */
  }
}

function kindLabel(kind) {
  return KIND_META[kind] ? KIND_META[kind].label : String(kind || '未知');
}

function defaultSpec(key) {
  return {
    dimension: DEFAULT_DIMENSIONS[key],
    label: '',
    scale: 'linear',
    invert: false,
    weights: null,
    second: '',
    blend: 50,
  };
}

function normalizeWeights(raw) {
  if (!raw || typeof raw !== 'object') return null;
  const clean = {};
  Object.keys(raw).forEach(function (dimension) {
    const weight = Number(raw[dimension]);
    if (dimension && Number.isFinite(weight)) clean[dimension] = weight;
  });
  return Object.keys(clean).length ? clean : null;
}

function firstWeightKey(weights) {
  return weights ? Object.keys(weights)[0] || '' : '';
}

function sanitizeSpec(raw, key, catalogById) {
  const spec = defaultSpec(key);
  if (!raw || typeof raw !== 'object') return spec;
  if (typeof raw.dimension === 'string' && catalogById[raw.dimension]) {
    spec.dimension = raw.dimension;
  }
  if (typeof raw.label === 'string') spec.label = raw.label.slice(0, 48);
  if (raw.scale === 'log' || raw.scale === 'rank') spec.scale = raw.scale;
  spec.invert = raw.invert === true;
  const weights = normalizeWeights(raw.weights);
  if (weights) {
    Object.keys(weights).forEach(function (dimension) {
      if (!catalogById[dimension]) delete weights[dimension];
    });
  }
  if (weights && Object.keys(weights).length) {
    spec.weights = weights;
    const keys = Object.keys(weights);
    spec.dimension = catalogById[spec.dimension] ? spec.dimension : keys[0];
    const second = keys.find(function (dimension) { return dimension !== spec.dimension; });
    if (second) {
      spec.second = second;
      spec.blend = Math.round(clamp(weights[second], 0, 1) * 100);
    }
  }
  return spec;
}

function makeSpecFromServerAxis(axis, fallback) {
  const spec = defaultSpec(fallback.key);
  if (!axis || typeof axis !== 'object') return spec;
  const weights = normalizeWeights(axis.weights);
  const dimension = typeof axis.dimension === 'string' ? axis.dimension : '';
  spec.dimension = dimension || firstWeightKey(weights) || DEFAULT_DIMENSIONS[fallback.key];
  spec.label = axis.custom && typeof axis.label === 'string' ? axis.label.slice(0, 48) : '';
  spec.scale = axis.scale === 'log' || axis.scale === 'rank' ? axis.scale : 'linear';
  spec.invert = axis.invert === true;
  if (weights) {
    spec.weights = weights;
    const keys = Object.keys(weights);
    const second = keys.find(function (key) { return key !== spec.dimension; });
    if (second) {
      spec.second = second;
      spec.blend = Math.round(clamp(weights[second], 0, 1) * 100);
    }
  }
  return spec;
}

function applyScale(values, scale) {
  if (scale === 'log') {
    return values.map(function (value) {
      if (!Number.isFinite(value) || value === 0) return 0;
      return Math.sign(value) * Math.log1p(Math.abs(value));
    });
  }
  if (scale === 'rank') return rank01(values);
  return values.slice();
}

function rank01(values) {
  const count = values.length;
  if (!count) return [];
  if (count === 1) return [0];
  const order = values.map(function (value, index) { return [value, index]; });
  order.sort(function (left, right) { return left[0] - right[0] || left[1] - right[1]; });
  const ranks = new Array(count).fill(0);
  let index = 0;
  while (index < count) {
    let stop = index;
    while (stop + 1 < count && order[stop + 1][0] === order[index][0]) stop += 1;
    const average = (index + stop) / 2 / (count - 1);
    for (let position = index; position <= stop; position += 1) {
      ranks[order[position][1]] = average;
    }
    index = stop + 1;
  }
  return ranks;
}

function normalizeSigned(values) {
  if (!values.length) return [];
  let low = Infinity;
  let high = -Infinity;
  values.forEach(function (value) {
    if (value < low) low = value;
    if (value > high) high = value;
  });
  if (!Number.isFinite(low) || !Number.isFinite(high) || high - low <= 1e-12) {
    return values.map(function () { return 0; });
  }
  const span = high - low;
  return values.map(function (value) { return 2 * ((value - low) / span) - 1; });
}

function percentileSorted(sortedValues, ratio) {
  const count = sortedValues.length;
  if (!count) return 0;
  if (count === 1) return sortedValues[0];
  const position = (count - 1) * clamp(ratio, 0, 1);
  const lower = Math.floor(position);
  const upper = Math.ceil(position);
  if (lower === upper) return sortedValues[lower];
  const weight = position - lower;
  return sortedValues[lower] * (1 - weight) + sortedValues[upper] * weight;
}

// Linear axes with a few extreme outliers otherwise compress the central 96%
// of nodes.  Map the 2nd..98th percentile band onto [-0.86, 0.86] and let only
// the outer 2% tails approach [-0.98, 0.98] through a smooth tanh compression.
function robustLinearSpread(values) {
  const sortedValues = values
    .filter(function (value) { return Number.isFinite(value); })
    .sort(function (left, right) { return left - right; });
  if (sortedValues.length < 2) return normalizeSigned(values);
  const p02 = percentileSorted(sortedValues, 0.02);
  const p98 = percentileSorted(sortedValues, 0.98);
  const percentileSpan = p98 - p02;
  const fullSpan = sortedValues[sortedValues.length - 1] - sortedValues[0];
  if (!(percentileSpan > 1e-12) || !(fullSpan > ROBUST_OUTLIER_RATIO * percentileSpan)) {
    return normalizeSigned(values);
  }
  const center = (p02 + p98) / 2;
  const half = percentileSpan / 2;
  const tailRange = ROBUST_OUTER_LIMIT - ROBUST_INNER_LIMIT;
  return values.map(function (value) {
    const position = (value - center) / half;
    if (position >= -1 && position <= 1) return position * ROBUST_INNER_LIMIT;
    const direction = position < 0 ? -1 : 1;
    const compressed = Math.tanh((Math.abs(position) - 1) * 1.35);
    return direction * (ROBUST_INNER_LIMIT + tailRange * compressed);
  });
}

function readTheme() {
  const styles = getComputedStyle(document.documentElement);
  const pick = function (name, fallback) {
    const value = styles.getPropertyValue(name);
    return value && value.trim() ? value.trim() : fallback;
  };
  const dark = document.documentElement.classList.contains('dark');
  return {
    dark: dark,
    text: pick('--text', dark ? '#EFECE5' : '#1F2329'),
    muted: pick('--muted', dark ? '#9C9588' : '#67635B'),
    accent: pick('--accent', dark ? '#F0CB69' : '#2B5C9E'),
    line: pick('--line', dark ? 'rgba(240,203,105,0.16)' : 'rgba(43,92,158,0.16)'),
    panel: pick('--surface', dark ? 'rgba(16,20,26,0.42)' : 'rgba(255,255,255,0.42)'),
    glass: pick('--glass-card', dark ? 'rgba(18,22,30,0.38)' : 'rgba(255,255,255,0.36)'),
    axisX: dark ? '#ef8b82' : '#c3443b',
    axisY: dark ? '#66c9a8' : '#2f8f71',
    axisZ: dark ? '#79b8ef' : '#2b6fae',
  };
}

function selectionColor(theme) {
  return theme.dark ? '#FFF4D2' : '#FFFFFF';
}

function kindColor(kind, theme) {
  const meta = KIND_META[kind] || KIND_META.transient;
  return theme.dark ? meta.dark : meta.light;
}

function categoricalColor(value, dimension, theme) {
  const palette = theme.dark ? COSMIC_DARK_PALETTE : COSMIC_LIGHT_PALETTE;
  if (dimension === 'confidence_tier') {
    const numeric = Number(value);
    for (let index = 0; index < CONFIDENCE_META.length; index += 1) {
      if (Math.abs(CONFIDENCE_META[index][0] - numeric) < 1e-9) {
        return theme.dark ? CONFIDENCE_META[index][3] : CONFIDENCE_META[index][2];
      }
    }
    return palette[hashString(String(value)) % palette.length];
  }
  if (dimension === 'kind_layer') {
    const numeric = Number(value);
    for (let index = 0; index < KIND_LAYER_META.length; index += 1) {
      if (KIND_LAYER_META[index][0] === numeric) {
        return theme.dark ? KIND_LAYER_META[index][3] : KIND_LAYER_META[index][2];
      }
    }
    return palette[hashString(String(value)) % palette.length];
  }
  return palette[hashString(String(value)) % palette.length];
}

// The largest lexical topic bucket.  When one cluster owns >=85% of a cloud
// with 20+ nodes, flat categorical paint reads as a single dull color; the
// dominant bucket is instead rendered as a semantic nebula.
function computeDominantCluster(points) {
  const buckets = new Map();
  let total = 0;
  (points || []).forEach(function (point) {
    const cluster = point && point.metrics ? point.metrics.topic_cluster : null;
    if (cluster == null || cluster === '') return;
    const value = String(cluster);
    buckets.set(value, (buckets.get(value) || 0) + 1);
    total += 1;
  });
  let dominantValue = null;
  let dominantCount = 0;
  buckets.forEach(function (amount, value) {
    if (amount > dominantCount) {
      dominantCount = amount;
      dominantValue = value;
    }
  });
  return { value: dominantValue, ratio: total > 0 ? dominantCount / total : 0 };
}

function dominantNebulaActive(state) {
  return Boolean(
    state.colorBy === 'topic_cluster' &&
    state.points.length >= 20 &&
    state.dominantCluster &&
    state.dominantCluster.ratio >= 0.85
  );
}

// Deterministic 3D semantic orientation mapped onto an observatory nebula hue
// arc: electric cyan -> sapphire -> amethyst -> rose-coral -> warm gold.
function semanticNebulaColor(point, theme) {
  const metrics = (point && point.metrics) || {};
  const pc1 = finite(metrics.semantic_pc1, 0);
  const pc2 = finite(metrics.semantic_pc2, 0);
  const pc3 = finite(metrics.semantic_pc3, 0);
  const angle = (Math.atan2(pc2, pc1) + Math.PI) / (Math.PI * 2);
  const modulation = clamp(pc3, -1, 1) * 0.06;
  const hue = clamp(
    NEBULA_HUE_MIN + clamp(angle + modulation, 0, 1) * (NEBULA_HUE_MAX - NEBULA_HUE_MIN),
    NEBULA_HUE_MIN,
    NEBULA_HUE_MAX
  );
  return theme.dark
    ? 'hsl(' + hue.toFixed(1) + ' 80% 66%)'
    : 'hsl(' + hue.toFixed(1) + ' 72% 44%)';
}

function nebulaGradientCss(theme) {
  const stops = [188, 228, 268, 308, 348].map(function (hue) {
    return theme.dark
      ? 'hsl(' + hue + ' 80% 66%)'
      : 'hsl(' + hue + ' 72% 44%)';
  });
  return 'linear-gradient(90deg, ' + stops.join(', ') + ')';
}

function numericColor(normalized, theme) {
  const value = clamp(finite(normalized, 0), 0, 1);
  const hue = 205 - 160 * value;
  return theme.dark
    ? 'hsl(' + hue.toFixed(1) + ' 72% 62%)'
    : 'hsl(' + hue.toFixed(1) + ' 66% 46%)';
}

function buildShell(controller) {
  const panel = el('section', 'viz3d-panel');
  panel.setAttribute('aria-label', '三维记忆空间');

  const head = el('header', 'viz3d-head');
  const copy = el('div', 'viz3d-head-copy');
  copy.append(
    textEl('h3', 'viz3d-title', '三维记忆空间'),
    textEl('p', 'viz3d-subtitle', '自由定义 X / Y / Z 坐标含义，拖拽旋转，滚轮缩放。')
  );
  const meta = el('div', 'viz3d-head-meta');
  const badge = textEl('span', 'viz3d-projection-badge', '等待数据');
  const status = textEl('span', 'viz3d-status', '正在载入三维坐标…');
  status.setAttribute('role', 'status');
  status.setAttribute('aria-live', 'polite');
  meta.append(badge, status);
  head.append(copy, meta);

  const layout = el('div', 'viz3d-layout');
  const controls = el('aside', 'viz3d-controls');
  controls.setAttribute('aria-label', '坐标含义与显示设置');

  const presetBlock = el('section', 'viz3d-block');
  presetBlock.append(textEl('h4', 'viz3d-block-title', '预设视图'));
  const presetRow = el('div', 'viz3d-presets');
  presetRow.setAttribute('role', 'group');
  presetRow.setAttribute('aria-label', '预设视图');
  presetBlock.append(presetRow);

  const axisBlock = el('section', 'viz3d-block');
  axisBlock.append(textEl('h4', 'viz3d-block-title', '坐标与颜色'));
  const fieldGrid = el('div', 'viz3d-field-grid');
  const selects = { x: null, y: null, z: null, color: null, size: null };
  const selectMeta = [
    ['x', 'X 轴含义'],
    ['y', 'Y 轴含义'],
    ['z', 'Z 轴含义'],
    ['color', '颜色维度'],
    ['size', '大小维度'],
  ];
  selectMeta.forEach(function (entry) {
    const field = el('label', 'viz3d-field');
    const select = el('select', 'viz3d-select');
    select.setAttribute('aria-label', entry[1]);
    field.append(textEl('span', 'viz3d-field-label', entry[1]), select);
    fieldGrid.append(field);
    selects[entry[0]] = select;
  });
  axisBlock.append(fieldGrid);

  const custom = el('details', 'viz3d-custom');
  custom.append(textEl('summary', 'viz3d-custom-summary', '自定义坐标轴公式与名称'));
  const customBody = el('div', 'viz3d-custom-body');
  const editors = { x: null, y: null, z: null };
  const editorControls = { x: null, y: null, z: null };
  AXIS_KEYS.forEach(function (key) {
    const fieldset = el('fieldset', 'viz3d-custom-axis');
    fieldset.append(textEl('legend', 'viz3d-custom-legend', AXIS_CAPTIONS[key]));
    const labelInput = el('input', 'viz3d-input');
    labelInput.type = 'text';
    labelInput.maxLength = 48;
    labelInput.placeholder = '自定义轴名称（最多 48 字）';
    labelInput.setAttribute('aria-label', AXIS_CAPTIONS[key] + ' 自定义名称');
    const scaleRow = el('label', 'viz3d-mini-field');
    const scaleSelect = el('select', 'viz3d-select');
    SCALE_OPTIONS.forEach(function (option) {
      const node = el('option');
      node.value = option[0];
      node.textContent = option[1];
      scaleSelect.append(node);
    });
    scaleSelect.setAttribute('aria-label', AXIS_CAPTIONS[key] + ' 缩放方式');
    scaleRow.append(textEl('span', 'viz3d-mini-label', '缩放'), scaleSelect);
    const invertRow = el('label', 'viz3d-check');
    const invertInput = el('input');
    invertInput.type = 'checkbox';
    invertRow.append(invertInput, textEl('span', null, '反向'));
    const blendRow = el('label', 'viz3d-mini-field');
    const blendSelect = el('select', 'viz3d-select');
    blendSelect.setAttribute('aria-label', AXIS_CAPTIONS[key] + ' 混合维度');
    const blendWeightRow = el('label', 'viz3d-blend');
    const blendRange = el('input', 'viz3d-range');
    blendRange.type = 'range';
    blendRange.min = '0';
    blendRange.max = '100';
    blendRange.step = '1';
    blendRange.value = '50';
    blendRange.setAttribute('aria-label', AXIS_CAPTIONS[key] + ' 混合权重');
    const blendOutput = textEl('span', 'viz3d-range-value', '50%');
    blendWeightRow.append(blendRange, blendOutput);
    blendRow.append(textEl('span', 'viz3d-mini-label', '混合'), blendSelect);
    fieldset.append(labelInput, scaleRow, invertRow, blendRow, blendWeightRow);
    customBody.append(fieldset);
    editors[key] = {
      fieldset: fieldset,
      label: labelInput,
      scale: scaleSelect,
      invert: invertInput,
      blend: blendSelect,
      range: blendRange,
      output: blendOutput,
    };
  });
  const resetRow = el('div', 'viz3d-custom-actions');
  const resetButton = textEl('button', 'viz3d-button viz3d-button-ghost', '恢复默认坐标');
  resetButton.type = 'button';
  resetRow.append(resetButton);
  customBody.append(resetRow);
  custom.append(customBody);
  axisBlock.append(custom);

  const queryBlock = el('section', 'viz3d-block');
  queryBlock.append(textEl('h4', 'viz3d-block-title', '三维检索'));
  const queryForm = el('form', 'viz3d-query');
  const queryInput = el('input', 'viz3d-input viz3d-query-input');
  queryInput.type = 'search';
  queryInput.placeholder = '在三维空间中检索高亮…';
  queryInput.setAttribute('aria-label', '在三维空间中检索高亮');
  const queryButton = textEl('button', 'viz3d-button viz3d-query-button', '检索');
  queryButton.type = 'submit';
  queryForm.append(queryInput, queryButton);
  queryBlock.append(queryForm, textEl('p', 'viz3d-query-note', '相关性来自查询向量余弦与 BM25 / 精确词法融合。'));

  const toggleBlock = el('section', 'viz3d-block');
  toggleBlock.append(textEl('h4', 'viz3d-block-title', '显示'));
  const toggleRow = el('div', 'viz3d-toggles');
  const toggles = {};
  [
    ['grid', '网格 / 坐标轴', true],
    ['edges', '1-hop 关联连线', true],
    ['semanticEdges', '语义相似连线', true],
    ['labels', '节点文字标签', true],
    ['orbit', '自动旋转', false],
  ].forEach(function (entry) {
    const label = el('label', 'viz3d-check viz3d-check-chip');
    const input = el('input');
    input.type = 'checkbox';
    input.checked = entry[2];
    input.setAttribute('data-viz3d-toggle', entry[0]);
    label.append(input, textEl('span', null, entry[1]));
    toggleRow.append(label);
    toggles[entry[0]] = input;
  });
  toggleBlock.append(toggleRow);

  const cameraBlock = el('section', 'viz3d-block');
  cameraBlock.append(textEl('h4', 'viz3d-block-title', '视角'));
  const cameraRow = el('div', 'viz3d-camera-row');
  const cameraButtons = {};
  [
    ['perspective', '透视'],
    ['top', 'XY 俯视'],
    ['front', 'XZ 正视'],
    ['side', 'YZ 侧视'],
    ['reset', '重置视角'],
  ].forEach(function (entry) {
    const button = textEl('button', 'viz3d-button viz3d-camera-button', entry[1]);
    button.type = 'button';
    button.setAttribute('data-camera', entry[0]);
    cameraRow.append(button);
    cameraButtons[entry[0]] = button;
  });
  const zoomRow = el('div', 'viz3d-zoom-row');
  const zoomOut = textEl('button', 'viz3d-button viz3d-zoom', '−');
  zoomOut.type = 'button';
  zoomOut.setAttribute('aria-label', '缩小');
  const zoomIn = textEl('button', 'viz3d-button viz3d-zoom', '+');
  zoomIn.type = 'button';
  zoomIn.setAttribute('aria-label', '放大');
  zoomRow.append(zoomOut, zoomIn);
  cameraBlock.append(cameraRow, zoomRow);

  const legend = el('div', 'viz3d-legend');
  legend.setAttribute('aria-label', '图例');

  controls.append(presetBlock, axisBlock, queryBlock, toggleBlock, cameraBlock, legend);

  const stage = el('div', 'viz3d-stage');
  const canvas = el('canvas', 'viz3d-canvas');
  canvas.tabIndex = 0;
  canvas.setAttribute('role', 'img');
  canvas.setAttribute('aria-label', '三维记忆坐标视图，拖拽旋转，滚轮缩放');
  const tooltip = el('div', 'viz3d-tooltip');
  tooltip.hidden = true;
  tooltip.setAttribute('role', 'tooltip');
  const empty = el('div', 'viz3d-empty');
  empty.hidden = true;
  const hint = textEl('p', 'viz3d-hint', '拖拽旋转 · Shift+拖拽 / 右键拖拽平移 · 滚轮或 +/− 缩放');
  stage.append(canvas, tooltip, empty, hint);

  const inspector = el('aside', 'viz3d-inspector');
  inspector.setAttribute('aria-label', '选中记忆详情');
  const inspectorHead = el('header', 'viz3d-inspector-head');
  inspectorHead.append(textEl('h4', 'viz3d-inspector-heading', '节点详情'));
  const inspectorBody = el('div', 'viz3d-inspector-body');
  inspector.append(inspectorHead, inspectorBody);

  layout.append(controls, stage, inspector);
  panel.append(head, layout);
  return {
    panel: panel,
    badge: badge,
    status: status,
    presetRow: presetRow,
    selects: selects,
    editors: editors,
    editorControls: editorControls,
    resetButton: resetButton,
    queryForm: queryForm,
    queryInput: queryInput,
    queryButton: queryButton,
    toggles: toggles,
    cameraRow: cameraRow,
    cameraButtons: cameraButtons,
    zoomIn: zoomIn,
    zoomOut: zoomOut,
    legend: legend,
    stage: stage,
    canvas: canvas,
    tooltip: tooltip,
    empty: empty,
    hint: hint,
    inspector: inspector,
    inspectorBody: inspectorBody,
  };
}

export function mountMemorySpace3D(root, options) {
  const target = typeof root === 'string' ? document.querySelector(root) : root;
  if (!target || target.nodeType !== 1) {
    throw new Error('mountMemorySpace3D(root): root must be an element or selector');
  }
  const previous = instances.get(target);
  if (previous) previous.destroy();

  const settings = options && typeof options === 'object' ? Object.assign({}, options) : {};
  const shell = buildShell();
  const state = {
    root: target,
    options: settings,
    shell: shell,
    data: null,
    points: [],
    dominantCluster: { value: null, ratio: 0 },
    edges: [],
    semanticEdges: [],
    catalog: FALLBACK_CATALOG.slice(),
    catalogById: {},
    presets: FALLBACK_PRESETS.slice(),
    specs: { x: defaultSpec('x'), y: defaultSpec('y'), z: defaultSpec('z') },
    colorBy: 'kind',
    userChoseColor: false,
    sizeBy: 'importance',
    query: '',
    localQuery: '',
    queryHits: new Set(),
    selectedId: null,
    hoveredId: null,
    neighborIds: new Set(),
    semanticNeighborIds: new Set(),
    adjacency: new Map(),
    semanticAdjacency: new Map(),
    primaryChain: { ids: [], nodeSet: new Set(), edgeKeys: new Set() },
    display: new Map(),
    axisRaw: new Map(),
    screenNodes: [],
    sizeConstant: false,
    morph: null,
    camera: { yaw: -0.56, pitch: 0.30, distance: CAMERA_DEFAULT_DISTANCE, panX: 0, panY: 0 },
    cameraTween: null,
    drag: null,
    width: 0,
    height: 0,
    dpr: 1,
    ctx: null,
    theme: null,
    showGrid: true,
    showEdges: true,
    showSemanticEdges: true,
    showLabels: true,
    autoOrbit: false,
    raf: 0,
    destroyed: false,
    loading: false,
    abort: null,
    queryTimer: 0,
    saveTimer: 0,
    wroteConfig: false,
    themeObserver: null,
    resizeObserver: null,
    disposers: [],
    activePreset: 'semantic_galaxy',
  };
  shell.canvas.width = 1;
  shell.canvas.height = 1;
  state.ctx = shell.canvas.getContext('2d');
  state.theme = readTheme();

  const controller = {
    root: target,
    state: state,
    refresh: function (refreshOptions) { return refresh(state, refreshOptions); },
    destroy: function () { destroy(state); },
    applyPreset: function (identifier) { applyPreset(state, identifier); },
    select: function (identifier) { selectPoint(state, identifier); },
  };
  instances.set(target, controller);
  activeController = controller;

  FALLBACK_CATALOG.forEach(function (item) { state.catalogById[item.id] = item; });

  // Hydrate saved custom axis configuration before the first render/fetch.
  const stored = readStoredConfig();
  if (stored) {
    state.specs.x = sanitizeSpec(stored.x, 'x', state.catalogById);
    state.specs.y = sanitizeSpec(stored.y, 'y', state.catalogById);
    state.specs.z = sanitizeSpec(stored.z, 'z', state.catalogById);
    if (stored.colorBy === 'kind' || state.catalogById[stored.colorBy]) {
      state.colorBy = String(stored.colorBy);
      state.userChoseColor = stored.colorBy !== 'kind';
    }
    if (state.catalogById[stored.sizeBy]) state.sizeBy = String(stored.sizeBy);
    state.showGrid = stored.showGrid !== false;
    state.showEdges = stored.showEdges !== false;
    state.showSemanticEdges = stored.showSemanticEdges !== false;
    state.showLabels = stored.showLabels !== false;
    state.autoOrbit = stored.autoOrbit === true;
  }
  if (settings.autoOrbit === true) state.autoOrbit = true;
  if (settings.colorBy) {
    state.colorBy = String(settings.colorBy);
    if (state.colorBy !== 'kind') state.userChoseColor = true;
  }
  if (settings.sizeBy) state.sizeBy = String(settings.sizeBy);

  target.append(shell.panel);
  buildSelectOptions(state);
  bindEvents(controller);
  syncControls(state);
  resizeCanvas(state);
  requestRender(state);

  if (settings.initialData) {
    try {
      applyData(state, settings.initialData, { animate: false });
    } catch (error) {
      setStatus(state, (error && error.message) || '初始三维数据格式无效。', 'error');
      state.shell.empty.hidden = false;
      state.shell.empty.textContent = '初始三维数据格式无效。';
      requestRender(state);
    }
  } else if (typeof settings.loader === 'function' || settings.autoLoad !== false) {
    refresh(state, { initial: true });
  } else {
    setStatus(state, '等待三维数据。');
  }
  return controller;
}

export function refreshMemorySpace3D() {
  if (!activeController || activeController.state.destroyed) return Promise.resolve(null);
  return activeController.refresh();
}

function buildSelectOptions(state) {
  const shell = state.shell;
  const catalog = state.catalog;
  const fill = function (select, includeKind) {
    clearNode(select);
    if (includeKind) {
      const kindOption = el('option');
      kindOption.value = 'kind';
      kindOption.textContent = '记忆类型';
      select.append(kindOption);
    }
    catalog.forEach(function (item) {
      const option = el('option');
      option.value = item.id;
      option.textContent = item.label;
      select.append(option);
    });
  };
  fill(shell.selects.x, false);
  fill(shell.selects.y, false);
  fill(shell.selects.z, false);
  fill(shell.selects.color, true);
  fill(shell.selects.size, false);
  AXIS_KEYS.forEach(function (key) {
    const select = shell.editors[key].blend;
    clearNode(select);
    const none = el('option');
    none.value = '';
    none.textContent = '不混合';
    select.append(none);
    catalog.forEach(function (item) {
      const option = el('option');
      option.value = item.id;
      option.textContent = item.short_label || item.label;
      select.append(option);
    });
  });
}

function bindEvents(controller) {
  const state = controller.state;
  const shell = state.shell;
  const add = function (node, event, handler, options) {
    node.addEventListener(event, handler, options);
    state.disposers.push(function () { node.removeEventListener(event, handler, options); });
  };

  shell.presetRow.addEventListener('click', function (event) {
    const button = event.target.closest('button[data-preset]');
    if (!button) return;
    applyPreset(state, button.getAttribute('data-preset'));
  });

  AXIS_KEYS.forEach(function (key) {
    shell.selects[key].addEventListener('change', function () {
      const spec = state.specs[key];
      spec.dimension = shell.selects[key].value;
      spec.weights = null;
      spec.label = '';
      spec.second = '';
      spec.blend = 50;
      syncCustomControls(state);
      applyLocalAxes(state, { save: true });
    });
    const editor = shell.editors[key];
    editor.label.addEventListener('input', function () {
      state.specs[key].label = editor.label.value.slice(0, 48);
      scheduleSave(state);
      applyLocalAxes(state, { save: false });
    });
    editor.scale.addEventListener('change', function () {
      state.specs[key].scale = editor.scale.value;
      applyLocalAxes(state, { save: true });
    });
    editor.invert.addEventListener('change', function () {
      state.specs[key].invert = editor.invert.checked;
      applyLocalAxes(state, { save: true });
    });
    editor.blend.addEventListener('change', function () {
      const spec = state.specs[key];
      spec.second = editor.blend.value;
      rebuildWeights(spec);
      syncBlendControls(state, key);
      applyLocalAxes(state, { save: true });
    });
    editor.range.addEventListener('input', function () {
      const spec = state.specs[key];
      spec.blend = clamp(Number(editor.range.value), 0, 100);
      rebuildWeights(spec);
      editor.output.textContent = spec.blend + '%';
      scheduleSave(state);
      applyLocalAxes(state, { save: false });
    });
  });

  shell.selects.color.addEventListener('change', function () {
    state.colorBy = shell.selects.color.value;
    state.userChoseColor = true;
    renderLegend(state);
    scheduleSave(state);
    requestRender(state);
    syncPresetState(state);
  });
  shell.selects.size.addEventListener('change', function () {
    state.sizeBy = shell.selects.size.value;
    updateSizeConstant(state);
    renderLegend(state);
    scheduleSave(state);
    requestRender(state);
    syncPresetState(state);
  });
  shell.resetButton.addEventListener('click', function () {
    state.specs.x = defaultSpec('x');
    state.specs.y = defaultSpec('y');
    state.specs.z = defaultSpec('z');
    state.colorBy = 'kind';
    state.userChoseColor = false;
    state.sizeBy = 'importance';
    state.activePreset = 'semantic_galaxy';
    updateSizeConstant(state);
    syncControls(state);
    applyLocalAxes(state, { save: true });
  });

  shell.toggles.grid.addEventListener('change', function () {
    state.showGrid = shell.toggles.grid.checked;
    scheduleSave(state);
    requestRender(state);
  });
  shell.toggles.edges.addEventListener('change', function () {
    state.showEdges = shell.toggles.edges.checked;
    scheduleSave(state);
    requestRender(state);
  });
  shell.toggles.semanticEdges.addEventListener('change', function () {
    state.showSemanticEdges = shell.toggles.semanticEdges.checked;
    scheduleSave(state);
    requestRender(state);
  });
  shell.toggles.labels.addEventListener('change', function () {
    state.showLabels = shell.toggles.labels.checked;
    scheduleSave(state);
    requestRender(state);
  });
  shell.toggles.orbit.addEventListener('change', function () {
    state.autoOrbit = shell.toggles.orbit.checked;
    scheduleSave(state);
    if (state.autoOrbit) scheduleFrame(state);
  });

  shell.queryForm.addEventListener('submit', function (event) {
    event.preventDefault();
    clearTimeout(state.queryTimer);
    const value = shell.queryInput.value.trim();
    state.localQuery = value;
    refresh(state, { query: value });
  });
  shell.queryInput.addEventListener('input', function () {
    clearTimeout(state.queryTimer);
    state.queryTimer = window.setTimeout(function () {
      const value = shell.queryInput.value.trim();
      state.localQuery = value;
      refresh(state, { query: value });
    }, 420);
  });

  shell.cameraRow.addEventListener('click', function (event) {
    const button = event.target.closest('button[data-camera]');
    if (!button) return;
    setCameraView(state, button.getAttribute('data-camera'));
  });
  shell.zoomIn.addEventListener('click', function () {
    state.camera.distance = clamp(
      state.camera.distance * 0.82, CAMERA_MIN_DISTANCE, CAMERA_MAX_DISTANCE
    );
    requestRender(state);
  });
  shell.zoomOut.addEventListener('click', function () {
    state.camera.distance = clamp(
      state.camera.distance * 1.22, CAMERA_MIN_DISTANCE, CAMERA_MAX_DISTANCE
    );
    requestRender(state);
  });

  const canvas = shell.canvas;
  add(canvas, 'pointerdown', function (event) { onPointerDown(state, event); });
  add(canvas, 'pointermove', function (event) { onPointerMove(state, event); });
  add(canvas, 'pointerup', function (event) { onPointerUp(state, event); });
  add(canvas, 'pointercancel', function (event) { onPointerUp(state, event); });
  add(canvas, 'pointerleave', function () {
    if (state.drag) return;
    state.hoveredId = null;
    hideTooltip(state);
    requestRender(state);
  });
  add(canvas, 'wheel', function (event) {
    event.preventDefault();
    const factor = Math.exp(event.deltaY * 0.0014);
    state.camera.distance = clamp(
      state.camera.distance * factor, CAMERA_MIN_DISTANCE, CAMERA_MAX_DISTANCE
    );
    requestRender(state);
  }, { passive: false });
  add(canvas, 'contextmenu', function (event) { event.preventDefault(); });
  add(canvas, 'keydown', function (event) {
    if (event.key === '+' || event.key === '=') {
      event.preventDefault();
      state.camera.distance = clamp(
        state.camera.distance * 0.82, CAMERA_MIN_DISTANCE, CAMERA_MAX_DISTANCE
      );
      requestRender(state);
    } else if (event.key === '-' || event.key === '_') {
      event.preventDefault();
      state.camera.distance = clamp(
        state.camera.distance * 1.22, CAMERA_MIN_DISTANCE, CAMERA_MAX_DISTANCE
      );
      requestRender(state);
    } else if (event.key === 'r' || event.key === 'R') {
      event.preventDefault();
      setCameraView(state, 'reset');
    } else if (event.key === 'Escape') {
      selectPoint(state, null);
    }
  });

  add(shell.inspectorBody, 'click', function (event) {
    const chip = event.target.closest('button[data-memory-id]');
    if (chip) {
      selectPoint(state, Number(chip.getAttribute('data-memory-id')));
      return;
    }
    const open = event.target.closest('button[data-open-memory]');
    if (open && state.selectedId) {
      document.dispatchEvent(
        new CustomEvent('dsh-viz3d-open-memory', {
          detail: { memoryId: state.selectedId },
        })
      );
    }
  });

  if (typeof ResizeObserver === 'function') {
    state.resizeObserver = new ResizeObserver(function () { resizeCanvas(state); });
    state.resizeObserver.observe(shell.stage);
  } else {
    add(window, 'resize', function () { resizeCanvas(state); });
  }
  if (typeof MutationObserver === 'function') {
    state.themeObserver = new MutationObserver(function () {
      state.theme = readTheme();
      renderLegend(state);
      renderInspector(state);
      requestRender(state);
    });
    state.themeObserver.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ['class', 'data-theme'],
    });
  }
  add(document, 'visibilitychange', function () {
    if (!document.hidden && state.autoOrbit) scheduleFrame(state);
  });
}

function rebuildWeights(spec) {
  if (!spec.second || spec.second === spec.dimension) {
    spec.weights = null;
    return;
  }
  const weight = clamp(spec.blend, 0, 100) / 100;
  if (weight <= 0) {
    spec.weights = { [spec.dimension]: 1 };
    return;
  }
  spec.weights = {};
  spec.weights[spec.dimension] = 1 - weight;
  spec.weights[spec.second] = weight;
}

function syncBlendControls(state, key) {
  const spec = state.specs[key];
  const editor = state.shell.editors[key];
  editor.range.value = String(spec.blend);
  editor.output.textContent = spec.blend + '%';
  editor.range.disabled = !spec.second;
}

function syncCustomControls(state) {
  AXIS_KEYS.forEach(function (key) {
    const spec = state.specs[key];
    const editor = state.shell.editors[key];
    editor.label.value = spec.label || '';
    editor.scale.value = spec.scale;
    editor.invert.checked = spec.invert === true;
    const weights = spec.weights;
    if (weights && Object.keys(weights).length > 1) {
      const keys = Object.keys(weights);
      const second = keys.find(function (dimension) { return dimension !== spec.dimension; }) || '';
      spec.second = second;
      if (second) spec.blend = Math.round(clamp(weights[second], 0, 1) * 100);
    } else {
      spec.second = '';
    }
    editor.blend.value = spec.second || '';
    syncBlendControls(state, key);
  });
}

function syncControls(state) {
  const shell = state.shell;
  shell.selects.x.value = state.specs.x.dimension;
  shell.selects.y.value = state.specs.y.dimension;
  shell.selects.z.value = state.specs.z.dimension;
  shell.selects.color.value = state.colorBy;
  shell.selects.size.value = state.sizeBy;
  shell.toggles.grid.checked = state.showGrid;
  shell.toggles.edges.checked = state.showEdges;
  shell.toggles.semanticEdges.checked = state.showSemanticEdges;
  shell.toggles.labels.checked = state.showLabels;
  shell.toggles.orbit.checked = state.autoOrbit;
  syncCustomControls(state);
  syncPresetState(state);
  renderLegend(state);
}

function renderPresetButtons(state) {
  const row = state.shell.presetRow;
  clearNode(row);
  state.presets.forEach(function (preset) {
    const button = textEl('button', 'viz3d-preset', preset.label || preset.short_label || preset.id);
    button.type = 'button';
    button.setAttribute('data-preset', preset.id);
    button.title = preset.description || '';
    row.append(button);
  });
}

function syncPresetState(state) {
  const current = state.specs;
  let matched = null;
  state.presets.forEach(function (preset) {
    if (
      current.x.dimension === preset.x_axis &&
      current.y.dimension === preset.y_axis &&
      current.z.dimension === preset.z_axis &&
      state.colorBy === preset.color_by &&
      state.sizeBy === preset.size_by &&
      !current.x.weights && !current.y.weights && !current.z.weights
    ) {
      matched = preset.id;
    }
  });
  state.activePreset = matched;
  Array.from(state.shell.presetRow.querySelectorAll('button[data-preset]')).forEach(function (button) {
    const active = button.getAttribute('data-preset') === matched;
    button.classList.toggle('is-active', active);
    button.setAttribute('aria-pressed', active ? 'true' : 'false');
  });
}

function applyPreset(state, identifier) {
  const preset = state.presets.find(function (item) { return item.id === identifier; });
  if (!preset) return;
  state.specs.x = Object.assign(defaultSpec('x'), { dimension: preset.x_axis });
  state.specs.y = Object.assign(defaultSpec('y'), { dimension: preset.y_axis });
  state.specs.z = Object.assign(defaultSpec('z'), { dimension: preset.z_axis });
  state.colorBy = preset.color_by;
  state.userChoseColor = true;
  state.sizeBy = preset.size_by;
  state.activePreset = preset.id;
  updateSizeConstant(state);
  syncSelectValues(state);
  syncCustomControls(state);
  syncPresetState(state);
  applyLocalAxes(state, { save: true });
}

function syncSelectValues(state) {
  const shell = state.shell;
  shell.selects.x.value = state.specs.x.dimension;
  shell.selects.y.value = state.specs.y.dimension;
  shell.selects.z.value = state.specs.z.dimension;
  shell.selects.color.value = state.colorBy;
  shell.selects.size.value = state.sizeBy;
}

function scheduleSave(state) {
  clearTimeout(state.saveTimer);
  state.saveTimer = window.setTimeout(function () { saveConfig(state); }, 180);
}

function saveConfig(state) {
  const payload = {
    x: {
      dimension: state.specs.x.dimension,
      label: state.specs.x.label,
      scale: state.specs.x.scale,
      invert: state.specs.x.invert,
      weights: state.specs.x.weights,
    },
    y: {
      dimension: state.specs.y.dimension,
      label: state.specs.y.label,
      scale: state.specs.y.scale,
      invert: state.specs.y.invert,
      weights: state.specs.y.weights,
    },
    z: {
      dimension: state.specs.z.dimension,
      label: state.specs.z.label,
      scale: state.specs.z.scale,
      invert: state.specs.z.invert,
      weights: state.specs.z.weights,
    },
    colorBy: state.colorBy,
    sizeBy: state.sizeBy,
    showGrid: state.showGrid,
    showEdges: state.showEdges,
    showSemanticEdges: state.showSemanticEdges,
    showLabels: state.showLabels,
    autoOrbit: state.autoOrbit,
  };
  writeStoredConfig(payload);
  state.wroteConfig = true;
}

function specPayload(spec, key) {
  const payload = { scale: spec.scale, invert: spec.invert };
  const dimension = spec.dimension || DEFAULT_DIMENSIONS[key];
  payload.dimension = dimension;
  if (spec.weights && Object.keys(spec.weights).length) {
    payload.weights = Object.assign({}, spec.weights);
  }
  if (spec.label) payload.label = spec.label;
  return payload;
}

function buildPayload(state) {
  return {
    scope: state.options.scope || 'default',
    x_axis: state.specs.x.dimension || 'semantic_pc1',
    y_axis: state.specs.y.dimension || 'semantic_pc2',
    z_axis: state.specs.z.dimension || 'semantic_pc3',
    color_by: state.colorBy,
    size_by: state.sizeBy,
    custom_axes: {
      x: specPayload(state.specs.x, 'x'),
      y: specPayload(state.specs.y, 'y'),
      z: specPayload(state.specs.z, 'z'),
    },
    query: state.query || null,
    include_edges: true,
    limit: 1000,
  };
}

function normalizeIncomingData(raw) {
  if (!raw || typeof raw !== 'object' || !Array.isArray(raw.points)) {
    throw new Error('三维接口返回格式无效。');
  }
  const seen = new Set();
  const points = [];
  raw.points.forEach(function (point) {
    if (!point || typeof point !== 'object') return;
    const id = Number(point.id);
    if (!Number.isInteger(id) || id < 1 || seen.has(id)) return;
    if (!Number.isFinite(Number(point.x)) || !Number.isFinite(Number(point.y)) || !Number.isFinite(Number(point.z))) return;
    seen.add(id);
    points.push(Object.assign({}, point, {
      id: id,
      x: Number(point.x),
      y: Number(point.y),
      z: Number(point.z),
      metrics: point.metrics && typeof point.metrics === 'object' ? point.metrics : {},
      metrics_normalized:
        point.metrics_normalized && typeof point.metrics_normalized === 'object'
          ? point.metrics_normalized
          : {},
    }));
  });
  const edges = [];
  if (Array.isArray(raw.edges)) {
    raw.edges.forEach(function (edge) {
      if (!edge || typeof edge !== 'object') return;
      const source = Number(edge.source);
      const target = Number(edge.target);
      if (!Number.isInteger(source) || !Number.isInteger(target)) return;
      if (source === target || !seen.has(source) || !seen.has(target)) return;
      edges.push({
        source: source,
        target: target,
        weight: clamp(finite(edge.weight, 1), 0, 1),
      });
    });
  }
  const semanticEdges = [];
  if (Array.isArray(raw.semantic_edges)) {
    raw.semantic_edges.forEach(function (edge) {
      if (!edge || typeof edge !== 'object') return;
      const source = Number(edge.source);
      const target = Number(edge.target);
      if (!Number.isInteger(source) || !Number.isInteger(target)) return;
      if (source === target || !seen.has(source) || !seen.has(target)) return;
      const similarity = clamp(
        finite(edge.similarity != null ? edge.similarity : edge.weight, 0),
        0,
        1
      );
      semanticEdges.push({
        source: source,
        target: target,
        similarity: similarity,
      });
    });
  }
  return {
    raw: raw,
    points: points,
    edges: edges,
    semanticEdges: semanticEdges,
    catalog: Array.isArray(raw.catalog) && raw.catalog.length ? raw.catalog : null,
    presets: Array.isArray(raw.presets) && raw.presets.length ? raw.presets : null,
    stats: raw.stats && typeof raw.stats === 'object' ? raw.stats : {},
  };
}

function colorDistribution(state) {
  const kinds = new Map();
  const topicClusters = new Set();
  state.points.forEach(function (point) {
    const kind = String(point.kind == null ? 'unknown' : point.kind);
    kinds.set(kind, (kinds.get(kind) || 0) + 1);
    const cluster = point.metrics ? point.metrics.topic_cluster : null;
    if (cluster !== null && cluster !== undefined && cluster !== '') {
      topicClusters.add(String(cluster));
    }
  });
  let dominant = 0;
  kinds.forEach(function (count) {
    if (count > dominant) dominant = count;
  });
  return { total: state.points.length, dominant: dominant, clusters: topicClusters.size };
}

// When historical imports are overwhelmingly one kind, coloring by kind paints
// the whole cloud flat.  Only auto-switch the default when the user has not
// explicitly chosen a color dimension, so manual selections always win.
function maybeAutoColorByTopicCluster(state) {
  if (state.userChoseColor || state.colorBy !== 'kind') return false;
  if (state.points.length < 20) return false;
  const distribution = colorDistribution(state);
  if (!distribution.total || distribution.clusters < 2) return false;
  if (distribution.dominant / distribution.total < 0.95) return false;
  state.colorBy = 'topic_cluster';
  if (state.shell && state.shell.selects && state.shell.selects.color) {
    state.shell.selects.color.value = 'topic_cluster';
  }
  renderLegend(state);
  return true;
}

function applyData(state, raw, options) {
  const data = normalizeIncomingData(raw);
  state.data = data.raw;
  state.points = data.points;
  state.dominantCluster = computeDominantCluster(state.points);
  state.edges = data.edges;
  state.semanticEdges = data.semanticEdges;
  state.stats = data.stats;
  if (data.catalog) {
    state.catalog = data.catalog.filter(function (item) {
      return item && typeof item.id === 'string' && typeof item.label === 'string';
    });
    state.catalogById = {};
    state.catalog.forEach(function (item) { state.catalogById[item.id] = item; });
    buildSelectOptions(state);
  }
  if (data.presets) {
    state.presets = data.presets.filter(function (item) {
      return item && typeof item.id === 'string';
    });
  }
  if (data.raw.axes && typeof data.raw.axes === 'object') {
    AXIS_KEYS.forEach(function (key) {
      const axis = data.raw.axes[key];
      if (!axis) return;
      const spec = makeSpecFromServerAxis(axis, { key: key });
      const meta = state.catalogById[spec.dimension];
      if (meta && spec.label === meta.label) spec.label = '';
      state.specs[key] = spec;
    });
  }
  if (typeof data.raw.color_by === 'string') state.colorBy = data.raw.color_by;
  if (typeof data.raw.size_by === 'string') state.sizeBy = data.raw.size_by;
  const autoColored = maybeAutoColorByTopicCluster(state);
  if (typeof data.raw.query === 'string') state.query = data.raw.query;
  state.localQuery = '';
  state.adjacency = new Map();
  state.edges.forEach(function (edge) {
    if (!state.adjacency.has(edge.source)) state.adjacency.set(edge.source, new Set());
    if (!state.adjacency.has(edge.target)) state.adjacency.set(edge.target, new Set());
    state.adjacency.get(edge.source).add(edge.target);
    state.adjacency.get(edge.target).add(edge.source);
  });
  state.semanticAdjacency = new Map();
  state.semanticEdges.forEach(function (edge) {
    if (!state.semanticAdjacency.has(edge.source)) state.semanticAdjacency.set(edge.source, []);
    if (!state.semanticAdjacency.has(edge.target)) state.semanticAdjacency.set(edge.target, []);
    state.semanticAdjacency.get(edge.source).push({
      id: edge.target,
      similarity: edge.similarity,
    });
    state.semanticAdjacency.get(edge.target).push({
      id: edge.source,
      similarity: edge.similarity,
    });
  });
  state.semanticAdjacency.forEach(function (rows) {
    rows.sort(function (left, right) {
      return right.similarity - left.similarity || left.id - right.id;
    });
  });
  syncControls(state);
  updateSizeConstant(state);
  const target = computeLocalCoordinates(state);
  startMorph(state, target, options && options.animate !== false);
  updateQueryHits(state);
  updateNeighborhood(state);
  renderPresetButtons(state);
  syncPresetState(state);
  renderLegend(state);
  renderInspector(state);
  updateProjectionBadge(state);
  state.shell.empty.hidden = state.points.length > 0;
  if (!state.points.length) {
    state.shell.empty.textContent = '没有可显示的活跃记忆。';
  }
  const stats = data.stats || {};
  const sourceLabel = projectionLabel(stats.projection_source);
  setStatus(
    state,
    '共 ' + state.points.length + ' 个节点 · ' + state.edges.length + ' 条确认关联 · ' +
      state.semanticEdges.length + ' 条语义连线 · ' +
      (stats.cluster_count || 0) + ' 个主题簇 · ' + sourceLabel +
      (autoColored ? ' · 单一类型已自动按主题簇着色' : ''),
    'ok'
  );
  requestRender(state);
}

function projectionLabel(source) {
  if (source === 'embedding_pca') return '嵌入 PCA';
  if (source === 'hybrid_pca') return '混合 PCA';
  if (source === 'lexical_pca') return '词法 PCA';
  if (source === 'empty') return '空投影';
  return '投影';
}

function updateProjectionBadge(state) {
  const stats = (state.data && state.data.stats) || {};
  const label = projectionLabel(stats.projection_source);
  const coverage = Number(stats.embedding_coverage);
  const shown = Number.isFinite(coverage) ? Math.round(coverage * 100) + '%' : '—';
  state.shell.badge.textContent = label + ' · 覆盖 ' + shown;
}

function metricRaw(point, dimension) {
  if (point.metrics && Object.prototype.hasOwnProperty.call(point.metrics, dimension)) {
    return finite(point.metrics[dimension], 0);
  }
  return 0;
}

function metricNormalized(point, dimension) {
  if (
    point.metrics_normalized &&
    Object.prototype.hasOwnProperty.call(point.metrics_normalized, dimension)
  ) {
    return clamp(finite(point.metrics_normalized[dimension], 0), 0, 1);
  }
  return 0;
}

function columnForSpec(state, spec, key) {
  const weights = spec.weights && Object.keys(spec.weights).length ? spec.weights : null;
  return state.points.map(function (point) {
    if (weights) {
      let total = 0;
      Object.keys(weights).forEach(function (dimension) {
        total += weights[dimension] * metricNormalized(point, dimension);
      });
      return total;
    }
    if (spec.dimension) {
      const value = metricRaw(point, spec.dimension);
      if (Number.isFinite(value)) return value;
    }
    const fallback = key === 'x' ? point.x : key === 'y' ? point.y : point.z;
    return Number.isFinite(fallback) ? fallback : 0;
  });
}

function computeLocalCoordinates(state) {
  const coords = new Map();
  const raw = new Map();
  if (!state.points.length) return { coords: coords, raw: raw };
  const rawColumns = {};
  const normalizedColumns = {};
  AXIS_KEYS.forEach(function (key) {
    const spec = state.specs[key];
    let column = columnForSpec(state, spec, key);
    column = applyScale(column, spec.scale);
    if (spec.invert) column = column.map(function (value) { return -value; });
    rawColumns[key] = column;
    const robust = spec.scale === 'linear' && state.points.length >= ROBUST_SPREAD_POINTS;
    normalizedColumns[key] = robust ? robustLinearSpread(column) : normalizeSigned(column);
  });
  state.points.forEach(function (point, index) {
    coords.set(point.id, {
      x: normalizedColumns.x[index],
      y: normalizedColumns.y[index],
      z: normalizedColumns.z[index],
    });
    raw.set(point.id, [rawColumns.x[index], rawColumns.y[index], rawColumns.z[index]]);
  });
  return { coords: coords, raw: raw };
}

function startMorph(state, target, animate) {
  const from = new Map();
  state.points.forEach(function (point) {
    const current = state.display.get(point.id);
    from.set(point.id, current ? { x: current.x, y: current.y, z: current.z } : { x: 0, y: 0, z: 0 });
  });
  state.axisRaw = target.raw;
  state.display = new Map();
  target.coords.forEach(function (value, id) {
    const start = from.get(id) || { x: 0, y: 0, z: 0 };
    state.display.set(id, { x: start.x, y: start.y, z: start.z });
  });
  if (!animate || prefersReducedMotion()) {
    target.coords.forEach(function (value, id) { state.display.set(id, value); });
    state.morph = null;
    return;
  }
  state.morph = {
    from: from,
    target: target.coords,
    start: (typeof performance !== 'undefined' ? performance.now() : Date.now()),
    duration: MORPH_MS,
  };
  scheduleFrame(state);
}

function updateMorph(state, now) {
  const morph = state.morph;
  if (!morph) return;
  const elapsed = now - morph.start;
  const progress = morph.duration > 0 ? clamp(elapsed / morph.duration, 0, 1) : 1;
  const eased = easeCubic(progress);
  morph.target.forEach(function (target, id) {
    const from = morph.from.get(id) || { x: 0, y: 0, z: 0 };
    state.display.set(id, {
      x: from.x + (target.x - from.x) * eased,
      y: from.y + (target.y - from.y) * eased,
      z: from.z + (target.z - from.z) * eased,
    });
  });
  if (progress >= 1) {
    state.morph = null;
    morph.target.forEach(function (target, id) { state.display.set(id, target); });
  }
}

function applyLocalAxes(state, options) {
  const target = computeLocalCoordinates(state);
  startMorph(state, target, true);
  updateQueryHits(state);
  updateNeighborhood(state);
  renderLegend(state);
  renderInspector(state);
  syncPresetState(state);
  if (options && options.save) saveConfig(state);
  requestRender(state);
}

function updateQueryHits(state) {
  const hits = [];
  if (state.localQuery) {
    const query = state.localQuery.toLowerCase();
    state.points.forEach(function (point) {
      const haystack = ((point.content_preview || '') + ' ' + (point.label || '')).toLowerCase();
      if (query && haystack.indexOf(query) !== -1) hits.push([point.id, 1]);
    });
  } else {
    state.points.forEach(function (point) {
      const score = finite(point.metrics && point.metrics.query_similarity, 0);
      if (score >= 0.5) hits.push([point.id, score]);
    });
  }
  hits.sort(function (left, right) { return right[1] - left[1]; });
  state.queryHits = new Set(hits.slice(0, 5).map(function (item) { return item[0]; }));
}

function edgePairKey(a, b) {
  return Math.min(a, b) + ':' + Math.max(a, b);
}

function emptyPrimaryChain() {
  return { ids: [], nodeSet: new Set(), edgeKeys: new Set() };
}

function computePrimaryChain(state, startId) {
  if (startId == null) return emptyPrimaryChain();
  const start = Number(startId);
  const rankedNeighbors = function (nodeId) {
    const ranked = new Map();
    const push = function (neighborId, priority) {
      if (neighborId == null) return;
      const id = Number(neighborId);
      if (!Number.isFinite(id) || id === nodeId) return;
      const previous = ranked.get(id);
      if (previous == null || priority > previous) ranked.set(id, priority);
    };
    (state.adjacency.get(nodeId) || new Set()).forEach(function (neighborId) {
      // Confirmed truth relations always outrank semantic affinity.
      push(neighborId, 2.0);
    });
    (state.semanticAdjacency.get(nodeId) || []).forEach(function (entry) {
      if (!entry || entry.id == null) return;
      push(entry.id, finite(entry.similarity, 0));
    });
    return Array.from(ranked.entries())
      .map(function (pair) { return { id: pair[0], priority: pair[1] }; })
      .sort(function (left, right) {
        return (right.priority - left.priority) || (left.id - right.id);
      });
  };

  const visited = new Set([start]);
  const leftArm = [];
  const rightArm = [];
  const seeds = rankedNeighbors(start);
  if (seeds.length) {
    visited.add(seeds[0].id);
    leftArm.push(seeds[0].id);
  }
  if (seeds.length > 1) {
    visited.add(seeds[1].id);
    rightArm.push(seeds[1].id);
  }
  const extend = function (arm) {
    while (arm.length < PRIMARY_CHAIN_MAX_HOPS && visited.size < PRIMARY_CHAIN_MAX_NODES) {
      const current = arm.length ? arm[arm.length - 1] : start;
      const next = rankedNeighbors(current).find(function (entry) {
        return !visited.has(entry.id);
      });
      if (!next) break;
      visited.add(next.id);
      arm.push(next.id);
    }
  };
  extend(leftArm);
  extend(rightArm);

  const ids = leftArm.slice().reverse().concat([start], rightArm);
  const nodeSet = new Set(ids);
  const edgeKeys = new Set();
  for (let index = 0; index + 1 < ids.length; index += 1) {
    edgeKeys.add(edgePairKey(ids[index], ids[index + 1]));
  }
  return { ids: ids, nodeSet: nodeSet, edgeKeys: edgeKeys };
}

function updateNeighborhood(state) {
  if (!state.selectedId) {
    state.neighborIds = new Set();
    state.semanticNeighborIds = new Set();
    state.primaryChain = computePrimaryChain(state, null);
    return;
  }
  const neighbors = new Set(state.adjacency.get(state.selectedId) || []);
  neighbors.add(state.selectedId);
  state.neighborIds = neighbors;
  state.semanticNeighborIds = new Set(
    (state.semanticAdjacency.get(state.selectedId) || []).map(function (entry) {
      return entry.id;
    })
  );
  state.primaryChain = computePrimaryChain(state, state.selectedId);
}

function selectPoint(state, id) {
  if (id == null) {
    state.selectedId = null;
  } else {
    const exists = state.points.some(function (point) { return point.id === Number(id); });
    state.selectedId = exists ? Number(id) : null;
  }
  updateNeighborhood(state);
  renderInspector(state);
  requestRender(state);
}

function updateSizeConstant(state) {
  if (!state.points.length) {
    state.sizeConstant = false;
    return;
  }
  let low = Infinity;
  let high = -Infinity;
  state.points.forEach(function (point) {
    const value = metricRaw(point, state.sizeBy);
    if (value < low) low = value;
    if (value > high) high = value;
  });
  state.sizeConstant = !(high - low > 1e-12);
}

function sizeNormalized(state, point) {
  const value = metricNormalized(point, state.sizeBy);
  if (state.sizeConstant) return 0.5;
  return clamp(value, 0, 1);
}

function pointColor(state, point) {
  const theme = state.theme || readTheme();
  if (state.colorBy === 'kind') return kindColor(point.kind, theme);
  const meta = state.catalogById[state.colorBy];
  const value = point.metrics ? point.metrics[state.colorBy] : 0;
  if (meta && meta.kind === 'categorical') {
    if (
      state.colorBy === 'topic_cluster' &&
      state.points.length >= 20 &&
      state.dominantCluster &&
      state.dominantCluster.ratio >= 0.85 &&
      String(point.metrics && point.metrics.topic_cluster) === state.dominantCluster.value
    ) {
      return semanticNebulaColor(point, theme);
    }
    return categoricalColor(value, state.colorBy, theme);
  }
  return numericColor(metricNormalized(point, state.colorBy), theme);
}

function project(state, x, y, z) {
  const camera = state.camera;
  const width = state.width;
  const height = state.height;
  if (!width || !height) return null;
  const cosY = Math.cos(camera.yaw);
  const sinY = Math.sin(camera.yaw);
  const x1 = x * cosY - z * sinY;
  const z1 = x * sinY + z * cosY;
  const cosP = Math.cos(camera.pitch);
  const sinP = Math.sin(camera.pitch);
  const y1 = y * cosP - z1 * sinP;
  const z2 = y * sinP + z1 * cosP;
  const depth = z2 + camera.distance;
  if (depth < CAMERA_NEAR_CLIP) return null;
  const focal = Math.min(width, height) * 0.46;
  const scale = focal / depth;
  return {
    x: width / 2 + (x1 + camera.panX) * scale,
    y: height / 2 - (y1 + camera.panY) * scale,
    depth: depth,
    scale: scale,
  };
}

function line(ctx, from, to, color, width, alpha) {
  if (!from || !to) return;
  ctx.save();
  ctx.globalAlpha = alpha == null ? 1 : alpha;
  ctx.strokeStyle = color;
  ctx.lineWidth = width || 1;
  ctx.beginPath();
  ctx.moveTo(from.x, from.y);
  ctx.lineTo(to.x, to.y);
  ctx.stroke();
  ctx.restore();
}

function drawBackdropStars(ctx, width, height, theme) {
  if (!theme.dark) return;
  // Fixed-seed LCG keeps the distant micro-starfield byte-identical on every
  // frame so the backdrop never shimmers or distracts from the data stars.
  let seed = 20261125;
  const next = function () {
    seed = (seed * 1664525 + 1013904223) % 4294967296;
    return seed / 4294967296;
  };
  ctx.save();
  for (let index = 0; index < BACKDROP_STAR_COUNT; index += 1) {
    const x = next() * width;
    const y = next() * height;
    const radius = 0.6 + next() * 0.7;
    const alpha = 0.08 + next() * 0.14;
    const tone = next();
    ctx.globalAlpha = alpha;
    ctx.fillStyle = tone > 0.84 ? '#fde68a' : tone > 0.64 ? '#bae6fd' : '#f8fafc';
    ctx.beginPath();
    ctx.arc(x, y, radius, 0, Math.PI * 2);
    ctx.fill();
  }
  ctx.restore();
}

function drawBackdrop(ctx, width, height, theme) {
  const cx = width * 0.5;
  const cy = height * 0.44;
  const reach = Math.max(width, height) * 0.78;
  ctx.save();
  ctx.fillStyle = theme.dark ? 'rgba(4,6,12,0.52)' : 'rgba(255,255,255,0.14)';
  ctx.fillRect(0, 0, width, height);

  // Multi-stop observatory glow: obsidian ground, electric cyan core, sapphire
  // and violet shoulders, rose-coral warmth, and a restrained gold rim.
  const primary = ctx.createRadialGradient(cx, cy, 4, cx, cy, reach);
  if (theme.dark) {
    primary.addColorStop(0, 'rgba(56,189,248,0.10)');
    primary.addColorStop(0.28, 'rgba(59,130,246,0.075)');
    primary.addColorStop(0.52, 'rgba(139,92,246,0.06)');
    primary.addColorStop(0.74, 'rgba(251,113,133,0.035)');
    primary.addColorStop(0.9, 'rgba(240,203,105,0.03)');
    primary.addColorStop(1, 'rgba(0,0,0,0)');
  } else {
    primary.addColorStop(0, 'rgba(255,251,235,0.42)');
    primary.addColorStop(0.36, 'rgba(219,234,254,0.3)');
    primary.addColorStop(0.66, 'rgba(199,210,254,0.16)');
    primary.addColorStop(1, 'rgba(255,255,255,0)');
  }
  ctx.fillStyle = primary;
  ctx.fillRect(0, 0, width, height);

  const bloom = function (x, y, radius, stops) {
    const gradient = ctx.createRadialGradient(x, y, 0, x, y, radius);
    stops.forEach(function (stop) { gradient.addColorStop(stop[0], stop[1]); });
    ctx.fillStyle = gradient;
    ctx.fillRect(0, 0, width, height);
  };
  if (theme.dark) {
    bloom(width * 0.18, height * 0.78, reach * 0.55, [
      [0, 'rgba(30,64,175,0.075)'],
      [0.6, 'rgba(76,29,149,0.045)'],
      [1, 'rgba(0,0,0,0)'],
    ]);
    bloom(width * 0.82, height * 0.2, reach * 0.5, [
      [0, 'rgba(251,191,36,0.045)'],
      [0.5, 'rgba(251,113,133,0.03)'],
      [1, 'rgba(0,0,0,0)'],
    ]);
  } else {
    bloom(width * 0.16, height * 0.82, reach * 0.55, [
      [0, 'rgba(251,191,36,0.06)'],
      [0.6, 'rgba(147,197,253,0.05)'],
      [1, 'rgba(255,255,255,0)'],
    ]);
    bloom(width * 0.84, height * 0.18, reach * 0.5, [
      [0, 'rgba(199,210,254,0.16)'],
      [0.55, 'rgba(253,230,138,0.06)'],
      [1, 'rgba(255,255,255,0)'],
    ]);
  }
  drawBackdropStars(ctx, width, height, theme);
  ctx.restore();
}

function drawGlassPill(ctx, x, y, width, height, theme) {
  const radius = Math.min(height / 2, 7);
  ctx.save();
  ctx.fillStyle = theme.dark ? 'rgba(9,13,22,0.72)' : 'rgba(255,255,255,0.82)';
  ctx.beginPath();
  if (typeof ctx.roundRect === 'function') {
    ctx.roundRect(x, y, width, height, radius);
  } else {
    ctx.rect(x, y, width, height);
  }
  ctx.fill();
  ctx.strokeStyle = theme.dark ? 'rgba(226,232,240,0.2)' : 'rgba(15,23,42,0.14)';
  ctx.lineWidth = 1;
  ctx.stroke();
  ctx.restore();
}

function drawGrid(state) {
  const ctx = state.ctx;
  const theme = state.theme || readTheme();
  const steps = [-1, -0.75, -0.5, -0.25, 0, 0.25, 0.5, 0.75, 1];
  ctx.save();
  steps.forEach(function (value) {
    line(ctx, project(state, value, -1, -1), project(state, value, -1, 1), theme.line, 0.6, 0.18);
    line(ctx, project(state, -1, -1, value), project(state, 1, -1, value), theme.line, 0.6, 0.18);
  });
  // Back walls make the cube readable from any orbit angle.
  steps.forEach(function (value) {
    line(ctx, project(state, value, -1, -1), project(state, value, 1, -1), theme.line, 0.5, 0.07);
    line(ctx, project(state, -1, value, -1), project(state, 1, value, -1), theme.line, 0.5, 0.07);
  });
  const corners = [
    [-1, -1, -1], [1, -1, -1], [1, -1, 1], [-1, -1, 1],
    [-1, 1, -1], [1, 1, -1], [1, 1, 1], [-1, 1, 1],
  ];
  const edges = [
    [0, 1], [1, 2], [2, 3], [3, 0],
    [4, 5], [5, 6], [6, 7], [7, 4],
    [0, 4], [1, 5], [2, 6], [3, 7],
  ];
  edges.forEach(function (pair) {
    const from = corners[pair[0]];
    const to = corners[pair[1]];
    line(ctx, project(state, from[0], from[1], from[2]), project(state, to[0], to[1], to[2]), theme.line, 0.8, 0.22);
  });

  const origin = project(state, 0, 0, 0);
  const axisSpecs = [
    { key: 'x', color: theme.axisX, end: [1.24, 0, 0], label: [1.48, 0, 0], spec: state.specs.x },
    { key: 'y', color: theme.axisY, end: [0, 1.24, 0], label: [0, 1.48, 0], spec: state.specs.y },
    { key: 'z', color: theme.axisZ, end: [0, 0, 1.24], label: [0, 0, 1.48], spec: state.specs.z },
  ];
  axisSpecs.forEach(function (axis) {
    const tip = project(state, axis.end[0], axis.end[1], axis.end[2]);
    if (!origin || !tip) return;
    line(ctx, origin, tip, axis.color, 2.1, 0.95);
    const angle = Math.atan2(tip.y - origin.y, tip.x - origin.x);
    const head = 9;
    line(
      ctx, tip,
      { x: tip.x - Math.cos(angle - 0.42) * head, y: tip.y - Math.sin(angle - 0.42) * head },
      axis.color, 2, 0.95
    );
    line(
      ctx, tip,
      { x: tip.x - Math.cos(angle + 0.42) * head, y: tip.y - Math.sin(angle + 0.42) * head },
      axis.color, 2, 0.95
    );
    [0.5, 1.0].forEach(function (tick) {
      const point = project(state, axis.end[0] * tick, axis.end[1] * tick, axis.end[2] * tick);
      if (!point) return;
      ctx.save();
      ctx.globalAlpha = 0.75;
      ctx.fillStyle = axis.color;
      ctx.beginPath();
      ctx.arc(point.x, point.y, 1.7, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
    });
    const labelPoint = project(state, axis.label[0], axis.label[1], axis.label[2]);
    if (!labelPoint) return;
    const label = clip(
      (axis.spec && axis.spec.label) ||
        (state.catalogById[axis.spec.dimension] || {}).label ||
        axis.key.toUpperCase(),
      22
    );
    ctx.save();
    ctx.font = '600 12px ' + (document.body ? getComputedStyle(document.body).fontFamily : 'sans-serif');
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    // A frosted pill keeps axis names razor-sharp over the brightest stars.
    const pillWidth = Math.max(46, ctx.measureText(label).width + 14);
    const pillHeight = 20;
    drawGlassPill(
      ctx,
      labelPoint.x - pillWidth / 2,
      labelPoint.y - pillHeight / 2,
      pillWidth,
      pillHeight,
      theme
    );
    ctx.fillStyle = axis.color;
    ctx.fillText(label, labelPoint.x, labelPoint.y + 0.5);
    ctx.restore();
  });
  ctx.restore();
}

function drawEdges(state, projectedMap) {
  const ctx = state.ctx;
  const theme = state.theme || readTheme();
  const count = state.points.length;
  const hasPrimaryChain = (
    state.selectedId != null &&
    state.primaryChain &&
    state.primaryChain.ids.length >= 2
  );
  ctx.save();

  // Semantic affinity filaments are the backdrop; confirmed one-hop relations
  // always paint on top so gold relations dominate the constellation.
  if (state.showSemanticEdges) {
    const focusId = state.hoveredId != null ? state.hoveredId : state.selectedId;
    const vivid = theme.dark ? '#7dd3fc' : '#2563eb';
    const ambient = theme.dark ? '#67b7f7' : '#3b74bd';
    state.semanticEdges.forEach(function (edge) {
      const from = projectedMap.get(edge.source);
      const to = projectedMap.get(edge.target);
      if (!from || !to) return;
      const connected = focusId != null && (
        edge.source === focusId || edge.target === focusId
      );
      const chainEdge = hasPrimaryChain &&
        state.primaryChain.edgeKeys.has(edgePairKey(edge.source, edge.target));
      const bothHits = state.queryHits.has(edge.source) && state.queryHits.has(edge.target);
      const similarity = clamp(finite(edge.similarity, 0), 0, 1);
      const simStrength = clamp((similarity - 0.65) / 0.35, 0, 1);
      if (connected) {
        ctx.globalAlpha = 0.86;
        ctx.strokeStyle = vivid;
        ctx.lineWidth = 1.9;
      } else if (hasPrimaryChain && !chainEdge) {
        // Background filaments fade hard so the selected primary chain wins.
        ctx.globalAlpha = 0.05;
        ctx.strokeStyle = ambient;
        ctx.lineWidth = count > DENSE_CLOUD_POINTS ? 0.85 : 1.05;
      } else if (bothHits) {
        ctx.globalAlpha = 0.48;
        ctx.strokeStyle = vivid;
        ctx.lineWidth = 1.3;
      } else {
        ctx.strokeStyle = ambient;
        ctx.lineWidth = count > DENSE_CLOUD_POINTS ? 0.85 : 1.05;
        if (hasPrimaryChain) {
          ctx.globalAlpha = 0.32;
        } else if (focusId != null) {
          ctx.globalAlpha = 0.06;
        } else {
          ctx.globalAlpha = count > DENSE_CLOUD_POINTS
            ? 0.14 + 0.18 * simStrength
            : 0.24 + 0.22 * simStrength;
        }
      }
      ctx.beginPath();
      ctx.moveTo(from.x, from.y);
      ctx.lineTo(to.x, to.y);
      ctx.stroke();
    });
  }

  if (state.showEdges) {
    state.edges.forEach(function (edge) {
      const from = projectedMap.get(edge.source);
      const to = projectedMap.get(edge.target);
      if (!from || !to) return;
      const active = (
        state.selectedId != null &&
        (edge.source === state.selectedId || edge.target === state.selectedId)
      ) || (
        state.hoveredId != null &&
        (edge.source === state.hoveredId || edge.target === state.hoveredId)
      );
      const chainEdge = hasPrimaryChain &&
        state.primaryChain.edgeKeys.has(edgePairKey(edge.source, edge.target));
      if (hasPrimaryChain && !active && !chainEdge) {
        ctx.globalAlpha = 0.05;
        ctx.strokeStyle = theme.accent;
        ctx.lineWidth = 1.05;
      } else {
        ctx.globalAlpha = active ? 0.88 : 0.42;
        ctx.strokeStyle = theme.accent;
        ctx.lineWidth = active ? 2.2 : 1.35;
      }
      ctx.beginPath();
      ctx.moveTo(from.x, from.y);
      ctx.lineTo(to.x, to.y);
      ctx.stroke();
    });
  }

  // The primary-chain beam is painted last so both strokes stay luminous.
  if (hasPrimaryChain) {
    const chainIds = state.primaryChain.ids;
    for (let index = 0; index + 1 < chainIds.length; index += 1) {
      const from = projectedMap.get(chainIds[index]);
      const to = projectedMap.get(chainIds[index + 1]);
      if (!from || !to) continue;
      ctx.save();
      ctx.lineCap = 'round';
      ctx.globalAlpha = 0.28;
      ctx.strokeStyle = theme.dark ? '#fbbf24' : '#d97706';
      ctx.lineWidth = 5.4;
      ctx.beginPath();
      ctx.moveTo(from.x, from.y);
      ctx.lineTo(to.x, to.y);
      ctx.stroke();
      ctx.globalAlpha = 0.96;
      ctx.strokeStyle = theme.dark ? '#fde68a' : '#ea580c';
      ctx.lineWidth = 2.6;
      ctx.beginPath();
      ctx.moveTo(from.x, from.y);
      ctx.lineTo(to.x, to.y);
      ctx.stroke();
      ctx.restore();
    }
  }
  ctx.restore();
}

function densityScaleFor(count) {
  return count > DENSITY_SCALE_POINTS
    ? clamp(Math.sqrt(45 / count), 0.34, 1.0)
    : 1.0;
}

function nodeRadiusFor(state, point, screen, size, densityScale) {
  const base = 3.2 + 9.2 * size;
  const chainNode = Boolean(
    state.primaryChain && state.primaryChain.nodeSet.has(point.id)
  );
  let radius = Math.max(2.2, base * clamp(3.45 / screen.depth, 0.65, 3.2));
  if (densityScale < 1) {
    radius = Math.max(DENSITY_RADIUS_FLOOR, radius * densityScale);
  }
  if (
    state.selectedId === point.id ||
    state.hoveredId === point.id ||
    state.queryHits.has(point.id) ||
    chainNode
  ) {
    radius = Math.max(radius, DENSE_PROMINENT_RADIUS);
  }
  return Math.min(NODE_MAX_RADIUS, radius);
}

function depthAlphaFor(depth, nearDepth, farDepth, dense) {
  if (!dense) return 0.96;
  const span = farDepth - nearDepth;
  if (!(span > 1e-9)) return 0.72;
  const frontness = clamp((farDepth - depth) / span, 0, 1);
  const eased = frontness * frontness * (3 - 2 * frontness);
  return DENSE_ALPHA_BACK + (DENSE_ALPHA_FRONT - DENSE_ALPHA_BACK) * eased;
}

function nodeLabelBox(ctx, point, screen, radius) {
  const label = clip(point.content_preview || point.label || ('#' + point.id), 18);
  if (!label) return null;
  ctx.save();
  ctx.font = '11px ' + (document.body ? getComputedStyle(document.body).fontFamily : 'sans-serif');
  const textWidth = ctx.measureText(label).width;
  ctx.restore();
  const padding = 3;
  const x = screen.x + radius + 5;
  const y = screen.y;
  return {
    label: label,
    x: x,
    y: y,
    left: x - padding,
    top: y - 8,
    right: x + textWidth + padding,
    bottom: y + 8,
    width: textWidth + padding * 2,
    height: 16,
  };
}

function labelsOverlap(left, right) {
  const margin = LABEL_COLLISION_MARGIN;
  return !(
    left.right + margin <= right.left ||
    right.right + margin <= left.left ||
    left.bottom + margin <= right.top ||
    right.bottom + margin <= left.top
  );
}

function denseLabelPlan(state, items) {
  const priority = new Set();
  const pushPriority = function (id) {
    if (id != null) priority.add(id);
  };
  pushPriority(state.selectedId);
  pushPriority(state.hoveredId);
  Array.from(state.queryHits).slice(0, 3).forEach(pushPriority);

  const bySize = items.slice().sort(function (left, right) {
    return right.size - left.size;
  });
  const landmarks = [];
  const seenClusters = new Set();

  // Give the nearest primary-chain nodes first claim on landmark labels. They
  // still pass through the same collision-free AABB checks as other labels.
  const itemById = new Map();
  items.forEach(function (item) { itemById.set(item.point.id, item); });
  const anchor = state.selectedId != null ? itemById.get(state.selectedId) : null;
  if (anchor && state.primaryChain && state.primaryChain.ids.length >= 2) {
    const candidates = [];
    state.primaryChain.ids.forEach(function (id) {
      if (id === state.selectedId || priority.has(id)) return;
      const item = itemById.get(id);
      if (!item) return;
      candidates.push({
        id: id,
        distance: Math.hypot(
          item.screen.x - anchor.screen.x, item.screen.y - anchor.screen.y
        ),
      });
    });
    candidates.sort(function (left, right) {
      return (left.distance - right.distance) || (left.id - right.id);
    });
    candidates.slice(0, 4).forEach(function (entry) {
      if (landmarks.length >= DENSE_LABEL_CANDIDATES) return;
      landmarks.push(entry.id);
      const item = itemById.get(entry.id);
      const cluster = item.point.metrics ? item.point.metrics.topic_cluster : null;
      if (cluster != null) seenClusters.add(String(cluster));
    });
  }

  bySize.forEach(function (item) {
    if (landmarks.length >= DENSE_LABEL_CANDIDATES) return;
    if (priority.has(item.point.id) || landmarks.indexOf(item.point.id) !== -1) return;
    const cluster = item.point.metrics ? item.point.metrics.topic_cluster : null;
    const key = cluster == null ? '' : String(cluster);
    if (seenClusters.has(key)) return;
    seenClusters.add(key);
    landmarks.push(item.point.id);
  });
  bySize.forEach(function (item) {
    if (landmarks.length >= DENSE_LABEL_CANDIDATES) return;
    if (priority.has(item.point.id) || landmarks.indexOf(item.point.id) !== -1) return;
    landmarks.push(item.point.id);
  });
  return { priority: priority, landmarks: new Set(landmarks) };
}

function drawNodes(state) {
  const ctx = state.ctx;
  const theme = state.theme || readTheme();
  const count = state.points.length;
  const densityScale = densityScaleFor(count);
  const dense = count > DENSE_CLOUD_POINTS;
  const hasPrimaryChain = (
    state.selectedId != null &&
    state.primaryChain &&
    state.primaryChain.ids.length >= 2
  );
  const items = [];
  state.points.forEach(function (point) {
    const coordinate = state.display.get(point.id) || { x: 0, y: 0, z: 0 };
    const screen = project(state, coordinate.x, coordinate.y, coordinate.z);
    if (!screen) return;
    const size = sizeNormalized(state, point);
    items.push({
      point: point,
      screen: screen,
      size: size,
      radius: nodeRadiusFor(state, point, screen, size, densityScale),
    });
  });
  items.sort(function (left, right) { return right.screen.depth - left.screen.depth; });
  const projectedMap = new Map();
  items.forEach(function (item) { projectedMap.set(item.point.id, item.screen); });
  if (state.showEdges || state.showSemanticEdges) drawEdges(state, projectedMap);

  let nearDepth = Infinity;
  let farDepth = -Infinity;
  items.forEach(function (item) {
    if (item.screen.depth < nearDepth) nearDepth = item.screen.depth;
    if (item.screen.depth > farDepth) farDepth = item.screen.depth;
  });

  const denseLabels = count > DENSE_LABEL_POINTS;
  const itemById = new Map();
  items.forEach(function (item) { itemById.set(item.point.id, item); });
  let labelIds = null;
  let labelPlan = null;
  const placedBoxes = [];
  if (state.showLabels) {
    if (denseLabels) {
      labelPlan = denseLabelPlan(state, items);
      labelPlan.priority.forEach(function (id) {
        const item = itemById.get(id);
        if (!item) return;
        const box = nodeLabelBox(ctx, item.point, item.screen, item.radius);
        if (box) placedBoxes.push(box);
      });
    } else {
      const bySize = items.slice().sort(function (left, right) {
        return right.size - left.size;
      });
      labelIds = new Set(bySize.slice(0, 12).map(function (item) { return item.point.id; }));
      if (state.selectedId) labelIds.add(state.selectedId);
      if (state.hoveredId) labelIds.add(state.hoveredId);
    }
  }
  let placedLandmarks = 0;
  const semanticFocus = new Set();
  const focusId = state.hoveredId != null ? state.hoveredId : state.selectedId;
  if (focusId != null) {
    if (focusId === state.selectedId) {
      state.semanticNeighborIds.forEach(function (id) { semanticFocus.add(id); });
    } else {
      (state.semanticAdjacency.get(focusId) || []).forEach(function (entry) {
        semanticFocus.add(entry.id);
      });
    }
  }

  state.screenNodes = [];
  items.forEach(function (item) {
    const point = item.point;
    const screen = item.screen;
    const radius = item.radius;
    const size = item.size;
    const color = pointColor(state, point);
    const isSelected = state.selectedId === point.id;
    const isHovered = state.hoveredId === point.id;
    const isHit = state.queryHits.has(point.id);
    const isNeighbor = state.neighborIds.has(point.id) && !isSelected;
    const isSemanticNeighbor =
      !isSelected && !isNeighbor && semanticFocus.has(point.id);
    const isChainNode = hasPrimaryChain && state.primaryChain.nodeSet.has(point.id);
    const crisp = (
      isSelected || isHovered || isHit || isNeighbor || isSemanticNeighbor || isChainNode
    );
    const backgroundDimmed = hasPrimaryChain && !crisp;
    let alpha = crisp ? CRISP_ALPHA : depthAlphaFor(screen.depth, nearDepth, farDepth, dense);
    if (backgroundDimmed) alpha = Math.min(alpha, PRIMARY_CHAIN_DIM_NODE_ALPHA);
    const frontness = dense && farDepth > nearDepth
      ? clamp((farDepth - screen.depth) / (farDepth - nearDepth), 0, 1)
      : 1;
    const important = size >= 0.72 || isHit || isSelected || isHovered || isChainNode;

    const haloVisible = !backgroundDimmed && (
      theme.dark
        ? (important || frontness > 0.35)
        : (dense && (important || frontness > 0.55))
    );
    if (haloVisible) {
      const darkHalo = theme.dark;
      const haloRadius = radius * (darkHalo ? 3.0 + 1.1 * frontness : 2.1 + 0.7 * frontness);
      const halo = ctx.createRadialGradient(
        screen.x, screen.y, radius * (darkHalo ? 0.2 : 0.35), screen.x, screen.y, haloRadius
      );
      halo.addColorStop(0, color);
      if (darkHalo) halo.addColorStop(0.42, color);
      halo.addColorStop(1, 'transparent');
      ctx.save();
      ctx.globalAlpha = darkHalo ? 0.16 + 0.18 * frontness : 0.08 + 0.08 * frontness;
      ctx.fillStyle = halo;
      ctx.beginPath();
      ctx.arc(screen.x, screen.y, haloRadius, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
    }

    if (isHit) {
      ctx.save();
      ctx.globalAlpha = 0.28;
      ctx.fillStyle = theme.accent;
      ctx.beginPath();
      ctx.arc(screen.x, screen.y, radius + 7, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
    }
    if (isSelected) {
      // Double concentric orbital reticle: a crisp inner ring plus a wider
      // broken ring with calm gaps, so selection reads without hiding the star.
      const reticle = theme.dark ? selectionColor(theme) : theme.accent;
      ctx.save();
      ctx.strokeStyle = reticle;
      ctx.globalAlpha = 0.92;
      ctx.lineWidth = 2.2;
      ctx.beginPath();
      ctx.arc(screen.x, screen.y, radius + 4.4, 0, Math.PI * 2);
      ctx.stroke();
      ctx.globalAlpha = 0.6;
      ctx.lineWidth = 1.1;
      ctx.beginPath();
      ctx.arc(screen.x, screen.y, radius + 8.8, -0.52, Math.PI * 0.94);
      ctx.stroke();
      ctx.beginPath();
      ctx.arc(screen.x, screen.y, radius + 8.8, Math.PI * 1.06, Math.PI * 1.94);
      ctx.stroke();
      ctx.restore();
    } else if (isNeighbor) {
      ctx.save();
      ctx.globalAlpha = 0.7;
      ctx.strokeStyle = theme.accent;
      ctx.lineWidth = 1.6;
      ctx.beginPath();
      ctx.arc(screen.x, screen.y, radius + 3.4, 0, Math.PI * 2);
      ctx.stroke();
      ctx.restore();
    } else if (isSemanticNeighbor) {
      ctx.save();
      ctx.globalAlpha = CRISP_ALPHA * 0.64;
      ctx.strokeStyle = theme.dark ? '#7dd3fc' : '#2563eb';
      ctx.lineWidth = 1.4;
      ctx.beginPath();
      ctx.arc(screen.x, screen.y, radius + 2.8, 0, Math.PI * 2);
      ctx.stroke();
      ctx.restore();
    }
    if (isChainNode && !isSelected) {
      ctx.save();
      ctx.globalAlpha = 0.88;
      ctx.strokeStyle = theme.dark ? '#fbbf24' : '#ea580c';
      ctx.lineWidth = 2.0;
      ctx.beginPath();
      ctx.arc(screen.x, screen.y, radius + 3.6, 0, Math.PI * 2);
      ctx.stroke();
      ctx.restore();
    }
    if (isHovered) {
      ctx.save();
      ctx.globalAlpha = 0.35;
      ctx.fillStyle = color;
      ctx.beginPath();
      ctx.arc(screen.x, screen.y, radius + 5.5, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
    }

    ctx.save();
    ctx.globalAlpha = alpha;
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.arc(screen.x, screen.y, radius, 0, Math.PI * 2);
    ctx.fill();
    ctx.globalAlpha = 0.5;
    ctx.fillStyle = theme.dark ? 'rgba(255,255,255,0.72)' : 'rgba(255,255,255,0.85)';
    ctx.beginPath();
    ctx.arc(screen.x - radius * 0.3, screen.y - radius * 0.32, Math.max(0.8, radius * 0.26), 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();

    state.screenNodes.push({ id: point.id, x: screen.x, y: screen.y, r: radius });

    if (!state.showLabels) return;
    if (!denseLabels) {
      if (labelIds.has(point.id)) drawNodeLabel(ctx, state, point, screen, radius, theme);
      return;
    }
    if (labelPlan.priority.has(point.id)) {
      drawNodeLabel(ctx, state, point, screen, radius, theme);
      return;
    }
    if (labelPlan.landmarks.has(point.id) && placedLandmarks < DENSE_LABEL_LIMIT) {
      const box = nodeLabelBox(ctx, point, screen, radius);
      if (!box) return;
      const collides = placedBoxes.some(function (placed) { return labelsOverlap(placed, box); });
      if (collides) return;
      placedBoxes.push(box);
      placedLandmarks += 1;
      drawNodeLabel(ctx, state, point, screen, radius, theme, box);
    }
  });
}

function drawNodeLabel(ctx, state, point, screen, radius, theme, box) {
  const labelBox = box || nodeLabelBox(ctx, point, screen, radius);
  if (!labelBox) return;
  ctx.save();
  ctx.font = '11px ' + (document.body ? getComputedStyle(document.body).fontFamily : 'sans-serif');
  ctx.textAlign = 'left';
  ctx.textBaseline = 'middle';
  // Frosted glass pill with a 1px hairline border keeps labels readable over
  // bright nebula cores without a heavy solid chip.
  drawGlassPill(
    ctx,
    labelBox.left - 1,
    labelBox.top - 1,
    labelBox.width + 2,
    labelBox.height + 2,
    theme
  );
  ctx.fillStyle = theme.text;
  ctx.fillText(labelBox.label, labelBox.x, labelBox.y + 0.5);
  ctx.restore();
}

function resizeCanvas(state) {
  if (state.destroyed) return;
  const canvas = state.shell.canvas;
  const stage = state.shell.stage;
  const width = Math.max(1, stage.clientWidth || canvas.clientWidth || 640);
  const height = Math.max(1, stage.clientHeight || 480);
  const dpr = clamp(window.devicePixelRatio || 1, 1, 2);
  state.width = width;
  state.height = height;
  state.dpr = dpr;
  canvas.width = Math.round(width * dpr);
  canvas.height = Math.round(height * dpr);
  canvas.style.width = width + 'px';
  canvas.style.height = height + 'px';
  if (state.ctx) state.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  requestRender(state);
}

function requestRender(state) {
  if (state.destroyed) return;
  if (!state.raf) state.raf = requestAnimationFrame(function (now) { frame(state, now); });
}

function scheduleFrame(state) {
  if (state.destroyed) return;
  if (!state.raf) state.raf = requestAnimationFrame(function (now) { frame(state, now); });
}

function frame(state, now) {
  state.raf = 0;
  if (state.destroyed) return;
  let keepGoing = false;
  if (state.autoOrbit && !document.hidden) {
    state.camera.yaw += 0.0042;
    keepGoing = true;
  }
  if (state.morph) {
    updateMorph(state, now);
    keepGoing = true;
  }
  if (state.cameraTween) {
    updateCameraTween(state, now);
    keepGoing = true;
  }
  render(state);
  if (keepGoing) scheduleFrame(state);
}

function render(state) {
  const ctx = state.ctx;
  if (!ctx) return;
  const width = state.width;
  const height = state.height;
  if (!width || !height) return;
  const theme = state.theme || readTheme();
  const hintText = '缩放 ' + (CAMERA_DEFAULT_DISTANCE / state.camera.distance).toFixed(1) +
    '× · 拖拽旋转 · Shift/右键平移 · 滚轮或 +/− 缩放';
  if (state.shell.hint.textContent !== hintText) {
    state.shell.hint.textContent = hintText;
  }
  ctx.setTransform(state.dpr, 0, 0, state.dpr, 0, 0);
  ctx.clearRect(0, 0, width, height);
  drawBackdrop(ctx, width, height, theme);
  if (state.showGrid) drawGrid(state);
  drawNodes(state);
}

function updateCameraTween(state, now) {
  const tween = state.cameraTween;
  if (!tween) return;
  const progress = tween.duration > 0 ? clamp((now - tween.start) / tween.duration, 0, 1) : 1;
  const eased = easeCubic(progress);
  Object.keys(tween.to).forEach(function (key) {
    const from = tween.from[key];
    const to = tween.to[key];
    state.camera[key] = from + (to - from) * eased;
  });
  if (progress >= 1) {
    Object.assign(state.camera, tween.to);
    state.cameraTween = null;
  }
}

function setCameraView(state, view) {
  const presets = {
    perspective: { yaw: -0.56, pitch: 0.30, distance: CAMERA_DEFAULT_DISTANCE, panX: 0, panY: 0 },
    top: { yaw: 0, pitch: -Math.PI / 2 + 0.001, distance: CAMERA_DEFAULT_DISTANCE, panX: 0, panY: 0 },
    front: { yaw: 0, pitch: 0, distance: CAMERA_DEFAULT_DISTANCE, panX: 0, panY: 0 },
    side: { yaw: -Math.PI / 2, pitch: 0, distance: CAMERA_DEFAULT_DISTANCE, panX: 0, panY: 0 },
    reset: { yaw: -0.56, pitch: 0.30, distance: CAMERA_DEFAULT_DISTANCE, panX: 0, panY: 0 },
  };
  const target = presets[view] || presets.reset;
  const from = {
    yaw: state.camera.yaw,
    pitch: state.camera.pitch,
    distance: state.camera.distance,
    panX: state.camera.panX,
    panY: state.camera.panY,
  };
  if (prefersReducedMotion()) {
    Object.assign(state.camera, target);
    state.cameraTween = null;
  } else {
    state.cameraTween = {
      from: from,
      to: target,
      start: (typeof performance !== 'undefined' ? performance.now() : Date.now()),
      duration: 420,
    };
    scheduleFrame(state);
  }
  requestRender(state);
}

function onPointerDown(state, event) {
  if (event.button !== 0 && event.button !== 2) return;
  state.drag = {
    pointerId: event.pointerId,
    x: event.clientX,
    y: event.clientY,
    lastX: event.clientX,
    lastY: event.clientY,
    pan: event.button === 2 || event.shiftKey,
    moved: 0,
  };
  state.shell.canvas.setPointerCapture(event.pointerId);
  state.shell.canvas.focus({ preventScroll: true });
  state.cameraTween = null;
  hideTooltip(state);
  event.preventDefault();
}

function onPointerMove(state, event) {
  const drag = state.drag;
  if (drag && drag.pointerId === event.pointerId) {
    const dx = event.clientX - drag.lastX;
    const dy = event.clientY - drag.lastY;
    drag.lastX = event.clientX;
    drag.lastY = event.clientY;
    drag.moved += Math.abs(dx) + Math.abs(dy);
    if (drag.pan) {
      const scale = Math.min(state.width, state.height) * 0.12;
      state.camera.panX = clamp(
        state.camera.panX + dx / scale, -CAMERA_PAN_LIMIT, CAMERA_PAN_LIMIT
      );
      state.camera.panY = clamp(
        state.camera.panY - dy / scale, -CAMERA_PAN_LIMIT, CAMERA_PAN_LIMIT
      );
    } else {
      state.camera.yaw += dx * 0.008;
      state.camera.pitch = clamp(state.camera.pitch + dy * 0.008, -1.52, 1.52);
    }
    requestRender(state);
    return;
  }
  const id = pickNode(state, event.clientX, event.clientY);
  if (id !== state.hoveredId) {
    state.hoveredId = id;
    requestRender(state);
  }
  if (id) {
    const point = state.points.find(function (item) { return item.id === id; });
    if (point) showTooltip(state, point, event.clientX, event.clientY);
  } else {
    hideTooltip(state);
  }
}

function onPointerUp(state, event) {
  const drag = state.drag;
  if (!drag || drag.pointerId !== event.pointerId) return;
  state.drag = null;
  try {
    state.shell.canvas.releasePointerCapture(event.pointerId);
  } catch (error) {
    /* Pointer capture may already be released by the browser. */
  }
  if (drag.moved < 5 && !drag.pan) {
    const id = pickNode(state, event.clientX, event.clientY);
    selectPoint(state, id);
  }
}

function pickNode(state, clientX, clientY) {
  const canvas = state.shell.canvas;
  const rect = canvas.getBoundingClientRect();
  const x = clientX - rect.left;
  const y = clientY - rect.top;
  let best = null;
  let bestDistance = Infinity;
  state.screenNodes.forEach(function (node) {
    const distance = Math.hypot(x - node.x, y - node.y);
    if (distance <= Math.max(node.r + 4, 9) && distance < bestDistance) {
      best = node.id;
      bestDistance = distance;
    }
  });
  return best;
}

function showTooltip(state, point, clientX, clientY) {
  const tooltip = state.shell.tooltip;
  const stage = state.shell.stage;
  const raw = state.axisRaw.get(point.id) || [point.raw_x, point.raw_y, point.raw_z];
  clearNode(tooltip);
  tooltip.append(
    textEl('strong', 'viz3d-tooltip-title', '#' + point.id + ' · ' + kindLabel(point.kind)),
    textEl('span', 'viz3d-tooltip-line', clip(point.content_preview, 88)),
    textEl(
      'span',
      'viz3d-tooltip-meta',
      'X ' + formatNumber(raw[0]) + ' · Y ' + formatNumber(raw[1]) + ' · Z ' + formatNumber(raw[2])
    )
  );
  tooltip.hidden = false;
  const rect = stage.getBoundingClientRect();
  const width = tooltip.offsetWidth;
  const height = tooltip.offsetHeight;
  let left = clientX - rect.left + 14;
  let top = clientY - rect.top + 14;
  left = clamp(left, 8, Math.max(8, rect.width - width - 8));
  top = clamp(top, 8, Math.max(8, rect.height - height - 8));
  tooltip.style.left = left + 'px';
  tooltip.style.top = top + 'px';
}

function hideTooltip(state) {
  state.shell.tooltip.hidden = true;
}

function addBadge(container, label, value) {
  const badge = el('span', 'viz3d-badge');
  badge.append(textEl('span', 'viz3d-badge-label', label), textEl('span', 'viz3d-badge-value', value));
  container.append(badge);
}

function renderInspector(state) {
  const body = state.shell.inspectorBody;
  clearNode(body);
  if (!state.selectedId) {
    body.append(
      textEl('p', 'viz3d-inspector-placeholder', '点击任意节点查看精确坐标、指标与一跳邻居。')
    );
    return;
  }
  const point = state.points.find(function (item) { return item.id === state.selectedId; });
  if (!point) {
    body.append(textEl('p', 'viz3d-inspector-placeholder', '节点已不在当前视图中。'));
    return;
  }
  const raw = state.axisRaw.get(point.id) || [point.raw_x, point.raw_y, point.raw_z];
  body.append(
    textEl('h4', 'viz3d-inspector-title', '#' + point.id + ' · ' + kindLabel(point.kind)),
    textEl('p', 'viz3d-inspector-preview', point.content_preview || '（没有正文预览）')
  );
  const badges = el('div', 'viz3d-badges');
  addBadge(badges, '类型', kindLabel(point.kind));
  addBadge(badges, '版本', 'v' + point.version);
  addBadge(badges, '关联', String(point.metrics.association_degree || 0));
  addBadge(badges, '证据', formatNumber(point.metrics.confidence_tier));
  addBadge(badges, 'Token', String(point.metrics.token_count || 0));
  if (point.suppressed) addBadge(badges, '状态', '已抑制');
  body.append(badges);

  const readout = el('div', 'viz3d-axis-readout');
  AXIS_KEYS.forEach(function (key, index) {
    const spec = state.specs[key];
    const row = el('div', 'viz3d-axis-row');
    row.append(
      textEl('span', 'viz3d-axis-name', key.toUpperCase() + ' · ' + (spec.label || (state.catalogById[spec.dimension] || {}).label || spec.dimension || '—')),
      textEl('span', 'viz3d-axis-value', formatNumber(raw[index])),
      textEl('span', 'viz3d-axis-coord', formatNumber(point[key]))
    );
    readout.append(row);
  });
  body.append(readout);

  const details = el('details', 'viz3d-metrics');
  details.append(textEl('summary', 'viz3d-metrics-summary', '全部 17 维原始指标'));
  const table = el('div', 'viz3d-metrics-table');
  state.catalog.forEach(function (item) {
    const value = point.metrics[item.id];
    const row = el('div', 'viz3d-metric-row');
    row.append(
      textEl('span', 'viz3d-metric-name', item.label),
      textEl('span', 'viz3d-metric-value', formatNumber(value))
    );
    table.append(row);
  });
  details.append(table);
  body.append(details);

  if (state.primaryChain && state.primaryChain.ids.length >= 2) {
    const chainIds = state.primaryChain.ids;
    const block = el('div', 'viz3d-neighbors viz3d-primary-chain');
    block.append(
      textEl('h5', 'viz3d-neighbors-title', '主链路径（共 ' + chainIds.length + ' 个节点）')
    );
    const chips = el('div', 'viz3d-neighbor-chips');
    chainIds.forEach(function (id, index) {
      if (index > 0) chips.append(textEl('span', 'viz3d-chain-arrow', '→'));
      const anchor = id === state.selectedId;
      const chip = textEl('button', 'viz3d-neighbor-chip', (anchor ? '★ #' : '#') + id);
      chip.type = 'button';
      chip.setAttribute('data-memory-id', String(id));
      chips.append(chip);
    });
    block.append(chips);
    body.append(block);
  }

  const neighbors = Array.from(state.adjacency.get(point.id) || []);
  if (neighbors.length) {
    const block = el('div', 'viz3d-neighbors');
    block.append(textEl('h5', 'viz3d-neighbors-title', '一跳邻居'));
    const chips = el('div', 'viz3d-neighbor-chips');
    neighbors.slice(0, 8).forEach(function (id) {
      const chip = textEl('button', 'viz3d-neighbor-chip', '#' + id);
      chip.type = 'button';
      chip.setAttribute('data-memory-id', String(id));
      chips.append(chip);
    });
    block.append(chips);
    body.append(block);
  }

  const semanticNeighbors = (state.semanticAdjacency.get(point.id) || []).slice(0, 6);
  if (semanticNeighbors.length) {
    const block = el('div', 'viz3d-neighbors viz3d-semantic-neighbors');
    block.append(textEl('h5', 'viz3d-neighbors-title', '语义相关节点'));
    const chips = el('div', 'viz3d-neighbor-chips');
    semanticNeighbors.forEach(function (entry) {
      const chip = textEl(
        'button',
        'viz3d-neighbor-chip',
        '#' + entry.id + ' · ' + finite(entry.similarity, 0).toFixed(2)
      );
      chip.type = 'button';
      chip.setAttribute('data-memory-id', String(entry.id));
      chips.append(chip);
    });
    block.append(chips);
    body.append(block);
  }

  const open = textEl('button', 'viz3d-button viz3d-open-memory', '在记忆库中打开详情');
  open.type = 'button';
  open.setAttribute('data-open-memory', '1');
  body.append(open);
}

function renderLegend(state) {
  const legend = state.shell.legend;
  clearNode(legend);
  const theme = state.theme || readTheme();
  const title = el('div', 'viz3d-legend-head');
  const dimension = state.colorBy === 'kind'
    ? '记忆类型'
    : (state.catalogById[state.colorBy] || {}).label || state.colorBy;
  title.append(textEl('span', 'viz3d-legend-title', '颜色 · ' + dimension));
  legend.append(title);
  const items = el('div', 'viz3d-legend-items');

  if (state.colorBy === 'kind') {
    Object.keys(KIND_META).forEach(function (kind) {
      const item = el('span', 'viz3d-legend-item');
      const swatch = el('span', 'viz3d-swatch');
      swatch.style.background = kindColor(kind, theme);
      item.append(swatch, textEl('span', null, KIND_META[kind].label));
      items.append(item);
    });
  } else if (state.colorBy === 'confidence_tier') {
    CONFIDENCE_META.forEach(function (entry) {
      const item = el('span', 'viz3d-legend-item');
      const swatch = el('span', 'viz3d-swatch');
      swatch.style.background = theme.dark ? entry[3] : entry[2];
      item.append(swatch, textEl('span', null, entry[1]));
      items.append(item);
    });
  } else if (state.colorBy === 'kind_layer') {
    KIND_LAYER_META.forEach(function (entry) {
      const item = el('span', 'viz3d-legend-item');
      const swatch = el('span', 'viz3d-swatch');
      swatch.style.background = theme.dark ? entry[3] : entry[2];
      item.append(swatch, textEl('span', null, entry[1]));
      items.append(item);
    });
  } else if ((state.catalogById[state.colorBy] || {}).kind === 'categorical') {
    const nebulaActive = dominantNebulaActive(state);
    if (nebulaActive) {
      const item = el('span', 'viz3d-legend-item');
      const band = el('span', 'viz3d-legend-nebula-band');
      band.style.display = 'block';
      band.style.width = '34px';
      band.style.height = '9px';
      band.style.borderRadius = '999px';
      band.style.background = nebulaGradientCss(theme);
      band.style.boxShadow = theme.dark
        ? '0 0 0 1px rgba(226,232,240,0.18)'
        : '0 0 0 1px rgba(15,23,42,0.12)';
      item.append(band, textEl('span', null, '语义方位星云色带'));
      items.append(item);
    }
    const values = Array.from(
      new Set(state.points.map(function (point) { return point.metrics[state.colorBy]; }))
    ).sort(function (left, right) { return Number(left) - Number(right); }).slice(0, 8);
    values.forEach(function (value) {
      if (nebulaActive && String(value) === state.dominantCluster.value) return;
      const item = el('span', 'viz3d-legend-item');
      const swatch = el('span', 'viz3d-swatch');
      swatch.style.background = categoricalColor(value, state.colorBy, theme);
      item.append(swatch, textEl('span', null, '簇 ' + value));
      items.append(item);
    });
  } else {
    const values = state.points.map(function (point) { return metricRaw(point, state.colorBy); });
    const low = values.length ? Math.min.apply(null, values) : 0;
    const high = values.length ? Math.max.apply(null, values) : 1;
    const gradient = el('span', 'viz3d-legend-gradient');
    gradient.style.background = 'linear-gradient(90deg, ' + numericColor(0, theme) + ', ' + numericColor(1, theme) + ')';
    const range = el('span', 'viz3d-legend-range');
    range.append(
      textEl('span', null, formatNumber(low)),
      textEl('span', null, formatNumber(high))
    );
    const item = el('span', 'viz3d-legend-continuous');
    item.append(gradient, range);
    items.append(item);
  }
  legend.append(items);
  const sizeLabel = (state.catalogById[state.sizeBy] || {}).label || state.sizeBy;
  legend.append(textEl('div', 'viz3d-legend-note', '大小 · ' + sizeLabel));
  legend.append(
    textEl('div', 'viz3d-legend-note', '连线 · 蓝线语义相似 / 金线已确认一跳关联')
  );
}

function setStatus(state, message, tone) {
  state.shell.status.textContent = message;
  state.shell.status.setAttribute('data-tone', tone || 'info');
}

async function refresh(state, options) {
  if (state.destroyed) return null;
  const opts = options || {};
  if (opts.query !== undefined) state.query = opts.query ? String(opts.query) : '';
  if (state.abort) state.abort.abort();
  const controller = new AbortController();
  state.abort = controller;
  state.loading = true;
  setStatus(state, state.query ? '正在检索并重建三维坐标…' : '正在构建三维坐标…');
  state.shell.panel.classList.add('is-loading');
  try {
    let raw;
    const payload = buildPayload(state);
    if (typeof state.options.loader === 'function') {
      raw = await state.options.loader(payload, controller.signal);
    } else {
      raw = await apiRequest(state.options.apiPath || DEFAULT_API_PATH, {
        method: 'POST',
        body: payload,
        signal: controller.signal,
      });
    }
    if (controller.signal.aborted || state.destroyed) return null;
    applyData(state, raw, { animate: true });
    return raw;
  } catch (error) {
    if (controller.signal.aborted || state.destroyed) return null;
    state.shell.panel.classList.remove('is-loading');
    if (state.query) {
      state.localQuery = state.query;
      updateQueryHits(state);
      renderInspector(state);
      requestRender(state);
      setStatus(state, '三维接口暂不可用，已改用本地词法高亮。', 'warn');
      state.shell.empty.hidden = state.points.length > 0;
      if (!state.points.length) {
        state.shell.empty.hidden = false;
        state.shell.empty.textContent = '三维可视化接口暂不可用。';
      }
    } else if (!state.points.length) {
      state.shell.empty.hidden = false;
      state.shell.empty.textContent = '三维可视化接口暂不可用。';
      setStatus(state, (error && error.message) || '三维数据加载失败。', 'error');
      requestRender(state);
    } else {
      setStatus(state, (error && error.message) || '三维数据加载失败。', 'error');
    }
    return null;
  } finally {
    if (state.abort === controller) {
      state.loading = false;
      state.shell.panel.classList.remove('is-loading');
    }
  }
}

function destroy(state) {
  if (state.destroyed) return;
  state.destroyed = true;
  if (state.abort) state.abort.abort();
  if (state.raf) cancelAnimationFrame(state.raf);
  clearTimeout(state.queryTimer);
  clearTimeout(state.saveTimer);
  if (state.themeObserver) state.themeObserver.disconnect();
  if (state.resizeObserver) state.resizeObserver.disconnect();
  state.disposers.forEach(function (dispose) {
    try {
      dispose();
    } catch (error) {
      /* Individual listener cleanup must not block the rest. */
    }
  });
  state.disposers = [];
  if (instances.get(state.root) && instances.get(state.root).state === state) {
    instances.delete(state.root);
  }
  if (activeController && activeController.state === state) activeController = null;
  if (state.shell.panel.parentNode) state.shell.panel.parentNode.removeChild(state.shell.panel);
}
