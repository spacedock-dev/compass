import { openSessionTechnicalTab } from '../../test/sessionTechnical';
import { screen, within } from '@testing-library/react';
import { act } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { liveMonitorFor } from '../intent/liveMonitor';
import { monitorLease } from '../intent/panel.testing';
import {
  check,
  contextRoute,
  driftBoard,
  fact,
  json,
  LEASE_ROUTE,
  mountDrift,
  POLICY,
  SESSION_HASH,
  textOf,
} from './testing';

/* The level a Haiku check earned replaces the checks-and-paths estimate in the card and the header pill,
   labelled as the monitor's; an Analyze reading outranks it; and the estimate shows whenever the monitor
   has no level, because no check has completed, or the lease is off. */

/* The server's clock orders its states: the context's is later than the answer to the page's own start. */
const LATER = 5000;
const FACTS = [
  fact('u1', 400, { summary: 'Ship the queue' }),
  check('c1', 500, 'passed', { summary: 'pytest -q' }),
];
const FAILED = [
  fact('u1', 400, { summary: 'Ship the queue' }),
  check('c1', 500, 'failed', { result_source: 'failed flag', summary: 'pytest -q' }),
];
const ESTIMATE = (level: string) => ({
  harness: 'claude',
  sid: 's1',
  revision: 3,
  computed_at: 990,
  level,
  reasons: ['pass-then-write'],
  cites: [],
});
const MONITOR = (level: string, over: Record<string, unknown> = {}) => ({
  level,
  model_level: level,
  floor_applied: false,
  reason: 'The latest turns wrote outside the saved folders.',
  cites: [{ number: 1, fact_id: 'c1' }],
  fallback: 'medium',
  source: 'Live monitor · Haiku',
  checked_at: 1090,
  ...over,
});
const READING = {
  revision_read: 3,
  revision_read_at: 990,
  window_start: 100,
  read_at: 1000,
  evidence_through: 1000,
  goal_source: 'typed',
  scope: 'last-turn',
  scope_text: 'Read up to its last turn.',
  stamp: 'model · m',
  cutoff: 'Evidence read to its end.',
  coverage: {
    tail_truncated: false,
    tail_start: null,
    unlisted: 0,
    unread_checks: 0,
    goal_source: 'typed',
  },
  criteria: {
    goal: {
      result: 'departure',
      cites: ['c1'],
      detail: 'It stopped running the tests.',
      clause: 'Ship the queue',
    },
  },
};
const ANALYSIS = (level: string) => ({
  harness: 'claude',
  sid: 's1',
  revision_read: 3,
  read_at: 1000,
  computed_at: 1000,
  level,
  reasons: [],
  cites: [],
});

async function open(options: {
  readonly policy?: Record<string, unknown>;
  readonly work: Record<string, unknown>;
  readonly reading?: boolean;
  readonly facts?: typeof FACTS;
  readonly on?: boolean;
}) {
  const page = mountDrift({
    payload: { reading: { ...POLICY, ...options.policy } },
    session: options.reading
      ? {
          annotation_assessment: READING,
          annotation_window_start: 100,
          annotation_reading_count: 1,
        }
      : {},
    facts: options.facts ?? FACTS,
    routes: {
      '/api/project-context': contextRoute(options.facts ?? FACTS, options.work),
      '/api/live-monitor': LEASE_ROUTE,
    },
  });
  await page.settle();
  if (options.on ?? true) {
    await act(async () => {
      liveMonitorFor(page.shell).update('claude:s1', { wanted: true });
    });
  }
  await page.settle();
  return page;
}

const pill = () => document.querySelector('[data-next-drift-pill] strong')?.textContent ?? null;
const source = () => document.querySelector('[data-next-drift-source]')?.textContent ?? '';
const detail = () =>
  document.querySelector('[data-next-technical-evidence] .next-session-drift-detail')
    ?.textContent ?? '';

const card = () => document.querySelector('[data-next-drift-level]')?.textContent ?? '';

describe('the level the monitor draws', () => {
  it('tells the reader a command followed the pass in the live estimate', async () => {
    await open({
      work: { live_levels: [{ ...ESTIMATE('medium'), reasons: ['pass-then-command'] }] },
    });
    await openSessionTechnicalTab('Evidence');
    expect(textOf('[data-next-technical-evidence]')).toContain(
      'A check passed, then a command ran after it.',
    );
  });

  it('labels the monitor only in technical details', async () => {
    const first = await open({
      work: {
        live_levels: [ESTIMATE('none_or_low')],
        live_monitor: monitorLease({ level: MONITOR('high'), now: LATER }),
      },
    });
    expect(document.querySelector('[data-next-drift-pill]')?.textContent).not.toContain(
      'Live monitor · Haiku',
    );
    await openSessionTechnicalTab('AI use and privacy');
    expect(
      within(screen.getByRole('tabpanel', { name: 'AI use and privacy' })).getByText(
        'Live monitor · Haiku',
      ),
    ).toBeVisible();
    first.unmount();
    await open({
      work: {
        live_levels: [ESTIMATE('medium')],
        live_monitor: monitorLease({ level: null, now: LATER }),
      },
    });
    expect(document.querySelector('[data-next-drift-pill]')?.textContent).not.toContain(
      'Live monitor',
    );
  });

  it('shows the monitor’s level in the pill and the card', async () => {
    await open({
      work: {
        live_levels: [ESTIMATE('none_or_low')],
        live_monitor: monitorLease({ level: MONITOR('high'), now: LATER }),
      },
    });
    expect(pill()).toBe('Off course');
    expect(source()).toContain('Live monitor');
    await openSessionTechnicalTab('Evidence');
    expect(detail()).toMatch(/Haiku check of the latest turns/);
    expect(detail()).not.toMatch(/reads test and build results and file paths/);
    expect(document.querySelector('[data-next-live-reason-line]')?.textContent).toBe(
      'The latest turns wrote outside the saved folders.',
    );
  });

  it('does not say there is no model assessment under a level a model produced', async () => {
    await open({
      work: {
        live_levels: [ESTIMATE('none_or_low')],
        live_monitor: monitorLease({ level: MONITOR('none_or_low'), now: LATER }),
      },
    });
    expect(card()).not.toMatch(/No model assessment for this intent yet/);
  });

  it('still says it under the model-free estimate, where it is true', async () => {
    await open({
      work: {
        live_levels: [ESTIMATE('medium')],
        live_monitor: monitorLease({ level: null, now: LATER }),
      },
    });
    await openSessionTechnicalTab('Evidence');
    expect(textOf('[data-next-technical-evidence]')).toMatch(
      /No model assessment for this intent yet/,
    );
  });

  it('shows the estimate, labelled as the estimate, while no check has completed', async () => {
    await open({
      work: {
        live_levels: [ESTIMATE('medium')],
        live_monitor: monitorLease({ level: null, now: LATER }),
      },
    });
    expect(pill()).toBe('Slightly off course');
    expect(source()).toMatch(/^Live estimate/);
    expect(source()).toMatch(/reads test and build results and file paths/);
    expect(document.querySelector('[data-next-live-reason-line]')).toBeNull();
    await openSessionTechnicalTab('Evidence');
    expect(detail()).toContain(
      'Live estimate: reads test and build results and file paths, not what your goal says. Files written by shell commands, such as a build, are not seen.',
    );
  });

  it('turns the switch off, and draws nothing live, when the server says the lease is off', async () => {
    await open({
      work: {
        live_levels: [ESTIMATE('medium')],
        live_monitor: monitorLease({ on: false, level: MONITOR('extreme'), now: LATER }),
      },
    });
    expect(pill()).toBeNull();
    expect(document.querySelector('[data-next-drift-level]')).toBeNull();
  });

  it('shows nothing live while the switch is off, whatever the server holds', async () => {
    await open({
      on: false,
      work: {
        live_levels: [ESTIMATE('medium')],
        live_monitor: monitorLease({ level: MONITOR('high'), now: LATER }),
      },
    });
    expect(pill()).toBeNull();
    expect(document.querySelector('[data-next-drift-level]')).toBeNull();
  });

  it('is outranked by an analysis reading, which keeps the pill and the card', async () => {
    await open({
      reading: true,
      facts: FAILED,
      work: {
        live_levels: [ESTIMATE('none_or_low')],
        analysis_levels: [ANALYSIS('medium')],
        live_monitor: monitorLease({ level: MONITOR('extreme'), now: LATER }),
      },
    });
    expect(pill()).toBe('Slightly off course');
    expect(source()).not.toMatch(/Live monitor/);
  });

  it('says it is too early when the Live monitor completed a check without enough evidence', async () => {
    await open({
      work: {
        live_levels: [ESTIMATE('none_or_low')],
        live_monitor: monitorLease({ level: MONITOR('not_enough'), now: LATER }),
      },
    });
    expect(pill()).toBeNull();
    const answer = textOf('[data-next-progress-absence]');
    expect(answer).toMatch(/^Too early to tell/);
    expect(answer).toContain('The Live monitor had too little recorded work to check progress.');
  });
});

describe('the estimate after the monitor ends', () => {
  /* Owner ruling: the model-free estimate stays as the fallback when the check is paused or capped. An end the
     reader asked for, or that follows the session or the reader going away, shows nothing live, as an off
     switch always did. */
  async function endedBy(reason: string) {
    let gone = false;
    const page = mountDrift({
      facts: FACTS,
      routes: {
        '/api/project-context': contextRoute(FACTS, { live_levels: [ESTIMATE('medium')] }),
        '/api/live-monitor': () =>
          gone
            ? json(
                {
                  ok: false,
                  reason: 'not-monitoring',
                  state: monitorLease({ on: false, last_end: { reason, at: 1300 }, now: 9000 }),
                },
                200,
              )
            : json({ ok: true, reason: '', state: monitorLease() }),
      },
    });
    await page.settle();
    await act(async () => {
      liveMonitorFor(page.shell).update('claude:s1', { wanted: true });
    });
    await page.settle();
    expect(pill()).toBe('Slightly off course');
    gone = true;
    await page.advance(20_000);
    await openSessionTechnicalTab('AI use and privacy');
    expect(
      document
        .querySelector('[data-next-cockpit-action="live-monitor"]')
        ?.getAttribute('aria-checked'),
    ).toBe('false');
    return page;
  }

  it.each(['cap', 'paused'])('keeps the estimate after %s', async (reason) => {
    await endedBy(reason);
    expect(pill()).toBe('Slightly off course');
    expect(source()).toMatch(/^Live estimate/);
  });

  it('names the switch a reader can use to resume AI after the monitor stops', async () => {
    const page = await endedBy('paused');
    await page.poll(driftBoard({ payload: { reading: { ...POLICY, off: true, consent: false } } }));
    await page.settle();
    const resume = screen.getByRole('switch', { name: 'Resume AI use' });
    expect(resume).toBeVisible();
    expect(textOf('[data-next-live-note]')).toBe(
      'Live monitor turned off: model calls are paused. Resume AI use, then turn it on again.',
    );
  });

  it.each(['declined', 'unanswered', 'left', 'ended'])(
    'shows nothing live after %s',
    async (reason) => {
      await endedBy(reason);
      expect(pill()).toBeNull();
    },
  );

  it('stops showing it when the reader leaves, and when they press the switch on again it is theirs to turn off', async () => {
    const page = await endedBy('cap');
    await page.go('#n=intent');
    await page.go(SESSION_HASH);
    expect(pill()).toBeNull();
  });
});

it.each([
  [true, ['no-passing-check']],
  [true, ['intent-names-no-folder', 'no-passing-check']],
  [false, ['no-passing-check', 'scan-incomplete']],
  [false, ['no-passing-check', 'unknown']],
  [false, []],
] as const)(
  'offers the reader a first check only for a missing pass (%s, %j)',
  async (only, reasons) => {
    await open({ work: { live_levels: [{ ...ESTIMATE('not_enough'), reasons }] } });
    const answer = textOf('[data-next-progress-absence]');
    expect(answer).toContain(only ? 'Not checked yet' : 'Too early to tell');
    if (only) {
      expect(answer).toContain('Check progress');
      expect(answer).not.toContain('too little work');
    }
  },
);

it.each([
  [{ reason: 'daily-cap', retry_at: 2000 }, /Daily check limit reached.*again at .*:.*33/],
  [{ off: true, reason: 'model-calls-paused' }, /Resume AI use/],
  [{ reason: 'run-disabled' }, /Model calls are off for this run/],
] as const)('shows the reader why the first check cannot run for %j', async (policy, why) => {
  await open({
    policy,
    facts: [],
    work: { live_levels: [{ ...ESTIMATE('not_enough'), reasons: ['no-passing-check'] }] },
  });
  const answer = textOf('[data-next-progress-absence]');
  expect(answer).toContain('Not checked yet');
  expect(answer).toMatch(why);
  expect(answer).not.toContain('Check progress to read');
});
