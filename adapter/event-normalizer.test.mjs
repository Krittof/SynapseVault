import test from 'node:test';
import assert from 'node:assert/strict';
import http from 'node:http';

import {
  MAX_EVENT_TEXT_UNITS,
  normalizeEvent,
} from './event-normalizer.mjs';
import {
  EVENT_PATH,
  MAX_PENDING,
  MAX_RESPONSE_BYTES,
  SESSION_PATH,
  apply,
  createAdapter,
  createHttpPost,
  inject,
  name,
} from './index.mjs';

const TOKEN = 'A'.repeat(32);
const ORIGIN = 'http://127.0.0.1:43123';
const STABLE_ID = 'session-1';

function makeConfig(overrides = {}) {
  return {
    origin: ORIGIN,
    token: TOKEN,
    client: 'cli',
    ...overrides,
  };
}

function makeSession(overrides = {}) {
  const id = overrides.id ?? STABLE_ID;
  return {
    id,
    firstLiveSeq: 0,
    header: {
      version: 4,
      id,
      createdAt: 0,
      isSeeded: false,
    },
    log: [],
    ...overrides,
  };
}

function makeEvent({ seq = 0, text = 'hello', blocks, data = {}, ...rest } = {}) {
  return {
    type: 'user/message',
    seq,
    data: {
      id: 'message-1',
      role: 'user',
      source: { kind: 'user' },
      content: blocks ?? [{ type: 'text', text }],
      ...data,
    },
    ...rest,
  };
}

function grant(allowed = true, grantRevision = 1, minSeq = 0) {
  return { ok: true, result: { allowed, grant_revision: grantRevision, min_seq: minSeq } };
}

function accepted() {
  return { ok: true, result: { accepted: true } };
}

function makePost(handler) {
  const calls = [];
  const post = async (path, body, options = {}) => {
    // Detach the wire body so a later mutation cannot change what was tested.
    const snapshot = JSON.parse(JSON.stringify(body));
    calls.push({ path, body: snapshot, options });
    return handler(path, body, options);
  };
  return { calls, post };
}

async function waitFor(predicate, timeoutMs = 2000) {
  const deadline = Date.now() + timeoutMs;
  while (!predicate()) {
    if (Date.now() > deadline) throw new Error('test wait timed out');
    await new Promise((resolve) => setTimeout(resolve, 5));
  }
}

// ---------------------------------------------------------------------------
// Normalizer
// ---------------------------------------------------------------------------

test('normalizer output is independent of GUI/CLI metadata and message identity', () => {
  const guiSession = makeSession({
    firstLiveSeq: 4,
    header: {
      version: 4,
      id: STABLE_ID,
      createdAt: 0,
      isSeeded: false,
      client: 'gui',
      cwd: 'C:\\gui-work',
      title: 'GUI title',
    },
  });
  const cliSession = makeSession({
    firstLiveSeq: 4,
    header: {
      version: 4,
      id: STABLE_ID,
      createdAt: 0,
      isSeeded: false,
      client: 'cli',
      cwd: '/cli/work',
      title: 'CLI title',
    },
  });
  const guiEvent = makeEvent({ seq: 7, text: '  keep me  ' });
  const cliEvent = {
    ...guiEvent,
    data: { ...guiEvent.data, id: 'another-message-id' },
  };

  const gui = normalizeEvent(guiSession, guiEvent, 'gui-scope');
  const cli = normalizeEvent(cliSession, cliEvent, 'cli-scope');

  assert.deepEqual(gui, cli);
  assert.deepEqual(gui, {
    session_id: STABLE_ID,
    event_id: 'dsh:7',
    seq: 7,
    first_live_seq: 4,
    text: '  keep me  ',
  });
  assert.equal(Object.hasOwn(gui, 'scope'), false);
});

test('normalizer rejects every source that is not an explicitly marked live user message', () => {
  const session = makeSession();
  const sources = [
    undefined,
    null,
    {},
    { kind: 'tool' },
    { kind: 'plugin' },
    { kind: 'plugin:memory' },
    { kind: 'runtime-context' },
    { kind: 'time-context' },
    { kind: 'legacy' },
    { kind: 'seed' },
    { kind: 'user-input' },
    'user',
  ];

  for (const source of sources) {
    assert.equal(
      normalizeEvent(session, makeEvent({ data: { source } })),
      null,
      `source ${String(source?.kind ?? source)} must be rejected`,
    );
  }

  assert.equal(normalizeEvent(session, makeEvent({ data: { role: 'assistant' } })), null);
  assert.equal(normalizeEvent(session, makeEvent({ type: 'assistant/message' })), null);
  assert.equal(normalizeEvent(session, makeEvent({ type: 'tool/result' })), null);
  assert.equal(normalizeEvent(session, makeEvent({ data: { role: undefined } })), null);
  assert.equal(normalizeEvent(session, null), null);
  assert.equal(normalizeEvent(null, makeEvent()), null);
});

test('normalizer rejects replay, subagent, ignorable, and replacement markers', () => {
  const session = makeSession();

  for (const marker of [
    { ignorable: true },
    { replay: true },
    { subagent: true },
    { ignorable: 'true' },
    { replay: 1 },
    { subagent: 'yes' },
    { ignorable: 0 },
    { replay: null },
  ]) {
    assert.equal(
      normalizeEvent(session, makeEvent(marker)),
      null,
      `marker ${JSON.stringify(marker)} must be rejected`,
    );
  }

  assert.notEqual(
    normalizeEvent(session, makeEvent({ ignorable: false, replay: false, subagent: false })),
    null,
  );

  assert.notEqual(normalizeEvent(session, makeEvent({ surfaceOp: 'append' })), null);
  for (const surfaceOp of ['replace', null, { op: 'replace', startSeq: 0, endSeq: 0 }, undefined]) {
    assert.equal(
      normalizeEvent(session, makeEvent({ surfaceOp })),
      null,
      `surfaceOp ${JSON.stringify(surfaceOp)} must be rejected`,
    );
  }
});

test('normalizer enforces session identity, origin, and live sequence boundaries', () => {
  const event = makeEvent({ seq: 4 });

  assert.notEqual(normalizeEvent(makeSession({ firstLiveSeq: 4 }), event), null);
  assert.equal(normalizeEvent(makeSession({ firstLiveSeq: 5 }), event), null);
  assert.equal(normalizeEvent(makeSession({ firstLiveSeq: -1 }), event), null);
  assert.equal(normalizeEvent(makeSession({ firstLiveSeq: 1.5 }), event), null);
  assert.equal(normalizeEvent(makeSession({ firstLiveSeq: '0' }), event), null);
  assert.equal(normalizeEvent(makeSession({ firstLiveSeq: -0 }), event), null);

  assert.equal(normalizeEvent(makeSession(), makeEvent({ seq: -1 })), null);
  assert.equal(normalizeEvent(makeSession(), makeEvent({ seq: 1.5 })), null);
  assert.equal(normalizeEvent(makeSession(), makeEvent({ seq: '1' })), null);
  assert.equal(normalizeEvent(makeSession(), makeEvent({ seq: -0 })), null);

  assert.equal(
    normalizeEvent(
      makeSession({ header: { version: 4, id: STABLE_ID, createdAt: 0, origin: 'subagent' } }),
      makeEvent(),
    ),
    null,
  );
  assert.notEqual(
    normalizeEvent(
      makeSession({ header: { version: 4, id: STABLE_ID, createdAt: 0, origin: 'team' } }),
      makeEvent(),
    ),
    null,
  );
  assert.notEqual(normalizeEvent(makeSession({ header: undefined }), makeEvent()), null);
  assert.notEqual(normalizeEvent(makeSession({ header: null }), makeEvent()), null);
  assert.equal(normalizeEvent(makeSession({ invalid: true }), makeEvent()), null);

  for (const id of ['', 'x'.repeat(129), 'bad\u0000id']) {
    assert.equal(normalizeEvent(makeSession({ id }), makeEvent()), null, `session id ${id.length}`);
  }
  for (const id of ['', 'x'.repeat(129), 'bad\u0000id', 42]) {
    assert.equal(normalizeEvent(makeSession(), makeEvent({ data: { id } })), null, `message id ${String(id)}`);
  }
});

test('normalizer validates the scope argument even though it is not emitted', () => {
  const session = makeSession();
  const event = makeEvent();

  for (const scope of ['', 'x'.repeat(129), 'bad\u0000scope', null, 42]) {
    assert.equal(normalizeEvent(session, event, scope), null, `scope ${String(scope)}`);
  }
  assert.notEqual(normalizeEvent(session, event, 'x'.repeat(128)), null);
  assert.equal(Object.hasOwn(normalizeEvent(session, event, 'private-scope'), 'scope'), false);
});

test('normalizer rejects any non-text content block instead of dropping attachments', () => {
  const session = makeSession();

  assert.equal(normalizeEvent(session, makeEvent({ blocks: [] })), null);
  assert.equal(normalizeEvent(session, makeEvent({ blocks: 'text' })), null);

  const rejectedBlocks = [
    [{ type: 'image', source: { kind: 'attachment' } }],
    [{ type: 'file', name: 'secret.txt' }],
    [{ type: 'tool_result', content: [] }],
    [{ type: 'text', text: 'visible' }, { type: 'image' }],
    [{ type: 'text', text: 42 }],
    [{ type: 'text' }],
    [null],
    [{ type: 'text', text: 'visible' }, null],
    [{ type: 'text', text: 'visible' }, { type: 'text', text: 'ok' }, { type: 'file' }],
  ];

  for (const blocks of rejectedBlocks) {
    assert.equal(
      normalizeEvent(session, makeEvent({ blocks })),
      null,
      `blocks ${JSON.stringify(blocks)} must be rejected`,
    );
  }
});

test('normalizer joins text blocks with newlines and preserves characters', () => {
  const session = makeSession();
  const normalized = normalizeEvent(
    session,
    makeEvent({
      blocks: [
        { type: 'text', text: ' leading ' },
        { type: 'text', text: 'middle\nline' },
        { type: 'text', text: ' trailing ' },
      ],
    }),
  );

  assert.equal(normalized.text, ' leading \nmiddle\nline\n trailing ');
});

test('normalizer rejects NUL, lone surrogates, and whitespace-only bodies', () => {
  const session = makeSession();

  assert.equal(normalizeEvent(session, makeEvent({ text: 'a\u0000b' })), null);
  assert.equal(normalizeEvent(session, makeEvent({ text: '\ud800' })), null);
  assert.equal(normalizeEvent(session, makeEvent({ text: '\udc00' })), null);
  assert.equal(normalizeEvent(session, makeEvent({ text: 'a\ud800b' })), null);
  assert.equal(normalizeEvent(session, makeEvent({ text: '   ' })), null);
  assert.equal(normalizeEvent(session, makeEvent({ text: '\n\t\r' })), null);
  assert.equal(normalizeEvent(session, makeEvent({ text: '\u00a0' })), null);
  assert.equal(normalizeEvent(session, makeEvent({ text: '😀' })).text, '😀');
});

test('normalizer enforces the 20000 UTF-16 code unit limit after joining', () => {
  const session = makeSession();
  const exact = 'a'.repeat(MAX_EVENT_TEXT_UNITS);
  const over = 'a'.repeat(MAX_EVENT_TEXT_UNITS + 1);

  assert.equal(normalizeEvent(session, makeEvent({ text: exact })).text, exact);
  assert.equal(normalizeEvent(session, makeEvent({ text: over })), null);

  const emojiExact = '😀'.repeat(MAX_EVENT_TEXT_UNITS / 2);
  assert.equal(normalizeEvent(session, makeEvent({ text: emojiExact })).text, emojiExact);
  assert.equal(normalizeEvent(session, makeEvent({ text: `${emojiExact}😀` })), null);

  // Joining two 10000-unit blocks adds one separator, so the wire text is 20001.
  assert.equal(
    normalizeEvent(
      session,
      makeEvent({
        blocks: [
          { type: 'text', text: 'a'.repeat(10000) },
          { type: 'text', text: 'b'.repeat(10000) },
        ],
      }),
    ),
    null,
  );
});

// ---------------------------------------------------------------------------
// Adapter: metadata and event protocol
// ---------------------------------------------------------------------------

test('GUI discovery reports the session title and workspace folder, not the full cwd', async () => {
  const { calls, post } = makePost((path) => (path === SESSION_PATH ? grant(true, 3, 0) : accepted()));
  const adapter = createAdapter(makeConfig({ client: 'gui' }), { post });
  const log = [
    { type: 'user/message', data: { content: [{ type: 'text', text: 'not a title' }] } },
    { type: 'session/title', data: { title: '界面改造', source: 'user' } },
  ];
  const session = makeSession({
    firstLiveSeq: 0,
    log,
    header: { version: 4, id: STABLE_ID, createdAt: 0, isSeeded: false, cwd: 'D:\\DSHMemory' },
  });

  adapter.announceSession(session);
  await adapter.flushPending(session);
  log.push({ type: 'session/title', data: { title: '改好的界面' } });
  adapter.announceSession(session);
  await adapter.flushPending(session);

  assert.deepEqual(calls.map((call) => call.body.title), ['界面改造', '改好的界面']);
  assert.deepEqual(calls.map((call) => call.body.workspace), ['DSHMemory', 'DSHMemory']);
  for (const call of calls) {
    assert.equal(JSON.stringify(call.body).includes('D:\\DSHMemory'), false);
    assert.equal(JSON.stringify(call.body).includes('not a title'), false);
  }
});

test('announceSession sends only exact session metadata and reads only log length', async () => {
  const { calls, post } = makePost((path) => (path === SESSION_PATH ? grant(true, 3, 0) : accepted()));
  const adapter = createAdapter(makeConfig(), { post });
  const log = new Proxy([], {
    get(target, property) {
      if (property === 'length') return 5;
      throw new Error('history body must not be read');
    },
  });
  const session = makeSession({ firstLiveSeq: 2, log });

  assert.equal(adapter.announceSession(session), undefined);
  await adapter.flushPending(session);

  assert.deepEqual(calls.map((call) => call.path), [SESSION_PATH]);
  assert.deepEqual(calls[0].body, {
    session_id: STABLE_ID,
    client: 'cli',
    first_live_seq: 2,
    next_seq: 5,
  });
  assert.deepEqual(Object.keys(calls[0].body).sort(), [
    'client',
    'first_live_seq',
    'next_seq',
    'session_id',
  ]);
  assert.deepEqual(adapter.status, {
    pending: 0,
    dropped: 0,
    sent: 0,
    errors: 0,
    disposed: false,
  });
});

test('announceSession rejects invalid, subagent, and malformed sessions', async () => {
  const cases = [
    makeSession({ invalid: true }),
    makeSession({ header: { version: 4, id: STABLE_ID, createdAt: 0, origin: 'subagent' } }),
    makeSession({ id: '' }),
    makeSession({ id: 'x'.repeat(129) }),
    makeSession({ firstLiveSeq: -1 }),
    makeSession({ log: null }),
    makeSession({ firstLiveSeq: 4, log: [0, 1] }),
  ];

  for (const session of cases) {
    const { calls, post } = makePost(() => grant(true));
    const adapter = createAdapter(makeConfig(), { post });
    assert.equal(adapter.announceSession(session), undefined);
    await adapter.flushPending(session);
    assert.equal(calls.length, 0, 'invalid session must not reach the network');
    adapter.dispose();
  }
});

test('a denied metadata grant sends no event body and stores no pending body', async () => {
  const { calls, post } = makePost((path) => (path === SESSION_PATH ? grant(false) : accepted()));
  const adapter = createAdapter(makeConfig(), { post });
  const session = makeSession({ firstLiveSeq: 0, log: [0] });

  assert.equal(adapter.onEvent(session, makeEvent({ seq: 0, text: 'human fact' })), undefined);
  await adapter.flushPending(session);

  assert.deepEqual(calls.map((call) => call.path), [SESSION_PATH]);
  assert.deepEqual(calls[0].body, {
    session_id: STABLE_ID,
    client: 'cli',
    first_live_seq: 0,
    next_seq: 1,
  });
  assert.equal(adapter.status.sent, 0);
  assert.equal(adapter.status.pending, 0);
});

test('a metadata min_seq beyond the event sequence rejects that body', async () => {
  const { calls, post } = makePost((path) =>
    path === SESSION_PATH ? grant(true, 9, 4) : accepted(),
  );
  const adapter = createAdapter(makeConfig(), { post });
  const session = makeSession();

  adapter.onEvent(session, makeEvent({ seq: 3, text: 'too old' }));
  await adapter.flushPending(session);

  assert.deepEqual(calls.map((call) => call.path), [SESSION_PATH]);
  assert.equal(adapter.status.sent, 0);
});

test('every event asks for a fresh grant and uses that grant revision', async () => {
  let metadataCount = 0;
  const { calls, post } = makePost((path) => {
    if (path === SESSION_PATH) {
      metadataCount += 1;
      return grant(true, metadataCount, 0);
    }
    return accepted();
  });
  const adapter = createAdapter(makeConfig(), { post });
  const session = makeSession();

  adapter.onEvent(session, makeEvent({ seq: 0, text: 'first' }));
  adapter.onEvent(session, makeEvent({ seq: 1, text: 'second' }));
  await adapter.flushPending(session);

  assert.deepEqual(calls.map((call) => call.path), [
    SESSION_PATH,
    EVENT_PATH,
    SESSION_PATH,
    EVENT_PATH,
  ]);
  assert.deepEqual(
    calls.filter((call) => call.path === SESSION_PATH).map((call) => call.body.next_seq),
    [1, 2],
  );
  assert.deepEqual(
    calls.filter((call) => call.path === EVENT_PATH).map((call) => call.body.grant_revision),
    [1, 2],
  );
  assert.equal(adapter.status.sent, 2);
});

test('event body is exact, identity-stable, and carries no scope/role/source/privacy/route', async () => {
  const { calls, post } = makePost((path) =>
    path === SESSION_PATH ? grant(true, 7, 0) : accepted(),
  );
  const adapter = createAdapter(makeConfig({ client: 'gui' }), { post });
  const session = makeSession({ firstLiveSeq: 3, log: new Array(9).fill(0) });
  const event = makeEvent({ seq: 9, text: 'hello\nworld', data: { id: 'message-id-never-sent' } });

  adapter.onEvent(session, event);
  await adapter.flushPending(session);

  const eventCall = calls.find((call) => call.path === EVENT_PATH);
  assert.ok(eventCall);
  assert.deepEqual(Object.keys(eventCall.body).sort(), [
    'client',
    'event_id',
    'first_live_seq',
    'grant_revision',
    'seq',
    'session_id',
    'text',
  ]);
  assert.deepEqual(eventCall.body, {
    session_id: STABLE_ID,
    event_id: 'dsh:9',
    seq: 9,
    first_live_seq: 3,
    text: 'hello\nworld',
    grant_revision: 7,
    client: 'gui',
  });

  const serialized = JSON.stringify(eventCall.body);
  for (const forbidden of ['scope', 'role', 'source', 'privacy', 'route', 'message-id-never-sent']) {
    assert.equal(serialized.includes(forbidden), false, `${forbidden} must not be sent`);
  }
});

test('a malformed grant result is an error and never sends an event body', async () => {
  const { calls, post } = makePost((path) =>
    path === SESSION_PATH ? { ok: true, result: { allowed: 'yes' } } : accepted(),
  );
  const adapter = createAdapter(makeConfig(), { post });
  const session = makeSession();

  adapter.onEvent(session, makeEvent({ seq: 0 }));
  await adapter.flushPending(session);

  assert.deepEqual(calls.map((call) => call.path), [SESSION_PATH]);
  assert.equal(adapter.status.errors, 1);
  assert.equal(adapter.status.sent, 0);
});

test('a non-accepted event result is not retried or replayed', async () => {
  let eventCalls = 0;
  const { calls, post } = makePost((path) => {
    if (path === SESSION_PATH) return grant(true, 1, 0);
    eventCalls += 1;
    return { ok: true, result: { accepted: false, reason: 'paused' } };
  });
  const adapter = createAdapter(makeConfig(), { post });
  const session = makeSession();

  adapter.onEvent(session, makeEvent({ seq: 0 }));
  await adapter.flushPending(session);
  await new Promise((resolve) => setImmediate(resolve));

  assert.equal(eventCalls, 1);
  assert.equal(calls.filter((call) => call.path === EVENT_PATH).length, 1);
  assert.equal(adapter.status.sent, 1);
});

// ---------------------------------------------------------------------------
// Adapter: queue, flush, dispose, errors
// ---------------------------------------------------------------------------

test('pending capture jobs are bounded at 32 and overflow is dropped whole', async () => {
  let release;
  const gate = new Promise((resolve) => {
    release = resolve;
  });
  const { calls, post } = makePost(async (path) => {
    await gate;
    return path === SESSION_PATH ? grant(true, 1, 0) : accepted();
  });
  const adapter = createAdapter(makeConfig(), { post });
  const session = makeSession();

  for (let seq = 0; seq <= MAX_PENDING; seq += 1) {
    adapter.onEvent(session, makeEvent({ seq, text: `event-${seq}` }));
  }

  assert.equal(adapter.status.pending, MAX_PENDING);
  assert.equal(adapter.status.dropped, 1);
  assert.equal(calls.length, 1);

  release();
  await adapter.flushPending(session);

  assert.equal(adapter.status.pending, 0);
  assert.equal(adapter.status.sent, MAX_PENDING);
  assert.equal(calls.filter((call) => call.path === SESSION_PATH).length, MAX_PENDING);
  assert.equal(calls.filter((call) => call.path === EVENT_PATH).length, MAX_PENDING);
});

test('one session is processed serially, never with overlapping requests', async () => {
  let active = 0;
  let maxActive = 0;
  const { post } = makePost(async (path) => {
    active += 1;
    maxActive = Math.max(maxActive, active);
    await new Promise((resolve) => setTimeout(resolve, 2));
    active -= 1;
    return path === SESSION_PATH ? grant(true, 1, 0) : accepted();
  });
  const adapter = createAdapter(makeConfig(), { post });
  const session = makeSession();

  for (let seq = 0; seq < 3; seq += 1) {
    adapter.onEvent(session, makeEvent({ seq, text: `serial-${seq}` }));
  }
  await adapter.flushPending(session);

  assert.equal(maxActive, 1);
  assert.equal(adapter.status.sent, 3);
  assert.equal(adapter.status.pending, 0);
});

test('flushPending waits for already queued work', async () => {
  let releaseEvent;
  const eventGate = new Promise((resolve) => {
    releaseEvent = resolve;
  });
  const { calls, post } = makePost(async (path) => {
    if (path === SESSION_PATH) return grant(true, 1, 0);
    await eventGate;
    return accepted();
  });
  const adapter = createAdapter(makeConfig(), { post });
  const session = makeSession();

  adapter.onEvent(session, makeEvent({ seq: 0 }));
  await waitFor(() => calls.some((call) => call.path === EVENT_PATH));

  let flushed = false;
  const flush = adapter.flushPending(session).then(() => {
    flushed = true;
  });
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(flushed, false);

  releaseEvent();
  await flush;
  assert.equal(flushed, true);
  assert.equal(adapter.status.pending, 0);
});

test('dispose aborts the in-flight request, clears the queue, and never sends again', async () => {
  let release;
  let capturedSignal;
  const gate = new Promise((resolve) => {
    release = resolve;
  });
  const { calls, post } = makePost(async (path, body, options) => {
    if (path === SESSION_PATH) {
      capturedSignal = options.signal;
      await gate;
      return grant(true, 1, 0);
    }
    return accepted();
  });
  const adapter = createAdapter(makeConfig(), { post });
  const session = makeSession();

  adapter.onEvent(session, makeEvent({ seq: 0, text: 'in flight' }));
  await waitFor(() => capturedSignal !== undefined);
  assert.equal(adapter.status.pending, 1);

  adapter.dispose();
  assert.equal(adapter.status.disposed, true);
  assert.equal(adapter.status.pending, 0);
  assert.equal(capturedSignal.aborted, true);

  release();
  await new Promise((resolve) => setTimeout(resolve, 10));

  assert.equal(calls.some((call) => call.path === EVENT_PATH), false);
  assert.equal(adapter.status.sent, 0);
  assert.equal(adapter.status.errors, 0);

  assert.equal(adapter.onEvent(session, makeEvent({ seq: 1 })), undefined);
  await adapter.flushPending(session);
  assert.equal(calls.length, 1);
});

test('transport and envelope errors count generically without exposing secrets', async () => {
  const secret = `TOP-SECRET-${TOKEN}`;

  const throwing = makePost(() => {
    throw new Error(`transport failed: ${secret}`);
  });
  const adapter = createAdapter(makeConfig(), { post: throwing.post });
  const session = makeSession();
  adapter.onEvent(session, makeEvent({ seq: 0 }));
  await adapter.flushPending(session);

  assert.deepEqual(Object.keys(adapter.status).sort(), [
    'disposed',
    'dropped',
    'errors',
    'pending',
    'sent',
  ]);
  assert.equal(adapter.status.errors, 1);
  assert.equal(JSON.stringify(adapter.status).includes('TOP-SECRET'), false);
  assert.equal(JSON.stringify(adapter.status).includes(TOKEN), false);

  const badEnvelope = makePost(() => ({ ok: false, error: secret }));
  const second = createAdapter(makeConfig(), { post: badEnvelope.post });
  second.onEvent(session, makeEvent({ seq: 0 }));
  await second.flushPending(session);
  assert.equal(second.status.errors, 1);
  assert.equal(second.status.sent, 0);
});

test('config is exact, local-only, and errors never echo the token', () => {
  const cases = [
    makeConfig({ origin: 'http://localhost:43123' }),
    makeConfig({ origin: 'https://127.0.0.1:43123' }),
    makeConfig({ origin: 'http://127.0.0.1:0' }),
    makeConfig({ origin: 'http://127.0.0.1:65536' }),
    makeConfig({ origin: 'http://127.0.0.1:43123/' }),
    makeConfig({ origin: 'http://127.0.0.1:43123/path' }),
    makeConfig({ token: 'x'.repeat(31) }),
    makeConfig({ token: 'x'.repeat(129) }),
    makeConfig({ token: 'x'.repeat(31) + '!' }),
    makeConfig({ client: 'web' }),
    { ...makeConfig(), extra: true },
    null,
  ];

  for (const config of cases) {
    assert.throws(() => createAdapter(config), /INVALID_CONFIG/);
  }

  let thrown;
  try {
    createAdapter(makeConfig({ token: 'short' }));
  } catch (error) {
    thrown = error;
  }
  assert.ok(thrown);
  assert.equal(String(thrown.message).includes('short'), false);

  assert.throws(() => createAdapter(makeConfig(), { post: 42 }), /INVALID_OPTIONS/);
  assert.equal(typeof createAdapter(makeConfig({ client: 'gui' }), { post: async () => grant() }).status, 'object');
});

test('Cordis exports wire the hooks with immediate, undefined returns', async () => {
  assert.equal(name, 'dsh-memory-capture');
  assert.deepEqual(inject, ['agents', 'sessions']);

  const handlers = new Map();
  let effectFactory;
  const ctx = {
    on(eventName, handler) {
      handlers.set(eventName, handler);
    },
    effect(factory) {
      effectFactory = factory;
    },
  };

  assert.equal(apply(ctx, makeConfig()), undefined);
  assert.deepEqual([...handlers.keys()].sort(), [
    'agent/created',
    'session/event',
    'session/flush',
  ]);

  const session = makeSession();
  const ignoredEvent = makeEvent({ type: 'assistant/message' });
  assert.equal(handlers.get('session/event')(session, ignoredEvent), undefined);
  assert.equal(handlers.get('agent/created')({ agent: { session: null } }), undefined);

  const flush = handlers.get('session/flush')(session);
  assert.ok(flush instanceof Promise);
  await flush;

  assert.equal(typeof effectFactory, 'function');
  const teardown = effectFactory();
  assert.equal(typeof teardown, 'function');
  assert.equal(teardown(), undefined);
  assert.equal(handlers.get('session/event')(session, ignoredEvent), undefined);
});

// ---------------------------------------------------------------------------
// Real default transport against an in-process loopback server
// ---------------------------------------------------------------------------

test('default HTTP transport posts JSON with bearer auth and does not follow redirects', async (t) => {
  let followed = 0;
  const server = http.createServer((request, response) => {
    request.on('error', () => {});
    response.on('error', () => {});
    let body = '';
    request.on('data', (chunk) => {
      body += chunk;
    });
    request.on('end', () => {
      if (request.url === SESSION_PATH) {
        try {
          assert.equal(request.method, 'POST');
          assert.equal(request.headers.authorization, `Bearer ${TOKEN}`);
          assert.equal(request.headers['content-type'], 'application/json');
          response.writeHead(200, { 'content-type': 'application/json' });
          response.end(JSON.stringify({ ok: true, result: { received: JSON.parse(body) } }));
        } catch (error) {
          response.writeHead(500);
          response.end(String(error));
        }
        return;
      }
      if (request.url === '/redirect') {
        response.writeHead(302, { location: '/followed' });
        response.end();
        return;
      }
      followed += 1;
      response.writeHead(200, { 'content-type': 'application/json' });
      response.end(JSON.stringify({ ok: true, result: {} }));
    });
  });

  await new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(0, '127.0.0.1', resolve);
  });
  t.after(() => new Promise((resolve) => server.close(resolve)));

  const port = server.address().port;
  const post = createHttpPost(`http://127.0.0.1:${port}`, TOKEN);

  const result = await post(SESSION_PATH, { hello: 'world' });
  assert.deepEqual(result, { ok: true, result: { received: { hello: 'world' } } });

  await assert.rejects(post('/redirect', {}), /HTTP_STATUS/);
  assert.equal(followed, 0);
});

test('default HTTP transport rejects oversized, malformed, and non-200 responses safely', async (t) => {
  const server = http.createServer((request, response) => {
    request.on('error', () => {});
    response.on('error', () => {});
    if (request.url === '/big') {
      response.writeHead(200, { 'content-type': 'application/json' });
      response.end('x'.repeat(MAX_RESPONSE_BYTES + 1));
      return;
    }
    if (request.url === '/bad') {
      response.writeHead(200, { 'content-type': 'application/json' });
      response.end('{');
      return;
    }
    response.writeHead(500, { 'content-type': 'text/plain' });
    response.end('SECRET-RESPONSE-BODY');
  });

  await new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(0, '127.0.0.1', resolve);
  });
  t.after(() => new Promise((resolve) => server.close(resolve)));

  const port = server.address().port;
  const post = createHttpPost(`http://127.0.0.1:${port}`, TOKEN);

  await assert.rejects(post('/big', {}), /RESPONSE_TOO_LARGE/);
  await assert.rejects(post('/bad', {}), /INVALID_JSON/);
  await assert.rejects(post('/error', {}), (error) => {
    assert.match(error.message, /HTTP_STATUS/);
    assert.equal(error.message.includes('SECRET-RESPONSE-BODY'), false);
    return true;
  });
});
