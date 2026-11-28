/**
 * View 6: 3-Tier Retrieval Settings, Encrypted Backup, and Optional Persona Observer Toggle (default OFF).
 */
import { el, helpIcon, showToast, state, t } from '../lib/api.js';

export async function renderSettingsView(root, { refreshStatus }) {
  // 1. 3-Tier Embedding Config
  const eCard = el('div', { className: 'card' });
  const tierSel = el('select', {}, [
    el('option', { value: 'tier0', text: 'Tier 0 · Zero-Model (~15 MB RAM, 0 VRAM)' }),
    el('option', { value: 'tier1a', text: 'Tier 1A · Cloud /v1/embeddings API (750ms Race)' }),
    el('option', { value: 'tier1b', text: 'Tier 1B · Local On-Demand llama-server GGUF (0 Idle VRAM)' }),
  ]);
  const urlIn = el('input', { type: 'text', placeholder: 'https://api.example.com/v1/embeddings' });
  const modelIn = el('input', { type: 'text', placeholder: 'text-embedding-3-small / Qwen3-Embedding-0.6B' });
  const keyIn = el('input', { type: 'password', placeholder: 'API Key (never echoed back)' });
  const llamaIn = el('input', { type: 'text', placeholder: 'Path to llama-server binary' });
  const ggufIn = el('input', { type: 'text', placeholder: 'Path to local .gguf model' });
  const eInfo = el('p', { className: 'muted' });

  const loadEmbed = async () => {
    try {
      const cfg = await state.api.request('GET', '/v1/config/embedding');
      tierSel.value = cfg.tier_mode || 'tier0';
      urlIn.value = cfg.url || '';
      modelIn.value = cfg.model || '';
      llamaIn.value = cfg.llama_server || '';
      ggufIn.value = cfg.model_path || '';
      eInfo.textContent = `Active: ${cfg.active_tier} · Key saved: ${cfg.has_api_key ? 'Yes' : 'No'} · Fingerprint: ${cfg.active_fingerprint || 'none'}`;
    } catch (e) { eInfo.textContent = e.message; }
  };

  eCard.append(
    el('h3', {}, [t('settings.embedTitle'), helpIcon('tiers')]),
    eInfo,
    el('div', { className: 'grid-2' }, [
      el('label', { className: 'field' }, ['Retrieval Tier', tierSel]),
      el('label', { className: 'field' }, ['Endpoint URL (Tier 1A)', urlIn]),
      el('label', { className: 'field' }, ['Model Name', modelIn]),
      el('label', { className: 'field' }, ['API Key (write-only)', keyIn]),
      el('label', { className: 'field' }, ['llama-server Binary (Tier 1B)', llamaIn]),
      el('label', { className: 'field' }, ['GGUF Model Path (Tier 1B)', ggufIn]),
    ]),
    el('div', { className: 'row' }, [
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
            showToast('Embedding config updated');
            await refreshStatus();
            await loadEmbed();
          } catch (e) { showToast(e.message); }
        },
      }),
      el('button', {
        className: 'btn',
        text: t('settings.testBtn'),
        onClick: async () => {
          try {
            const r = await state.api.request('POST', '/v1/config/embedding/test', { url: urlIn.value.trim(), model: modelIn.value.trim(), api_key: keyIn.value.trim() || undefined });
            showToast(`OK: dim=${r.dim}, ${r.latency_ms}ms`);
          } catch (e) { showToast(e.message); }
        },
      }),
      el('button', {
        className: 'btn',
        text: t('settings.backfillBtn'),
        onClick: async () => {
          try {
            const r = await state.api.request('POST', '/v1/config/embedding/backfill', {});
            showToast(`Backfill accepted=${r.accepted}, elapsed=${r.elapsed_ms}ms`);
          } catch (e) { showToast(e.message); }
        },
      }),
    ]),
  );

  // 2. Encrypted Backup
  const bCard = el('div', { className: 'card' });
  const bPass = el('input', { type: 'password', placeholder: 'Optional passphrase (>=8 chars) for portable backup' });
  const bOut = el('pre', { className: 'code hidden' });
  bCard.append(
    el('h3', { text: t('settings.backupTitle') }),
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
            showToast('Backup created');
          } catch (e) { showToast(e.message); }
        },
      }),
    ]),
    bOut,
  );

  // 3. Optional Persona Observer Toggle (hidden subpanel when OFF)
  const oCard = el('div', { className: 'card' });
  const oBody = el('div');
  const loadObserver = async () => {
    oBody.innerHTML = '';
    try {
      const res = await state.api.request('GET', '/v1/optional/persona-observer/toggle');
      const enabled = Boolean(res.enabled);
      oBody.appendChild(el('div', { className: 'row-between' }, [
        el('span', { className: enabled ? 'pill pill-ok' : 'pill', text: enabled ? 'Status: ON' : 'Status: OFF (zero sidecar)' }),
        el('button', {
          className: enabled ? 'btn btn-danger btn-sm' : 'btn btn-primary btn-sm',
          text: enabled ? 'Disable (OFF)' : 'Enable (ON)',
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
              showToast(`Scan: ${sc.status} (${sc.reason || 'ok'})`);
              await loadObserver();
            },
          }),
        ]));
        for (const sg of res.suggestions || []) {
          const btns = sg.status === 'pending' ? el('div', { className: 'row' }, [
            el('button', { className: 'btn btn-sm btn-primary', text: 'Accept -> Draft', onClick: async () => { await state.api.request('POST', '/v1/optional/persona-observer/decide', { suggestion_id: sg.id, decision: 'accept' }); await loadObserver(); } }),
            el('button', { className: 'btn btn-sm', text: 'Reject (30d)', onClick: async () => { await state.api.request('POST', '/v1/optional/persona-observer/decide', { suggestion_id: sg.id, decision: 'reject' }); await loadObserver(); } }),
            el('button', { className: 'btn btn-sm btn-danger', text: 'Dismiss Forever', onClick: async () => { await state.api.request('POST', '/v1/optional/persona-observer/decide', { suggestion_id: sg.id, decision: 'dismiss_forever' }); await loadObserver(); } }),
          ]) : el('span', { className: 'muted', text: `status: ${sg.status}` });
          oBody.appendChild(el('div', { className: 'card', style: 'margin-top:8px;' }, [
            el('div', { text: `#${sg.id} [${sg.dimension}] ${sg.reason}` }),
            el('pre', { className: 'code', text: (sg.diff?.unified || []).join('\n') || sg.proposed_content }),
            btns,
          ]));
        }
      }
    } catch (e) {
      oBody.appendChild(el('p', { className: 'err', text: e.message }));
    }
  };
  oCard.append(el('h3', {}, [t('settings.observerTitle'), helpIcon('personaObserver')]), oBody);

  root.append(eCard, bCard, oCard);
  await Promise.all([loadEmbed(), loadObserver()]);
}
