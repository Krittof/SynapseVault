import test from 'node:test';
import assert from 'node:assert/strict';

import {
  MAX_MESSAGE_IDS,
  MAX_PERSONA_ONLY_UNITS,
  MAX_QUERY_UNITS,
  MAX_SESSIONS,
  QUERY_PATH,
  VALIDATE_PATH,
  apply,
  createRecallAdapter,
} from './host-recall.mjs';

const TOKEN = 'A'.repeat(32);
const ORIGIN = 'http://127.0.0.1:43123';
const NONCE = 'B'.repeat(32);

function makeConfig(overrides = {}) {
  return { origin: ORIGIN, token: TOKEN, ...overrides };
}

function makeSession(overrides = {}) {
  const id = overrides.id ?? 'session-1';
  return {
    id,
    firstLiveSeq: 0,
    header: { version: 4, id, createdAt: 0, isSeeded: false },
    ...overrides,
  };
}

function human(id = 'm1', text = 'hello', overrides = {}) {
  return {
    id,
    role: 'user',
    source: { kind: 'user' },
    content: [{ type: 'text', text }],
    ...overrides,
  };
}

function spliceEvent(inserted, data = {}, event = {}) {
  return {
    type: 'agent/inbox/spliced',
    seq: 0,
    data: { target: 'next-turn', start: 0, inserted, ...data },
    ...event,
  };
}

function candidate(id = 7, version = 3, kind = 'episode', content = 'remembered fact') {
  return { id, version, kind, subject: 'user', scope: 'default', content };
}

function queryResult(candidates, nonce = NONCE, persona = undefined) {
  const result = { candidates, nonce };
  if (persona !== undefined) result.persona = persona;
  return { ok: true, result };
}

function v2QueryResult(candidates, nonce = NONCE, persona = undefined) {
  const result = {
    candidates,
    nonce,
    mention_policy: {
      version: 'mention-policy-v1',
      proactive: candidates.some((item) => item?.mention === 'may_volunteer'),
    },
  };
  if (persona !== undefined) result.persona = persona;
  return { ok: true, result };
}

function mentioned(mention, id = 7, version = 3, kind = 'episode', content = 'remembered fact') {
  return { ...candidate(id, version, kind, content), mention };
}

function publishedPersona(version = 5, content = 'warm and concise', blockedTerms = ['secret']) {
  return { version, content, blocked_terms: blockedTerms };
}

function validateResult(allowed = true) {
  return { ok: true, result: { allowed } };
}

function makePost(handler) {
  const calls = [];
  const post = async (path, body, options = {}) => {
    // Detach the wire body so later mutation cannot change what was tested.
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

function arm(adapter, session, message, seq = session.firstLiveSeq) {
  return adapter.onSessionEvent(session, spliceEvent([message], {}, { seq }));
}

function preStep(adapter, session, messages, decision, step = 1, signal = undefined) {
  const controller = signal === undefined ? new AbortController() : null;
  return adapter.onPreStep(
    {
      agent: { session },
      messages,
      turn: 1,
      step,
      signal: signal ?? controller.signal,
    },
    async () => decision,
  );
}

// ---------------------------------------------------------------------------
// Happy path and wire shape
// ---------------------------------------------------------------------------

test('canceling or editing a previously registered message clears its live eligibility',async()=>{
 const session=makeSession(),message=human();let calls=0;
 const adapter=createRecallAdapter(makeConfig(),{post:async()=>{calls++;return queryResult([candidate()]);}});
 arm(adapter,session,message);
 adapter.onSessionEvent(session,spliceEvent([human(message.id,'edited')],{removedCount:1,outcome:'canceled'}));
 const edited=human(message.id,'edited');const decision={kind:'enter',messages:[edited]};
 assert.equal(await preStep(adapter,session,[edited],decision),decision);
 assert.equal(calls,0);adapter.dispose();
});

test('a live next-turn human is injected once with exact two-phase calls', async () => {
  const session = makeSession();
  const humanMessage = human('m1', 'hello world');
  const { calls, post } = makePost((path) =>
    path === QUERY_PATH
      ? queryResult([candidate(7, 3)], NONCE)
      : validateResult(true),
  );
  const adapter = createRecallAdapter(makeConfig(), { post });

  assert.equal(arm(adapter, session, humanMessage), undefined);
  assert.equal(adapter.status.registered, 1);

  const other = {
    id: 'system-1',
    role: 'system',
    source: { kind: 'system-prompt' },
    content: [{ type: 'text', text: 'stable prompt' }],
  };
  const originalMessages = [other, humanMessage];
  const decision = {
    kind: 'enter',
    messages: originalMessages,
    startsRequestSeries: true,
    extra: { keep: 'me' },
  };

  const result = await preStep(adapter, session, originalMessages, decision);

  assert.deepEqual(
    calls.map((call) => call.path),
    [QUERY_PATH, VALIDATE_PATH],
  );
  assert.deepEqual(calls[0].body, {
    session_id: 'session-1',
    message_id: 'm1',
    query: 'hello world',
  });
  assert.deepEqual(calls[1].body, {
    session_id: 'session-1',
    nonce: NONCE,
    ids: [{ id: 7, version: 3 }],
  });
  assert.deepEqual(Object.keys(calls[0].body).sort(), [
    'message_id',
    'query',
    'session_id',
  ]);
  assert.deepEqual(Object.keys(calls[1].body).sort(), [
    'ids',
    'nonce',
    'session_id',
  ]);
  assert.equal(calls[0].options.timeoutMs, 3000);
  assert.equal(calls[0].options.signal instanceof AbortSignal, true);

  assert.equal(result.kind, 'enter');
  assert.equal(result.startsRequestSeries, true);
  assert.deepEqual(result.extra, { keep: 'me' });
  assert.equal(result.messages.length, 3);
  assert.equal(result.messages[0], other);
  assert.equal(result.messages[1], humanMessage);

  const recall = result.messages[2];
  assert.match(recall.id, /^recall:[0-9a-f-]{36}$/);
  assert.equal(recall.role, 'user');
  assert.deepEqual(recall.source, { kind: 'memory-recall' });
  assert.equal(recall.content.length, 1);
  assert.equal(recall.content[0].type, 'text');

  const packet = JSON.parse(recall.content[0].text);
  assert.equal(packet.schema, 'dsh-host-context-v1');
  assert.equal(packet.persona, null);
  assert.equal(packet.memories.schema, 'dsh-recall-v2');
  assert.match(packet.memories.notice, /on_topic/);
  assert.match(packet.memories.notice, /may_volunteer/);
  assert.deepEqual(
    packet.memories.items.map((item) => [item.id, item.version, item.kind, item.mention]),
    [[7, 3, 'episode', 'on_topic']],
  );

  // The original decision and combined array are not mutated.
  assert.equal(decision.messages.length, 2);
  assert.equal(originalMessages.length, 2);

  assert.equal(adapter.status.injected, 1);
  assert.equal(adapter.status.registered, 0);
  assert.equal(adapter.status.errors, 0);
  assert.equal(adapter.status.disposed, false);

  assert.equal(JSON.stringify(adapter.status).includes('hello world'), false);
  assert.equal(JSON.stringify(adapter.status).includes(TOKEN), false);
  assert.equal(JSON.stringify(adapter.status).includes('session-1'), false);

  // The id is consumed: a repeated step 1 performs no second query and no
  // second injection, even when the same decision is offered again.
  const repeated = await preStep(adapter, session, originalMessages, decision);
  assert.equal(repeated, decision);
  assert.equal(calls.length, 2);
  assert.equal(adapter.status.injected, 1);
});

test('a v2 backend passes each mention into the packet and validation ids', async () => {
  const session = makeSession({ id: 'mention-v2' });
  const humanMessage = human('m1', 'hello');
  const candidates = [
    mentioned('may_volunteer', 7, 3, 'user_profile', 'likes oolong tea'),
    mentioned('on_topic', 8, 2, 'transient', 'temporary context'),
  ];
  const { calls, post } = makePost((path) =>
    path === QUERY_PATH ? v2QueryResult(candidates, NONCE) : validateResult(true),
  );
  const adapter = createRecallAdapter(makeConfig(), { post });

  arm(adapter, session, humanMessage);
  const result = await preStep(adapter, session, [humanMessage], {
    kind: 'enter',
    messages: [humanMessage],
  });

  assert.deepEqual(calls.map((call) => call.path), [QUERY_PATH, VALIDATE_PATH]);
  assert.deepEqual(calls[1].body, {
    session_id: 'mention-v2',
    nonce: NONCE,
    ids: [
      { id: 7, version: 3, mention: 'may_volunteer' },
      { id: 8, version: 2, mention: 'on_topic' },
    ],
  });

  const packet = JSON.parse(result.messages[1].content[0].text);
  assert.equal(packet.memories.schema, 'dsh-recall-v2');
  assert.deepEqual(
    packet.memories.items.map((item) => [item.id, item.mention]),
    [[7, 'may_volunteer'], [8, 'on_topic']],
  );
});

test('a v2 backend drops candidates with a missing or unknown mention', async () => {
  const session = makeSession({ id: 'mention-drop' });
  const humanMessage = human('m1', 'hello');
  const candidates = [
    mentioned('may_volunteer', 7, 3),
    { ...candidate(8, 2), mention: 'proactive' },
    candidate(9, 1),
  ];
  const { calls, post } = makePost((path) =>
    path === QUERY_PATH ? v2QueryResult(candidates, NONCE) : validateResult(true),
  );
  const adapter = createRecallAdapter(makeConfig(), { post });

  arm(adapter, session, humanMessage);
  const result = await preStep(adapter, session, [humanMessage], {
    kind: 'enter',
    messages: [humanMessage],
  });

  assert.deepEqual(calls[1].body.ids, [
    { id: 7, version: 3, mention: 'may_volunteer' },
  ]);
  const packet = JSON.parse(result.messages[1].content[0].text);
  assert.deepEqual(
    packet.memories.items.map((item) => [item.id, item.version, item.mention]),
    [[7, 3, 'may_volunteer']],
  );
});

test('a v2 backend whose candidates are all invalid never validates', async () => {
  const session = makeSession({ id: 'mention-all-drop' });
  const humanMessage = human('m1', 'hello');
  const { calls, post } = makePost((path) => {
    if (path === QUERY_PATH) {
      return v2QueryResult([{ ...candidate(), mention: 'unknown' }, candidate()]);
    }
    throw new Error('no valid candidate must not reach validation');
  });
  const adapter = createRecallAdapter(makeConfig(), { post });

  arm(adapter, session, humanMessage);
  const decision = { kind: 'enter', messages: [humanMessage] };
  assert.equal(await preStep(adapter, session, [humanMessage], decision), decision);
  assert.deepEqual(calls.map((call) => call.path), [QUERY_PATH]);
  assert.equal(adapter.status.injected, 0);
  assert.equal(adapter.status.errors, 0);
});

test('a malformed mention_policy fails closed before validation', async () => {
  const cases = [
    { version: 'mention-policy-v1' },
    { version: 'mention-policy-v2', proactive: false },
    { version: 'mention-policy-v1', proactive: 'no' },
    null,
  ];
  for (const [index, mentionPolicy] of cases.entries()) {
    const session = makeSession({ id: `bad-policy-${index}` });
    const humanMessage = human('m1', 'hello');
    const { calls, post } = makePost((path) => {
      if (path === QUERY_PATH) {
        const result = v2QueryResult([mentioned('on_topic')], NONCE);
        result.result.mention_policy = mentionPolicy;
        return result;
      }
      throw new Error('a malformed policy must not reach validation');
    });
    const adapter = createRecallAdapter(makeConfig(), { post });

    arm(adapter, session, humanMessage);
    const decision = { kind: 'enter', messages: [humanMessage] };
    assert.equal(await preStep(adapter, session, [humanMessage], decision), decision);
    assert.deepEqual(calls.map((call) => call.path), [QUERY_PATH]);
    assert.equal(adapter.status.injected, 0);
    assert.equal(adapter.status.errors, 1);
    adapter.dispose();
  }
});

test('an old backend without mention_policy is all on_topic and validated with legacy ids', async () => {
  const session = makeSession({ id: 'legacy-backend' });
  const humanMessage = human('m1', 'hello');
  const { calls, post } = makePost((path) =>
    path === QUERY_PATH
      ? queryResult([candidate(7, 3), candidate(8, 2, 'user_profile')], NONCE)
      : validateResult(true),
  );
  const adapter = createRecallAdapter(makeConfig(), { post });

  arm(adapter, session, humanMessage);
  const result = await preStep(adapter, session, [humanMessage], {
    kind: 'enter',
    messages: [humanMessage],
  });

  assert.deepEqual(calls[1].body.ids, [
    { id: 7, version: 3 },
    { id: 8, version: 2 },
  ]);
  for (const id of calls[1].body.ids) assert.equal('mention' in id, false);

  const packet = JSON.parse(result.messages[1].content[0].text);
  assert.equal(packet.memories.schema, 'dsh-recall-v2');
  assert.deepEqual(
    packet.memories.items.map((item) => item.mention),
    ['on_topic', 'on_topic'],
  );
});

test('budget truncation keeps validation ids and packet mentions aligned', async () => {
  const session = makeSession({ id: 'mention-budget' });
  const humanMessage = human('m1', 'hello');
  const candidates = Array.from({ length: 5 }, (_, index) =>
    mentioned(
      index % 2 === 0 ? 'may_volunteer' : 'on_topic',
      index + 1,
      1,
      'episode',
      `fact-${index}-${'x'.repeat(300)}`,
    ),
  );
  const { calls, post } = makePost((path) =>
    path === QUERY_PATH ? v2QueryResult(candidates, NONCE) : validateResult(true),
  );
  const adapter = createRecallAdapter(makeConfig(), { post });

  arm(adapter, session, humanMessage);
  const result = await preStep(adapter, session, [humanMessage], {
    kind: 'enter',
    messages: [humanMessage],
  });

  const packet = JSON.parse(result.messages[1].content[0].text);
  const wireIds = calls[1].body.ids;
  assert.ok(wireIds.length >= 1 && wireIds.length < candidates.length);
  assert.equal(wireIds.length, packet.memories.items.length);
  assert.deepEqual(
    wireIds.map(({ id, version, mention }) => [id, version, mention]),
    packet.memories.items.map(({ id, version, mention }) => [id, version, mention]),
  );
});

test('preserves other decision fields and appends after the existing order', async () => {
  const session = makeSession({ id: 'order-session' });
  const first = human('first', 'first text');
  const second = human('second', 'second text');
  const { calls, post } = makePost((path) =>
    path === QUERY_PATH ? queryResult([candidate(1, 1)], NONCE) : validateResult(true),
  );
  const adapter = createRecallAdapter(makeConfig(), { post });

  arm(adapter, session, second);
  const decision = {
    kind: 'enter',
    messages: [first, second],
    startsRequestSeries: false,
    assembly: { arbitrary: true },
    nested: { value: 42 },
  };

  const result = await preStep(adapter, session, [first, second], decision);

  assert.equal(calls.length, 2);
  assert.equal(result.kind, 'enter');
  assert.equal(result.startsRequestSeries, false);
  assert.deepEqual(result.assembly, { arbitrary: true });
  assert.deepEqual(result.nested, { value: 42 });
  assert.equal(result.messages.length, 3);
  assert.equal(result.messages[0], first);
  assert.equal(result.messages[1], second);
  assert.match(result.messages[2].id, /^recall:/);
});

test('joins multiple text blocks with one newline and preserves whitespace', async () => {
  const session = makeSession({ id: 'blocks-session' });
  const message = human('m1', 'ignored', {
    content: [
      { type: 'text', text: '  leading' },
      { type: 'text', text: 'trailing  ' },
    ],
  });
  const { calls, post } = makePost(() => queryResult([], NONCE));
  const adapter = createRecallAdapter(makeConfig(), { post });

  arm(adapter, session, message);
  await preStep(adapter, session, [message], { kind: 'enter', messages: [message] });

  assert.equal(calls.length, 1);
  assert.equal(calls[0].body.query, '  leading\ntrailing  ');
});

// ---------------------------------------------------------------------------
// Persona envelope and wire gates
// ---------------------------------------------------------------------------

test('a published persona with no facts injects once with empty ids and persona_version', async () => {
  const session = makeSession({ id: 'persona-only' });
  const message = human('m1', 'hello persona');
  const persona = publishedPersona(5, 'warm and concise', ['secret']);
  const { calls, post } = makePost((path) =>
    path === QUERY_PATH ? queryResult([], NONCE, persona) : validateResult(true),
  );
  const adapter = createRecallAdapter(makeConfig(), { post });

  arm(adapter, session, message);
  const decision = { kind: 'enter', messages: [message], keep: { yes: true } };
  const result = await preStep(adapter, session, [message], decision);

  assert.deepEqual(calls.map((call) => call.path), [QUERY_PATH, VALIDATE_PATH]);
  assert.deepEqual(calls[0].body, {
    session_id: 'persona-only',
    message_id: 'm1',
    query: 'hello persona',
  });
  assert.deepEqual(calls[1].body, {
    session_id: 'persona-only',
    nonce: NONCE,
    ids: [],
    persona_version: 5,
  });
  assert.deepEqual(Object.keys(calls[1].body).sort(), [
    'ids',
    'nonce',
    'persona_version',
    'session_id',
  ]);

  assert.equal(result.kind, 'enter');
  assert.deepEqual(result.keep, { yes: true });
  assert.equal(result.messages.length, 2);
  assert.equal(result.messages[1].source.kind, 'memory-recall');

  const packet = JSON.parse(result.messages[1].content[0].text);
  assert.equal(packet.schema, 'dsh-host-context-v1');
  assert.deepEqual(packet.persona, persona);
  assert.equal(packet.memories, null);
  assert.equal(adapter.status.injected, 1);
  assert.equal(adapter.status.registered, 0);
  assert.equal(adapter.status.errors, 0);

  // The registered id was consumed before I/O.
  const repeated = await preStep(adapter, session, [message], decision);
  assert.equal(repeated, decision);
  assert.equal(calls.length, 2);
  assert.equal(adapter.status.injected, 1);
});

test('a published persona with facts validates ids and persona_version together', async () => {
  const session = makeSession({ id: 'persona-facts' });
  const message = human('m1', 'hello');
  const persona = publishedPersona(4, 'steady voice');
  const { calls, post } = makePost((path) =>
    path === QUERY_PATH
      ? queryResult([candidate(8, 2)], NONCE, persona)
      : validateResult(true),
  );
  const adapter = createRecallAdapter(makeConfig(), { post });

  arm(adapter, session, message);
  const result = await preStep(adapter, session, [message], {
    kind: 'enter',
    messages: [message],
  });

  assert.deepEqual(calls[1].body, {
    session_id: 'persona-facts',
    nonce: NONCE,
    ids: [{ id: 8, version: 2 }],
    persona_version: 4,
  });
  const packet = JSON.parse(result.messages[1].content[0].text);
  assert.equal(packet.persona.version, 4);
  assert.deepEqual(
    packet.memories.items.map((item) => [item.id, item.version]),
    [[8, 2]],
  );
});

test('a draft or unpublished persona cannot activate a persona-only packet', async () => {
  const drafts = [
    { version: null, content: 'draft text', blocked_terms: [] },
    { version: null, content: '', blocked_terms: [] },
    { version: 3, content: 'draft text', blocked_terms: [], status: 'draft' },
  ];

  for (const [index, persona] of drafts.entries()) {
    const session = makeSession({ id: `draft-${index}` });
    const message = human('m1', 'hello');
    const { calls, post } = makePost((path) => {
      if (path === QUERY_PATH) return queryResult([], NONCE, persona);
      throw new Error('draft persona must not reach validation');
    });
    const adapter = createRecallAdapter(makeConfig(), { post });

    arm(adapter, session, message);
    const decision = { kind: 'enter', messages: [message] };
    const result = await preStep(adapter, session, [message], decision);
    assert.equal(result, decision);
    assert.deepEqual(calls.map((call) => call.path), [QUERY_PATH]);
    assert.equal(adapter.status.injected, 0);
    assert.equal(adapter.status.errors, 0);
    adapter.dispose();
  }
});

test('a rejected draft persona falls back to facts without persona_version', async () => {
  const session = makeSession({ id: 'draft-with-facts' });
  const message = human('m1', 'hello');
  const persona = { version: null, content: 'draft text', blocked_terms: [] };
  const { calls, post } = makePost((path) =>
    path === QUERY_PATH
      ? queryResult([candidate(7, 3)], NONCE, persona)
      : validateResult(true),
  );
  const adapter = createRecallAdapter(makeConfig(), { post });

  arm(adapter, session, message);
  const result = await preStep(adapter, session, [message], {
    kind: 'enter',
    messages: [message],
  });

  assert.deepEqual(calls[1].body, {
    session_id: 'draft-with-facts',
    nonce: NONCE,
    ids: [{ id: 7, version: 3 }],
  });
  assert.equal('persona_version' in calls[1].body, false);
  const packet = JSON.parse(result.messages[1].content[0].text);
  assert.equal(packet.persona, null);
  assert.deepEqual(
    packet.memories.items.map((item) => [item.id, item.version]),
    [[7, 3]],
  );
});

test('a persona dropped by the total budget authorizes only the fact ids', async () => {
  // 8000 units of newline-heavy text is valid persona content, but JSON
  // escaping expands it past the 12000-unit packet budget. The persona is
  // omitted whole; its version must not be sent for validation.
  const persona = {
    version: 9,
    content: `a${'\n'.repeat(7999)}`,
    blocked_terms: [],
  };
  assert.equal(persona.content.length, 8000);

  const session = makeSession({ id: 'persona-budget' });
  const message = human('m1', 'hello');
  const { calls, post } = makePost((path) =>
    path === QUERY_PATH
      ? queryResult([candidate(7, 3)], NONCE, persona)
      : validateResult(true),
  );
  const adapter = createRecallAdapter(makeConfig(), { post });

  arm(adapter, session, message);
  const result = await preStep(adapter, session, [message], {
    kind: 'enter',
    messages: [message],
  });

  assert.deepEqual(calls.map((call) => call.path), [QUERY_PATH, VALIDATE_PATH]);
  assert.deepEqual(calls[1].body, {
    session_id: 'persona-budget',
    nonce: NONCE,
    ids: [{ id: 7, version: 3 }],
  });
  assert.equal('persona_version' in calls[1].body, false);

  const packet = JSON.parse(result.messages[1].content[0].text);
  assert.equal(packet.persona, null);
  assert.deepEqual(
    packet.memories.items.map((item) => [item.id, item.version]),
    [[7, 3]],
  );
  assert.equal(adapter.status.injected, 1);
});

test('a long valid body is persona-only and never appears in the request or output', async () => {
  const longText = 'z'.repeat(MAX_PERSONA_ONLY_UNITS);
  const persona = publishedPersona(6, 'published voice', []);
  const session = makeSession({ id: 'long-persona' });
  const message = human('m-long', longText);
  const { calls, post } = makePost((path) =>
    path === QUERY_PATH
      ? queryResult([], NONCE, persona)
      : validateResult(true),
  );
  const adapter = createRecallAdapter(makeConfig(), { post });

  arm(adapter, session, message);
  const result = await preStep(adapter, session, [message], {
    kind: 'enter',
    messages: [message],
  });

  assert.deepEqual(calls[0].body, {
    session_id: 'long-persona',
    message_id: 'm-long',
    query: '',
    persona_only: true,
  });
  assert.equal(JSON.stringify(calls).includes(longText), false);
  assert.deepEqual(calls[1].body, {
    session_id: 'long-persona',
    nonce: NONCE,
    ids: [],
    persona_version: 6,
  });

  assert.equal(result.messages.length, 2);
  const text = result.messages[1].content[0].text;
  assert.equal(text.includes(longText), false);
  const packet = JSON.parse(text);
  assert.equal(packet.persona.version, 6);
  assert.equal(packet.memories, null);
  assert.equal(adapter.status.injected, 1);
});

// ---------------------------------------------------------------------------
// Registration eligibility
// ---------------------------------------------------------------------------

test('does not arm seed-like, next-step, replaced, assistant, plugin, attachment, bad UTF-16, subagent, invalid, or old events', async () => {
  const invalidUtf16 = human('bad-utf16', '\ud800');
  const nulText = human('nul-text', 'a\u0000b');
  const attachment = human('attachment', 'ignored', {
    content: [{ type: 'image', data: 'not-text' }],
  });
  const cases = [
    {
      name: 'seed/no live event',
      session: makeSession({ id: 'seed' }),
      message: human('seed-message', 'seed text'),
      event: null,
    },
    {
      name: 'next-step target',
      session: makeSession({ id: 'next-step' }),
      message: human('next-step-message', 'next step text'),
      event: spliceEvent([human('next-step-message', 'next step text')], {
        target: 'next-step',
      }),
    },
    {
      name: 'replace/removal',
      session: makeSession({ id: 'replace' }),
      message: human('replace-message', 'replacement text'),
      event: spliceEvent([human('replace-message', 'replacement text')], {
        removedCount: 1,
      }),
    },
    {
      name: 'assistant inserted',
      session: makeSession({ id: 'assistant' }),
      message: human('assistant-message', 'assistant text'),
      event: spliceEvent([
        human('assistant-message', 'assistant text', { role: 'assistant' }),
      ]),
    },
    {
      name: 'plugin inserted',
      session: makeSession({ id: 'plugin' }),
      message: human('plugin-message', 'plugin text'),
      event: spliceEvent([
        human('plugin-message', 'plugin text', { source: { kind: 'plugin:memory' } }),
      ]),
    },
    {
      name: 'attachment block',
      session: makeSession({ id: 'attachment' }),
      message: attachment,
      event: spliceEvent([attachment]),
    },
    {
      name: 'lone surrogate',
      session: makeSession({ id: 'bad-utf16' }),
      message: invalidUtf16,
      event: spliceEvent([invalidUtf16]),
    },
    {
      name: 'NUL in text',
      session: makeSession({ id: 'nul-text' }),
      message: nulText,
      event: spliceEvent([nulText]),
    },
    {
      name: 'subagent session',
      session: makeSession({
        id: 'subagent',
        header: { version: 4, id: 'subagent', createdAt: 0, origin: 'subagent' },
      }),
      message: human('subagent-message', 'subagent text'),
      event: spliceEvent([human('subagent-message', 'subagent text')]),
    },
    {
      name: 'invalid session',
      session: makeSession({ id: 'invalid', invalid: true }),
      message: human('invalid-message', 'invalid text'),
      event: spliceEvent([human('invalid-message', 'invalid text')]),
    },
    {
      name: 'seq before firstLiveSeq',
      session: makeSession({ id: 'old-seq', firstLiveSeq: 5 }),
      message: human('old-message', 'old text'),
      event: spliceEvent([human('old-message', 'old text')], {}, { seq: 4 }),
    },
    {
      name: 'empty inserted',
      session: makeSession({ id: 'empty' }),
      message: human('empty-message', 'empty text'),
      event: spliceEvent([]),
    },
  ];

  for (const item of cases) {
    const { calls, post } = makePost(() => {
      throw new Error('ineligible event must not reach the network');
    });
    const adapter = createRecallAdapter(makeConfig(), { post });

    if (item.event !== null) {
      assert.equal(adapter.onSessionEvent(item.session, item.event), undefined, item.name);
    }
    assert.equal(adapter.status.registered, 0, item.name);

    const decision = { kind: 'enter', messages: [item.message] };
    const result = await preStep(adapter, item.session, [item.message], decision);
    assert.equal(result, decision, item.name);
    assert.equal(calls.length, 0, item.name);
    assert.equal(adapter.status.injected, 0, item.name);
    adapter.dispose();
  }
});

test('requires exactly one armed human in the claimed batch', async () => {
  const session = makeSession({ id: 'one-of-many' });
  const first = human('first', 'first text');
  const second = human('second', 'second text');
  const { calls, post } = makePost(() => queryResult([], NONCE));
  const adapter = createRecallAdapter(makeConfig(), { post });

  arm(adapter, session, first);
  arm(adapter, session, second);

  const bothDecision = { kind: 'enter', messages: [first, second] };
  const bothResult = await preStep(
    adapter,
    session,
    [first, second],
    bothDecision,
  );
  assert.equal(bothResult, bothDecision);
  assert.equal(calls.length, 0);
  assert.equal(adapter.status.registered, 2);

  const oneDecision = { kind: 'enter', messages: [first] };
  await preStep(adapter, session, [first], oneDecision);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].body.message_id, 'first');
});

test('does not inject when the decision no longer carries the claimed human, and consumes it', async () => {
  const session = makeSession({ id: 'removed-from-decision' });
  const message = human('m1', 'hello');
  const { calls, post } = makePost(() => {
    throw new Error('removed decision message must not query');
  });
  const adapter = createRecallAdapter(makeConfig(), { post });

  arm(adapter, session, message);
  const removedDecision = { kind: 'enter', messages: [] };
  const result = await preStep(adapter, session, [message], removedDecision);
  assert.equal(result, removedDecision);
  assert.equal(calls.length, 0);
  assert.equal(adapter.status.registered, 0);

  // The id was consumed on the failed attempt, so a later step 1 cannot inject.
  const laterDecision = { kind: 'enter', messages: [message] };
  const later = await preStep(adapter, session, [message], laterDecision);
  assert.equal(later, laterDecision);
  assert.equal(calls.length, 0);
});

test('tool steps and non-enter decisions never inject', async () => {
  const session = makeSession({ id: 'steps' });
  const message = human('m1', 'hello');
  const { calls, post } = makePost(() => queryResult([], NONCE));
  const adapter = createRecallAdapter(makeConfig(), { post });

  arm(adapter, session, message);
  const decision = { kind: 'enter', messages: [message] };

  const toolStep = await preStep(adapter, session, [message], decision, 2);
  assert.equal(toolStep, decision);
  assert.equal(calls.length, 0);
  assert.equal(adapter.status.registered, 1);

  const rejected = await preStep(
    adapter,
    session,
    [message],
    { kind: 'reject' },
    1,
  );
  assert.deepEqual(rejected, { kind: 'reject' });
  assert.equal(calls.length, 0);
  assert.equal(adapter.status.registered, 1);

  await preStep(adapter, session, [message], decision, 1);
  assert.equal(calls.length, 1);
});

// ---------------------------------------------------------------------------
// Query bounds and response gates
// ---------------------------------------------------------------------------

test('queries only human text up to 500 UTF-16 units and sends longer bodies persona-only', async () => {
  const text500 = 'x'.repeat(MAX_QUERY_UNITS);
  const shortSession = makeSession({ id: 'len-500' });
  const shortMessage = human('m500', text500);
  const { calls, post } = makePost(() => queryResult([], NONCE));
  const adapter = createRecallAdapter(makeConfig(), { post });

  arm(adapter, shortSession, shortMessage);
  await preStep(adapter, shortSession, [shortMessage], {
    kind: 'enter',
    messages: [shortMessage],
  });

  assert.equal(calls.length, 1);
  assert.equal(calls[0].body.query, text500);
  assert.equal(calls[0].body.query.length, MAX_QUERY_UNITS);
  assert.equal('persona_only' in calls[0].body, false);

  const longText = 'x'.repeat(MAX_QUERY_UNITS + 1);
  const longSession = makeSession({ id: 'len-501' });
  const longMessage = human('m501', longText);
  const longPost = makePost(() => queryResult([], NONCE));
  const longAdapter = createRecallAdapter(makeConfig(), { post: longPost.post });

  arm(longAdapter, longSession, longMessage);
  const longDecision = { kind: 'enter', messages: [longMessage] };
  const longResult = await preStep(
    longAdapter,
    longSession,
    [longMessage],
    longDecision,
  );
  assert.equal(longResult, longDecision);
  assert.deepEqual(longPost.calls.map((call) => call.path), [QUERY_PATH]);
  assert.deepEqual(longPost.calls[0].body, {
    session_id: 'len-501',
    message_id: 'm501',
    query: '',
    persona_only: true,
  });
  assert.equal(JSON.stringify(longPost.calls).includes(longText), false);
  assert.equal(longAdapter.status.registered, 0);
  assert.equal(longAdapter.status.injected, 0);
  assert.equal(longAdapter.status.errors, 0);
});

test('skips messages longer than 20000 UTF-16 units without querying', async () => {
  const session = makeSession({ id: 'too-long' });
  const message = human('m1', 'x'.repeat(MAX_PERSONA_ONLY_UNITS + 1));
  const { calls, post } = makePost(() => {
    throw new Error('over-budget text must not query');
  });
  const adapter = createRecallAdapter(makeConfig(), { post });

  arm(adapter, session, message);
  const decision = { kind: 'enter', messages: [message] };
  const result = await preStep(adapter, session, [message], decision);
  assert.equal(result, decision);
  assert.equal(calls.length, 0);
  assert.equal(adapter.status.registered, 0);
  assert.equal(adapter.status.injected, 0);
  assert.equal(adapter.status.errors, 0);
});

test('emoji length is counted in UTF-16 code units', async () => {
  const atLimit = '😀'.repeat(250);
  const overLimit = '😀'.repeat(251);
  const { calls, post } = makePost(() => queryResult([], NONCE));
  const adapter = createRecallAdapter(makeConfig(), { post });

  const session = makeSession({ id: 'emoji-ok' });
  const message = human('m1', atLimit);
  arm(adapter, session, message);
  await preStep(adapter, session, [message], { kind: 'enter', messages: [message] });
  assert.equal(calls.length, 1);
  assert.equal(calls[0].body.query.length, 500);

  const overSession = makeSession({ id: 'emoji-over' });
  const overMessage = human('m2', overLimit);
  const overPost = makePost(() => queryResult([], NONCE));
  const overAdapter = createRecallAdapter(makeConfig(), { post: overPost.post });
  arm(overAdapter, overSession, overMessage);
  await preStep(overAdapter, overSession, [overMessage], {
    kind: 'enter',
    messages: [overMessage],
  });
  assert.equal(overPost.calls.length, 1);
  assert.equal(overPost.calls[0].body.query, '');
  assert.equal(overPost.calls[0].body.persona_only, true);
});

test('no candidates and invalid nonces never reach validation', async () => {
  const emptySession = makeSession({ id: 'empty-candidates' });
  const emptyMessage = human('m1', 'hello');
  const emptyPost = makePost(() => queryResult([], NONCE));
  const emptyAdapter = createRecallAdapter(makeConfig(), { post: emptyPost.post });

  arm(emptyAdapter, emptySession, emptyMessage);
  const emptyDecision = { kind: 'enter', messages: [emptyMessage] };
  const emptyResult = await preStep(
    emptyAdapter,
    emptySession,
    [emptyMessage],
    emptyDecision,
  );
  assert.equal(emptyResult, emptyDecision);
  assert.deepEqual(
    emptyPost.calls.map((call) => call.path),
    [QUERY_PATH],
  );
  assert.equal(emptyAdapter.status.injected, 0);
  assert.equal(emptyAdapter.status.errors, 0);

  // An empty packet needs neither a nonce nor a validation round trip.
  const noNonceSession = makeSession({ id: 'no-nonce-empty' });
  const noNonceMessage = human('m3', 'hello');
  const noNoncePost = makePost(() => ({
    ok: true,
    result: { candidates: [] },
  }));
  const noNonceAdapter = createRecallAdapter(makeConfig(), {
    post: noNoncePost.post,
  });
  arm(noNonceAdapter, noNonceSession, noNonceMessage);
  const noNonceDecision = { kind: 'enter', messages: [noNonceMessage] };
  const noNonceResult = await preStep(
    noNonceAdapter,
    noNonceSession,
    [noNonceMessage],
    noNonceDecision,
  );
  assert.equal(noNonceResult, noNonceDecision);
  assert.deepEqual(
    noNoncePost.calls.map((call) => call.path),
    [QUERY_PATH],
  );
  assert.equal(noNonceAdapter.status.injected, 0);
  assert.equal(noNonceAdapter.status.errors, 0);

  const badNonceSession = makeSession({ id: 'bad-nonce' });
  const badNonceMessage = human('m2', 'hello');
  const badNoncePost = makePost(() => queryResult([candidate()], 'short'));
  const badNonceAdapter = createRecallAdapter(makeConfig(), {
    post: badNoncePost.post,
  });

  arm(badNonceAdapter, badNonceSession, badNonceMessage);
  const badDecision = { kind: 'enter', messages: [badNonceMessage] };
  const badResult = await preStep(
    badNonceAdapter,
    badNonceSession,
    [badNonceMessage],
    badDecision,
  );
  assert.equal(badResult, badDecision);
  assert.deepEqual(
    badNoncePost.calls.map((call) => call.path),
    [QUERY_PATH],
  );
  assert.equal(badNonceAdapter.status.injected, 0);
  assert.equal(badNonceAdapter.status.errors, 1);
});

test('validation must be strictly true and a denial is not retried', async () => {
  for (const allowed of [false, 1, 'true']) {
    const session = makeSession({ id: `validate-${String(allowed)}` });
    const message = human('m1', 'hello');
    const { calls, post } = makePost((path) =>
      path === QUERY_PATH
        ? queryResult([candidate()], NONCE)
        : validateResult(allowed),
    );
    const adapter = createRecallAdapter(makeConfig(), { post });

    arm(adapter, session, message);
    const decision = { kind: 'enter', messages: [message] };
    const result = await preStep(adapter, session, [message], decision);
    assert.equal(result, decision);
    assert.equal(calls.length, 2);
    assert.equal(adapter.status.injected, 0);
    assert.equal(adapter.status.registered, 0);

    await preStep(adapter, session, [message], decision);
    assert.equal(calls.length, 2);
  }
});

test('transport and response errors fail closed without retry', async () => {
  const failingCases = [
    {
      name: 'query transport error',
      handler: () => {
        throw new Error('query failed');
      },
    },
    {
      name: 'validate transport error',
      handler: (path) => {
        if (path === QUERY_PATH) return queryResult([candidate()], NONCE);
        throw new Error('validate failed');
      },
    },
    {
      name: 'malformed query envelope',
      handler: (path) =>
        path === QUERY_PATH ? { ok: false, result: {} } : validateResult(true),
    },
    {
      name: 'malformed candidates',
      handler: (path) =>
        path === QUERY_PATH
          ? { ok: true, result: { candidates: 'nope', nonce: NONCE } }
          : validateResult(true),
    },
    {
      name: 'malformed validate envelope',
      handler: (path) =>
        path === QUERY_PATH
          ? queryResult([candidate()], NONCE)
          : { ok: true, result: {} },
    },
  ];

  for (const item of failingCases) {
    const session = makeSession({ id: `error-${item.name}` });
    const message = human('m1', 'hello');
    const { calls, post } = makePost(item.handler);
    const adapter = createRecallAdapter(makeConfig(), { post });

    arm(adapter, session, message);
    const decision = { kind: 'enter', messages: [message] };
    const result = await preStep(adapter, session, [message], decision);
    assert.equal(result, decision, item.name);
    assert.equal(adapter.status.injected, 0, item.name);
    assert.equal(adapter.status.registered, 0, item.name);
    assert.equal(adapter.status.errors, 1, item.name);
    const callCount = calls.length;

    await preStep(adapter, session, [message], decision);
    assert.equal(calls.length, callCount, item.name);
    assert.equal(adapter.status.errors, 1, item.name);
  }
});

// ---------------------------------------------------------------------------
// Abort, disposal, and lifecycle
// ---------------------------------------------------------------------------

test('abort before or during a query fails closed', async () => {
  const unusedSession = makeSession({ id: 'abort-before' });
  const unusedMessage = human('m1', 'hello');
  const unusedPost = makePost(() => {
    throw new Error('pre-aborted signal must not post');
  });
  const unusedAdapter = createRecallAdapter(makeConfig(), { post: unusedPost.post });
  arm(unusedAdapter, unusedSession, unusedMessage);

  const controller = new AbortController();
  controller.abort();
  const unusedDecision = { kind: 'enter', messages: [unusedMessage] };
  const unusedResult = await preStep(
    unusedAdapter,
    unusedSession,
    [unusedMessage],
    unusedDecision,
    1,
    controller.signal,
  );
  assert.equal(unusedResult, unusedDecision);
  assert.equal(unusedPost.calls.length, 0);
  assert.equal(unusedAdapter.status.injected, 0);
  assert.equal(unusedAdapter.status.errors, 0);

  let seenSignal;
  const session = makeSession({ id: 'abort-during' });
  const message = human('m2', 'hello');
  const post = (path, body, options) =>
    new Promise((resolve, reject) => {
      seenSignal = options.signal;
      options.signal.addEventListener(
        'abort',
        () => reject(new Error('aborted')),
        { once: true },
      );
    });
  const adapter = createRecallAdapter(makeConfig(), { post });
  arm(adapter, session, message);

  const duringController = new AbortController();
  const decision = { kind: 'enter', messages: [message] };
  const pending = preStep(
    adapter,
    session,
    [message],
    decision,
    1,
    duringController.signal,
  );
  await waitFor(() => seenSignal !== undefined);
  duringController.abort();
  const result = await pending;

  assert.equal(result, decision);
  assert.equal(seenSignal.aborted, true);
  assert.equal(adapter.status.injected, 0);
  assert.equal(adapter.status.errors, 0);
});

test('dispose aborts in-flight HTTP, clears registrations, and prevents injection', async () => {
  let seenSignal;
  const session = makeSession({ id: 'dispose-session' });
  const message = human('m1', 'hello');
  const post = (path, body, options) =>
    new Promise((resolve, reject) => {
      seenSignal = options.signal;
      options.signal.addEventListener(
        'abort',
        () => reject(new Error('aborted')),
        { once: true },
      );
    });
  const adapter = createRecallAdapter(makeConfig(), { post });
  arm(adapter, session, message);
  assert.equal(adapter.status.registered, 1);

  const decision = { kind: 'enter', messages: [message] };
  const pending = preStep(adapter, session, [message], decision);
  await waitFor(() => seenSignal !== undefined);

  adapter.dispose();
  assert.equal(adapter.status.disposed, true);
  assert.equal(adapter.status.registered, 0);

  const result = await pending;
  assert.equal(result, decision);
  assert.equal(seenSignal.aborted, true);
  assert.equal(adapter.status.injected, 0);
  assert.equal(adapter.status.errors, 0);

  // A disposed adapter ignores later live events and later pre-step calls.
  const late = human('m2', 'late');
  assert.equal(adapter.onSessionEvent(session, spliceEvent([late])), undefined);
  assert.equal(adapter.status.registered, 0);
  const lateDecision = { kind: 'enter', messages: [late] };
  const lateResult = await preStep(adapter, session, [late], lateDecision);
  assert.equal(lateResult, lateDecision);
});

// ---------------------------------------------------------------------------
// Budgets and self-collection
// ---------------------------------------------------------------------------

test('caps pending message ids at 32 per session and sessions at 128', async () => {
  const session = makeSession({ id: 'budget-session' });
  const messages = Array.from({ length: MAX_MESSAGE_IDS + 1 }, (_, index) =>
    human(`budget-${index}`, `text-${index}`),
  );
  const { calls, post } = makePost(() => queryResult([], NONCE));
  const adapter = createRecallAdapter(makeConfig(), { post });

  adapter.onSessionEvent(session, spliceEvent(messages));
  assert.equal(adapter.status.registered, MAX_MESSAGE_IDS);

  const overDecision = { kind: 'enter', messages: [messages[MAX_MESSAGE_IDS]] };
  const overResult = await preStep(
    adapter,
    session,
    [messages[MAX_MESSAGE_IDS]],
    overDecision,
  );
  assert.equal(overResult, overDecision);
  assert.equal(calls.length, 0);

  const firstDecision = { kind: 'enter', messages: [messages[0]] };
  await preStep(adapter, session, [messages[0]], firstDecision);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].body.message_id, 'budget-0');

  const sessionPost = makePost(() => queryResult([], NONCE));
  const sessionAdapter = createRecallAdapter(makeConfig(), {
    post: sessionPost.post,
  });
  for (let index = 0; index <= MAX_SESSIONS; index += 1) {
    const currentSession = makeSession({ id: `budget-session-${index}` });
    const currentMessage = human(`budget-message-${index}`, `text-${index}`);
    sessionAdapter.onSessionEvent(currentSession, spliceEvent([currentMessage]));
  }
  assert.equal(sessionAdapter.status.registered, MAX_SESSIONS);

  const overSession = makeSession({ id: `budget-session-${MAX_SESSIONS}` });
  const overMessage = human(`budget-message-${MAX_SESSIONS}`, 'over');
  const overSessionDecision = { kind: 'enter', messages: [overMessage] };
  const overSessionResult = await preStep(
    sessionAdapter,
    overSession,
    [overMessage],
    overSessionDecision,
  );
  assert.equal(overSessionResult, overSessionDecision);
  assert.equal(sessionPost.calls.length, 0);

  const firstSession = makeSession({ id: 'budget-session-0' });
  const firstMessage = human('budget-message-0', 'text-0');
  await preStep(sessionAdapter, firstSession, [firstMessage], {
    kind: 'enter',
    messages: [firstMessage],
  });
  assert.equal(sessionPost.calls.length, 1);
});

test('the injected recall message is not collected as a new human turn', async () => {
  const session = makeSession({ id: 'self-collection' });
  const message = human('m1', 'hello');
  const { calls, post } = makePost((path) =>
    path === QUERY_PATH
      ? queryResult([candidate()], NONCE)
      : validateResult(true),
  );
  const adapter = createRecallAdapter(makeConfig(), { post });

  arm(adapter, session, message);
  const result = await preStep(adapter, session, [message], {
    kind: 'enter',
    messages: [message],
  });
  const recall = result.messages[1];
  assert.match(recall.id, /^recall:/);
  assert.equal(calls.length, 2);

  // Feed the injected durable message back as a live next-turn splice. Its
  // source is memory-recall, not user, so it must not arm a new query.
  assert.equal(
    adapter.onSessionEvent(session, spliceEvent([recall], {}, { seq: 1 })),
    undefined,
  );
  assert.equal(adapter.status.registered, 0);

  const selfDecision = { kind: 'enter', messages: [recall] };
  const selfResult = await preStep(adapter, session, [recall], selfDecision);
  assert.equal(selfResult, selfDecision);
  assert.equal(calls.length, 2);
});

// ---------------------------------------------------------------------------
// Plugin wiring and configuration
// ---------------------------------------------------------------------------

test('apply registers exactly two hooks and one cleanup effect', async () => {
  const hooks = new Map();
  let cleanup;
  const ctx = {
    on(name, handler) {
      hooks.set(name, handler);
      return () => {};
    },
    effect(factory) {
      cleanup = factory();
    },
  };

  apply(ctx, makeConfig());

  assert.deepEqual(
    [...hooks.keys()].sort(),
    ['agent/pre-step', 'session/event'],
  );

  const eventHandler = hooks.get('session/event');
  const session = makeSession({ id: 'apply-session' });
  assert.equal(
    eventHandler(session, spliceEvent([human('m1', 'hello')])),
    undefined,
  );

  const preHandler = hooks.get('agent/pre-step');
  const decision = { kind: 'enter', messages: [] };
  const promise = preHandler(
    {
      agent: { session },
      messages: [],
      turn: 1,
      step: 2,
      signal: new AbortController().signal,
    },
    async () => decision,
  );
  assert.equal(typeof promise.then, 'function');
  assert.equal(await promise, decision);

  assert.equal(typeof cleanup, 'function');
  cleanup();
  cleanup();
});

test('config is exactly origin and token, and options are validated', () => {
  assert.throws(
    () => createRecallAdapter({ ...makeConfig(), client: 'cli' }),
    /INVALID_CONFIG/,
  );
  assert.throws(
    () => createRecallAdapter({ origin: ORIGIN }),
    /INVALID_CONFIG/,
  );
  assert.throws(
    () => createRecallAdapter({ origin: 'http://localhost:43123', token: TOKEN }),
    /INVALID_CONFIG/,
  );
  assert.throws(
    () => createRecallAdapter({ origin: ORIGIN, token: 'short' }),
    /INVALID_CONFIG/,
  );
  assert.throws(
    () => createRecallAdapter(makeConfig(), { post: 'not-a-function' }),
    /INVALID_OPTIONS/,
  );

  const adapter = createRecallAdapter(makeConfig(), {
    post: async () => ({ ok: true, result: {} }),
  });
  assert.deepEqual(Object.keys(adapter.status).sort(), [
    'disposed',
    'errors',
    'injected',
    'registered',
  ]);
  assert.equal(JSON.stringify(adapter.status).includes(TOKEN), false);
  assert.equal(JSON.stringify(adapter.status).includes(ORIGIN), false);
  adapter.dispose();
});
