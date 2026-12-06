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
  readonly plan: unknown;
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

const reviewItem = (id: string, title: string, state: unknown, fields = {}) => ({
  id,
  title,
  state,
  doneWhen: null,
  date: null,
  sessions: [],
  sessionsReason: 'none-found',
  ...fields,
});
const reviewGoal = (
  lanes: readonly string[],
  title = 'Orbit chart',
  steps: ReadyPlan['goals'][number]['steps'] = [],
) => ({
  id: 'chart',
  title,
  lanes,
  steps,
  doneWhen: null,
  date: null,
  proposal: null,
});
const reviewSource = (
  kind: string,
  state: ReadyPlan['sources'][number]['state'],
  reason: string | null = null,
) => ({
  label: 'Planetarium',
  kind,
  state,
  reason,
  position: null,
  fileLabel: null,
});
const quietBoard = { ...arcadeBoard, sessions: [], asks: [] };
const allWork = async (canvasElement: HTMLElement) =>
  within(await within(canvasElement).findByRole('region', { name: 'All work' }));

export const AnUnfamiliarStateIsUnmeasured: Story = {
  args: {
    board: quietBoard,
    plan: {
      ...contractPlan,
      goals: [reviewGoal(['a'])],
      lanes: [reviewItem('a', 'Label the chart', 'toString')],
    },
  },
  play: async ({ canvasElement }) => {
    const all = await allWork(canvasElement);
    const goal = goalCard(canvasElement, 'Orbit chart');
    await userEvent.click(goal.getByRole('button', { name: /Orbit chart/, expanded: false }));
    const row = within(goal.getByRole('listitem'));
    await expect(row.getByText('Label the chart')).toBeVisible();
    await expect(row.getByText('Not measured')).toBeVisible();
    await expect(goal.getByText('Item progress is not measured')).toBeVisible();
    await expect(all.getByText('Item progress is not measured')).toBeVisible();
    await expect(all.getByText('1 without a measured state.', { exact: false })).toBeVisible();
    await expect(
      all.getByRole('img', { name: 'All work: Item progress is not measured, 1 not measured' }),
    ).toBeVisible();
    await expect(goal.queryByText(/All done|0 of 0 done/)).toBeNull();
  },
};

export const ProgressCountsOnlyItemsWithAKnownState: Story = {
  args: {
    board: quietBoard,
    plan: {
      ...contractPlan,
      goals: [reviewGoal(['a', 'b', 'c', 'd', 'e'])],
      lanes: [
        reviewItem('a', 'Draw the chart', 'done'),
        reviewItem('b', 'Retire the old chart', 'dropped'),
        reviewItem('c', 'Print copies', null),
        reviewItem('d', 'Choose ink', 'paused'),
        reviewItem('e', 'Try the new press', 'Status not recognised'),
      ],
    },
  },
  play: async ({ canvasElement }) => {
    const all = await allWork(canvasElement);
    const goal = goalCard(canvasElement, 'Orbit chart');
    await userEvent.click(goal.getByRole('button', { name: /Orbit chart/, expanded: false }));
    await expect(goal.getAllByText('Not measured')).toHaveLength(2);
    await expect(goal.getByText('Status not recognised')).toBeVisible();
    await expect(goal.getByText(/3 not measured/)).toBeVisible();
    await expect(all.getByText('1 of 1 done')).toBeVisible();
    await expect(all.getByText(/1 dropped, not counted.*3 without a measured state/)).toBeVisible();
    await expect(
      all.getByRole('img', {
        name: 'All work: 1 of 1 done, 1 dropped, not counted, 3 not measured',
      }),
    ).toBeVisible();
  },
};

export const OnlyDroppedWorkHasNoDenominator: Story = {
  args: {
    board: quietBoard,
    plan: {
      ...contractPlan,
      goals: [reviewGoal(['a'])],
      lanes: [reviewItem('a', 'Retire the old chart', 'dropped')],
    },
  },
  play: async ({ canvasElement }) => {
    const all = await allWork(canvasElement);
    const goal = goalCard(canvasElement, 'Orbit chart');
    await expect(goal.getByText('Only dropped work, not counted')).toBeVisible();
    await expect(all.getByText('Only dropped work, not counted')).toBeVisible();
    await expect(
      all.getByRole('img', { name: /All work: Only dropped work, not counted/ }),
    ).toBeVisible();
    await expect(within(canvasElement).queryByText(/0 of 0 done/)).toBeNull();
  },
};

export const EmptyGoalsAndStepsHaveNoDenominator: Story = {
  args: {
    board: quietBoard,
    plan: {
      ...contractPlan,
      goals: [
        reviewGoal(['a'], 'Orbit chart', [
          { n: 1, name: 'Draw', doneWhen: null, items: ['a'] },
          { n: 2, name: 'Print', doneWhen: null, items: [] },
        ]),
        { ...reviewGoal([], 'Empty goal'), id: 'empty' },
      ],
      lanes: [reviewItem('a', 'Draw the chart', 'running')],
    },
  },
  play: async ({ canvasElement }) => {
    await allWork(canvasElement);
    await expect(
      goalCard(canvasElement, 'Empty goal').getByText('No work is listed yet'),
    ).toBeVisible();
    await expect(
      goalCard(canvasElement, 'Orbit chart').getByRole('button', {
        name: /Print.*No work is listed yet/,
      }),
    ).toBeVisible();
    await expect(within(canvasElement).queryByText(/0 of 0 done/)).toBeNull();
  },
};

function coverageStory(
  sources: readonly ReadyPlan['sources'][number][],
  hasItems: boolean,
  message?: string,
): Story {
  return {
    args: {
      board: quietBoard,
      plan: {
        ...contractPlan,
        sources,
        goals: hasItems ? [reviewGoal(['a'])] : [],
        lanes: hasItems ? [reviewItem('a', 'Draw the chart', 'done')] : [],
      },
    },
    play: async ({ canvasElement }) => {
      const all = await allWork(canvasElement);
      const progress = hasItems
        ? '1 of 1 done'
        : message
          ? 'Item progress is not measured'
          : 'No work is listed yet';
      await expect(all.getByText(progress)).toBeVisible();
      await expect(
        all.getByRole('img', { name: `All work: ${progress}${message ? `. ${message}` : ''}` }),
      ).toBeVisible();
      if (message && !hasItems) {
        const goals = within(within(canvasElement).getByRole('region', { name: 'Goals' }));
        await expect(goals.queryByText('No goals are listed.')).toBeNull();
        await expect(goals.getByText('Item progress is not measured.')).toBeVisible();
      }
      if (message) await expect(all.getByText(message)).toBeVisible();
      else await expect(all.queryByText(/Some (work files|tracker sources)/)).toBeNull();
      await expect(all.queryByText(/0 of 0 done/)).toBeNull();
    },
  };
}
export const AnEmptyReadReportsNoListedWork = coverageStory([reviewSource('goals', 'ok')], false);
export const ARefusedGoalsFileLeavesProgressUnmeasured = coverageStory(
  [reviewSource('goals', 'refused', 'over the row cap')],
  false,
  'Some work files could not be fully read.',
);
export const APartialTrackerReadQualifiesTheVisibleTotal = coverageStory(
  [reviewSource('github project', 'refused', 'partial-result')],
  true,
  'Some tracker sources are not measured.',
);
export const ARefusedDiagramDoesNotQualifyWorkProgress = coverageStory(
  [reviewSource('diagrams', 'refused', 'private')],
  false,
);
export const ARefusedBriefQualifiesTheVisibleTotal = coverageStory(
  [reviewSource('lane brief', 'refused', 'over the row cap')],
  true,
  'Some work files could not be fully read.',
);

const reviewSession = (sid: string, title: string, state: string) => ({
  sid,
  title,
  state,
  harness: 'claude',
  project: 'Planetarium',
});
const sessionKey = (sid: string) => `session:${JSON.stringify(['claude', sid])}`;

export const AClosedGoalShowsActivityAndIncompleteMatches: Story = {
  args: {
    board: {
      ...quietBoard,
      sessions: [
        reviewSession('chart', 'Draw the chart', 'working'),
        reviewSession('wait', 'Check the chart', 'needs_input'),
      ],
    },
    plan: {
      ...contractPlan,
      goals: [reviewGoal(['a'])],
      lanes: [
        reviewItem('a', 'Label the chart', 'not_started', {
          sessions: [sessionKey('chart'), sessionKey('wait')],
          sessionsReason: 'cannot-match',
        }),
      ],
    },
  },
  play: async ({ canvasElement }) => {
    await allWork(canvasElement);
    const goal = goalCard(canvasElement, 'Orbit chart');
    await expect(goal.getByRole('button', { name: /Orbit chart/, expanded: false })).toBeVisible();
    await expect(goal.getByText('1 session working · 1 waiting on you')).toBeVisible();
    await expect(goal.getByText('Session matches are incomplete')).toBeVisible();
  },
};

export const ALinkedSessionWithUnknownStateDoesNotReadAsQuiet: Story = {
  args: {
    board: { ...quietBoard, sessions: [reviewSession('chart', 'Label the chart', 'unpublished')] },
    plan: {
      ...contractPlan,
      goals: [reviewGoal(['a'])],
      lanes: [
        reviewItem('a', 'Print the chart', 'running', {
          sessions: [sessionKey('chart')],
          sessionsReason: null,
        }),
      ],
    },
  },
  play: async ({ canvasElement }) => {
    await allWork(canvasElement);
    const goal = goalCard(canvasElement, 'Orbit chart');
    await expect(goal.getByText('Some session states are not known')).toBeVisible();
    await expect(
      goal.getByRole('link', { name: 'Open session Label the chart, State not known' }),
    ).toBeVisible();
    await expect(goal.queryByText('No session is working on this')).toBeNull();
  },
};

export const AnItemLinksThreeSessionsAndCountsTheRest: Story = {
  args: {
    board: {
      ...quietBoard,
      sessions: [1, 2, 3, 4].map((n) => reviewSession(String(n), `Chart session ${n}`, 'working')),
    },
    plan: {
      ...contractPlan,
      goals: [reviewGoal(['a'])],
      lanes: [
        reviewItem('a', 'Print the chart', 'running', {
          sessions: ['1', '2', '3', '4'].map(sessionKey),
          sessionsReason: 'cannot-match',
        }),
      ],
    },
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await allWork(canvasElement);
    const goal = goalCard(canvasElement, 'Orbit chart');
    await expect(goal.getByText('4 sessions working')).toBeVisible();
    await expect(goal.getByText('Session matches are incomplete')).toBeVisible();
    const item = within(goal.getByRole('listitem'));
    await expect(item.getAllByRole('link', { name: /Open session Chart session/ })).toHaveLength(3);
    await expect(item.getByText('and 1 more')).toBeVisible();
    await expect(item.getByText("Compass can't tell which sessions work on this")).toBeVisible();
    await userEvent.click(item.getByRole('link', { name: /Open session Chart session 3/ }));
    await expect(await canvas.findByRole('heading', { name: 'Chart session 3' })).toBeVisible();
  },
};

function collapsedAsks(trackerAsksEnabled: boolean, local: boolean, measured: boolean): Story {
  const plan = {
    ...contractPlan,
    trackerAsksEnabled,
    trackerAsks: measured ? [] : null,
    trackerAsksFreshForMs: measured ? 30_000 : null,
    trackerRead: measured ? githubPlan('empty').trackerRead : null,
    asks: local
      ? [
          {
            id: 'question',
            text: 'Choose a colour',
            source: 'Journal',
            at: null,
            timeLabel: null,
            lane: null,
          },
        ]
      : [],
  };
  return {
    args: { plan, board: quietBoard },
    play: async ({ canvasElement }) => {
      const waiting = within(
        await within(canvasElement).findByRole('region', { name: 'Waiting on you' }),
      );
      const notice = 'Tracker asks are not measured.';
      if (local) await expect(waiting.getByText('Choose a colour')).toBeVisible();
      if (measured) await expect(waiting.getByText('No tracker asks.')).toBeVisible();
      await userEvent.click(
        waiting.getByRole('button', { name: /Waiting on you/, expanded: true }),
      );
      if (trackerAsksEnabled && !measured) {
        await expect(waiting.getByText(notice)).toBeVisible();
        await expect(waiting.queryByText('0')).toBeNull();
      } else await expect(waiting.queryByText(notice)).toBeNull();
      await expect(waiting.queryByText('Choose a colour')).toBeNull();
    },
  };
}
export const FoldingAnUnmeasuredTrackerAskListShowsTheLimit = collapsedAsks(true, false, false);
export const FoldingOneLocalAskShowsTheTrackerLimit = collapsedAsks(true, true, false);
export const FoldingAMeasuredEmptyTrackerAskListShowsNoLimit = collapsedAsks(true, false, true);
export const FoldingWithTrackerAsksDisabledShowsNoLimit = collapsedAsks(false, false, false);

const searchPlan = {
  ...contractPlan,
  goals: [
    reviewGoal(['a', 'b', 'c'], 'Orbit chart', [
      { n: 1, name: 'Draw', doneWhen: null, items: ['a', 'c'] },
      { n: 2, name: 'Label', doneWhen: null, items: ['b'] },
    ]),
  ],
  lanes: [
    reviewItem('a', 'Draw the orbit', 'running'),
    reviewItem('b', 'Label the orbit', 'running'),
    reviewItem('c', 'Choose the ink', 'not_started'),
  ],
};

function matchesAcrossSteps(search: boolean): Story {
  return {
    args: { plan: searchPlan, board: quietBoard },
    play: async ({ canvasElement }) => {
      const canvas = within(canvasElement);
      const all = await allWork(canvasElement);
      const goal = goalCard(canvasElement, 'Orbit chart');
      await userEvent.click(goal.getByRole('button', { name: /Draw.*completion/ }));
      await expect(goal.getByText('Draw the orbit')).toBeVisible();
      await expect(goal.queryByText('Label the orbit')).toBeNull();
      if (search) await userEvent.type(all.getByRole('searchbox', { name: 'Find' }), 'orbit');
      else await userEvent.click(all.getByRole('button', { name: /^In progress/ }));
      await expect(goal.getByText('2 of 3 items match the filters')).toBeVisible();
      await expect(goal.getByText('Draw the orbit')).toBeVisible();
      await expect(goal.getByText('Label the orbit')).toBeVisible();
      await expect(goal.queryByText('Choose the ink')).toBeNull();
      await userEvent.click(all.getByRole('button', { name: 'Clear' }));
      await expect(
        goal.getByRole('button', { name: /Draw.*completion/, pressed: true }),
      ).toBeVisible();
      await expect(goal.queryByText('Label the orbit')).toBeNull();
      await expect(goal.getByText('Choose the ink')).toBeVisible();
      await expect(canvas.getByRole('button', { name: 'By status' })).toBeDisabled();
    },
  };
}
export const FindShowsMatchingTitlesInEveryStep = matchesAcrossSteps(true);
export const TheStateFilterShowsMatchesInEveryStep = matchesAcrossSteps(false);

export const FindMatchesLinearKeysAndExactIssueNumbers: Story = {
  args: {
    board: quietBoard,
    plan: {
      ...contractPlan,
      goals: [reviewGoal(['linear', 'github', 'other'])],
      lanes: [
        reviewItem('linear', 'Print the chart', 'not_started', {
          link: 'https://linear.app/orchard-labs/issue/ORC-3/print-the-chart',
        }),
        reviewItem('github', 'Draw the chart', 'not_started', {
          link: 'https://github.com/example/arcade/issues/3',
        }),
        reviewItem('other', 'Hang the chart', 'not_started', {
          link: 'https://github.com/example/arcade/issues/30',
        }),
      ],
    },
  },
  play: async ({ canvasElement }) => {
    const all = await allWork(canvasElement);
    const goal = goalCard(canvasElement, 'Orbit chart');
    const find = all.getByRole('searchbox', { name: 'Find' });
    for (const [query, linear, github] of [
      ['ORC-3', true, false],
      ['orc-3', true, false],
      ['3', true, true],
      ['#3', false, true],
    ] as const) {
      await userEvent.clear(find);
      await userEvent.type(find, query);
      if (linear)
        await expect(goal.getByRole('link', { name: 'Open issue ORC-3 in Linear' })).toBeVisible();
      else await expect(goal.queryByText('Print the chart')).toBeNull();
      if (github)
        await expect(goal.getByRole('link', { name: 'Open issue #3 on GitHub' })).toBeVisible();
      else await expect(goal.queryByText('Draw the chart')).toBeNull();
      await expect(goal.queryByText('Hang the chart')).toBeNull();
    }
  },
};

export const CloseAndBulkControlsRespectTheReaderDuringFind: Story = {
  args: {
    board: quietBoard,
    plan: {
      ...contractPlan,
      goals: [reviewGoal(['a']), { ...reviewGoal(['b'], 'Moon chart'), id: 'moon' }],
      lanes: [
        reviewItem('a', 'Draw the orbit', 'not_started'),
        reviewItem('b', 'Draw the moon', 'not_started'),
      ],
    },
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const all = await allWork(canvasElement);
    const goal = goalCard(canvasElement, 'Orbit chart');
    const moon = goalCard(canvasElement, 'Moon chart');
    const find = all.getByRole('searchbox', { name: 'Find' });
    const toggle = goal.getByRole('button', { name: /Orbit chart/ });
    await expect(toggle).toHaveAttribute('aria-expanded', 'false');
    await userEvent.type(find, 'orbit');
    await expect(goal.getByText('Draw the orbit')).toBeVisible();
    await userEvent.click(all.getByRole('button', { name: 'Clear' }));
    await expect(toggle).toHaveAttribute('aria-expanded', 'false');
    await userEvent.type(find, 'orbit');
    await userEvent.click(toggle);
    await expect(goal.queryByText('Draw the orbit')).toBeNull();
    await userEvent.click(all.getByRole('button', { name: 'Clear' }));
    await expect(toggle).toHaveAttribute('aria-expanded', 'false');
    await userEvent.type(find, 'orbit');
    await userEvent.click(canvas.getByRole('button', { name: 'Close all' }));
    await expect(toggle).toHaveAttribute('aria-expanded', 'false');
    await userEvent.click(canvas.getByRole('button', { name: 'Open all' }));
    await expect(goal.getByText('Draw the orbit')).toBeVisible();
    await expect(moon.getByText('No work in this goal matches the filters.')).toBeVisible();
    await userEvent.click(all.getByRole('button', { name: 'Clear' }));
    await expect(moon.getByText('Draw the moon')).toBeVisible();
  },
};

const fileResults = {
  design: [
    {
      title: 'Pick a red cover',
      summary: 'Use the thicker paper.',
      decided: true,
      source: 'Filed notes',
      date: null,
    },
    { title: 'Pick a typeface', summary: null, decided: false, source: 'Filed notes', date: null },
  ],
  tracker: [
    { title: 'Print special tickets', group: 'waiting', source: 'Filed tracker', date: null },
  ],
  diagrams: [],
};
export const ConfiguredFileResultsFollowGoalsAndStayOutOfAllWork: Story = {
  args: {
    plan: {
      ...contractPlan,
      ...fileResults,
      sources: ['decisions', 'tracker', 'diagrams'].map((kind) => reviewSource(kind, 'ok')),
    },
    board: quietBoard,
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const all = await allWork(canvasElement);
    const design = within(canvas.getByRole('region', { name: 'Design' }));
    await expect(
      within(design.getByRole('list', { name: 'Product decisions' })).getByText('Pick a red cover'),
    ).toBeVisible();
    await expect(
      within(design.getByRole('list', { name: 'Not decided yet' })).getByText('Pick a typeface'),
    ).toBeVisible();
    const tracker = within(canvas.getByRole('region', { name: 'Tracker' }));
    await expect(tracker.getByText('Print special tickets')).toBeVisible();
    await expect(tracker.getByText('Waiting')).toBeVisible();
    await expect(
      within(canvas.getByRole('region', { name: 'Diagrams' })).getByText('No diagrams are listed.'),
    ).toBeVisible();
    await expect(all.getByText('2 of 4 done')).toBeVisible();
  },
};

export const ATrackerOnlyMapHasNoFileSections: Story = {
  args: {
    plan: {
      ...contractPlan,
      ...fileResults,
      diagrams: [
        {
          title: 'Orbit diagram',
          caption: 'Orbital paths',
          source: 'Filed diagrams',
          date: null,
          linkHosts: [],
          kind: 'mermaid',
          body: 'graph TD; A-->B',
        },
      ],
      sources: [reviewSource('github project', 'ok')],
      trackerRead: githubPlan('empty').trackerRead,
    },
    board: quietBoard,
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await allWork(canvasElement);
    for (const name of ['Design', 'Tracker', 'Diagrams'])
      await expect(canvas.queryByRole('region', { name })).toBeNull();
    await expect(canvas.getByRole('button', { name: 'By goal', pressed: true })).toBeVisible();
  },
};

export const AWaitingOnlyGoalStartsOpen: Story = {
  args: {
    board: quietBoard,
    plan: {
      ...contractPlan,
      goals: [reviewGoal(['a'])],
      lanes: [reviewItem('a', 'Approve the chart', 'waiting')],
    },
  },
  play: async ({ canvasElement }) => {
    await allWork(canvasElement);
    const goal = goalCard(canvasElement, 'Orbit chart');
    await expect(goal.getByRole('button', { name: /Orbit chart/, expanded: true })).toBeVisible();
    await expect(goal.getByText('Approve the chart')).toBeVisible();
  },
};

export const WaitsOnShowsUnfinishedDependenciesForOpenItems: Story = {
  args: {
    board: quietBoard,
    plan: {
      ...contractPlan,
      goals: [reviewGoal(['active', 'done', 'dropped', 'before', 'finished'])],
      lanes: [
        reviewItem('active', 'Print the chart', 'running', { waitsOn: ['before', 'finished'] }),
        reviewItem('done', 'Store the old chart', 'done', { waitsOn: ['before'] }),
        reviewItem('dropped', 'Retire the draft', 'dropped', { waitsOn: ['before'] }),
        reviewItem('before', 'Choose paper', 'not_started', {
          link: 'https://github.com/example/arcade/issues/6',
        }),
        reviewItem('finished', 'Prepare the press', 'done', {
          link: 'https://github.com/example/arcade/issues/7',
        }),
      ],
    },
  },
  play: async ({ canvasElement }) => {
    await allWork(canvasElement);
    const goal = goalCard(canvasElement, 'Orbit chart');
    const row = (name: string) => within(goal.getByText(name).closest('li') as HTMLElement);
    await expect(row('Print the chart').getByText('Waits on #6')).toBeVisible();
    for (const title of ['Store the old chart', 'Retire the draft']) {
      const closed = row(title);
      await expect(closed.getByText(title)).toBeVisible();
      await expect(closed.queryByText(/Waits on/)).toBeNull();
    }
  },
};

export const AConfiguredDiagramShowsItsCaptionAndLinkHosts: Story = {
  args: {
    board: quietBoard,
    plan: {
      ...contractPlan,
      sources: [reviewSource('diagrams', 'ok')],
      diagrams: [
        {
          title: 'Orbit diagram',
          caption: 'Orbital paths',
          source: 'Filed diagrams',
          date: null,
          linkHosts: ['planetarium.example'],
          kind: 'mermaid',
          body: 'Internal drawing source',
        },
      ],
    },
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const diagrams = within(await canvas.findByRole('region', { name: 'Diagrams' }));
    await expect(diagrams.getByText('Orbit diagram')).toBeVisible();
    await expect(diagrams.getByText('Orbital paths')).toBeVisible();
    await expect(diagrams.getByText('planetarium.example')).toBeVisible();
    await expect(diagrams.queryByText('Internal drawing source')).toBeNull();
    await expect(diagrams.queryByText('No diagrams are listed.')).toBeNull();
  },
};
