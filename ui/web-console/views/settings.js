/**
 * View 6: Dynamic 3-Tier Retrieval Settings (adapts visible fields per tier),
 * Encrypted Hot Backup, and Optional Persona Observer Toggle (default OFF).
 */
import { el, friendlyError, helpIcon, showToast, state, t } from '../lib/api.js';

export async function renderSettingsView(root, { refreshStatus }) {
  const zh = state.lang === 'zh';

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

  const tier0Box = el('div', { className: 'ok-banner', text: t('settings.tier0Banner') });
  const tier1aBox = el('div', {}, [
    el('p', { className: 'muted', text: t('settings.tier1aHint'), style: 'margin:0 0 8px;' }),
    el('div', { className: 'grid-2' }, [
      el('label', { className: 'field' }, [zh ? 'Embedding API 地址 (Endpoint URL)' : 'Endpoint URL (Tier 1A)', urlIn]),
      el('label', { className: 'field' }, [zh ? '模型名称 (Model Name)' : 'Model Name', modelIn]),
      el('label', { className: 'field' }, [zh ? 'API Key（加密落盘，永不明文回显）' : 'API Key (write-only)', keyIn]),
    ]),
  ]);
  const tier1bBox = el('div', {}, [
    el('p', { className: 'muted', text: t('settings.tier1bHint'), style: 'margin:0 0 8px;' }),
    el('div', { className: 'grid-2' }, [
      el('label', { className: 'field' }, [zh ? 'llama-server 可执行文件路径' : 'llama-server Binary Path', llamaIn]),
      el('label', { className: 'field' }, [zh ? 'GGUF 向量模型路径' : 'GGUF Model Path', ggufIn]),
    ]),
  ]);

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
    tier0Box.classList.toggle('hidden', mode !== 'tier0');
    tier1aBox.classList.toggle('hidden', mode !== 'tier1a');
    tier1bBox.classList.toggle('hidden', mode !== 'tier1b');
    testBtn.classList.toggle('hidden', mode !== 'tier1a');
    backfillBtn.classList.toggle('hidden', mode === 'tier0');
  };
  tierSel.addEventListener('change', syncTierUI);

  const loadEmbed = async () => {
    try {
      const cfg = await state.api.request('GET', '/v1/config/embedding');
      tierSel.value = cfg.tier_mode || 'tier0';
      urlIn.value = cfg.url || '';
      modelIn.value = cfg.model || '';
      llamaIn.value = cfg.llama_server || '';
      ggufIn.value = cfg.model_path || '';
      eInfo.textContent = zh
        ? `当前生效引擎: ${cfg.active_tier} · 已存 API Key: ${cfg.has_api_key ? '是' : '否'} · 逻辑指纹: ${cfg.active_fingerprint || '无（零模型）'}`
        : `Active: ${cfg.active_tier} · Key saved: ${cfg.has_api_key ? 'Yes' : 'No'} · Fingerprint: ${cfg.active_fingerprint || 'none'}`;
      syncTierUI();
    } catch (e) { eInfo.textContent = friendlyError(e); }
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
  const aStatus = el('p', { className: 'muted', style: 'margin:4px 0 10px;' });

  const loadAutomation = async () => {
    try {
      const cfg = await state.api.request('GET', '/v1/config/automation');
      watchChk.checked = Boolean(cfg.auto_watch_enabled);
      watchIntIn.value = String(cfg.watch_interval_s || 60);
      curateChk.checked = Boolean(cfg.llm_curate_enabled);
      curateIntIn.value = String(cfg.curate_interval_s || 120);
      llmUrlIn.value = cfg.llm_url || '';
      llmModelIn.value = cfg.llm_model || '';
      const st = cfg.status || {};
      const parts = [
        zh ? `后台线程：${cfg.worker_running ? '运行中' : '休眠（零开销）'}` : `Worker: ${cfg.worker_running ? 'running' : 'idle'}`,
        zh ? `已存整理 Key：${cfg.has_llm_api_key ? '是' : '否'}` : `LLM Key: ${cfg.has_llm_api_key ? 'Yes' : 'No'}`,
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
      el('div', { className: 'grid-2' }, [
        el('label', { className: 'field' }, [zh ? '整理模型 API 地址 (/v1/chat/completions)' : 'Chat Completions Endpoint URL', llmUrlIn]),
        el('label', { className: 'field' }, [zh ? '模型名称 (Model)' : 'Model Name', llmModelIn]),
        el('label', { className: 'field' }, [zh ? 'API Key（加密保存，永不回显）' : 'API Key (write-only)', llmKeyIn]),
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
        text: zh ? '立即用 LLM 整理收件箱' : 'Curate Inbox Now',
        onClick: async () => {
          try {
            const r = await state.api.request('POST', '/v1/config/automation/run-now', { action: 'curate' });
            const c = r.curate || {};
            showToast(zh ? `LLM 整理完成：提炼入库 ${c.created_memories || 0} 条，归档 ${c.consolidated || 0} 条，过滤噪声 ${c.skipped || 0} 条` : `Curated: +${c.created_memories || 0} memories`);
            await refreshStatus();
            await loadAutomation();
          } catch (e) { showToast(friendlyError(e)); }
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
    oBody.innerHTML = '';
    try {
      const res = await state.api.request('GET', '/v1/optional/persona-observer/toggle');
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
            await state.api.request('PUT', '/v1/optional/persona-observer/toggle', { enabled: !enabled });
            await refreshStatus();
            await loadObserver();
          },
        }),
      ]));
      if (enabled) {
        oBody.appendChild(el('div', { style: 'margin-top:10px;' }, [
          el('button', {
            className: 'btn btn-sm',
            text: t('settings.scanBtn'),
            onClick: async () => {
              const sc = await state.api.request('POST', '/v1/optional/persona-observer/scan', { scope: 'personal' });
              showToast(zh ? `扫描完成：${sc.created ? '已生成新建议' : '暂无新建议'} (${sc.reason || 'ok'})` : `Scan: ${sc.status} (${sc.reason || 'ok'})`);
              await loadObserver();
            },
          }),
        ]));
        for (const sg of res.suggestions || []) {
          const btns = sg.status === 'pending' ? el('div', { className: 'row' }, [
            el('button', { className: 'btn btn-sm btn-primary', text: t('settings.acceptBtn'), onClick: async () => { await state.api.request('POST', '/v1/optional/persona-observer/decide', { suggestion_id: sg.id, decision: 'accept' }); showToast(t('common.saved')); await loadObserver(); } }),
            el('button', { className: 'btn btn-sm', text: t('settings.rejectBtn'), onClick: async () => { await state.api.request('POST', '/v1/optional/persona-observer/decide', { suggestion_id: sg.id, decision: 'reject' }); await loadObserver(); } }),
            el('button', { className: 'btn btn-sm btn-danger', text: t('settings.dismissBtn'), onClick: async () => { await state.api.request('POST', '/v1/optional/persona-observer/decide', { suggestion_id: sg.id, decision: 'dismiss_forever' }); await loadObserver(); } }),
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

  root.append(eCard, aCard, bCard, oCard);
  await Promise.all([loadEmbed(), loadAutomation(), loadObserver()]);
}
