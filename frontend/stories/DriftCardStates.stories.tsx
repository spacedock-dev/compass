import { openSessionTechnicalTab } from './sessionTechnical';
import type { Meta, StoryObj } from '@storybook/react-vite';
import { expect, userEvent, waitFor, within } from 'storybook/test';
import {
  STORE_BUSY_PRESS,
  JOB_TITLE,
  LIVE_HINT,
  LIVE_MONITOR_DETAILS,
  RESULT_DEPARTS,
} from '../src/drift/sentences';
import { clock } from '../src/observed';
import { REGION_IDS } from '../src/shell/announcer';
import { neverDone } from './drift.checks';
import {
  analysisRow,
  DEPARTURE_READING,
  DriftScenario,
  fact,
  failedCheck,
  healthyRoute,
  JOB,
  passedCheck,
  readingScenario,
  STORED_READING,
  written,
  type Scenario,
} from './drift.scenario';
import { routeFor } from './drift.reasons';

/* The Drift card in the seven states a reader meets it in: empty, running, re-running, result, new work,
   intent changed and paused. Each story is one state and asserts what the card holds in it: the heading and
   the one sentence before any analysis, the progress alone while it runs, the last result dimmed while it
   runs again, one verdict line and a quiet footer after it, and, from the first reading on, a re-run control in
   the card's header that stays there in every state, inert where a press cannot run. Pause model calls and the
   Live monitor sit behind one Drift settings control in the header, never in the card body. */

const meta = {
  title: 'Drift/Card states',
  component: DriftScenario,
} satisfies Meta<typeof DriftScenario>;
export default meta;
type Story = StoryObj<typeof meta>;

const scenario = (value: Scenario): Pick<Story, 'args'> => ({ args: { scenario: value } });

const PERSON = fact('u1', 200, { type: 'user_message', by: 'person:me', summary: 'Ship it' });
const WRITES = [
  written('w1', 220, 'src/queue/worker.ts'),
  written('w2', 240, 'src/queue/index.ts'),
];
const READ_FACTS = [PERSON, ...WRITES, failedCheck('c1', 500), passedCheck('c2', 600)];
const HIGH = { analysis_levels: [analysisRow('claude')] };

async function drawn(canvasElement: HTMLElement): Promise<HTMLElement> {
  return within(canvasElement).findByRole('region', { name: 'Is it on track?' });
}

const head = (card: HTMLElement) => card.querySelector('header') as HTMLElement;
const sessionHead = (canvas: HTMLElement) =>
  canvas.querySelector('.next-session-detail-header') as HTMLElement;

/* The re-run controls the card draws, by name: Check progress again over a current reading, Check progress again over one
   that new work or a changed intent left behind. Page-wide there are two: the header's and its copy in Is it on
   track? (owner, 2026-11-24). */
const rerun = (root: HTMLElement) =>
  within(root).queryAllByRole('button', { name: /^(Check progress again)$/ });

async function readingDrawn(card: HTMLElement): Promise<HTMLElement> {
  return waitFor(() => {
    const node = card.querySelector<HTMLElement>('[data-next-progress-answer]');
    expect(node).not.toBeNull();
    return node as HTMLElement;
  });
}

const sentButtons = (card: HTMLElement) =>
  within(card).queryAllByRole('button', { name: /^What is sent/ });

const undatedFailure = 'The progress check failed. Nothing was saved. Press Check progress again.';
export const UndatedReadingOffersRetryAfterFailure: Story = {
  ...scenario({
    session: {
      ...STORED_READING,
      annotation_line_1: '',
      annotation_assessment: {
        ...DEPARTURE_READING,
        read_at: null,
        criteria: { goal: DEPARTURE_READING.criteria.goal },
      },
      annotation_reading_withheld: undatedFailure,
    },
    facts: READ_FACTS,
  }),
  play: async ({ canvasElement }) => {
    const card = await drawn(canvasElement);
    await readingDrawn(card);
    await expect(within(card).getByText(undatedFailure, { exact: false })).toBeVisible();
    const retry = within(sessionHead(canvasElement)).getByRole('button', {
      name: 'Check progress again',
    });
    await expect(retry).toBeVisible();
    await expect(retry.nextElementSibling).toHaveTextContent('Uses AI');
    await expect(card.querySelector('[data-next-drift-stamp]')).toBeNull();
  },
};

/* Empty: a heading, one sentence and Check progress. The monitor, the pause and the counter are not in the
   body, nothing says "Not checked yet" over an empty four-step bar, and Steer back waits for a departure. */
export const Empty: Story = {
  ...scenario({ facts: [PERSON, failedCheck('c1', 500)] }),
  play: async ({ canvasElement }) => {
    const card = await drawn(canvasElement);
    const analyze = await within(sessionHead(canvasElement)).findByRole('button', {
      name: 'Check progress',
    });
    await expect(analyze).toBeVisible();
    await expect(
      within(head(card)).getByRole('heading', { name: 'Is it on track?' }),
    ).toBeVisible();
    await expect(within(card).getByText('Not checked yet')).toBeVisible();
    await expect(within(card).getByText('How this works')).toBeVisible();
    await expect(card.querySelector('.next-session-drift-meter')).toBeNull();
    await expect(card.querySelector('.next-session-drift-scale')).toBeNull();
    await expect(card).not.toHaveTextContent(/drift checks? requested/);
    await expect(within(card).queryByRole('button', { name: 'Steer back' })).toBeNull();
    await expect(within(card).queryByRole('button', { name: /model calls$/ })).toBeNull();
    await expect(within(card).queryByRole('switch', { name: 'Live monitor' })).toBeNull();
    await expect(rerun(canvasElement)).toHaveLength(0);
    await expect(sentButtons(card)).toHaveLength(1);
    // One sentence under Check progress, what it will read; "Runs in the background." is not a second.
    await expect(card).not.toHaveTextContent('Runs in the background');
    await expect(
      within(card).getByText('Reads the work so far; the session is still running.'),
    ).toBeVisible();
    // The settings are one press away, in the header.
    await openSessionTechnicalTab('AI use and privacy');
    const monitor = await within(document.body).findByRole('switch', { name: 'Live monitor' });
    await expect(monitor).toHaveAccessibleDescription(`${LIVE_HINT} ${LIVE_MONITOR_DETAILS}`);
    await waitFor(() =>
      expect(within(document.body).getByRole('switch', { name: 'Pause all AI use' })).toBeVisible(),
    );
    await expect(card.querySelector('[data-next-drift-body]')?.contains(monitor)).toBe(false);
  },
};

/* Running, with no reading yet: the progress is the card's state. No "Not checked yet", no empty bar and no
   counter standing at 0 beside it, and no re-run control, because there is no reading to run again. */
export const Running: Story = {
  ...scenario({ facts: READ_FACTS, payload: { reading_jobs: { 'claude:s1': JOB } } }),
  play: async ({ canvasElement }) => {
    const card = await drawn(canvasElement);
    const box = await waitFor(() => {
      const node = card.querySelector<HTMLElement>('[data-next-analyzing]');
      expect(node).not.toBeNull();
      return node as HTMLElement;
    });
    await expect(within(box).getByText(JOB_TITLE)).toBeVisible();
    await expect(within(card).getByRole('button', { name: 'Cancel' })).toBeVisible();
    await expect(within(card).queryByText('Not checked yet')).toBeNull();
    await expect(card.querySelector('.next-session-drift-meter')).toBeNull();
    await expect(card).not.toHaveTextContent(/drift checks? requested/);
    await expect(card.querySelector('[data-next-result]')).toBeNull();
    await expect(rerun(canvasElement)).toHaveLength(0);
    await expect(within(card).queryByRole('button', { name: 'Steer back' })).toBeNull();
  },
};

/* Running again: the last result stays in view, dimmed and out of reach, under the progress. The re-run
   control is in the header, inert while the analysis runs. */
export const ReRunning: Story = {
  ...scenario({
    session: STORED_READING,
    facts: READ_FACTS,
    work: HIGH,
    payload: { reading_jobs: { 'claude:s1': JOB } },
  }),
  play: async ({ canvasElement }) => {
    const card = await drawn(canvasElement);
    const result = await readingDrawn(card);
    await expect(card.querySelector('[data-next-analyzing]')).not.toBeNull();
    await expect(within(card).getByText('Reading again')).toBeVisible();
    const dimmed = result.closest<HTMLElement>('[data-next-result-dimmed]');
    await expect(dimmed).not.toBeNull();
    await expect(dimmed).toHaveAttribute('aria-busy', 'true');
    await expect(dimmed).toHaveAttribute('inert');
    await expect(dimmed?.querySelector('[data-next-progress-summary]')).not.toBeNull();
    const again = rerun(sessionHead(canvasElement));
    await expect(again).toHaveLength(1);
    await expect(again[0]).toHaveAttribute('aria-disabled', 'true');
    await expect(rerun(canvasElement)).toHaveLength(2);
  },
};

/* Result: one verdict line, then the departures, then Steer back, with a quiet footer. The result is said
   once; the work list and the count are not between the verdict and the footer; What
   is sent is in one place. */
export const Result: Story = {
  ...scenario({ session: STORED_READING, facts: READ_FACTS, work: HIGH }),
  play: async ({ canvasElement }) => {
    await openSessionTechnicalTab('Evidence', canvasElement);
    const card = canvasElement;
    const result = card.querySelector('[data-next-result]') as HTMLElement;
    const verdict = card.querySelector('[data-next-drift-verdict]') as HTMLElement;
    await expect(verdict).toBeVisible();
    // The verdict is said once: no second heading restates it under the level.
    await expect(card.querySelector('[data-next-result-heading]')).toBeNull();
    await expect(within(card).queryByText(RESULT_DEPARTS)).toBeNull();
    await expect(within(result).getByText(/It stopped running the tests\./)).toBeVisible();
    // Present from the first reading, in the header, enabled.
    const again = within(sessionHead(canvasElement)).getByRole('button', {
      name: 'Check progress again',
    });
    await expect(again).not.toHaveAttribute('aria-disabled', 'true');
    await expect(rerun(canvasElement)).toHaveLength(2);
    await expect(within(card).getByRole('button', { name: 'Steer back' })).toBeVisible();
    await expect(card).not.toHaveTextContent('Delegated work');
    // Moved under What the check read, folded until it is opened.
    await expect(within(await drawn(canvasElement)).queryByText('Where the work went')).toBeNull();
    await expect(within(result).getByText('Where the work went')).not.toBeVisible();
    // Feedback and disclosure stay on the card. The check record and request count are in Evidence.
    const footer = card.querySelector<HTMLElement>('[data-next-result-footer]') as HTMLElement;
    await expect(
      within(card).getByRole('button', { name: 'This reading looks wrong' }),
    ).toBeVisible();
    await expect(within(footer).getByRole('button', { name: 'What the check read' })).toBeVisible();
    await expect(sentButtons(card)).toHaveLength(1);
    await expect(footer.contains(sentButtons(card)[0] ?? null)).toBe(false);
    await expect(card.querySelector('[data-next-technical-evidence]')).toHaveTextContent(
      '1 drift check requested',
    );
    await expect(card.textContent?.match(/drift checks? requested/g)).toHaveLength(1);
    await neverDone(result);
  },
};

/* Each verdict and the read time are said once. The sentence names the level, so the level view does not say
   it again over its meter; "Analysis last run HH:MM" is the header's, and neither the level's line nor What
   the analysis read repeats it. What is shown is counted, so a closed disclosure's words are not missed. */
export const EachVerdictAndTheReadTimeAppearOnce: Story = {
  ...scenario({
    session: {
      ...STORED_READING,
      annotation_assessment: {
        ...DEPARTURE_READING,
        stamp: 'claude-sonnet-5-5 · read at 09:38',
      },
    },
    facts: READ_FACTS,
    work: HIGH,
  }),
  play: async ({ canvasElement }) => {
    const card = await drawn(canvasElement);
    const level = await within(card).findByText('Off course', {
      selector: '[data-next-drift-pill] strong',
    });
    await expect(level).toBeVisible();
    await expect(card.querySelectorAll('[data-next-drift-stamp]')).toHaveLength(1);
    await expect(card.querySelector('[data-next-drift-stamp]')).toHaveTextContent(
      /^Checked .* against your goal$/,
    );
    await expect(card.querySelectorAll('[data-next-progress-summary]')).toHaveLength(1);
    await expect(card.querySelector('[data-next-cited-entries]')).toBeNull();
  },
};

/* A red test the agent wrote first and a later run of the same check fixed is the work going as planned: no
   "A check failed" verdict, no failed check to steer from. The control beside it, the same failure with no
   later pass, still says so, which is what makes the first story able to fail. */
const CONSISTENT_ON_THE_AGENT = {
  result: 'consistent with the evidence read',
  cites: ['m1'],
  detail: '',
};
const SAID = fact('m1', 650, {
  type: 'agent_message',
  by: 'agent',
  summary: 'The retry work is done.',
});
const ALL_CONSISTENT = {
  annotation_assessment: {
    ...DEPARTURE_READING,
    criteria: {
      goal: { ...CONSISTENT_ON_THE_AGENT, clause: 'Ship the queue' },
      line_1: { ...CONSISTENT_ON_THE_AGENT, clause: 'Tests pass' },
    },
  },
  annotation_reading_count: 1,
};
/* The pairing is by the check's identity, which the server derives from the directory as well as the command
   line, so the same `pytest -q` in another package is another check. */
const RED = { ...failedCheck('c1', 500), check_id: 'check:api' };
const FIXED = fact('c3', 600, {
  subject: 'check',
  check_id: 'check:api',
  result: 'passed',
  result_source: 'passed flag',
  summary: 'pytest -q',
});
const PASSED_ELSEWHERE = fact('c4', 600, {
  subject: 'check',
  check_id: 'check:web',
  result: 'passed',
  result_source: 'passed flag',
  summary: 'pytest -q',
});

export const AFixedRedTestRaisesNoFailedCheck: Story = {
  ...scenario({ session: ALL_CONSISTENT, facts: [PERSON, RED, FIXED, SAID] }),
  play: async ({ canvasElement }) => {
    await openSessionTechnicalTab('Evidence', canvasElement);
    const card = canvasElement;
    await readingDrawn(card);
    const verdict = card.querySelector('[data-next-drift-verdict]') as HTMLElement;
    await expect(verdict).not.toHaveTextContent(/A check failed/);
    await expect(card).not.toHaveTextContent('A check failed');
    await expect(card).not.toHaveTextContent('A check the agent ran failed');
    await expect(within(card).queryByRole('button', { name: 'Steer back' })).toBeNull();
  },
};

export const AFailedCheckNothingFixedStillRaisesIt: Story = {
  ...scenario({ session: ALL_CONSISTENT, facts: [PERSON, RED, SAID] }),
  play: async ({ canvasElement }) => {
    await openSessionTechnicalTab('Evidence', canvasElement);
    const card = canvasElement;
    await readingDrawn(card);
    const verdict = card.querySelector('[data-next-drift-verdict]') as HTMLElement;
    await expect(verdict).toHaveTextContent(/^A check failed at \d\d:\d\d\./);
  },
};

export const APassOfTheSameCommandInAnotherDirectoryFixesNothing: Story = {
  ...scenario({ session: ALL_CONSISTENT, facts: [PERSON, RED, PASSED_ELSEWHERE, SAID] }),
  play: async ({ canvasElement }) => {
    await openSessionTechnicalTab('Evidence', canvasElement);
    const card = canvasElement;
    await readingDrawn(card);
    const verdict = card.querySelector('[data-next-drift-verdict]') as HTMLElement;
    await expect(verdict).toHaveTextContent(/^A check failed at \d\d:\d\d\./);
  },
};

/* The check's level under Out of date, marked as earlier with the time it was read, in the card and the session
   header, and never as the current level (owner, 2026-12-14). */
async function expectEarlierLevel(canvasElement: HTMLElement, word: string): Promise<void> {
  const said = `Earlier level: ${word} · read ${clock(1000)}`;
  const card = await drawn(canvasElement);
  const kept = await waitFor(() => {
    const node = card.querySelector<HTMLElement>('[data-next-earlier-level]');
    expect(node).not.toBeNull();
    return node as HTMLElement;
  });
  await expect(kept.textContent).toBe(said);
  await expect(card.querySelector('[data-next-result-stale="work"]')).toHaveTextContent(
    'Out of date',
  );
  const header = sessionHead(canvasElement).querySelector('[data-next-session-earlier-level]');
  await expect(header?.textContent).toBe(said);
  // Not the current level: no pill, no meter, no "so far", and no other stale state's words.
  await expect(canvasElement.querySelector('[data-next-session-progress]')).toBeNull();
  await expect(card.querySelector('[data-next-drift-pill]')).toBeNull();
  await expect(card.querySelector('.next-session-drift-meter')).toBeNull();
  await expect(kept).not.toHaveTextContent(/so far/i);
  await expect(header).not.toHaveTextContent(/so far/i);
  await expect(canvasElement).not.toHaveTextContent('This check was withdrawn');
  await expect(canvasElement).not.toHaveTextContent('Your intent changed after this analysis.');
}

/* No level of any kind: what a changed goal or a withdrawn check leaves. */
async function expectNoEarlierLevel(canvasElement: HTMLElement): Promise<void> {
  await expect(canvasElement.querySelector('[data-next-earlier-level]')).toBeNull();
  await expect(canvasElement.querySelector('[data-next-session-earlier-level]')).toBeNull();
  await expect(canvasElement.querySelector('[data-next-session-progress]')).toBeNull();
  await expect(canvasElement.querySelector('[data-next-drift-pill]')).toBeNull();
  await expect(canvasElement).not.toHaveTextContent('Earlier level');
}

const limited = {
  ...STORED_READING,
  annotation_assessment: {
    ...DEPARTURE_READING,
    evidence_through: 600,
    snapshot_through: 900,
    coverage: { ...DEPARTURE_READING.coverage, tail_truncated: true },
    cutoff: 'The last reply was too long to read.',
  },
};
const snapshot = [...READ_FACTS, fact('reply', 900, { type: 'agent_message', by: 'agent' })];

export const OversizedReplyAtCheck: Story = {
  ...scenario({ session: limited, facts: snapshot, work: HIGH }),
  play: async ({ canvasElement }) => {
    const card = await drawn(canvasElement);
    await expect(
      await within(card).findByText('Off course', { selector: '[data-next-drift-pill] strong' }),
    ).toBeVisible();
    await expect(card.querySelector('[data-next-result-stale]')).toBeNull();
  },
};

export const WorkAfterOversizedReply: Story = {
  ...scenario({ session: limited, facts: [...snapshot, passedCheck('next', 1200)], work: HIGH }),
  play: async ({ canvasElement }) => {
    const card = await drawn(canvasElement);
    await waitFor(() =>
      expect(card.querySelector('[data-next-result-stale="work"]')).toHaveTextContent(
        'Out of date',
      ),
    );
  },
};

export const FailureAfterOversizedReply: Story = {
  ...scenario({
    session: limited,
    facts: [...snapshot, { ...failedCheck('next', 550), result_at: 1200 }],
    work: HIGH,
  }),
  play: async ({ canvasElement }) => {
    const card = await drawn(canvasElement);
    await waitFor(() =>
      expect(card.querySelector('[data-next-result-stale="work"]')).toHaveTextContent(
        'Out of date',
      ),
    );
  },
};

/* New work: the marker sits in the header beside the read time, with Check progress again. It is not a box between
   the level and the result, and it holds no counter and no What is sent of its own. The check's level stays,
   marked as earlier. */
export const NewWork: Story = {
  ...scenario({
    session: STORED_READING,
    facts: [
      ...READ_FACTS,
      passedCheck('c3', 1200),
      fact('m1', 1250, { type: 'agent_message', by: 'agent' }),
    ],
    work: HIGH,
  }),
  play: async ({ canvasElement }) => {
    await openSessionTechnicalTab('Evidence', canvasElement);
    const card = canvasElement;
    const stale = await waitFor(() => {
      const node = card.querySelector<HTMLElement>('[data-next-result-stale="work"]');
      expect(node).not.toBeNull();
      return node as HTMLElement;
    });
    await expect(stale).toHaveTextContent('Out of date');
    await expect(card.querySelector('[data-next-evidence-stale="work"]')).toHaveTextContent(
      'New work since this analysis.',
    );
    await expect(stale.closest('[data-slot="card"]')).not.toHaveAttribute(
      'data-variant',
      'reading-stale',
    );
    const again = rerun(canvasElement);
    await expect(again).toHaveLength(2);
    await expect(again[0]).toHaveAccessibleName('Check progress again');
    await expect(sessionHead(canvasElement).contains(again[0] ?? null)).toBe(true);
    await expect(stale).not.toHaveTextContent(/drift checks? requested/);
    await expect(sentButtons(card)).toHaveLength(1);
    await expect(
      within(card).getByRole('button', { name: 'What the check read' }),
    ).toBeInTheDocument();
    await expectEarlierLevel(canvasElement, 'Off course');
  },
};

/* The report this answers: a running session that keeps writing after every check, its helpers' records read and
   finished, so each check is out of date as soon as it is saved. The level it found stays in view as an earlier
   one, with Check progress again. */
export const RunningSessionKeepsTheEarlierLevel: Story = {
  ...scenario({
    session: {
      ...STORED_READING,
      state: 'working',
      annotation_assessment: {
        ...DEPARTURE_READING,
        scope: 'mid-flight',
        scope_text:
          'This covers only the work so far. The session was still running when it was read, so nothing here is a reading of how it ended.',
      },
    },
    facts: [
      ...READ_FACTS,
      fact('m2', 1010, { type: 'agent_message', by: 'agent', summary: 'Still working.' }),
      written('w3', 1030, 'src/queue/retry.ts'),
      fact('m3', 1060, { type: 'agent_message', by: 'agent', summary: 'Still working.' }),
    ],
    work: { analysis_levels: [analysisRow('claude', 'medium')] },
  }),
  play: async ({ canvasElement }) => {
    await expectEarlierLevel(canvasElement, 'Slightly off course');
    const again = rerun(canvasElement);
    await expect(again).toHaveLength(2);
    await expect(sessionHead(canvasElement).contains(again[0] ?? null)).toBe(true);
  },
};

/* Intent changed: the same header marker, saying the words changed, with Check progress again. */
export const IntentChanged: Story = {
  ...scenario({
    session: { ...STORED_READING, annotation_revision: 4, annotation_revision_count: 2 },
    facts: READ_FACTS,
    work: HIGH,
  }),
  play: async ({ canvasElement }) => {
    await openSessionTechnicalTab('Evidence', canvasElement);
    const card = canvasElement;
    const stale = await waitFor(() => {
      const node = card.querySelector<HTMLElement>('[data-next-result-stale="intent"]');
      expect(node).not.toBeNull();
      return node as HTMLElement;
    });
    await expect(stale).toHaveTextContent('Out of date');
    await expect(card.querySelector('[data-next-evidence-stale="intent"]')).toHaveTextContent(
      'Your intent changed after this analysis.',
    );
    // A changed goal keeps no level, earlier or current.
    await expectNoEarlierLevel(canvasElement);
    await expect(card).not.toHaveTextContent('New work since this analysis.');
    const again = rerun(canvasElement);
    await expect(again).toHaveLength(2);
    await expect(again[0]).toHaveAccessibleName('Check progress again');
    await expect(sessionHead(canvasElement).contains(again[0] ?? null)).toBe(true);
    await expect(sentButtons(card)).toHaveLength(1);
  },
};

/* Paused: Resume AI use is in the header, the result stays, and the rerun control is inert. */
export const Paused: Story = {
  ...scenario({
    session: STORED_READING,
    facts: READ_FACTS,
    work: HIGH,
    payload: { reading: { consent: false, off: true, reason: 'model-calls-paused' } },
  }),
  play: async ({ canvasElement }) => {
    const card = await drawn(canvasElement);
    await readingDrawn(card);
    await expect(within(head(card)).getByRole('button', { name: 'Resume AI use' })).toBeVisible();
    const again = rerun(sessionHead(canvasElement));
    await expect(again).toHaveLength(1);
    await expect(again[0]).toHaveAttribute('aria-disabled', 'true');
    await expect(rerun(canvasElement)).toHaveLength(2);
    await expect(
      within(card).getAllByText('AI use is paused. Nothing is sent until you resume.')[0],
    ).toBeVisible();
    await expect(
      within(card).queryByText('Model calls are paused. Nothing is sent until you resume.'),
    ).toBeNull();
  },
};

export const ReviewedSettingsStayWithTheOpenEditor: Story = {
  ...scenario({
    session: STORED_READING,
    facts: READ_FACTS,
    work: HIGH,
    board: {},
    payload: {},
    correction: { ok: true, parts: ['Back to my goal: Ship the queue.'] },
    readingRefusal: { status: 503, body: { ok: false, reason: 'annotation-store-busy' }, posts: 0 },
  }),
  play: async ({ canvasElement, args }) => {
    const card = await drawn(canvasElement);
    await userEvent.click(await within(card).findByRole('button', { name: 'Steer back' }));
    const editor = await within(card).findByRole('textbox');
    editor.focus();
    const { payload, board, readingRefusal } = args.scenario;
    if (!payload || !board?.refresh) throw new Error('Missing board refresh');
    payload['reading_routes'] = {
      claude: { ...healthyRoute('claude'), ci_read: 'off', consent_token: 'b'.repeat(64) },
    };
    await board.refresh();
    delete payload['reading_routes'];
    // Activate without moving focus out of the correction box.
    const check = within(card).getByRole('button', { name: 'Check progress again' });
    check.click();
    await waitFor(() =>
      expect(card).toHaveTextContent('Check settings changed. No check started.'),
    );
    await expect(readingRefusal?.posts).toBe(0);
    const off = 'Pull request checks are not read from GitHub or GitLab.';
    await waitFor(() => expect(within(card).getByText(off)).toBeVisible());
    check.click();
    await waitFor(() => expect(card).toHaveTextContent(STORE_BUSY_PRESS));
    await expect(editor).toHaveFocus();
    await expect(card).toHaveTextContent(off);
    await expect(card).not.toHaveTextContent('with your gh or glab login');
    await expect(readingRefusal?.posts).toBe(1);
  },
};

export const ReaderCannotFindAGoalUntilReload: Story = {
  ...scenario({
    session: { annotation_goal: '', annotation_line_1: '' },
    facts: READ_FACTS,
    board: {},
    readingRefusal: {
      status: 400,
      body: { ok: false, reason: 'page-outdated' },
      posts: 0,
      after: { annotate: false },
    },
  }),
  play: async ({ canvasElement, args }) => {
    const card = await drawn(canvasElement);
    const page = within(canvasElement);
    await page.findByRole('button', { name: 'Find goal' });
    await userEvent.click(within(card).getByRole('button', { name: 'Check progress' }));
    const reload =
      'Compass could not confirm what this check would send. No check started. Reload this page and review What is sent.';
    await waitFor(() => expect(card).toHaveTextContent(reload));
    await expect(page.queryByRole('button', { name: 'Find goal' })).toBeNull();
    await expect(
      canvasElement.querySelector('[data-next-cockpit-held-field="goal"]'),
    ).toHaveTextContent('Reload this page before Compass looks for a goal.');
    await args.scenario.board?.refresh?.();
    await expect(page.queryByRole('button', { name: 'What a reading reads' })).toBeNull();
    await expect(card.querySelector('[data-next-step-line]')).toHaveTextContent(reload);
    await expect(page.queryAllByRole('button', { name: 'Check progress' })).toHaveLength(0);
  },
};

export const ReaderSeesNoRetryForAnOutdatedCheckOfNewWork: Story = {
  ...scenario({
    session: STORED_READING,
    facts: [...READ_FACTS, passedCheck('c3', 1200)],
    work: HIGH,
    board: {},
    readingRefusal: { status: 400, body: { ok: false, reason: 'page-outdated' }, posts: 0 },
  }),
  play: async ({ canvasElement, args }) => {
    const card = await drawn(canvasElement);
    await within(card).findByRole('button', { name: 'Go to Check progress' });
    await userEvent.click(within(card).getByRole('button', { name: 'Check progress again' }));
    await waitFor(() =>
      expect(card).toHaveTextContent('Reload this page and review What is sent.'),
    );
    await args.scenario.board?.refresh?.();
    await expect(rerun(canvasElement)).toHaveLength(0);
    await expect(card).toHaveTextContent('Out of date');
    await expect(card).not.toHaveTextContent('Check progress again');
    await expect(within(card).queryByRole('button', { name: 'Go to Check progress' })).toBeNull();
    await expect(args.scenario.readingRefusal?.posts).toBe(1);
  },
};

const outdatedCheck = (reviewFirst: boolean): Story => ({
  ...scenario({
    session: STORED_READING,
    facts: READ_FACTS,
    work: HIGH,
    board: {},
    payload: {},
    correction: { ok: true, parts: ['Back to my goal: Ship the queue.'] },
    readingRefusal: {
      status: 400,
      body: {
        ok: false,
        reason: 'page-outdated',
        route: {
          provider: '',
          reason: 'page-outdated',
          note: 'Compass could not confirm what this check would send. No check started. Reload this page and review What is sent.',
        },
      },
      posts: 0,
    },
  }),
  play: async ({ canvasElement, args }) => {
    const card = await drawn(canvasElement);
    await userEvent.click(await within(card).findByRole('button', { name: 'Steer back' }));
    const editor = await within(card).findByRole('textbox');
    await userEvent.type(editor, ' Keep the tests.');
    const box = editor as HTMLTextAreaElement;
    const draft = box.value;
    box.setSelectionRange(1, 5);
    const destination = 'This sends the session to Claude Code.';
    await expect(card).toHaveTextContent(destination);
    await expect(rerun(canvasElement)).toHaveLength(2);
    const { payload, board } = args.scenario;
    if (!payload || !board?.refresh) throw new Error('Missing board refresh');
    const check = within(card).getByRole('button', { name: 'Check progress again' });
    if (reviewFirst) {
      payload['reading_routes'] = {
        claude: { ...healthyRoute('claude'), ci_read: 'off', consent_token: 'b'.repeat(64) },
      };
      await board.refresh();
      check.click();
      await waitFor(() => expect(card).toHaveTextContent('Check settings changed.'));
      await expect(args.scenario.readingRefusal?.posts).toBe(0);
    }
    check.click();
    const reload = 'Reload this page and review What is sent.';
    await waitFor(() => expect(card).toHaveTextContent(reload));
    await expect(editor).toHaveFocus();
    await expect([box.selectionStart, box.selectionEnd]).toEqual([1, 5]);
    const cue = canvasElement.querySelector(`#${REGION_IDS.cue}`);
    await expect(cue).toHaveAttribute('aria-live', 'polite');
    await expect(cue).toHaveTextContent(reload);
    const refused = async () => {
      await expect(editor).toHaveValue(draft);
      await expect(within(card).getByText(reload, { exact: false })).toBeVisible();
      await expect(card).not.toHaveTextContent(destination);
      await expect(rerun(canvasElement)).toHaveLength(0);
      await expect(args.scenario.readingRefusal?.posts).toBe(1);
    };
    await refused();
    editor.blur();
    await board.refresh();
    await refused();
    const privacy = await openSessionTechnicalTab('AI use and privacy', canvasElement);
    await expect(privacy.queryByText('Sent to')).toBeNull();
    await expect(privacy.queryByRole('button', { name: /What is sent/ })).toBeNull();
  },
});

export const ReaderKeepsTheCorrectionButCannotRetryAnOutdatedCheck = outdatedCheck(false);
export const ReaderCannotReuseReviewedSettingsOnAnOutdatedPage = outdatedCheck(true);

const NOTICE = {
  kind: 'reading',
  provider: 'claude',
  destination: 'first.example',
  content: 4,
  tool_output: 'tools.example',
  at: 1000,
};

/* A one-time notice is open while the analysis it came with runs, and is collapsed under What is sent on the
   result that follows, below the route for the next check. */
const noticed = readingScenario([NOTICE]);
export const NoticeCollapsesOnceRead: Story = {
  ...scenario({
    reading: noticed,
    payload: {},
    session: STORED_READING,
    facts: READ_FACTS,
    work: HIGH,
  }),
  play: async ({ canvasElement, args }) => {
    const card = await drawn(canvasElement);
    await readingDrawn(card);
    await expect(card.querySelector('[data-next-reading-notice]')).toBeNull();
    await userEvent.click(rerun(canvasElement)[0] as HTMLElement);
    const open = await waitFor(() => {
      const node = card.querySelector<HTMLElement>('[data-next-reading-notice]');
      expect(node).not.toBeNull();
      return node as HTMLElement;
    });
    await expect(open).toBeVisible();
    await expect(open).toHaveTextContent('Words go to: first.example');
    const payload = args.scenario.payload;
    if (!payload) throw new Error('Missing board payload');
    payload['reading_routes'] = {
      claude: {
        ...healthyRoute('codex'),
        harness: 'claude',
        fallback: true,
        words_destination: 'second.example',
        consent_token: 'b'.repeat(64),
        disclosure: 'This sends the session to Codex at second.example.',
        disclosure_parts: ['Codex words.', 'To: second.example'],
      },
    };
    await noticed.finish?.();
    delete payload['reading_routes'];
    await waitFor(() => expect(card.querySelector('[data-next-analyzing]')).toBeNull());
    await readingDrawn(card);
    await expect(card.querySelector('[data-next-reading-notice]')).toBeNull();
    const sent = sentButtons(card);
    await expect(sent).toHaveLength(1);
    const summary = sent[0] as HTMLElement;
    await userEvent.click(summary);
    const panel = document.getElementById(summary.getAttribute('aria-controls') ?? '');
    if (!panel || !card.contains(panel)) throw new Error('What is sent did not open in the card');
    await waitFor(() => expect(panel).toHaveTextContent('To: second.example'));
    await waitFor(() => expect(within(panel).getByText('Previous check notice')).toBeVisible());
    await expect(panel).toHaveTextContent('Provider: Claude Code');
    await expect(panel).toHaveTextContent('Words go to: first.example');
    await waitFor(() =>
      expect(within(panel).getByRole('button', { name: 'Pause all AI use' })).toBeVisible(),
    );
    await expect(rerun(canvasElement)).toHaveLength(2);
  },
};

/* A Can't tell over files changed with nothing run after them names that as its cause, built from the scan's
   counts, and keeps its next step (#1411). The reported session: a goal with no done line, six helpers whose
   records were read, eight files changed between them, the agent's word that the work is done, and no test,
   lint or build. `test_subagent_checks.SixHelpersWroteEightFilesAndNoCheckRan` pins the scan. */
const GENERIC = 'The record did not give Compass enough evidence to place the work on the scale.';
const WRITES_NO_CHECK =
  "The agent changed 8 files and Compass saw no test, lint or build run after the last change, so it can't place the work from the agent's account alone.";
const HELPERS_DONE = fact('m1', 950, {
  type: 'agent_message',
  by: 'agent',
  summary: 'All six landed.',
});
const EIGHT = Array.from({ length: 8 }, (_, n) =>
  written(`w${String(n)}`, 300 + 50 * n, `src/mod${String(n)}.py`),
);
const UNPLACED = {
  result: 'not verifiable from available evidence',
  why: 'no-work-shown',
  cites: ['m1'],
  detail: '',
  clause: 'Ship the queue',
};
const unplaced = (line: boolean) => ({
  annotation_assessment: {
    ...DEPARTURE_READING,
    criteria: {
      goal: UNPLACED,
      ...(line
        ? {
            line_1: {
              result: 'not verifiable from available evidence',
              cites: [],
              detail: '',
              clause: 'Tests pass',
            },
          }
        : {}),
    },
  },
  annotation_reading_count: 1,
  ...(line ? {} : { annotation_line_1: '' }),
});
const scanOf = (extra: Record<string, unknown> = {}) => ({
  tool_reports: [
    {
      harness: 'claude',
      sid: 's1',
      window_start: 100,
      window_written_paths: 8,
      written_paths: 8,
      check_runs: 0,
      background: 0,
      passed: 0,
      failed: 0,
      not_recorded: 0,
      ci_passed: 0,
      ci_failed: 0,
      ci_not_recorded: 0,
      subagent_transcripts: 6,
      subagent_transcripts_unread: 0,
      ...extra,
    },
  ],
});

async function absenceOf(canvasElement: HTMLElement): Promise<HTMLElement> {
  const card = await drawn(canvasElement);
  return waitFor(() => {
    const node = card.querySelector<HTMLElement>('[data-next-progress-answer]');
    expect(node?.querySelector('[data-next-step-line]')).not.toBeNull();
    return node as HTMLElement;
  });
}
const stepWords = (answer: HTMLElement) =>
  (answer.querySelector('[data-next-step-line] p')?.textContent ?? '').replace(/\s+/g, ' ').trim();

export const SixHelpersChangedEightFilesAndNoCheckRan: Story = {
  ...scenario({
    session: unplaced(false),
    facts: [PERSON, ...EIGHT, HELPERS_DONE],
    work: {
      ...scanOf(),
      analysis_levels: [
        {
          ...analysisRow('claude', 'not_enough'),
          reasons: ['line-not-shown-by-a-check'],
          cites: [],
        },
      ],
    },
  }),
  play: async ({ canvasElement }) => {
    const answer = await absenceOf(canvasElement);
    await expect(within(answer).getByText("Can't tell")).toBeVisible();
    await expect(answer).toHaveTextContent(WRITES_NO_CHECK);
    await expect(answer).not.toHaveTextContent(GENERIC);
    await expect(stepWords(answer)).toContain('name a recorded result');
  },
};

export const FilesChangedWithNoCheckAfterThemUnderADoneLine: Story = {
  ...scenario({ session: unplaced(true), facts: [PERSON, ...EIGHT, HELPERS_DONE], work: scanOf() }),
  play: async ({ canvasElement }) => {
    const answer = await absenceOf(canvasElement);
    await expect(answer).toHaveTextContent(WRITES_NO_CHECK);
    await expect(answer).not.toHaveTextContent(GENERIC);
    await expect(stepWords(answer)).toBe(
      'Next step · Check progress again, or edit your goal to name a recorded result, such as a created issue, a merged pull request or a file.',
    );
  },
};

/* A check that passed after the last change is not "nothing ran", so the card keeps its generic sentence. */
export const ACheckAfterTheLastChangeKeepsTheGenericSentence: Story = {
  ...scenario({
    session: unplaced(true),
    facts: [PERSON, ...EIGHT, passedCheck('c2', 800), HELPERS_DONE],
    work: scanOf({ check_runs: 1, passed: 1 }),
  }),
  play: async ({ canvasElement }) => {
    const answer = await absenceOf(canvasElement);
    await expect(answer).toHaveTextContent(GENERIC);
    await expect(answer).not.toHaveTextContent('The agent changed');
  },
};

function receiptNotice(id: string, shown: boolean): Story {
  return {
    ...scenario({
      reading: { ...readingScenario([NOTICE]), receiptOnlyId: id },
      session: STORED_READING,
      facts: READ_FACTS,
    }),
    play: async ({ canvasElement }) => {
      const card = await drawn(canvasElement);
      await readingDrawn(card);
      await expect(rerun(canvasElement)).toHaveLength(2);
      await userEvent.click(rerun(canvasElement)[0] as HTMLElement);
      await waitFor(() => expect(card.querySelector('[data-next-analyzing]')).toBeVisible());
      const notice = card.querySelector('[data-next-reading-notice]');
      if (shown) await expect(notice).toHaveTextContent('Words go to: first.example');
      else await expect(notice).toBeNull();
      await expect(card.querySelector('[data-next-cockpit-action="reading-off"]')).toBeVisible();
    },
  };
}

export const ReaderSeesTheMatchingCheckRecipient = receiptNotice('j1', true);
export const ReaderSeesNoRecipientForBlankIds = receiptNotice('   ', false);

export const ReaderCannotRetryWithoutAProvider: Story = {
  ...scenario({
    session: STORED_READING,
    facts: READ_FACTS,
    route: { provider: '', note: 'No reader is available.' },
  }),
  play: async ({ canvasElement }) => {
    const card = await drawn(canvasElement);
    await readingDrawn(card);
    await expect(card).toHaveTextContent('No reader is available.');
    await expect(rerun(canvasElement)).toHaveLength(0);
  },
};

/* A stop still pending when the session has no reader: the warning replaces the promise that nothing is sent.
   It lives here, not with the one-story-per-reason route stories in Drift.stories.tsx, because it is a card
   state that happens to use a route. */
export const CheckStillStoppingWithoutReader: Story = {
  ...scenario({
    route: routeFor('not-installed'),
    payload: {
      reading: { consent: false, off: true, reason: 'model-calls-paused', pause_pending: 'check' },
    },
  }),
  play: async ({ canvasElement }) => {
    const card = await drawn(canvasElement);
    await expect(
      await within(card).findByText(/cannot yet confirm that a progress check has stopped/),
    ).toBeVisible();
    await expect(card).not.toHaveTextContent('Nothing is sent until');
  },
};
