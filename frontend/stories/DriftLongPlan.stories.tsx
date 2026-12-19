import type { Meta, StoryObj } from '@storybook/react-vite';
import { expect, userEvent, waitFor, within } from 'storybook/test';
import { LONG_PLAN } from '../test/longPlan';
import { DriftScenario, healthyRoute, readingScenario } from './drift.scenario';
import { openSessionTechnicalTab } from './sessionTechnical';

const meta = { title: 'Drift/Long analysis preview', component: DriftScenario } satisfies Meta<
  typeof DriftScenario
>;
export default meta;
type Story = StoryObj<typeof meta>;
const preview = { descriptor: LONG_PLAN, gets: 0 };
const reading = readingScenario([]);
export const ExplicitPreviewThenOneStart: Story = {
  args: { scenario: { longPlan: preview, reading } },
  play: async ({ canvasElement }) => {
    const checks = await openSessionTechnicalTab('Check settings', canvasElement);
    const options = await checks.findByRole('button', {
      name: 'Long check for very long sessions',
    });
    await expect(preview.gets).toBe(0);
    await expect(reading.posts).toHaveLength(0);
    options.focus();
    await userEvent.keyboard('{Enter}');
    const start = await checks.findByRole('button', { name: 'Start long analysis' });
    await expect(preview.gets).toBe(1);
    await expect(reading.posts).toHaveLength(0);
    await expect(canvasElement).toHaveTextContent('not process RSS');
    await expect(canvasElement).toHaveTextContent(
      'Source and analysis preparation: 60 seconds maximum.',
    );
    await expect(canvasElement).toHaveTextContent('model waits are excluded');
    await expect(canvasElement).toHaveTextContent('not a guarantee');
    await expect(canvasElement).toHaveTextContent('17 model calls total');
    await expect(canvasElement).toHaveTextContent('GitHub checks: enabled');
    start.focus();
    await userEvent.keyboard('{Enter}');
    await expect(reading.posts).toHaveLength(1);
    await expect(reading.posts[0]).toMatchObject({ mode: 'long', plan_binding: LONG_PLAN.binding });
    await expect(start).toHaveAttribute('aria-disabled', 'true');
    await userEvent.keyboard('{Enter}');
    await expect(reading.posts).toHaveLength(1);
    await expect(preview.gets).toBe(1);
  },
};
const unavailable = {
  descriptor: {
    ...LONG_PLAN,
    can_start: false,
    reason: 'allowance-unavailable',
    allowance: { ...LONG_PLAN.allowance, state: 'paused' },
  },
  gets: 0,
};
const idle = readingScenario([]);
const adoptionPreview = { descriptor: LONG_PLAN, gets: 0 };
const adoptionReading = readingScenario([]);
const adoption = {
  posts: [] as Record<string, unknown>[],
  refreshedPlan: {
    ...LONG_PLAN,
    binding: 'b'.repeat(64),
    intent: { ...LONG_PLAN.intent, revision: 4, start_at: 100 },
  },
};
export const DraftedGoalSavesThenRequiresFreshPreview: Story = {
  args: {
    scenario: {
      longPlan: adoptionPreview,
      reading: adoptionReading,
      goalAdoption: adoption,
      session: {
        annotation_goal: '',
        annotation_goal_source: '',
        first_prompt: 'Ship the queue',
        first_prompt_at: 100,
      },
    },
  },
  play: async ({ canvasElement }) => {
    const checks = await openSessionTechnicalTab('Check settings', canvasElement);
    await userEvent.click(
      await checks.findByRole('button', { name: 'Long check for very long sessions' }),
    );
    await userEvent.click(await checks.findByRole('button', { name: 'Start long analysis' }));
    await waitFor(() =>
      expect(checks.getByText(/Your goal was saved. Refresh the long preview/)).toBeVisible(),
    );
    await expect(
      checks.getByText(/Your goal was saved. Refresh the long preview/),
    ).toHaveTextContent('reading window');
    await expect(adoptionReading.posts).toHaveLength(0);
    await expect(adoption.posts).toHaveLength(1);
    await expect(adoption.posts[0]).toMatchObject({
      adopt: 'first-prompt',
      expected_prompt: 'Ship the queue',
      expected_prompt_at: 100,
      expected_revision: 3,
    });
    await expect(adoptionPreview.gets).toBe(1);
    const goal = within(await within(canvasElement).findByRole('region', { name: 'Goal' }));
    await expect(goal.getByText('Ship the queue', { exact: true })).toBeVisible();
    await expect(goal.getByText(/^From your first prompt · saved/)).toBeVisible();
    await userEvent.click(await checks.findByRole('button', { name: 'Refresh long preview' }));
    await waitFor(() => expect(canvasElement).toHaveTextContent('Saved intent revision: 4'));
    await expect(adoptionReading.posts).toHaveLength(0);
    await userEvent.click(await checks.findByRole('button', { name: 'Start long analysis' }));
    await waitFor(() => expect(adoptionReading.posts).toHaveLength(1));
    await expect(adoptionReading.posts[0]).toMatchObject({
      mode: 'long',
      expected_revision: 4,
      plan_binding: adoption.refreshedPlan.binding,
    });
    await expect(adoptionReading.posts[0]).not.toHaveProperty('adopt');
  },
};
export const UnavailablePreviewDoesNotStart: Story = {
  args: { scenario: { longPlan: unavailable, reading: idle } },
  play: async ({ canvasElement }) => {
    const checks = await openSessionTechnicalTab('Check settings', canvasElement);
    await userEvent.click(
      await checks.findByRole('button', { name: 'Long check for very long sessions' }),
    );
    const start = await checks.findByRole('button', { name: 'Start long analysis' });
    await expect(start).toHaveAttribute('aria-disabled', 'true');
    await userEvent.click(start);
    await expect(idle.posts).toHaveLength(0);
    const refresh = await checks.findByRole('button', { name: 'Refresh long preview' });
    refresh.focus();
    await expect(refresh).toHaveFocus();
    await userEvent.keyboard('{Enter}');
    await expect(unavailable.gets).toBe(2);
    await expect(idle.posts).toHaveLength(0);
  },
};

export const ReaderLosesTheOldPreviewUntilReload: Story = {
  args: {
    scenario: {
      longPlan: { descriptor: LONG_PLAN, gets: 0 },
      board: {},
      readingRefusal: {
        status: 400,
        body: { ok: false, reason: 'page-outdated' },
        posts: 0,
        after: {
          reading_routes: {
            claude: {
              ...healthyRoute('claude'),
              words_destination: 'new.example',
              destination: 'new.example',
            },
          },
        },
      },
    },
  },
  play: async ({ canvasElement, args }) => {
    const page = within(canvasElement);
    const checks = await openSessionTechnicalTab('Check settings', canvasElement);
    await userEvent.click(
      await checks.findByRole('button', { name: 'Long check for very long sessions' }),
    );
    await checks.findByRole('button', { name: 'Start long analysis' });
    await expect(canvasElement).toHaveTextContent('Session words: api. Tool output: api.');
    const card = page.getByRole('region', { name: 'Is it on track?' });
    await userEvent.click(within(card).getByRole('button', { name: 'Check progress' }));
    await waitFor(() =>
      expect(card).toHaveTextContent('Reload this page and review What is sent.'),
    );
    await args.scenario.board?.refresh?.();
    await expect(canvasElement).not.toHaveTextContent('Session words: api. Tool output: api.');
    await expect(page.queryByRole('button', { name: 'Start long analysis' })).toBeNull();
    await expect(
      page.queryByRole('button', { name: 'Long check for very long sessions' }),
    ).toBeNull();
    await expect(args.scenario.longPlan?.gets).toBe(1);
  },
};
