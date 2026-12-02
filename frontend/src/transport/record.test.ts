import { expect, it, vi } from 'vitest';
import overlap from '../../test/fixtures/record-refresh-overlap.json';
import witnessedAppend from '../../test/fixtures/record-v2.json';
import { createApiClient } from '../api/client';
import { contextKey } from '../api/identity';
import { createBoardStore } from '../store/board';
import { createRecordLoader, REFRESH_MAX_PAGES, RESOLVE_MAX_PAGES } from './record';

function deferred<T>() {
  let resolve: (value: T) => void = () => undefined;
  const promise = new Promise<T>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

function overlapRecord(
  focus: { harness: string; sid: string },
  reply: (
    before: string | null,
    signal: AbortSignal | null | undefined,
  ) => Response | Promise<Response>,
) {
  const scope = { projectKey: '/one', focus };
  const store = createBoardStore({ now: () => 0 });
  const loader = createRecordLoader({
    store,
    client: createApiClient({
      async fetch(url, init) {
        return reply(new URLSearchParams(url.split('?')[1]).get('before'), init?.signal);
      },
    }),
  });
  const record = () => store.getSnapshot().records.get(contextKey(scope.projectKey, focus));
  const titles = () => record()?.entries.map((entry) => entry.summary);
  return { loader, scope, record, titles };
}

it('a reader leaving a session aborts its request even when the network ignores cancellation', async () => {
  let signal: AbortSignal | null | undefined;
  const client = createApiClient({
    fetch: (_url, init) => {
      signal = init?.signal;
      return new Promise<Response>(() => undefined);
    },
  });
  const store = createBoardStore({ now: () => 0 });
  const loader = createRecordLoader({ client, store });
  const scope = { projectKey: '/one', focus: { harness: 'claude', sid: 'same' } };
  const leave = loader.open(scope);
  expect(signal?.aborted).toBe(false);
  leave();
  await Promise.resolve();
  expect(signal?.aborted).toBe(true);
  expect(store.getSnapshot().records.has(contextKey(scope.projectKey, scope.focus))).toBe(false);
  loader.dispose();
});

it('a reader opening identical session ids in different projects keeps their pages apart', async () => {
  const client = createApiClient({
    fetch: (url) => {
      const query = new URLSearchParams(url.split('?')[1]);
      return Promise.resolve(
        new Response(
          JSON.stringify({
            session: { harness: 'claude', sid: 'same' },
            entries: [],
            state: 'ok',
            next: query.get('project'),
            reached_start: false,
            bound: null,
            scanned_bytes: 0,
            kinds: ['user_message', 'agent_message'],
          }),
        ),
      );
    },
  });
  const store = createBoardStore({ now: () => 0 });
  const loader = createRecordLoader({ client, store });
  const focus = { harness: 'claude', sid: 'same' };
  const first = loader.open({ projectKey: '/one', focus });
  const second = loader.open({ projectKey: '/two', focus });
  await loader.more({ projectKey: '/one', focus });
  await loader.more({ projectKey: '/two', focus });
  expect(store.getSnapshot().records.get(contextKey('/one', focus))?.next).toBe('/one');
  expect(store.getSnapshot().records.get(contextKey('/two', focus))?.next).toBe('/two');
  first();
  await Promise.resolve();
  expect(store.getSnapshot().records.size).toBe(1);
  second();
  loader.dispose();
});

/* The reader's own finished press may read older pages for what its reading cites. Each test serves a record
   of `total` pages, fifty entries apiece, newest first, and counts what the loader asks for. */
function servedRecord(options: { total: number; fail?: number }) {
  const asked: (string | null)[] = [];
  const client = createApiClient({
    fetch: (url) => {
      const before = new URLSearchParams(url.split('?')[1]).get('before');
      asked.push(before);
      const page = before ? Number(before.slice(1)) : 0;
      if (options.fail === page) return Promise.resolve(new Response('{}', { status: 500 }));
      const entries = Array.from({ length: 2 }, (_, index) => ({
        fact_id: `f${String(page)}-${String(index)}`,
        at: 1000 - page * 10 - index,
      }));
      const last = page === options.total - 1;
      return Promise.resolve(
        new Response(
          JSON.stringify({
            session: { harness: 'claude', sid: 'same' },
            entries,
            state: 'ok',
            next: last ? null : `p${String(page + 1)}`,
            reached_start: last,
            bound: null,
            scanned_bytes: 0,
            kinds: ['user_message', 'agent_message'],
          }),
        ),
      );
    },
  });
  const store = createBoardStore({ now: () => 0 });
  const loader = createRecordLoader({ client, store });
  const scope = { projectKey: '/one', focus: { harness: 'claude', sid: 'same' } };
  const record = () => store.getSnapshot().records.get(contextKey(scope.projectKey, scope.focus));
  return { asked, loader, scope, record };
}
const holds =
  (id: string) => (snapshot: ReturnType<ReturnType<typeof createBoardStore>['getSnapshot']>) =>
    [...snapshot.records.values()].some((entry) =>
      entry.entries.some((fact) => fact.fact_id === id),
    );

it('resolving reads older pages until the test holds, and not one more', async () => {
  const { asked, loader, scope, record } = servedRecord({ total: 10 });
  loader.open(scope);
  await loader.resolve(scope, holds('f3-0'));
  expect(asked).toEqual([null, 'p1', 'p2', 'p3']);
  expect(record()?.pages).toBe(4);
  loader.dispose();
});

it('resolving stops at the start of the record', async () => {
  const { asked, loader, scope, record } = servedRecord({ total: 3 });
  loader.open(scope);
  await loader.resolve(scope, () => false);
  expect(asked).toHaveLength(3);
  expect(record()?.reachedStart).toBe(true);
  loader.dispose();
});

it('resolving stops after its page cap, so a citation the record never held cannot walk the whole history', async () => {
  const { asked, loader, scope } = servedRecord({ total: 500 });
  loader.open(scope);
  await loader.resolve(scope, () => false);
  expect(asked).toHaveLength(RESOLVE_MAX_PAGES + 1);
  loader.dispose();
});

it('resolving ends on a page that fails, and leaves the record for the reader to continue', async () => {
  const { asked, loader, scope, record } = servedRecord({ total: 10, fail: 2 });
  loader.open(scope);
  await loader.resolve(scope, () => false);
  expect(asked).toEqual([null, 'p1', 'p2']);
  expect(record()?.status).toBe('error');
  loader.dispose();
});

it('resolving ends when the reader leaves the session', async () => {
  const { asked, loader, scope, record } = servedRecord({ total: 10 });
  const leave = loader.open(scope);
  const run = loader.resolve(scope, () => false);
  leave();
  await run;
  expect(asked.length).toBeLessThan(3);
  expect(record()).toBeUndefined();
  loader.dispose();
});

it('resolving with no opening reads nothing, and a second press shares the run and replaces its test', async () => {
  const idle = servedRecord({ total: 10 });
  await idle.loader.resolve(idle.scope, () => false);
  expect(idle.asked).toEqual([]);
  idle.loader.dispose();
  const { asked, loader, scope } = servedRecord({ total: 10 });
  loader.open(scope);
  const first = loader.resolve(scope, () => false);
  const second = loader.resolve(scope, holds('f2-0'));
  expect(second).toBe(first);
  await first;
  expect(asked).toEqual([null, 'p1', 'p2']);
  loader.dispose();
});

/* A record that grows while the page is open. Entries are kept oldest first and a page is cut from the newest
   end. A cursor names how many entries lie before its page, so an append never moves an older page, which is
   the server's own rule for its byte cursors. */
function liveRecord(initial: number, pageSize = 2, harness = 'claude') {
  const entries: { fact_id: string; at: number }[] = [];
  const grow = (count: number) => {
    for (let i = 0; i < count; i += 1)
      entries.push({ fact_id: `m${String(entries.length)}`, at: 1000 + entries.length });
  };
  grow(initial);
  const asked: (string | null)[] = [];
  const state = {
    fail: false,
    intercept: null as null | ((before: string | null) => Response | undefined),
    hold: null as null | (() => void),
    onAsk: null as null | ((count: number) => void),
    holdOlder: null as null | string,
    releaseOlder: null as null | (() => void),
    stale: false,
    signals: [] as (AbortSignal | null | undefined)[],
  };
  const client = createApiClient({
    fetch: (url, init) => {
      const before = new URLSearchParams(url.split('?')[1]).get('before');
      asked.push(before);
      state.signals.push(init?.signal);
      state.onAsk?.(asked.length);
      const intercepted = state.intercept?.(before);
      if (intercepted) return Promise.resolve(intercepted);
      if (state.fail) return Promise.resolve(new Response('{}', { status: 500 }));
      if (state.stale)
        return Promise.resolve(
          new Response(
            JSON.stringify({
              session: { harness, sid: 'same' },
              entries: [],
              state: 'stale',
              next: null,
              reached_start: false,
              bound: null,
              scanned_bytes: 0,
              kinds: ['user_message', 'agent_message'],
            }),
          ),
        );
      const end = before === null ? entries.length : Number(before);
      const start = Math.max(0, end - pageSize);
      const body = new Response(
        JSON.stringify({
          session: { harness, sid: 'same' },
          entries: entries.slice(start, end).reverse(),
          state: 'ok',
          next: start === 0 ? null : String(start),
          reached_start: start === 0,
          bound: null,
          scanned_bytes: 0,
          kinds: ['user_message', 'agent_message'],
        }),
      );
      if (state.holdOlder !== null && before === state.holdOlder)
        return new Promise<Response>((resolve) => {
          state.releaseOlder = () => resolve(body);
        });
      if (!state.hold) return Promise.resolve(body);
      return new Promise<Response>((resolve) => {
        state.hold = () => resolve(body);
      });
    },
  });
  const store = createBoardStore({ now: () => 0 });
  const loader = createRecordLoader({ client, store });
  const scope = { projectKey: '/one', focus: { harness, sid: 'same' } };
  const record = () => store.getSnapshot().records.get(contextKey(scope.projectKey, scope.focus));
  const ids = () => record()?.entries.map((fact) => fact.fact_id);
  const opened = async () => {
    const leave = loader.open(scope);
    await vi.waitFor(() => expect(record()?.status).toBe('loaded'));
    return leave;
  };
  return { asked, grow, loader, scope, record, ids, opened, state, store };
}

it('a refresh adds what arrived after the opening and leaves the older cursor where it was', async () => {
  const { asked, grow, loader, scope, record, ids, opened } = liveRecord(6);
  await opened();
  expect(ids()).toEqual(['m5', 'm4']);
  const cursor = record()?.next;
  await loader.refresh(scope, 1);
  expect(asked).toEqual([null]);
  grow(1);
  await loader.refresh(scope, 2);
  expect(ids()).toEqual(['m6', 'm5', 'm4']);
  expect(record()?.next).toBe(cursor);
  expect(record()?.pages).toBe(1);
  expect(record()?.status).toBe('loaded');
  loader.dispose();
});

it('a refresh keeps the older pages the reader loaded, and reads nothing for a stamp it has seen', async () => {
  const { asked, grow, loader, scope, record, ids, opened } = liveRecord(6);
  await opened();
  await loader.refresh(scope, 1);
  await loader.more(scope);
  expect(ids()).toEqual(['m5', 'm4', 'm3', 'm2']);
  grow(1);
  await loader.refresh(scope, 2);
  await loader.refresh(scope, 2);
  expect(ids()).toEqual(['m6', 'm5', 'm4', 'm3', 'm2']);
  expect(asked).toEqual([null, '4', null]);
  expect(record()?.pages).toBe(2);
  loader.dispose();
});

it('a refresh reads back through a burst until it meets what the record already holds', async () => {
  const { asked, grow, loader, scope, ids, opened } = liveRecord(6);
  await opened();
  await loader.refresh(scope, 1);
  grow(5);
  await loader.refresh(scope, 2);
  expect(ids()).toEqual(['m10', 'm9', 'm8', 'm7', 'm6', 'm5', 'm4']);
  expect(asked).toEqual([null, null, '9', '7']);
  loader.dispose();
});

it('a refresh that cannot meet what the record holds starts again from the newest entries and says so', async () => {
  const { grow, loader, scope, record, ids, opened } = liveRecord(4);
  await opened();
  await loader.refresh(scope, 1);
  grow(100);
  await loader.refresh(scope, 2);
  expect(ids()).toHaveLength(RESOLVE_MAX_PAGES * 2);
  expect(ids()?.[0]).toBe('m103');
  expect(record()?.restarted).toBe(true);
  expect(record()?.reachedStart).toBe(false);
  expect(record()?.pages).toBe(1);
  loader.dispose();
});

it('a refresh that fails changes nothing, and the next stamp tries again', async () => {
  const { grow, loader, scope, record, ids, opened, state } = liveRecord(6);
  await opened();
  await loader.refresh(scope, 1);
  grow(1);
  state.fail = true;
  await loader.refresh(scope, 2);
  expect(ids()).toEqual(['m5', 'm4']);
  expect(record()?.status).toBe('loaded');
  expect(record()?.error).toBeNull();
  state.fail = false;
  await loader.refresh(scope, 3);
  expect(ids()).toEqual(['m6', 'm5', 'm4']);
  loader.dispose();
});

it("a refresh that went unanswered is read again for the same stamp, so a session's last write is not left out", async () => {
  const { asked, grow, loader, scope, ids, opened, state } = liveRecord(6);
  await opened();
  await loader.refresh(scope, 1);
  grow(1);
  state.fail = true;
  await loader.refresh(scope, 2);
  expect(ids()).toEqual(['m5', 'm4']);
  state.fail = false;
  await loader.refresh(scope, 2);
  expect(ids()).toEqual(['m6', 'm5', 'm4']);
  const reads = asked.length;
  await loader.refresh(scope, 2);
  expect(asked).toHaveLength(reads);
  loader.dispose();
});

it.each(['a 503', 'a zero-byte time stop'])(
  'stops polling an unchanged activity stamp after two retries against %s',
  async (failure) => {
    const { asked, grow, loader, scope, record, ids, opened, state } = liveRecord(6, 2, 'codex');
    await opened();
    await loader.refresh(scope, 1);
    await loader.more(scope);
    const held = record();
    grow(5);
    state.intercept = (before) => {
      if (before !== '9') return;
      return failure === 'a 503'
        ? new Response('{}', { status: 503 })
        : Response.json({
            session: scope.focus,
            state: 'ok',
            entries: [],
            next: before,
            reached_start: false,
            bound: 'time',
            scanned_bytes: 0,
          });
    };

    await loader.refresh(scope, 2);
    const callsAfterActivity = asked.length;
    for (let revision = 0; revision < 25; revision += 1) await loader.refresh(scope, 2);
    expect(asked.slice(callsAfterActivity)).toEqual([null, '9', null, '9']);
    expect(record()).toEqual(held);

    await loader.refresh(scope, 3);
    expect(asked.slice(callsAfterActivity + 4)).toEqual([null, '9']);
    state.intercept = null;
    await loader.refresh(scope, 3);
    expect(ids()).toEqual(['m10', 'm9', 'm8', 'm7', 'm6', 'm5', 'm4', 'm3', 'm2']);
    expect(record()).toMatchObject({ pages: 2, next: '2', restarted: false });
    loader.dispose();
  },
);

it.each(['a 503', 'a zero-byte time stop'])(
  'keeps held pages and retries the same stamp when a bridge returns %s',
  async (failure) => {
    const { asked, grow, loader, scope, record, ids, opened, state } = liveRecord(6, 2, 'codex');
    await opened();
    await loader.refresh(scope, 1);
    await loader.more(scope);
    const held = record();
    grow(5);
    state.intercept = (before) => {
      if (before !== '9') return;
      return failure === 'a 503'
        ? new Response('{}', { status: 503 })
        : Response.json({
            session: scope.focus,
            state: 'ok',
            entries: [],
            next: before,
            reached_start: false,
            bound: 'time',
            scanned_bytes: 0,
          });
    };

    await loader.refresh(scope, 2);
    expect(asked.slice(2)).toEqual([null, '9']);
    expect(record()).toEqual(held);

    state.intercept = null;
    await loader.refresh(scope, 2);
    await loader.refresh(scope, 2);
    expect(asked.slice(4)).toEqual([null, '9', '7']);
    expect(ids()).toEqual(['m10', 'm9', 'm8', 'm7', 'm6', 'm5', 'm4', 'm3', 'm2']);
    expect(record()).toMatchObject({ pages: 2, next: '2', restarted: false });
    loader.dispose();
  },
);

function classifiedRecord(total: number) {
  const focus = { harness: 'codex', sid: 'same' };
  const scope = { projectKey: '/one', focus };
  const store = createBoardStore({ now: () => 0 });
  const classify = (version: string, generated: number) => {
    const session = { ...focus, codex_hold_version: version, codex_held_prompt_fields: [] };
    store.acceptData({ generated, sessions: [session] }, '');
  };
  const reply = (version: string, page: number, ids = [`message-${page}`]) =>
    new Response(
      JSON.stringify({
        session: focus,
        entries: ids.map((fact_id, index) => ({
          fact_id,
          type: 'user_message',
          at: total - page - index,
        })),
        next: page + 1 < total ? String(page + 1) : null,
        reached_start: page + 1 === total,
        state: 'ok',
        hold_version: version,
      }),
    );
  classify('before', 1);
  const record = () => store.getSnapshot().records.get(contextKey(scope.projectKey, focus));
  return { scope, store, classify, reply, record };
}

function emptyRecord() {
  const { scope, store, record } = classifiedRecord(1);
  const asked: (string | null)[] = [];
  // The test server changes the file stamp on append, as the runtime does.
  let size = 800;
  let newest = 700;
  let messages = [50];
  let modified = size;
  let source = 'a'.repeat(64);
  let inode = 2;
  let intercept: ((before: number | null, page: Response) => Response | Promise<Response>) | null =
    null;
  const cursor = (end: number) =>
    btoa(`["${source}",1,${inode},${size},${modified},${end},1,false]${'x'.repeat(32)}`)
      .replaceAll('+', '-')
      .replaceAll('/', '_')
      .replace(/=+$/, '');
  const offset = (before: string) =>
    JSON.parse(atob(before.replaceAll('-', '+').replaceAll('_', '/')).slice(0, -32))[5] as number;
  const loader = createRecordLoader({
    store,
    client: createApiClient({
      fetch: async (url) => {
        const before = new URLSearchParams(url.split('?')[1]).get('before');
        asked.push(before);
        const older = before === null ? null : offset(before);
        const end = older ?? size;
        const start = older === null ? newest : Math.max(0, end - 100);
        const page = Response.json({
          session: scope.focus,
          state: 'ok',
          entries: messages
            .filter((at) => start <= at && at < end)
            .map((at) => ({ fact_id: `message-${at}`, type: 'user_message', at })),
          next: start > 0 ? cursor(start) : null,
          reached_start: start === 0,
          bound: start > 0 ? 'bytes' : null,
          scanned_bytes: end - start,
          hold_version: 'before',
        });
        return intercept?.(older, page) ?? page;
      },
    }),
  });
  const append = (end: number, next: number, added: number[] = []) => {
    size = end;
    modified = end;
    newest = next;
    messages = [...messages, ...added];
  };
  function replaceSource(change: 'path' | 'inode' | 'mtime') {
    if (change === 'path') source = 'b'.repeat(64);
    if (change === 'inode') inode += 1;
    modified = change === 'mtime' ? size + 1 : size;
    newest = 650;
    messages = [450];
  }
  return {
    loader,
    scope,
    record,
    append,
    asked,
    offset,
    replaceSource,
    intercept: (next: typeof intercept) => {
      intercept = next;
    },
  };
}

it('keeps the older continuation through five appends and refreshes across empty pages', async () => {
  const { loader, scope, record, append, asked, offset } = emptyRecord();
  loader.open(scope);
  await loader.more(scope);
  await loader.refresh(scope, 1);

  for (let press = 1; press <= 5; press += 1) {
    await loader.more(scope);
    const continuation = record()?.next;
    expect(record()?.entries).toEqual([]);
    append(800 + press, 700 + press);
    const beforeRefresh = asked.length;
    await loader.refresh(scope, 1 + press);
    expect(
      asked.slice(beforeRefresh).map((before) => (before === null ? null : offset(before))),
    ).toEqual([null, 700 + press]);
    expect(record()?.next).toBe(continuation);
    expect(record()?.reachedStart).toBe(false);
  }
  await loader.more(scope);
  await loader.more(scope);
  expect(asked.filter((before) => before !== null).map(offset)).toContain(100);
  expect(record()?.entries.map((entry) => entry.fact_id)).toEqual(['message-50']);
  expect(record()?.reachedStart).toBe(true);
  loader.dispose();
});

it('finds a message buried behind an empty refresh before reusing the older continuation', async () => {
  const { loader, scope, record, append } = emptyRecord();
  loader.open(scope);
  await loader.more(scope);
  await loader.refresh(scope, 1);
  await loader.more(scope);
  const continuation = record()?.next;

  append(1150, 1050, [810]);
  await loader.refresh(scope, 2);
  expect(record()?.next).toBe(continuation);
  for (let page = 0; page < 6; page += 1) await loader.more(scope);
  expect(record()?.entries.map((entry) => entry.fact_id)).toEqual(['message-810', 'message-50']);
  expect(record()?.reachedStart).toBe(true);
  loader.dispose();
});

it('finds a message between an empty refresh and the first older page already in flight', async () => {
  const { loader, scope, record, append, intercept } = emptyRecord();
  loader.open(scope);
  await loader.more(scope);
  await loader.refresh(scope, 1);
  append(1050, 950, [810]);

  const newest = deferred<void>();
  const older = deferred<void>();
  intercept(async (before, page) => {
    if (before === null) await newest.promise;
    if (before === 700) await older.promise;
    return page;
  });
  const refresh = loader.refresh(scope, 2);
  const more = loader.more(scope);
  newest.resolve();
  await refresh;
  older.resolve();
  await more;
  intercept(null);

  append(1060, 960);
  await loader.refresh(scope, 3);
  for (let page = 0; page < 6; page += 1) await loader.more(scope);
  expect(record()?.entries.map((entry) => entry.fact_id)).toEqual(['message-810', 'message-50']);
  expect(record()?.reachedStart).toBe(true);
  loader.dispose();
});

it.each(['fails', 'is still in flight'] as const)(
  'a refresh reaching start settles an empty record whose Show more %s',
  async (paging) => {
    const { loader, scope, record, append, intercept } = emptyRecord();
    loader.open(scope);
    await loader.more(scope);
    await loader.refresh(scope, 1);

    const older = deferred<Response>();
    intercept((before, page) => (before === 700 ? older.promise : page));
    // Let Refresh dispatch from the newest end before the reader presses Show more.
    if (paging === 'fails') {
      older.resolve(new Response('{}', { status: 503 }));
      await loader.more(scope);
      expect(record()?.status).toBe('error');
    }
    append(800, 0);
    const refresh = loader.refresh(scope, 2);
    const more = paging === 'is still in flight' ? loader.more(scope) : undefined;
    await refresh;
    expect(record()).toMatchObject({
      status: 'loaded',
      error: null,
      reachedStart: true,
      next: null,
    });

    older.resolve(new Response('{}', { status: 503 }));
    await more;
    expect(record()).toMatchObject({
      status: 'loaded',
      error: null,
      reachedStart: true,
      next: null,
    });
    loader.dispose();
  },
);

it('keeps the Show more error when Refresh only rereads the same empty newest page', async () => {
  const { loader, scope, record, intercept } = emptyRecord();
  loader.open(scope);
  await loader.more(scope);
  await loader.refresh(scope, 1);
  const next = record()?.next;
  const newest = deferred<void>();
  intercept(async (before, page) => {
    if (before !== null) return new Response('{}', { status: 503 });
    await newest.promise;
    return page;
  });

  const refresh = loader.refresh(scope, 2);
  await loader.more(scope);
  expect(record()?.error).toMatchObject({ kind: 'http-error', status: 503 });
  newest.resolve();
  await refresh;
  expect(record()).toMatchObject({
    next,
    reachedStart: false,
    status: 'error',
    error: { kind: 'http-error', status: 503 },
  });
  loader.dispose();
});

it('finishes Claude Show more when Refresh only reads a newer empty newest page', async () => {
  // Python-generated pages from a Claude transcript that grew after opening.
  const { opened, refreshed, older } = overlap.claude;
  const newest = deferred<Response>();
  const olderReply = deferred<Response>();
  let reread = false;
  let olderSignal: AbortSignal | null | undefined;
  const { loader, scope, record, titles } = overlapRecord(opened.session, (before, signal) => {
    if (before === null) return reread ? newest.promise : Response.json(opened);
    if (before !== opened.next) throw new Error('Unexpected Claude continuation');
    olderSignal = signal;
    return olderReply.promise;
  });

  loader.open(scope);
  await loader.more(scope);
  await loader.refresh(scope, 1);
  reread = true;
  const refresh = loader.refresh(scope, 2);
  const more = loader.more(scope);
  newest.resolve(Response.json(refreshed));
  await refresh;
  const aborted = olderSignal?.aborted;
  olderReply.resolve(Response.json(older));
  await more;
  expect(titles()).toEqual(['Older title']);
  expect(aborted).toBe(false);
  expect(record()).toMatchObject({ pages: 2, status: 'loaded', reachedStart: true });
  loader.dispose();
});

it('uses the bridged v2 continuation after an overlapping Show more fails on a growing rewrite', async () => {
  // The real Codex page reader returned stale for the old token after this in-place rewrite.
  const { opened, replacement, rejected } = overlap.rewrite;
  const newest = deferred<Response>();
  const older = deferred<Response>();
  const asked: (string | null)[] = [];
  let reread = false;
  let retrying = false;
  const { loader, scope, record, titles } = overlapRecord(opened.session, (before) => {
    asked.push(before);
    if (before === null) return reread ? newest.promise : Response.json(opened);
    if (before === opened.next) return retrying ? Response.json(rejected) : older.promise;
    const index = replacement.findIndex((result) => result.next === before);
    const page = index < 0 ? undefined : replacement[index + 1];
    if (!page) throw new Error('Unexpected Codex continuation');
    return Response.json(page);
  });

  loader.open(scope);
  await loader.more(scope);
  await loader.refresh(scope, 1);
  reread = true;
  const refresh = loader.refresh(scope, 2);
  const more = loader.more(scope);
  newest.resolve(Response.json(replacement[0]));
  await refresh;
  older.resolve(new Response('{}', { status: 503 }));
  await more;
  expect(titles()).toEqual(['Replacement title']);
  expect(record()?.error).toMatchObject({ kind: 'http-error', status: 503 });

  retrying = true;
  const beforeRetry = asked.length;
  await loader.more(scope);
  expect(asked[beforeRetry]).toBe(replacement[4]?.next);
  expect(titles()).toEqual(['Replacement title']);
  expect(record()).toMatchObject({ restarted: false, status: 'loaded', error: null });
  loader.dispose();
});

it.each(['path', 'inode', 'mtime'] as const)(
  'reads past the old offset when the record source changes its %s',
  async (change) => {
    const { loader, scope, record, replaceSource } = emptyRecord();
    loader.open(scope);
    await loader.more(scope);
    await loader.refresh(scope, 1);
    await loader.more(scope);
    replaceSource(change);
    await loader.refresh(scope, 2);
    expect(record()?.entries.map((entry) => entry.fact_id)).toEqual(['message-450']);
    expect(record()?.reachedStart).toBe(true);
    loader.dispose();
  },
);

it('joins an appended Codex record with real v2 cursors and preserves the older continuation', async () => {
  // Responses from record_pages.read on a synthetic transcript, before and after an append.
  const store = createBoardStore({ now: () => 0 });
  const [first, older] = witnessedAppend.opened;
  if (!first || !older?.next) throw new Error('Missing opening pages from the v2 fixture');
  const scope = { projectKey: '/one', focus: first.session };
  const asked: (string | null)[] = [];
  let appended = false;
  const loader = createRecordLoader({
    store,
    client: createApiClient({
      fetch: async (url) => {
        const before = new URLSearchParams(url.split('?')[1]).get('before');
        asked.push(before);
        const pages = appended ? witnessedAppend.appended : witnessedAppend.opened;
        const previous = pages.findIndex((page) => page.next === before);
        const page = before === null ? pages[0] : previous >= 0 ? pages[previous + 1] : undefined;
        return page ? Response.json(page) : new Response('{}', { status: 503 });
      },
    }),
  });
  loader.open(scope);
  await loader.more(scope);
  await loader.refresh(scope, 1);
  await loader.more(scope);

  appended = true;
  await loader.refresh(scope, 2);
  const record = store.getSnapshot().records.get(contextKey(scope.projectKey, scope.focus));
  expect(asked.slice(2)).toEqual([
    null,
    ...witnessedAppend.appended.slice(0, -1).map((page) => page.next),
  ]);
  expect(record?.next).toBe(older.next);
  expect(record?.entries.map((entry) => entry.summary)).toEqual(['Message 14.']);
  loader.dispose();
});

it('a failed hold-only reread leaves three unchanged activity polls quiet', async () => {
  const { scope, store, classify, reply } = classifiedRecord(1);
  const fetch = vi
    .fn<() => Promise<Response>>()
    .mockResolvedValueOnce(reply('before', 0))
    .mockImplementation(async () => new Response('{}', { status: 503 }));
  const loader = createRecordLoader({ client: createApiClient({ fetch }), store });
  loader.open(scope);
  await loader.more(scope);
  await loader.refresh(scope, 1);
  classify('after', 2);
  await loader.reclassify();
  for (let poll = 0; poll < 3; poll += 1) await loader.refresh(scope, 1);
  expect(fetch).toHaveBeenCalledTimes(2);
  loader.dispose();
});

it('retries the final activity stamp after an overlapping hold reread gets a 503', async () => {
  const { scope, store, classify, reply, record } = classifiedRecord(1);
  let release: (response: Response) => void = () => undefined;
  const inFlight = new Promise<Response>((resolve) => {
    release = resolve;
  });
  const fetch = vi
    .fn<() => Promise<Response>>()
    .mockResolvedValueOnce(reply('before', 0))
    .mockReturnValueOnce(inFlight)
    .mockResolvedValueOnce(new Response('{}', { status: 503 }))
    .mockResolvedValueOnce(reply('after', 0, ['last-message', 'message-0']));
  const loader = createRecordLoader({ client: createApiClient({ fetch }), store });
  loader.open(scope);
  await loader.more(scope);
  await loader.refresh(scope, 1);
  const updating = loader.refresh(scope, 2);
  classify('after', 2);
  const rereading = loader.reclassify();
  const lastWrite = loader.refresh(scope, 3);
  release(reply('before', 0));
  await Promise.all([updating, rereading, lastWrite]);
  expect(fetch).toHaveBeenCalledTimes(3);

  await loader.refresh(scope, 3);
  expect(record()?.entries.map((fact) => fact.fact_id)).toContain('last-message');
  await loader.refresh(scope, 3);
  expect(fetch).toHaveBeenCalledTimes(4);
  loader.dispose();
});

it('continues a hold reread at the first unread page on the next Refresh', async () => {
  const { scope, store, classify, reply, record } = classifiedRecord(REFRESH_MAX_PAGES + 1);
  const asked: number[] = [];
  let version = 'before';
  const client = createApiClient({
    fetch: (url) => {
      const page = Number(new URLSearchParams(url.split('?')[1]).get('before') ?? 0);
      asked.push(page);
      return Promise.resolve(reply(version, page));
    },
  });
  const loader = createRecordLoader({ client, store });
  loader.open(scope);
  await loader.resolve(scope, () => false);
  expect(record()?.reachedStart).toBe(true);
  asked.length = 0;
  version = 'after';
  classify(version, 2);

  await loader.reclassify();
  expect(asked).toEqual(Array.from({ length: REFRESH_MAX_PAGES }, (_, index) => index));
  asked.length = 0;
  await loader.reclassify();
  expect(asked).toEqual([REFRESH_MAX_PAGES]);
  expect(record()?.entries.at(-1)?.['boardHoldVersion']).toBe(
    record()?.entries[0]?.['boardHoldVersion'],
  );
  await loader.reclassify();
  expect(asked).toEqual([REFRESH_MAX_PAGES]);
  loader.dispose();
});

it('a refresh answered stale changes nothing and is read again for the same stamp', async () => {
  const { grow, loader, scope, record, ids, opened, state } = liveRecord(6);
  await opened();
  await loader.refresh(scope, 1);
  grow(1);
  state.stale = true;
  await loader.refresh(scope, 2);
  expect(ids()).toEqual(['m5', 'm4']);
  expect(record()?.status).toBe('loaded');
  expect(record()?.restarted).toBe(false);
  state.stale = false;
  await loader.refresh(scope, 2);
  expect(ids()).toEqual(['m6', 'm5', 'm4']);
  loader.dispose();
});

it('a page replayed by StrictMode takes one baseline and reads nothing extra', async () => {
  const { asked, loader, scope, opened } = liveRecord(6);
  const first = await opened();
  await loader.refresh(scope, 1);
  first();
  const second = loader.open(scope);
  await loader.refresh(scope, 1);
  await Promise.resolve();
  expect(asked).toEqual([null]);
  second();
  loader.dispose();
});

it('a refresh asked while the opening page is loading waits for it, then reads the newest page once', async () => {
  const { asked, grow, loader, scope, ids } = liveRecord(6);
  const leave = loader.open(scope);
  await loader.refresh(scope, 1);
  grow(1);
  await loader.refresh(scope, 2);
  expect(asked).toEqual([null, null]);
  expect(ids()).toEqual(['m6', 'm5', 'm4']);
  leave();
  loader.dispose();
});

it('a reader leaving the session aborts a refresh in flight and no record is written back', async () => {
  const { asked, grow, loader, scope, store, opened, state } = liveRecord(6);
  const leave = await opened();
  await loader.refresh(scope, 1);
  grow(1);
  state.hold = () => undefined;
  const refreshing = loader.refresh(scope, 2);
  await vi.waitFor(() => expect(asked).toHaveLength(2));
  leave();
  await Promise.resolve();
  expect(state.signals.at(-1)?.aborted).toBe(true);
  state.hold?.();
  await refreshing;
  expect(store.getSnapshot().records.size).toBe(0);
  loader.dispose();
});

it('refreshes asked while one is running share one more read', async () => {
  const { asked, grow, loader, scope, ids, opened, state } = liveRecord(6);
  await opened();
  await loader.refresh(scope, 1);
  grow(1);
  state.hold = () => undefined;
  const first = loader.refresh(scope, 2);
  await vi.waitFor(() => expect(asked).toHaveLength(2));
  const release = state.hold;
  state.hold = null;
  grow(1);
  const second = loader.refresh(scope, 3);
  const third = loader.refresh(scope, 4);
  release?.();
  await Promise.all([first, second, third]);
  expect(asked).toEqual([null, null, null]);
  expect(ids()).toEqual(['m7', 'm6', 'm5', 'm4']);
  loader.dispose();
});

it('an entry the record held once is held until the reader leaves, however the record grows', async () => {
  const { grow, loader, scope, ids, opened } = liveRecord(6);
  await opened();
  await loader.refresh(scope, 1);
  const seen = new Set(ids());
  for (let stamp = 2; stamp < 16; stamp += 1) {
    // Bursts of zero to six entries against a page of two, with the reader paging back between some of them.
    grow((stamp * 5) % 7);
    if (stamp % 4 === 0) await loader.more(scope);
    await loader.refresh(scope, stamp);
    for (const id of seen) expect(ids()).toContain(id);
    for (const id of ids() ?? []) seen.add(id);
  }
  expect(seen.size).toBeGreaterThan(20);
  loader.dispose();
});

it('a refresh still merges after an older page failed, and leaves the failure for the reader to retry', async () => {
  const { grow, loader, scope, record, ids, opened, state } = liveRecord(6);
  await opened();
  await loader.refresh(scope, 1);
  state.fail = true;
  await loader.more(scope);
  expect(record()?.status).toBe('error');
  state.fail = false;
  grow(1);
  await loader.refresh(scope, 2);
  expect(ids()).toEqual(['m6', 'm5', 'm4']);
  expect(record()?.status).toBe('error');
  expect(record()?.next).toBe('4');
  loader.dispose();
});

it('starting again from the newest entries abandons an older page asked for with the old cursor', async () => {
  const { grow, loader, scope, record, ids, opened, state } = liveRecord(4);
  await opened();
  await loader.refresh(scope, 1);
  grow(100);
  let older: Promise<void> | undefined;
  // The reader presses Show more while the refresh is still walking back through the burst.
  state.holdOlder = '2';
  state.onAsk = (count) => {
    if (count === 3) older = loader.more(scope);
  };
  await loader.refresh(scope, 2);
  state.releaseOlder?.();
  await older;
  expect(record()?.restarted).toBe(true);
  expect(ids()).toHaveLength(RESOLVE_MAX_PAGES * 2);
  expect(ids()).not.toContain('m1');
  loader.dispose();
});
