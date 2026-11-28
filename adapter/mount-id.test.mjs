import test from 'node:test';
import assert from 'node:assert/strict';
import {
  ADAPTER_VERSION,
  EVENT_PATH,
  SESSION_PATH,
  createAdapter,
} from './index.mjs';
import { createHandshake } from './cli-handshake.mjs';

const ORIGIN = 'http://127.0.0.1:43123';
const TOKEN = 'A'.repeat(32);
const MOUNT_ID = 'a'.repeat(32);

function makeSession(overrides = {}) {
  const id = overrides.id ?? 'mount-session';
  return {
    id,
    firstLiveSeq: 0,
    header: { origin: 'user' },
    log: new Array(5),
    ...overrides,
  };
}

function makeEvent(seq = 0, text = 'synthetic mount message') {
  return {
    type: 'user/message',
    seq,
    surfaceOp: 'append',
    data: {
      id: 'message-1',
      role: 'user',
      source: { kind: 'user' },
      content: [{ type: 'text', text }],
    },
  };
}

function grant(minSeq = 0) {
  return { ok: true, result: { allowed: true, grant_revision: 1, min_seq: minSeq } };
}

function accepted() {
  return { ok: true, result: { accepted: true } };
}

function recordingPost(handler) {
  const calls = [];
  const post = async (path, body) => {
    calls.push({ path, body: JSON.parse(JSON.stringify(body)) });
    return handler(path, body);
  };
  return { calls, post };
}

test('heartbeat carries mount_id and adapter version on session metadata only', async () => {
  const { calls, post } = recordingPost((path) =>
    path === EVENT_PATH ? accepted() : grant(),
  );
  const adapter = createAdapter(
    { origin: ORIGIN, token: TOKEN, client: 'cli', mount_id: MOUNT_ID },
    { post },
  );
  const session = makeSession();
  try {
    adapter.announceSession(session);
    await adapter.flushPending(session);
    adapter.onEvent(session, makeEvent(0));
    await adapter.flushPending(session);
  } finally {
    adapter.dispose();
  }

  const sessionCalls = calls.filter((item) => item.path === SESSION_PATH);
  assert.ok(sessionCalls.length >= 2);
  for (const call of sessionCalls) {
    assert.equal(call.body.mount_id, MOUNT_ID);
    assert.equal(call.body.adapter_version, ADAPTER_VERSION);
    assert.equal('text' in call.body, false);
  }
  const eventCalls = calls.filter((item) => item.path === EVENT_PATH);
  assert.equal(eventCalls.length, 1);
  assert.equal('mount_id' in eventCalls[0].body, false);
  assert.equal('adapter_version' in eventCalls[0].body, false);
  assert.equal(adapter.status.sent, 1);
});

test('old adapter config without mount_id still captures and never reports identity', async () => {
  const { calls, post } = recordingPost((path) =>
    path === EVENT_PATH ? accepted() : grant(),
  );
  const adapter = createAdapter(
    { origin: ORIGIN, token: TOKEN, client: 'gui' },
    { post },
  );
  const session = makeSession();
  try {
    adapter.announceSession(session);
    await adapter.flushPending(session);
    adapter.onEvent(session, makeEvent(0));
    await adapter.flushPending(session);
  } finally {
    adapter.dispose();
  }

  for (const call of calls) {
    assert.equal('mount_id' in call.body, false);
    assert.equal('adapter_version' in call.body, false);
  }
  assert.equal(calls.filter((item) => item.path === EVENT_PATH).length, 1);
  assert.equal(adapter.status.sent, 1);
});

test('CLI handshake reports the same mount identity on its metadata poll', async () => {
  const config = {
    origin: ORIGIN,
    token: TOKEN,
    sessionId: 'mount-session',
    timeoutMs: 100,
    mountId: MOUNT_ID,
  };
  const { calls, post } = recordingPost(() => ({
    ok: true,
    result: { allowed: true, grant_revision: 1, min_seq: 5 },
  }));
  const handshake = createHandshake(config, { post, interval: 1 });
  const session = makeSession();
  try {
    await handshake.waitForGrant(session);
  } finally {
    handshake.dispose();
  }
  assert.ok(calls.length >= 2);
  for (const call of calls) {
    assert.equal(call.path, SESSION_PATH);
    assert.equal(call.body.mount_id, MOUNT_ID);
    assert.equal(call.body.adapter_version, ADAPTER_VERSION);
    assert.equal('text' in call.body, false);
  }

  const old = createHandshake(
    { origin: ORIGIN, token: TOKEN, sessionId: 'mount-session', timeoutMs: 100 },
    {
      post: async () => ({
        ok: true,
        result: { allowed: true, grant_revision: 1, min_seq: 5 },
      }),
      interval: 1,
    },
  );
  try {
    await old.waitForGrant(makeSession());
  } finally {
    old.dispose();
  }
});

test('old CLI handshake config remains accepted without identity fields', async () => {
  const calls = [];
  const handshake = createHandshake(
    { origin: ORIGIN, token: TOKEN, sessionId: 'mount-session', timeoutMs: 100 },
    {
      post: async (path, body) => {
        calls.push({ path, body: JSON.parse(JSON.stringify(body)) });
        return {
          ok: true,
          result: { allowed: true, grant_revision: 1, min_seq: 5 },
        };
      },
      interval: 1,
    },
  );
  try {
    await handshake.waitForGrant(makeSession());
  } finally {
    handshake.dispose();
  }
  for (const call of calls) {
    assert.equal('mount_id' in call.body, false);
    assert.equal('adapter_version' in call.body, false);
  }
});

test('invalid mount ids are rejected but the legacy three-field config is kept', () => {
  for (const mount_id of [
    'A'.repeat(32),
    'a'.repeat(31),
    'a'.repeat(33),
    '',
    null,
  ]) {
    assert.throws(
      () =>
        createAdapter({
          origin: ORIGIN,
          token: TOKEN,
          client: 'cli',
          mount_id,
        }),
      /INVALID_CONFIG/,
    );
  }
  assert.throws(
    () =>
      createAdapter({
        origin: ORIGIN,
        token: TOKEN,
        client: 'cli',
        mount_id: MOUNT_ID,
        extra: true,
      }),
    /INVALID_CONFIG/,
  );
  assert.throws(
    () =>
      createHandshake(
        {
          origin: ORIGIN,
          token: TOKEN,
          sessionId: 'mount-session',
          timeoutMs: 100,
          mountId: 'A'.repeat(32),
        },
        { post: async () => grant() },
      ),
    /invalid_handshake_config/,
  );
  assert.equal(ADAPTER_VERSION, 'dsh-memory-capture-v2');
});
