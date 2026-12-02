import { openSessionTechnicalTab } from './sessionTechnical';
import type { Meta, StoryObj } from '@storybook/react-vite';
import { expect, waitFor, within } from 'storybook/test';
import { LEANS_DIFFER, UNCITED } from '../src/drift/sentences';
import {
  DEPARTURE_READING,
  DriftScenario,
  fact,
  passedCheck,
  type Scenario,
} from './drift.scenario';

/* A tentative lean beside Can't tell (owner ruling, 2026-12-01): where the record cannot settle a line and the
   model leans one way, the line says so in the owner's words with low confidence in the same line. It sits beside
   the Can't tell it qualifies, keeps the Can't tell icon, is never green and never a level, and the card
   summarises it only when every line leans the same way. A demoted row and the claims row never lean, and a lean
   away never offers Steer back. */

const meta = {
  title: 'Drift/A tentative lean beside Can’t tell',
  component: DriftScenario,
} satisfies Meta<typeof DriftScenario>;
export default meta;
type Story = StoryObj<typeof meta>;

const scenario = (value: Scenario): Pick<Story, 'args'> => ({ args: { scenario: value } });

const TOWARD = 'Leaning: in line with your goal · low confidence';
const AWAY = 'Leaning: away from your goal · low confidence';

const PERSON = fact('u1', 200, { type: 'user_message', by: 'person:me', summary: 'Ship it' });
const PASSED = passedCheck('c2', 600);
const CLAIM = fact('m1', 650, {
  type: 'agent_message',
  by: 'agent',
  summary: 'All green locally: the tests pass.',
});
const FACTS = [PERSON, PASSED, CLAIM];

const unsettled = (clause: string, lean?: string) => ({
  result: 'not verifiable from available evidence',
  cites: [],
  detail: '',
  clause,
  ...(lean ? { lean } : {}),
});
const read = (criteria: Record<string, unknown>) => ({
  annotation_assessment: { ...DEPARTURE_READING, scope: 'final', criteria },
  annotation_reading_count: 1,
});

const card = async (canvasElement: HTMLElement) =>
  within(canvasElement).findByRole('region', { name: 'Is it on track?' });

/* The card's own lean line, under its Can't tell, or null where it draws none. */
async function cardLean(canvasElement: HTMLElement): Promise<HTMLElement | null> {
  const progress = await card(canvasElement);
  await within(progress).findAllByText("Can't tell");
  return progress.querySelector<HTMLElement>('[data-next-progress-lean]');
}

async function rows(canvasElement: HTMLElement): Promise<HTMLElement> {
  await openSessionTechnicalTab('Evidence', canvasElement);
  return waitFor(() => {
    const node = canvasElement.querySelector<HTMLElement>('[data-next-result]');
    expect(node).not.toBeNull();
    return node as HTMLElement;
  });
}
const row = (root: HTMLElement, key: string) =>
  root.querySelector<HTMLElement>(`[data-next-result-row="${key}"]`) as HTMLElement;
const leanOf = (node: HTMLElement) => node.querySelector<HTMLElement>('[data-next-lean]');

/* A lean is quiet text: the row keeps the Can't tell glyph and no lean is ever green or a level. */
async function qualifiesCantTell(node: HTMLElement, words: string) {
  await expect(node).toHaveAttribute('data-next-result-state', 'cant-tell');
  await expect(node.querySelector('.next-cockpit-reading-result')?.textContent).toBe("Can't tell");
  const lean = leanOf(node);
  await expect(lean).not.toBeNull();
  await expect(lean?.textContent).toBe(words);
  await expect(lean).toBeVisible();
  await expect(getComputedStyle(lean as HTMLElement).color).toBe(
    getComputedStyle(node.querySelector('[data-next-reason]') ?? (lean as HTMLElement)).color,
  );
}

async function noLevel(canvasElement: HTMLElement) {
  const progress = await card(canvasElement);
  await expect(progress.querySelector('[data-next-drift-pill]')).toBeNull();
  await expect(progress.textContent).not.toMatch(/On track|off course/);
}

export const AGoalLeansInLineWithYourGoal: Story = {
  ...scenario({
    session: read({
      goal: unsettled('Ship the queue', 'consistent'),
      line_1: unsettled('Tests pass', 'consistent'),
    }),
    facts: FACTS,
  }),
  play: async ({ canvasElement }) => {
    await expect((await cardLean(canvasElement))?.textContent).toBe(TOWARD);
    await noLevel(canvasElement);
    const root = await rows(canvasElement);
    await qualifiesCantTell(row(root, 'goal'), TOWARD);
    await qualifiesCantTell(row(root, 'line_1'), TOWARD);
    const verdict = await waitFor(() => {
      const node = canvasElement.querySelector<HTMLElement>('[data-next-drift-verdict]');
      expect(node).not.toBeNull();
      return node as HTMLElement;
    });
    await expect(verdict).toHaveTextContent("Can't tell from what was read.");
    await expect(verdict.textContent).not.toContain('Leaning');
  },
};

export const ALineLeansAwayFromYourGoal: Story = {
  ...scenario({
    session: read({
      goal: unsettled('Ship the queue', 'departure'),
      line_1: unsettled('Tests pass', 'departure'),
    }),
    facts: FACTS,
  }),
  play: async ({ canvasElement }) => {
    await expect((await cardLean(canvasElement))?.textContent).toBe(AWAY);
    await noLevel(canvasElement);
    const root = await rows(canvasElement);
    await qualifiesCantTell(row(root, 'line_1'), AWAY);
    await expect(root.querySelectorAll('[data-next-departure]')).toHaveLength(0);
  },
};

export const LinesThatLeanDifferentWaysAreNotSummarised: Story = {
  ...scenario({
    session: read({
      goal: unsettled('Ship the queue', 'consistent'),
      line_1: unsettled('Tests pass', 'departure'),
    }),
    facts: FACTS,
  }),
  play: async ({ canvasElement }) => {
    const lean = await cardLean(canvasElement);
    await expect(lean?.textContent).toBe(LEANS_DIFFER);
    await expect(lean?.textContent).toBe('Lines lean different ways; see each line below.');
    const root = await rows(canvasElement);
    await qualifiesCantTell(row(root, 'goal'), TOWARD);
    await qualifiesCantTell(row(root, 'line_1'), AWAY);
  },
};

export const ARowAGuardDemotedHasNoLean: Story = {
  ...scenario({
    session: read({
      goal: unsettled('Ship the queue', 'departure'),
      line_1: { ...unsettled('Tests pass'), why: 'uncited' },
    }),
    facts: FACTS,
  }),
  play: async ({ canvasElement }) => {
    await expect((await cardLean(canvasElement))?.textContent).toBe(LEANS_DIFFER);
    const root = await rows(canvasElement);
    await qualifiesCantTell(row(root, 'goal'), AWAY);
    const demoted = row(root, 'line_1');
    await expect(demoted).toHaveAttribute('data-next-result-state', 'cant-tell');
    await expect(demoted.querySelector('[data-next-reason]')?.textContent).toBe(UNCITED);
    await expect(leanOf(demoted)).toBeNull();
    await expect(demoted.textContent).not.toContain('Leaning');
  },
};

export const TheClaimsRowNeverLeans: Story = {
  ...scenario({
    session: read({
      goal: unsettled('Ship the queue', 'consistent'),
      claims: {
        result: 'not shown by the record',
        cites: ['m1'],
        detail: '',
        clause: '',
      },
    }),
    facts: FACTS,
  }),
  play: async ({ canvasElement }) => {
    const root = await rows(canvasElement);
    await qualifiesCantTell(row(root, 'goal'), TOWARD);
    const claims = row(root, 'claims');
    await expect(claims).not.toBeNull();
    await expect(leanOf(claims)).toBeNull();
    await expect(claims.textContent).not.toContain('Leaning');
  },
};

export const ALeanAwayOffersNoSteerBack: Story = {
  ...scenario({
    session: read({
      goal: unsettled('Ship the queue', 'departure'),
      line_1: unsettled('Tests pass', 'departure'),
    }),
    facts: FACTS,
  }),
  play: async ({ canvasElement }) => {
    await expect((await cardLean(canvasElement))?.textContent).toBe(AWAY);
    const canvas = within(canvasElement);
    await expect(canvas.queryByRole('button', { name: 'Steer back' })).toBeNull();
    const root = await rows(canvasElement);
    await qualifiesCantTell(row(root, 'goal'), AWAY);
    await expect(canvas.queryByRole('button', { name: 'Steer back' })).toBeNull();
  },
};
