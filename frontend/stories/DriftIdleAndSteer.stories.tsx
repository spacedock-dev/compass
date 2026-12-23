import { openSessionTechnicalTab } from './sessionTechnical';
import type { Meta, StoryObj } from '@storybook/react-vite';
import { expect, userEvent, waitFor, within } from 'storybook/test';
import { clock, datedClock } from '../src/observed/values';
import { readerUtcOffset } from '../src/drift/correction';
import { SCOPE_TEXT_IDLE, STEER_OFF_MARKED, WHY_OFF } from '../src/drift/sentences';
import {
  DEPARTURE_READING,
  DriftScenario,
  fact,
  STORED_READING,
  type Scenario,
} from './drift.scenario';

/* The usability review's rulings of 2026-10-20 (owner): an idle Claude Code session whose last turn has no
   recorded finish can be analyzed and says how far it read; a refused Analyze says its true condition and a
   press shows why; Steer back stays beside the departures, labelled with the check's time, and says why where
   the rules withhold it; a failed analysis names its cause; the correction is drawn in the reader's zone. */

const meta = {
  title: 'Drift/Idle analysis and Steer back',
  component: DriftScenario,
} satisfies Meta<typeof DriftScenario>;
export default meta;
type Story = StoryObj<typeof meta>;

const scenario = (value: Scenario): Pick<Story, 'args'> => ({ args: { scenario: value } });

/* An idle Claude Code session with no recorded turn finish, as the collector publishes it. */
const IDLE = {
  state: 'idle',
  state_detail: 'last turn not recorded as finished',
  turn_end_at: null,
  finished_at: null,
};
const SAID = fact('m1', 600, {
  type: 'agent_message',
  by: 'agent',
  summary: 'Done: the billing rate is now 0.25.',
});
const departsAtMessage = {
  goal: {
    result: 'departure',
    cites: ['m1'],
    detail: 'The agent edited billing instead.',
    clause: 'Ship the queue',
  },
};
const IDLE_READING = {
  ...DEPARTURE_READING,
  scope: 'mid-flight',
  scope_text: SCOPE_TEXT_IDLE,
  evidence_through: 900,
  criteria: departsAtMessage,
};

export const AnalyzeOpensOnAnIdleSessionWithNoRecordedFinish: Story = {
  ...scenario({ session: IDLE }),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const analyze = (
      await canvas.findAllByRole('button', { name: 'Check progress' })
    )[0] as HTMLElement;
    await expect(analyze).not.toHaveAttribute('aria-disabled');
    await expect(canvasElement.textContent).not.toContain(
      'Check progress opens while this session runs.',
    );
    await expect(canvasElement.textContent).not.toContain(WHY_OFF);
    // Before the press, it says what it will read, as a running session's does.
    await expect(
      await canvas.findByText(
        /^Reads the session up to its last recorded entry; its last turn was not recorded as finished\./,
      ),
    ).toBeVisible();
  },
};

export const AnIdleReadingSaysHowFarItRead: Story = {
  ...scenario({
    session: { ...IDLE, annotation_assessment: IDLE_READING, annotation_reading_count: 1 },
    facts: [SAID],
  }),
  play: async ({ canvasElement }) => {
    await openSessionTechnicalTab('Evidence', canvasElement);
    const line = await waitFor(() => {
      const node = canvasElement.querySelector('[data-next-reading-idle]');
      if (!node) throw new Error('no idle line');
      return node;
    });
    await expect(line).toHaveTextContent(
      `Read up to the last recorded entry at ${datedClock(900)}; the last turn was not recorded as finished.`,
    );
    // The entry is from another day, so its date is named, as the copied correction names it.
    await expect(line.textContent).toMatch(/at \d{4}-\d\d-\d\d \d\d:\d\d;/);
    await expect(canvasElement.querySelector('[data-next-drift-verdict]')).toHaveTextContent(
      /^So far:/,
    );
  },
};

/* Owner, 2026-11-02: Codex is read as Claude Code is. A stopped Codex session (its Stop hook, or the turn finish
   its rollout records) opens Analyze and says it reads through its last turn; one with no recorded finish says
   it reads up to its last entry; and a stored last-turn reading labels the turn. The sentence that used to
   refuse every idle Codex session is gone. */
const CODEX_REFUSED = 'Codex sessions can be analyzed only while a turn is running.';
const CODEX_STOPPED = { state: 'idle', finished_at: null, turn_end_at: 900 };
const ASKED = fact(
  'm0',
  200,
  { type: 'user_message', by: 'person:me', summary: 'Ship the queue' },
  'codex',
);
const TURN_WORK = fact(
  'm1',
  600,
  { type: 'agent_message', by: 'agent', summary: 'Done: the queue ships.' },
  'codex',
);

export const AnalyzeOpensOnAStoppedCodexSession: Story = {
  ...scenario({ harness: 'codex', session: CODEX_STOPPED }),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const analyze = (
      await canvas.findAllByRole('button', { name: 'Check progress' })
    )[0] as HTMLElement;
    await expect(analyze).not.toHaveAttribute('aria-disabled');
    await expect(canvasElement.textContent).not.toContain(CODEX_REFUSED);
    await expect(canvasElement.textContent).not.toContain(WHY_OFF);
    await expect(
      await canvas.findByText(/^Reads the session up to its last turn against your goal\./),
    ).toBeVisible();
  },
};

export const AnalyzeOpensOnAnIdleCodexSessionWithNoRecordedFinish: Story = {
  ...scenario({ harness: 'codex', session: IDLE }),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const analyze = (
      await canvas.findAllByRole('button', { name: 'Check progress' })
    )[0] as HTMLElement;
    await expect(analyze).not.toHaveAttribute('aria-disabled');
    await expect(canvasElement.textContent).not.toContain(CODEX_REFUSED);
    await expect(
      await canvas.findByText(
        /^Reads the session up to its last recorded entry; its last turn was not recorded as finished\./,
      ),
    ).toBeVisible();
  },
};

export const AStoredCodexLastTurnReadingLabelsTheTurn: Story = {
  ...scenario({
    harness: 'codex',
    session: { ...CODEX_STOPPED, ...STORED_READING },
    facts: [ASKED, TURN_WORK],
  }),
  play: async ({ canvasElement }) => {
    await openSessionTechnicalTab('Evidence', canvasElement);
    const label = await waitFor(() => {
      const node = canvasElement.querySelector('[aria-label^="from the last turn"]');
      if (!node) throw new Error('no last-turn label');
      return node;
    });
    await expect(label).toHaveTextContent('Last turn');
  },
};

/* Each refusal the board can still publish says the condition that holds, and a press reveals the server's
   whole sentence under Why the progress check is off. */
function refusal(
  harness: NonNullable<Scenario['harness']>,
  reason: string,
  line: string,
  extra: Record<string, unknown> = {},
  sentence = `The server's own account of ${reason}.`,
): Story {
  const label = extra['annotation_assessment'] ? 'Check progress again' : 'Check progress';
  return {
    ...scenario({
      harness,
      session: {
        state: 'idle',
        reading_eligibility: { ok: false, reason, until: null, sentence },
        ...extra,
      },
    }),
    play: async ({ canvasElement }) => {
      const canvas = within(canvasElement);
      const analyze = (await canvas.findAllByRole('button', { name: label }))[0] as HTMLElement;
      await expect(analyze).toHaveAttribute('aria-disabled', 'true');
      await expect(await canvas.findByText(line)).toBeVisible();
      await expect(canvas.getByText(sentence)).not.toBeVisible();
      await userEvent.click(analyze);
      await waitFor(() => expect(canvas.getByText(sentence)).toBeVisible());
      await expect(canvas.getByText(WHY_OFF)).toBeVisible();
    },
  };
}

export const RefusedTurnStopElsewhere = refusal(
  'antigravity',
  'turn-stop',
  'Check progress opens while a turn runs or once the session ends.',
);
export const RefusedUnobservable = refusal(
  'antigravity',
  'unobservable',
  'This harness sends no events, so Check progress opens only while it runs.',
);
export const RefusedIntentAfterEnd = refusal(
  'claude',
  'revision-after-end',
  'Your goal was saved after this session ended.',
  { ended_at: 950 },
);
export const FirstCheckWaitsForSessionEndToSettle = refusal(
  'claude',
  'settling',
  'Ready in a few seconds.',
  { ended_at: 999, annotation_line_1: '' },
  'This session ended moments ago and its record is still settling. Check progress opens by itself in a few seconds.',
);
export const RepeatCheckWaitsForTheTurnToSettle = refusal(
  'claude',
  'stop-settling',
  'Ready in a few seconds.',
  { ...STORED_READING, finished_at: 999, annotation_line_1: '' },
  'This session completed its turn moments ago and its record is still settling. Check progress again opens by itself in a few seconds.',
);
export const RepeatCheckWaitsForAnObservedEvent = refusal(
  'antigravity',
  'idle-unknown',
  'Check progress again opens while this session runs or once it ends.',
  { ...STORED_READING, acquisition: 'event', annotation_line_1: '' },
  'Events from this session reach this board, but no session end has been observed. Check progress again opens while the session works, or once its end is observed.',
);

const correctionPosts: Record<string, unknown>[] = [];
const LOCAL = clock(600);

export const SteerBackFromAnIdleSession: Story = {
  ...scenario({
    session: { ...IDLE, annotation_assessment: IDLE_READING, annotation_reading_count: 1 },
    facts: [SAID],
    correctionPosts,
    /* What `correction.compose` answers for the reader's zone: local time, the agent's own words, and no
       Compass entry number (the placeholder is drawn as nothing). */
    correction: {
      starter:
        'Back to my goal: Ship the queue. Please address the work that went off course and continue toward that goal.',
      ok: true,
      parts: [
        `Back to my goal: Ship the queue\nThe session departed from my goal at ${LOCAL}`,
        { entry: 'm1' },
        ', where you said "Done: the billing rate is now 0.25".\nPlease continue from here.',
      ],
    },
  }),
  play: async ({ canvasElement }) => {
    correctionPosts.length = 0;
    const canvas = within(canvasElement);
    const steer = await canvas.findByRole('button', { name: 'Steer back' });
    await expect(steer).toHaveStyle({
      backgroundColor: 'rgb(47, 125, 91)',
      color: 'rgb(255, 255, 255)',
    });
    await userEvent.click(steer);
    // The scenario's own clock reads 1000 s, so the reading was today on the page's clock.
    await expect(
      await canvas.findByText(
        `Built from your saved goal and the reading at ${datedClock(1000, 1000)}`,
      ),
    ).toBeVisible();
    const box = (await canvas.findByLabelText(
      'Edit this if you like, then paste it into the session',
    )) as HTMLTextAreaElement;
    await expect(box).toHaveValue(
      'Back to my goal: Ship the queue. Please address the work that went off course and continue toward that goal.',
    );
    await userEvent.clear(box);
    await userEvent.type(box, 'Please rerun the queue tests.');
    await expect(box).toHaveValue('Please rerun the queue tests.');
    await expect(canvas.getByRole('button', { name: 'Copy message' })).toBeVisible();
    await expect(box.value).not.toContain('activity list');
    await expect(box.value).not.toMatch(/#\d/);
    await expect(correctionPosts.at(-1)).toMatchObject({ utc_offset_minutes: readerUtcOffset() });
    await expect(canvas.getByText(/Compass never sends this/)).toBeVisible();
  },
};

export const SteerBackOffWhenMarkedInaccurate: Story = {
  ...scenario({
    session: {
      ...IDLE,
      annotation_assessment: IDLE_READING,
      annotation_reading_count: 1,
      annotation_not_accurate: true,
    },
    facts: [SAID],
  }),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(await canvas.findByText(STEER_OFF_MARKED)).toBeVisible();
    await expect(canvas.queryByRole('button', { name: 'Steer back' })).toBeNull();
  },
};

export const SteerBackOffForAnEarlierIntent: Story = {
  ...scenario({
    session: {
      ...IDLE,
      annotation_assessment: IDLE_READING,
      annotation_reading_count: 1,
      annotation_revision: 4,
    },
    facts: [SAID],
  }),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const retry = (
      await canvas.findAllByRole('button', { name: 'Check progress again' })
    )[0] as HTMLElement;
    await expect(retry).toBeVisible();
    await expect(
      await canvas.findByText(
        `Steer back is off because this progress check read an earlier version of your goal. Use ${retry.textContent} to check the current goal.`,
      ),
    ).toBeVisible();
    await expect(canvas.queryByRole('button', { name: 'Steer back' })).toBeNull();
  },
};

/* The server's sentence for a Claude Code call that reported it is signed out
   (`reading_wording.WITHHELD_CLAUDE_LOGIN`), stored as the last analysis's outcome. */
const LOGIN =
  'The progress check failed: Claude Code said it is not logged in. Nothing was saved. Fix that, then press Check progress.';

export const AFailedAnalysisNamesItsCause: Story = {
  ...scenario({
    session: {
      ...IDLE,
      annotation_reading_withheld: LOGIN,
      annotation_reading_withheld_at: 995,
      annotation_reading_count: 1,
    },
  }),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(await canvas.findByText(new RegExp(`^Last analysis.*${LOGIN}$`))).toBeVisible();
    await expect(canvasElement.textContent).not.toContain('a fresh press is the only retry');
    await expect(
      canvas.getAllByRole('button', { name: 'Check progress' })[0] as HTMLElement,
    ).not.toHaveAttribute('aria-disabled');
  },
};

export const AnOutOfDateCheckShowsTheEarlierFindingBesideSteering: Story = {
  ...scenario({
    session: { ...IDLE, annotation_assessment: IDLE_READING, annotation_reading_count: 1 },
    facts: [SAID, fact('m2', 950, { type: 'agent_message', by: 'agent' })],
  }),
  play: async ({ canvasElement }) => {
    const progress = within(
      await within(canvasElement).findByRole('region', { name: 'Is it on track?' }),
    );
    await expect(await progress.findByText('Out of date', { exact: true })).toBeVisible();
    await expect(
      progress.getByRole('heading', { name: 'What the earlier check found' }),
    ).toBeVisible();
    await expect(progress.getByText(/^So far, Compass found 1 departure/)).toBeVisible();
    await expect(progress.getByRole('button', { name: 'Steer back' })).toHaveAttribute(
      'data-variant',
      'default',
    );
    await expect(
      within(canvasElement).getAllByRole('button', {
        name: 'Check progress again',
      })[0] as HTMLElement,
    ).toBeVisible();
  },
};
