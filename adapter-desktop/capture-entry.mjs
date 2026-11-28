/**
 * Desktop capture entry with existing-agent hot attachment.
 *
 * `agent/created` is still prepended so a newly published agent is announced
 * before the host controller's serial bail. An agent that already exists when
 * this plugin loads does not emit that event again. `ctx.agents.roots()` is
 * the public registry of in-memory live top-level agents. Each root's session
 * is passed through the shared metadata handshake, which reads only the log
 * length and rejects a subagent header. Owned child agents are not visited.
 * `agents.list()` and `sessions.list()` are not used.
 *
 * Already-appended events are not replayed. If the arming handshake executes
 * after a newer append, that append stays below `min_seq` and is skipped.
 * Later live events remain eligible. This entry does not lower the floor.
 */
import { createAdapter, inject, name } from '../adapter/index.mjs';

export { inject, name };

function attachLiveRoots(ctx, adapter) {
  let roots;
  try {
    if (typeof ctx.agents?.roots !== 'function') return;
    roots = ctx.agents.roots();
  } catch {
    return;
  }
  if (!Array.isArray(roots)) return;
  for (const agent of roots) {
    try {
      adapter.announceSession(agent?.session);
    } catch {
      // One rejected entry must not block the remaining roots or the host.
    }
  }
}

export function apply(ctx, config) {
  const adapter = createAdapter(config);

  ctx.on('agent/created', (payload) => {
    try {
      adapter.announceSession(payload?.agent?.session);
    } catch {
      // Listener containment: never disturb other agent/created observers.
    }
    return undefined;
  }, { prepend: true });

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
  attachLiveRoots(ctx, adapter);
}

export default { name, inject, apply };
