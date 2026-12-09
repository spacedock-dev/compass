// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest';
import type { FetchLike } from '../api/client';
import { githubAsksPlan, githubPlan, readyPlan } from '../../test/plan-fixtures';
import { createShell } from '../shell/createShell';
import { createBoardRuntime } from './runtime';
import {
  createFakeClock,
  createFakeEnvironment,
  createFakeStorageHub,
  FakeEventSource,
} from './testing';

const flush = async () => {
  for (let turn = 0; turn < 20; turn += 1) await Promise.resolve();
};

type PlanAnswer = () => Promise<Response>;

/* A board that always answers and a plan read the test replaces between refreshes. */
function planRuntime(first: PlanAnswer) {
  const clock = createFakeClock();
  const env = createFakeEnvironment({ clock, streamSupported: true });
  const state = { plan: first };
  const fetch: FetchLike = (url) => {
    if (url === '/api/plan') return state.plan();
    return Promise.resolve(Response.json({ generated: 1, build: 'b1', sessions: [] }));
  };
  const paint = vi.fn((_info: { manual: boolean; accepted: boolean; followUp?: boolean }) =>
    Promise.resolve(),
  );
  const runtime = createBoardRuntime({
    fetch,
    storage: createFakeStorageHub().forTab(),
    env,
    search: '',
    doc: null,
    paint,
  });
  const read = async () => {
    await runtime.refresh({ manual: true });
    await flush();
  };
  return { clock, state, paint, runtime, read, plan: () => runtime.store.getSnapshot().plan };
}

const answer = (body: unknown, status = 200): PlanAnswer => {
  return () => Promise.resolve(new Response(JSON.stringify(body), { status }));
};
const ready = answer(readyPlan);

describe('the plan read', () => {
  it('leaves no tracker timers when teardown happens while a paint is pending', async () => {
    const { clock, paint, runtime, plan } = planRuntime(answer(githubPlan('refreshing')));
    paint.mockImplementation(({ followUp }) =>
      followUp ? new Promise<void>(() => undefined) : Promise.resolve(),
    );
    runtime.start();
    await flush();
    expect(plan()).toMatchObject({ state: 'ready' });
    runtime.dispose();
    expect(clock.activeTimers()).toBe(0);
  });

  it.each(['refreshing', 'retrying', 'ok'] as const)(
    'cancels a scheduled tracker read after %s on teardown',
    async (status) => {
      const fetchPlan = vi.fn(answer(githubPlan(status)));
      const { clock, runtime } = planRuntime(fetchPlan);
      runtime.start();
      await flush();
      expect(fetchPlan).toHaveBeenCalledTimes(1);
      const scheduled = clock.activeTimers();
      runtime.dispose();
      expect(clock.activeTimers()).toBe(0);
      expect(scheduled).toBeGreaterThan(2);
      clock.advance(30_000);
      await flush();
      expect(fetchPlan).toHaveBeenCalledTimes(1);
    },
  );

  it('keeps the tracker refusal and stops retrying after a follow-up fetch fails', async () => {
    const fetchPlan = vi.fn(answer(githubPlan('retrying')));
    const { clock, runtime, plan } = planRuntime(fetchPlan);
    try {
      runtime.start();
      await flush();
      expect(plan()).toMatchObject({
        state: 'ready',
        sources: [{ state: 'retrying', reason: 'signed-out' }],
      });
      expect(fetchPlan).toHaveBeenCalledTimes(1);

      fetchPlan.mockRejectedValueOnce(new Error('offline'));
      clock.advance(1_000);
      await flush();
      expect(plan()).toMatchObject({
        state: 'ready',
        sources: [{ state: 'refused', reason: 'signed-out' }],
      });
      expect(fetchPlan).toHaveBeenCalledTimes(2);

      clock.advance(1_000);
      await flush();
      expect(fetchPlan).toHaveBeenCalledTimes(2);
    } finally {
      runtime.dispose();
    }
  });

  it('asks again before a tracker reading expires, so a fresh read replaces it without a gap', async () => {
    const tracked = githubPlan('ok');
    const withFreshness = (freshForMs: number) =>
      answer({ ...tracked, trackerRead: { ...tracked.trackerRead, freshForMs } });
    const fetchPlan = vi.fn(withFreshness(25_000));
    const { clock, runtime, plan } = planRuntime(fetchPlan);
    const lanes = () => {
      const current = plan();
      return current.state === 'ready' ? current.lanes.length : -1;
    };
    try {
      runtime.start();
      await flush();
      expect(lanes()).toBe(1);
      expect(fetchPlan).toHaveBeenCalledTimes(1);

      // The server is still on the old read when the page first asks ahead of expiry.
      fetchPlan.mockImplementation(withFreshness(12_000));
      clock.advance(12_999);
      await flush();
      expect(fetchPlan).toHaveBeenCalledTimes(1);
      clock.advance(1);
      await flush();
      expect(fetchPlan).toHaveBeenCalledTimes(2);
      expect(lanes()).toBe(1);

      // The read ahead has landed by the next ask.
      fetchPlan.mockImplementation(withFreshness(30_000));
      clock.advance(2_000);
      await flush();
      expect(fetchPlan).toHaveBeenCalledTimes(3);

      // The first reading's expiry passes with the lane still shown; the 20-second safety poll is
      // the only other read.
      clock.advance(10_000);
      await flush();
      expect(lanes()).toBe(1);
      expect(fetchPlan).toHaveBeenCalledTimes(4);
    } finally {
      runtime.dispose();
    }
  });

  it('still withdraws a tracker reading at expiry when no fresh read arrives', async () => {
    const tracked = githubPlan('ok');
    const fetchPlan = vi.fn(
      answer({ ...tracked, trackerRead: { ...tracked.trackerRead, freshForMs: 15_000 } }),
    );
    const { clock, runtime, plan } = planRuntime(fetchPlan);
    try {
      runtime.start();
      await flush();
      expect(plan()).toMatchObject({ state: 'ready', lanes: [{ id: 'github-issue' }] });
      fetchPlan.mockImplementation(() => new Promise<Response>(() => undefined));
      clock.advance(14_999);
      await flush();
      expect(plan()).toMatchObject({ state: 'ready', lanes: [{ id: 'github-issue' }] });
      clock.advance(1);
      await flush();
      expect(plan()).toMatchObject({ state: 'ready', lanes: [], sources: [{ state: 'expired' }] });
    } finally {
      runtime.dispose();
    }
  });

  it.each([
    ['backward', -2_000],
    ['forward', 2_000],
  ] as const)(
    'sees the tracker read expire on time when the clock jumps %s',
    async (_direction, jump) => {
      vi.useFakeTimers({
        toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval', 'performance'],
      });
      let wallOffset = 0;
      const wallClock = vi
        .spyOn(Date, 'now')
        .mockImplementation(() => 1_000_000 + performance.now() + wallOffset);
      const tracked = githubPlan('ok');
      const fetchPlan = vi
        .fn(() => new Promise<Response>(() => undefined))
        .mockImplementationOnce(
          () =>
            new Promise<Response>((resolve) => {
              setTimeout(() => {
                resolve(
                  Response.json({
                    ...tracked,
                    trackerRead: { ...tracked.trackerRead, freshForMs: 1_000 },
                  }),
                );
              }, 250);
            }),
        );
      const { runtime } = createShell({
        fetch: (url) =>
          url === '/api/plan'
            ? fetchPlan()
            : Promise.resolve(Response.json({ generated: 1, build: 'b1', sessions: [] })),
        search: '',
        doc: null,
      });
      const plan = () => runtime.store.getSnapshot().plan;
      try {
        runtime.start();
        await flush();
        wallOffset = jump;
        await vi.advanceTimersByTimeAsync(250);
        expect(plan()).toMatchObject({
          state: 'ready',
          lanes: [{ id: 'github-issue' }],
          sources: [{ state: 'ok' }],
        });

        await vi.advanceTimersByTimeAsync(749);
        expect(plan()).toMatchObject({
          state: 'ready',
          lanes: [{ id: 'github-issue' }],
          sources: [{ state: 'ok' }],
        });
        await vi.advanceTimersByTimeAsync(1);
        expect(plan()).toMatchObject({
          state: 'ready',
          lanes: [],
          sources: [{ state: 'expired' }],
        });
      } finally {
        runtime.dispose();
        wallClock.mockRestore();
        vi.useRealTimers();
      }
    },
  );

  it('keeps the tracker ask visible until its own deadline when the clock jumps after a read-ahead', async () => {
    vi.useFakeTimers({
      toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval', 'performance'],
    });
    // With a live stream, the safety poll cannot stand in for a missed read-ahead.
    vi.stubGlobal('EventSource', FakeEventSource);
    let wallOffset = 0;
    const wallClock = vi
      .spyOn(Date, 'now')
      .mockImplementation(() => 1_000_000 + performance.now() + wallOffset);
    const tracked = githubAsksPlan('present');
    const withFreshness = (lanesMs: number, asksMs: number) =>
      answer({
        ...tracked,
        trackerRead: { ...tracked.trackerRead, freshForMs: lanesMs },
        trackerAsksFreshForMs: asksMs,
      });
    const fetchPlan = vi
      .fn(() => new Promise<Response>(() => undefined))
      .mockImplementationOnce(withFreshness(15_000, 18_000))
      // The first read-ahead returns the same measurement with three seconds less freshness.
      .mockImplementationOnce(withFreshness(12_000, 15_000));
    const { runtime } = createShell({
      fetch: (url) =>
        url === '/api/plan'
          ? fetchPlan()
          : Promise.resolve(Response.json({ generated: 1, build: 'b1', sessions: [] })),
      search: '',
      doc: null,
    });
    const plan = () => runtime.store.getSnapshot().plan;
    const ask = { title: 'Approve the sign lettering' };
    try {
      runtime.start();
      await flush();
      await vi.advanceTimersByTimeAsync(2_999);
      expect(fetchPlan).toHaveBeenCalledTimes(1);
      await vi.advanceTimersByTimeAsync(1);
      expect(fetchPlan).toHaveBeenCalledTimes(2);

      wallOffset = -20_000;
      await vi.advanceTimersByTimeAsync(1_999);
      expect(fetchPlan).toHaveBeenCalledTimes(2);
      await vi.advanceTimersByTimeAsync(1);
      expect(fetchPlan).toHaveBeenCalledTimes(3);

      await vi.advanceTimersByTimeAsync(9_999);
      expect(plan()).toMatchObject({
        state: 'ready',
        lanes: [{ id: 'github-issue' }],
        trackerAsks: [ask],
      });
      await vi.advanceTimersByTimeAsync(1);
      expect(plan()).toMatchObject({
        state: 'ready',
        lanes: [],
        sources: [{ state: 'expired' }],
        trackerAsks: [ask],
      });
      await vi.advanceTimersByTimeAsync(2_999);
      expect(plan()).toMatchObject({ state: 'ready', trackerAsks: [ask] });
      await vi.advanceTimersByTimeAsync(1);
      expect(plan()).toMatchObject({ state: 'ready', trackerAsks: null });
    } finally {
      runtime.dispose();
      wallClock.mockRestore();
      vi.unstubAllGlobals();
      vi.useRealTimers();
    }
  });

  it('starts unread, so a plan bookmark has nothing to fall back from yet', () => {
    const { plan } = planRuntime(ready);
    expect(plan()).toEqual({ state: 'unread' });
  });

  it.each([
    ['a server error', answer({ error: 'boom' }, 500)],
    ['a busy server', answer({ error: 'busy' }, 503)],
    ['a body that is not JSON', () => Promise.resolve(new Response('not json', { status: 200 }))],
    ['a network error', () => Promise.reject(new Error('offline'))],
    ['a ready body whose lane list is not a list', answer({ ...readyPlan, lanes: {} })],
    ['a ready body with no limits sentence', answer({ ...readyPlan, limits: null })],
  ] as const)('keeps the configured plan through %s', async (_name, failure) => {
    const { state, runtime, read, plan } = planRuntime(ready);
    runtime.start();
    await flush();
    const shown = plan();
    expect(shown).toMatchObject({ state: 'ready' });
    state.plan = failure;
    await read();
    expect(plan()).toBe(shown);
    runtime.dispose();
  });

  it('keeps the configured plan when a read times out', async () => {
    const { clock, state, runtime, plan } = planRuntime(ready);
    runtime.start();
    await flush();
    const shown = plan();
    state.plan = () => new Promise<Response>(() => undefined);
    void runtime.refresh({ manual: true });
    await flush();
    clock.advance(15_000);
    await flush();
    expect(plan()).toBe(shown);
    runtime.dispose();
  });

  it.each([
    ['switched off', answer(null, 404)],
    ['loopback only', answer({ reason: 'loopback-only' }, 403)],
  ] as const)('clears the plan only when the server says it is %s', async (_name, absent) => {
    const { state, runtime, read, plan } = planRuntime(ready);
    runtime.start();
    await flush();
    state.plan = absent;
    await read();
    expect(plan()).toEqual({ state: 'none' });
    runtime.dispose();
  });

  it('reads a missing settings file as unconfigured, which keeps Plan listed for its setup', async () => {
    const { state, runtime, read, plan } = planRuntime(ready);
    runtime.start();
    await flush();
    state.plan = answer({ state: 'not-configured' });
    await read();
    expect(plan()).toEqual({ state: 'unconfigured' });
    state.plan = answer(null, 404);
    await read();
    expect(plan()).toEqual({ state: 'none' });
    runtime.dispose();
  });

  it('keeps the setup listed when a later read fails, so a server error never hides Plan', async () => {
    const { state, runtime, read, plan } = planRuntime(answer({ state: 'not-configured' }));
    runtime.start();
    await flush();
    expect(plan()).toEqual({ state: 'unconfigured' });
    state.plan = answer({}, 500);
    await read();
    expect(plan()).toEqual({ state: 'unconfigured' });
    runtime.dispose();
  });

  it('marks a first read that failed as failed, not as no plan, and recovers on the next read', async () => {
    const { state, runtime, read, plan } = planRuntime(answer({}, 500));
    runtime.start();
    await flush();
    expect(plan()).toEqual({ state: 'failed' });
    state.plan = ready;
    await read();
    expect(plan()).toMatchObject({ state: 'ready' });
    runtime.dispose();
  });

  it('paints a plan change through the paint option, and an unchanged plan not at all', async () => {
    const { paint, runtime, read, plan } = planRuntime(ready);
    runtime.start();
    await flush();
    const shown = plan();
    const painted = paint.mock.calls.length;
    await read();
    // The manual refresh paints its board once; the identical plan neither replaces nor paints.
    expect(plan()).toBe(shown);
    expect(paint.mock.calls.length).toBe(painted + 1);
    runtime.dispose();
  });

  it('asks for a paint after a changed plan, marked manual only for a manual refresh', async () => {
    const { state, paint, runtime, read, plan } = planRuntime(answer({ state: 'not-configured' }));
    runtime.start();
    await flush();
    expect(plan()).toEqual({ state: 'unconfigured' });
    expect(paint).toHaveBeenLastCalledWith({ manual: false, accepted: true, followUp: true });
    state.plan = ready;
    await read();
    expect(plan()).toMatchObject({ state: 'ready' });
    expect(paint).toHaveBeenLastCalledWith({ manual: true, accepted: true, followUp: true });
    runtime.dispose();
  });

  it('keeps an ask whose words the settings keep off the board', async () => {
    const { runtime, plan } = planRuntime(
      answer({ ...readyPlan, asks: [{ ...readyPlan.asks[0], text: null }] }),
    );
    runtime.start();
    await flush();
    expect(plan()).toMatchObject({ state: 'ready', asks: [{ id: 'hours', text: null }] });
    runtime.dispose();
  });

  it.each([
    ['ask', 'asks', { id: 'broken' }],
    ['goal', 'goals', { id: 'x' }],
    ['lane', 'lanes', { id: 'x', title: 7 }],
    ['design note', 'design', { title: 'x' }],
    ['tracker row', 'tracker', null],
    ['diagram', 'diagrams', { title: 'x', caption: 'x' }],
    ['source', 'sources', { label: 'x', state: 'maybe' }],
  ] as const)(
    'drops one malformed %s and keeps the rest of the plan',
    async (_name, list, broken) => {
      const items = readyPlan[list] as readonly unknown[];
      const { runtime, plan } = planRuntime(answer({ ...readyPlan, [list]: [broken, ...items] }));
      runtime.start();
      await flush();
      const shown = plan();
      expect(shown).toMatchObject({ state: 'ready' });
      // The parser gives every lane and source a checked link, and every lane a reason, so a
      // fixture row without them reads back with nulls.
      const expected =
        list === 'lanes'
          ? items.map((item) => ({ link: null, sessionsReason: null, ...(item as object) }))
          : list === 'sources'
            ? items.map((item) => ({ link: null, ...(item as object) }))
            : items;
      expect((shown as unknown as Record<string, unknown>)[list]).toEqual(expected);
      runtime.dispose();
    },
  );
});
