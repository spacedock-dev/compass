import { act, screen, within } from '@testing-library/react';
import { userEvent } from 'storybook/test';
import { describe, expect, it } from 'vitest';
import { driftBoard, fact, json, mountDrift, press, openActivity, textOf } from './testing';

const path = '/api/session-record';
const session = { annotation_window_start: 1, annotation_goal_saved_at: 1 };
const entries = (from: number, count: number) =>
  Array.from({ length: count }, (_, i) => fact(`p${String(from - i)}`, from - i));
const pageBody = (extra: Record<string, unknown> = {}) => ({
  session: { harness: 'claude', sid: 's1' },
  entries: entries(100, 50),
  next: 'older',
  reached_start: false,
  bound: null,
  scanned_bytes: 65536,
  kinds: ['user_message', 'agent_message'],
  state: 'ok',
  ...extra,
});
const rows = () => [...document.querySelectorAll<HTMLElement>('[data-next-entry-id]')];
const more = () => screen.getByRole('button', { name: 'Show 50 older entries' });

describe('a reader paging a session record', () => {
  it('a reader with a week-long session sees the newest fifty entries first and opens older ones one page at a time', async () => {
    const page = mountDrift({
      session,
      routes: {
        [path]: (r) =>
          json(
            pageBody(r.url.includes('before=') ? { entries: entries(50, 50), next: 'oldest' } : {}),
          ),
      },
    });
    await page.settle();
    await openActivity();
    expect(page.gets(path)).toBe(1);
    expect(rows().map((row) => row.dataset['nextEntryId'])).toEqual(
      Array.from({ length: 50 }, (_, index) => `p${100 - index}`),
    );
    expect(rows()[0]?.dataset['nextEntryId']).toBe('p100');
    expect(rows().at(-1)?.dataset['nextEntryId']).toBe('p51');
    expect(screen.queryByText('Numbers count from the oldest entry loaded.')).toBeNull();
    await page.poll(page.state.data);
    await act(async () => {
      await page.shell.runtime.refresh({ manual: true });
    });
    expect(page.gets(path)).toBe(1);
    await press(more());
    expect(page.state.requests.filter((r) => r.path === path).map((r) => r.url)).toEqual([
      '/api/session-record?project=%2Frepo%2Falpha&session=claude%3As1&limit=50',
      '/api/session-record?project=%2Frepo%2Falpha&session=claude%3As1&limit=50&before=older',
    ]);
    expect(rows().map((row) => row.dataset['nextEntryId'])).toEqual(
      Array.from({ length: 100 }, (_, index) => `p${100 - index}`),
    );
    expect(rows()[0]?.dataset['nextEntry']).toBe('100');
    expect(screen.getByText('Numbers count from the oldest entry loaded.')).toBeVisible();
  });

  it('a reader sees one copy of an entry shared by pages and the record wins over context', async () => {
    const page = mountDrift({
      session,
      facts: [fact('p51', 51, { summary: 'Context copy' })],
      routes: {
        [path]: (r) =>
          json(
            pageBody(
              r.url.includes('before=')
                ? {
                    entries: [fact('p51', 51), ...entries(50, 49)],
                    next: 'again',
                  }
                : {},
            ),
          ),
      },
    });
    await page.settle();
    await openActivity();
    await press(more());
    expect(rows()).toHaveLength(99);
    expect([...page.shell.runtime.store.getSnapshot().records.values()][0]?.entries).toHaveLength(
      99,
    );
    expect(rows().filter((r) => r.dataset['nextEntryId'] === 'p51')).toHaveLength(1);
    expect(document.body.textContent).not.toContain('Context copy');
  });

  it('a reader keeps the busy button and can retry a failed older read with the same cursor', async () => {
    const page = mountDrift({
      session,
      routes: { [path]: (r) => (r.url.includes('before=') ? 'hold' : json(pageBody())) },
    });
    await page.settle();
    await openActivity();
    const button = more();
    button.focus();
    await press(button);
    expect(button.getAttribute('aria-busy')).toBe('true');
    expect(button.getAttribute('aria-disabled')).toBe('true');
    expect(button.textContent).toContain('Reading older entries');
    await press(button);
    expect(page.gets(path)).toBe(2);
    await page.release(path, new Response('down', { status: 503 }));
    expect(screen.getByText('Could not read older entries')).toBeVisible();
    expect(more()).toBe(button);
    page.state.routes[path] = () => json(pageBody({ entries: entries(50, 50) }));
    await press(button);
    expect(rows()).toHaveLength(100);
    expect(document.activeElement).toBe(button);
    expect(screen.queryByText('Could not read older entries')).toBeNull();
    expect(page.state.requests.at(-1)?.url).toContain('before=older');
  });

  it('a reader can continue a byte bound with no entries instead of mistaking it for the start', async () => {
    const page = mountDrift({
      session,
      routes: {
        [path]: () => json(pageBody({ entries: [], bound: 'bytes', scanned_bytes: 16777216 })),
      },
    });
    await page.settle();
    await openActivity();
    expect(
      screen.getByText(
        'The read stopped after reading 16 MB without reaching 50 more entries; Show more continues from there.',
      ),
    ).toBeVisible();
    await press(more());
    expect(page.gets(path)).toBe(2);
  });

  it('a reader is told when the clock allowance stopped the read', async () => {
    const page = mountDrift({
      session,
      routes: { [path]: () => json(pageBody({ bound: 'time', scanned_bytes: 1048576 })) },
    });
    await page.settle();
    await openActivity();
    expect(
      screen.getByText(
        'The read stopped after reading 1 MB without reaching 50 more entries; Show more continues from there.',
      ),
    ).toBeVisible();
  });

  it('a reader reaching the start moves focus to the first new row without scrolling', async () => {
    const page = mountDrift({
      session,
      routes: {
        [path]: (r) =>
          json(
            pageBody(
              r.url.includes('before=')
                ? {
                    entries: entries(50, 50),
                    next: null,
                    reached_start: true,
                  }
                : {},
            ),
          ),
      },
    });
    await page.settle();
    await openActivity();
    const button = more();
    button.focus();
    await press(button);
    expect(screen.queryByRole('button', { name: 'Show 50 older entries' })).toBeNull();
    expect(screen.getByText('That is the start of the record.')).toBeVisible();
    expect(document.activeElement).toBe(rows().find((r) => r.dataset['nextEntryId'] === 'p50'));
  });

  it('a reader typing elsewhere while a page arrives keeps their new focus', async () => {
    const page = mountDrift({
      session,
      routes: { [path]: (r) => (r.url.includes('before=') ? 'hold' : json(pageBody())) },
    });
    await page.settle();
    await openActivity();
    more().focus();
    await press(more());
    await press(screen.getByRole('button', { name: 'Edit goal' }));
    const goal = document.querySelector<HTMLTextAreaElement>(
      'textarea[data-next-cockpit-held-kind="goal"]',
    );
    goal?.focus();
    await page.release(
      path,
      json(pageBody({ entries: entries(50, 50), next: null, reached_start: true })),
    );
    expect(document.activeElement).toBe(goal);
  });

  it('a reader can page in earlier rows and focus the first new entry', async () => {
    const page = mountDrift({
      session: { ...session, annotation_window_start: 40, annotation_goal_saved_at: 40 },
      routes: {
        [path]: (r) =>
          json(pageBody(r.url.includes('before=') ? { entries: entries(30, 30) } : {})),
      },
    });
    await page.settle();
    await openActivity();
    more().focus();
    await press(more());
    expect(rows()).toHaveLength(80);
    expect(document.activeElement).toBe(document.querySelector('[data-next-entry-id="p30"]'));
    expect(document.activeElement?.hasAttribute('data-before-window')).toBe(true);
    expect(
      screen.getByText("Everything since your intent's window opened is listed."),
    ).toBeTruthy();
  });

  it('a reader whose harness is unsupported sees its limit without a paging button', async () => {
    const page = mountDrift({
      session,
      routes: { [path]: () => json(pageBody({ state: 'unsupported', entries: [], next: null })) },
    });
    await page.settle();
    await openActivity();
    expect(screen.getByText('Older entries are not read for this harness.')).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Show 50 older entries' })).toBeNull();
  });

  it('a reader with an unavailable record sees a failure and retries the newest page', async () => {
    const page = mountDrift({
      session,
      routes: { [path]: () => json(pageBody({ state: 'unavailable', entries: [], next: null })) },
    });
    await page.settle();
    await openActivity();
    expect(screen.getByText('Could not read older entries')).toBeVisible();
    page.state.routes[path] = () => json(pageBody());
    await press(more());
    expect(page.gets(path)).toBe(2);
    expect(page.state.requests.at(-1)?.url).not.toContain('before=');
  });

  it('a reader with a stale cursor loses the old pages and sees one automatic newest-page restart', async () => {
    let newest = 0;
    const page = mountDrift({
      session,
      routes: {
        [path]: (r) => {
          if (r.url.includes('before='))
            return json(pageBody({ state: 'stale', entries: [], next: null }));
          newest += 1;
          return json(pageBody({ entries: [fact(newest === 1 ? 'old' : 'fresh', 900)] }));
        },
      },
    });
    await page.settle();
    await openActivity();
    await press(more());
    expect(page.gets(path)).toBe(3);
    expect(rows().map((r) => r.dataset['nextEntryId'])).toEqual(['fresh']);
    expect(
      screen.getByText('The record changed. Started again from the newest entries.'),
    ).toBeVisible();
    await page.poll(page.state.data);
    expect(page.gets(path)).toBe(3);
  });

  it('a reader whose record changes twice gets a stated stop rather than an automatic retry loop', async () => {
    const page = mountDrift({
      session,
      routes: { [path]: () => json(pageBody({ state: 'stale', entries: [], next: null })) },
    });
    await page.settle();
    await openActivity();
    expect(page.gets(path)).toBe(2);
    expect(
      screen.getByText('The record changed again. Show more retries from the newest entries.'),
    ).toBeVisible();
  });

  it('a reader waiting for a stale restart keeps a busy control and reaches the fresh row when that restart finishes', async () => {
    let newest = 0;
    const page = mountDrift({
      session,
      routes: {
        [path]: (r) => {
          if (r.url.includes('before='))
            return json(pageBody({ state: 'stale', entries: [], next: null }));
          newest += 1;
          return newest === 1 ? json(pageBody()) : 'hold';
        },
      },
    });
    await page.settle();
    await openActivity();
    more().focus();
    await press(more());
    expect(
      screen.getByRole('button', { name: 'Reading older entries' }).getAttribute('aria-busy'),
    ).toBe('true');
    await page.release(
      path,
      json(pageBody({ entries: [fact('fresh', 900)], next: null, reached_start: true })),
    );
    expect(document.activeElement).toBe(document.querySelector('[data-next-entry-id="fresh"]'));
    expect(page.gets(path)).toBe(3);
  });

  it('a reader already past the intent window sees the earlier entries the record holds', async () => {
    const page = mountDrift({
      session: { ...session, annotation_window_start: 75, annotation_goal_saved_at: 75 },
      routes: { [path]: () => json(pageBody()) },
    });
    await page.settle();
    await openActivity();
    expect(rows()).toHaveLength(50);
    expect(document.querySelectorAll('[data-before-window]')).toHaveLength(24);
    expect(
      screen.getByText("Everything since your intent's window opened is listed."),
    ).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Show 50 older entries' })).toBeNull();
    await page.poll(page.state.data);
    expect(page.gets(path)).toBe(1);
  });

  it('a reader keeps loaded pages through a board refresh and drops them on leaving the session page', async () => {
    const page = mountDrift({
      session,
      routes: {
        [path]: (r) =>
          json(pageBody(r.url.includes('before=') ? { entries: entries(50, 50) } : {})),
      },
    });
    await page.settle();
    await openActivity();
    await press(more());
    await page.poll(page.state.data);
    expect(rows()).toHaveLength(100);
    expect(page.gets(path)).toBe(2);
    await page.go('#n=intent');
    expect(page.shell.runtime.store.getSnapshot().records.size).toBe(0);
    await page.go('#n=session:alpha%2Fapp:claude:s1');
    expect(page.gets(path)).toBe(3);
    expect(rows()).toHaveLength(50);
  });

  it('a reader leaving during a read aborts it and a late reply cannot restore discarded pages', async () => {
    const page = mountDrift({ session, routes: { [path]: () => 'hold' } });
    await page.settle();
    await openActivity();
    await page.go('#n=intent');
    await page.release(path, json(pageBody()));
    expect(page.shell.runtime.store.getSnapshot().records.size).toBe(0);
    await page.go('#n=session:alpha%2Fapp:claude:s1');
    expect(page.gets(path)).toBe(2);
    expect(rows()).toHaveLength(0);
  });
});

/* A page left open while its session keeps writing. The board's context reaches back over the newest 400 KB
   of the transcript only, so what it carries for a busy session is a moving tail, and an entry that arrives
   after the page opened and then leaves that tail is in no loaded page. Measured on a working session: the list
   rose from 66 to 74 entries and fell back to 66, eight entries lost, every number above them shifted. */
describe('a reader leaving a session page open while it writes', () => {
  const message = (n: number) =>
    fact(`m${String(n)}`, 1000 + n, {
      type: 'agent_message',
      by: 'agent',
      summary: `Message ${String(n)}`,
    });
  const world = (count: number) => ({
    record: Array.from({ length: count }, (_, n) => message(n)),
    tail: 3,
  });
  const mountLive = (live: ReturnType<typeof world>) =>
    mountDrift({
      session: { ...session, last_activity: 1000 },
      routes: {
        [path]: () =>
          json(
            pageBody({
              entries: [...live.record].reverse(),
              next: null,
              reached_start: true,
            }),
          ),
        '/api/project-context': () =>
          json({
            semantic: { facts: live.record.slice(-live.tail) },
            sources: { work: { tool_reports: [] } },
          }),
      },
    });
  const board = (page: ReturnType<typeof mountLive>, stamp: number) => {
    const data = page.state.data as { sessions: Record<string, unknown>[] };
    return {
      ...data,
      generated: 1100 + stamp,
      sessions: [{ ...data.sessions[0], last_activity: 1000 + stamp }],
    };
  };
  const numbers = () =>
    Object.fromEntries(rows().map((row) => [row.dataset['nextEntryId'], row.dataset['nextEntry']]));

  it('keeps every entry it showed when the board tail moves past them, and no number moves', async () => {
    const live = world(10);
    const page = mountLive(live);
    await page.settle();
    await openActivity();
    expect(rows()).toHaveLength(10);
    live.tail = 5;
    for (let n = 10; n < 15; n += 1) live.record.push(message(n));
    await page.poll(board(page, 1));
    await page.settle();
    await openActivity();
    expect(rows()).toHaveLength(15);
    const before = numbers();
    live.tail = 1;
    await page.poll(board(page, 2));
    await page.settle();
    await openActivity();
    expect(rows()).toHaveLength(15);
    expect(numbers()).toEqual(before);
    expect(before['m12']).toBe('13');
  });

  it('bridges a burst of more than a page on Refresh and leaves Show more where it was', async () => {
    // A record of 60 messages, then 120 more arrive before Refresh. Pages are cut from the newest end, and a
    // cursor names how many entries lie before its page, so an append never moves an older page.
    const all = Array.from({ length: 60 }, (_, n) => message(n));
    const served = (r: { url: string }) => {
      const before = new URL(r.url, 'http://x').searchParams.get('before');
      const end = before === null ? all.length : Number(before);
      const start = Math.max(0, end - 50);
      return json(
        pageBody({
          entries: all.slice(start, end).reverse(),
          next: start === 0 ? null : String(start),
          reached_start: start === 0,
        }),
      );
    };
    const page = mountDrift({
      session: { ...session, last_activity: 1000 },
      routes: {
        [path]: served,
        '/api/project-context': () =>
          json({ semantic: { facts: [] }, sources: { work: { tool_reports: [] } } }),
      },
    });
    await page.settle();
    await openActivity();
    expect(rows()).toHaveLength(50);
    for (let n = 60; n < 180; n += 1) all.push(message(n));
    const data = page.state.data as { sessions: Record<string, unknown>[] };
    page.state.data = {
      ...data,
      generated: 1101,
      sessions: [{ ...data.sessions[0], last_activity: 1001 }],
    };
    let refreshed = Promise.resolve();
    await act(async () => {
      refreshed = page.shell.runtime.refresh({ manual: true });
    });
    await page.advance(500);
    await refreshed;
    await page.settle();
    await openActivity();
    expect(rows()).toHaveLength(170);
    expect(rows()[0]?.dataset['nextEntryId']).toBe('m179');
    expect(rows().at(-1)?.dataset['nextEntryId']).toBe('m10');
    await press(more());
    expect(rows().map((row) => row.dataset['nextEntryId'])).toEqual(
      Array.from({ length: 180 }, (_, index) => `m${179 - index}`),
    );
    expect(page.state.requests.filter((r) => r.path === path).at(-1)?.url).toContain('before=10');
  });

  it('reads the newest page when the session wrote and not when it did not', async () => {
    const live = world(10);
    const page = mountLive(live);
    await page.settle();
    await openActivity();
    expect(page.gets(path)).toBe(1);
    await page.poll(board(page, 0));
    await page.settle();
    await openActivity();
    expect(page.gets(path)).toBe(1);
    live.record.push(message(10));
    await page.poll(board(page, 1));
    await page.settle();
    await openActivity();
    expect(page.gets(path)).toBe(2);
    await page.poll(board(page, 1));
    await page.settle();
    await openActivity();
    expect(page.gets(path)).toBe(2);
    expect(rows()[0]?.dataset['nextEntryId']).toBe('m10');
  });
});

async function expectStaleHoldProofsToWithdraw(
  change:
    | 'downgraded board'
    | 'new classified version'
    | 'first classification'
    | 'unchanged version'
    | 'returning version',
) {
  const identity = { harness: 'codex', sid: 's1' };
  const words = 'Keep every queued job until delivery.';
  const departure = 'The queue discards jobs before delivery.';
  const older = fact('witness', 150, { source_session: identity, summary: words });
  const session = {
    ...identity,
    own_activity: 850,
    last_activity: 850,
    annotation_at: 100,
    annotation_goal_saved_at: 100,
    annotation_settled_through: 150,
    annotation_window_start: 100,
    codex_held_prompt_fields: [],
    codex_hold_version: change === 'first classification' ? undefined : 'before',
    annotation_assessment: {
      revision_read: 3,
      revision_read_at: 100,
      window_start: 100,
      read_at: 850,
      stamp: 'model · today',
      cutoff: 'Evidence read up to its end.',
      scope: 'last-turn',
      scope_text: 'Read to its last turn.',
      evidence_through: 840,
      criteria: {
        goal: {
          result: 'departure',
          cites: [older.fact_id],
          detail: departure,
          clause: 'Ship the queue',
        },
      },
    },
  };
  const page = mountDrift({
    hash: '#n=session:alpha%2Fapp:codex:s1',
    session,
    store: { lines: [] },
    routes: {
      [path]: (request) =>
        json(
          pageBody({
            session: identity,
            hold_version: session.codex_hold_version,
            ...(request.url.includes('before=')
              ? { entries: [older], next: null, reached_start: true }
              : { entries: [] }),
          }),
        ),
      '/api/project-context': (request) =>
        json({
          semantic: { facts: [] },
          ...(request.url.includes('prompts=1')
            ? {
                prompt_hold_version: session.codex_hold_version,
                prompt_choices: [{ fact_id: older.fact_id, at: older.at, text: words }],
              }
            : {}),
        }),
    },
  });
  await page.settle();
  await openActivity();
  await press(more());
  const activityPanel = screen.getByRole('heading', { name: /^Activity log/ }).closest('section');
  if (!activityPanel) throw new Error('Missing Activity log');
  const activity = within(activityPanel);
  expect(activity.getByText(words)).toBeTruthy();
  const verdict = () => textOf('[data-next-drift-body]');
  expect(verdict()).toContain('Compass found 1 departure, at your message at');
  expect(verdict()).not.toContain("Can't tell");
  const menu = screen.getByRole('button', { name: 'Use your prompt' });
  await userEvent.setup().click(menu);
  const option = await screen.findByRole('option', { name: new RegExp(words) });
  expect(option).toBeTruthy();
  option.focus();

  await page.poll({
    ...driftBoard({
      session: {
        ...session,
        codex_hold_version:
          change === 'downgraded board'
            ? undefined
            : change === 'unchanged version'
              ? 'before'
              : 'after',
        codex_held_prompt_fields:
          change === 'downgraded board'
            ? undefined
            : change === 'unchanged version'
              ? []
              : ['title'],
      },
      store: { lines: [] },
    }),
    generated: 1802,
  });
  await page.settle();
  if (change === 'unchanged version') {
    expect(verdict()).toContain('Compass found 1 departure, at your message at');
    expect(screen.getByRole('option', { name: new RegExp(words) })).toBe(option);
    expect(document.activeElement).toBe(option);
    return;
  }
  expect(verdict()).toContain("Can't tell");
  expect(verdict()).not.toContain('Compass found 1 departure, at your message at');
  expect(activity.getByText(words)).toBeTruthy();
  expect(menu.getAttribute('aria-expanded')).toBe('true');
  expect(screen.queryByRole('option', { name: new RegExp(words) })).toBeNull();
  expect(screen.getByRole('listbox').contains(document.activeElement)).toBe(true);
  expect(
    screen.getByRole('option', {
      name: 'Compass could not read your prompts from this session.',
    }),
  ).toBeTruthy();
  const restored = {
    ...session,
    codex_hold_version:
      change === 'downgraded board' || change === 'returning version' ? 'before' : 'fresh',
  };
  await page.poll({
    ...driftBoard({ session: restored, store: { lines: [] } }),
    generated: 1803,
  });
  await page.settle();
  expect(verdict()).toContain("Can't tell");
  expect(screen.queryByRole('option', { name: new RegExp(words) })).toBeNull();

  page.state.routes['/api/project-context'] = (request) =>
    json({
      semantic: { facts: request.url.includes('session=') ? [older] : [] },
      codex_hold_versions: { s1: restored.codex_hold_version },
      ...(request.url.includes('prompts=1')
        ? {
            prompt_hold_version: restored.codex_hold_version,
            prompt_choices: [{ fact_id: older.fact_id, at: older.at, text: words }],
          }
        : {}),
    });
  await page.poll({
    ...driftBoard({ session: restored, store: { lines: [] } }),
    generated: 1804,
  });
  await page.settle();
  expect(verdict()).toContain('Compass found 1 departure, at your message at');
  const user = userEvent.setup();
  await user.keyboard('{Escape}');
  await user.click(menu);
  expect(await screen.findByRole('option', { name: new RegExp(words) })).toBeTruthy();
}

it('keeps the record and menu open while a downgraded board cannot classify Codex holds', () =>
  expectStaleHoldProofsToWithdraw('downgraded board'));

it('withdraws cached options and departures on the first classified hold version change', () =>
  expectStaleHoldProofsToWithdraw('new classified version'));

it('withdraws legacy cached options and departures when the first classification arrives', () =>
  expectStaleHoldProofsToWithdraw('first classification'));

it('keeps open options, focus and departures across an unchanged hold classification', () =>
  expectStaleHoldProofsToWithdraw('unchanged version'));

it('waits for another read when a previous hold version returns after a classified change', () =>
  expectStaleHoldProofsToWithdraw('returning version'));

const codex = { harness: 'codex', sid: 's1' };
const witness = fact('witness', 150, {
  source_session: codex,
  summary: 'Keep every queued job until delivery.',
});
const quietCodex = {
  ...codex,
  own_activity: 850,
  last_activity: 850,
  annotation_at: 100,
  annotation_goal_saved_at: 100,
  annotation_settled_through: 150,
  annotation_window_start: 100,
  codex_held_prompt_fields: [],
  codex_hold_version: 'before',
  annotation_assessment: {
    revision_read: 3,
    revision_read_at: 100,
    window_start: 100,
    read_at: 850,
    stamp: 'model · today',
    cutoff: 'Evidence read up to its end.',
    scope: 'last-turn',
    scope_text: 'Read to its last turn.',
    evidence_through: 840,
    criteria: {
      goal: {
        result: 'departure',
        cites: [witness.fact_id],
        detail: 'The queue discards jobs.',
        clause: 'Ship the queue',
      },
    },
  },
};
const verdict = () => textOf('[data-next-drift-body]');

it('shows the final message after a failed Refresh overlaps an activity read', async () => {
  const words = 'The final queue check passed.';
  const last = fact('last', 852, { source_session: codex, summary: words });
  const row = (version: string, stamp: number) => ({
    ...quietCodex,
    codex_hold_version: version,
    own_activity: stamp,
    last_activity: stamp,
    work_activity: stamp,
  });
  const board = (version: string, stamp: number, generated: number) => ({
    ...driftBoard({ session: row(version, stamp) }),
    generated,
  });
  const reply = (version: string, includeLast = false) =>
    json(
      pageBody({
        session: codex,
        hold_version: version,
        entries: includeLast ? [last, witness] : [witness],
        next: null,
        reached_start: true,
      }),
    );
  let reads = 0;
  const page = mountDrift({
    hash: '#n=session:alpha%2Fapp:codex:s1',
    session: row('before', 850),
    routes: {
      [path]: () => {
        reads += 1;
        if (reads === 1) return reply('before');
        if (reads === 2) return 'hold';
        if (reads === 3) return json({}, 503);
        return reply('after', true);
      },
    },
  });
  await page.settle();
  await openActivity();
  expect(page.gets(path)).toBe(1);
  await page.poll(board('before', 851, 1801));
  expect(page.gets(path)).toBe(2);
  page.state.data = board('after', 852, 1802);
  await act(async () => {
    void page.shell.runtime.refresh({ manual: true });
  });
  await page.settle();
  await page.release(path, reply('before'));
  expect(page.gets(path)).toBe(3);

  await page.poll(board('after', 852, 1803));
  const log = screen.getByRole('tabpanel', { name: 'Activity log' });
  expect(within(log).getByText(words)).toBeVisible();
  expect(page.gets(path)).toBe(4);
});

it.each(['two presses', 'failed page', 'overlapping press'] as const)(
  'restores a quiet session’s older citation without rereading confirmed pages (%s)',
  async (scenario) => {
    let version = 'before';
    let failed = false;
    const last = scenario === 'failed page' ? 21 : 20;
    const asked: number[] = [];
    const reply = (index: number) =>
      json(
        pageBody({
          session: codex,
          hold_version: version,
          entries:
            index === last
              ? [witness]
              : [
                  fact(`agent-${index}`, 820 - index * 29, {
                    type: 'agent_message',
                    source_session: codex,
                  }),
                ],
          next: index === last ? null : String(index + 1),
          reached_start: index === last,
        }),
      );
    const page = mountDrift({
      hash: '#n=session:alpha%2Fapp:codex:s1',
      session: quietCodex,
      store: { lines: [] },
      routes: {
        [path]: ({ url }) => {
          const index = Number(new URLSearchParams(url.split('?')[1]).get('before') ?? 0);
          asked.push(index);
          if (version === 'after' && index === last) {
            if (scenario === 'failed page' && !failed) {
              failed = true;
              return json({}, 503);
            }
            if (scenario === 'overlapping press' && asked.length === last + 1) return 'hold';
          }
          return reply(index);
        },
      },
    });
    await page.settle();
    await openActivity();
    for (let index = 0; index < last; index += 1) await press(more());
    expect(asked).toHaveLength(last + 1);
    expect(verdict()).toContain('Compass found 1 departure');
    expect(screen.queryByRole('button', { name: 'Show 50 older entries' })).toBeNull();

    version = 'after';
    await page.poll({
      ...driftBoard({
        session: { ...quietCodex, codex_hold_version: version },
        store: { lines: [] },
      }),
      generated: 1802,
    });
    expect(verdict()).toContain("Can't tell");
    asked.length = 0;
    const refresh = () =>
      act(async () => {
        await page.shell.runtime.refresh({ manual: true });
      });
    await refresh();
    expect(asked).toHaveLength(20);
    expect(verdict()).toContain("Can't tell");
    if (scenario === 'overlapping press') {
      const pressRefresh = () => page.shell.runtime.refresh({ manual: true });
      let active: Promise<void> | undefined;
      let queued: Promise<void> | undefined;
      await act(async () => {
        active = pressRefresh();
      });
      await page.settle();
      expect(asked).toHaveLength(last + 1);
      await act(async () => {
        queued = pressRefresh();
      });
      await page.settle();
      await page.release(path, reply(last));
      await act(async () => {
        await Promise.all([active, queued]);
      });
    } else {
      await refresh();
      if (scenario === 'failed page') {
        expect(verdict()).toContain("Can't tell");
        await refresh();
      }
    }
    expect(verdict()).toContain('Compass found 1 departure');
    const expected = Array.from({ length: last + 1 }, (_, index) => index);
    if (scenario === 'failed page') expected.push(last);
    expect(asked).toEqual(expected);
  },
);

it('restores a quiet session’s older citation only after Refresh confirms the loaded page', async () => {
  let version = 'before';
  let readingOlder = false;
  const page = mountDrift({
    hash: '#n=session:alpha%2Fapp:codex:s1',
    session: quietCodex,
    store: { lines: [] },
    routes: {
      [path]: (request) => {
        const older = request.url.includes('before=');
        if (older && readingOlder) return 'hold';
        return json(
          pageBody({
            session: codex,
            hold_version: version,
            entries: older
              ? [witness]
              : [fact('newer', 220, { type: 'agent_message', source_session: codex })],
            next: older ? null : 'older',
            reached_start: older,
          }),
        );
      },
    },
  });
  await page.settle();
  await openActivity();
  await press(more());
  expect(verdict()).toContain('Compass found 1 departure');
  version = 'after';
  await page.poll({
    ...driftBoard({
      session: { ...quietCodex, codex_hold_version: version },
      store: { lines: [] },
    }),
    generated: 1802,
  });
  expect(verdict()).toContain("Can't tell");
  expect(page.gets(path)).toBe(2);
  readingOlder = true;
  await act(async () => {
    void page.shell.runtime.refresh({ manual: true });
  });
  await page.settle();
  expect(page.gets(path)).toBe(4);
  expect(verdict()).toContain("Can't tell");
  await page.release(
    path,
    json(
      pageBody({
        session: codex,
        hold_version: version,
        entries: [witness],
        next: null,
        reached_start: true,
      }),
    ),
  );
  expect(verdict()).toContain('Compass found 1 departure');
  expect(screen.queryByRole('button', { name: 'Show 50 older entries' })).toBeNull();
});

it.each([false, true])(
  'uses a context hold only from the current classification (current: %s)',
  async (current) => {
    let recovered = false;
    const page = mountDrift({
      hash: '#n=session:alpha%2Fapp:codex:s1',
      session: quietCodex,
      store: { lines: [] },
      routes: {
        [path]: () =>
          json(
            pageBody({
              session: codex,
              hold_version: recovered ? 'after' : 'before',
              entries: [recovered ? witness : { ...witness, codex_held: true }],
              next: null,
              reached_start: true,
            }),
          ),
        '/api/project-context': (request) => {
          if (request.url.includes('prompts=1'))
            return json({
              prompt_hold_version: 'after',
              prompt_choices: [{ fact_id: witness.fact_id, text: witness.summary, at: witness.at }],
            });
          return recovered && !current
            ? json({}, 503)
            : json({
                codex_hold_versions: { s1: recovered ? 'after' : 'before' },
                semantic: { facts: [{ ...witness, codex_held: true }] },
              });
        },
      },
    });
    await page.settle();
    expect(verdict()).toContain("Can't tell");
    recovered = true;
    await page.poll({
      ...driftBoard({
        session: { ...quietCodex, last_activity: 851, codex_hold_version: 'after' },
        store: { lines: [] },
      }),
      generated: 1802,
    });
    await page.settle();
    await userEvent.setup().click(screen.getByRole('button', { name: 'Use your prompt' }));
    await page.settle();
    const option = screen.queryByRole('option', { name: /Keep every queued job/ });
    if (current) {
      expect(verdict()).toContain("Can't tell");
      expect(option).toBeNull();
    } else {
      expect(verdict()).toContain('Compass found 1 departure');
      expect(option).toBeVisible();
    }
  },
);
