/**
 * DSH host-side recall adapter.
 *
 * This adapter implements the only supported recall injection point: the
 * `agent/pre-step` waterfall. A real, live user turn is learned from
 * `session/event` records of type `agent/inbox/spliced` whose target is
 * `next-turn`. The adapter remembers only the message id, never its body.
 * When the host later reaches step 1 of that turn, it asks the local backend
 * for candidates and the optional published persona, builds one bounded host
 * context with `buildHostContext`, and asks the backend to authorize the exact
 * packet ids (plus the persona version only when that persona was included).
 *
 * The message returned from `agent/pre-step` is appended to
 * `decision.messages`. The host persists every ordinary message there through
 * `session.append("user/message")`, so this recall message becomes part of the
 * DSH session history: it is NOT a temporary, per-request message. The backend
 * must be explicitly enabled in the UI; this adapter performs no automatic
 * authorization, registers no model tool, scans no history, and writes no log.
 *
 * All transport failures, malformed responses, aborts, and disposal fail
 * closed: the original decision is returned unchanged and the message id is
 * consumed so it is never retried.
 */

import { randomUUID } from 'node:crypto';
import {
  AdapterError,
  REQUEST_TIMEOUT_MS,
  createHttpPost,
  validateConfig,
} from './index.mjs';
import { buildHostContext } from './host-context.mjs';

export const name = 'dsh-memory-recall';
export const inject = ['agents', 'sessions'];

export const QUERY_PATH = '/api/host-recall/query';
export const VALIDATE_PATH = '/api/host-recall/validate';

/** Maximum UTF-16 code units accepted as an inline recall query. */
export const MAX_QUERY_UNITS = 500;

/**
 * Maximum UTF-16 code units accepted for a persona-only turn. Longer messages
 * are skipped whole: the body is never truncated and never sent as a query.
 */
export const MAX_PERSONA_ONLY_UNITS = 20000;

/** Maximum number of sessions whose pending message ids are retained. */
export const MAX_SESSIONS = 128;

/** Maximum number of pending message ids retained per session. */
export const MAX_MESSAGE_IDS = 32;

const MAX_IDENTIFIER_UNITS = 128;
const NONCE_PATTERN = /^[A-Za-z0-9_-]{32,128}$/;
const MENTION_POLICY_VERSION = 'mention-policy-v1';
const MENTIONS = new Set(['on_topic', 'may_volunteer']);

class RecallStopped extends Error {
  constructor() {
    super('recall stopped');
    this.name = 'RecallStopped';
  }
}

function isRecord(value) {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function isPlainRecord(value) {
  if (!isRecord(value)) return false;
  const prototype = Object.getPrototypeOf(value);
  return prototype === Object.prototype || prototype === null;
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
    value.length <= MAX_IDENTIFIER_UNITS &&
    !value.includes('\u0000')
  );
}

/** A text block must be well-formed UTF-16, with no NUL and no lone surrogate. */
function isWellFormedText(value) {
  for (let index = 0; index < value.length; index += 1) {
    const unit = value.charCodeAt(index);
    if (unit === 0x0000) return false;
    if (unit >= 0xd800 && unit <= 0xdbff) {
      if (index + 1 >= value.length) return false;
      const low = value.charCodeAt(index + 1);
      if (low < 0xdc00 || low > 0xdfff) return false;
      index += 1;
    } else if (unit >= 0xdc00 && unit <= 0xdfff) {
      return false;
    }
  }
  return true;
}

/**
 * Strict human-message shape accepted from an inbox splice.
 *
 * Only `role === "user"` with an explicit `source.kind === "user"` qualifies.
 * Every content block must be a text block with well-formed UTF-16. One image,
 * file, tool-result, or unknown block rejects the whole message.
 */
function isHumanTextMessage(message) {
  if (!isRecord(message)) return false;
  if (message.role !== 'user') return false;
  if (!isRecord(message.source) || message.source.kind !== 'user') return false;
  if (!isBoundedIdentifier(message.id)) return false;

  const content = message.content;
  if (!Array.isArray(content) || content.length === 0) return false;
  for (const block of content) {
    if (!isRecord(block) || block.type !== 'text' || typeof block.text !== 'string') {
      return false;
    }
    if (!isWellFormedText(block.text)) return false;
  }
  return true;
}

/** Session fields required when learning a live inbox event. */
function isEventSession(session) {
  return (
    isRecord(session) &&
    !session.invalid &&
    isBoundedIdentifier(session.id) &&
    !(isRecord(session.header) && session.header.origin === 'subagent') &&
    isSequence(session.firstLiveSeq)
  );
}

/** Session fields required when injecting into an already-armed turn. */
function isInjectionSession(session) {
  return (
    isRecord(session) &&
    !session.invalid &&
    isBoundedIdentifier(session.id) &&
    !(isRecord(session.header) && session.header.origin === 'subagent')
  );
}

/**
 * Read the exact human text for a query.
 *
 * Text blocks are joined with one newline, matching the capture adapter's
 * shape. The function returns `null` for a non-human message, an empty body, a
 * malformed block, or a body longer than 20000 UTF-16 units.
 *
 * Up to 500 units are sent as an ordinary `query`. A longer but still bounded
 * body is never sent and never truncated: it becomes a persona-only request
 * with an empty query. That keeps the text out of the request while still
 * allowing the published persona to be injected once for this turn.
 */
function queryTextOf(message) {
  if (!isHumanTextMessage(message)) return null;
  const content = message.content;
  let total = 0;
  for (let index = 0; index < content.length; index += 1) {
    if (index > 0) total += 1;
    total += content[index].text.length;
    if (total > MAX_PERSONA_ONLY_UNITS) return null;
  }
  if (total === 0) return null;
  if (total <= MAX_QUERY_UNITS) {
    return { query: content.map((block) => block.text).join('\n'), personaOnly: false };
  }
  return { query: '', personaOnly: true };
}

/** Find exactly one claimed message whose id is still armed for this session. */
function findArmedHuman(messages, armed) {
  if (!Array.isArray(messages)) return null;
  let found = null;
  for (const message of messages) {
    if (!isRecord(message) || typeof message.id !== 'string') continue;
    if (!armed.has(message.id)) continue;
    if (!isHumanTextMessage(message)) continue;
    if (found !== null) return null;
    found = message;
  }
  return found;
}

/** Require the current decision to still carry the same message object or id. */
function decisionHasMessage(messages, human) {
  if (!Array.isArray(messages)) return false;
  for (const message of messages) {
    if (message === human) {
      return isHumanTextMessage(message);
    }
    if (isRecord(message) && message.id === human.id && isHumanTextMessage(message)) {
      return true;
    }
  }
  return false;
}

function isEnvelope(value) {
  return isRecord(value) && value.ok === true && isRecord(value.result);
}

/**
 * Create one recall adapter.
 *
 * @param {{origin: string, token: string}} config - exactly two own fields.
 * @param {{post?: Function}} [options] - injectable fake transport for tests.
 * @returns {{onSessionEvent: Function, onPreStep: Function, dispose: Function,
 *   status: object}}
 */
export function createRecallAdapter(config, options = {}) {
  if (!isRecord(config)) {
    throw new AdapterError('INVALID_CONFIG', 'config must contain exactly origin and token');
  }
  const configKeys = Reflect.ownKeys(config);
  if (
    configKeys.length !== 2 ||
    !Object.hasOwn(config, 'origin') ||
    !Object.hasOwn(config, 'token')
  ) {
    throw new AdapterError('INVALID_CONFIG', 'config must contain exactly origin and token');
  }

  // Reuse the capture adapter's strict loopback/token checks. The recall
  // adapter itself has no client field in its public configuration.
  const resolved = validateConfig({
    origin: config.origin,
    token: config.token,
    client: 'cli',
  });

  if (options === undefined || options === null) options = {};
  if (!isRecord(options)) {
    throw new AdapterError('INVALID_OPTIONS', 'options must be a plain object');
  }
  if (options.post !== undefined && typeof options.post !== 'function') {
    throw new AdapterError('INVALID_OPTIONS', 'post must be a function');
  }
  const post = options.post ?? createHttpPost(resolved.origin, resolved.token);

  let disposed = false;
  let injected = 0;
  let errors = 0;

  /** session id -> ordered set of armed human message ids (no bodies). */
  const armedBySession = new Map();
  const activeControllers = new Set();

  const callPost = async (path, body, signal) => {
    if (disposed) throw new RecallStopped();
    if (signal?.aborted) throw new RecallStopped();

    const controller = new AbortController();
    activeControllers.add(controller);
    const onAbort = () => {
      try {
        controller.abort();
      } catch {
        // The request will also observe disposal below.
      }
    };

    if (signal?.aborted) onAbort();
    else signal?.addEventListener?.('abort', onAbort, { once: true });

    let removeAbort = () => {};
    try {
      // Race the transport against the derived signal so disposal/abort fails
      // closed even if an injected test transport never settles on its own.
      const aborted = new Promise((_, reject) => {
        const fail = () => reject(new RecallStopped());
        if (controller.signal.aborted) {
          fail();
          return;
        }
        controller.signal.addEventListener('abort', fail, { once: true });
        removeAbort = () => controller.signal.removeEventListener('abort', fail);
      });
      const request = Promise.resolve().then(() => {
        if (disposed || signal?.aborted || controller.signal.aborted) {
          throw new RecallStopped();
        }
        return post(path, body, {
          signal: controller.signal,
          timeoutMs: REQUEST_TIMEOUT_MS,
        });
      });

      const envelope = await Promise.race([request, aborted]);
      if (disposed || signal?.aborted || controller.signal.aborted) {
        throw new RecallStopped();
      }
      return envelope;
    } finally {
      removeAbort();
      signal?.removeEventListener?.('abort', onAbort);
      activeControllers.delete(controller);
    }
  };

  const readQuery = (envelope) => {
    if (!isEnvelope(envelope)) throw new AdapterError('BAD_RESULT');
    const result = envelope.result;
    if (!Array.isArray(result.candidates)) throw new AdapterError('BAD_RESULT');
    if (result.candidates.length > 5) throw new AdapterError('BAD_RESULT');

    // A v1 backend has no mention_policy: all of its candidates are on_topic
    // and are validated with the legacy {id, version} shape. A v2 backend
    // declares the policy, so an entry with a missing or unknown mention is
    // dropped instead of being upgraded.
    const declaresMention = Object.hasOwn(result, 'mention_policy');
    if (declaresMention) {
      const policy = result.mention_policy;
      if (
        !isRecord(policy) ||
        policy.version !== MENTION_POLICY_VERSION ||
        typeof policy.proactive !== 'boolean'
      ) {
        throw new AdapterError('BAD_RESULT');
      }
    }
    const candidates = [];
    for (const candidate of result.candidates) {
      if (!isPlainRecord(candidate)) continue;
      if (declaresMention) {
        if (!MENTIONS.has(candidate.mention)) continue;
        candidates.push({ ...candidate });
      } else {
        candidates.push({ ...candidate, mention: 'on_topic' });
      }
    }

    // `persona` is optional for compatibility with older services. A missing,
    // unpublished, or rejected persona simply yields the facts-only envelope.
    const built = buildHostContext(candidates, result.persona);
    if (built.packet === '') return null;

    // A nonce is only meaningful when there is a real packet to validate.
    if (typeof result.nonce !== 'string' || !NONCE_PATTERN.test(result.nonce)) {
      throw new AdapterError('BAD_RESULT');
    }

    const personaIncluded = built.personaIncluded === true;
    const ids = declaresMention
      ? built.ids.map(({ id, version, mention }) => ({ id, version, mention }))
      : built.ids.map(({ id, version }) => ({ id, version }));
    // An empty id list is authorized only by a persona-only packet. Without a
    // persona there is nothing left to validate, so do not send a request.
    if (ids.length === 0 && !personaIncluded) return null;

    return {
      nonce: result.nonce,
      packet: built.packet,
      ids,
      personaIncluded,
      personaVersion: built.personaVersion,
    };
  };

  const readValidation = (envelope) => {
    if (!isEnvelope(envelope)) throw new AdapterError('BAD_RESULT');
    if (typeof envelope.result.allowed !== 'boolean') {
      throw new AdapterError('BAD_RESULT');
    }
    return envelope.result.allowed;
  };

  const fetchPacket = async (sessionId, messageId, text, signal) => {
    const queryBody = {
      session_id: sessionId,
      message_id: messageId,
      query: text.query,
    };
    if (text.personaOnly) queryBody.persona_only = true;

    const queryEnvelope = await callPost(QUERY_PATH, queryBody, signal);
    const recall = readQuery(queryEnvelope);
    if (recall === null) return null;

    const validationBody = {
      session_id: sessionId,
      nonce: recall.nonce,
      ids: recall.ids,
    };
    // `personaVersion` can stay populated after a budget drop. The backend must
    // only see it when the persona itself was actually included in the packet.
    if (recall.personaIncluded) {
      validationBody.persona_version = recall.personaVersion;
    }

    const validateEnvelope = await callPost(VALIDATE_PATH, validationBody, signal);
    if (readValidation(validateEnvelope) !== true) return null;
    if (disposed || signal?.aborted) return null;
    return recall.packet;
  };

  const onSessionEvent = (session, event) => {
    try {
      if (disposed) return undefined;
      if (!isEventSession(session)) return undefined;
      if (!isRecord(event)) return undefined;
      if (event.type !== 'agent/inbox/spliced') return undefined;
      if (
        event.ignorable === true ||
        event.replay === true ||
        event.subagent === true
      ) {
        return undefined;
      }
      if (!isSequence(event.seq) || event.seq < session.firstLiveSeq) return undefined;

      const data = event.data;
      if (!isRecord(data) || data.target !== 'next-turn') return undefined;
      if (data.outcome === 'canceled') {
        armedBySession.delete(session.id);
        return undefined;
      }

      // A splice that removed anything is an edit/replacement, not the append
      // of a new user turn. Missing removedCount means zero by host convention.
      if (data.removedCount !== undefined) {
        if (!isSequence(data.removedCount) || data.removedCount > 0) return undefined;
      }

      if (!Array.isArray(data.inserted)) return undefined;

      const incoming = [];
      for (const message of data.inserted) {
        if (!isHumanTextMessage(message)) continue;
        if (!incoming.includes(message.id)) incoming.push(message.id);
      }
      if (incoming.length === 0) return undefined;

      let armed = armedBySession.get(session.id);
      if (armed === undefined) {
        if (armedBySession.size >= MAX_SESSIONS) return undefined;
        armed = new Set();
        armedBySession.set(session.id, armed);
      }

      for (const id of incoming) {
        if (armed.size >= MAX_MESSAGE_IDS) break;
        armed.add(id);
      }
      if (armed.size === 0) armedBySession.delete(session.id);
    } catch {
      // Hook containment: a malformed event never disturbs other observers.
    }
    return undefined;
  };

  const onPreStep = async (payload, next) => {
    // Always let the rest of the waterfall finish first. This keeps every
    // other plugin's decision fields and message ordering authoritative.
    const decision = await next();

    try {
      if (disposed) return decision;
      if (!isRecord(payload)) return decision;

      const signal = payload.signal;
      if (signal?.aborted) return decision;
      if (payload.step !== 1) return decision;
      if (!isRecord(decision) || decision.kind !== 'enter') return decision;
      if (!Array.isArray(decision.messages)) return decision;

      const session = payload.agent?.session;
      if (!isInjectionSession(session)) return decision;

      const armed = armedBySession.get(session.id);
      if (armed === undefined) return decision;

      const human = findArmedHuman(payload.messages, armed);
      if (human === null) return decision;

      // Consume before any I/O. A failed query, a denied validation, an abort,
      // or a missing decision message can never be retried for this id.
      armed.delete(human.id);
      if (armed.size === 0) armedBySession.delete(session.id);

      if (!decisionHasMessage(decision.messages, human)) return decision;

      const text = queryTextOf(human);
      if (text === null) return decision;

      const packet = await fetchPacket(session.id, human.id, text, signal);
      if (packet === null) return decision;
      if (disposed || signal?.aborted) return decision;

      // This message is appended to decision.messages and the host persists it
      // as a normal user/message. It is durable history, not an ephemeral
      // request-only message. The backend must have explicitly enabled recall
      // in its UI; this adapter neither grants nor assumes that authorization.
      const recallMessage = {
        id: `recall:${randomUUID()}`,
        role: 'user',
        source: { kind: 'memory-recall' },
        content: [{ type: 'text', text: packet }],
      };

      injected += 1;
      return {
        ...decision,
        messages: [...decision.messages, recallMessage],
      };
    } catch (error) {
      if (!(error instanceof RecallStopped) && !disposed && !payload?.signal?.aborted) {
        errors += 1;
      }
      return decision;
    }
  };

  const dispose = () => {
    if (disposed) return;
    disposed = true;

    for (const controller of activeControllers) {
      try {
        controller.abort();
      } catch {
        // The request is already unusable; nothing safe to report.
      }
    }
    activeControllers.clear();
    armedBySession.clear();
  };

  const status = {};
  Object.defineProperties(status, {
    registered: {
      enumerable: true,
      get: () => {
        let total = 0;
        for (const armed of armedBySession.values()) total += armed.size;
        return total;
      },
    },
    injected: { enumerable: true, get: () => injected },
    errors: { enumerable: true, get: () => errors },
    disposed: { enumerable: true, get: () => disposed },
  });
  Object.freeze(status);

  return {
    onSessionEvent,
    onPreStep,
    dispose,
    status,
  };
}

/**
 * Cordis plugin entry. It registers exactly two hooks and one cleanup effect.
 * The `session/event` listener returns `undefined` immediately; the
 * `agent/pre-step` listener returns a Promise for the decision.
 *
 * @param {object} ctx
 * @param {{origin: string, token: string}} config
 */
export function apply(ctx, config) {
  const adapter = createRecallAdapter(config);

  ctx.on('session/event', (session, event) => {
    try {
      adapter.onSessionEvent(session, event);
    } catch {
      // Listener containment: never disturb other session/event observers.
    }
    return undefined;
  });

  ctx.on('agent/pre-step', (payload, next) => adapter.onPreStep(payload, next));

  ctx.effect(() => () => adapter.dispose());
}

export default { name, inject, apply };
