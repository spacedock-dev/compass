import type { ApiClient } from '../api/client';
import { compatSessKey, contextKey } from '../api/identity';
import type { SemanticFact, SessionIdentity, SessionRecord } from '../api/types';
import {
  EMPTY_RECORD,
  type BoardSnapshot,
  type BoardStore,
  type RecordEntry,
} from '../store/board';

import { holdProof, responseHoldProof } from '../store/codexHolds';

export const RECORD_PAGE_SIZE = 50;
/* The most pages one finished press may read to find what its reading cites: 1,000 entries at fifty a page.
   Past it the reader's own Show more continues, so a reading that cites an id the record never held cannot
   walk a session's whole history. docs/design-reader-state.md#the-inventory owns this exception. */
export const RESOLVE_MAX_PAGES = 20;
/* The most pages a refresh may read. Polls follow older pages only to bridge a burst of new entries. Refresh
   can also revisit loaded messages whose hold classification changed, under the same bound. */
export const REFRESH_MAX_PAGES = RESOLVE_MAX_PAGES;
const ACTIVITY_REFRESH_RETRIES = 2;
export interface RecordScope {
  readonly projectKey: string;
  readonly focus: SessionIdentity;
}

/* An empty page still establishes coverage while a later Show more is loading or has failed. */
const mergeable = (record: RecordEntry | undefined): record is RecordEntry =>
  record !== undefined &&
  (record.status === 'loaded' ||
    ((record.status === 'loading' || record.status === 'error') && record.pages > 0));

const newestFirst = (a: SemanticFact, b: SemanticFact): number =>
  b.at - a.at || (a.fact_id < b.fact_id ? -1 : a.fact_id > b.fact_id ? 1 : 0);

/* An append can change the signed token even at the same byte. Compare boundaries from pages the
   server already accepted. The full token still goes back to the server for every continuation. */
function codexBoundary(cursor: string | null) {
  if (!cursor || !/^[A-Za-z0-9_-]{1,1024}$/.test(cursor)) return null;
  try {
    const body = atob(cursor.replaceAll('-', '+').replaceAll('_', '/')).slice(0, -32);
    const match =
      /^\["([a-f0-9]{64}",\d+,\d+),(\d+),(\d+),(\d+),(?:1,(?:true|false)|2,(?:true|false),\d+,"[a-f0-9]{64}")\]$/.exec(
        body,
      );
    if (!match) return null;
    const [, source, bytes, modified, offset] = match;
    const size = Number(bytes);
    const before = Number(offset);
    return Number.isSafeInteger(size) && Number.isSafeInteger(before) && before <= size
      ? { source, size, modified, before }
      : null;
  } catch {
    return null;
  }
}

function reachesBoundary(
  cursor: string | null,
  held: string | null,
  boundary: ReturnType<typeof codexBoundary>,
): boolean {
  if (typeof cursor !== 'string' || !cursor) return false;
  if (cursor === held) return true;
  if (!boundary) return false;
  const next = codexBoundary(cursor);
  return (
    !!next &&
    next.source === boundary.source &&
    (next.size > boundary.size ||
      (next.size === boundary.size && next.modified === boundary.modified)) &&
    next.before <= boundary.before
  );
}

/* Each page can have a different classification, since the record retains older pages. */
function recordFacts(body: SessionRecord, version: string | undefined): readonly SemanticFact[] {
  return body.session.harness === 'codex'
    ? body.entries.map((fact) =>
        fact.type === 'user_message' ? { ...fact, boardHoldVersion: version } : fact,
      )
    : body.entries;
}

// docs/design-reader-state.md#the-inventory owns this short lifetime. No subscription loads pages: the
// reader's Show more does, and so does `resolve`, once, for the reading their own press just finished.
export function createRecordLoader({
  client,
  store,
}: {
  readonly client: Pick<ApiClient, 'getSessionRecord'>;
  readonly store: BoardStore;
}) {
  interface Opening {
    readonly scope: RecordScope;
    holders: number;
    request: AbortController | null;
    pending: Promise<void> | null;
    /* The one resolution this opening runs, with the test it stops on. A second press while it runs
       replaces the test and shares the run, so two presses never read two sets of pages. */
    resolution: { until: (snapshot: BoardSnapshot) => boolean; run: Promise<void> } | null;
    /* The newest-end refresh: the last activity stamp it has seen (the first one is the baseline the opening
       read already covers), the run in flight, whether another stamp arrived while it ran, and its request. */
    stamp: number | undefined;
    /* An unanswered activity refresh can try again within the stamp's polling allowance. */
    retry: boolean;
    retriesForStamp: number;
    refreshing: Promise<void> | null;
    nextRefresh: { activity: boolean; holds: boolean } | null;
    refreshRequest: AbortController | null;
    holdResume: { proof: string; before: string } | null;
    newestBoundary: string | null;
  }
  const openings = new Map<string, Opening>();
  let disposed = false;

  function boardRow(scope: RecordScope) {
    const sessions = store.getSnapshot().data?.sessions;
    if (!Array.isArray(sessions) || scope.focus.harness !== 'codex') return undefined;
    return sessions.find((row) => row?.harness === 'codex' && row.sid === scope.focus.sid);
  }

  function staleMessages(scope: RecordScope, proof: string | undefined): Set<string> {
    const record = store.getSnapshot().records.get(contextKey(scope.projectKey, scope.focus));
    return new Set(
      proof
        ? record?.entries
            .filter((fact) => fact.type === 'user_message' && fact['boardHoldVersion'] !== proof)
            .map((fact) => fact.fact_id)
        : [],
    );
  }

  function read(scope: RecordScope, opening: Opening): Promise<void> {
    const key = contextKey(scope.projectKey, scope.focus);
    if (disposed || openings.get(key) !== opening) return Promise.resolve();
    if (opening.pending) return opening.pending;
    const previous = store.getSnapshot().records.get(key) ?? EMPTY_RECORD;
    if (previous.reachedStart || previous.status === 'unsupported') return Promise.resolve();
    const owned = new AbortController();
    opening.request = owned;
    store.setRecord(key, { ...previous, status: 'loading', error: null });
    const row = boardRow(scope);
    const current = () => !disposed && !owned.signal.aborted && openings.get(key) === opening;
    opening.pending = (async () => {
      let before = previous.next;
      for (let attempt = 0; attempt < 2; attempt += 1) {
        const result = await client.getSessionRecord({
          project: scope.projectKey,
          session: compatSessKey(scope.focus),
          limit: RECORD_PAGE_SIZE,
          ...(before ? { before } : {}),
          signal: owned.signal,
        });
        if (!current() || result.kind === 'aborted') return;
        const held = store.getSnapshot().records.get(key) ?? EMPTY_RECORD;
        if (result.kind !== 'ok') {
          store.setRecord(key, { ...held, status: 'error', error: result });
          return;
        }
        const body = result.body;
        if (
          !['ok', 'stale', 'unsupported', 'unavailable'].includes(body.state) ||
          !Array.isArray(body.entries) ||
          body.session?.harness !== scope.focus.harness ||
          body.session.sid !== scope.focus.sid
        ) {
          store.setRecord(key, {
            ...held,
            status: 'error',
            error: { kind: 'malformed', status: result.status },
          });
          return;
        }
        if (body.state === 'stale') {
          opening.refreshRequest?.abort();
          opening.holdResume = null;
          opening.newestBoundary = null;
          store.setRecord(key, {
            ...EMPTY_RECORD,
            status: 'stale',
            restarted: true,
            error: attempt === 1 ? { kind: 'stale' } : null,
          });
          if (attempt === 0) {
            before = null;
            continue;
          }
          return;
        }
        if (body.state === 'unsupported' || body.state === 'unavailable') {
          store.setRecord(key, {
            ...held,
            status: body.state === 'unsupported' ? 'unsupported' : 'error',
            error: body.state === 'unavailable' ? { kind: 'unavailable' } : null,
          });
          return;
        }
        const merged = new Map(held.entries.map((fact) => [fact.fact_id, fact]));
        for (const fact of recordFacts(body, responseHoldProof(row, body.hold_version)))
          merged.set(fact.fact_id, fact);
        if (before === null) opening.newestBoundary = body.next;
        store.setRecord(key, {
          entries: [...merged.values()].sort(newestFirst),
          next: body.next,
          reachedStart: body.reached_start,
          bound: body.bound,
          scannedBytes: body.scanned_bytes,
          status: 'loaded',
          error: null,
          pages: held.pages + 1,
          restarted: held.restarted,
        });
        return;
      }
    })().finally(() => {
      if (opening.request === owned) {
        opening.request = null;
        opening.pending = null;
      }
    });
    return opening.pending;
  }

  /* Reads the newest page again and merges it, so what the session wrote after the opening is held here and
     does not depend on the board's context, which only reaches back over the newest 400 KB of the transcript.
     Measured 2026-10-14 on a working session: the list rose from 66 to 74 entries as messages arrived, then
     fell back to 66 as large tool results pushed them out of that tail. All eight lost entries arrived after
     the opening, were in no loaded page and were still in the record, and every number above them shifted.

     The refresh follows older pages until it meets what is held, including pages with no titles.
     An activity read that cannot bridge in `REFRESH_MAX_PAGES` starts the record again and says so.
     A failed activity bridge gets bounded retries at the same stamp. Once joined, confirmed hold pages can be
     kept even when a later request fails. */
  async function refreshOnce(
    opening: Opening,
    reclassify: boolean,
    activity: boolean,
  ): Promise<boolean> {
    const { scope } = opening;
    const key = contextKey(scope.projectKey, scope.focus);
    const current = () => !disposed && openings.get(key) === opening;
    // The opening read, or an older page the reader asked for, settles before the newest end is read again.
    if (opening.pending) await opening.pending;
    if (!current() || !mergeable(store.getSnapshot().records.get(key))) return true;
    const row = boardRow(scope);
    const target = reclassify ? holdProof(row) : undefined;
    const stale = target ? staleMessages(scope, target) : null;
    if (!activity && !stale?.size) return true;
    const owned = new AbortController();
    opening.refreshRequest = owned;
    const fresh = new Map<string, SemanticFact>();
    let last: SessionRecord | null = null;
    const heldBoundary = opening.newestBoundary;
    const boundary = scope.focus.harness === 'codex' ? codexBoundary(heldBoundary) : null;
    // A press can start after refresh dispatches, before the record counts its older page.
    const needsEmptyBridge = (held: RecordEntry) =>
      scope.focus.harness === 'codex' && (held.pages > 1 || opening.pending !== null);
    let newestBoundary = heldBoundary;
    const resume =
      target && opening.holdResume?.proof === target ? opening.holdResume.before : null;
    let afterActivity = activity ? resume : null;
    let before = activity ? null : resume;
    let met = before !== null;
    let nextHold: string | null = resume;
    let failed = false;
    for (let page = 0; page < REFRESH_MAX_PAGES; page += 1) {
      const result = await client.getSessionRecord({
        project: scope.projectKey,
        session: compatSessKey(scope.focus),
        limit: RECORD_PAGE_SIZE,
        ...(before ? { before } : {}),
        signal: owned.signal,
      });
      if (!current() || owned.signal.aborted || result.kind === 'aborted') return true;
      if (result.kind !== 'ok') {
        failed = true;
        break;
      }
      const body = result.body;
      if (body.state === 'stale' && target && met && before !== null) {
        opening.holdResume = null;
        nextHold = null;
      }
      if (
        body.state !== 'ok' ||
        !Array.isArray(body.entries) ||
        body.session?.harness !== scope.focus.harness ||
        body.session.sid !== scope.focus.sid ||
        // A bounded continuation can answer ok without covering any new bytes.
        (before !== null && before === body.next)
      ) {
        failed = true;
        break;
      }
      const proof = responseHoldProof(row, body.hold_version);
      for (const fact of recordFacts(body, proof)) {
        fresh.set(fact.fact_id, fact);
        if (proof) stale?.delete(fact.fact_id);
      }
      last = body;
      if (!before) newestBoundary = body.next;
      const held = store.getSnapshot().records.get(key);
      if (!mergeable(held)) return true;
      if (!met) {
        const heldIds = new Set(held.entries.map((fact) => fact.fact_id));
        met =
          body.reached_start ||
          (heldIds.size
            ? body.entries.some((fact) => heldIds.has(fact.fact_id))
            : !needsEmptyBridge(held) || reachesBoundary(body.next, heldBoundary, boundary));
      }
      if (met) {
        if (proof && stale) nextHold = stale.size ? (afterActivity ?? body.next) : null;
        // A new activity stamp still reads from the newest end. Once it joins the record, skip
        // the pages the previous press already checked under this proof.
        if (!proof || !target || !nextHold || before === nextHold) break;
        before = nextHold;
        afterActivity = null;
      } else {
        if (!body.next) break;
        before = body.next;
      }
    }
    const held = store.getSnapshot().records.get(key);
    if (!current() || owned.signal.aborted || !mergeable(held)) return true;
    if (!last || (!met && (failed || !activity))) return !failed;
    if (activity) opening.newestBoundary = newestBoundary;
    if (!met) {
      // An older page in flight was asked for with a cursor that no longer joins this record.
      opening.request?.abort();
      opening.holdResume = null;
      store.setRecord(key, {
        ...EMPTY_RECORD,
        entries: [...fresh.values()].sort(newestFirst),
        next: last.next,
        reachedStart: last.reached_start,
        bound: last.bound,
        scannedBytes: last.scanned_bytes,
        status: 'loaded',
        pages: 1,
        restarted: true,
      });
      return true;
    }
    const merged = new Map(held.entries.map((fact) => [fact.fact_id, fact]));
    for (const [id, fact] of fresh) merged.set(id, fact);
    if (target) opening.holdResume = nextHold ? { proof: target, before: nextHold } : null;
    // A bridged first page can supply the retry cursor while Show more still owns its pending read.
    const replaceContinuation =
      held.entries.length === 0 &&
      (held.pages <= 1 || scope.focus.harness !== 'codex' || last.reached_start);
    const settlesPaging = replaceContinuation && last.reached_start;
    if (settlesPaging) opening.request?.abort();
    store.setRecord(key, {
      ...held,
      entries: [...merged.values()].sort(newestFirst),
      ...(replaceContinuation
        ? {
            next: last.next,
            reachedStart: last.reached_start,
            bound: last.bound,
            scannedBytes: last.scanned_bytes,
          }
        : {}),
      ...(settlesPaging ? { status: 'loaded', error: null } : {}),
    });
    return true;
  }

  function refresh(scope: RecordScope, stamp: number, opening: Opening): Promise<void> {
    const key = contextKey(scope.projectKey, scope.focus);
    if (disposed || openings.get(key) !== opening) return Promise.resolve();
    if (opening.stamp === undefined) {
      opening.stamp = stamp;
      return Promise.resolve();
    }
    if (opening.stamp === stamp) {
      if (
        opening.refreshing ||
        !opening.retry ||
        opening.retriesForStamp >= ACTIVITY_REFRESH_RETRIES
      )
        return opening.refreshing ?? Promise.resolve();
      opening.retriesForStamp += 1;
    } else {
      opening.retriesForStamp = 0;
    }
    opening.stamp = stamp;
    return runRefresh(opening);
  }

  function runRefresh(opening: Opening, reclassify = false): Promise<void> {
    const key = contextKey(opening.scope.projectKey, opening.scope.focus);
    opening.nextRefresh ??= { activity: false, holds: false };
    if (reclassify) opening.nextRefresh.holds = true;
    else opening.nextRefresh.activity = true;
    if (opening.refreshing) return opening.refreshing;
    // The clearing is inside the run, so a call that lands as the loop ends starts a new one.
    opening.refreshing = (async () => {
      try {
        while (opening.nextRefresh && !disposed && openings.get(key) === opening) {
          const { activity, holds } = opening.nextRefresh;
          opening.nextRefresh = null;
          const readActivity = activity || opening.retry;
          const answered = await refreshOnce(opening, holds, readActivity);
          if (readActivity) opening.retry = !answered;
        }
      } finally {
        opening.refreshing = null;
        opening.refreshRequest = null;
      }
    })();
    return opening.refreshing;
  }

  /* Reads older pages until `until` holds, the record reaches its start, a page makes no progress, or the page
     cap is spent. Only this opening's own pages are read, so a reader who leaves the session ends it at the
     next page: `close` removes the opening and aborts the request in flight. */
  function resolve(
    scope: RecordScope,
    until: (snapshot: BoardSnapshot) => boolean,
    opening: Opening,
  ): Promise<void> {
    if (opening.resolution) {
      opening.resolution.until = until;
      return opening.resolution.run;
    }
    const key = contextKey(scope.projectKey, scope.focus);
    const held = { until, run: Promise.resolve() };
    held.run = (async () => {
      for (let step = 0; step < RESOLVE_MAX_PAGES; step += 1) {
        // The newest page may still be in flight; it is the first page, not one this loop asks for.
        if (opening.pending) await opening.pending;
        if (disposed || openings.get(key) !== opening) return;
        const snapshot = store.getSnapshot();
        const record = snapshot.records.get(key) ?? EMPTY_RECORD;
        if (record.status !== 'loaded' || record.reachedStart || held.until(snapshot)) return;
        await read(scope, opening);
        // A page that moved nothing (an error, a leave, a record that reset) ends the loop.
        if ((store.getSnapshot().records.get(key) ?? EMPTY_RECORD).pages === record.pages) return;
      }
    })().finally(() => {
      if (opening.resolution === held) opening.resolution = null;
    });
    opening.resolution = held;
    return held.run;
  }

  function close(key: string, opening: Opening): void {
    if (openings.get(key) !== opening) return;
    openings.delete(key);
    opening.request?.abort();
    opening.refreshRequest?.abort();
    store.dropRecord(key);
  }

  return {
    open(scope: RecordScope): () => void {
      if (disposed) return () => undefined;
      const key = contextKey(scope.projectKey, scope.focus);
      let opening = openings.get(key);
      if (!opening) {
        opening = {
          scope,
          holders: 0,
          request: null,
          pending: null,
          resolution: null,
          stamp: undefined,
          retry: false,
          retriesForStamp: 0,
          refreshing: null,
          nextRefresh: null,
          refreshRequest: null,
          holdResume: null,
          newestBoundary: null,
        };
        openings.set(key, opening);
        store.setRecord(key, EMPTY_RECORD);
        void read(scope, opening);
      }
      opening.holders += 1;
      const held = opening;
      let released = false;
      return () => {
        if (released) return;
        released = true;
        held.holders -= 1;
        // StrictMode's effect replay is the same opening; a real leave closes at this microtask.
        queueMicrotask(() => {
          if (held.holders === 0) close(key, held);
        });
      };
    },
    resolve(scope: RecordScope, until: (snapshot: BoardSnapshot) => boolean): Promise<void> {
      const opening = openings.get(contextKey(scope.projectKey, scope.focus));
      return opening ? resolve(scope, until, opening) : Promise.resolve();
    },
    /* `stamp` is the session's activity as the board last published it. The first stamp after an opening is its
       baseline. A new stamp reads the newest page again and renews the allowance for unanswered reads. */
    refresh(scope: RecordScope, stamp: number): Promise<void> {
      const opening = openings.get(contextKey(scope.projectKey, scope.focus));
      return opening ? refresh(scope, stamp, opening) : Promise.resolve();
    },
    async reclassify(): Promise<void> {
      await Promise.all(
        [...openings.values()]
          .filter(({ scope }) => staleMessages(scope, holdProof(boardRow(scope))).size > 0)
          .map((opening) => runRefresh(opening, true)),
      );
    },
    more(scope: RecordScope): Promise<void> {
      const opening = openings.get(contextKey(scope.projectKey, scope.focus));
      return opening ? read(scope, opening) : Promise.resolve();
    },
    dispose(): void {
      disposed = true;
      for (const [key, opening] of openings) close(key, opening);
    },
  };
}
