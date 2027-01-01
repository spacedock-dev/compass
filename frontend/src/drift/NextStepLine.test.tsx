import goalSteps from '../../test/fixtures/goal-steps.json';
import { openSessionTechnicalTab } from '../../test/sessionTechnical';
import { within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { check, contextRoute, fact, mountDrift, press, textOf } from './testing';
import { eachCase } from '../../test/cases';

/* The next step under every Can't tell the card draws, and the control that does it. The words and the control
   are the owner's ruling of 2026-12-01 (one plain step per reason, chosen by Compass); the enumeration of
   every reason is `nextStep.test.ts`, and this drives the ones the card and a line draw. */

const CANT_TELL = {
  result: 'not verifiable from available evidence',
  cites: [],
  detail: '',
  clause: 'Ship the queue',
};
const COVERED = {
  tail_truncated: false,
  tail_start: null,
  unlisted: 0,
  unread_checks: 0,
  goal_source: 'typed',
};
const ASSESSMENT = {
  revision_read: 3,
  revision_read_at: 990,
  window_start: 100,
  read_at: 1000,
  evidence_through: 1000,
  goal_source: 'typed',
  scope: 'final',
  coverage: COVERED,
  criteria: {
    goal: CANT_TELL,
    line_1: { ...CANT_TELL, clause: 'Tests pass' },
  },
};
const FACTS = [check('c1', 500, 'failed', { result_source: 'failed flag' })];

function reading(extra: Record<string, unknown> = {}, store: Record<string, unknown> = {}) {
  const { assessment, ...session } = extra as { assessment?: Record<string, unknown> };
  return mountDrift({
    session: {
      annotation_assessment: { ...ASSESSMENT, ...assessment },
      annotation_window_start: 100,
      ...session,
    },
    facts: FACTS,
    store,
  });
}

const card = () =>
  document.querySelector<HTMLElement>('[data-next-progress-answer]') as HTMLElement;
const step = () => card().querySelector<HTMLElement>('[data-next-step-line]');
const controlOf = () => step()?.getAttribute('data-next-step-control');
const stepText = () => (step()?.querySelector('p')?.textContent ?? '').replace(/\s+/g, ' ').trim();
const open = async (page: { settle: () => Promise<void> }) => {
  await page.settle();
  await page.settle();
};

describe('Can’t tell says its next step', () => {
  it('under a check that found nothing and no check shows it: run one, then press', async () => {
    await open(reading());
    expect(textOf('[data-next-progress-absence]')).toContain("Can't tell");
    expect(stepText()).toBe(
      'Next step · Run a check that shows your goal is done (a test, lint or build), then check progress again.',
    );
    expect(controlOf()).toBe('check-progress');
    expect(within(step() as HTMLElement).getByRole('button').textContent).toBe(
      'Go to Check progress',
    );
  });

  it('names a goal that is only an excerpt of the prompt, and opens the goal editor', async () => {
    const page = reading({
      assessment: { coverage: { ...COVERED, goal_source: 'excerpt' } },
    });
    await open(page);
    expect(stepText()).toMatch(/^Next step · Edit the goal to say what done looks like/);
    expect(stepText()).toMatch(/only an excerpt of the first prompt/);
    expect(controlOf()).toBe('goal-editor');
    await press(within(step() as HTMLElement).getByRole('button', { name: 'Edit goal' }));
    await page.settle();
    expect(document.activeElement?.tagName).toBe('TEXTAREA');
  });

  it('asks for a line when no done line was saved, and adds one', async () => {
    const page = reading({}, { lines: [] });
    await open(page);
    expect(stepText()).toBe(
      'Next step · On the Compass board, add a line that says what done looks like, then check progress again.',
    );
    expect(controlOf()).toBe('add-line');
    await press(within(step() as HTMLElement).getByRole('button', { name: 'Add a line' }));
    await page.settle();
    expect(document.activeElement?.tagName).toBe('TEXTAREA');
  });

  it('says how much of the record was read when it was cut short, and links Settings', async () => {
    await open(
      reading({
        assessment: { coverage: { ...COVERED, tail_truncated: true, unread_checks: 2 } },
      }),
    );
    expect(textOf('[data-next-progress-absence]')).toMatch(/2 checks had no room in the reading/);
    expect(stepText()).toMatch(/^Next step · Raise the Prompt size limit in Settings/);
    expect(stepText()).toMatch(/uses more of your AI allowance/);
    expect(controlOf()).toBe('prompt-size');
    const link = within(step() as HTMLElement).getByRole('link', { name: 'Open Settings' });
    expect(link.getAttribute('href')).toBe('#n=settings');
  });

  it('under a goal too vague to check: reword it, and open the editor', async () => {
    await open(
      reading({
        assessment: {
          criteria: {
            goal: {
              result: 'goal too vague to analyze against',
              cites: [],
              detail: '',
              clause: 'Ship the queue',
            },
          },
        },
      }),
    );
    expect(textOf('[data-next-progress-absence]')).toContain('Goal too vague to check');
    expect(controlOf()).toBe('goal-editor');
  });
});

describe('a withheld check says its next step by the reason', () => {
  const withheld = (token: string, sentence: string) =>
    reading({
      annotation_reading_withheld: sentence,
      annotation_reading_withheld_reason: token,
      annotation_reading_withheld_at: 1100,
    });

  it('too large for one check: lower the Prompt size limit', async () => {
    await open(
      withheld(
        'context-limit',
        'This session is too large for Claude Code to read in one check. The check was counted and nothing was saved. Lower the Prompt size limit in Settings, then press Check progress again.',
      ),
    );
    expect(textOf('[data-next-progress-absence]')).toContain(
      'The latest progress check did not produce a reading.',
    );
    expect(stepText()).toBe(
      'Next step · Lower the Prompt size limit in Settings so the session fits in one check, then check progress again.',
    );
    expect(controlOf()).toBe('prompt-size');
  });

  it('any other failure: try again, with the press', async () => {
    await open(
      withheld('claude-failed', 'The progress check failed: Claude Code returned an error.'),
    );
    expect(stepText()).toBe('Next step · Check progress again to try once more.');
    expect(controlOf()).toBe('check-progress');
  });

  it('a login failure names the sign-in, then the press', async () => {
    await open(
      withheld(
        'claude-not-logged-in',
        'The progress check failed: Claude Code is not signed in on this machine.',
      ),
    );
    expect(stepText()).toBe(
      'Next step · Sign in to Claude Code on this machine, then check progress again.',
    );
    expect(controlOf()).toBe('check-progress');
  });

  it('a reason this build never heard of is still a step to try again', async () => {
    await open(withheld('a-new-reason', 'The progress check failed.'));
    expect(stepText()).toBe('Next step · Check progress again to try once more.');
  });
});

describe('a later direction that is unsettled', () => {
  const later = fact('d1', 995, { summary: 'Also do the docs' });
  const session = {
    annotation_goal_saved_at: 500,
    annotation_at: 500,
    annotation_assessment: { ...ASSESSMENT, scope: 'final' },
  };
  const row = {
    harness: 'claude',
    sid: 's1',
    revision_read: 3,
    read_at: 1000,
    computed_at: 1000,
    level: 'not_enough',
    reasons: ['later-direction'],
    cites: [],
  };
  const withRow = (facts: unknown[]) =>
    mountDrift({
      session,
      facts,
      routes: { '/api/project-context': contextRoute(facts, { analysis_levels: [row] }) },
    });

  it('points at the question and focuses it', async () => {
    await open(withRow([...FACTS, later]));
    expect(document.querySelector('[data-next-cockpit-direction-question]')).not.toBeNull();
    expect(textOf('[data-next-progress-absence]')).toContain(
      'A later direction of yours is unsettled.',
    );
    expect(stepText()).toBe(
      'Next step · Settle the direction on the Compass board, then check progress again.',
    );
    expect(controlOf()).toBe('direction');
    await press(within(step() as HTMLElement).getByRole('button', { name: 'Go to the question' }));
    expect(
      document.activeElement?.closest('[data-next-cockpit-direction-question]'),
    ).not.toBeNull();
  });

  it('lets the reader check again without assuming a missing question was answered', async () => {
    await open(withRow(FACTS));
    expect(document.querySelector('[data-next-cockpit-direction-question]')).toBeNull();
    expect(stepText()).toBe(
      'Next step · Check progress again to see whether the later direction still matters.',
    );
    expect(controlOf()).toBe('check-progress');
  });
});

describe('each Can’t tell line says its own next step', () => {
  it('under a line with no reason of its own: run a check, with the press left to the card', async () => {
    await open(reading());
    await openSessionTechnicalTab('Evidence');
    const row = document.querySelector('[data-next-result-row="line_1"]') as HTMLElement;
    const line = row.querySelector<HTMLElement>('[data-next-step-line]');
    expect(line?.textContent).toContain(
      'Next step · Run a check that shows this line is done (a test, lint or build), then check progress again.',
    );
    expect(line?.getAttribute('data-next-step-control')).toBe('none');
  });

  it('under a line the reading withdrew for a reason: that reason’s step', async () => {
    await open(
      reading({
        assessment: {
          criteria: {
            goal: CANT_TELL,
            line_1: { ...CANT_TELL, clause: 'Tests pass', why: 'checks-not-read' },
          },
        },
      }),
    );
    await openSessionTechnicalTab('Evidence');
    const row = document.querySelector('[data-next-result-row="line_1"]') as HTMLElement;
    const line = row.querySelector<HTMLElement>('[data-next-step-line]');
    expect(line?.textContent).toContain('Next step · Raise the Prompt size limit in Settings');
    expect(line?.getAttribute('data-next-step-control')).toBe('prompt-size');
  });
});

describe('a check withheld while AI use is paused', () => {
  it('offers Resume AI use, and nothing else', async () => {
    await open(
      mountDrift({
        session: {
          annotation_assessment: ASSESSMENT,
          annotation_reading_withheld: 'The long progress check stopped.',
          annotation_reading_withheld_reason: 'long-permission-changed',
          annotation_reading_withheld_at: 1100,
        },
        facts: FACTS,
        payload: {
          reading: {
            consent: true,
            off: true,
            reason: 'model-calls-paused',
            providers: { claude: true },
            words: { claude: true },
            tool_output: { claude: ['api'] },
            used: 1,
            limit: 100,
          },
        },
      }),
    );
    expect(stepText()).toBe('Next step · Resume AI use on the Compass board.');
    expect(controlOf()).toBe('resume-ai');
  });
});

describe('a harness whose work Compass cannot read', () => {
  it('says that nothing on this page changes it, and offers no control', async () => {
    await open(
      mountDrift({
        hash: '#n=session:alpha%2Fapp:antigravity:s1',
        session: { harness: 'antigravity' },
      }),
    );
    await openSessionTechnicalTab('Evidence');
    expect(textOf('[data-next-drift-limit]')).toContain("can't read work");
    const line = document
      .querySelector<HTMLElement>('[data-next-drift-limit]')
      ?.parentElement?.querySelector<HTMLElement>('[data-next-step-line]');
    expect(line?.textContent).toContain(
      'Next step · Nothing on this page changes it: this harness gives Compass no checks to read.',
    );
    expect(line?.getAttribute('data-next-step-control')).toBe('none');
  });
});

describe('the reason chooses the step, not the order the producer listed reasons in', () => {
  const rowOf = (reasons: string[]) => ({
    harness: 'claude',
    sid: 's1',
    revision_read: 3,
    read_at: 1000,
    computed_at: 1000,
    level: 'not_enough',
    reasons,
    cites: [],
  });
  const withReasons = (reasons: string[], coverage: Record<string, unknown> = COVERED) =>
    mountDrift({
      session: {
        annotation_assessment: { ...ASSESSMENT, coverage },
      },
      facts: FACTS,
      routes: {
        '/api/project-context': contextRoute(FACTS, { analysis_levels: [rowOf(reasons)] }),
      },
    });

  it('R2: a note that only limits where files were placed does not stand in for the blocker', async () => {
    await open(withReasons(['entries-not-listed', 'command-after-pass']));
    expect(stepText()).toBe(
      'Next step · Run the check again so it covers the latest work, then check progress again.',
    );
  });

  it('R2: nor does a note that no folder was named', async () => {
    await open(withReasons(['intent-names-no-folder', 'no-passing-check']));
    expect(stepText()).toMatch(/^Next step · Run a check that shows your goal is done/);
  });

  it('R2: when the note is the only reason it is still said, as it is the whole answer', async () => {
    await open(withReasons(['entries-not-listed']));
    expect(stepText()).toMatch(/^Next step · Nothing on this page changes it/);
  });

  it('R2: raising the Prompt size limit is offered only when checks did not fit', async () => {
    await open(withReasons([], { ...COVERED, unlisted: 3 }));
    expect(textOf('[data-next-progress-absence]')).toMatch(/3 passes or writes/);
    expect(stepText()).not.toMatch(/Prompt size limit/);
    expect(controlOf()).not.toBe('prompt-size');
    await open(withReasons([], { ...COVERED, tail_truncated: true, tail_start: null }));
    expect(controlOf()).not.toBe('prompt-size');
  });
});

describe('what the reader can verify without a recorded check', () => {
  const messages = ['m1', 'm2', 'm3'].map((id, i) =>
    fact(id, 400 + i, { type: 'agent_message', by: 'agent' }),
  );
  const zero = {
    harness: 'claude',
    sid: 's1',
    window_start: 100,
    window_written_paths: 1,
    written_paths: 1,
    check_runs: 0,
    background: 0,
    passed: 0,
    failed: 0,
    not_recorded: 0,
    ci_passed: 0,
    ci_failed: 0,
    ci_not_recorded: 0,
    subagent_transcripts: 0,
    subagent_transcripts_unread: 0,
  };
  const HEAD = 'a'.repeat(40);
  const record = (over: Record<string, unknown> = {}) => ({
    read_at: 1_000,
    error: '',
    source: 'goal',
    repository: 'acme/widgets',
    number: 12,
    head: HEAD,
    session_head: HEAD,
    head_matches: true,
    required_only: false,
    not_counted: 0,
    counts: { pass: 2, fail: 0, pending: 0, skipping: 1, cancel: 0 },
    caution: false,
    checks: [{ name: 'lint', bucket: 'pass', completed_at: 900 }],
    ...over,
  });
  const show = async (
    cites: string[],
    reasons = ['line-not-shown-by-a-check'],
    lines: string[] = [],
    scope = 'final',
    {
      views = [] as unknown[],
      scan = zero as Record<string, unknown> | null,
      extra = [] as readonly ReturnType<typeof fact>[],
      assessment = {},
      session = {},
      goal = {},
    } = {},
  ) => {
    const criteria = {
      goal: { ...CANT_TELL, result: 'consistent with the evidence read', cites, ...goal },
      ...(lines.length ? { line_1: CANT_TELL } : {}),
    };
    await open(
      mountDrift({
        store: { lines },
        session: {
          state: 'idle',
          annotation_window_start: 100,
          annotation_assessment: { ...ASSESSMENT, scope, criteria, ...assessment },
          ...session,
        },
        routes: {
          '/api/project-context': contextRoute([fact('u', 200), ...messages, ...extra], {
            drift_views: views,
            tool_reports: scan ? [scan] : [],
            analysis_levels: [
              {
                harness: 'claude',
                sid: 's1',
                revision_read: 3,
                read_at: 1000,
                computed_at: 1000,
                level: 'not_enough',
                reasons,
                cites: [],
              },
            ],
          }),
        },
      }),
    );
  };
  it(
    'keeps advice for another session or revision off the reader’s current goal',
    eachCase(
      [
        { sid: 's2', revision: 3 },
        { sid: 's1', revision: 3, harness: 'codex' },
        { sid: 's1', revision: 2 },
      ],
      async (identity) => {
        await show([], undefined, [], 'final', {
          views: [{ harness: 'claude', ...identity, check_step: 'nameResult' }],
          goal: { result: CANT_TELL.result },
          extra: [check('test', 500, 'passed')],
        });
        expect(stepText()).toContain('Run a check that shows your goal');
      },
    ),
  );
  const current = { harness: 'claude', sid: 's1', revision: 3 };
  it(
    'shows the published action even when a reply alone would suggest editing',
    eachCase(
      [
        ['raisePrompt', 'Raise the Prompt size limit'],
        ['checkAgain', 'Next step · Check progress again.'],
        ['runCheck', 'Run a check that shows your goal'],
      ],
      async (check_step, words) => {
        await show(['m1'], undefined, [], 'final', {
          views: [null, 42, [], { ...current, check_step }],
          extra: [check('test', 500, 'passed')],
        });
        expect(stepText()).toContain(words);
      },
    ),
  );
  it('uses the published name-result action even when a check ran', async () => {
    await show([], undefined, [], 'final', {
      views: [{ ...current, check_step: 'nameResult' }],
      goal: { result: CANT_TELL.result },
      extra: [check('test', 500, 'passed')],
    });
    expect(stepText()).toContain('name a recorded result');
  });
  it(
    'keeps the request and reply advice for an unusable view',
    eachCase(
      [
        { check_step: 'fixCheck' },
        { check_step: 'unknown' },
        { check_step: {} },
        { check_step: 'checkAgain', state: 'unavailable' },
      ],
      async (view) => {
        await show(['u', 'm1'], undefined, [], 'final', {
          views: [{ ...current, ...view }],
          extra: [check('test', 500, 'passed')],
        });
        expect(stepText()).toContain('name a recorded result');
      },
    ),
  );
  const goalStepText: Record<string, string> = {
    raisePrompt: 'Raise the Prompt size limit',
    nameResult: 'name a recorded result',
    runCheck: 'Run a check that shows your goal',
    checkAgain: 'Next step · Check progress again.',
  };
  it(
    'gives the reader the step for each case with its published advice',
    eachCase(
      goalSteps.flatMap((row) => [true, false].map((published) => ({ ...row, published }))),
      async ({ cites, passed, step, unread, published, scan }) => {
        await show(cites, undefined, [], 'final', {
          views: published ? [{ ...current, check_step: step }] : [],
          assessment: { coverage: { ...COVERED, unread_checks: unread ?? 0 } },
          goal: cites.length ? {} : { result: CANT_TELL.result },
          scan: { ...zero, passed, check_runs: passed, ...scan },
          extra: passed
            ? [
                fact('old', 50, { type: 'agent_message', by: 'agent' }),
                check('test', 500, 'passed'),
                check('cmd', 501, 'passed', { subject: 'command' }),
                check('file', 502, 'passed', { subject: 'command', created_artifact: true }),
              ]
            : [],
        });
        expect(stepText()).toContain(goalStepText[step]);
        expect(card().textContent?.includes('only the agent’s messages')).toBe(
          cites.join() === 'm1',
        );
      },
    ),
  );
  it('tells the reader when only the agent’s messages support the whole goal', async () => {
    await show(['m1', 'm2', 'm3']);
    expect(card().textContent).toContain(
      'Compass’s reader thought your goal looked done. It cited only the agent’s messages, so Compass couldn’t verify the result.',
    );
    expect(stepText()).toContain('a created issue, a merged pull request or a file');
    expect(controlOf()).toBe('goal-editor');
    await openSessionTechnicalTab('Evidence');
    expect(document.body.textContent).not.toMatch(/test, lint or build|that part of your goal/);
  });
  it(
    'keeps the reader’s evidence claim narrow for each kind of citation',
    eachCase(
      [
        ['mixed', ['m1', 'u']],
        ['missing', ['m1', 'gone']],
        ['empty', []],
      ] as const,
      async (_, ids) => {
        await show([...ids]);
        expect(card().textContent).not.toContain('only the agent’s messages');
        expect(stepText()).toContain('recorded result');
      },
    ),
  );
  it('gives the reader no test advice on a saved line without checks', async () => {
    await show(['m1'], undefined, ['Ship it']);
    expect(stepText()).toContain('recorded result');
    expect(card().textContent).not.toContain('only the agent’s messages');
    await openSessionTechnicalTab('Evidence');
    expect(document.body.textContent).not.toContain('test, lint or build');
  });
  it('does not tell the reader only messages blocked a level with another blocker', async () => {
    await show(['m1'], ['line-not-shown-by-a-check', 'scan-incomplete']);
    expect(card().textContent).not.toContain('only the agent’s messages');
  });
  const run = 'Run a check that shows this line';
  const neutral = 'Check progress again.';
  const unknownGoal = { result: CANT_TELL.result };
  it(
    'gives readers the same advice on card and line',
    eachCase(
      [
        ['local', { extra: [check('c', 500, 'passed')] }, run],
        [
          'CI command',
          {
            extra: [
              fact('ci', 500, { type: 'tool_report', subject: 'ci_command', result: 'passed' }),
            ],
          },
          run,
        ],
        ['CI error', { assessment: { ci: record({ error: 'gh-failed' }) } }, 'recorded result'],
        ['empty CI', { assessment: { ci: record({ checks: [] }) } }, 'recorded result'],
        [
          'merged CI',
          {
            assessment: {
              ci: record({ head_matches: false, merged_in: true, session_head: 'b'.repeat(40) }),
            },
          },
          run,
        ],
        ['partial scan', { scan: { ...zero, reads_from: 100 } }, neutral],
        ['unread helpers', { scan: { ...zero, subagent_transcripts_unread: 1 } }, neutral],
        ['missing count', { scan: { ...zero, passed: null } }, neutral],
        ['session CI', { assessment: { ci: record() } }, run],
        ['aggregate', { scan: { ...zero, ci_not_recorded: 1 } }, run],
        ['zero', {}, 'recorded result'],
        [
          'other commit',
          { assessment: { ci: record({ head_matches: false, session_head: 'b'.repeat(40) }) } },
          'recorded result',
        ],
        ['missing', { scan: null }, neutral],
        ['incomplete', { scan: { ...zero, commands_unreadable: true } }, neutral],
        ['unread calls', { scan: { ...zero, unread_calls: 1 } }, neutral],
        [
          'checks cut',
          { assessment: { coverage: { ...COVERED, tail_truncated: true, unread_checks: 1 } } },
          'Prompt size limit',
        ],
        [
          'excerpt',
          { assessment: { coverage: { ...COVERED, goal_source: 'excerpt' } } },
          'excerpt',
        ],
        [
          'unroomed',
          { assessment: { coverage: { ...COVERED, goal_source: 'unroomed' } } },
          'excerpt',
        ],
      ] as const,
      async (_, options, words) => {
        await show(['m1'], undefined, ['Ship it'], 'final', options);
        expect(stepText()).toContain(words);
        await openSessionTechnicalTab('Evidence');
        expect(textOf('[data-next-result-row="line_1"] [data-next-step-line] p')).toContain(words);
      },
    ),
  );
  it('tells a reader with a recorded pass what would verify the whole goal', async () => {
    await show(['m1'], undefined, [], 'final', {
      goal: unknownGoal,
      extra: [check('c', 500, 'passed')],
    });
    expect(card().textContent).not.toContain('only the agent’s messages');
    expect(stepText()).toContain('Run a check that shows your goal');
    await openSessionTechnicalTab('Evidence');
    expect(textOf('[data-next-result-row="goal"] [data-next-step-line] p')).toContain(
      'Run a check that shows your goal',
    );
  });
  it('tells a reader how many files changed without a check', async () => {
    await show(['m1'], undefined, [], 'final', {
      goal: { ...unknownGoal, why: 'no-work-shown' },
      extra: [fact('w', 300, { type: 'tool_report', subject: 'write', summary: 'notes.md' })],
    });
    expect(card().textContent).toContain('The agent changed 1 file');
    expect(stepText()).toContain('recorded result');
  });
  const missed = { result: 'not reached at this stop', detail: 'Work remains.' };
  it(
    'gives a reader the next action after the last turn',
    eachCase(
      [
        [{ state: 'idle' }, 'Ask the agent to continue'],
        [{ state: 'needs_input' }, 'pending input'],
        [{ state: 'idle', ended_at: 1050 }, 'Review the result'],
      ] as const,
      async (session, words) => {
        await show(['m1'], ['outcome-not-reached'], [], 'last-turn', {
          session,
          goal: missed,
          views: words.startsWith('Ask') ? [{ ...current, check_step: 'continueSession' }] : [],
        });
        expect(stepText()).toContain(words);
        if (words !== 'Ask the agent to continue')
          expect(stepText()).not.toMatch(/Ask the agent to continue|Let the session/);
      },
    ),
  );
  it(
    'does not ask the reader to continue a session that has nothing to continue',
    eachCase(
      [
        ['working', { session: { state: 'working' } }],
        ['mid-flight', { assessment: { scope: 'mid-flight' } }],
        ['failed check', { extra: FACTS }],
        ['mixed', {}],
        [
          'newer failure',
          {
            session: {
              annotation_reading_withheld: 'The check failed.',
              annotation_reading_withheld_at: 1100,
              annotation_reading_withheld_reason: 'claude-failed',
            },
          },
        ],
      ] as const,
      async (name, options) => {
        await show(
          ['m1'],
          ['outcome-not-reached', ...(name === 'mixed' ? ['scan-incomplete'] : [])],
          [],
          'last-turn',
          { ...options, goal: missed },
        );
        expect(stepText()).not.toContain('Ask the agent to continue');
      },
    ),
  );
});
