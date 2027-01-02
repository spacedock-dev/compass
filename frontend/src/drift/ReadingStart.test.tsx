import { act, fireEvent, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { openSessionTechnicalTab } from '../../test/sessionTechnical';
import { findGoal } from '../intent/find';
import { askForReading } from './actions';
import { CHECK_PAGE_OUTDATED } from './sentences';
import { driftCtxFor } from './state';
import {
  ROUTE,
  byAction,
  driftBoard,
  fact,
  json,
  mountDrift,
  press,
  readingPosts,
  textOf,
} from './testing';
import { eachCase } from '../../test/cases';

/* Nothing in the Drift section sends a request from a mount, a second mount under StrictMode, a poll, a
   reconnect, a route change, a hover, a focus or a keypress. The counts are requests the backend saw, by
   method and path, so a request the page forgot to mention is still counted. */
describe('Analyze starts only on a press', () => {
  it('sends no reading, cancel or correction POST from anything but a press', async () => {
    const page = mountDrift({ strict: true });
    await page.settle();
    await page.settle();
    expect(byAction('reading-ask')).not.toBeNull();
    for (const generated of [1100, 1200, 1300]) {
      await page.poll({ ...(page.state.data as object), generated });
    }
    const ask = byAction('reading-ask') as HTMLElement;
    await act(async () => {
      fireEvent.mouseOver(ask);
      fireEvent.mouseEnter(ask);
      fireEvent.focus(ask);
      fireEvent.keyDown(ask, { key: 'a' });
      fireEvent.keyDown(ask, { key: 'Enter' });
      fireEvent.keyUp(ask, { key: 'Enter' });
      fireEvent.pointerDown(ask);
    });
    await page.go('#n=intent');
    await page.go('#n=sessions');
    await page.go('#n=session:alpha%2Fapp:claude:s1');
    await page.back();
    await page.settle();
    expect(page.state.requests.filter((request) => request.method !== 'GET')).toEqual([]);
  });

  it('asks nothing of the model on a press that is refused, and says why where the press was', async () => {
    const page = mountDrift({ payload: { reading_check: 'failed' } });
    await page.settle();
    await page.settle();
    const ask = byAction('reading-ask') as HTMLElement;
    expect(ask.getAttribute('aria-disabled')).toBe('true');
    await press(ask);
    expect(readingPosts(page)).toEqual([]);
    expect(textOf('#next-cockpit-reading-refused')).toContain('unavailable in this build');
  });

  it('sends one request for one press and draws the job from the reply, however it is pressed', async () => {
    const page = mountDrift({
      routes: {
        '/api/reading': () => 'hold',
      },
    });
    await page.settle();
    await page.settle();
    const ask = byAction('reading-ask') as HTMLElement;
    await act(async () => {
      fireEvent.click(ask);
      fireEvent.click(ask);
      fireEvent.keyDown(ask, { key: 'Enter' });
      fireEvent.click(ask);
    });
    expect(readingPosts(page)).toHaveLength(1);
    const body = readingPosts(page)[0]?.body;
    expect(body).toEqual({
      harness: 'claude',
      sid: 's1',
      provider: 'claude',
      press: true,
      observer_model: 1,
      expected_revision: 3,
      consent_token: ROUTE.consent_token,
      model: 'm',
    });
    // A poll, a refresh and a route change while it is open send nothing more and retry nothing.
    await page.poll({ ...(page.state.data as object), generated: 1100 });
    await page.go('#n=sessions');
    await page.go('#n=session:alpha%2Fapp:claude:s1');
    expect(readingPosts(page)).toHaveLength(1);
    const job = { id: 'j1', phase: 'read', steps: [{ phase: 'read', text: 'Reading' }] };
    // The server publishes the job it started, so the board the refresh brings carries it.
    page.state.data = { ...(page.state.data as object), reading_jobs: { 'claude:s1': job } };
    await page.release('/api/reading', json({ ok: true, job }));
    await page.settle();
    expect(document.querySelector('[data-next-analyzing="j1"]')).not.toBeNull();
    expect(readingPosts(page)).toHaveLength(1);
  });

  it('draws the job from the reply until a board has drawn, then takes the board at its word', async () => {
    const job = { id: 'j7', phase: 'read', steps: [{ phase: 'read', text: 'Reading' }] };
    const page = mountDrift({ routes: { '/api/reading': () => json({ ok: true, job }) } });
    await page.settle();
    await page.settle();
    // The refresh the press follows with brings a board that does not hold the job, as a job that has
    // already ended would not: nothing stands over it.
    await press(byAction('reading-ask'));
    await page.settle();
    expect(document.querySelector('[data-next-analyzing]')).toBeNull();
    expect(byAction('reading-ask')).not.toBeNull();
    expect(readingPosts(page)).toHaveLength(1);
  });

  it('never retries a lost answer, and says it cannot confirm', async () => {
    const page = mountDrift({
      routes: { '/api/reading': () => new Response('not json', { status: 200 }) },
    });
    await page.settle();
    await page.settle();
    await press(byAction('reading-ask'));
    await page.settle();
    await page.advance(60_000);
    expect(readingPosts(page)).toHaveLength(1);
    expect(textOf('.next-session-drift-check')).toContain('Could not confirm the reading');
  });
});

describe('a store that cannot take the press says so, and does not say the answer was lost', () => {
  const BUSY =
    'Another tab or dashboard is saving to the store of what you typed, so nothing was started or spent. Try again in a moment.';
  const UNREADABLE =
    'Compass could not use the file that holds what you typed, so nothing was started or spent.';
  it.each([
    ['annotation-store-busy', BUSY],
    ['annotation-store-unavailable', UNREADABLE],
  ])('names the cause when the store answers %s', async (reason, sentence) => {
    const page = mountDrift({
      routes: { '/api/reading': () => json({ ok: false, reason }, 503) },
    });
    await page.settle();
    await page.settle();
    const boardReads = () =>
      page.state.requests.filter((request) => request.path === '/api/data').length;
    const before = boardReads();
    await press(byAction('reading-ask'));
    await page.settle();
    expect(readingPosts(page)).toHaveLength(1);
    // An unreadable store points at the card's notice, so the board is read at once to show it.
    expect(boardReads() > before).toBe(reason === 'annotation-store-unavailable');
    const text = textOf('.next-session-drift-check');
    expect(text).toContain(sentence);
    expect(text).not.toContain('Could not confirm the reading');
    // The sentence sits in a polite live region, the way the press's other answers do.
    const said = [...document.querySelectorAll('.next-session-drift-check [role=status]')].map(
      (node) => node.textContent,
    );
    expect(said).toContain(sentence);
  });

  it.each(['constructor', 'toString', '__proto__', 'hasOwnProperty', 'something-new'])(
    'keeps the generic sentence for the refusal reason %s, which names no cause',
    async (reason) => {
      const page = mountDrift({
        routes: { '/api/reading': () => json({ ok: false, reason }, 503) },
      });
      await page.settle();
      await page.settle();
      await press(byAction('reading-ask'));
      await page.settle();
      expect(textOf('.next-session-drift-check')).toContain('Could not confirm the reading');
    },
  );
});

describe('a refusal is a state', () => {
  it('stops being said the moment the reader does what it asks', async () => {
    const page = mountDrift({ payload: { reading_check: 'failed' } });
    await page.settle();
    await page.settle();
    await press(byAction('reading-ask'));
    expect(textOf('#next-cockpit-reading-refused')).toContain('unavailable in this build');
    await page.poll({ ...(page.state.data as object), generated: 1100, reading_check: 'passed' });
    expect(document.querySelector('#next-cockpit-reading-refused')).toBeNull();
    expect(textOf('[aria-labelledby="next-session-drift-heading"]')).not.toContain(
      'unavailable in this build',
    );
    expect(byAction('reading-ask')?.getAttribute('aria-disabled')).toBeNull();
  });
});

/* The accordion keeps its answer findable while closed. */
const sentText = () =>
  document.querySelector(
    '[data-next-session-drift] [data-slot="accordion-content"]:has([data-next-reading-prompt-limit])',
  )?.textContent ?? '';

describe('what a reader agrees to send', () => {
  it.each(
    [
      undefined,
      1,
      'a'.repeat(63),
      'F'.repeat(64),
      ['a'.repeat(64)],
      'x' + 'a'.repeat(64),
      'a'.repeat(64) + 'x',
    ].map((consent_token) => ({ consent_token })),
  )(
    'asks the reader to update an incompatible board before sending anything (case %#)',
    async ({ consent_token }) => {
      const page = mountDrift({
        payload: { reading_routes: { claude: { ...ROUTE, consent_token } } },
      });
      await page.settle();
      await press(byAction('reading-ask'));
      await page.settle();
      expect(readingPosts(page)).toEqual([]);
      expect(textOf('[aria-labelledby="next-session-drift-heading"]')).toContain(
        'Update and restart Compass on the computer running the board.',
      );
    },
  );

  it('tells the reader about a missing CLI when no reader is installed', async () => {
    const page = mountDrift({
      payload: { reading_routes: { claude: { provider: '', reason: 'not-installed' } } },
    });
    await page.settle();
    expect(textOf('[data-next-step-line]')).toContain('Claude Code or Codex CLI working');
  });

  it.each([
    [400, 'annotation-store-busy', 'nothing was started or spent. Try again in a moment.'],
    [502, 'page-outdated', 'Could not confirm the reading. The request has not been retried.'],
  ] as const)(
    'the reader sees the ordinary error for %i %s and can try again',
    async (status, reason, message) => {
      const route = {
        ...ROUTE,
        consent_token: undefined,
        provider: '',
        reason: 'page-outdated',
        note: CHECK_PAGE_OUTDATED,
        disclosure: '',
        disclosure_parts: [],
      };
      const page = mountDrift({
        routes: {
          '/api/reading': () => json({ ok: false, produced: false, reason, route }, status),
        },
      });
      await page.settle();
      await openSessionTechnicalTab('Check settings');
      await press(byAction('reading-ask'));
      await page.settle();
      expect(textOf('[aria-labelledby="next-session-drift-heading"]')).toContain(message);
      expect(textOf('[aria-labelledby="next-session-drift-heading"]')).not.toContain(
        'Reload this page',
      );
      expect(
        screen.getByRole('button', { name: 'Long check for very long sessions' }),
      ).toBeTruthy();
      await page.poll({ ...driftBoard(), generated: 1200 });
      expect(textOf('[aria-labelledby="next-session-drift-heading"]')).toContain(message);
      expect(textOf('[aria-labelledby="next-session-drift-heading"]')).not.toContain(
        'Reload this page',
      );
      expect(byAction('reading-ask')).not.toBeNull();
      expect(readingPosts(page)).toHaveLength(1);
    },
  );

  it('the reader cannot send a goal search from a press drawn before the reload refusal', async () => {
    const store = { goal: '', lines: [] };
    const page = mountDrift({
      store,
      routes: { '/api/reading': () => json({ ok: false, reason: 'page-outdated' }, 400) },
    });
    await page.settle();
    expect(screen.getByRole('button', { name: 'Find goal' })).toBeTruthy();
    await press(byAction('reading-ask'));
    await page.settle();
    await page.poll({ ...driftBoard({ store }), generated: 1200 });
    expect(textOf('[aria-labelledby="next-session-drift-heading"]')).toContain(
      'Reload this page and review What is sent.',
    );
    expect(screen.queryByRole('button', { name: 'Find goal' })).toBeNull();
    await act(() => findGoal(driftCtxFor(page.shell).intent, { harness: 'claude', sid: 's1' }));
    expect(
      page.state.requests.filter((r) => r.method === 'POST' && r.path === '/api/goal/find'),
    ).toEqual([]);
  });

  it('tells the reader to reload an outdated page without retrying the check', async () => {
    const page = mountDrift({
      routes: {
        '/api/reading': () => json({ ok: false, produced: false, reason: 'page-outdated' }, 400),
      },
    });
    await page.settle();
    await press(byAction('reading-ask'));
    await page.settle();
    expect(textOf('[aria-labelledby="next-session-drift-heading"]')).toContain(
      'Compass could not confirm what this check would send. No check started. Reload this page and review What is sent.',
    );
    await page.poll({ ...driftBoard(), generated: 1200 });
    const step = textOf('[data-next-step-line]');
    expect(step).toContain('Reload this page and review What is sent.');
    expect(step).not.toContain('CLI working');
    await page.advance(5000);
    expect(readingPosts(page)).toHaveLength(1);
  });

  it('shows the reader two inert checks when annotations are off and no route is available', async () => {
    const page = mountDrift({ payload: { annotate: false, reading_routes: {} } });
    await page.settle();
    const checks = screen.getAllByRole('button', { name: 'Check progress' });
    expect(checks.map((button) => button.getAttribute('aria-disabled'))).toEqual(['true', 'true']);
    expect(textOf('[aria-labelledby="next-session-drift-heading"]')).toContain(
      'Annotations are off for this run.',
    );
    for (const button of checks) await press(button);
    await page.settle();
    expect(readingPosts(page)).toHaveLength(0);
  });

  it('lets the reader find a goal and check another session while the refused session still needs a reload', async () => {
    const store = { goal: '', lines: [] };
    const first = driftBoard({ store }).sessions[0];
    const payload = { sessions: [first, { ...first, sid: 's2' }] };
    const page = mountDrift({
      store,
      payload,
      routes: {
        '/api/goal/find': () => json({ ok: true, produced: false }),
        '/api/reading': () =>
          readingPosts(page).length === 1
            ? json({ ok: false, reason: 'page-outdated' }, 400)
            : json({ ok: true, produced: false }),
      },
    });
    await page.settle();
    await press(byAction('reading-ask'));
    await page.settle();
    await page.poll({ ...driftBoard({ store, payload }), generated: 1280 });
    await page.go('#n=session:alpha%2Fapp:claude:s2');
    await page.settle();
    await press(screen.getByRole('button', { name: 'Find goal' }));
    await page.settle();
    expect(
      page.state.requests
        .filter(({ method, path }) => method === 'POST' && path === '/api/goal/find')
        .map(({ body }) => body?.sid),
    ).toEqual(['s2']);
    expect(byAction('reading-ask')).not.toBeNull();
    await press(byAction('reading-ask'));
    await page.settle();
    expect(readingPosts(page).map(({ body }) => body?.sid)).toEqual(['s1', 's2']);
    await page.go('#n=session:alpha%2Fapp:claude:s1');
    await page.settle();
    expect(byAction('reading-ask')).toBeNull();
    expect(textOf('[aria-labelledby="next-session-drift-heading"]')).toContain(
      'Reload this page and review What is sent.',
    );
  });

  it('keeps the reload notice when the reader pauses AI use in privacy settings', async () => {
    const page = mountDrift({
      routes: {
        '/api/reading': () => {
          if (readingPosts(page).length === 1)
            return json({ ok: false, reason: 'page-outdated' }, 400);
          const reading = { consent: false, off: true, reason: 'model-calls-paused' };
          page.state.data = { ...driftBoard({ payload: { reading } }), generated: 1250 };
          return json({ ok: true, reading });
        },
      },
    });
    await page.settle();
    await press(byAction('reading-ask'));
    await page.settle();
    await openSessionTechnicalTab('AI use and privacy');
    await press(screen.getByRole('switch', { name: 'Pause all AI use' }));
    await page.settle();
    expect(readingPosts(page).map(({ body }) => body?.consent)).toEqual([undefined, 'off']);
    expect(textOf('[aria-labelledby="next-session-drift-heading"]')).toContain('AI use is paused.');
    expect(textOf('[aria-labelledby="next-session-drift-heading"]')).toContain(
      'Reload this page and review What is sent.',
    );
    expect(byAction('reading-ask')).toBeNull();
  });

  it('shows the reader the returned disclosure and waits for another press to use it', async () => {
    const route = {
      ...ROUTE,
      ci_read: 'off',
      consent_token: 'b'.repeat(64),
      disclosure_parts: ['Your goal goes to the new destination.'],
    };
    let attempts = 0;
    const page = mountDrift({
      routes: {
        '/api/reading': () =>
          ++attempts === 1
            ? json({ ok: false, produced: false, reason: 'send-settings-changed', route }, 409)
            : 'hold',
      },
    });
    await page.settle();
    await press(byAction('reading-ask'));
    await page.settle();
    expect(textOf('[aria-labelledby="next-session-drift-heading"]')).toContain(
      'Check settings changed. No check started. Review What is sent, then press Check progress again.',
    );
    expect(screen.getByRole('button', { name: 'What is sent' }).getAttribute('aria-expanded')).toBe(
      'true',
    );
    expect(sentText()).toContain('Your goal goes to the new destination.');
    expect(sentText()).not.toContain('Your saved words.');
    expect(sentText()).toContain('Pull request checks are not read from GitHub or GitLab.');
    expect(readingPosts(page)).toHaveLength(1);
    await press(byAction('reading-ask'));
    await page.settle();
    expect(readingPosts(page).map((p) => p.body)).toMatchObject([
      { consent_token: ROUTE.consent_token },
      { consent_token: route.consent_token },
    ]);
    await page.poll({
      ...driftBoard({ payload: { reading_routes: { claude: route } } }),
      generated: 1200,
    });
    expect(readingPosts(page)).toHaveLength(2);
  });
});

describe('notices and the durable off switch', () => {
  const fresh = {
    reading: { consent: true, off: false, providers: {}, words: {}, used: 0, limit: 10 },
  };
  const notice = {
    kind: 'reading',
    provider: 'claude',
    destination: 'first.example',
    content: 4,
    tool_output: 'tools.example',
    at: 1000,
  };

  it('shows the reader the previous recipient when a stale refusal clears', async () => {
    const page = mountDrift({
      routes: {
        '/api/reading': () => json({ ok: true, job: { id: 'j1', steps: [] }, notice }, 202),
      },
    });
    await page.settle();
    await press(byAction('reading-ask'));
    await page.settle();

    const data = page.state.data as object;
    await page.poll({ ...data, generated: 1100, reading_check: 'failed' });
    await press(byAction('reading-ask'));
    await page.settle();
    expect(textOf('#next-cockpit-reading-refused')).toContain('unavailable in this build');
    await page.poll({ ...data, generated: 1150, reading_check: 'passed' });
    await page.settle();

    await page.poll({
      ...(page.state.data as object),
      generated: 1200,
      reading_jobs: { 'claude:s1': { id: 'j1', steps: [] } },
    });
    expect(textOf('[data-next-reading-notice]')).toContain('first.example');
  });

  it('shows the reader the previous recipient after Leave it', async () => {
    const page = mountDrift({
      facts: [fact('d1', 995, { summary: 'Do it the careful way' })],
      session: { annotation_goal_saved_at: 500, annotation_at: 500 },
      payload: {
        reading: { providers: { claude: true }, words: { claude: true }, used: 0, limit: 10 },
        reading_routes: { claude: ROUTE },
      },
      routes: {
        '/api/direction': () => json({ ok: true, text: 'Do it the careful way', clipped: false }),
        '/api/annotate': () => json({ ok: true, outcome: 'stored', persisted: true, revision: 4 }),
        '/api/reading': () => json({ ok: true, job: { id: 'j1', steps: [] }, notice }, 202),
      },
    });
    await page.settle();
    await press(byAction('reading-ask'));
    await page.settle();

    await press(byAction('direction-keep'));
    await page.settle();

    await page.poll({
      ...(page.state.data as object),
      generated: 1200,
      reading_jobs: { 'claude:s1': { id: 'j1', steps: [] } },
    });
    expect(textOf('[data-next-reading-notice]')).toContain('first.example');
  });

  it('keeps the reader from retrying an outdated check after the board refreshes', async () => {
    let first = true;
    const page = mountDrift({
      routes: {
        '/api/reading': () => {
          if (first) {
            first = false;
            return json({ ok: true, job: { id: 'j1', steps: [] }, notice }, 202);
          }
          return json({ ok: false, reason: 'page-outdated' }, 400);
        },
      },
    });
    await page.settle();
    await press(byAction('reading-ask'));
    await page.settle();
    expect(sentText()).toContain('first.example');
    await press(byAction('reading-ask'));
    await page.settle();
    await page.poll({ ...driftBoard(), generated: 1200 });
    expect(textOf('[aria-labelledby="next-session-drift-heading"]')).toContain(
      'Reload this page and review What is sent.',
    );
    expect(sentText()).toBe('');
    expect(byAction('reading-ask')).toBeNull();
    await openSessionTechnicalTab('AI use and privacy');
    expect(screen.getByRole('tabpanel', { name: 'AI use and privacy' }).textContent).not.toContain(
      'first.example',
    );
    // A press already drawn before the refusal must not use the refreshed board either.
    await act(() =>
      askForReading(
        driftCtxFor(page.shell),
        { harness: 'claude', sid: 's1' },
        { route: ROUTE, revision: 3 },
      ),
    );
    expect(readingPosts(page)).toHaveLength(2);
  });

  it(
    'names a recipient only for the running job’s own notice or the job the reader started',
    eachCase(
      [
        ['no recipient for a numeric job ID', 123, '123', false, null],
        ['no recipient for another tab', 'j1', 'j2', false, null],
        ['no recipient from an unbound receipt', null, 'j2', false, null],
        ['no recipient when both IDs are blank', '  ', '  ', false, null],
        ['no recipient for a near match', ' j1', 'j1', false, null],
        ['no recipient when both IDs are empty', '', '', false, null],
        ['the matching recipient after refusal', 'j1', 'j1', false, 'first.example'],
        ['the running job’s own recipient', 'j1', 'j1', true, 'second.example'],
      ] as const,
      async (_, start, id, own, expected) => {
        let first = true;
        const page = mountDrift({
          routes: {
            '/api/reading': () => {
              if (!first) return json({ ok: false, reason: 'annotation-store-busy' }, 409);
              first = false;
              if (start === null) return json({ ok: true, produced: false, notice });
              return json({ ok: true, job: { id: start, steps: [] }, notice }, 202);
            },
          },
        });
        await page.settle();
        for (let i = 0; i < 2; i++) {
          await press(byAction('reading-ask'));
          await page.settle();
        }
        await page.poll({
          ...(page.state.data as object),
          ...fresh,
          generated: 1200,
          reading_routes: { claude: { ...ROUTE, words_destination: 'second.example' } },
          reading_jobs: {
            'claude:s1': {
              id,
              steps: [],
              ...(own ? { notice: { ...notice, destination: 'second.example' } } : {}),
            },
          },
        });
        expect(document.querySelector('[data-next-analyzing]')).toBeVisible();
        const shown = document.querySelector('[data-next-reading-notice]');
        if (expected) expect(shown?.textContent).toContain('Words go to: ' + expected);
        else expect(shown).toBeNull();
        expect(byAction('reading-off')).toBeVisible();
      },
    ),
  );

  it('shows the reader the new destination even when a prior check left a notice', async () => {
    let first = true;
    const route = {
      ...ROUTE,
      consent_token: 'b'.repeat(64),
      words_destination: 'new.example',
      disclosure_parts: ['Your goal goes to new.example.'],
    };
    const page = mountDrift({
      routes: {
        '/api/reading': () => {
          if (first) {
            first = false;
            return json({ ok: true, job: { id: 'j1', steps: [] }, notice }, 202);
          }
          return json({ ok: false, produced: false, reason: 'send-settings-changed', route }, 409);
        },
      },
    });
    await page.settle();
    await press(byAction('reading-ask'));
    await page.settle();
    expect(sentText()).toContain('first.example');
    await press(byAction('reading-ask'));
    await page.settle();
    expect(sentText()).toContain('new.example');
    expect(sentText()).not.toContain('first.example');
  });

  it('runs on the first press, keeps its notice through refresh and navigation, and clears it on a press without one', async () => {
    let calls = 0;
    const page = mountDrift({
      payload: fresh,
      routes: {
        '/api/reading': () => {
          calls++;
          return json(
            {
              ok: true,
              job: { id: `j${calls}`, steps: [] },
              ...(calls === 1
                ? { notice }
                : calls === 3
                  ? { notice: { ...notice, destination: 'changed.example', at: 1100 } }
                  : {}),
            },
            202,
          );
        },
      },
    });
    await page.settle();
    await page.settle();
    expect(readingPosts(page)).toHaveLength(0);
    await press(byAction('reading-ask'));
    await page.settle();
    expect(readingPosts(page)).toHaveLength(1);
    expect(readingPosts(page)[0]?.body).not.toHaveProperty('allow');
    /* The board has not published the job, so the notice is not open: it is in What is sent. */
    expect(document.querySelector('[data-next-reading-notice]')).toBeNull();
    expect(sentText()).toContain('first.example');
    expect(sentText()).toContain('Tool output goes to: tools.example');
    expect(sentText()).toContain('Your saved words.');
    expect(sentText()).toContain('Claude Code');
    await page.go('#n=sessions');
    await page.go('#n=session:alpha%2Fapp:claude:s1');
    await page.settle();
    expect(sentText()).toContain('first.example');
    await press(byAction('reading-ask'));
    await page.settle();
    expect(sentText()).not.toContain('first.example');
    await press(byAction('reading-ask'));
    await page.settle();
    expect(sentText()).toContain('changed.example');
    expect(sentText()).not.toContain('first.example');
  });

  it('shows the reader the next destination separately from the previous provider notice', async () => {
    const next = {
      ...ROUTE,
      provider: 'codex',
      label: 'Codex',
      fallback: true,
      consent_token: 'b'.repeat(64),
      words_destination: 'second.example',
      disclosure: 'This sends the session to Codex at second.example.',
      disclosure_parts: ['Codex words.', 'To: second.example'],
    };
    const page = mountDrift({
      payload: fresh,
      routes: {
        '/api/reading': () => json({ ok: true, job: { id: 'j', steps: [] }, notice }, 202),
      },
    });
    await page.settle();
    await page.settle();
    await press(byAction('reading-ask'));
    await page.settle();
    expect(sentText()).toContain('Your saved words.');
    await page.poll({
      ...(page.state.data as object),
      generated: 1200,
      reading_routes: { claude: next },
    });
    const accordion = screen.getByRole('button', { name: 'What is sent to Codex' });
    await press(accordion);
    expect(accordion.getAttribute('aria-expanded')).toBe('true');
    const shown = sentText();
    expect(shown).toContain('To: second.example');
    expect(shown.indexOf('second.example')).toBeLessThan(shown.indexOf('Previous check notice'));
    expect(shown.indexOf('Previous check notice')).toBeLessThan(shown.indexOf('first.example'));
    expect(shown).toContain('Provider: Claude Code');
    expect(shown).toContain('first.example');
    expect(shown).not.toContain('Provider: Codex');
    expect(shown).toContain("The session's words and the agent's messages.");
    await press(byAction('reading-ask'));
    await page.settle();
    expect(readingPosts(page)).toHaveLength(2);
    expect(readingPosts(page)[1]?.body).toMatchObject({
      provider: next.provider,
      consent_token: next.consent_token,
    });
  });

  it('draws one Pause model calls beside a notice when no disclosure popover is drawn', async () => {
    const page = mountDrift({
      payload: { ...fresh, reading_routes: { claude: { ...ROUTE, disclosure: '' } } },
      routes: {
        '/api/reading': () => json({ ok: true, job: { id: 'j', steps: [] }, notice }, 202),
      },
    });
    await page.settle();
    await page.settle();
    await press(byAction('reading-ask'));
    await page.settle();
    /* The notice is open while the analysis it came with runs, which the board publishes as a job. */
    await page.poll({
      ...(page.state.data as object),
      generated: 1200,
      reading_jobs: { 'claude:s1': { id: 'j', steps: [] } },
    });
    const shown = document.querySelector('[data-next-reading-notice]');
    expect(shown).not.toBeNull();
    /* The notice keeps its own pause action beside the work it stops. */
    expect(shown?.querySelectorAll('[data-next-cockpit-action="reading-off"]')).toHaveLength(1);
    expect(document.querySelectorAll('[data-next-cockpit-action="reading-off"]')).toHaveLength(1);
  });

  it('offers one Resume control when the route has no disclosure', async () => {
    const page = mountDrift({
      payload: {
        reading: { consent: false, off: true, reason: 'model-calls-paused' },
        reading_routes: { claude: { ...ROUTE, disclosure: '' } },
      },
    });
    await page.settle();
    await page.settle();
    expect(document.querySelectorAll('[data-next-cockpit-action="reading-on"]')).toHaveLength(1);
  });

  it('withholds both ways to resume when Compass cannot refresh the pause setting', async () => {
    const page = mountDrift({
      payload: { reading: { consent: false, off: true, reason: 'model-calls-paused' } },
    });
    await page.settle();
    await page.settle();
    await press(screen.getByRole('button', { name: 'Show technical details' }));
    await press(screen.getByRole('tab', { name: 'AI use and privacy' }));
    expect(screen.getByRole('switch', { name: 'Resume AI use' })).toBeTruthy();
    expect(byAction('reading-on')).toBeTruthy();
    await page.poll(null);
    expect(screen.getByText('Compass could not refresh the AI pause setting.')).toBeTruthy();
    expect(screen.queryByRole('switch', { name: 'Resume AI use' })).toBeNull();
    expect(byAction('reading-on')).toBeNull();
  });

  it('keeps the paused reason and Resume control even when the analysis cap is spent', async () => {
    const page = mountDrift({
      payload: {
        reading: {
          consent: false,
          off: true,
          reason: 'daily-cap',
          used: 10,
          limit: 10,
          retry_at: null,
        },
      },
    });
    await page.settle();
    await page.settle();
    const lines = [
      ...document.querySelectorAll('.next-session-drift-check .next-cockpit-reading-why'),
    ]
      .map((node) => node.textContent ?? '')
      .filter((line) => /Analysis limit|Model calls are paused|AI use is paused/.test(line));
    expect(lines[0]).toBe('AI use is paused. Nothing is sent until you resume.');
    expect(byAction('reading-on')?.getAttribute('aria-disabled')).toBeNull();
    expect(lines).not.toContain('Model calls are paused. Nothing is sent until you resume.');
  });

  it('keeps the last notice while another press is pending or its response is lost', async () => {
    let first = true;
    const page = mountDrift({
      payload: fresh,
      routes: {
        '/api/reading': () => {
          if (!first) return 'hold';
          first = false;
          return json({ ok: true, job: { id: 'first', steps: [] }, notice }, 202);
        },
      },
    });
    await page.settle();
    await page.settle();
    await press(byAction('reading-ask'));
    await page.settle();
    expect(sentText()).toContain('first.example');
    await press(byAction('reading-ask'));
    expect(sentText()).toContain('first.example');
    await page.release('/api/reading', new Response('lost', { status: 200 }));
    await page.settle();
    expect(sentText()).toContain('first.example');
    expect(textOf('.next-session-drift-check')).toContain('Could not confirm the reading');
  });

  it('shows a newly published job notice after this tab had a no-notice reply', async () => {
    const page = mountDrift({
      payload: fresh,
      routes: { '/api/reading': () => json({ ok: true, produced: false }) },
    });
    await page.settle();
    await page.settle();
    await press(byAction('reading-ask'));
    await page.settle();
    expect(document.querySelector('[data-next-reading-notice]')).toBeNull();
    await page.poll({
      ...(page.state.data as object),
      generated: 1200,
      reading_jobs: { 'claude:s1': { id: 'other-tab', steps: [], notice } },
    });
    expect(textOf('[data-next-reading-notice]')).toContain('first.example');
  });

  it('collapses the notice under What is sent once the analysis it came with is over', async () => {
    const page = mountDrift({
      payload: fresh,
      routes: {
        '/api/reading': () => json({ ok: true, job: { id: 'j1', steps: [] }, notice }, 202),
      },
    });
    await page.settle();
    await page.settle();
    await press(byAction('reading-ask'));
    await page.settle();
    await page.poll({
      ...(page.state.data as object),
      generated: 1200,
      reading_jobs: { 'claude:s1': { id: 'j1', steps: [] } },
    });
    expect(textOf('[data-next-reading-notice]')).toContain('first.example');
    await page.poll({ ...(page.state.data as object), generated: 1300, reading_jobs: {} });
    await page.settle();
    // No 300px card above what comes next: the same words, behind the one disclosure.
    expect(document.querySelector('[data-next-reading-notice]')).toBeNull();
    expect(sentText()).toContain('first.example');
    expect(sentText()).toContain('Tool output goes to: tools.example');
    expect(
      [...document.querySelectorAll('button')].filter(
        (node) => node.textContent === 'What is sent',
      ),
    ).toHaveLength(1);
  });

  it('restores a running job notice from the payload without sending anything', async () => {
    const page = mountDrift({
      payload: { ...fresh, reading_jobs: { 'claude:s1': { id: 'running', steps: [], notice } } },
    });
    await page.settle();
    await page.settle();
    expect(document.querySelector('[data-next-analyzing="running"]')).not.toBeNull();
    expect(textOf('[data-next-reading-notice]')).toContain('first.example');
    expect(readingPosts(page)).toHaveLength(0);
  });

  it.each([
    { consent: false, off: true, reason: '' },
    { consent: false, reason: 'model-calls-paused' },
  ])('resumes model calls without starting a reading', async (reading) => {
    const page = mountDrift({
      payload: { reading },
      routes: {
        '/api/reading': () =>
          json({ ok: true, reading: { consent: true, off: false, reason: '' } }),
      },
    });
    await page.settle();
    await page.settle();
    /* Analyze stays in its place, refused; Resume is the Drift card head's alone. */
    expect(byAction('reading-ask')?.getAttribute('aria-disabled')).toBe('true');
    expect(document.querySelectorAll('[data-next-cockpit-action="reading-on"]')).toHaveLength(1);
    expect(textOf('.next-session-drift-check')).toContain(
      'AI use is paused. Nothing is sent until you resume.',
    );
    expect(readingPosts(page)).toHaveLength(0);
    expect(byAction('reading-on')?.textContent).toBe('Resume AI use');
    await press(byAction('reading-on'));
    await page.settle();
    expect(readingPosts(page)).toHaveLength(1);
    expect(readingPosts(page)[0]?.body).toMatchObject({
      consent: 'on',
      press: true,
      observer_model: 1,
    });
  });

  it.each([
    [503, 'store-unavailable', 'Could not confirm model calls resumed'],
    [400, 'page-outdated', 'Could not confirm model calls resumed'],
  ])('explains a refused turn-on without retrying (%s)', async (status, reason, sentence) => {
    const page = mountDrift({
      payload: { reading: { consent: false, off: true, reason: 'model-calls-paused' } },
      routes: { '/api/reading': () => json({ ok: false, reason }, status as number) },
    });
    await page.settle();
    await page.settle();
    await press(byAction('reading-on'));
    await page.settle();
    expect(textOf('.next-session-drift-check')).toContain(sentence);
    expect(readingPosts(page)).toHaveLength(1);
  });
});

describe('a press names the session by its exact harness and sid', () => {
  it('sends the codex pair for a codex session that shares its sid with a claude one', async () => {
    const codexRoute = {
      ...ROUTE,
      consent_token: 'c'.repeat(64),
      provider: 'codex',
      harness: 'codex',
      model: '',
    };
    const payload = driftBoard();
    const claudeRow = (payload.sessions as Record<string, unknown>[])[0] as Record<string, unknown>;
    const page = mountDrift({
      hash: '#n=session:alpha%2Fapp:codex:x%3Ay',
      payload: {
        sessions: [claudeRow, { ...claudeRow, harness: 'codex', sid: 'x:y', state: 'working' }],
        reading_routes: { claude: ROUTE, codex: codexRoute },
        reading: {
          providers: { claude: true, codex: true },
          words: { claude: true, codex: true },
          tool_output: { claude: ['api'], codex: ['api'] },
          used: 0,
          limit: 10,
        },
      },
      routes: { '/api/reading': () => json({ ok: true, produced: false }) },
    });
    await page.settle();
    await page.settle();
    await press(byAction('reading-ask'));
    await page.settle();
    expect(readingPosts(page)).toHaveLength(1);
    expect(readingPosts(page)[0]?.body).toMatchObject({
      harness: 'codex',
      sid: 'x:y',
      consent_token: codexRoute.consent_token,
      provider: 'codex',
    });
  });
});
