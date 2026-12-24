import type { Meta, StoryObj } from '@storybook/react-vite';
import { expect, userEvent, waitFor, within } from 'storybook/test';
import { STORE_BUSY_PRESS, STORE_UNREADABLE_PRESS } from '../src/drift/sentences';
import { DriftScenario, fact, healthyRoute, type Scenario } from './drift.scenario';

/* A refused Check progress press names the cause beside the button and starts no job. */

const meta = {
  title: 'Drift/Store refusal',
  component: DriftScenario,
} satisfies Meta<typeof DriftScenario>;
export default meta;
type Story = StoryObj<typeof meta>;

const scenario = (value: Scenario): Pick<Story, 'args'> => ({ args: { scenario: value } });
const PERSON = fact('u1', 200, { type: 'user_message', by: 'person:me', summary: 'Ship it' });

/* The server's own sentence for an annotation file it could not read (`annotation_words.STORE_UNREADABLE`). */
const NOTICE =
  'Compass could not read compass-annotations.json, so what you typed against sessions cannot be shown and nothing will be saved over it. Move or repair that file to save again.';

async function pressAnalyze(canvasElement: HTMLElement): Promise<HTMLElement> {
  const card = await within(canvasElement).findByRole('region', { name: 'Is it on track?' });
  await userEvent.click(
    (
      await within(card.closest('article') as HTMLElement).findAllByRole('button', {
        name: 'Check progress',
      })
    )[0] as HTMLElement,
  );
  return card;
}

export const BusyStoreSaysSoAndStartsNothing: Story = {
  ...scenario({
    facts: [PERSON],
    readingRefusal: {
      status: 503,
      body: { ok: false, reason: 'annotation-store-busy' },
      posts: 0,
    },
  }),
  play: async ({ canvasElement, args }) => {
    const card = await pressAnalyze(canvasElement);
    const said = await within(card).findByRole('status');
    await expect(said).toHaveTextContent(STORE_BUSY_PRESS);
    await expect(card).not.toHaveTextContent('Could not confirm the reading');
    await expect(card).not.toHaveTextContent('has not been retried');
    // The sentence and the live region are one node, so the two cannot disagree.
    await expect(within(card).getAllByText(STORE_BUSY_PRESS)).toHaveLength(1);
    await expect(args.scenario.readingRefusal?.posts).toBe(1);
    await expect(card.querySelector('[data-next-analyzing]')).toBeNull();
  },
};

export const UnreadableStoreSaysSoAndPointsAtTheCardNotice: Story = {
  ...scenario({
    facts: [PERSON],
    readingRefusal: {
      status: 503,
      body: { ok: false, reason: 'annotation-store-unavailable' },
      after: { annotate_unreadable: NOTICE },
      posts: 0,
    },
  }),
  play: async ({ canvasElement }) => {
    const card = await pressAnalyze(canvasElement);
    const said = await within(card).findByRole('status');
    await expect(said).toHaveTextContent(STORE_UNREADABLE_PRESS);
    await expect(card).not.toHaveTextContent('Could not confirm the reading');
    // The notice the sentence points at is drawn on the Intent card, with the repair step.
    const intent = await within(canvasElement).findByRole('region', { name: 'Goal' });
    await waitFor(() =>
      expect(intent).toHaveTextContent('Move or repair that file to save again.'),
    );
    const answer = card.querySelector('[data-next-progress-answer]');
    await expect(answer).toBeVisible();
    await expect(answer?.textContent?.trim()).toBe(NOTICE);
    await expect(
      card.querySelector('[data-next-drift-pill], .next-session-drift-meter'),
    ).toBeNull();
    await expect(canvasElement.querySelector('[data-next-session-progress]')).toBeNull();
  },
};

const RELOAD =
  'Compass could not confirm what this check would send. No check started. Reload this page and review What is sent.';
const REVIEW =
  'Check settings changed. No check started. Review What is sent, then press Check progress again.';

export const ReaderMustReloadAnOutdatedPage: Story = {
  ...scenario({
    board: {},
    facts: [PERSON],
    readingRefusal: {
      status: 400,
      body: {
        ok: false,
        produced: false,
        reason: 'page-outdated',
        route: { provider: '', reason: 'page-outdated', note: RELOAD },
      },
      posts: 0,
    },
  }),
  play: async ({ canvasElement, args }) => {
    const card = await pressAnalyze(canvasElement);
    await expect(await within(card).findByText(RELOAD)).toBeVisible();
    await args.scenario.board?.refresh?.();
    await expect(card.querySelector('[data-next-step-line]')).toHaveTextContent(
      'Reload this page and review What is sent.',
    );
    await expect(card).not.toHaveTextContent('CLI working');
    await expect(card).not.toHaveTextContent(REVIEW);
    await expect(card).not.toHaveTextContent('Reload this page before resuming model calls');
    await expect(
      within(canvasElement).queryAllByRole('button', { name: 'Check progress' }),
    ).toHaveLength(0);
    await expect(args.scenario.readingRefusal?.posts).toBe(1);
  },
};

export const ReaderReviewsTheChangedSettingsBeforePressingAgain: Story = {
  ...scenario({
    facts: [PERSON],
    readingRefusal: {
      status: 409,
      body: {
        ok: false,
        produced: false,
        reason: 'send-settings-changed',
        route: { ...healthyRoute('claude'), consent_token: 'b'.repeat(64), ci_read: 'off' },
      },
      posts: 0,
    },
  }),
  play: async ({ canvasElement, args }) => {
    const card = await pressAnalyze(canvasElement);
    await expect(await within(card).findByText(REVIEW)).toBeVisible();
    await expect(card).not.toHaveTextContent(RELOAD);
    await expect(card).not.toHaveTextContent('A reading is already in progress');
    await expect(within(card).getByRole('button', { name: 'What is sent' })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
    await waitFor(() =>
      expect(
        within(card).getByText('Pull request checks are not read from GitHub or GitLab.'),
      ).toBeVisible(),
    );
    await expect(card).not.toHaveTextContent('with your gh or glab login');
    await expect(args.scenario.readingRefusal?.posts).toBe(1);
  },
};

export const ReaderUpdatesABoardThatCannotConfirmTheSettings: Story = {
  ...scenario({
    facts: [PERSON],
    route: { ...healthyRoute('claude'), consent_token: undefined },
    readingRefusal: {
      status: 400,
      body: { ok: false, reason: 'page-outdated' },
      posts: 0,
    },
  }),
  play: async ({ canvasElement, args }) => {
    const card = await pressAnalyze(canvasElement);
    await expect(
      await within(card).findByText(
        'Compass could not confirm what this check would send. No check started. Update and restart Compass on the computer running the board.',
      ),
    ).toBeVisible();
    await expect(card).not.toHaveTextContent(RELOAD);
    await expect(card).not.toHaveTextContent(REVIEW);
    await expect(args.scenario.readingRefusal?.posts).toBe(0);
  },
};
