/**
 * Pure normalization for the DSH memory-capture host adapter.
 *
 * This module turns one trusted DSH `session/event` callback into the small,
 * transport-independent shape accepted by the local Python backend. It does no
 * I/O and performs no authentication: the event object is assumed to arrive
 * from a trusted Cordis hook owned by the same OS user. There is deliberately no
 * message-id hash, client id, cwd, title, or transcript-derived identity here.
 */

/** Maximum UTF-16 code units in the joined text body. */
export const MAX_EVENT_TEXT_UNITS = 20000;

/** Maximum UTF-16 code units in a session id, message id, or scope. */
export const MAX_IDENTIFIER_UNITS = 128;

/** Stable prefix for the only event identity this adapter emits. */
export const EVENT_ID_PREFIX = 'dsh:';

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

function isBoundedIdentifier(value, maxUnits) {
  return (
    typeof value === 'string' &&
    value.length > 0 &&
    value.length <= maxUnits &&
    !value.includes('\u0000')
  );
}

/**
 * A text block must be well-formed UTF-16: no NUL and no unpaired surrogate.
 * Valid surrogate pairs count as two UTF-16 code units, matching `.length`.
 */
function hasWellFormedText(value) {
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
 * Markers that would classify the event as replay/subagent/unknown are rejected.
 * A marker that is present but not a boolean is a malformed shape, not "false":
 * it is rejected rather than interpreted.
 */
function hasUnsafeEventMarker(event) {
  if (event.ignorable !== undefined) {
    if (typeof event.ignorable !== 'boolean' || event.ignorable === true) return true;
  }
  if (event.replay !== undefined) {
    if (typeof event.replay !== 'boolean' || event.replay === true) return true;
  }
  if (event.subagent !== undefined) {
    if (typeof event.subagent !== 'boolean' || event.subagent === true) return true;
  }
  return false;
}

function hasUnsafeSurfaceOp(event) {
  if (!('surfaceOp' in Object(event))) return false;
  return event.surfaceOp !== 'append';
}

/**
 * Normalize one DSH session event for capture.
 *
 * Only a live, human-authored `user/message` that still has its explicit
 * `source.kind === 'user'` marker is capturable. Attachments, tool/plugin input,
 * runtime context, replayed events, replacements, seeded/end-seed records, and
 * subagent sessions are all rejected. A rejected event produces no fallback
 * body and is never reconstructed from history.
 *
 * @param {object} session - live DSH session from the trusted hook.
 * @param {object} event - live DSH event from the trusted hook.
 * @param {string} [scope='default'] - future authorization scope. This release
 *   validates it but intentionally does not include it in the output; the
 *   Python backend binds the authoritative scope.
 * @returns {{session_id: string, event_id: string, seq: number,
 *   first_live_seq: number, text: string} | null}
 */
export function normalizeEvent(session, event, scope = 'default') {
  try {
    if (!isRecord(session) || !isRecord(event)) return null;
    if (!isBoundedIdentifier(scope, MAX_IDENTIFIER_UNITS)) return null;

    const sessionId = session.id;
    if (!isBoundedIdentifier(sessionId, MAX_IDENTIFIER_UNITS)) return null;

    // An explicitly invalid session cannot be a capture source. A header with
    // an unknown origin is not guessed to be a subagent; only the explicit
    // subagent marker is rejected.
    if (session.invalid) return null;
    const header = session.header;
    if (isRecord(header) && header.origin === 'subagent') return null;

    const firstLiveSeq = session.firstLiveSeq;
    if (!isSequence(firstLiveSeq)) return null;

    if (event.type !== 'user/message') return null;
    if (!isSequence(event.seq) || event.seq < firstLiveSeq) return null;
    if (hasUnsafeEventMarker(event)) return null;
    if (hasUnsafeSurfaceOp(event)) return null;

    const data = event.data;
    if (!isRecord(data)) return null;
    if (data.role !== 'user') return null;
    if (!isRecord(data.source) || data.source.kind !== 'user') return null;
    if (!isBoundedIdentifier(data.id, MAX_IDENTIFIER_UNITS)) return null;

    const content = data.content;
    if (!Array.isArray(content) || content.length === 0) return null;

    const blocks = [];
    for (const block of content) {
      // Every block must be a plain text block. One image/file/tool-result (or
      // any other unknown) block rejects the whole event; a partial body would
      // pretend an attachment was delivered completely.
      if (!isRecord(block) || block.type !== 'text' || typeof block.text !== 'string') {
        return null;
      }
      if (!hasWellFormedText(block.text)) return null;
      blocks.push(block.text);
    }

    const text = blocks.join('\n');
    if (text.length > MAX_EVENT_TEXT_UNITS) return null;
    // Preserve leading/trailing characters exactly, but a body that contains
    // only whitespace is not a human fact.
    if (text.trim().length === 0) return null;

    return {
      session_id: sessionId,
      event_id: `${EVENT_ID_PREFIX}${event.seq}`,
      seq: event.seq,
      first_live_seq: firstLiveSeq,
      text,
    };
  } catch {
    // The hook boundary treats malformed input as "not capturable", never as a
    // reason to throw into other session listeners.
    return null;
  }
}
