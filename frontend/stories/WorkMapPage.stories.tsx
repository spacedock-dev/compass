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
import cappedProjectPayload from '../test/workmap-capped-project.json';
import { githubPlan } from '../test/plan-fixtures';
import { fakeBackend } from '../test/storage_backends';
import { overflowReport } from './a11y.audit';
import { atPageWidth } from './PageFit';
import { inTurn } from './inTurn';

function PlanBoard({
  plan,
  board = arcadeBoard,
  onPlanRead,
}: {
  readonly plan: unknown;
  readonly board?: typeof arcadeBoard;
  readonly onPlanRead?: () => void;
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
        if (url === '/api/plan') {
          onPlanRead?.();
          return Response.json(plan);
        }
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
    await expect(
      canvas.getByRole('button', { name: 'Details for Build the shared game frame' }),
    ).toBeVisible();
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

const StartsWithAtMostThreeGoalsThatNeedAttention: Story = {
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

const StartsWithTheFirstGoalInProgressWhenNoGoalNeedsAttention: Story = {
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
      goalCard(canvasElement, 'Arcade foundation').getByRole('button', {
        name: 'Details for Build the shared game frame',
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
  'No session found',
  "Can't tell which sessions",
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
          .getByRole('button', { name: 'Details for Publish the arcade on every merge' })
          .closest('li') as HTMLElement,
      );
      for (const [other, notice] of notices.entries()) {
        if (index === other && !known) await expect(item.getByText(notice)).toBeVisible();
        else await expect(item.queryByText(notice)).toBeNull();
      }
      if (known)
        await expect(
          item.getByRole('link', { name: /Open session Publish the arcade/ }),
        ).toBeVisible();
    },
  };
}
const SeesThatCompassFoundNoMatchingSession = sessionAbsence(0);
const SeesThatCompassCannotMatchSessions = sessionAbsence(1);
const SeesThatCompassHasNotCheckedSessions = sessionAbsence(2);
const FollowsAKnownSessionDespiteAnIncompleteMatch = sessionAbsence(1, true);

const trackerNotices = [
  'No items found',
  'Reading…',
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
      if (state === 'refused' || state === 'expired') {
        await expect(sources.getByText(/^Couldn't read ·/)).toBeVisible();
      } else {
        await expect(sources.queryByText(/^Couldn't read ·/)).toBeNull();
      }
    },
  };
}
const SeesWhenATrackerReadFoundNoItems = trackerAbsence('empty', null, 0);
const SeesWhenAGitHubSourceIsStillReading = trackerAbsence('refreshing', 'refreshing', 1);
const SeesWhyATrackerSourceWasRefused = trackerAbsence('refused', 'signed-out', 2);
const SeesWhenASourceExceedsTheReadLimit = trackerAbsence('refused', 'limit-exceeded', 3);
const SeesWhenATrackerReadHasExpired = trackerAbsence('expired', 'expired', 4);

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

const SeesWhyAFileSourceWasRefused: Story = {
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

const SeesThatNoSourcesAreListed: Story = {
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
      goal.getByRole('button', { name: 'Details for Create the seaside theme and buttons' }),
    ).toBeVisible();
    await userEvent.click(canvas.getByRole('button', { name: 'Clear' }));
    await expect(goal.getByRole('button', { name: /App shell/, pressed: true })).toBeVisible();
    await expect(
      goal.queryByRole('button', { name: 'Details for Create the seaside theme and buttons' }),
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

function largePlan(seed: number) {
  const states = ['done', 'running', 'not_started', null, 'new tracker state'] as const;
  const lanes = [];
  const goals = [];
  const sources = [];
  for (let source = 0; source < 4; source += 1) {
    const project = 'Observatory ' + (source + 1);
    const goalLanes: string[] = [];
    for (let index = 0; index < 200; index += 1) {
      seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
      const number = 8000 + source * 200 + index;
      const id = 'observatory-' + number;
      const title =
        index === 1
          ? 'Calibrate ' + 'InterferometerCalibrationReference'.repeat(6)
          : 'Trace the telescope alignment and record the result for survey ' + number;
      const state =
        index === 0 ? (source % 2 ? 'blocked' : 'waiting') : states[seed % states.length];
      lanes.push(
        reviewItem(id, title, state, {
          link: 'https://github.com/example/observatory/issues/' + number,
        }),
      );
      goalLanes.push(id);
    }
    const steps = Array.from({ length: 10 }, (_, step) => ({
      n: step + 1,
      name: 'Chart sector ' + (step + 1),
      doneWhen: 'The chart is ready to check.',
      items: goalLanes.slice(step * 20 + 1, (step + 1) * 20),
    }));
    const shared = {
      n: 0,
      name: 'Across all steps',
      doneWhen: null,
      items: goalLanes.filter((_, index) => index % 20 === 0),
    };
    if (source > 0) {
      // The same item also appears under Across all steps in each later goal.
      const common = 'observatory-8001';
      goalLanes.push(common);
      shared.items.push(common);
    }
    goals.push({ ...reviewGoal(goalLanes, project, [...steps, shared]), id: project });
    sources.push({ ...reviewSource('github project', 'ok'), label: project, position: source + 1 });
  }
  return {
    ...arcadePlan,
    goals,
    lanes,
    sources,
    asks: [],
    trackerRead: { freshForMs: 30_000, localGoals: [], localLanes: [], updates: [] },
  };
}

async function painted() {
  // A frame between these callbacks gives Chromium a chance to lay out and paint the update.
  await new Promise<void>((resolve) =>
    requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
  );
}

// Measured in Storybook Chromium. See docs/design-work-map.md#large-work-maps.
const largePlanBudget = { render: 345, find: 110, findAttempts: 5 };

export const LargeWorkMap: Story = {
  args: { plan: largePlan(1317), board: quietBoard },
  parameters: {
    viewport: {
      options: { workMapPhone: { name: '400 px', styles: { width: '400px', height: '800px' } } },
    },
  },
  globals: { viewport: { value: 'workMapPhone', isRotated: false } },
  play: async ({ args, canvasElement, mount }) =>
    atPageWidth(400, async () => {
      let readStarted = 0;
      await mount(
        <PlanBoard
          {...args}
          onPlanRead={() => {
            readStarted = performance.now();
          }}
        />,
      );
      const canvas = within(canvasElement);
      const heading = await canvas.findByRole('heading', { name: 'Work map', level: 1 });
      await painted();
      const renderMs = performance.now() - readStarted;
      console.info('Large Work map first render (ms)', renderMs.toFixed(1));
      await expect(renderMs).toBeLessThan(largePlanBudget.render);
      await expect(heading).toBeVisible();

      const closed = goalCard(canvasElement, 'Observatory 4');
      await expect(
        closed.getByRole('button', { name: /Observatory 4/, expanded: false }),
      ).toBeVisible();
      await expect(
        canvas.getAllByRole('button', { name: /Observatory [1-4]/, expanded: true }),
      ).toHaveLength(3);
      const first = goalCard(canvasElement, 'Observatory 1');
      const longTitle = first.getByRole('button', {
        name: /^Details for Calibrate Interferometer/,
      });
      await expect(longTitle.scrollWidth).toBeLessThanOrEqual(longTitle.clientWidth);
      const report = overflowReport();
      await expect(report.wide).toEqual([]);
      await expect(report.page).toBe(report.client);

      const find = canvas.getByRole('searchbox', { name: 'Find' });
      await expect(find).toHaveValue('');
      await userEvent.click(find);
      const fourth = canvas.getByRole('article', { name: 'Observatory 4' });
      const toggle = () => closed.getByRole('button', { name: /Observatory 4/ });
      const findKeystroke = async () => {
        const painting = new Promise<{ ms: number; match: Element | null }>((resolve) => {
          find.addEventListener(
            'input',
            async () => {
              const inputStarted = performance.now();
              await painted();
              const ms = performance.now() - inputStarted;
              resolve({ ms, match: fourth.querySelector('a[href$="/issues/8799"]') });
            },
            { once: true },
          );
        });
        await userEvent.keyboard('y');
        return painting;
      };
      // The fastest of several identical keystrokes, each from the unfiltered map. A slower
      // filter slows every one; a shared CI runner's stall slows one. A single keystroke read
      // 79 to 337 ms on CI for code that takes about 60 ms locally. See
      // docs/design-work-map.md#large-work-maps.
      const findMs: number[] = [];
      for (let attempt = 0; attempt < largePlanBudget.findAttempts; attempt += 1) {
        if (attempt > 0) {
          await userEvent.click(canvas.getByRole('button', { name: 'Clear' }));
          await expect(toggle()).toHaveAttribute('aria-expanded', 'false');
          await expect(find).toHaveValue('');
          await userEvent.click(find);
        }
        const { ms, match } = await findKeystroke();
        findMs.push(ms);
        await expect(match).toBeVisible();
        await expect(
          first.queryByRole('button', { name: /^Details for Calibrate Interferometer/ }),
        ).toBeNull();
      }
      console.info(
        'Large Work map Find keystrokes (ms)',
        findMs.map((ms) => ms.toFixed(1)),
      );
      await expect(Math.min(...findMs)).toBeLessThan(largePlanBudget.find);

      const clear = canvas.getByRole('button', { name: 'Clear' });
      await userEvent.click(clear);
      await expect(toggle()).toHaveAttribute('aria-expanded', 'false');

      const name = 'Open issue #8799 on GitHub';
      await expect(closed.queryByRole('link', { name })).toBeNull();
      await userEvent.type(find, '#8799');
      await expect(await closed.findByRole('link', { name })).toBeVisible();
      await expect(find).toHaveValue('#8799');
      await expect(
        closed.getByRole('button', { name: /Observatory 4/, expanded: true }),
      ).toBeVisible();

      await userEvent.click(canvas.getByRole('button', { name: 'Clear' }));
      await expect(toggle()).toHaveAttribute('aria-expanded', 'false');
      await userEvent.click(canvas.getByRole('button', { name: /Blocked/, pressed: false }));
      await expect(toggle()).toHaveAttribute('aria-expanded', 'true');
      await expect(closed.getByRole('link', { name: 'Open issue #8600 on GitHub' })).toBeVisible();
    }),
};

const AnUnfamiliarStateIsUnmeasured: Story = {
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

function conflictingItemStates(first: 'done' | 'blocked', second: 'done' | 'blocked'): Story {
  return {
    args: {
      board: quietBoard,
      plan: {
        ...contractPlan,
        goals: [reviewGoal(['a']), { ...reviewGoal(['a'], 'Print the chart'), id: 'print' }],
        lanes: [
          reviewItem('a', 'Label the chart', first),
          reviewItem('a', 'Label the chart', second),
        ],
      },
    },
    play: async ({ canvasElement }) => {
      const all = await allWork(canvasElement);
      await expect(all.getByText('Item progress is not measured')).toBeVisible();
      await expect(all.getByText('1 without a measured state.')).toBeVisible();
      await expect(
        all.getByRole('img', {
          name: 'All work: Item progress is not measured, 1 not measured',
        }),
      ).toBeVisible();
      for (const title of ['Orbit chart', 'Print the chart']) {
        const goal = goalCard(canvasElement, title);
        await userEvent.click(
          goal.getByRole('button', { name: new RegExp(title), expanded: false }),
        );
        const row = within(goal.getByRole('listitem'));
        await expect(row.getByText('Not measured')).toBeVisible();
        await expect(row.queryByText('Done')).toBeNull();
        await expect(row.queryByText('Blocked')).toBeNull();
        await expect(goal.getByText('Item progress is not measured')).toBeVisible();
        await expect(goal.queryByText(/of 1 done|1 blocked/i)).toBeNull();
      }
    },
  };
}

const TheReaderSeesAnUnmeasuredItemWhenDoneComesFirst = conflictingItemStates('done', 'blocked');
const TheReaderSeesAnUnmeasuredItemWhenBlockedComesFirst = conflictingItemStates('blocked', 'done');

const ProgressCountsOnlyItemsWithAKnownState: Story = {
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

const OnlyDroppedWorkHasNoDenominator: Story = {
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

const EmptyGoalsAndStepsHaveNoDenominator: Story = {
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
      else await expect(all.queryByText('Counts cover only the work Compass read.')).toBeNull();
      await expect(all.queryByText(/0 of 0 done/)).toBeNull();
    },
  };
}
const AnEmptyReadReportsNoListedWork = coverageStory([reviewSource('goals', 'ok')], false);
const ARefusedGoalsFileLeavesProgressUnmeasured = coverageStory(
  [reviewSource('goals', 'refused', 'over the row cap')],
  false,
  'Counts cover only the work Compass read.',
);
const APartialTrackerReadQualifiesTheVisibleTotal = coverageStory(
  [reviewSource('github project', 'refused', 'partial-result')],
  true,
  'Counts cover only the work Compass read.',
);
const ARefusedDiagramQualifiesCoverage = coverageStory(
  [reviewSource('diagrams', 'refused', 'private')],
  true,
  'Counts cover only the work Compass read.',
);
const ARefusedBriefQualifiesTheVisibleTotal = coverageStory(
  [reviewSource('lane brief', 'refused', 'over the row cap')],
  true,
  'Counts cover only the work Compass read.',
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
    await expect(item.queryByText("Can't tell which sessions")).toBeNull();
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
const FoldingAnUnmeasuredTrackerAskListShowsTheLimit = collapsedAsks(true, false, false);
const FoldingOneLocalAskShowsTheTrackerLimit = collapsedAsks(true, true, false);
const FoldingAMeasuredEmptyTrackerAskListShowsNoLimit = collapsedAsks(true, false, true);
const FoldingWithTrackerAsksDisabledShowsNoLimit = collapsedAsks(false, false, false);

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
      await expect(canvas.getByRole('button', { name: 'By goal', pressed: true })).toBeVisible();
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
const ConfiguredFileResultsFollowGoalsAndStayOutOfAllWork: Story = {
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

const ATrackerOnlyMapHasNoFileSections: Story = {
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

const AWaitingOnlyGoalStartsOpen: Story = {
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
      goals: [reviewGoal(['active', 'done', 'dropped', 'before', 'finished', 'proof', 'ink'])],
      lanes: [
        reviewItem('active', 'Print the chart', 'running', { waitsOn: ['before', 'finished'] }),
        reviewItem('done', 'Store the old chart', 'done', { waitsOn: ['before'] }),
        reviewItem('dropped', 'Retire the draft', 'dropped', { waitsOn: ['before'] }),
        reviewItem('before', 'Choose paper', 'not_started', {
          link: 'https://github.com/example/arcade/issues/6',
        }),
        reviewItem('proof', 'Check the proof', 'blocked', { waitsOn: ['ink'] }),
        reviewItem('ink', 'Mix the ink', 'not_started'),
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
    await expect(row('Check the proof').getByText('Waits on an item on the map')).toBeVisible();
    for (const title of ['Store the old chart', 'Retire the draft']) {
      const closed = row(title);
      await expect(closed.getByText(title)).toBeVisible();
      await expect(closed.queryByText(/Waits on/)).toBeNull();
    }
  },
};

const AConfiguredDiagramShowsItsCaptionAndLinkHosts: Story = {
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

const frame = 'Build the shared game frame';
const summary = 'Put all games in the same frame.';
const explanation = 'its branch 7-game-frame names this issue';
const file = 'https://github.com/example/arcade/blob/main/docs/frame.md';
const frameDetails = {
  summary,
  checklist: [
    { text: 'Frame opens', checked: true },
    { text: 'Keyboard works', checked: true },
    { text: 'Touch works', checked: false },
  ],
  additionalDates: [{ label: 'Changed', at: '2026-12-06' }],
  planFile: { href: file },
  sessions: [{ key: 'session:["claude","shell-layout"]', linkedBy: explanation }],
};

function detailsPlan(overrides: Record<string, unknown> = {}) {
  return {
    ...arcadePlan,
    lanes: arcadePlan.lanes.map((lane) =>
      lane.id === 'arcade:7' ? { ...lane, ...frameDetails, ...overrides } : lane,
    ),
  };
}

async function openFrame(canvasElement: HTMLElement) {
  const canvas = within(canvasElement);
  await allWork(canvasElement);
  const foundation = goalCard(canvasElement, 'Arcade foundation');
  await userEvent.click(
    foundation.getByRole('button', { name: /Arcade foundation/, expanded: false }),
  );
  const opener = foundation.getByRole('button', { name: `Details for ${frame}` });
  await userEvent.click(opener);
  return { canvas, opener, panel: within(canvas.getByRole('complementary', { name: frame })) };
}

export const DetailsPanel: Story = {
  name: 'Details panel — the reader sees what was published about an item',
  args: { plan: detailsPlan() },
  play: async ({ canvasElement }) => {
    const { panel } = await openFrame(canvasElement);
    await expect(panel.getByText('Arcade foundation › Step 2 · App shell')).toBeVisible();
    await expect(panel.getByText('In progress', { exact: true })).toBeVisible();
    await expect(panel.getByText(/^Changed /)).toHaveAttribute('datetime', '2026-12-06');
    await expect(panel.getByText(summary)).toBeVisible();
    await expect(panel.getByText('2 of 3 checked on the issue')).toBeVisible();
    await expect(panel.getByText('Not checked:')).toBeInTheDocument();
    await expect(panel.getByText(explanation)).toBeVisible();
    await expect(panel.getByRole('link', { name: 'Open issue #7 on GitHub' })).toHaveAttribute(
      'href',
      'https://github.com/example/arcade/issues/7',
    );
    await expect(panel.getByRole('link', { name: 'Open the plan file' })).toHaveAttribute(
      'href',
      file,
    );
  },
};

export const ItemDetails: Story = {
  name: 'Item details — the reader follows dependencies and returns to the opener',
  args: { plan: detailsPlan({ waitsOn: ['arcade:5', 'example/press#12'], waitsOnOmitted: 2 }) },
  play: async ({ canvasElement }) => {
    const { canvas, opener, panel } = await openFrame(canvasElement);
    await expect(panel.getByRole('heading', { name: frame })).toHaveFocus();
    const waits = within(panel.getByRole('region', { name: 'Waits on' }));
    await expect(waits.getByText('example/press#12')).toBeVisible();
    await expect(waits.queryByRole('link')).toBeNull();
    await expect(waits.queryByRole('button', { name: 'example/press#12' })).toBeNull();
    await expect(waits.getByText('and 2 more not shown')).toBeVisible();
    await userEvent.click(
      waits.getByRole('button', { name: /#5 Give every game its own address/ }),
    );
    const address = within(
      canvas.getByRole('complementary', { name: 'Give every game its own address' }),
    );
    await expect(
      address.getByRole('heading', { name: 'Give every game its own address' }),
    ).toHaveFocus();
    await userEvent.click(
      within(address.getByRole('region', { name: 'Unblocks' })).getByRole('button', {
        name: /#7 Build the shared game frame/,
      }),
    );
    const reopened = within(canvas.getByRole('complementary', { name: frame }));
    const unblocks = within(reopened.getByRole('region', { name: 'Unblocks' }));
    await expect(unblocks.getAllByRole('button')).toHaveLength(3);
    await userEvent.click(
      unblocks.getByRole('button', { name: /#8 Remember sound and motion settings/ }),
    );
    const settings = within(
      canvas.getByRole('complementary', { name: 'Remember sound and motion settings' }),
    );
    await expect(settings.getByText('Compass found no session for this.')).toBeVisible();
    await userEvent.keyboard('{Escape}');
    await expect(canvas.queryByRole('complementary')).toBeNull();
    await expect(opener).toHaveFocus();
  },
};

export const ShowAnAskOnTheMap: Story = {
  name: 'Show an ask on the map — the reader finds reviews after decisions',
  args: {
    plan: {
      ...arcadePlan,
      asks: [
        {
          id: 'legacy-log',
          text: 'Check the frame',
          source: 'Journal',
          at: null,
          timeLabel: null,
          lane: { id: 'arcade:7', title: 'Earlier frame title' },
        },

        {
          id: 'reply',
          kind: 'reply',
          text: 'Reply to the illustrator',
          source: 'Journal',
          lane: null,
          at: null,
          timeLabel: null,
        },
      ],
      trackerRead: { freshForMs: 30_000, localGoals: [], localLanes: [] },
      trackerAsksEnabled: true,
      trackerAsksFreshForMs: 30_000,
      trackerAsks: [
        {
          title: 'Check the flags',
          lane: 'arcade:34',
          goals: ['crab'],
          source: 'GitHub project',
          linkHost: 'github.com',
          link: 'https://github.com/example/arcade/issues/34',
        },
        {
          title: 'Check the game screen',
          lane: 'arcade:52',
          goals: ['sand'],
          source: 'Linear project',
          linkHost: 'linear.app',
          link: 'https://linear.app/arcade/issue/ARC-52',
        },

        {
          kind: 'review',
          title: 'Review the word list',
          itemId: 'arcade:50',
          lane: 'arcade:50',
          goals: ['sand'],
          source: 'GitHub project',
          linkHost: 'github.com',
          link: 'https://github.com/example/arcade/issues/50',
        },
        {
          kind: 'decision',
          itemId: 'arcade:outside',
          title: 'Choose a colour',
          lane: 'arcade:7',
          goals: [],
          source: 'GitHub project',
          linkHost: 'github.com',
          link: 'https://github.com/example/arcade/issues/70',
        },
      ],
      lanes: arcadePlan.lanes.map((lane) =>
        lane.id === 'arcade:50'
          ? { ...lane, reason: 'Labelled needs-me and assigned to you' }
          : lane,
      ),
    },
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const asks = within(await canvas.findByRole('list', { name: 'Open asks' }));
    const rows = asks.getAllByRole('listitem').map((row) => within(row));
    await expect(rows.map((row) => row.getByText(/^(Decision|Review|Reply)$/).textContent)).toEqual(
      ['Decision', 'Review', 'Reply'],
    );
    await expect(asks.getAllByText('This item is not on the Work map.')).toHaveLength(2);
    await expect(
      asks.getByRole('link', { name: /Review the word list, opens the issue/ }),
    ).toBeVisible();
    const log = within(canvas.getByRole('list', { name: 'Log asks' }));
    await expect(log.getByText(frame, { selector: 'p span' })).toBeVisible();
    const tracker = within(canvas.getByRole('list', { name: 'Tracker asks' }));
    for (const [list, label, title] of [
      [log, 'Check the frame', frame],
      [tracker, 'Check the flags', 'Add flags'],
      [tracker, 'Check the game screen', 'Build the game screen'],
    ] as const) {
      const row = within(list.getByText(label).closest('li') as HTMLElement);
      await userEvent.click(row.getByRole('button', { name: 'Show on the map' }));
      const details = within(canvas.getByRole('complementary', { name: title }));
      await userEvent.click(details.getByRole('button', { name: 'Close details' }));
    }
    const sand = goalCard(canvasElement, 'Sandcastle Words');
    await userEvent.click(sand.getByRole('button', { name: /Sandcastle Words/, expanded: true }));
    await userEvent.click(canvas.getByRole('button', { name: 'By status' }));
    const opener = asks.getByRole('button', { name: 'Show on the map' });
    await userEvent.click(opener);
    await expect(canvas.getByRole('button', { name: 'By goal', pressed: true })).toBeVisible();
    await expect(
      goalCard(canvasElement, 'Sandcastle Words').getByRole('button', {
        name: /Sandcastle Words/,
        expanded: true,
      }),
    ).toBeVisible();
    const panel = within(canvas.getByRole('complementary', { name: 'Create friendly word lists' }));
    await expect(panel.getByText('Labelled needs-me and assigned to you')).toBeVisible();
    await expect(panel.getByRole('link', { name: 'Open issue #50 on GitHub' })).toBeVisible();
    await userEvent.click(panel.getByRole('button', { name: 'Close details' }));
    await expect(canvas.queryByRole('complementary')).toBeNull();
    await expect(opener).toHaveFocus();
    await userEvent.click(opener);
    await expect(
      canvas.getByRole('complementary', { name: 'Create friendly word lists' }),
    ).toBeVisible();
  },
};

export const ByStatus: Story = {
  name: 'By status — the reader filters the cards and their column counts',
  args: {
    plan: detailsPlan({
      sessions: ['session:["claude","shell-layout"]', 'session:["claude","theme"]'],
    }),
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await allWork(canvasElement);
    await userEvent.click(canvas.getByRole('button', { name: 'By status' }));
    await expect(canvas.getByRole('button', { name: 'By status', pressed: true })).toBeVisible();
    await userEvent.click(canvas.getByRole('button', { name: 'By goal' }));
    await expect(canvas.getByRole('heading', { name: 'Goals' })).toBeVisible();
    await userEvent.click(canvas.getByRole('button', { name: 'By status' }));
    const board = within(canvas.getByRole('region', { name: 'By status' }));
    const columns = within(board.getByRole('region', { name: 'Status columns' })).getAllByRole(
      'region',
    );
    await expect(columns.map((column) => column.getAttribute('aria-label'))).toEqual([
      'Planned',
      'Waiting on you',
      'Blocked',
      'In progress',
      'Done',
    ]);
    const waiting = within(board.getByRole('region', { name: 'Waiting on you' }));
    await expect(waiting.getByText('Sandcastle Words › Game rules')).toBeVisible();
    await expect(waiting.getByRole('link', { name: 'Open issue #50 on GitHub' })).toBeVisible();
    await expect(
      waiting.getByRole('link', { name: /Open session Word lists for Sandcastle Words/ }),
    ).toBeVisible();
    await expect(
      within(board.getByRole('region', { name: 'Done' })).getAllByRole('listitem'),
    ).toHaveLength(10);
    const verifyCounts = async () => {
      for (const column of columns) {
        const cards = within(column);
        await expect(cards.getByRole('heading')).toHaveTextContent(
          `${column.getAttribute('aria-label')} ${cards.queryAllByRole('listitem').length}`,
        );
      }
    };
    await verifyCounts();
    const frameCard = within(
      board.getByRole('button', { name: `Details for ${frame}` }).closest('li') as HTMLElement,
    );
    await expect(
      frameCard.getByRole('link', { name: `Open session ${frame}, Working` }),
    ).toBeVisible();
    await expect(
      frameCard.queryByRole('link', { name: /Open session Seaside theme and buttons/ }),
    ).toBeNull();
    await userEvent.click(canvas.getByRole('button', { name: 'Has a session' }));
    await expect(
      within(board.getByRole('region', { name: 'Done' })).queryByText('Add linting and formatting'),
    ).toBeNull();
    await verifyCounts();
    await userEvent.click(canvas.getByRole('button', { name: 'Has a session' }));
    await userEvent.click(canvas.getByRole('button', { name: /^In progress \d/ }));
    await expect(waiting.getByText('Nothing here.')).toBeVisible();
    await verifyCounts();
    await userEvent.type(canvas.getByRole('searchbox', { name: 'Find' }), '#7');
    await expect(board.getAllByRole('listitem')).toHaveLength(1);
    await verifyCounts();
    await userEvent.click(board.getByRole('button', { name: `Details for ${frame}` }));
    const panel = within(canvas.getByRole('complementary', { name: frame }));
    await userEvent.click(panel.getByRole('button', { name: 'Close details' }));
    await userEvent.click(canvas.getByRole('button', { name: 'Clear' }));
    await expect(waiting.getByText('Sandcastle Words › Game rules')).toBeVisible();
  },
};

export const TheReaderScrollsStatusColumnsInsideThePhonePage: Story = {
  ...Phone,
  play: async ({ canvasElement }) =>
    atPageWidth(400, async () => {
      const canvas = within(canvasElement);
      await allWork(canvasElement);
      await userEvent.click(canvas.getByRole('button', { name: 'By status' }));
      const box = canvas.getByRole('region', { name: 'Status columns' });
      await expect(box.scrollWidth).toBeGreaterThan(box.clientWidth);
      box.scrollLeft = box.scrollWidth;
      await expect(box.scrollLeft).toBeGreaterThan(0);
      const report = overflowReport();
      await expect(report.page).toBeLessThanOrEqual(report.client);
    }),
};

const TheReaderSeesWhenNoSummaryWasPublished: Story = {
  args: { plan: detailsPlan({ summary: null }) },
  play: async ({ canvasElement }) => {
    const { panel } = await openFrame(canvasElement);
    await expect(panel.getByText('There is no summary to show.')).toBeVisible();
    await expect(panel.queryByText(summary)).toBeNull();
    await expect(panel.queryByText('There is no checklist to show.')).toBeNull();
  },
};

const TheReaderSeesWhenNoChecklistWasPublished: Story = {
  args: { plan: detailsPlan({ checklist: [] }) },
  play: async ({ canvasElement }) => {
    const { panel } = await openFrame(canvasElement);
    await expect(panel.getByText('There is no checklist to show.')).toBeVisible();
    await expect(panel.queryByText(/checked on the issue/)).toBeNull();
    await expect(panel.queryByText('There is no summary to show.')).toBeNull();
  },
};

const TheReaderSeesNoReasonWhenNoneWasPublished: Story = {
  args: { plan: detailsPlan({ state: 'blocked', reason: null }) },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await allWork(canvasElement);
    await userEvent.click(canvas.getByRole('button', { name: 'By status' }));
    await userEvent.click(canvas.getByRole('button', { name: `Details for ${frame}` }));
    const panel = within(canvas.getByRole('complementary', { name: frame }));
    await expect(panel.getByText('Blocked', { exact: true })).toBeVisible();
    await expect(panel.getByText(summary)).toBeVisible();
    await expect(panel.queryByRole('region', { name: 'Reason' })).toBeNull();
    await expect(panel.queryByText(/tracker.s status|Labelled needs-me|No reason/)).toBeNull();
  },
};

const TheReaderCanOpenASessionWithoutAnExplanation: Story = {
  args: { plan: detailsPlan({ sessions: ['session:["claude","shell-layout"]'] }) },
  play: async ({ canvasElement }) => {
    const { panel } = await openFrame(canvasElement);
    const sessions = within(panel.getByRole('region', { name: 'Sessions' }));
    await expect(
      sessions.getByRole('link', { name: `Open session ${frame}, Working` }),
    ).toBeVisible();
    await expect(
      sessions.queryByText(/Linked because|No explanation|Compass found no session/),
    ).toBeNull();
  },
};

const TheReaderSeesWhenCompassCouldNotReadDependencies: Story = {
  args: { plan: detailsPlan({ waitsOn: null, waitsOnOmitted: 2 }) },
  play: async ({ canvasElement }) => {
    const { panel } = await openFrame(canvasElement);
    await expect(panel.getByText('Compass could not read what this waits on.')).toBeVisible();
    await expect(panel.getByText('2 blockers are not shown.')).toBeVisible();
    await expect(panel.queryByText('No blockers were found.')).toBeNull();
  },
};

const TheReaderSeesWhenNoBlockersWereFound: Story = {
  args: { plan: detailsPlan({ waitsOn: [], waitsOnOmitted: -1 }) },
  play: async ({ canvasElement }) => {
    const { panel } = await openFrame(canvasElement);
    await expect(panel.getByText('No blockers were found.')).toBeVisible();
    await expect(panel.queryByText('Compass could not read what this waits on.')).toBeNull();
  },
};

/* A tracker item has no plan file to link, so its absence goes unsaid. */
const TheReaderSeesWhenNoPlanFileLinkWasPublished = {
  args: { plan: detailsPlan({ planFile: { href: 'https://example.com/docs/frame.md' } }) },
  play: async ({ canvasElement }) => {
    const { panel } = await openFrame(canvasElement);
    await expect(panel.queryByText(/No .*link to show/)).toBeNull();
    await expect(panel.queryByRole('link', { name: 'Open the plan file' })).toBeNull();
    await expect(panel.getByRole('link', { name: 'Open issue #7 on GitHub' })).toBeVisible();
  },
} satisfies Story;

const TheReaderSeesWhenNoIssueLinkWasPublished = {
  args: { plan: detailsPlan({ link: null }) },
  play: async ({ canvasElement }) => {
    const { panel } = await openFrame(canvasElement);
    await expect(panel.queryByText(/No .*link to show/)).toBeNull();
    await expect(panel.queryByRole('link', { name: /Open issue/ })).toBeNull();
    await expect(panel.getByRole('link', { name: 'Open the plan file' })).toBeVisible();
  },
} satisfies Story;

const TheReaderSeesWhenTheChangeDateIsUnknown = {
  args: { plan: detailsPlan({ additionalDates: [{ label: 'Changed', at: 'not a date' }] }) },
  play: async ({ canvasElement }) => {
    const { panel } = await openFrame(canvasElement);
    await expect(panel.getByText('Change date is not known.')).toBeVisible();
    await expect(panel.queryByText(/^Changed /)).toBeNull();
  },
} satisfies Story;

const TheReaderSeesWhenNoItemIsShownWaitingOnThis = {
  args: {
    plan: {
      ...detailsPlan(),
      lanes: detailsPlan().lanes.map((lane) => ({
        ...lane,
        waitsOn: lane.waitsOn ?? [],
      })),
    },
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await allWork(canvasElement);
    await userEvent.click(canvas.getByRole('button', { name: 'By status' }));
    await userEvent.click(
      canvas.getByRole('button', { name: 'Details for Remember sound and motion settings' }),
    );
    const panel = within(
      canvas.getByRole('complementary', { name: 'Remember sound and motion settings' }),
    );
    await userEvent.click(
      within(panel.getByRole('region', { name: 'Unblocks' })).getByRole('button', {
        name: /Add short sound effects/,
      }),
    );
    const sounds = within(canvas.getByRole('complementary', { name: 'Add short sound effects' }));
    const unblocks = within(sounds.getByRole('region', { name: 'Unblocks' }));
    await expect(
      unblocks.getByText('No items on the map are shown waiting on this.'),
    ).toBeVisible();
    await expect(unblocks.queryByRole('button')).toBeNull();
    await expect(unblocks.queryByText('No blockers were found.')).toBeNull();
  },
} satisfies Story;

function reverseLookup(
  waitsOn: unknown,
  omitted: number,
  dependent: boolean,
  message: string,
): Story {
  const plan = detailsPlan();
  return {
    args: {
      plan: {
        ...plan,
        lanes: plan.lanes.map((lane) =>
          lane.id === 'arcade:8'
            ? { ...lane, waitsOn: dependent ? ['arcade:7'] : waitsOn, waitsOnOmitted: omitted }
            : { ...lane, waitsOn: lane.id === 'arcade:7' ? [] : undefined },
        ),
      },
    },
    play: async ({ canvasElement }) => {
      const { panel } = await openFrame(canvasElement);
      const unblocks = within(panel.getByRole('region', { name: 'Unblocks' }));
      await expect(unblocks.getByText(message)).toBeVisible();
      await expect(
        unblocks.queryByText('No items on the map are shown waiting on this.'),
      ).toBeNull();
      if (dependent)
        await expect(unblocks.getByRole('button', { name: /Remember sound/ })).toBeVisible();
      else await expect(unblocks.queryByRole('button')).toBeNull();
    },
  };
}

const TheReaderSeesAnUnreadReverseLookup = reverseLookup(
  null,
  0,
  false,
  'Compass could not tell which items wait on this.',
);
const TheReaderSeesACappedReverseLookup = reverseLookup(
  [],
  2,
  false,
  'Compass could not check every item.',
);
const TheReaderSeesAKnownDependentDuringAPartialRead = reverseLookup(
  null,
  0,
  true,
  'Other items may also wait on this.',
);

const TheReaderSeesAnOmittedCountWithoutDisplayedBlockers: Story = {
  args: { plan: detailsPlan({ waitsOn: [], waitsOnOmitted: 2 }) },
  play: async ({ canvasElement }) => {
    const { panel } = await openFrame(canvasElement);
    const waits = within(panel.getByRole('region', { name: 'Waits on' }));
    await expect(waits.getByText('2 blockers are not shown.')).toBeVisible();
    await expect(waits.queryByText('No blockers were found.')).toBeNull();
  },
};

const TheReaderSeesASelfReferenceWithoutASelfLink: Story = {
  args: { plan: detailsPlan({ waitsOn: ['arcade:7'] }) },
  play: async ({ canvasElement }) => {
    const { panel } = await openFrame(canvasElement);
    const waits = within(panel.getByRole('region', { name: 'Waits on' }));
    await expect(waits.getByText('This item lists itself as a blocker.')).toBeVisible();
    await expect(waits.queryByRole('button')).toBeNull();
    const unblocks = within(panel.getByRole('region', { name: 'Unblocks' }));
    await expect(
      unblocks.queryByRole('button', { name: /Build the shared game frame/ }),
    ).toBeNull();
    await expect(unblocks.getByRole('button', { name: /Remember sound/ })).toBeVisible();
  },
};

async function openStatus(canvasElement: HTMLElement) {
  const canvas = within(canvasElement);
  await allWork(canvasElement);
  await userEvent.click(canvas.getByRole('button', { name: 'By status' }));
  return { canvas, status: within(canvas.getByRole('region', { name: 'By status' })) };
}

const TheReaderSeesIncompleteSessionMatchesBesideWaiting: Story = {
  args: {
    board: quietBoard,
    plan: {
      ...contractPlan,
      goals: [reviewGoal(['press'])],
      lanes: [
        reviewItem('press', 'Prepare the press', 'running', { sessionsReason: 'cannot-match' }),
      ],
    },
  },
  play: async ({ canvasElement }) => {
    const { status } = await openStatus(canvasElement);
    const waiting = within(status.getByRole('region', { name: 'Waiting on you' }));
    await expect(waiting.getByText('No items are marked as waiting on you.')).toBeVisible();
    await expect(waiting.getByText('Session matches are incomplete.')).toBeVisible();
    await expect(waiting.queryByText('Nothing here.')).toBeNull();
    await expect(
      within(status.getByRole('region', { name: 'In progress' })).getByText('Prepare the press'),
    ).toBeVisible();
  },
};

function statusWithoutMeasurement(plan: unknown): Story {
  return {
    args: { plan, board: quietBoard },
    play: async ({ canvasElement }) => {
      const { status } = await openStatus(canvasElement);
      await expect(status.getByText('Item progress is not measured.')).toBeVisible();
      await expect(status.queryByText('Nothing here.')).toBeNull();
      await expect(status.queryByText(/^The matching item/)).toBeNull();
      await expect(status.queryByRole('button', { name: 'View by goal' })).toBeNull();
    },
  };
}

const TheReaderSeesWhenAStatusSourceIsUnread = statusWithoutMeasurement(githubPlan('refused'));
const TheReaderSeesWhenItemStatesAreUnmeasured = statusWithoutMeasurement({
  ...contractPlan,
  goals: [reviewGoal(['a'])],
  lanes: [reviewItem('a', 'Read the gauge', null)],
});

const TheReaderSeesMeasuredEmptyStatusColumns: Story = {
  args: { plan: { ...contractPlan, goals: [], lanes: [], sources: [] }, board: quietBoard },
  play: async ({ canvasElement }) => {
    const { status } = await openStatus(canvasElement);
    await expect(
      status.getByText('A shared item has a card for each goal it serves.'),
    ).toBeVisible();
    await expect(status.getAllByText('Nothing here.')).toHaveLength(5);
    await expect(status.queryByText('Item progress is not measured.')).toBeNull();
  },
};

const TheReaderSeesWhenFiltersHideEveryStatusCard: Story = {
  play: async ({ canvasElement }) => {
    const { canvas, status } = await openStatus(canvasElement);
    await userEvent.type(canvas.getByRole('searchbox', { name: 'Find' }), 'not-a-listed-title');
    await expect(status.getByText('No items match these filters.')).toBeVisible();
    await expect(status.queryByRole('button', { name: 'View by goal' })).toBeNull();
    await expect(status.queryByText('Nothing here.')).toBeNull();
    await expect(status.queryByRole('listitem')).toBeNull();
  },
};

const TheReaderFindsNoStatusCardsForADroppedItem: Story = {
  args: {
    board: quietBoard,
    plan: {
      ...contractPlan,
      goals: [reviewGoal(['sketch'])],
      lanes: [reviewItem('sketch', 'Retire the old sketch', 'dropped')],
    },
  },
  play: async ({ canvasElement }) => {
    const { canvas, status } = await openStatus(canvasElement);
    await userEvent.type(canvas.getByRole('searchbox', { name: 'Find' }), 'old sketch');
    await expect(status.getByText('No items match these filters.')).toBeVisible();
    await expect(status.queryByText(/^The matching item/)).toBeNull();
    await expect(status.queryByRole('button', { name: 'View by goal' })).toBeNull();
  },
};

export const TheReaderFindsAnItemWithoutAMeasuredStateByGoal: Story = {
  args: {
    board: quietBoard,
    plan: {
      ...contractPlan,
      goals: [
        reviewGoal(['gauge', 'spare', 'chart']),
        { ...reviewGoal(['gauge'], 'Readings'), id: 'readings' },
      ],
      lanes: [
        reviewItem('gauge', 'Read the gauge', null, {
          link: 'https://github.com/example/observatory/issues/42',
        }),
        reviewItem('spare', 'Read the spare gauge', 'Status not recognised'),
        reviewItem('chart', 'Print the chart', 'done'),
      ],
    },
  },
  play: async ({ canvasElement }) => {
    const { canvas, status } = await openStatus(canvasElement);
    const find = canvas.getByRole('searchbox', { name: 'Find' });
    await userEvent.type(find, 'gauge');
    await expect(status.getByText('The matching items have no measured state.')).toBeVisible();
    await userEvent.clear(find);
    await userEvent.type(find, '#42');
    await expect(status.getByText('The matching item has no measured state.')).toBeVisible();
    await expect(status.queryByText('No items match these filters.')).toBeNull();
    await expect(status.queryByText('Nothing here.')).toBeNull();
    await expect(status.queryByRole('listitem')).toBeNull();
    const done = canvas.getByRole('button', { name: 'Done 1' });
    await userEvent.click(done);
    await expect(status.getByText('No items match these filters.')).toBeVisible();
    await expect(status.queryByRole('button', { name: 'View by goal' })).toBeNull();
    await userEvent.click(done);
    await userEvent.click(canvas.getByRole('button', { name: 'By goal', pressed: false }));
    const goal = goalCard(canvasElement, 'Orbit chart');
    await expect(goal.getByText('Read the gauge')).toBeVisible();
    await userEvent.click(canvas.getByRole('button', { name: 'Close all' }));
    await expect(goal.queryByText('Read the gauge')).toBeNull();
    await userEvent.click(canvas.getByRole('button', { name: 'By status', pressed: false }));
    const reopenedStatus = within(canvas.getByRole('region', { name: 'By status' }));
    await userEvent.click(reopenedStatus.getByRole('button', { name: 'View by goal' }));
    await expect(canvas.getByRole('button', { name: 'By goal', pressed: true })).toHaveFocus();
    await expect(find).toHaveValue('#42');
    const reopened = goalCard(canvasElement, 'Orbit chart');
    await expect(reopened.getByText('Read the gauge')).toBeVisible();
    await expect(reopened.getByText('Not measured')).toBeVisible();
    await expect(reopened.queryByText('Print the chart')).toBeNull();
  },
};

export const TheReaderCountsOnlyReadableChecklistEntries: Story = {
  args: {
    plan: detailsPlan({
      checklist: [
        { text: '   ', checked: false },
        { text: '\u0007\u001b', checked: true },
        { text: 'FIRST\u202e \u2067שלום\u2069', checked: true },
      ],
    }),
  },
  play: async ({ canvasElement }) => {
    const { panel } = await openFrame(canvasElement);
    const checklist = within(panel.getByRole('region', { name: 'Done when' }));
    await expect(checklist.getByText('1 of 1 checked on the issue')).toBeVisible();
    await expect(checklist.getByText('FIRST שלום')).toBeVisible();
    await expect(checklist.getAllByRole('listitem')).toHaveLength(1);
  },
};

const TheReaderSeesNoChecklistWhenAllItsEntriesAreBlank: Story = {
  ...TheReaderSeesWhenNoChecklistWasPublished,
  args: { plan: detailsPlan({ checklist: [{ text: ' \u0007\u202e\u2067 ', checked: true }] }) },
};

const TheReaderSeesNoReasonOnAnItemInProgress: Story = {
  args: { plan: detailsPlan({ reason: 'The tracker status is Blocked' }) },
  play: async ({ canvasElement }) => {
    const { panel } = await openFrame(canvasElement);
    await expect(panel.getByText('In progress', { exact: true })).toBeVisible();
    await expect(panel.queryByRole('region', { name: 'Reason' })).toBeNull();
    await expect(panel.queryByText('The tracker status is Blocked')).toBeNull();
  },
};

const TheReaderKeepsAKnownSessionWithIncompleteMatches: Story = {
  args: { plan: detailsPlan({ sessionsReason: 'cannot-match' }) },
  play: async ({ canvasElement }) => {
    const { panel } = await openFrame(canvasElement);
    const sessions = within(panel.getByRole('region', { name: 'Sessions' }));
    await expect(
      sessions.getByRole('link', { name: `Open session ${frame}, Working` }),
    ).toBeVisible();
    await expect(sessions.getByText('Other sessions may also work on this.')).toBeVisible();
    await expect(
      sessions.queryByText('Compass can\x27t tell which sessions work on this.'),
    ).toBeNull();
    await expect(sessions.queryByText('Compass found no session for this.')).toBeNull();
  },
};

const TheReaderGetsTheSameSessionAnswerInTheRowAndDetails: Story = {
  args: { plan: detailsPlan({ sessions: [], sessionsReason: undefined }) },
  play: async ({ canvasElement }) => {
    const { opener, panel } = await openFrame(canvasElement);
    const row = within(opener.closest('li') as HTMLElement);
    const sessions = within(panel.getByRole('region', { name: 'Sessions' }));
    await expect(row.getByText('Sessions not checked yet')).toBeVisible();
    await expect(sessions.getByText('Sessions not checked yet.')).toBeVisible();
    for (const surface of [row, sessions]) {
      await expect(surface.queryByText(/no session found|found no session/i)).toBeNull();
      await expect(surface.queryByText(/can't tell which sessions/i)).toBeNull();
      await expect(surface.queryByRole('link', { name: /^Open session/ })).toBeNull();
    }
  },
};

const TheReaderSeesIncompleteSessionMatchesInBothViews: Story = {
  args: {
    board: quietBoard,
    plan: {
      ...contractPlan,
      goals: [reviewGoal(['chart'])],
      lanes: [
        reviewItem('chart', 'Label the chart', 'running', {
          sessions: [],
          sessionsReason: undefined,
        }),
      ],
    },
  },
  play: async ({ canvasElement }) => {
    await allWork(canvasElement);
    const goal = goalCard(canvasElement, 'Orbit chart');
    await expect(goal.getByText('Session matches are incomplete')).toBeVisible();
    await expect(goal.queryByText('No session is working on this')).toBeNull();
    await expect(goal.getByText('Sessions not checked yet')).toBeVisible();

    const { status } = await openStatus(canvasElement);
    const waiting = within(status.getByRole('region', { name: 'Waiting on you' }));
    await expect(waiting.getByText('Session matches are incomplete.')).toBeVisible();
    await expect(waiting.getByText('No items are marked as waiting on you.')).toBeVisible();
    await expect(waiting.queryByText('Nothing here.')).toBeNull();
  },
};

const TheReaderSeesNoPlanFileLinkWhenTheAddressHasAQuery: Story = {
  ...TheReaderSeesWhenNoPlanFileLinkWasPublished,
  args: { plan: detailsPlan({ planFile: { href: `${file}?plain=1` } }) },
};

const TheReaderSeesNoPlanFileLinkWhenTheAddressIsAnIssue: Story = {
  ...TheReaderSeesWhenNoPlanFileLinkWasPublished,
  args: { plan: detailsPlan({ planFile: { href: 'https://github.com/example/arcade/issues/7' } }) },
};

const absenceRegion = 'Not everything is on this map';
const storySource = {
  kind: 'github project',
  label: 'GitHub project',
  fileLabel: null,
  position: null,
  link: null,
} as const;

export const NoSettingsFile: Story = {
  args: { plan: { state: 'not-configured' } },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(await canvas.findByRole('heading', { name: 'Work map', level: 1 })).toBeVisible();
    await expect(canvas.getByRole('heading', { name: 'Set up the Work map' })).toBeVisible();
    await expect(
      canvas.getByText(/the steps toward each one, the work in each step/),
    ).toBeVisible();
    await expect(canvas.getByRole('button', { name: 'Copy' })).toBeVisible();
    await expect(canvas.getByText(/^Please set up Work map/)).not.toHaveTextContent(
      /plan board|Open Plan/,
    );
    await expect(canvas.queryByRole('region', { name: 'All work' })).toBeNull();
  },
};

export const SourcesNotRead: Story = {
  args: {
    plan: {
      ...arcadePlan,
      sources: [
        { ...storySource, state: 'refreshing', reason: 'refreshing' },
        {
          ...storySource,
          kind: 'linear project',
          label: 'Linear project',
          state: 'refused',
          reason: 'signed-out',
        },
        { ...storySource, kind: 'goals', label: 'Plan files', state: 'refused', reason: 'missing' },
      ],
    },
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const notice = within(await canvas.findByRole('region', { name: absenceRegion }));
    await expect(notice.getAllByRole('listitem')).toHaveLength(3);
    await expect(
      notice.getByText(
        'GitHub project is still being read. Its goals appear here when the read finishes.',
      ),
    ).toBeVisible();
    await expect(
      notice.getByText(
        /Compass couldn't read Linear project.*Sign in to linear again, then refresh\./,
      ),
    ).toBeVisible();
    await expect(
      notice.getByText(/Compass didn't read Plan files.*The file is missing\./),
    ).toBeVisible();
    await expect(canvas.getByText('Counts cover only the work Compass read.')).toBeVisible();
    const sources = within(canvas.getByRole('region', { name: 'Sources' }));
    await expect(sources.getByText('Reading…')).toBeVisible();
    await expect(sources.getByText(/^Couldn't read ·/)).toBeVisible();
    await expect(sources.getByText(/^Refused ·/)).toBeVisible();
  },
};

const ticketRows = (length: number) =>
  Array.from({ length }, (_, index) => ({
    ...arcadePlan.lanes[0],
    id: `ticket-${index + 1}`,
    title: `Ticket rule ${index + 1}`,
    link: `https://github.com/example/arcade/issues/${101 + index}`,
    state: index < 14 ? 'done' : index === length - 1 ? 'blocked' : 'not_started',
    sessions: [],
    sessionsReason: 'none-found',
  }));
const longRows = ticketRows(40);
const longGoal = {
  ...arcadePlan.goals[0],
  id: 'tickets',
  title: 'Ticket machine',
  lanes: longRows.map(({ id }) => id),
  steps: [{ n: 1, name: 'Ticket rules', doneWhen: null, items: longRows.map(({ id }) => id) }],
};

const cappedRows = ticketRows(200);
const cappedGoal = {
  ...longGoal,
  title: 'Prize counter',
  lanes: cappedRows.map(({ id }) => id),
  steps: [],
  itemCap: 200,
};

export const IncompleteRead: Story = {
  args: {
    plan: {
      ...arcadePlan,
      goals: [cappedGoal, ...arcadePlan.goals],
      lanes: [...cappedRows, ...arcadePlan.lanes],
      sources: [
        {
          ...storySource,
          state: 'ok',
          reason: null,
          itemCap: 200,
          link: 'https://github.com/orgs/example/projects/2',
        },
      ],
      trackerRead: { freshForMs: 30_000, localGoals: [], localLanes: [] },
    },
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const notice = within(await canvas.findByRole('region', { name: absenceRegion }));
    await expect(
      notice.getByText(/GitHub project has more than 200 items\. Compass read the first 200/),
    ).toBeVisible();
    const prizes = goalCard(canvasElement, 'Prize counter');
    await expect(prizes.getByText('Counts cover the first 200 items.')).toBeVisible();
    await expect(canvas.queryByText(/Compass stopped reading there/)).toBeNull();
    await expect(canvas.getAllByText(/Counts cover the first/)).toHaveLength(1);
    await expect(canvas.getByText('Counts cover only the work Compass read.')).toBeVisible();
    await expect(
      within(canvas.getByRole('region', { name: 'Sources' })).getByText(
        'Read · stopped at 200 items',
      ),
    ).toBeVisible();
  },
};

export const GoalWithNoSteps: Story = {
  args: {
    plan: {
      ...arcadePlan,
      goals: [
        { ...longGoal, steps: [], stepsReason: 'no-steps', lanes: longGoal.lanes.slice(0, 5) },
      ],
      lanes: longRows.slice(0, 5),
    },
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await canvas.findByRole('article', { name: 'Ticket machine' });
    const card = goalCard(canvasElement, 'Ticket machine');
    await userEvent.click(card.getByRole('button', { name: /Ticket machine/, expanded: false }));
    await expect(
      card.getByText('This goal has no steps, so its items are listed directly.'),
    ).toBeVisible();
    await expect(card.queryByRole('heading', { name: 'Steps' })).toBeNull();
    await expect(card.queryByText('Across all steps')).toBeNull();
    await expect(
      within(card.getByRole('list', { name: 'Ticket machine items' })).getAllByRole('listitem'),
    ).toHaveLength(5);
    await expect(card.getByText('5 of 5 done')).toBeVisible();
    await expect(canvas.queryByRole('region', { name: absenceRegion })).toBeNull();
    await userEvent.click(card.getByRole('button', { name: 'Details for Ticket rule 1' }));
    await expect(
      within(canvas.getByRole('complementary', { name: 'Ticket rule 1' })).getByText(
        'Ticket machine',
      ),
    ).toBeVisible();
  },
};

async function revisitTicketDetails(canvas: ReturnType<typeof within>) {
  await userEvent.click(canvas.getByRole('button', { name: 'Details for Ticket rule 26' }));
  const nav = within(canvas.getByRole('navigation', { name: 'Primary' }));
  await userEvent.click(nav.getByRole('link', { name: 'Settings' }));
  await canvas.findByRole('heading', { level: 1, name: 'Settings' });
  await userEvent.click(nav.getByRole('link', { name: 'Work map' }));
  await canvas.findByRole('complementary', { name: 'Ticket rule 26' });
  await userEvent.keyboard('{Escape}');
  await expect(canvas.queryByRole('complementary', { name: 'Ticket rule 26' })).toBeNull();
  await expect(canvas.getByRole('button', { name: 'Details for Ticket rule 26' })).toHaveFocus();
}

export const LongStep: Story = {
  args: { plan: { ...arcadePlan, goals: [longGoal], lanes: longRows } },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const region = { name: 'Step 1 · Ticket rules' };
    await canvas.findByRole('region', region);
    const step = () => within(canvas.getByRole('region', region));
    await expect(step().getAllByRole('listitem')).toHaveLength(25);
    await expect(step().getByText('Showing 25 of 40')).toBeVisible();
    await expect(canvas.queryByText(/Find or a filter narrows the list/)).toBeNull();
    const card = goalCard(canvasElement, 'Ticket machine');
    await expect(
      card.getByRole('button', { name: /Ticket rules/, pressed: false }),
    ).toHaveTextContent(/14 of 40 done/);
    await userEvent.type(canvas.getByRole('searchbox', { name: 'Find' }), '#140');
    await expect(step().getByRole('button', { name: 'Details for Ticket rule 40' })).toBeVisible();
    await userEvent.click(canvas.getByRole('button', { name: 'Clear' }));
    await userEvent.click(canvas.getByRole('button', { name: 'Blocked 1' }));
    await expect(step().getByRole('button', { name: 'Details for Ticket rule 40' })).toBeVisible();
    await userEvent.click(canvas.getByRole('button', { name: 'Clear' }));
    await userEvent.click(step().getByRole('button', { name: 'Show all 40' }));
    await expect(step().getAllByRole('listitem')).toHaveLength(40);
    await expect(step().getByRole('button', { name: 'Details for Ticket rule 26' })).toHaveFocus();
    await expect(step().queryByText(/^Showing 25 of/)).toBeNull();
    await revisitTicketDetails(canvas);
    await expect(step().getAllByRole('listitem')).toHaveLength(40);
  },
};

export const LongDirectList: Story = {
  args: {
    plan: {
      ...arcadePlan,
      goals: [{ ...longGoal, steps: [], stepsReason: 'no-steps' }],
      lanes: longRows,
    },
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await canvas.findByRole('list', { name: 'Ticket machine items' });
    const card = goalCard(canvasElement, 'Ticket machine');
    const rows = () =>
      within(card.getByRole('list', { name: 'Ticket machine items' })).getAllByRole('listitem');
    await expect(rows()).toHaveLength(25);
    await expect(card.getByText('Showing 25 of 40')).toBeVisible();
    await expect(card.getByText('14 of 40 done')).toBeVisible();
    await userEvent.type(canvas.getByRole('searchbox', { name: 'Find' }), '#140');
    await expect(card.getByRole('button', { name: 'Details for Ticket rule 40' })).toBeVisible();
    await userEvent.click(canvas.getByRole('button', { name: 'Clear' }));
    await userEvent.click(card.getByRole('button', { name: 'Show all 40' }));
    await expect(rows()).toHaveLength(40);
    await revisitTicketDetails(canvas);
    await expect(
      within(
        goalCard(canvasElement, 'Ticket machine').getByRole('list', {
          name: 'Ticket machine items',
        }),
      ).getAllByRole('listitem'),
    ).toHaveLength(40);
  },
};

export const SessionsUnreadable: Story = {
  args: {
    plan: {
      ...arcadePlan,
      unreadSessionStores: ['codex'],
      lanes: arcadePlan.lanes.map((lane) => ({ ...lane, sessionsReason: 'cannot-match' })),
    },
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const notice = within(await canvas.findByRole('region', { name: absenceRegion }));
    await expect(notice.getByText(/^Compass couldn't read Codex's session files/)).toBeVisible();
    const card = goalCard(canvasElement, 'Arcade foundation');
    await userEvent.click(card.getByRole('button', { name: /Arcade foundation/, expanded: false }));
    await expect(card.getAllByText("Can't tell which sessions").length).toBeGreaterThan(0);
    await expect(canvas.queryByText('No session found')).toBeNull();
    await expect(canvas.queryByText("Maybe others Compass can't see")).toBeNull();
    const matched = card
      .getByRole('link', { name: 'Open session Build the shared game frame, Working' })
      .closest('li');
    if (!matched) throw new Error('Expected a session in an item row');
    await expect(within(matched).queryByText(/tell which sessions/)).toBeNull();
    await userEvent.click(
      card.getByRole('button', { name: 'Details for Remember sound and motion settings' }),
    );
    const panel = within(
      canvas.getByRole('complementary', { name: 'Remember sound and motion settings' }),
    );
    await expect(
      panel.getByText(/Compass couldn't read Codex's session files.*Check.*read access.*refresh/),
    ).toBeVisible();
    await expect(panel.getByText("Compass can't tell which sessions work on this.")).toBeVisible();
    await expect(panel.queryByText(/Compass found no session|No session found/)).toBeNull();
  },
};

export const UnverifiedStepPlacement: Story = {
  args: {
    plan: {
      ...arcadePlan,
      goals: [
        { ...longGoal, steps: [], stepsReason: 'unverified', lanes: longGoal.lanes.slice(0, 5) },
      ],
      lanes: longRows.slice(0, 5),
    },
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await canvas.findByRole('article', { name: 'Ticket machine' });
    const card = goalCard(canvasElement, 'Ticket machine');
    await userEvent.click(card.getByRole('button', { name: /Ticket machine/, expanded: false }));
    await expect(
      card.getByText("Compass couldn't tell how these items fit into steps."),
    ).toBeVisible();
    await expect(card.queryByText(/This goal has no steps/)).toBeNull();
    await expect(card.getByRole('button', { name: 'Details for Ticket rule 1' })).toBeVisible();
  },
};

const completeEmptyGoal = {
  ...cappedProjectPayload.goals[0],
  id: 'complete-empty',
  title: 'Complete empty goal',
  itemCap: undefined,
  stepsReason: 'no-steps',
};

export const CappedProjectWithoutIssues: Story = {
  args: {
    plan: {
      ...cappedProjectPayload,
      goals: [...cappedProjectPayload.goals, completeEmptyGoal],
      trackerRead: { ...cappedProjectPayload.trackerRead, localGoals: [completeEmptyGoal] },
    },
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await canvas.findByRole('article', { name: 'Expedition planning' });
    const card = goalCard(canvasElement, 'Expedition planning');
    const empty = 'No issues were found in the first 200 project items.';
    await expect(card.getByText(empty)).toBeVisible();
    await expect(card.getByRole('img', { name: `Expedition planning: ${empty}` })).toBeVisible();
    await expect(card.queryByText('No session is working on this')).toBeNull();
    await userEvent.click(
      card.getByRole('button', { name: /Expedition planning/, expanded: false }),
    );
    await expect(card.getAllByText(empty)).toHaveLength(2);
    await expect(card.queryByText('No items serve this goal yet.')).toBeNull();
    await expect(card.queryByText('No work is listed yet')).toBeNull();
    const complete = goalCard(canvasElement, 'Complete empty goal');
    await expect(complete.getByText('No work is listed yet')).toBeVisible();
    await userEvent.click(
      complete.getByRole('button', { name: /Complete empty goal/, expanded: false }),
    );
    await expect(complete.getByText('No items serve this goal yet.')).toBeVisible();
  },
};

export const RefusedSourcesWithPathLabels: Story = {
  args: {
    plan: {
      ...contractPlan,
      sources: [
        {
          ...storySource,
          kind: 'goals',
          label: '/tmp/work-map-label-canary',
          fileLabel: 'C:\\Work\\private-file-canary',
          position: 1,
          state: 'refused',
          reason: 'missing',
        },
        {
          ...storySource,
          kind: 'goals',
          label: '/tmp/work-map-label-canary',
          position: 2,
          state: 'refused',
          reason: 'missing',
        },
        {
          ...storySource,
          kind: 'goals',
          label: 'Repository 1',
          state: 'refused',
          reason: 'missing',
        },
      ],
    },
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const notice = within(await canvas.findByRole('region', { name: absenceRegion }));
    const sources = within(canvas.getByRole('region', { name: 'Sources' }));
    await expect(notice.getAllByRole('listitem')).toHaveLength(3);
    await expect(sources.getAllByRole('listitem')).toHaveLength(3);
    await expect(canvas.queryByText(/label-canary|private-file-canary/)).toBeNull();
    for (const name of [
      'Repository 1 (2) · goals 1',
      'Repository 1 (2) · goals 2',
      'Repository 1',
    ]) {
      await expect(sources.getByText(name)).toBeVisible();
      await expect(
        notice.getByText(
          `Compass didn't read ${name}. The file is missing. Check the source in Work map settings, then refresh.`,
        ),
      ).toBeVisible();
    }
  },
};

const statusRows = ticketRows(60);

/* Planned sits first because work reads left to right toward done. A long column shows its first
   25 cards, as a long step does, and Show all moves focus to the first card it reveals. */
export const ByStatusShowsTheFirstCardsOfALongColumn: Story = {
  args: {
    plan: {
      ...arcadePlan,
      goals: [
        {
          ...longGoal,
          lanes: statusRows.map(({ id }) => id),
          steps: [{ ...longGoal.steps[0], items: statusRows.map(({ id }) => id) }],
        },
      ],
      lanes: statusRows,
    },
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await allWork(canvasElement);
    await userEvent.click(canvas.getByRole('button', { name: 'By status' }));
    const columns = within(canvas.getByRole('region', { name: 'Status columns' }));
    const planned = () => within(columns.getByRole('region', { name: 'Planned' }));
    await expect(columns.getAllByRole('region')[0]).toHaveAttribute('aria-label', 'Planned');
    await expect(planned().getByRole('heading')).toHaveTextContent('Planned 45');
    await expect(planned().getAllByRole('listitem')).toHaveLength(25);
    await expect(planned().getByText('Showing 25 of 45')).toBeVisible();
    await userEvent.click(planned().getByRole('button', { name: 'Show all 45' }));
    await expect(planned().getAllByRole('listitem')).toHaveLength(45);
    await expect(
      planned().getByRole('button', { name: 'Details for Ticket rule 40' }),
    ).toHaveFocus();
    await expect(planned().queryByText(/^Showing 25 of/)).toBeNull();
  },
};

/* A card's grid track once grew to a session name's unwrapped width, so the pill and the line
   above it ran past the card's edge. */
export const ByStatusKeepsSessionPillsInsideTheirCards: Story = {
  args: {
    board: {
      ...arcadeBoard,
      sessions: arcadeBoard.sessions.map((session) =>
        session.sid === 'word-list'
          ? { ...session, title: 'Boardwalkwordlistsburndownsessionwithaverylongunbrokenname' }
          : session,
      ),
    },
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await allWork(canvasElement);
    await userEvent.click(canvas.getByRole('button', { name: 'By status' }));
    const columns = canvas.getByRole('region', { name: 'Status columns' });
    const check = async () => {
      const pills = within(columns).getAllByRole('link', { name: /^Open session / });
      await expect(pills.length).toBeGreaterThan(0);
      for (const pill of pills) {
        // The card itself once grew with its pill, so hold both to the column that holds them.
        const card = (pill.closest('li') as HTMLElement).getBoundingClientRect();
        const column = (pill.closest('section') as HTMLElement).getBoundingClientRect();
        const box = pill.getBoundingClientRect();
        await expect(card.right).toBeLessThanOrEqual(column.right + 0.5);
        await expect(box.right).toBeLessThanOrEqual(card.right + 0.5);
        await expect(box.left).toBeGreaterThanOrEqual(card.left - 0.5);
      }
    };
    await check();
    await atPageWidth(1100, check);
  },
};

const TheReaderSeesOnceWhenNeitherLinkWasPublished: Story = {
  args: { plan: detailsPlan({ link: null, planFile: null }) },
  play: async ({ canvasElement }) => {
    const { panel } = await openFrame(canvasElement);
    await expect(panel.getByText('No issue or plan file link to show.')).toBeVisible();
    await expect(panel.queryByRole('link', { name: /Open issue|Open the plan file/ })).toBeNull();
  },
};

/* A one-line title that cannot wrap once widened the panel's grid past its own edge, which put
   the close button and the ends of its rows off the screen. */
export const TheDetailsPanelKeepsLongTitlesInsideIt: Story = {
  args: {
    plan: {
      ...detailsPlan({ sessions: ['session:["claude","shell-layout"]'] }),
      goals: arcadePlan.goals.map((goal) => ({
        ...goal,
        steps: goal.steps?.map((step) =>
          step.name === 'App shell'
            ? { ...step, name: 'App shell, page navigation and the shared layout every game uses' }
            : step,
        ),
      })),
      lanes: detailsPlan({ sessions: ['session:["claude","shell-layout"]'] }).lanes.map((lane) =>
        lane.id === 'arcade:8'
          ? {
              ...lane,
              title:
                'Remember sound and motion settings across every game, every visit and every device the reader uses',
            }
          : lane,
      ),
    },
  },
  play: async ({ canvasElement }) => {
    const { canvas, panel } = await openFrame(canvasElement);
    const aside = canvas.getByRole('complementary', { name: frame });
    const fits = async () => {
      await expect(aside.scrollWidth).toBeLessThanOrEqual(aside.clientWidth);
      const close = panel.getByRole('button', { name: 'Close details' }).getBoundingClientRect();
      await expect(close.right).toBeLessThanOrEqual(aside.getBoundingClientRect().right);
    };
    await fits();
    // On a phone the panel is the screen's width, the narrowest it gets.
    await atPageWidth(400, fits);
    await expect(
      within(panel.getByRole('region', { name: 'Unblocks' })).getByRole('button', {
        name: /#8 Remember sound and motion settings across every game/,
      }),
    ).toBeVisible();
  },
};

export const SourcesThatGaveNothing: Story = inTurn(meta, {
  'sees when a tracker read found no items': SeesWhenATrackerReadFoundNoItems,
  'sees when a git hub source is still reading': SeesWhenAGitHubSourceIsStillReading,
  'sees why a tracker source was refused': SeesWhyATrackerSourceWasRefused,
  'sees when a source exceeds the read limit': SeesWhenASourceExceedsTheReadLimit,
  'sees when a tracker read has expired': SeesWhenATrackerReadHasExpired,
  'sees why a file source was refused': SeesWhyAFileSourceWasRefused,
  'sees that no sources are listed': SeesThatNoSourcesAreListed,
});

export const SessionMatchingAbsences: Story = inTurn(meta, {
  'sees that compass found no matching session': SeesThatCompassFoundNoMatchingSession,
  'sees that compass cannot match sessions': SeesThatCompassCannotMatchSessions,
  'sees that compass has not checked sessions': SeesThatCompassHasNotCheckedSessions,
  'follows a known session despite an incomplete match':
    FollowsAKnownSessionDespiteAnIncompleteMatch,
});

export const FoldingTheWaitingList: Story = inTurn(meta, {
  'folding an unmeasured tracker ask list shows the limit':
    FoldingAnUnmeasuredTrackerAskListShowsTheLimit,
  'folding one local ask shows the tracker limit': FoldingOneLocalAskShowsTheTrackerLimit,
  'folding a measured empty tracker ask list shows no limit':
    FoldingAMeasuredEmptyTrackerAskListShowsNoLimit,
  'folding with tracker asks disabled shows no limit': FoldingWithTrackerAsksDisabledShowsNoLimit,
});

export const ProgressOnlyCountsWhatWasMeasured: Story = inTurn(meta, {
  'an unfamiliar state is unmeasured': AnUnfamiliarStateIsUnmeasured,
  'the reader sees an unmeasured item when done comes first':
    TheReaderSeesAnUnmeasuredItemWhenDoneComesFirst,
  'the reader sees an unmeasured item when blocked comes first':
    TheReaderSeesAnUnmeasuredItemWhenBlockedComesFirst,
  'progress counts only items with a known state': ProgressCountsOnlyItemsWithAKnownState,
  'only dropped work has no denominator': OnlyDroppedWorkHasNoDenominator,
  'empty goals and steps have no denominator': EmptyGoalsAndStepsHaveNoDenominator,
});

export const CountsThatCoverOnlyWhatWasRead: Story = inTurn(meta, {
  'an empty read reports no listed work': AnEmptyReadReportsNoListedWork,
  'a refused goals file leaves progress unmeasured': ARefusedGoalsFileLeavesProgressUnmeasured,
  'a partial tracker read qualifies the visible total': APartialTrackerReadQualifiesTheVisibleTotal,
  'a refused diagram qualifies coverage': ARefusedDiagramQualifiesCoverage,
  'a refused brief qualifies the visible total': ARefusedBriefQualifiesTheVisibleTotal,
});

export const WhichGoalStartsOpen: Story = inTurn(meta, {
  'starts with at most three goals that need attention':
    StartsWithAtMostThreeGoalsThatNeedAttention,
  'starts with the first goal in progress when no goal needs attention':
    StartsWithTheFirstGoalInProgressWhenNoGoalNeedsAttention,
  'a waiting only goal starts open': AWaitingOnlyGoalStartsOpen,
});

export const DetailsNothingPublished: Story = inTurn(meta, {
  'the reader sees when no summary was published': TheReaderSeesWhenNoSummaryWasPublished,
  'the reader sees when no checklist was published': TheReaderSeesWhenNoChecklistWasPublished,
  'the reader sees no reason when none was published': TheReaderSeesNoReasonWhenNoneWasPublished,
  'the reader can open a session without an explanation':
    TheReaderCanOpenASessionWithoutAnExplanation,
  'the reader sees when the change date is unknown': TheReaderSeesWhenTheChangeDateIsUnknown,
  'the reader sees no checklist when all its entries are blank':
    TheReaderSeesNoChecklistWhenAllItsEntriesAreBlank,
  'the reader sees no reason on an item in progress': TheReaderSeesNoReasonOnAnItemInProgress,
});

export const DetailsLinksNotShown: Story = inTurn(meta, {
  'the reader sees when no plan file link was published':
    TheReaderSeesWhenNoPlanFileLinkWasPublished,
  'the reader sees when no issue link was published': TheReaderSeesWhenNoIssueLinkWasPublished,
  'the reader sees no plan file link when the address has a query':
    TheReaderSeesNoPlanFileLinkWhenTheAddressHasAQuery,
  'the reader sees no plan file link when the address is an issue':
    TheReaderSeesNoPlanFileLinkWhenTheAddressIsAnIssue,
  'the reader sees once when neither link was published':
    TheReaderSeesOnceWhenNeitherLinkWasPublished,
});

export const WhatAnItemWaitsOn: Story = inTurn(meta, {
  'the reader sees when compass could not read dependencies':
    TheReaderSeesWhenCompassCouldNotReadDependencies,
  'the reader sees when no blockers were found': TheReaderSeesWhenNoBlockersWereFound,
  'the reader sees when no item is shown waiting on this':
    TheReaderSeesWhenNoItemIsShownWaitingOnThis,
  'the reader sees an unread reverse lookup': TheReaderSeesAnUnreadReverseLookup,
  'the reader sees a capped reverse lookup': TheReaderSeesACappedReverseLookup,
  'the reader sees a known dependent during a partial read':
    TheReaderSeesAKnownDependentDuringAPartialRead,
  'the reader sees an omitted count without displayed blockers':
    TheReaderSeesAnOmittedCountWithoutDisplayedBlockers,
  'the reader sees a self reference without a self link':
    TheReaderSeesASelfReferenceWithoutASelfLink,
});

export const IncompleteSessionMatches: Story = inTurn(meta, {
  'the reader keeps a known session with incomplete matches':
    TheReaderKeepsAKnownSessionWithIncompleteMatches,
  'the reader gets the same session answer in the row and details':
    TheReaderGetsTheSameSessionAnswerInTheRowAndDetails,
  'the reader sees incomplete session matches in both views':
    TheReaderSeesIncompleteSessionMatchesInBothViews,
  'the reader sees incomplete session matches beside waiting':
    TheReaderSeesIncompleteSessionMatchesBesideWaiting,
});

export const ByStatusWithNoCards: Story = inTurn(meta, {
  'the reader sees when a status source is unread': TheReaderSeesWhenAStatusSourceIsUnread,
  'the reader sees when item states are unmeasured': TheReaderSeesWhenItemStatesAreUnmeasured,
  'the reader sees measured empty status columns': TheReaderSeesMeasuredEmptyStatusColumns,
  'the reader sees when filters hide every status card':
    TheReaderSeesWhenFiltersHideEveryStatusCard,
  'the reader finds no status cards for a dropped item': TheReaderFindsNoStatusCardsForADroppedItem,
});

export const FileSections: Story = inTurn(meta, {
  'configured file results follow goals and stay out of all work':
    ConfiguredFileResultsFollowGoalsAndStayOutOfAllWork,
  'a tracker only map has no file sections': ATrackerOnlyMapHasNoFileSections,
  'a configured diagram shows its caption and link hosts':
    AConfiguredDiagramShowsItsCaptionAndLinkHosts,
});
