/**
 * Interactive Spotlight Walkthrough Tour (zero-CDN).
 * Highlights real UI regions step-by-step across tabs with a glowing cutout spotlight,
 * smart viewport-clamped step card, progress dots, Prev/Next/Skip controls, and Esc support.
 */
import { el, state } from './api.js';

const STEPS = [
  {
    tab: null,
    selector: '#statusPills',
    fallback: '.topbar',
    titleZh: '欢迎使用 SynapseVault · 实时状态与浅色/深色切换',
    titleEn: 'Welcome · Live Status & Theme Switch',
    descZh: '顶部状态栏实时显示当前角色、活跃记忆数、收件箱待整理数、全局版本号及守护进程内存占用（零显存 ~20MB）；右侧按钮支持一键切换「浅色 / 深色」主题与中英文界面。',
    descEn: 'The topbar shows role, active memories, inbox queue, revision, and live RAM (~20 MB, 0 VRAM). Use the right-side controls to switch Light/Dark theme or language anytime.',
  },
  {
    tab: null,
    selector: '.pill-review',
    fallback: '#statusPills',
    titleZh: '可点击入口：高影响「记忆冲突 & 环境配置」逐条弹窗',
    titleEn: 'Clickable Pill: Conflict & Machine-Env Decision Popup',
    descZh: '这个金色呼吸胶囊是可以点击的！当系统检测到互相矛盾的记忆（方案 A vs 方案 B）或本机路径/代理配置时，它会亮起提醒。点开弹窗后，系统已按「人工确认 > 代码实测 > 文档 > 推断」自动标出「★ 推荐默认」，支持「上一条 / 下一条」逐条核对、改选另一方、保留双方共存，或「一键按推荐默认」全部处理。',
    descEn: 'This pulsing amber pill is clickable! Whenever contradicting memories (Side A vs Side B) or machine-local paths/proxies are detected, click it to open the 1-by-1 popup with ★ Default Pick, Prev/Next navigation, Keep Both, and 1-click Resolve Defaults.',
  },
  {
    tab: 'agents',
    selector: '[data-tour="agents-list"]',
    fallback: '.agent-row',
    titleZh: '第 1 步：一键接入并自动写入 AI 助手配置',
    titleEn: 'Step 1: Connect & Auto-Write AI Agent Config',
    descZh: '为 Antigravity、Cursor、Codex、Claude 或 dsh 点击「一键接入」签发密钥后，状态会显示「⏳ 待粘贴生效」；点开配置区内的「⚡ 一键自动写入配置」即可先预览差异、自动备份原文件并安全合并写入，重启对应软件收到首次请求后自动变为绿色「● 已生效」。',
    descEn: 'Click Connect to issue a token (status shows ⏳ Awaiting Config until the agent sends its first request). Use ⚡ Auto-Write Config to preview, auto-backup, and merge safely, then restart the agent to turn ● Live.',
  },
  {
    tab: 'agents',
    selector: '[data-tour="agents-toolbar"]',
    fallback: '[data-tour="agents-list"]',
    titleZh: '第 2 步：只读导入本机历史会话（可选）',
    titleEn: 'Step 2: Import Local History (Read-Only)',
    descZh: '这里可选择历史导入去向（推荐先进收件箱）、添加自定义扫描目录或刷新本机旧会话。每个 Agent 下方勾选「全部历史会话」或「按条挑选会话」即可导入，全程严格只读，绝不改动原软件文件。',
    descEn: 'Pick where imported history lands (Inbox recommended), add custom log folders, or select individual sessions per Agent. Strictly read-only — source files are never modified.',
  },
  {
    tab: 'memories',
    selector: '[data-tour="memories-filters"]',
    fallback: '.card',
    titleZh: '第 3 步：按模块检索与「⋯」精细治理',
    titleEn: 'Step 3: Module Filtering & "⋯" Row Actions',
    descZh: '记忆默认按时间倒序展示；在模块下拉框中选定某个项目，即可严格只看该模块的记忆。每条记忆右侧点击「⋯」可一键编辑修订、📌 设红线（每轮必注）、🔒 永久保鲜（永不衰减）、⬆ 晋升全局或查看历史版本。',
    descEn: 'Browse chronologically or filter strictly to one module via the dropdown. Click "⋯" on any row to Edit, 📌 Pin Guardrail, 🔒 Mark Decay-Immune, ⬆ Promote to Global, or inspect revisions.',
  },
  {
    tab: 'topics',
    selector: '[data-tour="modules-card"]',
    fallback: '.card',
    titleZh: '第 4 步：模块化记忆包（随时挂载 / 卸挂）',
    titleEn: 'Step 4: Modular Memory Packs',
    descZh: '核心常驻记忆 (personal)、本机环境 (env:<machine>) 与各项目模块完全隔离管理。项目或客户完工后，一键「解除挂载」即可退出后续 AI 注入且零数据丢失；「⋯」里还可给模块重命名备注或批量归档。',
    descEn: 'Core (personal), machine env (env:<machine>), and project packs stay cleanly isolated. Unmount finished projects in one click with zero data loss, or rename/archive via "⋯".',
  },
  {
    tab: 'inbox',
    selector: '[data-tour="inbox-queue"]',
    fallback: '.card',
    titleZh: '第 5 步：收件箱缓冲与高影响决策弹窗',
    titleEn: 'Step 5: Staging Inbox & Conflict Arbitration',
    descZh: '各 Agent 捕获的草稿会先进入收件箱，由人工或自动整理提炼入库。一旦发现互相矛盾的记忆或本机路径/代理配置，系统会自动给出「★ 推荐默认」并弹窗交由你逐条确认（支持上一条/下一条与一键按默认处理）。',
    descEn: 'Captured drafts stage here before promotion. Contradicting facts and machine-local configs surface in the review modal with a highlighted ★ Default Pick and Prev/Next navigation.',
  },
  {
    tab: 'graph2d',
    selector: '[data-tour="graph-stage"]',
    fallback: '.graph-card',
    titleZh: '第 6 步：2D / 3D 模块关系图谱',
    titleEn: 'Step 6: 2D / 3D Module & Relation Graph',
    descZh: '一键切换「2D 平面 / 3D 星图」，鼠标悬停任意节点自动高亮同属一个模块的记忆脉络，直观查看冲突/取代/细化连线；点击节点可在右侧检视器查看全文、聚焦同模块、复制或跳转关联记忆。',
    descEn: 'Toggle 2D / 3D views, hover any node to highlight its entire module cluster and relation edges (contradicts/supersedes/elaborates), and click to inspect details, focus the module, copy, or jump to neighbors.',
  },
  {
    tab: 'settings',
    selector: '[data-tour="settings-budget"]',
    fallback: '.card',
    titleZh: '第 7 步：注入预算、三档检索与全自动整理',
    titleEn: 'Step 7: Recall Budget, 3-Tier Engine & Automation',
    descZh: '按需平衡每轮 Token 消耗与召回深度（支持省流/均衡/深度预设及自适应弹性截断）。往下还可切换三档检索模式（默认 Tier 0 零显存开箱即用）、开启只读增量监听与 LLM 自动整理。恭喜完成全部引导！',
    descEn: 'Tune per-turn injection budget and adaptive cutoff, switch 3-Tier retrieval (Tier 0 zero-VRAM default), and optionally enable read-only auto-watch and LLM auto-curation.',
  },
];

let activeController = null;

function waitForTarget(selector, fallback, timeoutMs = 700) {
  return new Promise((resolve) => {
    const started = performance.now();
    const check = () => {
      const node = document.querySelector(selector) || (fallback ? document.querySelector(fallback) : null);
      if (node) {
        const r = node.getBoundingClientRect();
        if (r.width > 12 && r.height > 12) { resolve(node); return; }
      }
      if (performance.now() - started >= timeoutMs) { resolve(node || document.querySelector('.main') || document.body); return; }
      requestAnimationFrame(check);
    };
    requestAnimationFrame(check);
  });
}

export function stopSpotlightTour() {
  if (activeController) {
    activeController.cleanup();
    activeController = null;
  }
}

export function isTourActive() {
  return Boolean(activeController);
}

export function refreshTourLanguage() {
  if (activeController && typeof activeController.refreshLang === 'function') {
    activeController.refreshLang();
  }
}

export async function startSpotlightTour({ navigateTo, startStep = 0 } = {}) {
  stopSpotlightTour();
  const hasReviewPill = Boolean(document.querySelector('.pill-review'));
  const activeSteps = STEPS.filter((s) => s.selector !== '.pill-review' || hasReviewPill);
  let stepIdx = Math.max(0, Math.min(activeSteps.length - 1, startStep));
  let curTarget = null;
  let seq = 0;

  const blocker = el('div', { className: 'tour-blocker' });
  const spotlight = el('div', { className: 'tour-spotlight' });
  const card = el('div', { className: 'tour-card', role: 'dialog', 'aria-modal': 'true', tabindex: '-1' });
  document.body.append(blocker, spotlight, card);

  const positionElements = () => {
    if (!curTarget || !document.body.contains(curTarget)) return;
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const raw = curTarget.getBoundingClientRect();
    const topbar = document.querySelector('.topbar');
    const isTopbarTarget = Boolean(topbar && (curTarget === topbar || topbar.contains(curTarget)));
    const minTop = isTopbarTarget ? 6 : Math.max(8, (topbar ? topbar.getBoundingClientRect().bottom : 58) + 6);
    const pad = 8;
    const top = Math.max(minTop, Math.min(vh - 60, raw.top - pad));
    const left = Math.max(8, Math.min(vw - 56, raw.left - pad));
    const availH = Math.max(36, vh - top - 16);
    const height = Math.max(36, Math.min(raw.height + pad * 2, availH, Math.round(vh * 0.56)));
    const width = Math.max(40, Math.min(raw.width + pad * 2, vw - left - 16));

    spotlight.style.top = `${top}px`;
    spotlight.style.left = `${left}px`;
    spotlight.style.width = `${width}px`;
    spotlight.style.height = `${height}px`;

    const cw = Math.min(390, vw - 24);
    card.style.width = `${cw}px`;
    const ch = card.offsetHeight || 220;
    const spaceBelow = vh - (top + height) - 16;
    const spaceAbove = top - minTop - 8;

    let cardTop;
    if (spaceBelow >= ch + 12) cardTop = top + height + 14;
    else if (spaceAbove >= ch + 12) cardTop = top - ch - 14;
    else cardTop = Math.max(minTop, Math.min(vh - ch - 12, vh - ch - 18));

    const idealLeft = left + width / 2 - cw / 2;
    const cardLeft = Math.max(12, Math.min(vw - cw - 12, idealLeft));
    card.style.top = `${cardTop}px`;
    card.style.left = `${cardLeft}px`;
  };

  const renderCard = () => {
    const zh = state.lang === 'zh';
    const step = activeSteps[stepIdx];
    const isFirst = stepIdx === 0;
    const isLast = stepIdx === activeSteps.length - 1;
    card.innerHTML = '';

    const dots = activeSteps.map((_, idx) => el('button', {
      type: 'button',
      className: `tour-dot${idx === stepIdx ? ' active' : ''}`,
      title: `${idx + 1} / ${activeSteps.length}`,
      'aria-label': `Step ${idx + 1}`,
      onClick: () => goToStep(idx),
    }));

    card.append(
      el('div', { className: 'row-between', style: 'margin-bottom:8px;' }, [
        el('span', { className: 'pill pill-rec', text: zh ? `新手引导 · ${stepIdx + 1} / ${activeSteps.length}` : `Tour · ${stepIdx + 1} / ${activeSteps.length}` }),
        el('button', { type: 'button', className: 'btn btn-sm btn-ghost', text: '×', title: zh ? '退出引导 (Esc)' : 'Close (Esc)', onClick: stopSpotlightTour }),
      ]),
      el('div', { className: 'tour-title', text: zh ? step.titleZh : step.titleEn }),
      el('div', { className: 'tour-desc', text: zh ? step.descZh : step.descEn }),
      el('div', { className: 'tour-dots' }, dots),
      el('div', { className: 'row-between', style: 'margin-top:12px;' }, [
        el('button', { type: 'button', className: 'btn btn-sm btn-ghost', text: zh ? '跳过引导' : 'Skip Tour', onClick: stopSpotlightTour }),
        el('div', { className: 'row' }, [
          !isFirst
            ? el('button', { type: 'button', className: 'btn btn-sm', text: zh ? '← 上一步' : '← Back', onClick: () => goToStep(stepIdx - 1) })
            : null,
          el('button', {
            type: 'button',
            className: 'btn btn-sm btn-primary',
            text: isLast ? (zh ? '✓ 完成引导' : '✓ Finish') : (zh ? '下一步 →' : 'Next →'),
            onClick: () => { if (isLast) stopSpotlightTour(); else goToStep(stepIdx + 1); },
          }),
        ]),
      ]),
    );
  };

  const goToStep = async (nextIdx) => {
    const mySeq = ++seq;
    stepIdx = Math.max(0, Math.min(activeSteps.length - 1, nextIdx));
    const step = activeSteps[stepIdx];
    if (step.tab && state.activeTab !== step.tab && typeof navigateTo === 'function') {
      await navigateTo(step.tab);
    }
    if (mySeq !== seq || !activeController) return;
    curTarget = await waitForTarget(step.selector, step.fallback);
    if (mySeq !== seq || !activeController) return;
    if (curTarget && curTarget !== document.body && step.tab) {
      curTarget.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    }
    renderCard();
    positionElements();
    card.focus({ preventScroll: true });
    setTimeout(() => { if (mySeq === seq && activeController) positionElements(); }, 280);
  };

  const onKey = (ev) => {
    if (ev.key === 'Escape') { ev.stopPropagation(); stopSpotlightTour(); }
    else if (ev.key === 'ArrowRight' && stepIdx < activeSteps.length - 1) goToStep(stepIdx + 1);
    else if (ev.key === 'ArrowLeft' && stepIdx > 0) goToStep(stepIdx - 1);
  };
  const onReposition = () => positionElements();

  window.addEventListener('resize', onReposition);
  window.addEventListener('scroll', onReposition, true);
  window.addEventListener('keydown', onKey, true);

  activeController = {
    refreshLang: async () => {
      const step = activeSteps[stepIdx];
      curTarget = await waitForTarget(step.selector, step.fallback, 450);
      renderCard();
      positionElements();
    },
    cleanup: () => {
      window.removeEventListener('resize', onReposition);
      window.removeEventListener('scroll', onReposition, true);
      window.removeEventListener('keydown', onKey, true);
      blocker.remove();
      spotlight.remove();
      card.remove();
    },
  };

  await goToStep(stepIdx);
}
