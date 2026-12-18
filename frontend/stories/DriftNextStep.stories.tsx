import missingContext from '../test/fixtures/client-contract/context-focused-drift-missing-evidence.json';
import missingData from '../test/fixtures/client-contract/data-focused-drift-missing-evidence.json';
import { openSessionTechnicalTab } from './sessionTechnical';
import type { Meta, StoryObj } from '@storybook/react-vite';
import { expect, userEvent, waitFor, within } from 'storybook/test';
import { HARNESS_LIMIT } from '../src/drift/sentences';
import {
  analysisRow,
  DEPARTURE_READING,
  DriftScenario,
  fact,
  failedCheck,
  passedCheck,
  type Scenario,
} from './drift.scenario';

/* Every Can't tell says its reason and one plain next step, with the control that does it. The words are
   Compass's, chosen from the reading's own closed tokens, and no model writes them. `nextStep.test.ts`
   enumerates every reason; each story here asserts the exact words and the control for one cause the
   reader meets, and presses the control. */

const meta = {
  title: 'Drift/Every Can’t tell says a next step',
  component: DriftScenario,
} satisfies Meta<typeof DriftScenario>;
export default meta;
type Story = StoryObj<typeof meta>;

const scenario = (value: Scenario): Pick<Story, 'args'> => ({ args: { scenario: value } });

const PERSON = fact('u1', 200, { type: 'user_message', by: 'person:me', summary: 'Ship it' });
const LATER = fact('d1', 995, {
  type: 'user_message',
  by: 'person:me',
  summary: 'Also update the docs',
});
const FAILED = failedCheck('c1', 500);
const PASSED = passedCheck('c2', 600);
const FACTS = [PERSON, FAILED, PASSED];

const CANT_TELL = {
  result: 'not verifiable from available evidence',
  cites: [],
  detail: '',
  clause: 'Ship the queue',
};
const COVERED = DEPARTURE_READING.coverage;
const READ = (
  extra: { coverage?: Record<string, unknown>; criteria?: Record<string, unknown> } = {},
) => ({
  annotation_assessment: {
    ...DEPARTURE_READING,
    scope: 'final',
    coverage: COVERED,
    criteria: { goal: CANT_TELL, line_1: { ...CANT_TELL, clause: 'Tests pass' } },
    ...extra,
  },
  annotation_reading_count: 1,
});

const card = async (canvasElement: HTMLElement) =>
  within(canvasElement).findByRole('region', { name: 'Is it on track?' });

/* The step line inside the card's absence, with its words and the control it names. */
async function stepOf(canvasElement: HTMLElement): Promise<HTMLElement> {
  const progress = await card(canvasElement);
  return waitFor(() => {
    const line = progress.querySelector<HTMLElement>(
      '[data-next-progress-answer] [data-next-step-line]',
    );
    expect(line).not.toBeNull();
    return line as HTMLElement;
  });
}
const wordsOf = (line: HTMLElement) =>
  (line.querySelector('p')?.textContent ?? '').replace(/\s+/g, ' ').trim();

/* A later direction of yours is unsettled: the step points at the question and focuses it. */
export const ALaterDirectionPointsAtTheQuestion: Story = {
  ...scenario({
    session: READ(),
    facts: [...FACTS, LATER],
    work: {
      analysis_levels: [
        {
          ...analysisRow('claude', 'not_enough'),
          reasons: ['later-direction'],
          cites: [],
          evidence: 'direction',
        },
      ],
    },
  }),
  play: async ({ canvasElement }) => {
    const progress = await card(canvasElement);
    const line = await stepOf(canvasElement);
    await expect(
      within(progress).getAllByText(/A later direction of yours is unsettled\./)[0],
    ).toBeVisible();
    await expect(wordsOf(line)).toBe(
      'Next step · Settle the direction on the Compass board, then check progress again.',
    );
    await expect(line).toHaveAttribute('data-next-step-control', 'direction');
    await userEvent.click(within(line).getByRole('button', { name: 'Go to the question' }));
    await waitFor(() =>
      expect(
        document.activeElement?.closest('[data-next-cockpit-direction-question]'),
      ).not.toBeNull(),
    );
  },
};

/* An older question can leave the window without an answer. */
export const AMissingDirectionOffersAnotherCheck: Story = {
  ...scenario({
    session: READ(),
    facts: FACTS,
    work: {
      analysis_levels: [
        {
          ...analysisRow('claude', 'not_enough'),
          reasons: ['later-direction'],
          cites: [],
          evidence: 'direction',
        },
      ],
    },
  }),
  play: async ({ canvasElement }) => {
    const line = await stepOf(canvasElement);
    await expect(wordsOf(line)).toBe(
      'Next step · Check progress again to see whether the later direction still matters.',
    );
    await expect(line).toHaveAttribute('data-next-step-control', 'check-progress');
    await userEvent.click(within(line).getByRole('button', { name: 'Go to Check progress' }));
    await waitFor(() =>
      expect(document.activeElement?.getAttribute('data-next-focus')).toMatch(
        /^reading-again-card:/,
      ),
    );
  },
};

/* "Not enough evidence", split by what the reading itself says was missing. */
/* No failed check: a failed one comes first (AFailedCheckComesBeforeAMissingDoneLine below). */
export const NoDoneLinesAsksForOne: Story = {
  ...scenario({ session: { ...READ(), annotation_line_1: '' }, facts: [PERSON, PASSED] }),
  play: async ({ canvasElement }) => {
    const line = await stepOf(canvasElement);
    await expect(wordsOf(line)).toBe(
      'Next step · On the Compass board, add a line that says what done looks like, then check progress again.',
    );
    await expect(line).toHaveAttribute('data-next-step-control', 'add-line');
    await userEvent.click(within(line).getByRole('button', { name: 'Add a line' }));
    await waitFor(() => expect(document.activeElement?.tagName).toBe('TEXTAREA'));
  },
};

/* A goal with no done line whose check failed: fixing the failure comes first, and once the check passes the
   card asks for a done line again. */
export const AFailedCheckComesBeforeAMissingDoneLine: Story = {
  ...scenario({ session: { ...READ(), annotation_line_1: '' }, facts: [PERSON, FAILED] }),
  play: async ({ canvasElement }) => {
    const line = await stepOf(canvasElement);
    await expect(wordsOf(line)).toBe(
      'Next step · Fix the failing check and run it again, then check progress again.',
    );
    await expect(line).toHaveAttribute('data-next-step-control', 'check-progress');
  },
};

export const AGoalThatIsOnlyAnExcerptAsksForTheRealGoal: Story = {
  ...scenario({
    session: READ({ coverage: { ...COVERED, goal_source: 'excerpt' } }),
    facts: FACTS,
  }),
  play: async ({ canvasElement }) => {
    const line = await stepOf(canvasElement);
    await expect(wordsOf(line)).toBe(
      'Next step · Edit the goal to say what done looks like, then check progress again. The saved goal is only an excerpt of the first prompt.',
    );
    await expect(line).toHaveAttribute('data-next-step-control', 'goal-editor');
    await userEvent.click(within(line).getByRole('button', { name: 'Edit goal' }));
    await waitFor(() => expect(document.activeElement?.tagName).toBe('TEXTAREA'));
  },
};

export const ARecordReadCutShortSaysSoAndLinksSettings: Story = {
  ...scenario({
    session: READ({ coverage: { ...COVERED, tail_truncated: true, unread_checks: 2 } }),
    facts: FACTS,
  }),
  play: async ({ canvasElement }) => {
    const progress = await card(canvasElement);
    const line = await stepOf(canvasElement);
    await expect(within(progress).getByText(/2 checks had no room in the reading/)).toBeVisible();
    await expect(wordsOf(line)).toBe(
      'Next step · Raise the Prompt size limit in Settings so the check reads more of the record, then check progress again. A larger check uses more of your AI allowance.',
    );
    await expect(line).toHaveAttribute('data-next-step-control', 'prompt-size');
    await expect(within(line).getByRole('link', { name: 'Open Settings' })).toHaveAttribute(
      'href',
      '#n=settings',
    );
  },
};

export const NoCheckShownAsksForOne: Story = {
  ...scenario({ session: READ(), facts: [PERSON, PASSED] }),
  play: async ({ canvasElement }) => {
    const line = await stepOf(canvasElement);
    await expect(wordsOf(line)).toBe(
      'Next step · Run a check that shows your goal is done (a test, lint or build), then check progress again.',
    );
    await expect(line).toHaveAttribute('data-next-step-control', 'check-progress');
    await expect(within(line).getByRole('button', { name: 'Go to Check progress' })).toBeVisible();
  },
};

/* A check failed after your message and never passed again: the card and every Can't tell line say to fix
   it, not to run some other check. */
export const AFailedCheckSaysToFixIt: Story = {
  ...scenario({ session: READ(), facts: FACTS }),
  play: async ({ canvasElement }) => {
    const fix = 'Next step · Fix the failing check and run it again, then check progress again.';
    const line = await stepOf(canvasElement);
    await expect(wordsOf(line)).toBe(fix);
    await expect(line).toHaveAttribute('data-next-step-control', 'check-progress');
    await openSessionTechnicalTab('Evidence');
    const rows = await waitFor(() => {
      const found = [...document.querySelectorAll<HTMLElement>('[data-next-result-row]')].filter(
        (row) => row.querySelector('[data-next-step-line]'),
      );
      expect(found).not.toHaveLength(0);
      return found;
    });
    for (const row of rows) {
      await expect(wordsOf(row.querySelector('[data-next-step-line]') as HTMLElement)).toBe(fix);
    }
  },
};

/* A goal too vague to check: reword it, and Edit goal opens the editor. */
export const AGoalTooVagueOpensTheEditor: Story = {
  ...scenario({
    session: READ({
      criteria: {
        goal: { ...CANT_TELL, result: 'goal too vague to analyze against' },
        line_1: { ...CANT_TELL, clause: 'Tests pass' },
      },
    }),
    facts: FACTS,
  }),
  play: async ({ canvasElement }) => {
    const progress = await card(canvasElement);
    await expect(await within(progress).findByText('Goal too vague to check')).toBeVisible();
    const line = await stepOf(canvasElement);
    await expect(wordsOf(line)).toBe(
      'Next step · Edit the goal to say what should be true when the work is done, then check progress again.',
    );
    await expect(line).toHaveAttribute('data-next-step-control', 'goal-editor');
    await userEvent.click(within(line).getByRole('button', { name: 'Edit goal' }));
    await waitFor(() => expect(document.activeElement?.tagName).toBe('TEXTAREA'));
  },
};

/* A check that was withheld, by the closed reason the store keeps. */
export const ATooLargeCheckSaysToLowerThePromptSizeLimit: Story = {
  ...scenario({
    session: {
      annotation_reading_withheld:
        'This session is too large for Claude Code to read in one check. The check was counted and nothing was saved. Lower the Prompt size limit in Settings, then press Check progress again.',
      annotation_reading_withheld_reason: 'context-limit',
      annotation_reading_withheld_at: 1100,
    },
    facts: FACTS,
  }),
  play: async ({ canvasElement }) => {
    const progress = await card(canvasElement);
    await expect(
      await within(progress).findByText(/The latest progress check did not produce a reading\./),
    ).toBeVisible();
    const line = await stepOf(canvasElement);
    await expect(wordsOf(line)).toBe(
      'Next step · Lower the Prompt size limit in Settings so the session fits in one check, then check progress again.',
    );
    await expect(line).toHaveAttribute('data-next-step-control', 'prompt-size');
    await expect(within(line).getByRole('link', { name: 'Open Settings' })).toBeVisible();
  },
};

export const APausedCheckPointsToTheBoard: Story = {
  ...scenario({
    session: {
      annotation_reading_withheld: 'The progress check failed.',
      annotation_reading_withheld_reason: 'claude-failed',
      annotation_reading_withheld_at: 1100,
    },
    payload: { reading: { off: true, reason: 'model-calls-paused' } },
    facts: FACTS,
  }),
  play: async ({ canvasElement }) => {
    const line = await stepOf(canvasElement);
    await expect(wordsOf(line)).toBe('Next step · Resume AI use on the Compass board.');
    await expect(line).toHaveAttribute('data-next-step-control', 'resume-ai');
  },
};

export const AFailedCheckSaysToTryAgain: Story = {
  ...scenario({
    session: {
      annotation_reading_withheld:
        'The progress check failed: Claude Code returned an error. Nothing was saved; press Check progress to try again.',
      annotation_reading_withheld_reason: 'claude-failed',
      annotation_reading_withheld_at: 1100,
    },
    facts: FACTS,
  }),
  play: async ({ canvasElement }) => {
    const line = await stepOf(canvasElement);
    await expect(wordsOf(line)).toBe('Next step · Check progress again to try once more.');
    await expect(line).toHaveAttribute('data-next-step-control', 'check-progress');
  },
};

/* A harness that records no checks has nothing the reader can do, so the step says so and names no control. */
export const AHarnessThatRecordsNoChecksSaysNothingHelps: Story = {
  ...scenario({
    harness: 'antigravity',
    facts: [fact('u1', 200, { type: 'user_message', by: 'person:me' }, 'antigravity')],
  }),
  play: async ({ canvasElement }) => {
    const progress = await card(canvasElement);
    await expect(await within(progress).findByText('Not checked yet')).toBeVisible();
    const evidence = await openSessionTechnicalTab('Evidence', canvasElement);
    const limit = await evidence.findByText(HARNESS_LIMIT);
    const line = limit.parentElement?.querySelector<HTMLElement>('[data-next-step-line]');
    await expect(line).not.toBeNull();
    await expect(wordsOf(line as HTMLElement)).toBe(
      'Next step · Nothing on this page changes it: this harness gives Compass no checks to read.',
    );
    await expect(line).toHaveAttribute('data-next-step-control', 'none');
  },
};

const messages = ['m1', 'm2', 'm3'].map((id, i) =>
  fact(id, 400 + i, { type: 'agent_message', by: 'agent' }),
);
const zero = {
  tool_reports: [
    {
      harness: 'claude',
      sid: 's1',
      window_start: 100,
      check_runs: 0,
      background: 0,
      passed: 0,
      failed: 0,
      not_recorded: 0,
      ci_passed: 0,
      ci_failed: 0,
      ci_not_recorded: 0,
    },
  ],
};
const goalOnly = (cites: string[], reason = 'line-not-shown-by-a-check') => ({
  session: {
    ...READ({
      criteria: { goal: { ...CANT_TELL, result: 'consistent with the evidence read', cites } },
    }),
    annotation_line_1: '',
  },
  facts: [PERSON, ...messages],
  work: {
    ...zero,
    analysis_levels: [{ ...analysisRow('claude', 'not_enough'), reasons: [reason], cites: [] }],
  },
});
export const OnlyAgentMessagesSupportTheGoal: Story = {
  ...scenario(goalOnly(['m1', 'm2', 'm3'])),
  play: async ({ canvasElement }) => {
    const line = await stepOf(canvasElement);
    await expect(await card(canvasElement)).toHaveTextContent(
      'Compass’s reader thought your goal looked done. It cited only the agent’s messages, so Compass couldn’t verify the result.',
    );
    await expect(line).toHaveTextContent('a created issue, a merged pull request or a file');
    await userEvent.click(within(line).getByRole('button', { name: 'Edit goal' }));
    await waitFor(() => expect(document.activeElement?.tagName).toBe('TEXTAREA'));
  },
};
export const MixedSourcesDoNotProveTheGoal: Story = {
  ...scenario({
    ...goalOnly(['u1', 'm1']),
    facts: [PERSON, ...messages, PASSED],
    work: {
      ...goalOnly([]).work,
      drift_views: [{ harness: 'claude', sid: 's1', revision: 3, check_step: 'nameResult' }],
    },
  }),
  play: async ({ canvasElement }) => {
    await expect(await stepOf(canvasElement)).toHaveTextContent('name a recorded result');
    await expect(await card(canvasElement)).toHaveTextContent(
      'Compass could not verify a recorded result for your goal.',
    );
    await expect(await stepOf(canvasElement)).toHaveAttribute(
      'data-next-step-control',
      'goal-editor',
    );
  },
};
// The scenario router uses s1. Keep the recorded reading, scan and published advice together.
const missing = missingContext.response.body;
const focused = missing.sources.work;
export const UnverifiedGoalWithoutChecks: Story = {
  ...scenario({
    session: {
      ...missingData.response.body.sessions[0],
      sid: 's1',
      project: 'demo',
      project_key: '/demo',
    },
    facts: missing.semantic.facts.map((fact) => ({
      ...fact,
      source_session: { ...fact.source_session, sid: 's1' },
    })),
    work: {
      analysis_levels: focused.analysis_levels.map((row) => ({ ...row, sid: 's1' })),
      tool_reports: focused.tool_reports.map((row) => ({ ...row, sid: 's1' })),
      drift_views: focused.drift_views.map((row) => ({ ...row, sid: 's1' })),
    },
  }),
  play: async ({ canvasElement }) => {
    const line = await stepOf(canvasElement);
    await expect(line).toHaveTextContent('name a recorded result');
    await expect(line).toHaveAttribute('data-next-step-control', 'goal-editor');
  },
};
const backgroundGoal = (checks: number) =>
  scenario({
    session: { ...READ({ criteria: { goal: CANT_TELL } }), annotation_line_1: '' },
    facts: [PERSON],
    work: {
      ...goalOnly([]).work,
      tool_reports: [{ ...zero.tool_reports[0], background: 1, background_checks: checks }],
    },
  });
export const WaitingForReviewInTheBackground: Story = {
  ...backgroundGoal(0),
  play: async ({ canvasElement }) => {
    await expect(await stepOf(canvasElement)).toHaveTextContent('name a recorded result');
  },
};
export const TestRunningInTheBackground: Story = {
  ...backgroundGoal(1),
  play: async ({ canvasElement }) => {
    await expect(await stepOf(canvasElement)).toHaveTextContent('Run a check that shows your goal');
  },
};
export const CodingGoalWithAPassedTest: Story = {
  ...scenario({
    session: { ...READ({ criteria: { goal: CANT_TELL } }), annotation_line_1: '' },
    facts: [PERSON, PASSED],
    work: {
      ...goalOnly([]).work,
      drift_views: [{ harness: 'claude', sid: 's1', revision: 3, check_step: 'runCheck' }],
    },
  }),
  play: async ({ canvasElement }) => {
    const line = await stepOf(canvasElement);
    await expect(line).toHaveTextContent('Run a check that shows your goal');
    await expect(line).toHaveAttribute('data-next-step-control', 'check-progress');
  },
};
export const NoRecordedChecksOnALine: Story = {
  ...scenario({ session: READ(), facts: [PERSON], work: zero }),
  play: async ({ canvasElement }) => {
    await expect(await stepOf(canvasElement)).toHaveTextContent('name a recorded result');
    const evidence = await openSessionTechnicalTab('Evidence', canvasElement);
    await expect(evidence.getAllByText(/name a recorded result/)[0]).toBeVisible();
    await expect(canvasElement).not.toHaveTextContent('test, lint or build');
  },
};
export const UnknownCheckCount: Story = {
  ...scenario({ session: READ(), facts: [PERSON] }),
  play: async ({ canvasElement }) => {
    await expect(await stepOf(canvasElement)).toHaveTextContent('Check progress again.');
  },
};
export const RecordedCiCommand: Story = {
  ...scenario({
    session: READ(),
    work: goalOnly([]).work,
    facts: [
      PERSON,
      fact('ci', 500, { type: 'tool_report', subject: 'ci_command', result: 'passed' }),
    ],
  }),
  play: async ({ canvasElement }) => {
    await expect(await stepOf(canvasElement)).toHaveTextContent('Run a check that shows this line');
  },
};
const idle = goalOnly(['m1'], 'outcome-not-reached');
function lastTurn(
  words: string,
  session: Record<string, unknown> = {},
  scope = 'last-turn',
  failed = false,
  mixed = false,
): Story {
  return {
    ...scenario({
      ...idle,
      facts: failed ? [...idle.facts, FAILED] : idle.facts,
      work: mixed
        ? {
            analysis_levels: [
              {
                ...analysisRow('claude', 'not_enough'),
                reasons: ['outcome-not-reached', 'scan-incomplete'],
                cites: [],
              },
            ],
          }
        : {
            ...idle.work,
            drift_views: words.startsWith('Ask')
              ? [{ harness: 'claude', sid: 's1', revision: 3, check_step: 'continueSession' }]
              : [],
          },
      session: {
        ...idle.session,
        state: 'idle',
        annotation_assessment: {
          ...idle.session.annotation_assessment,
          scope,
          criteria: {
            goal: {
              ...CANT_TELL,
              result: 'not reached at this stop',
              cites: ['m1'],
              detail: 'Work remains.',
            },
          },
        },
        ...session,
      },
    }),
    play: async ({ canvasElement }) => {
      const step = await stepOf(canvasElement);
      await expect(step).toHaveTextContent(words);
      if (words.startsWith('Ask'))
        await expect(canvasElement.textContent?.split(words)).toHaveLength(2);
      else await expect(step).not.toHaveTextContent('Ask the agent to continue');
    },
  };
}
export const WaitingAfterTheLastTurn = lastTurn('Ask the agent to continue');
export const ReaderWaitsWithoutServedAdvice = lastTurn('Let the session');
export const WaitingForInput = lastTurn('pending input', { state: 'needs_input' });
export const SessionEnded = lastTurn('Review the result', { ended_at: 1050 });
export const WorkingAgain = lastTurn('Let the session', { state: 'working' });
export const StillInFlight = lastTurn('Let the session', {}, 'mid-flight');
export const AnotherBlocker = lastTurn('Let the session', {}, 'last-turn', false, true);
export const FailedCheckAfterWork = lastTurn('Let the session', {}, 'last-turn', true);
export const NewerFailedPress = lastTurn('Check progress again', {
  annotation_reading_withheld: 'The check failed.',
  annotation_reading_withheld_at: 1100,
  annotation_reading_withheld_reason: 'claude-failed',
});

const resumed = (mode: 'working' | 'active' | 'older'): Story => ({
  args: WaitingAfterTheLastTurn.args,
  play: async ({ canvasElement, mount, args }) => {
    const board: NonNullable<Scenario['board']> = {};
    const initial = args.scenario;
    const session = { ...initial.session, active: false, state: 'idle' };
    await mount(<DriftScenario scenario={{ ...initial, board, session }} />);
    await waitFor(() =>
      expect(canvasElement.textContent?.split('Ask the agent to continue')).toHaveLength(2),
    );
    if (!board.refresh || !board.focused) throw new Error('Missing focused session controls');
    const first = board.focused();
    let started = false;
    let release: () => void = () => undefined;
    const held = new Promise<void>((resolve) => {
      release = resolve;
    });
    board.focusedReply = async (reply) => {
      started = true;
      await held;
      return mode === 'older' ? reply : new Response(null, { status: 503 });
    };
    const expectWork = async () => {
      const step = await stepOf(canvasElement);
      await expect(step).toHaveTextContent('Let the session do some more work');
      await expect(step).not.toHaveTextContent('Ask the agent to continue');
    };
    try {
      if (mode === 'older') {
        await board.refresh();
        await waitFor(() => expect(started).toBe(true));
      }
      if (mode === 'active') session.active = true;
      else session.state = 'working';
      await board.refresh();
      await waitFor(() => expect(started).toBe(true));
      if (mode !== 'active')
        await waitFor(() =>
          expect(canvasElement.querySelector('[data-next-session-status]')).toHaveTextContent(
            'Working',
          ),
        );
      if (mode !== 'older') await expectWork();
    } finally {
      release();
    }
    await waitFor(() => {
      expect(board.focused?.()).toBeDefined();
      expect(board.focused?.()).not.toBe(first);
    });
    await expect(board.focused()?.error?.kind).toBe(mode === 'older' ? undefined : 'http-error');
    await expectWork();
    delete board.focusedReply;
    session.active = false;
    session.state = 'idle';
    await board.refresh();
    await waitFor(() =>
      expect(canvasElement.textContent?.split('Ask the agent to continue')).toHaveLength(2),
    );
  },
});
export const ReaderWaitsForWorkingSessionThroughFailedRefresh = resumed('working');
export const ReaderWaitsWhenIdleSessionBecomesActive = resumed('active');
export const ReaderIgnoresLateAdviceFromBeforeWorkResumed = resumed('older');
