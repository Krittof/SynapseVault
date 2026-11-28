/**
 * DSH memory-capture host adapter.
 *
 * The adapter is a thin, local-only bridge from trusted DSH session hooks to
 * the Python backend's `/api/source/session` and `/api/source/event` endpoints.
 * It intentionally owns no model tools, no agent injection, and no file I/O.
 */

import http from 'node:http';
import { normalizeEvent } from './event-normalizer.mjs';

export { normalizeEvent };

export const name = 'dsh-memory-capture';
export const inject = ['agents', 'sessions'];

/** Version echoed only on the authenticated metadata heartbeat. */
export const ADAPTER_VERSION = 'dsh-memory-capture-v2';

/** Per-request deadline, including connect, response, and body read. */
export const REQUEST_TIMEOUT_MS = 3000;

/** Maximum queued plus in-flight capture jobs across this plugin instance. */
export const MAX_PENDING = 32;

/** Maximum accepted response body size in bytes. */
export const MAX_RESPONSE_BYTES = 65536;

export const SESSION_PATH = '/api/source/session';
export const EVENT_PATH = '/api/source/event';

const ORIGIN_PATTERN = /^http:\/\/127\.0\.0\.1:([1-9][0-9]{0,4})$/;
const TOKEN_PATTERN = /^[A-Za-z0-9_-]{32,128}$/;
const MOUNT_ID_PATTERN = /^[0-9a-f]{32}$/;

/**
 * Safe adapter error. The message/code never contains a token, request body,
 * response body, session id, or transcript text.
 */
export class AdapterError extends Error {
  constructor(code, detail) {
    super(detail === undefined ? code : `${code}: ${detail}`);
    this.name = 'AdapterError';
    this.code = code;
  }
}

class AdapterStopped extends Error {
  constructor() {
    super('adapter stopped');
    this.name = 'AdapterStopped';
  }
}

function isRecord(value) {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function isSequence(value) {
  return (
    typeof value === 'number' &&
    Number.isSafeInteger(value) &&
    value >= 0 &&
    !Object.is(value, -0)
  );
}

function isBoundedIdentifier(value) {
  return (
    typeof value === 'string' &&
    value.length > 0 &&
    value.length <= 128 &&
    !value.includes('\u0000')
  );
}

const titleMemory = new WeakMap();

function displayLabel(value) {
  if (typeof value !== 'string' || value.includes('\u0000')) return '';
  const text = value.replace(/[\u0000-\u001f\u007f]/g, ' ').replace(/\s+/g, ' ').trim();
  if (!text) return '';
  const chars = Array.from(text);
  return chars.length > 128 ? chars.slice(0, 128).join('').trim() : text;
}

function workspaceLabel(cwd) {
  if (typeof cwd !== 'string' || cwd.includes('\u0000')) return '';
  const trimmed = cwd.trim().replace(/[\\/]+$/, '');
  if (!trimmed) return '';
  const parts = trimmed.split(/[\\/]/);
  return displayLabel(parts[parts.length - 1]);
}

function rememberedTitle(session) {
  const log = session.log;
  if (!Array.isArray(log)) return '';
  let state = titleMemory.get(session);
  if (!state || state.index > log.length) state = { index: 0, title: '' };
  try {
    for (let index = state.index; index < log.length; index += 1) {
      const event = log[index];
      if (!isRecord(event) || event.type !== 'session/title' || !isRecord(event.data)) continue;
      const title = displayLabel(event.data.title);
      if (title) state.title = title;
    }
    state.index = log.length;
  } catch {
    // A log that refuses inspection keeps the last safe title.
  }
  titleMemory.set(session, state);
  return state.title;
}

function guiDisplay(session) {
  const extra = {};
  const title = rememberedTitle(session);
  const workspace = workspaceLabel(isRecord(session.header) ? session.header.cwd : '');
  if (title) extra.title = title;
  if (workspace) extra.workspace = workspace;
  return extra;
}

function isOrigin(value) {
  if (typeof value !== 'string') return false;
  const match = ORIGIN_PATTERN.exec(value);
  if (match === null) return false;
  const port = Number(match[1]);
  return Number.isInteger(port) && port >= 1 && port <= 65535;
}

function isEnvelope(value) {
  return isRecord(value) && value.ok === true && isRecord(value.result);
}

/**
 * Validate and detach the plugin configuration. Exactly three fields are
 * accepted, plus an optional 128-bit opaque `mount_id` written by the
 * installer. Old overlays without `mount_id` keep working for capture but can
 * never prove a current generated mount.
 *
 * @param {object} config
 * @returns {{origin: string, token: string, client: 'cli'|'gui', mount_id?: string}}
 */
export function validateConfig(config) {
  if (!isRecord(config)) {
    throw new AdapterError('INVALID_CONFIG', 'config must be a plain object');
  }
  const keys = Reflect.ownKeys(config);
  const hasMountId = Object.hasOwn(config, 'mount_id');
  if (
    keys.length !== (hasMountId ? 4 : 3) ||
    !Object.hasOwn(config, 'origin') ||
    !Object.hasOwn(config, 'token') ||
    !Object.hasOwn(config, 'client')
  ) {
    throw new AdapterError('INVALID_CONFIG', 'config must contain exactly origin, token, client');
  }
  if (!isOrigin(config.origin)) {
    throw new AdapterError('INVALID_CONFIG', 'origin must be http://127.0.0.1:<port>');
  }
  if (typeof config.token !== 'string' || !TOKEN_PATTERN.test(config.token)) {
    throw new AdapterError('INVALID_CONFIG', 'token must be 32..128 URL-safe ASCII characters');
  }
  if (config.client !== 'cli' && config.client !== 'gui') {
    throw new AdapterError('INVALID_CONFIG', 'client must be cli or gui');
  }
  if (
    hasMountId &&
    (typeof config.mount_id !== 'string' || !MOUNT_ID_PATTERN.test(config.mount_id))
  ) {
    throw new AdapterError('INVALID_CONFIG', 'mount_id must be 32 lowercase hex characters');
  }
  const resolved = {
    origin: config.origin,
    token: config.token,
    client: config.client,
  };
  if (hasMountId) resolved.mount_id = config.mount_id;
  return Object.freeze(resolved);
}

/**
 * Build the real HTTP transport used by default. The returned function has the
 * same injectable contract as `options.post`:
 *
 *   post(path, body, { signal, timeoutMs }) -> Promise<{ok: true, result: {...}}>
 *
 * It uses `node:http.request` directly (never fetch), ignores proxies, does not
 * follow redirects, caps responses at 64 KiB, and rejects with a body/token-free
 * `AdapterError`.
 *
 * @param {string} origin
 * @param {string} token
 * @returns {(path: string, body: object, options?: object) => Promise<object>}
 */
export function createHttpPost(origin, token) {
  if (!isOrigin(origin) || typeof token !== 'string' || !TOKEN_PATTERN.test(token)) {
    throw new AdapterError('INVALID_CONFIG');
  }
  const port = Number(ORIGIN_PATTERN.exec(origin)[1]);

  return function post(path, body, options = {}) {
    return httpJsonRequest(port, token, path, body, options);
  };
}

function httpJsonRequest(port, token, path, body, options) {
  return new Promise((resolve, reject) => {
    if (
      typeof path !== 'string' ||
      !path.startsWith('/') ||
      path.includes('?') ||
      path.includes('#') ||
      path.includes('\u0000')
    ) {
      reject(new AdapterError('INVALID_PATH'));
      return;
    }

    let payload;
    try {
      const encoded = JSON.stringify(body);
      if (typeof encoded !== 'string') throw new Error('not JSON');
      payload = Buffer.from(encoded, 'utf8');
    } catch {
      reject(new AdapterError('INVALID_REQUEST_BODY'));
      return;
    }

    const signal = options?.signal;
    if (signal?.aborted) {
      reject(new AdapterError('ABORTED'));
      return;
    }

    let request;
    let timer;
    let settled = false;

    const removeAbortListener = () => {
      signal?.removeEventListener?.('abort', onAbort);
    };
    const finish = (callback, value) => {
      if (settled) return;
      settled = true;
      if (timer !== undefined) clearTimeout(timer);
      removeAbortListener();
      callback(value);
    };
    const fail = (error) => {
      finish(reject, error);
      try {
        request?.destroy();
      } catch {
        // Nothing safe to report; the request is already unusable.
      }
    };
    const onAbort = () => fail(new AdapterError('ABORTED'));

    timer = setTimeout(() => fail(new AdapterError('TIMEOUT')), REQUEST_TIMEOUT_MS);
    timer.unref?.();
    signal?.addEventListener?.('abort', onAbort, { once: true });

    try {
      request = http.request(
        {
          protocol: 'http:',
          hostname: '127.0.0.1',
          port,
          method: 'POST',
          path,
          headers: {
            authorization: `Bearer ${token}`,
            'content-type': 'application/json',
            accept: 'application/json',
            'content-length': payload.length,
            connection: 'close',
          },
        },
        (response) => {
          response.on('error', () => fail(new AdapterError('RESPONSE_ERROR')));
          const status = response.statusCode;
          if (status !== 200) {
            // A 3xx is a rejection here; the adapter never follows a redirect.
            response.resume();
            fail(new AdapterError('HTTP_STATUS', String(status)));
            return;
          }

          const declared = response.headers['content-length'];
          if (
            typeof declared === 'string' &&
            /^[0-9]+$/.test(declared) &&
            Number(declared) > MAX_RESPONSE_BYTES
          ) {
            response.resume();
            fail(new AdapterError('RESPONSE_TOO_LARGE'));
            return;
          }

          const chunks = [];
          let received = 0;
          response.on('data', (chunk) => {
            if (settled) return;
            received += chunk.length;
            if (received > MAX_RESPONSE_BYTES) {
              fail(new AdapterError('RESPONSE_TOO_LARGE'));
              return;
            }
            chunks.push(chunk);
          });
          response.on('end', () => {
            if (settled) return;
            let parsed;
            try {
              parsed = JSON.parse(Buffer.concat(chunks).toString('utf8'));
            } catch {
              fail(new AdapterError('INVALID_JSON'));
              return;
            }
            if (!isEnvelope(parsed)) {
              fail(new AdapterError('BAD_ENVELOPE'));
              return;
            }
            finish(resolve, parsed);
          });
        },
      );
    } catch {
      fail(new AdapterError('REQUEST_FAILED'));
      return;
    }

    request.on('error', () => fail(new AdapterError('REQUEST_FAILED')));
    request.on('timeout', () => fail(new AdapterError('TIMEOUT')));
    try {
      request.end(payload);
    } catch {
      fail(new AdapterError('REQUEST_FAILED'));
    }
  });
}

function readGrant(result) {
  if (!isRecord(result) || typeof result.allowed !== 'boolean') {
    throw new AdapterError('BAD_RESULT');
  }
  if (result.allowed !== true) return null;
  if (!isSequence(result.grant_revision) || !isSequence(result.min_seq)) {
    throw new AdapterError('BAD_RESULT');
  }
  return {
    grant_revision: result.grant_revision,
    min_seq: result.min_seq,
  };
}

function readEventResult(result) {
  if (!isRecord(result) || typeof result.accepted !== 'boolean') {
    throw new AdapterError('BAD_RESULT');
  }
}

/**
 * Create one adapter instance.
 *
 * @param {{origin: string, token: string, client: 'cli'|'gui'}} config
 * @param {{post?: Function}} [options] - `post` is an injectable fake transport.
 * @returns {{announceSession: Function, onEvent: Function,
 *   flushPending: Function, dispose: Function, status: object}}
 */
export function createAdapter(config, options = {}) {
  const resolved = validateConfig(config);
  if (options === undefined || options === null) options = {};
  if (!isRecord(options)) {
    throw new AdapterError('INVALID_OPTIONS', 'options must be a plain object');
  }
  if (options.post !== undefined && typeof options.post !== 'function') {
    throw new AdapterError('INVALID_OPTIONS', 'post must be a function');
  }
  const post = options.post ?? createHttpPost(resolved.origin, resolved.token);

  let disposed = false;
  let generation = 0;
  let pending = 0;
  let dropped = 0;
  let sent = 0;
  let errors = 0;

  /** @type {Map<string, {queue: object[], running: boolean, waiters: Function[]}>} */
  const sessions = new Map();
  const liveSessions = new Map();
  const activeControllers = new Set();

  const stateFor = (sessionId) => {
    let state = sessions.get(sessionId);
    if (state === undefined) {
      if (sessions.size >= 128) return null;
      state = { queue: [], running: false, waiters: [] };
      sessions.set(sessionId, state);
    }
    return state;
  };

  const settleWaiters = (state) => {
    if (!disposed && (state.running || state.queue.length > 0)) return;
    const waiters = state.waiters.splice(0);
    for (const wake of waiters) wake();
  };

  const callPost = async (path, body, capturedGeneration) => {
    if (disposed || capturedGeneration !== generation) throw new AdapterStopped();
    const controller = new AbortController();
    activeControllers.add(controller);
    try {
      const envelope = await post(path, body, {
        signal: controller.signal,
        timeoutMs: REQUEST_TIMEOUT_MS,
      });
      if (disposed || capturedGeneration !== generation) throw new AdapterStopped();
      if (!isEnvelope(envelope)) throw new AdapterError('BAD_ENVELOPE');
      return envelope;
    } finally {
      activeControllers.delete(controller);
    }
  };

  // The mount identity rides only on session metadata (announce/handshake and
  // the per-event grant check). It is never added to a source event body.
  const withMountIdentity = (body) => {
    if (resolved.mount_id === undefined) return body;
    return {
      ...body,
      mount_id: resolved.mount_id,
      adapter_version: ADAPTER_VERSION,
    };
  };

  const executeTask = async (task, capturedGeneration) => {
    if (disposed || capturedGeneration !== generation) throw new AdapterStopped();

    if (task.kind === 'announce') {
      const body = buildAnnounceBody(task.session);
      if (body === null) return;
      const envelope = await callPost(SESSION_PATH, withMountIdentity(body), capturedGeneration);
      // An announce is metadata only. A denied grant is not stored and does not
      // authorize any later body.
      readGrant(envelope.result);
      return;
    }

    const metadataEnvelope = await callPost(
      SESSION_PATH,
      withMountIdentity({
        ...task.metadata,
        next_seq: Math.max(task.metadata.next_seq, task.session.log.length),
      }),
      capturedGeneration,
    );
    const grant = readGrant(metadataEnvelope.result);
    if (grant === null) return;
    if (task.event.seq < grant.min_seq) return;

    const body = {
      session_id: task.event.session_id,
      event_id: task.event.event_id,
      seq: task.event.seq,
      first_live_seq: task.event.first_live_seq,
      text: task.event.text,
      grant_revision: grant.grant_revision,
      client: resolved.client,
    };
    const eventEnvelope = await callPost(EVENT_PATH, body, capturedGeneration);
    readEventResult(eventEnvelope.result);
    if (!disposed && capturedGeneration === generation) sent += 1;
  };

  const pump = async (state) => {
    if (state.running || disposed) return;
    state.running = true;

    while (!disposed && state.queue.length > 0) {
      const task = state.queue.shift();
      if (task.settled) continue;
      if (task.generation !== generation) {
        task.settled = true;
        if (!disposed) pending = Math.max(0, pending - 1);
        continue;
      }

      try {
        await executeTask(task.job, task.generation);
      } catch (error) {
        if (
          !disposed &&
          task.generation === generation &&
          !(error instanceof AdapterStopped)
        ) {
          errors += 1;
        }
      } finally {
        task.settled = true;
        if (!disposed) pending = Math.max(0, pending - 1);
      }
    }

    state.running = false;
    if (!disposed && state.queue.length > 0) {
      void pump(state);
    } else {
      settleWaiters(state);
    }
  };

  const enqueue = (sessionId, job, capturedGeneration) => {
    if (disposed || capturedGeneration !== generation) return false;
    if (pending >= MAX_PENDING) {
      dropped += 1;
      return false;
    }
    const state = stateFor(sessionId);
    if (state === null) { dropped += 1; return false; }
    pending += 1;
    state.queue.push({ job, generation: capturedGeneration, settled: false });
    void pump(state);
    return true;
  };

  const buildAnnounceBody = (session) => {
    if (!isRecord(session)) return null;
    if (session.invalid) return null;
    if (!isBoundedIdentifier(session.id)) return null;
    const header = session.header;
    if (isRecord(header) && header.origin === 'subagent') return null;
    if (!isSequence(session.firstLiveSeq)) return null;
    if (!Array.isArray(session.log)) return null;

    // Only the log length is read. No historical event or body is inspected.
    const nextSeq = session.log.length;
    if (!isSequence(nextSeq) || nextSeq < session.firstLiveSeq) return null;

    return {
      session_id: session.id,
      client: resolved.client,
      first_live_seq: session.firstLiveSeq,
      next_seq: nextSeq,
      ...(resolved.client === 'gui' ? guiDisplay(session) : {}),
    };
  };

  const announceSession = (session) => {
    try {
      if (disposed) return;
      const capturedGeneration = generation;
      const body = buildAnnounceBody(session);
      if (body === null) return;
      if (!liveSessions.has(body.session_id) && liveSessions.size >= 128) return;
      liveSessions.set(body.session_id, session);
      enqueue(body.session_id, { kind: 'announce', session }, capturedGeneration);
    } catch {
      if (!disposed) errors += 1;
    }
    return undefined;
  };

  const onEvent = (session, event) => {
    try {
      if (disposed) return;
      const capturedGeneration = generation;
      const normalized = normalizeEvent(session, event);
      if (normalized === null) return;

      const nextSeq = normalized.seq + 1;
      if (!isSequence(nextSeq)) return;

      const metadata = {
        session_id: normalized.session_id,
        client: resolved.client,
        first_live_seq: normalized.first_live_seq,
        next_seq: nextSeq,
      };
      enqueue(
        normalized.session_id,
        { kind: 'event', event: normalized, metadata, session },
        capturedGeneration,
      );
    } catch {
      if (!disposed) errors += 1;
    }
    return undefined;
  };

  const flushPending = async (session) => {
    try {
      if (disposed) return;
      const sessionId = typeof session === 'string' ? session : session?.id;
      if (!isBoundedIdentifier(sessionId)) return;
      const state = sessions.get(sessionId);
      if (state === undefined) return;
      if (!state.running && state.queue.length === 0) return;

      await new Promise((resolve) => {
        let settled = false;
        let timer;
        const wake = () => {
          if (settled) return;
          settled = true;
          if (timer !== undefined) clearTimeout(timer);
          resolve();
        };
        state.waiters.push(wake);
        timer = setTimeout(wake, 5000);
        timer.unref?.();
        if (disposed || (!state.running && state.queue.length === 0)) wake();
      });
    } catch {
      // A flush is best effort and must never block host shutdown.
    }
  };

  const dispose = () => {
    if (disposed) return;
    disposed = true;
    generation += 1;

    for (const controller of activeControllers) {
      try {
        controller.abort();
      } catch {
        // Ignore abort failures; the request will also observe disposal.
      }
    }
    activeControllers.clear();

    for (const state of sessions.values()) {
      // Drop queued RAM only. The backend owns the durable grant/idempotency
      // story; no queued body is replayed after a new instance starts.
      state.queue.length = 0;
      const waiters = state.waiters.splice(0);
      for (const wake of waiters) wake();
    }
    sessions.clear();
    liveSessions.clear();
    clearInterval(heartbeat);
    pending = 0;
  };

  const status = {};
  Object.defineProperties(status, {
    pending: { enumerable: true, get: () => pending },
    dropped: { enumerable: true, get: () => dropped },
    sent: { enumerable: true, get: () => sent },
    errors: { enumerable: true, get: () => errors },
    disposed: { enumerable: true, get: () => disposed },
  });
  Object.freeze(status);

  // Metadata-only heartbeat arms a new grant while the host is idle. Read the
  // current log length when the queued handshake executes, never an old snapshot.
  const heartbeat = setInterval(() => {
    if (disposed || pending) return;
    for (const session of liveSessions.values()) announceSession(session);
  }, 1000);
  heartbeat.unref?.();

  const adapter = {
    announceSession,
    onEvent,
    flushPending,
    dispose,
    status,
  };
  return adapter;
}

/**
 * Cordis plugin entry. The adapter instance is created from the exact config;
 * the three hooks return immediately except `session/flush`, which is awaited
 * by the host and is bounded to five seconds.
 *
 * @param {object} ctx
 * @param {{origin: string, token: string, client: 'cli'|'gui'}} config
 */
export function apply(ctx, config) {
  const adapter = createAdapter(config);

  ctx.on('agent/created', (payload) => {
    try {
      adapter.announceSession(payload?.agent?.session);
    } catch {
      // Listener containment: never disturb other agent/created observers.
    }
  });

  ctx.on('session/event', (session, event) => {
    try {
      adapter.onEvent(session, event);
    } catch {
      // Listener containment: return undefined and let other observers run.
    }
  });

  ctx.on('session/flush', async (session) => {
    await adapter.flushPending(session);
  });

  ctx.effect(() => () => adapter.dispose());
}

export default { name, inject, apply };
