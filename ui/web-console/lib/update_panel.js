/**
 * Update notification modal (backup-first dry_run preview -> apply -> auto-reconnect)
 * and Settings card for opt-out automatic GitHub release checks.
 */
import { closeDialog, el, friendlyError, openDialog, showToast, state } from './api.js';

function modeLabel(mode, zh) {
  if (mode === 'git') return zh ? 'Git 仓库（fast-forward 安全合并）' : 'Git checkout (fast-forward)';
  if (mode === 'archive') return zh ? '源码包（自动备份旧文件并替换）' : 'Source archive (backup & replace)';
  return zh ? '不支持自升级（请手动更新）' : 'Manual upgrade required';
}

async function waitForDaemonRestart(targetVersion, statusEl, zh) {
  statusEl.textContent = zh
    ? `升级已写入，正在等待服务重启并切换到 v${targetVersion}...`
    : `Upgrade applied. Waiting for daemon to restart on v${targetVersion}...`;
  for (let i = 0; i < 30; i++) {
    await new Promise((r) => setTimeout(r, 1200));
    try {
      const resp = await fetch(`${state.api.baseUrl}/v1/health`, { cache: 'no-store' });
      if (resp.ok) {
        const j = await resp.json().catch(() => null);
        const ver = j?.data?.version || '';
        if (ver) {
          statusEl.textContent = zh
            ? `服务已重启（当前版本 v${ver}），即将刷新控制台...`
            : `Daemon restarted (v${ver}). Reloading console...`;
          setTimeout(() => window.location.reload(), 700);
          return;
        }
      }
    } catch {
      /* daemon is restarting */
    }
  }
  statusEl.textContent = zh
    ? '等待超时，请手动刷新页面或检查本地服务是否已重新启动。'
    : 'Timed out waiting for restart. Refresh the page once the daemon is back.';
}

export async function openUpdateModal({ refreshStatus, onChanged = null } = {}) {
  const zh = state.lang === 'zh';
  const wrap = el('div');
  const statusEl = el('p', { className: 'muted', text: zh ? '正在读取版本信息...' : 'Loading update status...' });
  const contentBox = el('div');
  wrap.append(statusEl, contentBox);
  openDialog(zh ? 'SynapseVault 版本更新' : 'SynapseVault Update', wrap);

  const render = (info) => {
    contentBox.innerHTML = '';
    const latest = info.latest || {};
    const cur = info.current_version || '?';
    const next = info.latest_version || '';
    statusEl.textContent = info.available
      ? (zh ? `当前版本 v${cur} -> 发现新版本 v${next}（${modeLabel(info.install_mode, zh)}）`
        : `Current v${cur} -> New release v${next} (${modeLabel(info.install_mode, zh)})`)
      : (zh ? `当前已是最新版本 v${cur}（${modeLabel(info.install_mode, zh)}）`
        : `Up to date on v${cur} (${modeLabel(info.install_mode, zh)})`);

    if (info.last_error) {
      contentBox.appendChild(el('p', { className: 'err', text: `${zh ? '上次检查失败：' : 'Last check error: '}${info.last_error}` }));
    }

    if (latest.notes) {
      contentBox.appendChild(
        el('div', { style: 'margin:8px 0;' }, [
          el('div', { className: 'muted', text: zh ? `更新日志 (${latest.tag || next})` : `Release notes (${latest.tag || next})`, style: 'margin-bottom:4px;' }),
          el('pre', { className: 'code', text: latest.notes, style: 'max-height:220px;overflow:auto;white-space:pre-wrap;' }),
        ]),
      );
    }

    const planBox = el('div', { style: 'margin:10px 0;' });
    const actions = el('div', { className: 'row', style: 'flex-wrap:wrap;gap:8px;margin-top:10px;' });

    if (info.available && info.install_mode !== 'unsupported') {
      const preBtn = el('button', {
        className: 'btn btn-primary',
        text: zh ? `备份并升级到 v${next}` : `Backup & Upgrade to v${next}`,
        onClick: async () => {
          preBtn.disabled = true;
          planBox.innerHTML = '';
          planBox.appendChild(el('p', { className: 'muted', text: zh ? '正在执行升级前检查...' : 'Running pre-upgrade checks...' }));
          try {
            const plan = await state.api.request('POST', '/v1/update/apply', { dry_run: true });
            planBox.innerHTML = '';
            const steps = (plan.plan || []).map((s, i) => `${i + 1}. ${s}`).join('\n');
            planBox.appendChild(
              el('div', { className: 'hint-box' }, [
                el('div', { text: zh ? '预检通过，即将按以下安全步骤执行（失败自动回滚）：' : 'Pre-check passed. Steps (auto-rollback on failure):', style: 'font-weight:600;margin-bottom:6px;' }),
                el('pre', { className: 'code', text: steps, style: 'margin:0 0 10px;white-space:pre-wrap;' }),
                el('button', {
                  className: 'btn btn-primary',
                  text: zh ? '确认执行升级并重启服务' : 'Confirm Upgrade & Restart',
                  onClick: async (ev) => {
                    ev.currentTarget.disabled = true;
                    statusEl.textContent = zh ? '正在备份数据库并拉取新版本，请稍候...' : 'Backing up vault and applying update...';
                    try {
                      const res = await state.api.request('POST', '/v1/update/apply', { dry_run: false });
                      if (res.restarting) {
                        await waitForDaemonRestart(next, statusEl, zh);
                      } else {
                        statusEl.textContent = zh
                          ? `代码已升级到 v${next}（备份：${res.db_backup_path || '已保存'}），请手动重启守护进程生效。`
                          : `Upgraded to v${next}. Please restart the daemon to activate.`;
                        showToast(zh ? `已升级到 v${next}，重启服务后生效` : `Upgraded to v${next}`);
                      }
                    } catch (e) {
                      planBox.appendChild(el('p', { className: 'err', text: friendlyError(e) }));
                      preBtn.disabled = false;
                    }
                  },
                }),
              ]),
            );
          } catch (e) {
            planBox.innerHTML = '';
            planBox.appendChild(el('p', { className: 'err', text: friendlyError(e) }));
            preBtn.disabled = false;
          }
        },
      });
      actions.appendChild(preBtn);
    }

    if (info.available) {
      actions.appendChild(
        el('button', {
          className: 'btn',
          text: zh ? '忽略此版本' : 'Skip This Version',
          onClick: async (ev) => {
            const btn = ev.currentTarget;
            if (btn) btn.disabled = true;
            try {
              await state.api.request('PUT', '/v1/update/config', { skipped_version: next });
              showToast(zh ? `已忽略 v${next} 提示` : `Skipped v${next}`);
              closeDialog();
              await refreshStatus?.({ suppressAutoReview: true });
              await onChanged?.();
            } catch (e) {
              showToast(friendlyError(e));
              if (btn) btn.disabled = false;
            }
          },
        }),
      );
    }

    actions.appendChild(
      el('button', {
        className: 'btn',
        text: zh ? '重新检查' : 'Check Now',
        onClick: async (ev) => {
          ev.currentTarget.disabled = true;
          try {
            const fresh = await state.api.request('POST', '/v1/update/check', {});
            render(fresh);
            await refreshStatus?.({ suppressAutoReview: true });
            await onChanged?.();
          } catch (e) {
            showToast(friendlyError(e));
            ev.currentTarget.disabled = false;
          }
        },
      }),
    );

    if (info.release_url && /^https:\/\//i.test(String(info.release_url))) {
      actions.appendChild(
        el('a', {
          className: 'btn',
          href: info.release_url,
          target: '_blank',
          rel: 'noopener noreferrer',
          text: zh ? '打开 GitHub Release' : 'Open GitHub Release',
        }),
      );
    }

    contentBox.append(planBox, actions);
  };

  try {
    const info = await state.api.request('GET', '/v1/update/status');
    render(info);
  } catch (e) {
    statusEl.textContent = friendlyError(e);
  }
}

export function buildUpdateSettingsCard({ refreshStatus } = {}) {
  const zh = state.lang === 'zh';
  const card = el('div', { className: 'card' });
  const infoEl = el('p', { className: 'muted', style: 'margin:4px 0 10px;' });
  const autoChk = el('input', { type: 'checkbox', checked: true });
  const intIn = el('input', { type: 'number', min: '1', max: '720', value: '24', style: 'width:84px;' });
  const openBtn = el('button', {
    className: 'btn btn-primary hidden',
    text: zh ? '查看新版本并升级' : 'View & Upgrade',
    onClick: () => openUpdateModal({ refreshStatus, onChanged: load }),
  });

  const load = async () => {
    try {
      const u = await state.api.request('GET', '/v1/update/status');
      autoChk.checked = Boolean(u.auto_check);
      intIn.value = String(u.interval_h || 24);
      const parts = [
        `${zh ? '当前版本' : 'Current'}: v${u.current_version}`,
        u.available
          ? `${zh ? '可升级到' : 'Available'}: v${u.latest_version}`
          : (u.latest_version ? `${zh ? '最新已检查' : 'Latest'}: v${u.latest_version}` : (zh ? '尚未检查' : 'Not checked yet')),
        `${zh ? '升级方式' : 'Mode'}: ${modeLabel(u.install_mode, zh)}`,
      ];
      if (u.last_checked_at) parts.push(`${zh ? '上次检查' : 'Last check'}: ${u.last_checked_at}`);
      if (u.env_disabled) parts.push(zh ? '环境变量已禁用自动检查' : 'Disabled via env');
      if (u.last_error) parts.push(`⚠ ${u.last_error}`);
      infoEl.textContent = parts.join(' · ');
      openBtn.classList.toggle('hidden', !u.available);
      if (u.available) openBtn.textContent = zh ? `升级到 v${u.latest_version}` : `Upgrade to v${u.latest_version}`;
    } catch (e) {
      infoEl.textContent = friendlyError(e);
    }
  };

  card.append(
    el('h3', { text: zh ? '软件更新（GitHub Release 自动检查与一键备份升级）' : 'Software Updates (GitHub Release Auto-Check & Upgrade)' }),
    el('p', {
      className: 'muted',
      style: 'margin-top:0;',
      text: zh
        ? '仅匿名请求 GitHub Releases 最新版本号，绝不上传任何记忆、密钥或本机信息；升级前自动备份 SQLite 与旧代码，校验失败自动回滚。'
        : 'Only sends an anonymous GET to GitHub Releases; never uploads memories or tokens. Automatically backs up DB/code before upgrading.',
    }),
    infoEl,
    el('div', { className: 'row-between', style: 'margin-bottom:10px;padding:8px;border:1px solid var(--border);border-radius:8px;flex-wrap:wrap;gap:8px;' }, [
      el('label', { className: 'row', style: 'cursor:pointer;' }, [
        autoChk,
        el('span', { text: zh ? '启动时及定时自动检查 GitHub 新版本' : 'Auto-check GitHub Releases on startup & schedule' }),
      ]),
      el('div', { className: 'row' }, [
        el('span', { className: 'muted', text: zh ? '周期(小时):' : 'Interval (h):' }),
        intIn,
      ]),
    ]),
    el('div', { className: 'row', style: 'flex-wrap:wrap;gap:8px;' }, [
      el('button', {
        className: 'btn',
        text: zh ? '保存更新设置' : 'Save Update Settings',
        onClick: async () => {
          try {
            await state.api.request('PUT', '/v1/update/config', {
              auto_check: autoChk.checked,
              interval_h: Number(intIn.value || 24),
            });
            showToast(zh ? '更新设置已保存' : 'Update settings saved');
            await refreshStatus?.({ suppressAutoReview: true });
            await load();
          } catch (e) {
            showToast(friendlyError(e));
          }
        },
      }),
      el('button', {
        className: 'btn',
        text: zh ? '立即检查更新' : 'Check for Updates',
        onClick: async (ev) => {
          ev.currentTarget.disabled = true;
          try {
            const r = await state.api.request('POST', '/v1/update/check', {});
            showToast(r.available
              ? (zh ? `发现新版本 v${r.latest_version}` : `New version v${r.latest_version} available`)
              : (zh ? `当前已是最新版本 v${r.current_version}` : `Up to date (v${r.current_version})`));
            await refreshStatus?.({ suppressAutoReview: true });
            await load();
          } catch (e) {
            showToast(friendlyError(e));
          } finally {
            ev.currentTarget.disabled = false;
          }
        },
      }),
      openBtn,
    ]),
  );

  return { card, load };
}

export async function triggerDaemonRestart(btn = null) {
  const zh = state.lang === 'zh';
  if (!confirm(zh ? '确定立即重启本地 SynapseVault 后台守护进程？（重启约需 1–2 秒，页面将自动刷新重连）' : 'Restart the local SynapseVault daemon now? (Takes ~1-2s; page will reload automatically)')) {
    return;
  }
  if (btn) btn.disabled = true;
  try {
    const res = await state.api.request('POST', '/v1/daemon/restart', {});
    if (!res.restarting) {
      showToast(zh ? '当前服务以嵌入式/测试模式运行，请手动重启守护进程' : 'Daemon is running in embedded mode; please restart manually');
      if (btn) btn.disabled = false;
      return;
    }
    showToast(zh ? '正在重启守护进程，等待重连...' : 'Restarting daemon, waiting to reconnect...');
    await new Promise((r) => setTimeout(r, 900));
    for (let i = 0; i < 25; i++) {
      try {
        const resp = await fetch(`${state.api.baseUrl}/v1/health`, { cache: 'no-store' });
        if (resp.ok) {
          showToast(zh ? '守护进程已重启，正在刷新控制台...' : 'Daemon restarted. Reloading...');
          setTimeout(() => window.location.reload(), 400);
          return;
        }
      } catch {
        /* daemon restarting */
      }
      await new Promise((r) => setTimeout(r, 800));
    }
    showToast(zh ? '等待重连超时，请手动刷新页面' : 'Reconnect timed out; please refresh the page');
    if (btn) btn.disabled = false;
  } catch (e) {
    showToast(friendlyError(e));
    if (btn) btn.disabled = false;
  }
}

let _cachedAutostartInfo = null;
let _cachedShortcutInfo = null;

export function buildAutostartCard() {
  const zh = state.lang === 'zh';
  const card = el('div', { className: 'card' });
  const statusPill = el('span', { className: 'pill', text: zh ? '检测中...' : 'Checking...' });
  const pathEl = el('p', { className: 'muted', style: 'margin:6px 0 0;font-size:12px;word-break:break-all;' });
  const toggleBtn = el('button', { type: 'button', className: 'btn btn-sm', text: zh ? '检测中...' : 'Checking...', disabled: true });
  const shortcutBtn = el('button', { type: 'button', className: 'btn btn-sm', text: zh ? '桌面快捷方式...' : 'Desktop Shortcut...', disabled: true });
  let curEnabled = false;
  let curShortcut = false;

  const renderState = (info) => {
    _cachedAutostartInfo = info;
    curEnabled = Boolean(info?.enabled);
    statusPill.className = curEnabled ? 'pill pill-ok' : 'pill pill-warn';
    statusPill.textContent = curEnabled
      ? (zh ? '✓ 已开启开机自启（后台无窗常驻）' : '✓ Autostart Enabled (headless)')
      : (zh ? '未开启开机自启' : 'Autostart Disabled');
    toggleBtn.disabled = false;
    toggleBtn.className = curEnabled ? 'btn btn-sm btn-danger' : 'btn btn-sm btn-primary';
    toggleBtn.textContent = curEnabled
      ? (zh ? '关闭开机自启' : 'Disable Autostart')
      : (zh ? '一键开启开机自启' : 'Enable Autostart');
    pathEl.textContent = info?.path ? `${zh ? '启动项路径：' : 'Startup entry: '}${info.path}` : '';
  };

  const renderShortcut = (info) => {
    _cachedShortcutInfo = info;
    curShortcut = Boolean(info?.installed);
    shortcutBtn.disabled = false;
    shortcutBtn.textContent = curShortcut
      ? (zh ? '✓ 桌面快捷方式（点击移除）' : '✓ Desktop Shortcut (Remove)')
      : (zh ? '创建桌面快捷方式' : 'Create Desktop Shortcut');
    shortcutBtn.title = info?.path || '';
  };

  if (_cachedAutostartInfo) renderState(_cachedAutostartInfo);
  if (_cachedShortcutInfo) renderShortcut(_cachedShortcutInfo);

  toggleBtn.addEventListener('click', async () => {
    toggleBtn.disabled = true;
    try {
      const next = !curEnabled;
      const res = await state.api.request('PUT', '/v1/config/autostart', { enabled: next });
      renderState(res);
      showToast(next
        ? (zh ? '已开启开机后台自启（免管理员、无黑框）' : 'Background autostart enabled')
        : (zh ? '已关闭开机自启' : 'Background autostart disabled'));
    } catch (e) {
      showToast(friendlyError(e));
    } finally {
      toggleBtn.disabled = false;
    }
  });

  shortcutBtn.addEventListener('click', async () => {
    shortcutBtn.disabled = true;
    try {
      const next = !curShortcut;
      const res = await state.api.request('PUT', '/v1/config/shortcut', { installed: next });
      renderShortcut(res);
      showToast(next
        ? (zh ? `已创建桌面快捷方式（独立无痕窗口 + 系统托盘）：${res.path || ''}` : `Desktop shortcut created: ${res.path || ''}`)
        : (zh ? '已移除桌面快捷方式' : 'Desktop shortcut removed'));
    } catch (e) {
      showToast(friendlyError(e));
    } finally {
      shortcutBtn.disabled = false;
    }
  });

  const load = async () => {
    try {
      const [info, sc] = await Promise.all([
        state.api.request('GET', '/v1/config/autostart'),
        state.api.request('GET', '/v1/config/shortcut').catch(() => null),
      ]);
      renderState(info);
      if (sc) renderShortcut(sc);
    } catch (e) {
      pathEl.textContent = friendlyError(e);
    }
  };

  card.append(
    el('h3', { text: zh ? '开机自启、桌面快捷方式与后台常驻' : 'Startup, Desktop Shortcut & Background Daemon' }),
    el('div', {
      className: 'hint-box',
      style: 'margin:0 0 10px;border-color:rgba(251,191,36,0.5);color:var(--warn);font-size:13px;line-height:1.55;',
      text: zh
        ? '💡 说明：v2.2+ 的 MCP / CLI / Hook 已支持守护进程停机时安全鉴权并直连本地 SQLite 离线兜底；开启开机自启与桌面快捷方式可获得完整桌面应用体验（独立无个人信息窗口 + Windows 右下角托盘守护，右键可彻底关闭，仅占 ~17–25 MB 内存、0 显存，无需管理员权限）。'
        : '💡 Note: v2.2+ MCP/CLI/hooks fall back to authenticated direct SQLite access offline when stopped, while autostart + Desktop shortcut give a full desktop app experience (isolated profile window + Windows system tray guard with clean quit, ~17–25 MB RAM, 0 VRAM, no admin required).',
    }),
    el('div', { className: 'row-between', style: 'flex-wrap:wrap;gap:8px;' }, [
      statusPill,
      el('div', { className: 'row', style: 'gap:8px;flex-wrap:wrap;' }, [
        shortcutBtn,
        el('button', {
          type: 'button',
          className: 'btn btn-sm',
          text: zh ? '↻ 重启守护进程' : '↻ Restart Daemon',
          onClick: (ev) => triggerDaemonRestart(ev.currentTarget),
        }),
        toggleBtn,
      ]),
    ]),
    pathEl,
  );
  return { card, load };
}
