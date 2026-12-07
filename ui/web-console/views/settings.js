/**
 * View 6: Dynamic 3-Tier Retrieval Settings (adapts visible fields per tier),
 * Encrypted Hot Backup, and Optional Persona Observer Toggle (default OFF).
 */
import { el, friendlyError, helpIcon, showToast, state, t } from '../lib/api.js';
import { buildAutostartCard, buildUpdateSettingsCard } from '../lib/update_panel.js';

export async function renderSettingsView(root, { refreshStatus }) {
  const zh = state.lang === 'zh';

  // 0. Custom Recall Injection Budget (Presets + Global + Per-Client Overrides)
  const rCard = el('div', { className: 'card', 'data-tour': 'settings-budget' });
  const rStatus = el('p', { className: 'muted', style: 'margin:4px 0 10px;' });
  const rLimitIn = el('input', { type: 'number', min: '1', max: '15', value: '4', style: 'width:80px;' });
  const rGuarIn = el('input', { type: 'number', min: '0', max: '5', value: '1', style: 'width:80px;' });
  const rCharsIn = el('input', { type: 'number', min: '240', max: '8000', step: '100', value: '1400', style: 'width:100px;' });
  const rLamIn = el('input', { type: 'number', min: '0.05', max: '1.0', step: '0.05', value: '0.72', style: 'width:84px;' });
  const rMmrChk = el('input', { type: 'checkbox', checked: true });
  const rAdapChk = el('input', { type: 'checkbox', checked: true });
  const rMinScoreIn = el('input', { type: 'number', min: '0.0', max: '1.0', step: '0.05', value: '0.25', style: 'width:84px;' });
  const rMinRatioIn = el('input', { type: 'number', min: '0.0', max: '1.0', step: '0.05', value: '0.45', style: 'width:84px;' });
  const rClientIn = el('input', { type: 'text', placeholder: zh ? '留空=全局默认，或填 cursor / claude-code' : 'Blank = global, or e.g. cursor / claude-code', style: 'min-width:250px;' });
  const rOverridesBox = el('div', { style: 'margin-top:8px;' });

  const updateBudgetPreview = () => {
    const lim = Math.max(1, Math.min(15, Number(rLimitIn.value) || 4));
    const chs = Math.max(240, Math.min(8000, Number(rCharsIn.value) || 1400));
    const estTokLo = rAdapChk.checked ? 0 : Math.round(lim * 22);
    const estTokHi = Math.min(Math.round(chs / 2.6), lim * 55);
    const modeTxt = rAdapChk.checked
      ? (zh ? `弹性按需注入（0~${lim} 条，底线 ${rMinScoreIn.value} / 断崖比 ${rMinRatioIn.value}）` : `Adaptive (0-${lim} items, floor ${rMinScoreIn.value} / ratio ${rMinRatioIn.value})`)
      : (zh ? `固定上限 ${lim} 条` : `Fixed up to ${lim} items`);
    rStatus.textContent = zh
      ? `当前配置：${modeTxt}，红线保障位 ${rGuarIn.value} 条，字符上限 ${chs}，预计 ${estTokLo}~${Math.max(estTokLo, estTokHi)} tokens/轮（即时生效）。`
      : `Current budget: ${modeTxt}, ${rGuarIn.value} pinned slots, max ${chs} chars (~${estTokLo}-${Math.max(estTokLo, estTokHi)} tokens/turn).`;
  };
  [rLimitIn, rGuarIn, rCharsIn, rLamIn, rMinScoreIn, rMinRatioIn].forEach((inp) => inp.addEventListener('input', updateBudgetPreview));
  rAdapChk.addEventListener('change', updateBudgetPreview);

  const applyPreset = (vals) => {
    rLimitIn.value = String(vals.limit);
    rGuarIn.value = String(vals.max_guaranteed);
    rCharsIn.value = String(vals.max_chars);
    rLamIn.value = String(vals.mmr_lambda);
    rMmrChk.checked = Boolean(vals.mmr);
    rAdapChk.checked = vals.adaptive !== false;
    rMinScoreIn.value = String(vals.min_score ?? 0.25);
    rMinRatioIn.value = String(vals.min_ratio_to_top ?? 0.45);
    updateBudgetPreview();
  };

  let cachedPresets = {
    lean: { limit: 3, max_guaranteed: 1, max_chars: 900, mmr: true, mmr_lambda: 0.65, adaptive: true, min_score: 0.30, min_ratio_to_top: 0.50 },
    balanced: { limit: 4, max_guaranteed: 1, max_chars: 1400, mmr: true, mmr_lambda: 0.72, adaptive: true, min_score: 0.25, min_ratio_to_top: 0.45 },
    deep: { limit: 8, max_guaranteed: 2, max_chars: 3200, mmr: true, mmr_lambda: 0.78, adaptive: true, min_score: 0.20, min_ratio_to_top: 0.35 },
  };

  let budgetSeq = 0;
  let embedSeq = 0;
  let autoSeq = 0;
  let obsSeq = 0;

  const loadBudget = async () => {
    const mySeq = ++budgetSeq;
    try {
      const res = await state.api.request('GET', '/v1/config/recall-budget');
      if (mySeq !== budgetSeq || !rOverridesBox.isConnected) return;
      if (res.presets) cachedPresets = res.presets;
      const b = res.recall_budget || cachedPresets.balanced;
      applyPreset(b);
      rOverridesBox.innerHTML = '';
      const ovEntries = Object.entries(b.client_overrides || {});
      if (ovEntries.length) {
        rOverridesBox.appendChild(el('div', { className: 'muted', text: zh ? '已生效的单客户端专属预算：' : 'Active per-client overrides:', style: 'margin-bottom:4px;' }));
        for (const [cname, ccfg] of ovEntries) {
          rOverridesBox.appendChild(el('div', { className: 'row-between', style: 'padding:4px 0;border-bottom:1px solid var(--border);' }, [
            el('span', { text: `${cname}: ${ccfg.preset} · limit=${ccfg.limit}, pinned=${ccfg.max_guaranteed}, max_chars=${ccfg.max_chars}, mmr=${ccfg.mmr ? ccfg.mmr_lambda : 'off'}` }),
            el('button', {
              className: 'btn btn-sm btn-danger',
              text: zh ? '移除覆盖' : 'Remove',
              onClick: async () => {
                try {
                  await state.api.request('PUT', '/v1/config/recall-budget', { client_overrides: { [cname]: null } });
                  showToast(zh ? `已移除 ${cname} 的专属预算` : `Removed override for ${cname}`);
                  await loadBudget();
                } catch (e) { showToast(friendlyError(e)); }
              },
            }),
          ]));
        }
      }
    } catch (e) {
      if (mySeq === budgetSeq && rStatus.isConnected) rStatus.textContent = friendlyError(e);
    }
  };

  rCard.append(
    el('h3', { text: zh ? '自定义记忆注入预算（按需平衡 Token 消耗与召回深度）' : 'Custom Recall Injection Budget (Token vs Depth)' }),
    rStatus,
    el('div', { className: 'row', style: 'margin-bottom:10px;flex-wrap:wrap;gap:8px;' }, [
      el('button', { className: 'btn btn-sm', text: zh ? '省流档 (3条 / 900字)' : 'Lean (3 / 900ch)', onClick: () => applyPreset(cachedPresets.lean) }),
      el('button', { className: 'btn btn-sm', text: zh ? '均衡默认 (4条 / 1400字)' : 'Balanced (4 / 1400ch)', onClick: () => applyPreset(cachedPresets.balanced) }),
      el('button', { className: 'btn btn-sm', text: zh ? '深度召回 (8条 / 3200字)' : 'Deep (8 / 3200ch)', onClick: () => applyPreset(cachedPresets.deep) }),
    ]),
    el('div', { className: 'row', style: 'flex-wrap:wrap;gap:12px;margin-bottom:10px;' }, [
      el('label', { className: 'field' }, [zh ? '注入条数 (1~15)' : 'Items (1-15)', rLimitIn]),
      el('label', { className: 'field' }, [zh ? '红线保障位 (0~5)' : 'Pinned Slots (0-5)', rGuarIn]),
      el('label', { className: 'field' }, [zh ? '字符上限 (240~8000)' : 'Max Chars (240-8000)', rCharsIn]),
      el('label', { className: 'field' }, [zh ? 'MMR λ (0.05~1.0)' : 'MMR Lambda', rLamIn]),
      el('label', { className: 'field' }, [zh ? '最低相关分 (0~1)' : 'Min Score', rMinScoreIn]),
      el('label', { className: 'field' }, [zh ? '相对断崖比 (0~1)' : 'Drop-off Ratio', rMinRatioIn]),
      el('label', { className: 'row', style: 'cursor:pointer;margin-top:18px;' }, [rMmrChk, zh ? '开启 MMR 去冗余' : 'Enable MMR']),
      el('label', { className: 'row', style: 'cursor:pointer;margin-top:18px;' }, [rAdapChk, zh ? '自适应弹性截断' : 'Adaptive Cutoff']),
    ]),
    el('div', { className: 'row', style: 'flex-wrap:wrap;gap:10px;' }, [
      rClientIn,
      el('button', {
        className: 'btn btn-primary',
        text: zh ? '保存注入预算' : 'Save Recall Budget',
        onClick: async () => {
          try {
            const cfg = {
              limit: Number(rLimitIn.value) || 4,
              max_guaranteed: Number(rGuarIn.value) || 0,
              max_chars: Number(rCharsIn.value) || 1400,
              mmr: rMmrChk.checked,
              mmr_lambda: Number(rLamIn.value) || 0.72,
              adaptive: rAdapChk.checked,
              min_score: rMinScoreIn.value.trim() === '' ? 0.25 : Number(rMinScoreIn.value),
              min_ratio_to_top: rMinRatioIn.value.trim() === '' ? 0.45 : Number(rMinRatioIn.value),
            };
            const cname = rClientIn.value.trim();
            const payload = cname ? { client_overrides: { [cname]: cfg } } : cfg;
            await state.api.request('PUT', '/v1/config/recall-budget', payload);
            rClientIn.value = '';
            showToast(zh ? (cname ? `已为 ${cname} 保存专属注入预算` : '全局记忆注入预算已保存并即时生效') : 'Recall budget saved');
            await loadBudget();
          } catch (e) { showToast(friendlyError(e)); }
        },
      }),
    ]),
    rOverridesBox,
  );

  // 1. 3-Tier Embedding Config (dynamically adapts by tier!)
  const eCard = el('div', { className: 'card' });
  const tierSel = el('select', {}, [
    el('option', { value: 'tier0', text: zh ? 'Tier 0 · 零模型默认模式（~17 MB 内存，0 显存，推荐新手）' : 'Tier 0 · Zero-Model Default (~17 MB RAM, 0 VRAM)' }),
    el('option', { value: 'tier1a', text: zh ? 'Tier 1A · 云端 /v1/embeddings API（混合召回 + 750ms 降级）' : 'Tier 1A · Cloud /v1/embeddings API (750ms Race)' }),
    el('option', { value: 'tier1b', text: zh ? 'Tier 1B · 本机按需 llama-server GGUF（补齐即退，0 空闲显存）' : 'Tier 1B · Local On-Demand llama-server GGUF (0 Idle VRAM)' }),
  ]);
  const urlIn = el('input', { type: 'text', placeholder: 'https://api.example.com/v1/embeddings' });
  const modelIn = el('input', { type: 'text', placeholder: 'text-embedding-3-small / Qwen3-Embedding-0.6B' });
  const keyIn = el('input', { type: 'password', placeholder: zh ? 'API Key（仅写入保存，永不回显）' : 'API Key (write-only, never echoed)' });
  const llamaIn = el('input', { type: 'text', placeholder: zh ? '本机 llama-server 可执行文件路径' : 'Path to llama-server binary' });
  const ggufIn = el('input', { type: 'text', placeholder: zh ? '本机 .gguf 向量模型文件路径' : 'Path to local .gguf model' });
  const eInfo = el('p', { className: 'muted' });

  const tier0Box = el('div', { className: 'acc-wrap open' }, [el('div', { className: 'acc-inner' }, [el('div', { className: 'ok-banner', text: t('settings.tier0Banner') })])]);
  const tier1aBox = el('div', { className: 'acc-wrap' }, [el('div', { className: 'acc-inner' }, [
    el('p', { className: 'muted', text: t('settings.tier1aHint'), style: 'margin:0 0 8px;' }),
    el('div', { className: 'grid-2' }, [
      el('label', { className: 'field' }, [zh ? 'Embedding API 地址 (Endpoint URL)' : 'Endpoint URL (Tier 1A)', urlIn]),
      el('label', { className: 'field' }, [zh ? '模型名称 (Model Name)' : 'Model Name', modelIn]),
      el('label', { className: 'field' }, [zh ? 'API Key（加密落盘，永不明文回显）' : 'API Key (write-only)', keyIn]),
    ]),
  ])]);
  const tier1bBox = el('div', { className: 'acc-wrap' }, [el('div', { className: 'acc-inner' }, [
    el('p', { className: 'muted', text: t('settings.tier1bHint'), style: 'margin:0 0 8px;' }),
    el('p', {
      className: 'muted',
      style: 'margin:0 0 8px;font-size:12px;',
      text: zh
        ? '没有模型？在项目目录运行 `python deploy/fetch_local_model.py` 一键下载并校验推荐的 Qwen3-Embedding-0.6B（Q8_0，约 610 MiB，Apache-2.0），脚本会打印要填入下方的路径。下载源：HuggingFace 官方 / hf-mirror 镜像 / 本项目 GitHub Release 附件（默认依次自动尝试，可用 `--source hf-mirror` 或 `--source github` 指定；`--list-sources` 查看链接）。另需安装 llama.cpp 提供 llama-server。该模型仅用于向量检索，不能用于「LLM 自动整理」。'
        : 'No model yet? Run `python deploy/fetch_local_model.py` in the project folder to download and verify the recommended Qwen3-Embedding-0.6B (Q8_0, ~610 MiB, Apache-2.0); it prints the paths to paste below. Sources: HuggingFace (official) / hf-mirror / this project\'s GitHub Release attachment (tried in order by default; force one with `--source hf-mirror` or `--source github`, `--list-sources` shows the links). llama.cpp (llama-server) is required separately. This is an embedding model only, not for LLM auto-curation.',
    }),
    el('div', { className: 'grid-2' }, [
      el('label', { className: 'field' }, [zh ? 'llama-server 可执行文件路径' : 'llama-server Binary Path', llamaIn]),
      el('label', { className: 'field' }, [zh ? 'GGUF 向量模型路径' : 'GGUF Model Path', ggufIn]),
    ]),
  ])]);

  const testBtn = el('button', {
    className: 'btn',
    text: t('settings.testBtn'),
    onClick: async () => {
      try {
        const r = await state.api.request('POST', '/v1/config/embedding/test', {
          url: urlIn.value.trim(), model: modelIn.value.trim(), api_key: keyIn.value.trim() || undefined,
        });
        showToast(zh ? `连接成功：维度 ${r.dim}，延迟 ${r.latency_ms} ms` : `OK: dim=${r.dim}, ${r.latency_ms}ms`);
      } catch (e) { showToast(friendlyError(e)); }
    },
  });

  const backfillBtn = el('button', {
    className: 'btn',
    text: t('settings.backfillBtn'),
    onClick: async () => {
      try {
        const r = await state.api.request('POST', '/v1/config/embedding/backfill', {});
        showToast(zh ? `向量补齐完成：入库 ${r.accepted} 条，耗时 ${r.elapsed_ms} ms` : `Backfill accepted=${r.accepted}, elapsed=${r.elapsed_ms}ms`);
      } catch (e) { showToast(friendlyError(e)); }
    },
  });

  const syncTierUI = () => {
    const mode = tierSel.value;
    tier0Box.classList.toggle('open', mode === 'tier0');
    tier1aBox.classList.toggle('open', mode === 'tier1a');
    tier1bBox.classList.toggle('open', mode === 'tier1b');
    testBtn.classList.toggle('hidden', mode !== 'tier1a');
    backfillBtn.classList.toggle('hidden', mode === 'tier0');
  };
  tierSel.addEventListener('change', syncTierUI);

  const loadEmbed = async () => {
    const mySeq = ++embedSeq;
    try {
      const cfg = await state.api.request('GET', '/v1/config/embedding');
      if (mySeq !== embedSeq || !eInfo.isConnected) return;
      tierSel.value = cfg.tier_mode || 'tier0';
      urlIn.value = cfg.url || '';
      modelIn.value = cfg.model || '';
      llamaIn.value = cfg.llama_server || '';
      ggufIn.value = cfg.model_path || '';
      const hasEmbedKey = Boolean(cfg.has_api_key);
      keyIn.classList.toggle('input-saved', hasEmbedKey);
      keyIn.placeholder = hasEmbedKey
        ? (zh ? '✓ API Key 已安全保存（留空保持不变，输入可覆盖）' : '✓ API Key saved (leave blank to keep, type to replace)')
        : (zh ? 'API Key（仅写入保存，永不回显）' : 'API Key (write-only, never echoed)');
      eInfo.textContent = zh
        ? `当前生效引擎: ${cfg.active_tier} · 已存 API Key: ${hasEmbedKey ? '是' : '否'} · 逻辑指纹: ${cfg.active_fingerprint || '无（零模型）'}`
        : `Active: ${cfg.active_tier} · Key saved: ${hasEmbedKey ? 'Yes' : 'No'} · Fingerprint: ${cfg.active_fingerprint || 'none'}`;
      syncTierUI();
    } catch (e) {
      if (mySeq === embedSeq && eInfo.isConnected) eInfo.textContent = friendlyError(e);
    }
  };

  eCard.append(
    el('h3', {}, [t('settings.embedTitle'), helpIcon('tiers')]),
    eInfo,
    el('label', { className: 'field' }, [t('settings.tierLabel'), tierSel]),
    tier0Box,
    tier1aBox,
    tier1bBox,
    el('div', { className: 'row', style: 'margin-top:8px;' }, [
      el('button', {
        className: 'btn btn-primary',
        text: t('common.save'),
        onClick: async () => {
          try {
            const payload = {
              tier_mode: tierSel.value,
              enabled: tierSel.value !== 'tier0',
              url: urlIn.value.trim(),
              model: modelIn.value.trim(),
              llama_server: llamaIn.value.trim(),
              model_path: ggufIn.value.trim(),
            };
            if (keyIn.value.trim()) payload.api_key = keyIn.value.trim();
            await state.api.request('PUT', '/v1/config/embedding', payload);
            keyIn.value = '';
            showToast(zh ? '三档检索配置已保存并立即生效' : 'Embedding config updated');
            await refreshStatus();
            await loadEmbed();
          } catch (e) { showToast(friendlyError(e)); }
        },
      }),
      testBtn,
      backfillBtn,
    ]),
  );

  // 2. Full-Automation: Incremental Read-Only Watcher + Cloud/Local LLM Auto-Curator
  const aCard = el('div', { className: 'card' });
  const watchChk = el('input', { type: 'checkbox' });
  const watchIntIn = el('input', { type: 'number', min: '15', max: '3600', value: '60', style: 'width:90px;' });
  const curateChk = el('input', { type: 'checkbox' });
  const curateIntIn = el('input', { type: 'number', min: '30', max: '3600', value: '120', style: 'width:90px;' });
  const llmUrlIn = el('input', { type: 'text', placeholder: 'https://api.deepseek.com/v1/chat/completions' });
  const llmModelIn = el('input', { type: 'text', placeholder: 'deepseek-chat / gpt-4o-mini / qwen2.5' });
  const llmKeyIn = el('input', { type: 'password', placeholder: zh ? '整理模型 API Key（加密存储，永不回显）' : 'Curator LLM API Key (write-only)' });
  const promoteModeSel = el('select', {}, [
    el('option', { value: 'auto', text: zh ? 'auto · 通用经验自动升格到全局 personal（带防泄漏护栏）' : 'auto · Auto-promote generic lessons to personal (leak-guarded)' }),
    el('option', { value: 'confirm', text: zh ? 'confirm · 拟升格条目先入 personal 收件箱待人工确认' : 'confirm · Stage promotions into personal inbox for review' }),
  ]);
  const aStatus = el('p', { className: 'muted', style: 'margin:4px 0 10px;' });

  const loadAutomation = async () => {
    const mySeq = ++autoSeq;
    try {
      const cfg = await state.api.request('GET', '/v1/config/automation');
      if (mySeq !== autoSeq || !aStatus.isConnected) return;
      watchChk.checked = Boolean(cfg.auto_watch_enabled);
      watchIntIn.value = String(cfg.watch_interval_s || 60);
      curateChk.checked = Boolean(cfg.llm_curate_enabled);
      curateIntIn.value = String(cfg.curate_interval_s || 120);
      llmUrlIn.value = cfg.llm_url || '';
      llmModelIn.value = cfg.llm_model || '';
      promoteModeSel.value = cfg.auto_promote_mode || 'auto';
      const hasKey = Boolean(cfg.has_llm_api_key);
      llmKeyIn.placeholder = hasKey
        ? (zh ? '✓ 密钥已安全保存（留空则保持不变，重新输入可覆盖）' : '✓ Key saved securely (leave blank to keep, type to replace)')
        : (zh ? '整理模型 API Key（加密存储，永不回显）' : 'Curator LLM API Key (write-only)');
      llmKeyIn.classList.toggle('input-saved', hasKey);
      const ready = hasKey && Boolean(cfg.llm_url) && Boolean(cfg.llm_model);
      const st = cfg.status || {};
      const parts = [
        zh ? `后台线程：${cfg.worker_running ? '运行中' : '休眠（零开销）'}` : `Worker: ${cfg.worker_running ? 'running' : 'idle'}`,
        ready
          ? (zh ? `整理模型：✓ 已配好（${cfg.llm_model}）${cfg.llm_curate_enabled ? '' : '，尚未勾选「开启自动整理」'}` : `Curator LLM: ✓ configured (${cfg.llm_model})${cfg.llm_curate_enabled ? '' : ', auto-curate not enabled yet'}`)
          : (zh ? `整理模型：未配好（${hasKey ? '' : '缺 API Key '}${cfg.llm_url ? '' : '缺地址 '}${cfg.llm_model ? '' : '缺模型名'}）` : 'Curator LLM: not ready'),
      ];
      if (st.last_watch_at) parts.push(zh ? `上次增量扫描：${st.last_watch_at}` : `Last watch: ${st.last_watch_at}`);
      if (st.last_curate_at) parts.push(zh ? `上次自动整理：${st.last_curate_at}` : `Last curate: ${st.last_curate_at}`);
      if (st.last_error) parts.push(`⚠ ${st.last_error}`);
      aStatus.textContent = parts.join(' · ');
    } catch (e) { aStatus.textContent = friendlyError(e); }
  };

  aCard.append(
    el('h3', {}, [zh ? '全自动闭环：增量只读监听 & 云端/本地 LLM 自动整理' : 'Automation: Incremental Watcher & LLM Auto-Curator', helpIcon('automation')]),
    el('p', { className: 'muted', text: zh ? '开启后，守护进程会定期只读追踪已挂载 Agent 的新增对话入收件箱，并调用你配置的 OpenAI 兼容 LLM API 自动提炼为高质量记忆与双语检索词。默认关闭（零后台开销）。' : 'Opt-in background incremental watcher (read-only) and OpenAI-compatible LLM inbox curator.', style: 'margin-top:0;' }),
    aStatus,
    el('div', { className: 'row-between', style: 'margin-bottom:8px;padding:8px;border:1px solid var(--border);border-radius:8px;' }, [
      el('div', { className: 'row' }, [
        el('label', { className: 'row', style: 'cursor:pointer;' }, [
          watchChk,
          el('span', { text: zh ? '开启后台增量只读监听（自动追踪已挂载 Agent 新对话进收件箱）' : 'Enable Read-Only Incremental Session Watcher' }),
        ]),
        helpIcon('watchToggle'),
      ]),
      el('div', { className: 'row' }, [
        el('span', { className: 'muted', text: zh ? '周期(秒):' : 'Interval(s):' }),
        watchIntIn,
      ]),
    ]),
    el('div', { style: 'padding:8px;border:1px solid var(--border);border-radius:8px;margin-bottom:8px;' }, [
      el('div', { className: 'row-between', style: 'margin-bottom:8px;' }, [
        el('div', { className: 'row' }, [
          el('label', { className: 'row', style: 'cursor:pointer;' }, [
            curateChk,
            el('span', { text: zh ? '开启云端 / 本地 LLM 自动整理收件箱（自动提炼入库）' : 'Enable Cloud / Local LLM Auto-Curator' }),
          ]),
          helpIcon('llmCurator'),
        ]),
        el('div', { className: 'row' }, [
          el('span', { className: 'muted', text: zh ? '周期(秒):' : 'Interval(s):' }),
          curateIntIn,
        ]),
      ]),
      el('p', {
        className: 'muted',
        style: 'margin:0 0 8px;font-size:12px;',
        text: zh
          ? '提示：自动整理需要稳定输出 JSON、过滤噪声并区分作用域。本地模型建议 ≥ 7B（如 Qwen3-8B / Qwen2.5-7B，经 Ollama / LM Studio / llama-server 接入，API Key 可留空）；≤ 3B 小模型容易误存碎话或解析失败，不建议使用。不强求纯离线时推荐低价云端模型（如 deepseek-chat / qwen-plus / gpt-4o-mini）。'
          : 'Note: Auto-curation requires reliable JSON output, noise filtering, and scope classification. For local models (via Ollama / LM Studio / llama-server, blank API key), >= 7B (e.g. Qwen3-8B / Qwen2.5-7B) is recommended; <= 3B models often mis-store noise or fail JSON parsing. Cheap cloud models (deepseek-chat / gpt-4o-mini) yield cleaner results when offline mode is not required.',
      }),
      el('div', { className: 'grid-2' }, [
        el('label', { className: 'field' }, [zh ? '整理模型 API 地址 (/v1/chat/completions)' : 'Chat Completions Endpoint URL', llmUrlIn]),
        el('label', { className: 'field' }, [zh ? '模型名称 (Model)' : 'Model Name', llmModelIn]),
        el('label', { className: 'field' }, [zh ? 'API Key（加密保存，永不回显）' : 'API Key (write-only)', llmKeyIn]),
        el('label', { className: 'field' }, [zh ? '全局自动升格模式' : 'Global Auto-Promote Mode', promoteModeSel]),
      ]),
    ]),
    el('div', { className: 'row' }, [
      el('button', {
        className: 'btn btn-primary',
        text: zh ? '保存自动化配置' : 'Save Automation',
        onClick: async () => {
          try {
            const payload = {
              auto_watch_enabled: watchChk.checked,
              watch_interval_s: Number(watchIntIn.value || 60),
              llm_curate_enabled: curateChk.checked,
              curate_interval_s: Number(curateIntIn.value || 120),
              llm_url: llmUrlIn.value.trim(),
              llm_model: llmModelIn.value.trim(),
              auto_promote_mode: promoteModeSel.value,
            };
            if (llmKeyIn.value.trim()) payload.llm_api_key = llmKeyIn.value.trim();
            await state.api.request('PUT', '/v1/config/automation', payload);
            llmKeyIn.value = '';
            showToast(zh ? '自动化配置已保存并立即生效' : 'Automation settings saved');
            await loadAutomation();
          } catch (e) { showToast(friendlyError(e)); }
        },
      }),
      el('button', {
        className: 'btn',
        text: zh ? '测试整理 LLM 连通性' : 'Test LLM',
        onClick: async () => {
          try {
            const r = await state.api.request('POST', '/v1/config/automation/test-llm', {
              llm_url: llmUrlIn.value.trim(), llm_model: llmModelIn.value.trim(), llm_api_key: llmKeyIn.value.trim() || undefined,
            });
            showToast(zh ? `LLM 连接成功：${r.model}，延迟 ${r.latency_ms} ms` : `LLM OK: ${r.model} (${r.latency_ms}ms)`);
          } catch (e) { showToast(friendlyError(e)); }
        },
      }),
      el('button', {
        className: 'btn',
        text: zh ? '立即只读扫描增量' : 'Watch Once Now',
        onClick: async () => {
          try {
            const r = await state.api.request('POST', '/v1/config/automation/run-now', { action: 'watch' });
            const w = r.watch || {};
            showToast(zh ? `增量扫描完成：更新 ${w.sessions_imported || 0} 个会话，新入收件箱 ${w.enqueued || 0} 条` : `Watched: +${w.enqueued || 0} turns`);
            await refreshStatus();
            await loadAutomation();
          } catch (e) { showToast(friendlyError(e)); }
        },
      }),
      el('button', {
        className: 'btn',
        text: zh ? '立即用 LLM 整理收件箱（分批清空）' : 'Curate All Inbox Now',
        onClick: async (ev) => {
          const btn = ev.currentTarget;
          const origTxt = btn.textContent;
          btn.disabled = true;
          let totCr = 0; let totCo = 0; let totSk = 0;
          try {
            for (let round = 1; round <= 25 && btn.isConnected; round++) {
              btn.textContent = zh ? `整理中（第 ${round} 批，已处理 ${totCo + totSk} 条）...` : `Curating batch ${round} (${totCo + totSk})...`;
              const r = await state.api.request('POST', '/v1/config/automation/run-now', { action: 'curate', max_items: 20 });
              const c = r.curate || {};
              const co = Number(c.consolidated || 0);
              const sk = Number(c.skipped === true ? 0 : (c.skipped || 0));
              totCr += Number(c.created_memories || 0);
              totCo += co;
              totSk += sk;
              await refreshStatus({ suppressAutoReview: true });
              if ((co + sk) === 0 || c.skipped === true) break;
            }
            showToast(zh ? `LLM 批量整理完成：共提炼入库 ${totCr} 条，归档 ${totCo} 条，过滤噪声 ${totSk} 条` : `Curated all: +${totCr} memories, ${totCo} archived, ${totSk} noise`);
            await loadAutomation();
          } catch (e) { showToast(friendlyError(e)); }
          finally { btn.disabled = false; btn.textContent = origTxt; }
        },
      }),
    ]),
  );

  // 3. Encrypted Backup
  const bCard = el('div', { className: 'card' });
  const bPass = el('input', { type: 'password', placeholder: t('settings.backupPlaceholder'), style: 'flex:1;min-width:300px;' });
  const bOut = el('pre', { className: 'code hidden' });
  bCard.append(
    el('h3', {}, [t('settings.backupTitle'), helpIcon('backup')]),
    el('div', { className: 'row' }, [
      bPass,
      el('button', {
        className: 'btn',
        text: t('settings.backupBtn'),
        onClick: async () => {
          try {
            const body = bPass.value ? { mode: 'passphrase', passphrase: bPass.value } : {};
            const r = await state.api.request('POST', '/v1/backup/create', body);
            bOut.textContent = JSON.stringify(r, null, 2);
            bOut.classList.remove('hidden');
            showToast(zh ? '加密备份创建成功' : 'Backup created');
          } catch (e) { showToast(friendlyError(e)); }
        },
      }),
    ]),
    bOut,
  );

  // 3. Optional Persona Observer Toggle (default OFF)
  const oCard = el('div', { className: 'card' });
  const oBody = el('div');
  const loadObserver = async () => {
    const mySeq = ++obsSeq;
    try {
      const res = await state.api.request('GET', '/v1/optional/persona-observer/toggle');
      if (mySeq !== obsSeq || !oBody.isConnected) return;
      oBody.innerHTML = '';
      const enabled = Boolean(res.enabled);
      oBody.appendChild(el('div', { className: 'row-between' }, [
        el('span', {
          className: enabled ? 'pill pill-ok' : 'pill',
          text: enabled
            ? (zh ? '状态：已开启 (ON)' : 'Status: ON')
            : (zh ? '状态：已关闭 (OFF · 零旁路文件)' : 'Status: OFF (zero sidecar)'),
        }),
        el('button', {
          className: enabled ? 'btn btn-danger btn-sm' : 'btn btn-primary btn-sm',
          text: enabled ? t('settings.disableBtn') : t('settings.enableBtn'),
          onClick: async () => {
            try {
              await state.api.request('PUT', '/v1/optional/persona-observer/toggle', { enabled: !enabled });
              await refreshStatus();
              await loadObserver();
            } catch (e) { showToast(friendlyError(e)); }
          },
        }),
      ]));
      if (enabled) {
        oBody.appendChild(el('div', { style: 'margin-top:10px;' }, [
          el('button', {
            className: 'btn btn-sm',
            text: t('settings.scanBtn'),
            onClick: async () => {
              try {
                const sc = await state.api.request('POST', '/v1/optional/persona-observer/scan', { scope: 'personal' });
                showToast(zh ? `扫描完成：${sc.created ? '已生成新建议' : '暂无新建议'} (${sc.reason || 'ok'})` : `Scan: ${sc.status} (${sc.reason || 'ok'})`);
                await loadObserver();
              } catch (e) { showToast(friendlyError(e)); }
            },
          }),
        ]));
        for (const sg of res.suggestions || []) {
          const decideObs = async (decision, toastOk = false) => {
            try {
              await state.api.request('POST', '/v1/optional/persona-observer/decide', { suggestion_id: sg.id, decision });
              if (toastOk) showToast(t('common.saved'));
              await loadObserver();
            } catch (e) { showToast(friendlyError(e)); }
          };
          const btns = sg.status === 'pending' ? el('div', { className: 'row' }, [
            el('button', { className: 'btn btn-sm btn-primary', text: t('settings.acceptBtn'), onClick: () => decideObs('accept', true) }),
            el('button', { className: 'btn btn-sm', text: t('settings.rejectBtn'), onClick: () => decideObs('reject') }),
            el('button', { className: 'btn btn-sm btn-danger', text: t('settings.dismissBtn'), onClick: () => decideObs('dismiss_forever') }),
          ]) : el('span', { className: 'pill', text: `${zh ? '处理结果' : 'Status'}: ${sg.status}` });
          const preview = zh
            ? `【当前草稿】\n${sg.diff?.before || '（空）'}\n\n【建议修改为】\n${sg.proposed_content}`
            : `Current Draft:\n${sg.diff?.before || '(empty)'}\n\nProposed Draft:\n${sg.proposed_content}`;
          oBody.appendChild(el('div', { className: 'card', style: 'margin-top:8px;' }, [
            el('div', { text: `#${sg.id} [${sg.dimension}] ${sg.reason}` }),
            el('pre', { className: 'code', text: preview }),
            btns,
          ]));
        }
      }
    } catch (e) {
      oBody.appendChild(el('p', { className: 'err', text: friendlyError(e) }));
    }
  };
  oCard.append(el('h3', {}, [t('settings.observerTitle'), helpIcon('personaObserver')]), oBody);

  const { card: asCard, load: loadAutostart } = buildAutostartCard();
  const { card: uCard, load: loadUpdate } = buildUpdateSettingsCard({ refreshStatus });
  root.append(asCard, uCard, rCard, eCard, aCard, bCard, oCard);
  await Promise.all([loadAutostart(), loadUpdate(), loadBudget(), loadEmbed(), loadAutomation(), loadObserver()]);
}
