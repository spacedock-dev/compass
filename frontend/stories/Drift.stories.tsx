import { openSessionTechnicalTab } from './sessionTechnical';
import type { Meta, StoryObj } from '@storybook/react-vite';
import { expect, userEvent, waitFor, within } from 'storybook/test';
import {
  HARNESS_LIMIT,
  JOB_NOTE_SO_FAR,
  JOB_TITLE,
  LIVE_LEVEL_NAMES,
  NUDGE,
  UNCHECKED,
} from '../src/drift/sentences';
import { INTENT_EDITED } from '../src/intent/sentences';
import {
  analysisRow,
  DEPARTURE_READING,
  DriftScenario,
  readingScenario,
  failedCheck,
  fact,
  JOB,
  JOB_STEPS,
  passedCheck,
  STORED_READING,
  written,
  type Scenario,
} from './drift.scenario';
import { REASON_CASES, routeFor } from './drift.reasons';
import { neverDone, noCheckMark } from './drift.checks';
import { openInFlow } from './disclosure.flow';
import { settledLayout } from './settled-layout';

/* The Intent and drift card, held by stage, by harness and by route. Each story mounts the real page over a
   scripted backend and asserts what a reader sees: the words the card prints and the controls it draws. The
   strings come from the page's own sentence tables where they are one string, and are spelt out where the
   page composes them from a count or a number. Every story asserts a retired string ("Looks right",
   "Send to session") absent, and a result also asserts `Done` and a check mark absent, because a result is an
   account of the evidence and never that the work was done.

   Controls and words are found by role and accessible name. Where the page gives a part no role or name, the
   story reads the `data-` hook the page already draws on it, never a class name, and the line says why.
   Every story mounts a running session with the press open, as the server publishes it. */

const meta = {
  title: 'Drift/Stages, harness limits and no reader',
  component: DriftScenario,
} satisfies Meta<typeof DriftScenario>;
export default meta;
type Story = StoryObj<typeof meta>;

const scenario = (value: Scenario): Pick<Story, 'args'> => ({ args: { scenario: value } });

/* The buttons the page draws as primary. `data-variant` has no accessible equivalent: weight is only visual, so
   this is the one way to count it. The count is over the whole page. The header's Check progress is filled
   wherever it can run, and Is it on track? holds at most one primary of its own: its copy of Check progress
   before a reading, or Steer back (owner, 2026-11-24). The Raise control is the only other primary, and only
   for a session that is waiting on the reader. */
const primaries = (root: HTMLElement): HTMLElement[] => [
  ...root.querySelectorAll<HTMLElement>('[data-variant="primary"]'),
];

const button = (root: HTMLElement, name: string | RegExp) =>
  within(root).getByRole('button', { name });
const findButton = (root: HTMLElement, name: string | RegExp) =>
  within(root).findByRole('button', { name });

async function drawn(canvasElement: HTMLElement): Promise<HTMLElement> {
  return within(canvasElement).findByRole('region', { name: 'Is it on track?' });
}

/* The controls load with the facts, after the card itself: a story waits for the one it asserts. */
const sessionHeader = (card: HTMLElement) =>
  card.closest('article')?.querySelector<HTMLElement>('.next-session-detail-header') as HTMLElement;
const analyzeButton = (card: HTMLElement) => findButton(sessionHeader(card), /^Check progress$/);
const steerBack = (card: HTMLElement) => findButton(card, 'Steer back');

export const SentAndSettingsStayInFlow: Story = {
  ...scenario({
    unsaved: true,
    session: { annotation_goal_why: 'No goal typed for this session.' },
  }),
  play: async ({ canvasElement }) => {
    const card = await drawn(canvasElement);
    const inCard = within(card);
    const settings = await within(canvasElement).findByRole('button', {
      name: 'Show technical details',
    });
    await analyzeButton(card);
    const title = inCard.getByRole('heading', { name: 'Is it on track?' });
    const answer = await inCard.findByText('Not checked yet');
    const answerOffset = () =>
      settledLayout(() => answer.getBoundingClientRect().top - title.getBoundingClientRect().top);
    const before = await answerOffset();
    await userEvent.click(settings);
    await waitFor(() =>
      expect(within(canvasElement).getByRole('tabpanel', { name: 'Activity log' })).toBeVisible(),
    );
    await expect(Math.abs((await answerOffset()) - before)).toBeLessThan(2);
    await userEvent.click(settings);
    const sent = await inCard.findByRole('button', { name: /^What is sent/ });
    await openInFlow(sent, settings);
  },
};

/* The live monitor and Pause model calls sit behind Drift settings in the card's head, one press away. */
async function openSettings() {
  await openSessionTechnicalTab('AI use and privacy');
}

async function neverRetired(root: HTMLElement) {
  await expect(root.textContent).not.toContain('Looks right');
  await expect(root.textContent).not.toContain('Send to session');
}

/* A failed check counts for Steer back only after a message from the person, so each story that offers it
   carries one before the check. */
const FAILED = [failedCheck('c1', 500)];
const personSaid = (harness = 'claude') =>
  fact('u1', 200, { type: 'user_message', by: 'person:me', summary: 'Ship it' }, harness);
const PROMPT = personSaid();
const WRITES = [
  written('w1', 220, 'src/queue/worker.ts'),
  written('w2', 240, 'src/queue/index.ts'),
  written('w3', 260, 'tests/test_queue.py'),
];

/* Stage 1: no saved words. The first prompt is drafted into the goal box and marked as the prompt's, nothing
   is stored, and the press that reads it adopts it, so Analyze is the one primary. Save goal is live over
   the draft and stays quiet. */
export const IdleWithADraftedGoal: Story = {
  ...scenario({ unsaved: true }),
  play: async ({ canvasElement }) => {
    const card = await drawn(canvasElement);
    const page = within(canvasElement);
    const goal = await page.findByRole('textbox', { name: 'Goal' });
    await expect(goal).toHaveValue('Ship the queue worker');
    await expect(await page.findByText('Drafted from your first prompt · not saved')).toBeVisible();
    await expect(page.getByRole('button', { name: 'Save goal' })).not.toHaveAttribute(
      'aria-disabled',
      'true',
    );
    const analyze = await analyzeButton(card);
    await expect(analyze).not.toHaveAttribute('aria-disabled');
    await expect(within(card).queryByText(INTENT_EDITED)).toBeNull();
    await expect(primaries(canvasElement)).toEqual([analyze, button(card, /^Check progress$/)]);
    await neverRetired(canvasElement);
  },
};

/* The same stage once the reader edits the draft: Analyze would read words that are not saved, so it is
   refused with the step that lifts that. The refused control stays on the page in its primary weight, drawn
   hatched, so the one primary does not move while the words are saved. */
export const IdleWithAnEditedDraft: Story = {
  ...scenario({ unsaved: true }),
  play: async ({ canvasElement }) => {
    const card = await drawn(canvasElement);
    const goal = await within(canvasElement).findByRole('textbox', { name: 'Goal' });
    await userEvent.type(goal, ', then verify');
    await within(card).findByText(INTENT_EDITED);
    const analyze = button(sessionHeader(card), /^Check progress$/);
    await expect(analyze).toHaveAttribute('aria-disabled', 'true');
    await expect(primaries(canvasElement)).toEqual([analyze, button(card, /^Check progress$/)]);
    await neverRetired(canvasElement);
  },
};

const LIVE_HIGH = {
  harness: 'claude',
  sid: 's1',
  level: 'high',
  revision: 3,
  computed_at: 990,
  reasons: ['failed-check'],
  cites: ['c1'],
  rose_at: '',
  rose_from: '',
};

/* Stage 2, and the Claude Code harness row: the live monitor is the reader's switch, off until pressed, and
   its level is from checks and file paths with no model. Claude Code is the one harness with the level, the
   switch and Steer back together. The level has no role or name, so it is read by its `data-` hook. */
export const LiveMonitorAtHigh: Story = {
  ...scenario({ facts: [PROMPT, ...FAILED], work: { live_levels: [LIVE_HIGH] } }),
  play: async ({ canvasElement }) => {
    const card = await drawn(canvasElement);
    await openSettings();
    const monitor = await within(document.body).findByRole('switch', { name: 'Live monitor' });
    await expect(monitor).toHaveAttribute('aria-checked', 'false');
    await expect(card.querySelector('[data-next-drift-level]')).toBeNull();
    await userEvent.click(monitor);
    const progressLevel = await waitFor(() => {
      const node = card.querySelector('[data-next-drift-level]');
      expect(node).not.toBeNull();
      return node as HTMLElement;
    });
    await expect(progressLevel.querySelector('[data-next-drift-pill]')).toHaveTextContent(
      'Off course',
    );
    await expect(within(card).queryByRole('heading', { name: 'Recorded signals' })).toBeNull();
    const evidence = await openSessionTechnicalTab('Evidence', canvasElement);
    const signals = await evidence.findByRole('heading', { name: 'Recorded signals' });
    const level = signals.closest('[data-next-drift-level]') as HTMLElement;
    await expect(level).toHaveTextContent(
      new RegExp(`^${LIVE_LEVEL_NAMES['high']}Live estimate · \\d\\d:\\d\\d`),
    );
    await expect(level).toHaveTextContent(
      'Live estimate: reads test and build results and file paths, not what your goal says.',
    );
    await expect(level).toHaveTextContent(/pytest -q failed .* ago at #\d+/);
    await expect(level).toHaveTextContent('Result time not recorded.');
    await expect(evidence.getByText(NUDGE)).toBeVisible();
    await expect(within(card).queryByText(HARNESS_LIMIT)).toBeNull();
    const analyze = await analyzeButton(card);
    // A failed check with no departure from the intent offers no Steer back.
    await expect(within(card).queryByRole('button', { name: 'Steer back' })).toBeNull();
    await expect(primaries(canvasElement)).toEqual([analyze, button(card, /^Check progress$/)]);
    await neverRetired(canvasElement);
  },
};

/* Stage 3: the card says what is running, in the phases the server publishes, and stands Cancel where Analyze
   was, so no new press is offered. The steps are the producer's own words (`reading_slot.PHASE_TEXT`), which
   `drift.reasons.test.ts` holds. A step's state is only a `data-state`, with `aria-current` on the active one. */
export const Analyzing: Story = {
  ...scenario({ facts: FAILED, payload: { reading_jobs: { 'claude:s1': JOB } } }),
  play: async ({ canvasElement }) => {
    const card = await drawn(canvasElement);
    const box = await waitFor(() => {
      const node = card.querySelector<HTMLElement>('[data-next-analyzing]');
      expect(node).not.toBeNull();
      return node as HTMLElement;
    });
    await expect(within(box).getByText(JOB_TITLE)).toBeVisible();
    const steps = within(box).getAllByRole('listitem');
    await expect(steps.map((step) => [step.textContent, step.getAttribute('data-state')])).toEqual([
      [JOB_STEPS[0]?.text, 'done'],
      [JOB_STEPS[1]?.text, 'active'],
      [JOB_STEPS[2]?.text, 'todo'],
    ]);
    await expect(steps[1]).toHaveAttribute('aria-current', 'step');
    await expect(within(box).getByText(JOB_NOTE_SO_FAR)).toBeVisible();
    await expect(button(card, 'Cancel')).toBeVisible();
    await expect(
      within(canvasElement).queryByRole('button', { name: /^Check progress/ }),
    ).toBeNull();
    await noCheckMark(box);
    // The running analysis is the card's state, not a press to make: nothing on the page asks for one.
    await expect(primaries(canvasElement)).toHaveLength(0);
    await neverRetired(canvasElement);
  },
};

const DEPARTURE_LEVEL = { analysis_levels: [analysisRow('claude')] };

/* Stage 4: a result under a departure carries its level and leads with Steer back, the one primary, and
   offers the intent as the other way out. The model's own words about the departure are drawn, and the work
   is grouped by folder. A result's rows have no role beyond list items, so their state is read from the
   `data-next-result-state` hook and the card's level from `data-next-drift-level`. */
export const ResultUnderADeparture: Story = {
  ...scenario({
    session: STORED_READING,
    facts: [...WRITES, ...FAILED, passedCheck('c2', 600)],
    work: DEPARTURE_LEVEL,
  }),
  play: async ({ canvasElement }) => {
    const card = await drawn(canvasElement);
    await expect(
      await within(card).findByRole('heading', { name: 'Where it went off course' }),
    ).toBeVisible();
    await expect(card.querySelector('[data-next-drift-pill]')).toHaveTextContent('Off course');
    await expect(
      within(card).getByRole('button', { name: 'See the quote behind this' }),
    ).toBeVisible();
    await expect(within(card).queryByText(DEPARTURE_READING.criteria.goal.detail)).toBeNull();
    await openSessionTechnicalTab('Evidence', canvasElement);
    const evidence = canvasElement.querySelector('[data-next-technical-evidence]') as HTMLElement;
    const result = await waitFor(() => {
      const node = evidence.querySelector<HTMLElement>('[data-next-result]');
      expect(node).not.toBeNull();
      return node as HTMLElement;
    });
    const level = await waitFor(() => {
      const node = evidence.querySelector('[data-next-drift-level]');
      expect(node).not.toBeNull();
      return node as HTMLElement;
    });
    // The level word is the verdict sentence's, said once; the head keeps the source, and the read time is the
    // card header's.
    await expect(result.querySelector('[data-next-drift-verdict]')).toHaveTextContent(
      new RegExp(`^${LIVE_LEVEL_NAMES['high']}: `),
    );
    await expect(level).toHaveTextContent(/^Analysis/);
    await expect(level).toHaveTextContent(
      /From the progress check at .* each line of your goal against the tests, builds and messages it cited\./,
    );
    await expect(level).not.toHaveTextContent(/last run/);
    /* The level's reason is said under What the check read, with the rest of what it read, not between
       the meter and the answer (usability review, 2026-10-20). */
    await expect(level).not.toHaveTextContent(/pytest -q failed .* at #\d+/);
    await expect(
      result.querySelector('[data-next-read-section="session"]')?.textContent ?? '',
    ).toMatch(/pytest -q failed .* at #\d+/);
    await expect(level).not.toHaveTextContent('Live estimate');
    // The answer is said once, in the verdict sentence under the heading, and not again as a result heading.
    await expect(result.querySelector('[data-next-drift-verdict]')).toHaveTextContent(
      /1 departure/,
    );
    await expect(result.querySelector('[data-next-result-heading]')).toBeNull();
    await expect(within(result).getByText(DEPARTURE_READING.criteria.goal.detail)).toBeVisible();
    const goal = result.querySelector('[data-next-result-goal]') as HTMLElement;
    await expect(goal).toHaveAttribute('data-next-result-state', 'departs');
    const line = within(result)
      .getAllByRole('listitem')
      .find((item) => item.textContent?.includes('Tests pass')) as HTMLElement;
    await expect(line).toHaveAttribute('data-next-result-state', 'consistent');
    await expect(line).toHaveTextContent(/Consistent with #\d+/);
    // Where the work went is one of the things the analysis read, under its footer disclosure.
    await userEvent.click(within(result).getByRole('button', { name: 'What the check read' }));
    await waitFor(() => expect(within(result).getByText('Where the work went')).toBeVisible());
    await expect(within(result).getByText(/src\/queue/)).toBeVisible();
    const steer = await steerBack(card);
    await expect(button(card, 'Update my goal instead')).toBeVisible();
    const again = button(sessionHeader(card), 'Check progress again');
    await expect(primaries(canvasElement)).toEqual([again, steer]);
    // One press in two places: the header's and its outlined copy in the card.
    await expect(
      within(canvasElement).getAllByRole('button', { name: /^Check progress/ }),
    ).toHaveLength(2);
    await expect(button(sessionHeader(card), 'Check progress again')).toBeVisible();
    await neverDone(result);
    await neverRetired(canvasElement);
  },
};

export const UnavailableClassificationKeepsActivityAndAgentEvidence: Story = {
  ...scenario({
    harness: 'codex',
    session: {
      ...STORED_READING,
      codex_hold_version: null,
      codex_held_prompt_fields: null,
      annotation_assessment: {
        ...DEPARTURE_READING,
        criteria: {
          goal: {
            result: 'consistent with the evidence read',
            clause: 'Ship the queue',
            cites: ['reader', 'agent'],
          },
          line_1: DEPARTURE_READING.criteria.line_1,
        },
      },
    },
    facts: [
      fact(
        'reader',
        300,
        { ordinal: 1, type: 'user_message', by: 'person:me', summary: 'Keep the delivery queue.' },
        'codex',
      ),
      { ...passedCheck('agent', 400, 'codex'), ordinal: 2 },
      { ...passedCheck('c2', 600, 'codex'), ordinal: 3 },
    ],
  }),
  play: async ({ canvasElement }) => {
    await drawn(canvasElement);
    await openSessionTechnicalTab('Evidence', canvasElement);
    const goal = await waitFor(() => {
      const row = canvasElement.querySelector('[data-next-result-goal]');
      expect(row).not.toBeNull();
      return row as HTMLElement;
    });
    await expect(goal).toHaveTextContent('Consistent with #2');
    await expect(goal.querySelector('[data-next-cite="reader"]')).toBeNull();
    await openSessionTechnicalTab('Activity log', canvasElement);
    const log = await within(canvasElement).findByRole('tabpanel', { name: 'Activity log' });
    await expect(
      await within(log).findByText('Keep the delivery queue.', { exact: true }),
    ).toBeVisible();
  },
};

/* Stage 5: the card says the check is out of date and offers one control to run it again. Evidence keeps the
   specific record of what changed. */
export const StaleResult: Story = {
  ...scenario({
    session: STORED_READING,
    facts: [
      ...WRITES,
      ...FAILED,
      passedCheck('c2', 600),
      passedCheck('c3', 1200),
      fact('m1', 1250, { type: 'agent_message', by: 'agent' }),
    ],
  }),
  play: async ({ canvasElement }) => {
    const card = await drawn(canvasElement);
    await expect(await within(card).findByText('Out of date')).toBeVisible();
    await expect(card.querySelector('[data-next-drift-pill]')).toBeNull();
    const again = await findButton(sessionHeader(card), 'Check progress again');
    await expect(within(canvasElement).getAllByRole('button', { name: /^Check progress/ })).toEqual(
      [again, button(card, 'Check progress again')],
    );
    const evidence = await openSessionTechnicalTab('Evidence', canvasElement);
    await expect(await evidence.findByText('New work since this analysis.')).toBeVisible();
    await userEvent.click(evidence.getByRole('button', { name: 'What the check read' }));
    const arrived = await evidence.findByText('1 check, 1 message arrived since this analysis.');
    await waitFor(() => expect(arrived).toBeVisible());
    await expect(
      within(card).getByRole('heading', { name: 'What the earlier check found' }),
    ).toBeVisible();
    await expect(await steerBack(card)).toHaveAttribute('data-variant', 'default');
    await neverDone(card);
    await neverRetired(canvasElement);
  },
};

/* No reader on this machine (stage 6). The reason stands where Analyze would be and no inert Analyze is
   drawn, because there is no press to refuse. A failed check on the record is not a departure, so no Steer
   back stands beside the reason. */
async function noReaderStory(canvasElement: HTMLElement, card: HTMLElement, reason: string) {
  const note = REASON_CASES[reason]?.note as string;
  await expect(await within(card).findByText(note)).toBeVisible();
  await expect(within(canvasElement).queryByRole('button', { name: /^Check progress/ })).toBeNull();
  await expect(card).not.toHaveTextContent('Check progress');
  // A failed check alone offers no Steer back: it waits for a departure from the intent.
  await expect(within(card).queryByRole('button', { name: 'Steer back' })).toBeNull();
  await expect(primaries(canvasElement)).toHaveLength(0);
  await neverRetired(canvasElement);
}

/* One story per reason the producer can give a route, built by `routeStory`. `drift.reasons.test.ts` reads the
   reasons off the exported stories themselves, so one that is removed or commented out fails there. A reason
   with no reader draws its sentence where Analyze would be (stage 6 is the first of these). A reason with a
   reader draws Analyze, and says why this reader in "What is sent". */
function routeStory(reason: string): Story {
  const found = REASON_CASES[reason];
  if (!found) throw new Error(`no story fixture for route reason ${reason}`);
  const harness = found.harness;
  const checks = [personSaid(harness), failedCheck('c1', 500, harness)];
  return {
    ...scenario({ harness, facts: checks, route: routeFor(reason) }),
    play: async ({ canvasElement }) => {
      const card = await drawn(canvasElement);
      if (!found.provider) {
        await noReaderStory(canvasElement, card, reason);
        return;
      }
      const analyze = await analyzeButton(card);
      const note = within(card).getByText(found.note, { exact: false });
      await expect(note).not.toBeVisible();
      const sent = button(card, found.fallback ? `What is sent to ${found.label}` : 'What is sent');
      await userEvent.click(sent);
      await waitFor(() => expect(note).toBeVisible());
      await expect(primaries(canvasElement)).toEqual([analyze, button(card, /^Check progress$/)]);
      await neverRetired(canvasElement);
    },
  };
}

export const OwnHarnessReads: Story = routeStory('own-harness');
export const HarnessWithNoProducerIsReadByCodex: Story = routeStory('no-own-producer');
export const ClaudeCodeMissingFallsBackToCodex: Story = routeStory('fallback-not-installed');
export const ClaudeCodeUnqualifiedFallsBackToCodex: Story = routeStory('fallback-not-qualified');
export const NoReaderNeitherInstalled: Story = routeStory('not-installed');
export const NoReaderClaudeMissingCodexUnqualified: Story = routeStory(
  'not-installed-other-not-qualified',
);
export const NoReaderClaudeUnqualifiedCodexMissing: Story = routeStory(
  'not-qualified-other-not-installed',
);
export const NoReaderNeitherQualified: Story = routeStory('not-qualified');

/* Harness limits. Compass reads work results from Claude Code, Codex, Pi and OMP only, the live estimate from
   Claude Code only, and corrections for Claude Code only; a card for any other harness says so and draws no level,
   because a level from work it cannot read would measure nothing. Claude Code's own row is the live monitor
   story above. */

/* Pi and OMP have work results and so a level, but only from an analysis: there is no live estimate to switch on,
   and no correction to steer back with. */
async function showsAnalysisLevelOnly(canvasElement: HTMLElement) {
  const card = await drawn(canvasElement);
  await waitFor(() =>
    expect(card.querySelector('[data-next-drift-pill]')).toHaveTextContent('Off course'),
  );
  const evidence = await openSessionTechnicalTab('Evidence', canvasElement);
  await expect(await evidence.findByText(/^High: 1 departure/)).toBeVisible();
  await expect(evidence.queryByText(HARNESS_LIMIT)).toBeNull();
  const privacy = await openSessionTechnicalTab('AI use and privacy', canvasElement);
  await expect(privacy.queryByRole('switch', { name: 'Live monitor' })).toBeNull();
  await expect(within(card).queryByRole('button', { name: 'Steer back' })).toBeNull();
  await expect(card).not.toHaveTextContent('Live estimate');
  // There is nothing to steer with, so the only primary is the header's Check progress again.
  await expect(primaries(canvasElement)).toEqual([
    button(sessionHeader(card), 'Check progress again'),
  ]);
  await neverRetired(canvasElement);
}

export const PiShowsAnalysisLevelWithNoSwitchAndNoSteerBack: Story = {
  ...scenario({
    harness: 'pi',
    session: STORED_READING,
    facts: [...WRITES, failedCheck('c1', 500, 'pi'), passedCheck('c2', 600, 'pi')],
    work: { analysis_levels: [analysisRow('pi')] },
  }),
  play: ({ canvasElement }) => showsAnalysisLevelOnly(canvasElement),
};

/* OMP's checks as its collector publishes them: a `result` with the bash call as its source, never the
   `tool_report` Claude Code and Codex publish. */
const ompCheck = (id: string, at: number, result: 'failed' | 'passed', summary: string) =>
  fact(
    id,
    at,
    {
      type: 'result',
      subject: 'check',
      result,
      result_source: `${result} flag`,
      summary,
      evidence: { source: 'OMP bash tool call and paired result', confidence: 'exact' },
    },
    'omp',
  );
export const OmpShowsAnalysisLevelAndTheChecksItRan: Story = {
  ...scenario({
    harness: 'omp',
    session: STORED_READING,
    payload: { harnesses: [{ key: 'omp', label: 'OMP' }] },
    facts: [
      personSaid('omp'),
      ompCheck('c1', 500, 'failed', 'pytest -q'),
      ompCheck('c2', 600, 'passed', 'ruff check .'),
    ],
    work: { analysis_levels: [analysisRow('omp')] },
  }),
  play: async ({ canvasElement }) => {
    await showsAnalysisLevelOnly(canvasElement);
    const activity = await openSessionTechnicalTab('Activity log', canvasElement);
    await expect(await activity.findByText('pytest -q')).toBeVisible();
    await expect(activity.getByText('ruff check .')).toBeVisible();
    const about = await activity.findByRole('button', { name: /About this record/ });
    if (about.getAttribute('aria-expanded') !== 'true') await userEvent.click(about);
    await waitFor(() =>
      expect(canvasElement).toHaveTextContent(
        'Compass reads work results from Claude Code, Codex, Pi and OMP only. OMP publishes demonstrated work results, and they are read here.',
      ),
    );
  },
};

/* A Codex session's failing test is a check on its page, as its rollout recorded it: the failed row, read from
   the command's exit code, and the record's own line saying what Codex's record holds. There is no live
   estimate and no Steer back on Codex, and the harness limit that stood here before is gone.
   ([the amendment](../../docs/design-reading-a-session.md#amended-2026-10-30-owner-dec-23-applied-to-codex)) */
const CODEX_FAILED = fact(
  'c1',
  500,
  {
    subject: 'check',
    result: 'failed',
    result_source: 'flag',
    summary: 'pytest -q',
    source: 'Codex command and its exit status',
  },
  'codex',
);
export const CodexShowsAFailedCheck: Story = {
  ...scenario({ harness: 'codex', facts: [personSaid('codex'), CODEX_FAILED] }),
  play: async ({ canvasElement }) => {
    const card = await drawn(canvasElement);
    const canvas = within(canvasElement);
    /* The row is the failed check's own in Activity log, found by the fact it was drawn from; its mark is a
       CSS-drawn glyph on an empty span, so the row is what is seen and the mark's name is what is read. */
    await userEvent.click(
      await canvas.findByRole('button', { name: /^(Show|Hide) technical details$/ }),
    );
    const row = await waitFor(
      () => {
        const node = canvasElement.querySelector<HTMLElement>('[data-next-entry-id="c1"]');
        if (!node) throw new Error('no row for the failed check');
        return node;
      },
      { timeout: 8000 },
    );
    await waitFor(() => expect(row).toBeVisible(), { timeout: 8000 });
    await expect(row).toHaveTextContent('pytest -q');
    await expect(within(row).getByLabelText('Failed, as the tool reported')).toBeInTheDocument();
    await expect(within(card).queryByText(HARNESS_LIMIT)).toBeNull();
    await expect(within(canvasElement).queryByRole('switch')).toBeNull();
    await expect(within(card).queryByRole('button', { name: 'Steer back' })).toBeNull();
    const about = await canvas.findByRole('button', { name: /About this record/ });
    if (about.getAttribute('aria-expanded') !== 'true') await userEvent.click(about);
    await waitFor(() =>
      expect(canvasElement).toHaveTextContent(
        'Compass reads work results from Claude Code, Codex, Pi and OMP only.',
      ),
    );
    await expect(canvasElement).toHaveTextContent('Codex records the checks a session ran');
    await expect(canvasElement).not.toHaveTextContent(
      'Compass reads work results from Claude Code and Pi only.',
    );
    await expect(canvasElement).not.toHaveTextContent(
      'Codex publishes no demonstrated work results',
    );
    await neverDone(card);
  },
};

/* A Codex subagent's failing test is a check on the session's page, read from the child's own rollout and
   labelled as the subagent's by its source, as a Claude Code subagent's is. The record's line says its
   subagents' commands are included only where the scan read every one of them, and says how many were not read
   where any was.
   ([the amendment](../../docs/design-reading-a-session.md#amended-2026-10-30-owner-dec-23-applied-to-codex)) */
const codexSubagentsRead = (read: number, unread: number): Record<string, unknown> => ({
  tool_reports: [
    {
      harness: 'codex',
      sid: 's1',
      subagent_transcripts: read,
      subagent_transcripts_unread: unread,
    },
  ],
});
const CODEX_SUBAGENT_FAILED = {
  ...fact(
    'c2',
    500,
    {
      subject: 'check',
      result: 'failed',
      result_source: 'flag',
      summary: 'pytest -q',
      evidence: { source: 'Codex subagent command and its exit status', confidence: 'exact' },
    },
    'codex',
  ),
  worker_kind: 'subagent',
};
export const CodexShowsASubagentsFailedCheck: Story = {
  ...scenario({
    harness: 'codex',
    facts: [personSaid('codex'), CODEX_SUBAGENT_FAILED],
    work: codexSubagentsRead(1, 0),
  }),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await drawn(canvasElement);
    await userEvent.click(
      await canvas.findByRole('button', { name: /^(Show|Hide) technical details$/ }),
    );
    const row = await waitFor(
      () => {
        const node = canvasElement.querySelector<HTMLElement>('[data-next-entry-id="c2"]');
        if (!node) throw new Error('no row for the subagent check');
        return node;
      },
      { timeout: 8000 },
    );
    await waitFor(() => expect(row).toBeVisible(), { timeout: 8000 });
    await expect(row).toHaveTextContent('pytest -q');
    await expect(within(row).getByLabelText('Failed, as the tool reported')).toBeInTheDocument();
    await expect(row).toHaveTextContent('Codex subagent command and its exit status');
    const about = await canvas.findByRole('button', { name: /About this record/ });
    if (about.getAttribute('aria-expanded') !== 'true') await userEvent.click(about);
    await waitFor(() =>
      expect(canvasElement).toHaveTextContent('its subagents’ included and labelled as theirs'),
    );
    await expect(canvasElement).not.toHaveTextContent('reads no subagent’s commands');
  },
};

export const CodexSaysHowManySubagentsWereNotRead: Story = {
  ...scenario({
    harness: 'codex',
    facts: [personSaid('codex'), CODEX_SUBAGENT_FAILED],
    work: codexSubagentsRead(1, 1),
  }),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await drawn(canvasElement);
    await userEvent.click(
      await canvas.findByRole('button', { name: /^(Show|Hide) technical details$/ }),
    );
    const about = await canvas.findByRole('button', { name: /About this record/ });
    if (about.getAttribute('aria-expanded') !== 'true') await userEvent.click(about);
    await waitFor(() =>
      expect(canvasElement).toHaveTextContent(
        'and they are listed here, except those of 1 subagent that was not read.',
      ),
    );
    await expect(canvasElement).not.toHaveTextContent('its subagents’ included');
  },
};

/* Antigravity: the sentence in place of a level, and neither a meter nor a switch. Analyze is still offered,
   because a reading needs the saved words and the messages, not work results. The meter and its scale are
   decorative and hidden from assistive tech, so their absence is read from their words. */
const limited = (harness: 'antigravity'): Story => ({
  ...scenario({ harness, facts: [personSaid(harness), failedCheck('c1', 500, harness)] }),
  play: async ({ canvasElement }) => {
    const card = await drawn(canvasElement);
    await expect(await within(card).findByText(UNCHECKED)).toBeVisible();
    const evidence = await openSessionTechnicalTab('Evidence', canvasElement);
    await expect(await evidence.findByText(HARNESS_LIMIT)).toBeVisible();
    await expect(card.querySelector('[data-next-drift-level]')).toBeNull();
    for (const word of Object.values(LIVE_LEVEL_NAMES)) {
      await expect(within(card).queryByText(word)).toBeNull();
    }
    const privacy = await openSessionTechnicalTab('AI use and privacy', canvasElement);
    await expect(privacy.queryByRole('switch', { name: 'Live monitor' })).toBeNull();
    await expect(within(card).queryByRole('button', { name: 'Steer back' })).toBeNull();
    const analyze = await analyzeButton(card);
    await expect(primaries(canvasElement)).toEqual([analyze, button(card, /^Check progress$/)]);
    await neverRetired(canvasElement);
  },
});

export const AntigravitySaysItCannotReadWork: Story = limited('antigravity');

const firstNotice = {
  kind: 'reading',
  provider: 'claude',
  destination: 'first.example',
  content: 4,
  tool_output: 'tools.example',
  at: 1000,
};

const noticeSequence = readingScenario([
  firstNotice,
  null,
  { ...firstNotice, destination: 'changed.example', at: 1100 },
]);
export const FirstPressRunsAndNoticesRepeatOnlyWhenChanged: Story = {
  ...scenario({ reading: noticeSequence }),
  play: async ({ canvasElement }) => {
    const card = await drawn(canvasElement);
    await userEvent.click(await analyzeButton(card));
    await within(card).findByText(JOB_TITLE);
    const notice = card.querySelector<HTMLElement>('[data-next-reading-notice]') as HTMLElement;
    await expect(notice).toBeVisible();
    await expect(notice).toHaveTextContent('Words go to: first.example');
    await expect(notice).toHaveTextContent('Provider: Claude Code');
    await expect(notice).toHaveTextContent('The agent messages and tool output are included.');
    await expect(notice).toHaveTextContent('Tool output goes to: tools.example');
    await expect(within(notice).getByRole('button', { name: 'Pause all AI use' })).toBeVisible();
    await expect(noticeSequence.posts).toHaveLength(1);
    await expect(noticeSequence.posts[0]).not.toHaveProperty('allow');
    await expect(notice.contains(document.activeElement)).toBe(false);
    await noticeSequence.finish?.();
    await userEvent.click(await analyzeButton(card));
    await within(card).findByText(JOB_TITLE);
    await expect(noticeSequence.posts).toHaveLength(2);
    await expect(card.querySelector('[data-next-reading-notice]')).toBeNull();
    await noticeSequence.finish?.();
    await userEvent.click(await analyzeButton(card));
    await within(card).findByText(JOB_TITLE);
    const changed = card.querySelector<HTMLElement>('[data-next-reading-notice]') as HTMLElement;
    await expect(changed).toBeVisible();
    await expect(changed).toHaveTextContent('Words go to: changed.example');
    await expect(changed).not.toHaveTextContent('first.example');
    await expect(noticeSequence.posts).toHaveLength(3);
  },
};

export const ReaderWaitsWhilePauseChecksForWrites: Story = {
  ...scenario({
    payload: {
      reading: { consent: false, off: true, reason: 'model-calls-paused', pause_pending: 'sweep' },
    },
  }),
  play: async ({ canvasElement }) => {
    const card = await drawn(canvasElement);
    await expect(
      await within(card).findByText(/cannot yet confirm that a model call has stopped/),
    ).toBeVisible();
    await expect(within(card).queryByText(/Nothing is sent until/)).toBeNull();
  },
};

export const ReaderPausesAsACheckStarts: Story = {
  ...scenario({
    payload: {
      reading: { consent: false, off: true, reason: 'model-calls-paused', pause_pending: 'check' },
    },
  }),
  play: async ({ canvasElement }) => {
    const card = await drawn(canvasElement);
    await expect(
      await within(card).findByText(/cannot yet confirm that a progress check has stopped/),
    ).toBeVisible();
    await expect(within(card).queryByText(/Nothing is sent until/)).toBeNull();
  },
};

const pendingCheck = {
  consent: false,
  off: true,
  reason: 'model-calls-paused',
  pause_pending: 'check',
};
export const CheckStillStoppingWithRunningJob: Story = {
  ...scenario({ payload: { reading: pendingCheck, reading_jobs: { 'claude:s1': JOB } } }),
  play: async ({ canvasElement }) => {
    const card = await drawn(canvasElement);
    await within(card).findByText(JOB_TITLE);
    await expect(
      await within(card).findByText(/cannot yet confirm that a progress check has stopped/),
    ).toBeVisible();
    await expect(card).not.toHaveTextContent('Nothing is sent until');
  },
};

const offReading = readingScenario([firstNotice]);
export const ModelCallsPausedUntilResume: Story = {
  ...scenario({
    reading: offReading,
    payload: { reading: { consent: false, off: true, reason: 'model-calls-paused' } },
  }),
  play: async ({ canvasElement }) => {
    const card = await drawn(canvasElement);
    await expect(
      await within(card).findByText('AI use is paused. Nothing is sent until you resume.'),
    ).toBeVisible();
    /* Analyze stays in its place, refused; Resume is the Drift card head's alone (usability review,
       2026-10-20). */
    await expect(
      within(sessionHeader(card)).getByRole('button', { name: 'Check progress' }),
    ).toHaveAttribute('aria-disabled', 'true');
    await expect(within(card).getAllByRole('button', { name: 'Resume AI use' })).toHaveLength(1);
    const on = within(card).getByRole('button', { name: 'Resume AI use' });
    await expect(on).toBeVisible();
    await expect(card.querySelector('header')?.contains(on)).toBe(true);
    await expect(card).toHaveTextContent(
      'Pause stops Compass from sending session text to Claude Code or Codex until you resume. It cannot undo charges for text already sent.',
    );
    await expect(offReading.posts).toHaveLength(0);
    await userEvent.click(on);
    await waitFor(() =>
      expect(
        within(sessionHeader(card)).getByRole('button', { name: 'Check progress' }),
      ).not.toHaveAttribute('aria-disabled', 'true'),
    );
    await expect(card.querySelector('[data-next-analyzing]')).toBeNull();
    await expect(offReading.posts).toHaveLength(1);
    await expect(offReading.posts[0]).toEqual({ consent: 'on', press: true, observer_model: 1 });
  },
};

export const ReadingsOffWithARunningJobAndAnOpenDirection: Story = {
  ...scenario({
    facts: [
      fact('u1', 1000, { type: 'user_message', by: 'person:me', summary: 'Also add retries.' }),
    ],
    payload: {
      reading: { consent: false, off: true, reason: 'model-calls-paused' },
      reading_jobs: { 'claude:s1': JOB },
    },
  }),
  play: async ({ canvasElement }) => {
    const card = await drawn(canvasElement);
    await within(card).findByText(JOB_TITLE);
    await expect(
      await within(card).findByText(/sent this message later|messages after your goal/),
    ).toBeVisible();
    // One box and one Cancel: the off state does not draw a second job box beside the question.
    await expect(within(card).getAllByText(JOB_TITLE)).toHaveLength(1);
    await expect(within(card).getAllByRole('button', { name: 'Cancel' })).toHaveLength(1);
    await expect(
      within(card).getByText('AI use is paused. Nothing is sent until you resume.'),
    ).toBeVisible();
    // Resume changes permission alone while the earlier analysis unwinds.
    await expect(within(card).getByRole('button', { name: 'Resume AI use' })).toBeVisible();
  },
};

function runningAfterRefusal(id: string, own = false): Story {
  const reading = readingScenario([firstNotice]);
  const refusal = {
    posts: 0,
    status: 409 as const,
    body: { ok: false, reason: 'annotation-store-busy' },
    after: {
      reading_jobs: {
        'claude:s1': {
          ...JOB,
          id,
          ...(own ? { notice: { ...firstNotice, destination: 'second.example' } } : {}),
        },
      },
    },
  };
  return {
    ...scenario({ reading, readingRefusal: refusal }),
    play: async ({ canvasElement }) => {
      const card = await drawn(canvasElement);
      await userEvent.click(await analyzeButton(card));
      await within(card).findByText('Words go to: first.example');
      await reading.finish?.();
      await userEvent.click(await analyzeButton(card));
      await waitFor(() => expect(refusal.posts).toBe(1));
      await reading.finish?.();
      await within(card).findByText(JOB_TITLE);
      const notice = card.querySelector('[data-next-reading-notice]');
      if (own) await expect(notice).toHaveTextContent('Words go to: second.example');
      else if (id === 'notice-0')
        await expect(notice).toHaveTextContent('Words go to: first.example');
      else {
        await expect(notice).toBeNull();
        await expect(card).not.toHaveTextContent('Words go to:');
      }
      await expect(within(card).getByRole('button', { name: 'Pause all AI use' })).toBeVisible();
    },
  };
}
export const ReaderSeesNoRecipientForAnotherJob = runningAfterRefusal('other');
export const ReaderSeesMatchingReceipt = runningAfterRefusal('notice-0');
export const ReaderSeesJobsOwnRecipient = runningAfterRefusal('notice-0', true);
