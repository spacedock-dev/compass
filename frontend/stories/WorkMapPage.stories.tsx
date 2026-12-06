import type { Meta, StoryObj } from '@storybook/react-vite';
import { useEffect, useState } from 'react';
import { expect, userEvent, within } from 'storybook/test';
import { App } from '../src/App';
import type { ReadyPlan } from '../src/api/plan';
import { createRouter } from '../src/router/router';
import { fakeRouterEnvironment } from '../src/router/testing';
import { createShell } from '../src/shell/createShell';
import { createFakeClock, createFakeEnvironment } from '../src/transport/testing';
import { arcadeBoard, arcadePlan, contractPlan } from '../test/workmap-fixtures';
import { githubPlan } from '../test/plan-fixtures';
import { fakeBackend } from '../test/storage_backends';
import { overflowReport } from './a11y.audit';
import { atPageWidth } from './PageFit';

function PlanBoard({
  plan,
  board = arcadeBoard,
}: {
  readonly plan: ReadyPlan;
  readonly board?: typeof arcadeBoard;
}) {
  const [shell] = useState(() => {
    const history = fakeRouterEnvironment('#n=plan');
    return createShell({
      env: createFakeEnvironment({ clock: createFakeClock() }),
      router: createRouter(history.env),
      provider: () => fakeBackend(),
      events: { addEventListener: () => undefined, removeEventListener: () => undefined },
      search: '',
      doc: null,
      reducedMotion: () => true,
      fetch: async (url) => {
        if (url === '/api/plan') return Response.json(plan);
        if (url.startsWith('/api/data')) return Response.json(board);
        return new Response(null, { status: 404 });
      },
    });
  });
  useEffect(
    () => () => {
      shell.runtime.dispose();
      shell.display.dispose();
    },
    [shell],
  );
  return <App shell={shell} />;
}

const meta = {
  title: 'Pages/Work map',
  component: PlanBoard,
  parameters: { layout: 'fullscreen' },
  args: { plan: arcadePlan },
} satisfies Meta<typeof PlanBoard>;
export default meta;
type Story = StoryObj<typeof meta>;
const goalCard = (canvasElement: HTMLElement, title: string) =>
  within(within(canvasElement).getByRole('article', { name: title }));

export const ByGoal: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await canvas.findByRole('heading', { name: 'Work map', level: 1 });
    await expect(canvas.getByRole('heading', { level: 1, name: 'Work map' })).toBeVisible();
    await expect(
      canvas.getByRole('img', {
        name: 'All work: 10 of 25 done, 6 in progress, 1 waiting on you, 1 blocked, 7 planned, 1 dropped, not counted',
      }),
    ).toBeVisible();
    const foundation = goalCard(canvasElement, 'Arcade foundation');
    await userEvent.click(
      foundation.getByRole('button', { name: /Arcade foundation/, expanded: false }),
    );
    await expect(
      foundation.getByRole('button', { name: /Arcade foundation/, expanded: true }),
    ).toBeVisible();
    await expect(
      foundation.getByRole('img', {
        name: 'Arcade foundation: 6 of 11 done, 2 in progress, 3 planned',
      }),
    ).toBeVisible();
    for (const step of [
      'Step 1 · Project scaffold',
      'Step 2 · App shell',
      'Step 3 · Look and feel',
    ]) {
      await expect(foundation.getByRole('region', { name: step })).toBeVisible();
    }
    await expect(
      foundation.getByRole('link', { name: 'Open session Build the shared game frame, Working' }),
    ).toBeVisible();
    await expect(foundation.getByRole('link', { name: 'Open issue #7 on GitHub' })).toHaveAttribute(
      'href',
      'https://github.com/example/arcade/issues/7',
    );
    await expect(foundation.getByText('Waits on #7, #9')).toBeVisible();
    const crab = goalCard(canvasElement, 'Crab Dig');
    await expect(crab.getByRole('button', { name: /Crab Dig/, expanded: false })).toBeVisible();
    await expect(crab.getByText('2 of 7 done')).toBeVisible();
    const limits = within(canvas.getByRole('region', { name: "What Compass can't see" }));
    await expect(
      limits.getByText(
        'Compass cannot detect health information or confidential text typed into these sources.',
      ),
    ).toBeVisible();
  },
};

export const OpenAGoal: Story = {
  args: {
    plan: {
      ...arcadePlan,
      lanes: arcadePlan.lanes.map((lane) =>
        lane.state === 'blocked' ? { ...lane, state: 'not_started' } : lane,
      ),
    },
  },
  play: async ({ canvasElement }) => {
    await within(canvasElement).findByRole('heading', { name: 'Work map' });
    const hosting = goalCard(canvasElement, 'Hosting');
    await userEvent.click(hosting.getByRole('button', { name: /Hosting/, expanded: false }));
    await expect(hosting.getByRole('button', { name: /Hosting/, expanded: true })).toBeVisible();
    await expect(hosting.getByText('No work is listed for this step yet.')).toBeVisible();
    await expect(hosting.getByRole('link', { name: 'Open issue #15 on GitHub' })).toBeVisible();
  },
};

export const ChooseAStep: Story = {
  play: async ({ canvasElement }) => {
    await within(canvasElement).findByRole('heading', { name: 'Work map' });
    const foundation = goalCard(canvasElement, 'Arcade foundation');
    await userEvent.click(
      foundation.getByRole('button', { name: /Arcade foundation/, expanded: false }),
    );
    await userEvent.click(foundation.getByRole('button', { name: /App shell/ }));
    await userEvent.click(foundation.getByRole('button', { name: 'All steps' }));
    await expect(
      foundation.getByRole('region', { name: 'Step 1 · Project scaffold' }),
    ).toBeVisible();
    // Ends on the chosen step, which is what the story shows.
    await userEvent.click(foundation.getByRole('button', { name: /App shell/ }));
    await expect(
      foundation.getByRole('button', { name: /App shell/, pressed: true }),
    ).toBeVisible();
    await expect(foundation.getByRole('region', { name: 'Step 2 · App shell' })).toBeVisible();
    await expect(
      foundation.queryByRole('region', { name: 'Step 1 · Project scaffold' }),
    ).toBeNull();
  },
};

export const AcrossAllSteps: Story = {
  play: async ({ canvasElement }) => {
    await within(canvasElement).findByRole('heading', { name: 'Work map' });
    const crab = goalCard(canvasElement, 'Crab Dig');
    await userEvent.click(crab.getByRole('button', { name: /Crab Dig/, expanded: false }));
    const across = within(crab.getByRole('region', { name: 'Across all steps' }));
    await expect(
      across.getByText('Keep every Crab Dig screen readable at 200% zoom', { exact: true }),
    ).toBeVisible();
    // Counted once, in the goal bar only: 2 of 7 for the goal, and no step tile holds it.
    await expect(
      crab.getByRole('img', { name: 'Crab Dig: 2 of 7 done, 2 in progress, 3 planned' }),
    ).toBeVisible();
    await expect(crab.getByRole('button', { name: /Game rules/ })).toHaveTextContent('2 of 3 done');
  },
};

export const FilterByState: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await canvas.findByRole('heading', { name: 'Work map', level: 1 });
    const foundation = goalCard(canvasElement, 'Arcade foundation');
    await userEvent.click(
      foundation.getByRole('button', { name: /Arcade foundation/, expanded: false }),
    );
    await userEvent.click(canvas.getByRole('button', { name: /^Blocked/ }));
    await userEvent.click(canvas.getByRole('button', { name: 'Clear' }));
    await expect(canvas.getByRole('link', { name: 'Build the shared game frame' })).toBeVisible();
    // Ends filtered, which is what the story shows.
    await userEvent.click(canvas.getByRole('button', { name: /^Blocked/ }));
    await expect(canvas.getByRole('button', { name: /^Blocked/, pressed: true })).toBeVisible();
    const hosting = goalCard(canvasElement, 'Hosting');
    await expect(
      hosting.getByText('Give each pull request a preview address', { exact: true }),
    ).toBeVisible();
    await expect(hosting.getByText('1 of 3 items match the filters')).toBeVisible();
    await expect(canvas.queryByText('Build the shared game frame', { exact: true })).toBeNull();
  },
};

export const FindByNumber: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await canvas.findByRole('heading', { name: 'Work map', level: 1 });
    await userEvent.type(canvas.getByRole('searchbox', { name: 'Find' }), '#34');
    await expect(canvas.getByText('Add flags', { exact: true })).toBeVisible();
    await expect(canvas.queryByText('Build the shared game frame', { exact: true })).toBeNull();
  },
};

export const Phone: Story = {
  parameters: {
    viewport: {
      options: { workMapPhone: { name: '400 px', styles: { width: '400px', height: '800px' } } },
    },
  },
  globals: { viewport: { value: 'workMapPhone', isRotated: false } },
  play: async ({ canvasElement }) =>
    atPageWidth(400, async () => {
      const canvas = within(canvasElement);
      await canvas.findByRole('heading', { name: 'Work map', level: 1 });
      await expect(canvas.getByRole('heading', { level: 1, name: 'Work map' })).toBeVisible();
      const report = overflowReport();
      await expect(report.wide).toEqual([]);
      await expect(report.page).toBeLessThanOrEqual(report.client);
    }),
};

export const ReadsItemsDirectlyUnderAGoalWithoutSteps: Story = {
  args: { plan: contractPlan },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await canvas.findByRole('heading', { name: 'Work map' });
    const goal = goalCard(canvasElement, 'Second show');
    await userEvent.click(goal.getByRole('button', { name: /Second show/, expanded: false }));
    await expect(goal.getByText('Large print')).toBeVisible();
    await expect(goal.getByText('1 of 1 done')).toBeVisible();
    await expect(goal.queryByText('Steps', { exact: true })).toBeNull();
    await expect(goal.queryByText('Across all steps', { exact: true })).toBeNull();
    await expect(
      within(canvas.getByRole('region', { name: 'All work' })).getByText('2 of 4 done'),
    ).toBeVisible();
  },
};

export const StartsWithAtMostThreeGoalsThatNeedAttention: Story = {
  args: {
    plan: {
      ...arcadePlan,
      goals: arcadePlan.goals.map((goal) => ({ ...goal, lanes: ['arcade:16'], steps: [] })),
    },
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await canvas.findByRole('heading', { name: 'Work map' });
    await expect(canvas.getAllByText('Give each pull request a preview address')).toHaveLength(3);
    await expect(
      goalCard(canvasElement, 'Sandcastle Words').getByText('0 of 1 done'),
    ).toBeVisible();
    await expect(
      goalCard(canvasElement, 'Sandcastle Words').queryByText(
        'Give each pull request a preview address',
      ),
    ).toBeNull();
  },
};

export const StartsWithTheFirstGoalInProgressWhenNoGoalNeedsAttention: Story = {
  args: {
    plan: {
      ...arcadePlan,
      lanes: arcadePlan.lanes.map((item) =>
        item.state === 'blocked' || item.state === 'waiting'
          ? { ...item, state: 'not_started' }
          : item,
      ),
    },
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await canvas.findByRole('heading', { name: 'Work map' });
    await expect(
      goalCard(canvasElement, 'Arcade foundation').getByRole('link', {
        name: 'Build the shared game frame',
      }),
    ).toBeVisible();
    await expect(goalCard(canvasElement, 'Crab Dig').queryByText('Add flags')).toBeNull();
  },
};

export const KeepsOnlyItemsWithAKnownSession: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await canvas.findByRole('heading', { name: 'Work map' });
    await userEvent.click(canvas.getByRole('button', { name: 'Has a session' }));
    const crab = goalCard(canvasElement, 'Crab Dig');
    await expect(crab.getByText('Add flags')).toBeVisible();
    await expect(crab.queryByText('Build the sandy grid')).toBeNull();
  },
};

const notices = [
  'Compass found no session for this',
  "Compass can't tell which sessions work on this",
  'Sessions not checked yet',
] as const;
const reasons = ['none-found', 'cannot-match', 'not-checked'] as const;
function sessionAbsence(index: number, known = false): Story {
  return {
    args: {
      plan: {
        ...arcadePlan,
        lanes: arcadePlan.lanes.map((item) =>
          item.id === 'arcade:15'
            ? {
                ...item,
                sessions: known ? item.sessions : [],
                sessionsReason: reasons[index] ?? null,
              }
            : item,
        ),
      },
    },
    play: async ({ canvasElement }) => {
      const canvas = within(canvasElement);
      await canvas.findByRole('heading', { name: 'Work map' });
      const item = within(
        goalCard(canvasElement, 'Hosting')
          .getByRole('link', { name: 'Publish the arcade on every merge' })
          .closest('li') as HTMLElement,
      );
      for (const [other, notice] of notices.entries()) {
        if (index === other) await expect(item.getByText(notice)).toBeVisible();
        else await expect(item.queryByText(notice)).toBeNull();
      }
      if (known)
        await expect(
          item.getByRole('link', { name: /Open session Publish the arcade/ }),
        ).toBeVisible();
    },
  };
}
export const SeesThatCompassFoundNoMatchingSession = sessionAbsence(0);
export const SeesThatCompassCannotMatchSessions = sessionAbsence(1);
export const SeesThatCompassHasNotCheckedSessions = sessionAbsence(2);
export const FollowsAKnownSessionDespiteAnIncompleteMatch = sessionAbsence(1, true);

const trackerNotices = [
  'No items found',
  'Reading GitHub…',
  'Sign in to GitHub with your GitHub CLI.',
  'The source has more items than Compass reads.',
  'The last read is out of date.',
] as const;
function trackerAbsence(
  state: ReadyPlan['sources'][number]['state'],
  reason: string | null,
  index: number,
): Story {
  return {
    args: {
      plan: {
        ...contractPlan,
        trackerRead: state === 'empty' ? githubPlan('empty').trackerRead : null,
        sources: [
          {
            label: 'Paper planetarium',
            kind: 'github milestone',
            fileLabel: null,
            position: null,
            state,
            reason,
          },
        ],
      },
    },
    play: async ({ canvasElement }) => {
      const sources = within(await within(canvasElement).findByRole('region', { name: 'Sources' }));
      for (const [other, notice] of trackerNotices.entries()) {
        if (index === other) await expect(sources.getByText(notice)).toBeVisible();
        else await expect(sources.queryByText(notice)).toBeNull();
      }
      if (state === 'empty') await expect(sources.queryByText(/Not measured/)).toBeNull();
      else await expect(sources.getByText(/Not measured/)).toBeVisible();
    },
  };
}
export const SeesWhenATrackerReadFoundNoItems = trackerAbsence('empty', null, 0);
export const SeesWhenAGitHubSourceIsStillReading = trackerAbsence('refreshing', 'refreshing', 1);
export const SeesWhyATrackerSourceWasRefused = trackerAbsence('refused', 'signed-out', 2);
export const SeesWhenASourceExceedsTheReadLimit = trackerAbsence('refused', 'limit-exceeded', 3);
export const SeesWhenATrackerReadHasExpired = trackerAbsence('expired', 'expired', 4);

export const ClosesTheWaitingOnYouListWhenThereAreNoAsks: Story = {
  args: { board: { ...arcadeBoard, sessions: [], asks: [] } },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const waiting = within(await canvas.findByRole('region', { name: 'Waiting on you' }));
    const empty = 'No open asks or sessions waiting for a reply are listed.';
    await expect(waiting.getByText(empty)).toBeVisible();
    await expect(waiting.queryByText('Tracker asks are not measured.')).toBeNull();
    await expect(waiting.queryByText('No tracker asks.')).toBeNull();
    await userEvent.click(waiting.getByRole('button', { name: /Waiting on you/, expanded: true }));
    await expect(waiting.queryByText(empty)).toBeNull();
  },
};

export const SeesWhyAFileSourceWasRefused: Story = {
  args: {
    plan: {
      ...contractPlan,
      sources: [
        {
          label: 'Planetarium plan',
          kind: 'goals',
          fileLabel: null,
          position: null,
          state: 'refused',
          reason: 'private',
        },
      ],
    },
  },
  play: async ({ canvasElement }) => {
    const sources = within(await within(canvasElement).findByRole('region', { name: 'Sources' }));
    await expect(sources.getByText('Planetarium plan')).toBeVisible();
    await expect(sources.getByText('Marked private.')).toBeVisible();
    await expect(sources.queryByText('Read', { exact: true })).toBeNull();
    await expect(sources.queryByText('No sources are listed.')).toBeNull();
  },
};

export const SeesThatNoSourcesAreListed: Story = {
  args: { plan: contractPlan },
  play: async ({ canvasElement }) => {
    const sources = within(await within(canvasElement).findByRole('region', { name: 'Sources' }));
    await expect(sources.getByText('No sources are listed.')).toBeVisible();
    await expect(sources.queryByText('Read', { exact: true })).toBeNull();
    await expect(sources.queryByText('Refused', { exact: true })).toBeNull();
  },
};

export const FindsAnItemOutsideTheChosenStep: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await canvas.findByRole('heading', { name: 'Work map' });
    const goal = goalCard(canvasElement, 'Arcade foundation');
    await userEvent.click(goal.getByRole('button', { name: /Arcade foundation/, expanded: false }));
    await userEvent.click(goal.getByRole('button', { name: /App shell/ }));
    await userEvent.type(canvas.getByRole('searchbox', { name: 'Find' }), '#9');
    await expect(
      goal.getByRole('link', { name: 'Create the seaside theme and buttons' }),
    ).toBeVisible();
    await userEvent.click(canvas.getByRole('button', { name: 'Clear' }));
    await expect(goal.getByRole('button', { name: /App shell/, pressed: true })).toBeVisible();
    await expect(
      goal.queryByRole('link', { name: 'Create the seaside theme and buttons' }),
    ).toBeNull();
  },
};
