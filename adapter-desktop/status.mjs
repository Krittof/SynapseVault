/**
 * Desktop link probe. It does not capture, recall, or store credentials.
 *
 * Cordis 4.0.5 contexts are proxies. While a plugin fiber has a runtime,
 * assigning an undeclared property throws. A returned promise is itself an
 * effect: rejection fails the fiber before a later interval can be armed.
 * apply() stays synchronous, stores nothing on ctx, and registers disposal
 * before the first probe. A probe answer is not a completed desktop session.
 */

import {
  AdapterError,
  createHttpPost,
  validateConfig,
} from '../adapter/index.mjs';

export const name = 'dsh-memory-desktop-status';
export const inject = [];
export const LINK_PATH = '/api/desktop-mount/link';
export const HOST_SURFACE = 'desktop';
export const PROBE_INTERVAL_MS = 5000;

const MESSAGES = Object.freeze({
  connected: '记忆库已应答桌面状态探针',
  revoked: '授权已失效，需要在记忆库中重新确认',
  unwired: '桌面状态通道尚未接线',
  disconnected: '记忆库连接已断开',
  rejected: '桌面挂载复核未通过，已停止注入',
  forbidden: '桌面挂载被拒绝',
});

export function statusOf(state) {
  if (!Object.hasOwn(MESSAGES, state)) {
    return Object.freeze({
      state: 'rejected',
      message: MESSAGES.rejected,
      host_surface: HOST_SURFACE,
      client: 'gui',
      native_session_proven: false,
    });
  }
  return Object.freeze({
    state,
    message: MESSAGES[state],
    host_surface: HOST_SURFACE,
    client: 'gui',
    native_session_proven: false,
  });
}

function httpStatus(error) {
  if (!(error instanceof AdapterError) || error.code !== 'HTTP_STATUS') return undefined;
  const match = /^HTTP_STATUS: (\d{3})$/.exec(error.message);
  return match === null ? undefined : match[1];
}

export function interpretProbe(outcome, mountId) {
  if (outcome instanceof Error || (outcome && typeof outcome.code === 'string' && outcome.ok !== true)) {
    const status = httpStatus(outcome);
    if (status === '401') return statusOf('revoked');
    if (status === '404') return statusOf('unwired');
    if (status === '403') return statusOf('forbidden');
    return statusOf('disconnected');
  }
  const result = outcome?.ok === true ? outcome.result : undefined;
  if (
    result &&
    result.linked === true &&
    result.host_surface === HOST_SURFACE &&
    result.client === 'gui' &&
    result.mount_id === mountId
  ) {
    return statusOf('connected');
  }
  return statusOf('rejected');
}

export async function probeLink(config, post) {
  const resolved = validateConfig(config);
  if (resolved.client !== 'gui' || resolved.mount_id === undefined) {
    return statusOf('rejected');
  }
  if (typeof post !== 'function') return statusOf('disconnected');
  const body = {
    mount_id: resolved.mount_id,
    client: 'gui',
    host_surface: HOST_SURFACE,
  };
  try {
    const envelope = await post(LINK_PATH, body, { timeoutMs: 3000 });
    return interpretProbe(envelope, resolved.mount_id);
  } catch (error) {
    return interpretProbe(error, resolved.mount_id);
  }
}

function note(ctx, status) {
  try {
    const logger = ctx.logger;
    if (logger && typeof logger.info === 'function') logger.info(status.message);
  } catch {
    // The log sink must not fail the fiber or cancel the next probe.
  }
}

export function apply(ctx, config) {
  const resolved = validateConfig(config);
  const post = createHttpPost(resolved.origin, resolved.token);
  let disposed = false;
  let timer;
  const run = () => {
    if (disposed) return;
    probeLink(resolved, post).then((status) => {
      if (!disposed) note(ctx, status);
    }).catch(() => {
      if (!disposed) note(ctx, statusOf('disconnected'));
    });
  };
  const stop = () => {
    disposed = true;
    if (timer !== undefined) clearInterval(timer);
    timer = undefined;
  };
  ctx.effect(() => stop);
  timer = setInterval(run, PROBE_INTERVAL_MS);
  if (typeof timer?.unref === 'function') timer.unref();
  run();
}

export default { name, inject, apply };
