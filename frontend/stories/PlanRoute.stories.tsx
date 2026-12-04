import type { Meta, StoryObj } from '@storybook/react-vite';
import { useEffect, useState } from 'react';
import { expect, userEvent, waitFor, within } from 'storybook/test';
import { App } from '../src/App';
import type { PlanPayload } from '../src/api/plan';
import { PLAN_GUIDE_URL, PLAN_SETUP_PROMPT } from '../src/plan/setupPrompt';
import { createRouter } from '../src/router/router';
import { fakeRouterEnvironment } from '../src/router/testing';
import { createShell } from '../src/shell/createShell';
import { createFakeClock, createFakeEnvironment } from '../src/transport/testing';
import {
  closedBesideOpenPlan,
  crowdedSourceRows,
  crowdedSources,
  githubAsksPlan,
  githubPlan,
  githubPlanWithLog,
  hostileDiagramBody,
  laneAbsencePlan,
  linearAsksPlan,
  linearPlan,
  linkedTrackerPlan,
  mixedTrackerPlan,
  openAskLanePlan,
  planBoard,
  planWaiting,
  readyPlan,
  refusedPlanSettings,
  unconfiguredPlan,
} from '../test/plan-fixtures';
import { fakeBackend } from '../test/storage_backends';
import { overflowReport } from './a11y.audit';
import { atPageWidth } from './PageFit';
import { settledRect } from './settled-layout';

/* How many plan reads this story's board has asked for, so a play can wait for the read it asserts about. */
const planReads = { count: 0, clock: createFakeClock() };

/* What the setup screen's Copy control wrote, in order, so a play can assert the exact text. */
const clipboardWrites: string[] = [];

type PlanAnswer = PlanPayload | null | 'pending' | 'server-error';

function planResponse(plan: PlanAnswer): Promise<Response> {
  if (plan === 'pending') return new Promise<Response>(() => undefined);
  if (plan === 'server-error') return Promise.resolve(new Response('Boom', { status: 500 }));
  return Promise.resolve(plan ? Response.json(plan) : new Response(null, { status: 404 }));
}

function PlanBoard({
  plan,
  holdRefresh = false,
}: {
  readonly plan: PlanAnswer;
  readonly holdRefresh?: boolean;
}) {
  const [shell] = useState(() => {
    planReads.count = 0;
    planReads.clock = createFakeClock();
    clipboardWrites.length = 0;
    const history = fakeRouterEnvironment('#n=plan');
    return createShell({
      env: createFakeEnvironment({ clock: planReads.clock }),
      router: createRouter(history.env),
      provider: () => fakeBackend(),
      events: { addEventListener: () => undefined, removeEventListener: () => undefined },
      search: '',
      doc: null,
      reducedMotion: () => true,
      clipboard: () => ({
        writeText: async (text) => {
          clipboardWrites.push(text);
        },
      }),
      fetch: async (url) => {
        if (url === '/api/plan') {
          planReads.count += 1;
          return planResponse(holdRefresh && planReads.count > 1 ? 'pending' : plan);
        }
        if (url.startsWith('/api/data')) return Response.json(planBoard);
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
  title: 'Pages/Plan route',
  component: PlanBoard,
  parameters: { layout: 'fullscreen' },
} satisfies Meta<typeof PlanBoard>;
export default meta;
type Story = StoryObj<typeof meta>;

const progressUnavailable = 'Lane progress is not measured.';

async function expectPublishedPlan(canvasElement: HTMLElement) {
  const canvas = within(canvasElement);
  await expect(await canvas.findByRole('heading', { name: 'Plan', level: 1 })).toBeVisible();
  const plan = within(canvas.getByRole('region', { name: 'Plan' }));
  await expect(
    plan.getAllByRole('heading', { level: 2 }).map((heading) => heading.textContent),
  ).toEqual(['Waiting on you', 'Goals', 'Design', 'Tracker', 'Diagrams']);
  await expect(
    plan.getByText('Should the pickup shelf stay open on Sundays?', { exact: true }),
  ).toBeVisible();
  const untimed = plan
    .getByText('Who can check the entrance signs?', { exact: true })
    .closest('li');
  if (!untimed) throw new Error('The untimed ask needs a row.');
  await expect(within(untimed).getByText('Library plan log', { exact: true })).toBeVisible();
  await expect(within(untimed).queryByRole('time')).toBeNull();
  await expect(untimed).not.toHaveTextContent(/from the log|Asked|Lane:/);
  await expect(plan.getByText(progressUnavailable, { exact: true })).toBeVisible();
  await expect(plan.queryByText(/\d+ of \d+ lanes/)).toBeNull();
  const draft = within(plan.getByRole('article', { name: 'Make after-hours returns easier' }));
  await expect(draft.getByText('Proposed, not merged', { exact: true })).toBeVisible();
  await expect(draft.getByText('No lanes serve this goal yet', { exact: true })).toBeVisible();
  await expect(draft.queryByRole('time')).toBeNull();
  for (const title of ['Agree on weekend hours', 'Put up signs at the entrance']) {
    const lane = plan.getByText(title, { exact: true }).closest('li');
    if (!lane) throw new Error('The lane needs a row.');
    await expect(lane.textContent).toBe(title);
    await expect(within(lane).queryByRole('link')).toBeNull();
  }
  const shelfLinks = plan.getAllByRole('link', {
    name: 'Open session Review the shelf layout, Waiting on you',
  });
  await expect(shelfLinks).toHaveLength(2);
  await expect(plan.queryByRole('link', { name: /missing|weekend rota/i })).toBeNull();
  const waiting = plan.getByRole('list', { name: 'Sessions waiting for a reply' });
  await expect(
    within(waiting)
      .getAllByRole('listitem')
      .map((row) => row.textContent),
  ).toEqual(planWaiting.map((parts) => parts.join('')));
  for (const [title] of planWaiting) {
    await expect(within(waiting).getByRole('link', { name: title }).getAttribute('href')).toMatch(
      /^#n=session:Library%20pickup:[a-z]+:[^&]+&from=plan$/,
    );
  }
  const decisions = within(plan.getByRole('list', { name: 'Product decisions' }));
  await expect(
    decisions.getByText('Use the entrance alcove for pickups', { exact: true }),
  ).toBeVisible();
  const labels = plan.getByText('Print labels for the pickup shelf', { exact: true }).closest('li');
  if (!labels) throw new Error('The tracker row needs a row.');
  await expect(within(labels).getByText('Done', { exact: true })).toBeVisible();
  const diagrams = within(canvas.getByRole('region', { name: 'Diagrams' }));
  await expect(
    diagrams.getByText('From the library entrance to the pickup shelf', { exact: true }),
  ).toBeVisible();
  await expect(plan.getByText('Status not recognised', { exact: true })).toBeVisible();
  await expect(plan.queryByText('No tracker items are listed.')).toBeNull();
  const sources = within(canvas.getByRole('region', { name: 'Sources' }));
  const refused = sources.getByText('Annex design notes', { exact: true }).closest('li');
  if (!refused) throw new Error('The refused source needs a row.');
  await expect(within(refused).getByText('Refused', { exact: true })).toBeVisible();
  await expect(within(refused).getByText('Marked private.', { exact: true })).toBeVisible();
  await expect(within(refused).queryByText('Read', { exact: true })).toBeNull();
}

export const PublishedPlan: Story = {
  args: { plan: readyPlan },
  play: async ({ canvasElement }) => {
    await expectPublishedPlan(canvasElement);
    const nav = await primary(within(canvasElement));
    await expect(nav.getByRole('link', { name: 'Plan', current: 'page' })).toHaveAttribute(
      'href',
      '#n=plan',
    );
  },
};

export const SparseTrackerAndLog: Story = {
  args: { plan: githubPlanWithLog },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(await canvas.findByText('Put up the welcome sign')).toBeVisible();
    const waiting = within(canvas.getByRole('region', { name: 'Waiting on you' }));
    await expect(waiting.getByText('Who can check the entrance signs?')).toBeVisible();
    for (const name of ['Design', 'Tracker', 'Diagrams']) {
      await expect(canvas.queryByRole('heading', { name, level: 2 })).toBeNull();
    }
  },
};

export const TrackerAsksPresent: Story = {
  args: { plan: githubAsksPlan('present') },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const waiting = within(await canvas.findByRole('region', { name: 'Waiting on you' }));
    const asks = within(waiting.getByRole('list', { name: 'Tracker asks' }));
    const link = asks.getByRole('link', {
      name: 'Approve the sign lettering, opens the issue on GitHub',
    });
    await expect(link).toBeVisible();
    await expect(link).toHaveAttribute('href', 'https://github.com/paper-kite/atlas/issues/21');
    await expect(asks.getByText('GitHub milestone · github.com')).toBeVisible();
    await expect(waiting.queryByText('Tracker asks are not measured.')).toBeNull();
    await expect(waiting.queryByText('No tracker asks.')).toBeNull();
    const goal = within(canvas.getByRole('article', { name: 'Open the new library' }));
    await expect(goal.getByText('0 of 1 lane is done')).toBeVisible();
    await expect(
      within(goal.getByRole('list', { name: 'Planned' })).getByText('Approve the sign lettering'),
    ).toBeVisible();
  },
};

const LANE_ABSENCES = [
  'Compass found no session for this',
  "Compass can't tell which sessions work on this",
  'Sessions not checked yet',
] as const;

async function expectLink(scope: ReturnType<typeof within>, name: string, href: string) {
  const link = scope.getByRole('link', { name });
  await expect(link).toBeVisible();
  await expect(link).toHaveAttribute('href', href);
  await expect(link).toHaveAttribute('target', '_blank');
  await expect(link).toHaveAttribute('rel', 'noreferrer');
}

export const TrackerSourceLinks: Story = {
  args: { plan: linkedTrackerPlan },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await canvas.findByText('Library plan log');
    for (const [name, href] of [
      [
        'GitHub milestone 1, opens the milestone on GitHub',
        'https://github.com/paper-kite/atlas/milestone/7',
      ],
      [
        'GitHub parent issue, opens the issue on GitHub',
        'https://github.com/paper-kite/atlas/issues/18',
      ],
      [
        'GitHub project 1, opens the project on GitHub',
        'https://github.com/orgs/paper-kite/projects/12',
      ],
      [
        'GitHub project 2, opens the project on GitHub',
        'https://github.com/users/chart-reader/projects/4',
      ],
      [
        'Linear project 1, opens the project in Linear',
        'https://linear.app/orchard-labs/project/25fb972bc19d',
      ],
      [
        'Linear project milestone, opens its project in Linear',
        'https://linear.app/orchard-labs/project/25fb972bc19d',
      ],
    ] as const) {
      await expectLink(canvas, name, href);
    }
    // A file source, a tracker source without a validated address and a hostile link stay text.
    for (const name of ['Library plan log', 'GitHub milestone 2', 'Linear project 2']) {
      await expect(canvas.getByText(name)).toBeVisible();
      await expect(canvas.queryByRole('link', { name: new RegExp(`^${name}`) })).toBeNull();
    }
    for (const link of canvas.getAllByRole('link')) {
      const href = link.getAttribute('href') ?? '';
      await expect(href.startsWith('javascript:') || href.includes('evil.example')).toBe(false);
    }
  },
};

export const TrackerLaneLinks: Story = {
  args: { plan: linkedTrackerPlan },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const goal = within(await canvas.findByRole('article', { name: 'Open the new library' }));
    await expectLink(
      goal,
      'Put up the welcome sign, opens the issue on GitHub',
      'https://github.com/paper-kite/atlas/issues/1180',
    );
    await expectLink(
      goal,
      'Map the old apple trees, opens the issue in Linear',
      'https://linear.app/orchard-labs/issue/ORC-3',
    );
    // A session its branch matched shows under the lane, with no lane folder declared.
    const running = within(goal.getByRole('list', { name: 'In progress' }));
    await expect(running.getByText('Review the shelf layout')).toBeVisible();
    await expect(running.queryByText(LANE_ABSENCES[0])).toBeNull();
    // The hostile lane link became plain text; the row is kept.
    await expect(goal.getByText('Check the lending desk')).toBeVisible();
    await expect(goal.queryByRole('link', { name: /^Check the lending desk/ })).toBeNull();
  },
};

function laneAbsenceStory(
  reason: 'none-found' | 'cannot-match' | 'not-checked',
  words: string,
): Story {
  return {
    args: { plan: laneAbsencePlan(reason) },
    play: async ({ canvasElement }) => {
      const canvas = within(canvasElement);
      const goal = within(await canvas.findByRole('article', { name: 'Open the new library' }));
      const planned = within(goal.getByRole('list', { name: 'Planned' }));
      await expect(planned.getByText('Put up the welcome sign')).toBeVisible();
      await expect(planned.getByText(words)).toBeVisible();
      for (const other of LANE_ABSENCES.filter((absence) => absence !== words)) {
        await expect(canvas.queryByText(other)).toBeNull();
      }
    },
  };
}

export const LaneNoSessionFound = laneAbsenceStory('none-found', LANE_ABSENCES[0]);
export const LaneCannotTellSessions = laneAbsenceStory('cannot-match', LANE_ABSENCES[1]);
export const LaneSessionsNotChecked = laneAbsenceStory('not-checked', LANE_ABSENCES[2]);

export const LaneKeepsKnownSessionWhenAnotherFolderCannotBeLookedUp: Story = {
  args: {
    plan: {
      ...linkedTrackerPlan,
      // The Plan reply has a branch match and a live session whose folder lookup failed.
      lanes: linkedTrackerPlan.lanes.map((lane) =>
        lane.id === 'linear-issue'
          ? { ...lane, sessions: null, sessionsReason: 'cannot-match' }
          : { ...lane, sessionsReason: 'cannot-match' },
      ),
    },
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const goal = within(await canvas.findByRole('article', { name: 'Open the new library' }));
    const running = within(goal.getByRole('list', { name: 'In progress' }));
    await expect(running.getByText('Put up the welcome sign')).toBeVisible();
    await expect(running.getByText('Review the shelf layout')).toBeVisible();
    await expect(running.getByText(LANE_ABSENCES[1])).toBeVisible();
    await expect(running.queryByText(LANE_ABSENCES[0])).toBeNull();
  },
};

export const OpenAskKeepsTheUncertaintyNoteBesideKnownSessions: Story = {
  args: {
    plan: {
      ...readyPlan,
      lanes: readyPlan.lanes.map((lane) =>
        lane.id === 'shelf' ? { ...lane, sessionsReason: 'cannot-match' } : lane,
      ),
    },
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const asks = within(await canvas.findByRole('list', { name: 'Open asks' }));
    await expect(asks.getByText(readyPlan.asks[0].text)).toBeVisible();
    await expect(
      asks.getByRole('link', { name: /^Open session Review the shelf layout/ }),
    ).toBeVisible();
    await expect(asks.getByText(LANE_ABSENCES[1])).toBeVisible();
  },
};

export const OpenAskShowsUncertaintyWithoutSessionLinks: Story = {
  args: { plan: openAskLanePlan('cannot-match', null) },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const asks = within(await canvas.findByRole('list', { name: 'Open asks' }));
    await expect(asks.getByText(readyPlan.asks[0].text)).toBeVisible();
    await expect(asks.queryByRole('link', { name: /^Open session/ })).toBeNull();
    await expect(asks.getByText(LANE_ABSENCES[1])).toBeVisible();
  },
};

export const LaneAbsenceHiddenWhenDone: Story = {
  args: { plan: closedBesideOpenPlan() },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const goal = within(await canvas.findByRole('article', { name: 'Open the new library' }));
    const done = within(goal.getByRole('list', { name: 'Done' }));
    await expect(done.getByText('Hang the old map')).toBeVisible();
    await expect(done.getByText('Review the shelf layout')).toBeVisible();
    for (const absence of LANE_ABSENCES) {
      await expect(done.queryByText(absence)).toBeNull();
    }
    const planned = within(goal.getByRole('list', { name: 'Planned' }));
    await expect(planned.getByText(LANE_ABSENCES[0])).toBeVisible();
  },
};

export const TrackerAskWithoutAddress: Story = {
  args: {
    plan: {
      ...githubAsksPlan('present'),
      trackerAsks:
        githubAsksPlan('present').trackerAsks?.map((ask) => ({ ...ask, link: null })) ?? null,
    },
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const waiting = within(await canvas.findByRole('region', { name: 'Waiting on you' }));
    const asks = within(waiting.getByRole('list', { name: 'Tracker asks' }));
    const link = asks.getByRole('link', { name: 'Approve the sign lettering' });
    await expect(link).toHaveAttribute('href', 'https://github.com');
    await expect(asks.getByText('GitHub milestone · github.com')).toBeVisible();
  },
};

export const LinearTrackerAsksPresent: Story = {
  args: { plan: linearAsksPlan },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const waiting = within(await canvas.findByRole('region', { name: 'Waiting on you' }));
    const asks = within(waiting.getByRole('list', { name: 'Tracker asks' }));
    const link = asks.getByRole('link', {
      name: 'Map the old apple trees, opens the issue in Linear',
    });
    await expect(link).toBeVisible();
    await expect(link).toHaveAttribute('href', 'https://linear.app/orchard-labs/issue/ORC-3');
    await expect(asks.getByText('Linear project milestone · linear.app')).toBeVisible();
    await expect(waiting.queryByText('Tracker asks are not measured.')).toBeNull();
    await expect(waiting.queryByText('No tracker asks.')).toBeNull();
  },
};

export const MixedProviderTrackerAsksNotMeasured: Story = {
  args: {
    plan: { ...mixedTrackerPlan, trackerAsks: null, trackerAsksFreshForMs: null },
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const waiting = within(await canvas.findByRole('region', { name: 'Waiting on you' }));
    await expect(waiting.getByText('Tracker asks are not measured.')).toBeVisible();
    await expect(waiting.queryByText('No tracker asks.')).toBeNull();
    await expect(waiting.queryByRole('list', { name: 'Tracker asks' })).toBeNull();
    await expect(waiting.getByText('Who can check the entrance signs?')).toBeVisible();
    await expect(waiting.getByRole('link', { name: 'Review the shelf layout' })).toBeVisible();
    await expect(canvas.getByRole('article', { name: 'Survey the orchard' })).toBeVisible();
    await expect(canvas.getByRole('article', { name: 'Open the new library' })).toBeVisible();
  },
};

export const NoTrackerAsks: Story = {
  args: { plan: githubAsksPlan('none') },
  play: async ({ canvasElement }) => {
    const waiting = within(
      await within(canvasElement).findByRole('region', { name: 'Waiting on you' }),
    );
    await expect(waiting.getByText('No tracker asks.')).toBeVisible();
    await expect(waiting.queryByText('Tracker asks are not measured.')).toBeNull();
    await expect(waiting.queryByRole('list', { name: 'Tracker asks' })).toBeNull();
  },
};

export const TrackerAsksNotMeasured: Story = {
  args: { plan: githubAsksPlan('not measured') },
  play: async ({ canvasElement }) => {
    const waiting = within(
      await within(canvasElement).findByRole('region', { name: 'Waiting on you' }),
    );
    await expect(waiting.getByText('Tracker asks are not measured.')).toBeVisible();
    await expect(waiting.queryByText('No tracker asks.')).toBeNull();
    await expect(waiting.queryByRole('list', { name: 'Tracker asks' })).toBeNull();
    await expect(waiting.getByText('Who can check the entrance signs?')).toBeVisible();
    await expect(waiting.getByRole('link', { name: 'Review the shelf layout' })).toBeVisible();
  },
};

export const PublishedPlanOnPhone: Story = {
  args: { plan: readyPlan },
  parameters: {
    viewport: {
      options: { planPhone: { name: '400 px', styles: { width: '400px', height: '800px' } } },
    },
  },
  globals: { viewport: { value: 'planPhone', isRotated: false } },
  play: async ({ canvasElement }) =>
    atPageWidth(400, async () => {
      await expectPublishedPlan(canvasElement);
      const goal = within(canvasElement).getByRole('article', {
        name: 'Make library pickup easier',
      });
      const { left, right } = await settledRect(goal);
      await expect(left).toBe(16);
      await expect(right).toBe(384);
    }),
};

// The layout floor: the shell keeps 8 px either side, and Plan keeps its 16 px gutter inside the page.
export const PublishedPlanAt320 = {
  args: { plan: readyPlan },
  parameters: {
    viewport: {
      options: { planFloor: { name: '320 px', styles: { width: '320px', height: '800px' } } },
    },
  },
  globals: { viewport: { value: 'planFloor', isRotated: false } },
  play: async ({ canvasElement }) =>
    atPageWidth(320, async () => {
      const canvas = within(canvasElement);
      await expect(await canvas.findByRole('heading', { name: 'Plan', level: 1 })).toBeVisible();
      const goal = canvas.getByRole('article', { name: 'Make library pickup easier' });
      const { left, right } = await settledRect(goal);
      await expect(left).toBe(16);
      await expect(right).toBe(304);
      const report = overflowReport();
      await expect(report.page).toBeLessThanOrEqual(report.client);
      await expect(report.wide).toEqual([]);
    }),
} satisfies Story;

/* Three inventory files in one repository, a draft branch that does not exist yet and eight lane
   briefs: each file is told apart without a path, the draft is one row, and the briefs that were
   read are one counted row with the refused brief listed on its own. */
export const CrowdedSources: Story = {
  args: { plan: { ...readyPlan, sources: crowdedSources } },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(await canvas.findByRole('heading', { name: 'Plan', level: 1 })).toBeVisible();
    const sources = within(canvas.getByRole('region', { name: 'Sources' }));
    const rows = sources.getAllByRole('listitem');
    await expect(rows.map((row) => row.textContent)).toEqual([...crowdedSourceRows]);
    for (const row of rows) await expect(row).toBeVisible();
    const briefs = sources.getByText('Lane briefs', { exact: true }).closest('li');
    if (!briefs) throw new Error('The lane briefs need a row.');
    await expect(within(briefs).getByText('7 read', { exact: true })).toBeVisible();
    await expect(sources.getAllByText('The branch is missing.', { exact: true })).toHaveLength(1);
  },
};

async function primary(canvas: ReturnType<typeof within>) {
  const menu = canvas.queryByRole('button', { name: 'Menu' });
  if (menu && menu.getClientRects().length > 0) await userEvent.click(menu);
  return within(canvas.getByRole('navigation', { name: 'Primary' }));
}

async function expectNoPlan(canvasElement: HTMLElement) {
  const canvas = within(canvasElement);
  // A Plan bookmark draws nothing until the plan read answers, so Sessions here is that answer.
  await expect(await canvas.findByRole('heading', { name: 'All sessions' })).toBeVisible();
  await expect(planReads.count).toBeGreaterThan(0);
  const nav = await primary(canvas);
  await expect(nav.getByRole('link', { name: 'Sessions', current: 'page' })).toBeVisible();
  await expect(nav.queryByRole('link', { name: 'Plan' })).toBeNull();
  await expect(canvas.queryByRole('heading', { name: 'Plan', level: 1 })).toBeNull();
  await expect(canvas.queryByText(/The Plan settings/)).toBeNull();
  await expect(canvas.queryByText(/^Please set up the Compass plan board/)).toBeNull();
  await expect(canvas.queryByRole('link', { name: 'Read the full guide' })).toBeNull();
}

export const NotConfigured: Story = {
  args: { plan: unconfiguredPlan },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(await canvas.findByRole('heading', { name: 'Plan', level: 1 })).toBeVisible();
    // Plan is listed in the page links and is where the reader is.
    await expect(
      (await primary(canvas)).getByRole('link', { name: 'Plan', current: 'page' }),
    ).toBeVisible();
    await expect(canvas.queryByRole('heading', { name: 'All sessions' })).toBeNull();
    await expect(canvas.getByRole('heading', { name: 'Set up the plan board' })).toBeVisible();
    const prompt = canvas.getByText(/^Please set up the Compass plan board for me\./);
    await expect(prompt).toBeVisible();
    await expect(prompt.textContent).toBe(PLAN_SETUP_PROMPT);
    const guide = canvas.getByRole('link', { name: 'Read the full guide' });
    await expect(guide).toHaveAttribute('href', PLAN_GUIDE_URL);
    await expect(guide).toHaveAttribute('target', '_blank');
    await expect(guide).toHaveAttribute('rel', 'noopener noreferrer');
    // Setup is not a report on an empty plan.
    await expect(canvas.queryByText(/\b0\b|empty|no goals/i)).toBeNull();
    await expect(clipboardWrites).toEqual([]);
    await userEvent.click(canvas.getByRole('button', { name: 'Copy' }));
    await expect(await canvas.findByRole('button', { name: 'Copied' })).toBeVisible();
    await expect(clipboardWrites).toEqual([PLAN_SETUP_PROMPT]);
  },
};

export const Disabled: Story = {
  args: { plan: null },
  play: async ({ canvasElement }) => expectNoPlan(canvasElement),
};

export const PlanReadPending: Story = {
  args: { plan: 'pending' },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await waitFor(() => expect(planReads.count).toBe(1));
    await expect(await canvas.findByRole('navigation', { name: 'Primary' })).toBeInTheDocument();
    await expect(canvas.queryByRole('heading', { name: 'All sessions' })).toBeNull();
    await expect(canvas.queryByRole('heading', { name: 'Plan', level: 1 })).toBeNull();
  },
};

export const PlanReadFailed: Story = {
  args: { plan: 'server-error' },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(
      await canvas.findByText(
        'Compass could not read the plan. It tries again on the next refresh.',
        { exact: true },
      ),
    ).toBeVisible();
    await expect(canvas.getByRole('heading', { name: 'Plan', level: 1 })).toBeVisible();
    await expect(canvas.queryByRole('heading', { name: 'All sessions' })).toBeNull();
    const nav = await primary(canvas);
    await expect(nav.getByRole('link', { name: 'Plan', current: 'page' })).toBeVisible();
  },
};

export const RefusedSettings: Story = {
  args: { plan: refusedPlanSettings },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(await canvas.findByRole('heading', { name: 'Plan', level: 1 })).toBeVisible();
    await expect(
      (await primary(canvas)).getByRole('link', { name: 'Plan', current: 'page' }),
    ).toBeVisible();
    await expect(
      canvas.getByText('The Plan settings did not have the expected format.', { exact: true }),
    ).toBeVisible();
    await expect(canvas.queryByRole('heading', { name: 'Goals' })).toBeNull();
    await expect(
      canvas.queryByText('The Plan settings could not be read.', { exact: true }),
    ).toBeNull();
    await expect(canvas.queryByText(/^Please set up the Compass plan board/)).toBeNull();
    await expect(
      canvas.getByText(
        'Compass reads compass-plan.json from your Compass home, which is ~/.compass unless you set COMPASS_HOME. Plan updates once the file is fixed.',
        { exact: true },
      ),
    ).toBeVisible();
    const guide = canvas.getByRole('link', { name: 'Read the full guide' });
    await expect(guide).toBeVisible();
    await expect(guide).toHaveAttribute(
      'href',
      'https://github.com/spacedock-dev/compass/blob/main/docs/how-to/05-plan-board.md',
    );
    await expect(guide).toHaveAttribute('target', '_blank');
    await expect(guide).toHaveAttribute('rel', 'noopener noreferrer');
  },
};

export const UnsupportedPlatform: Story = {
  args: {
    plan: { state: 'refused', reason: 'guarded plan reads are unavailable on this platform' },
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(await canvas.findByRole('heading', { name: 'Plan', level: 1 })).toBeVisible();
    await expect(
      canvas.getByText('Compass cannot read Plan settings on this platform.', { exact: true }),
    ).toBeVisible();
    await expect(canvas.queryByText(/^Please set up the Compass plan board/)).toBeNull();
    await expect(canvas.queryByText(/Compass reads compass-plan.json/)).toBeNull();
    await expect(canvas.queryByRole('link', { name: 'Read the full guide' })).toBeNull();
  },
};

// Shown text that looks like markup must stay text, as the diagram body must stay unread.
const markupCaption =
  '<img src="https://diagram-canary.example.test/caption" onerror="window.planDiagramRan=true">Route map';

export const InertDiagram: Story = {
  args: {
    plan: {
      ...readyPlan,
      diagrams: [{ ...readyPlan.diagrams[0], caption: markupCaption, body: hostileDiagramBody }],
    },
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const diagrams = await canvas.findByRole('region', { name: 'Diagrams' });
    const section = within(diagrams);
    await expect(
      section.getByText('From the library entrance to the pickup shelf', { exact: true }),
    ).toBeVisible();
    await expect(section.getByText('diagrams.example.org', { exact: true })).toBeVisible();
    await expect(section.getByText(markupCaption, { exact: true })).toBeVisible();
    await expect(section.queryByText('Run diagram', { exact: true })).toBeNull();
    await waitFor(async () => {
      await expect(diagrams.querySelector('img, script, a, iframe, object')).toBeNull();
      await expect(Reflect.get(window, 'planDiagramRan')).toBeUndefined();
      await expect(performance.getEntriesByType('resource').map(({ name }) => name)).not.toContain(
        'https://diagram-canary.example.test/plan-image',
      );
      await expect(performance.getEntriesByType('resource').map(({ name }) => name)).not.toContain(
        'https://diagram-canary.example.test/caption',
      );
    });
    // The Storybook offline guard also fails this story on any external request attempt.
  },
};

export const GitHubMilestone: Story = {
  args: { plan: { ...githubPlan('ok'), trackerAsksEnabled: true } },
  parameters: PublishedPlanAt320.parameters,
  globals: PublishedPlanAt320.globals,
  play: async ({ canvasElement }) =>
    atPageWidth(320, async () => {
      const canvas = within(canvasElement);
      const goal = within(await canvas.findByRole('article', { name: 'Open the new library' }));
      await expect(goal.getByText(/Due /)).toHaveAttribute('datetime', '2026-12-08');
      await expect(goal.getByText('1 of 1 lane is done')).toBeVisible();
      await expect(goal.getByRole('heading', { name: 'Done', level: 4 })).toBeVisible();
      await expect(
        within(goal.getByRole('list', { name: 'Done' })).getByText('Put up the welcome sign'),
      ).toBeVisible();
      await expect(goal.getByRole('link', { name: /Review the shelf layout/ })).toBeVisible();
      await expect(
        canvas.getAllByRole('heading', { level: 2 }).map((heading) => heading.textContent),
      ).toEqual(['Waiting on you', 'Goals', 'Sources', "What Compass can't see"]);
      const waiting = within(canvas.getByRole('region', { name: 'Waiting on you' }));
      await expect(waiting.getByText('Tracker asks are not measured.')).toBeVisible();
      const sources = within(canvas.getByRole('region', { name: 'Sources' }));
      await expect(sources.getByText('GitHub milestone')).toBeVisible();
      await expect(sources.getByText('Read', { exact: true })).toBeVisible();
      const report = overflowReport();
      await expect(report.page).toBeLessThanOrEqual(report.client);
      await expect(report.wide).toEqual([]);
    }),
};

export const LinearOnlyPlan: Story = {
  args: { plan: linearPlan },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const sources = within(await canvas.findByRole('region', { name: 'Sources' }));
    await expect(sources.getAllByRole('listitem').map((row) => row.textContent)).toEqual([
      'Linear projectRead',
      'Linear project milestoneRead',
    ]);
    const project = within(canvas.getByRole('article', { name: 'Survey the orchard' }));
    await expect(project.getByText('1 of 1 lane is done')).toBeVisible();
    await expect(project.getByText(/^Target /)).toHaveAttribute('datetime', '2026-11-06');
    await expect(project.getByText(/^Updated /)).toHaveAttribute(
      'datetime',
      '2026-11-05T12:00:00Z',
    );
    await expect(within(project.getByRole('listitem')).getByText(/^Due /)).toHaveAttribute(
      'datetime',
      '2026-11-03',
    );
    await expect(
      project.getAllByText(/^Completed /).map((date) => date.getAttribute('datetime')),
    ).toEqual(['2026-11-05T16:00:00Z', '2026-11-03T16:00:00Z']);
    const milestone = within(canvas.getByRole('article', { name: 'Finish the north plot' }));
    await expect(milestone.getByText(/^Target /)).toHaveAttribute('datetime', '2026-11-04');
    await expect(milestone.getByText('1 of 1 lane is done')).toBeVisible();
    await expect(milestone.getByText('Map the old apple trees')).toBeVisible();
    await expect(milestone.getByRole('link', { name: /Review the shelf layout/ })).toBeVisible();
    await expect(canvas.queryByText('Tracker asks are not measured.')).toBeNull();
    await expect(canvas.queryByText('No tracker asks.')).toBeNull();
  },
};

export const MixedGitHubAndLinearPlan: Story = {
  args: { plan: mixedTrackerPlan, holdRefresh: true },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const sources = within(await canvas.findByRole('region', { name: 'Sources' }));
    await expect(sources.getAllByRole('listitem').map((row) => row.textContent)).toEqual([
      'Linear projectRead',
      'Linear project milestoneRead',
      'GitHub milestoneRead',
    ]);
    const github = within(canvas.getByRole('article', { name: 'Open the new library' }));
    await expect(github.getByText(/^Due /)).toHaveAttribute('datetime', '2026-12-08');
    const linear = within(canvas.getByRole('article', { name: 'Finish the north plot' }));
    await expect(linear.getByText(/^Target /)).toHaveAttribute('datetime', '2026-11-04');
    const waiting = within(canvas.getByRole('region', { name: 'Waiting on you' }));
    await expect(waiting.getByRole('link', { name: /^Approve the sign lettering/ })).toBeVisible();
    await expect(waiting.getByText('GitHub milestone · github.com')).toBeVisible();

    planReads.clock.advance(20_000);
    await waitFor(() =>
      expect(canvas.queryByRole('article', { name: 'Survey the orchard' })).toBeNull(),
    );
    await expect(canvas.queryByRole('article', { name: 'Finish the north plot' })).toBeNull();
    await expect(sources.getAllByText('The last read is out of date.')).toHaveLength(2);
    await expect(sources.getByText('Read')).toBeVisible();
    await expect(github.getByText('0 of 1 lane is done')).toBeVisible();
    await expect(waiting.getByRole('link', { name: /^Approve the sign lettering/ })).toBeVisible();
  },
};

export const RefusedWorkspaceReads: Story = {
  args: {
    plan: {
      ...linearPlan,
      goals: [],
      lanes: [],
      trackerRead: null,
      sources: [
        { ...linearPlan.sources[0], state: 'refused', reason: 'unknown-workspace' },
        { ...linearPlan.sources[1], state: 'refused', reason: 'missing-team-scope' },
      ],
    },
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const sources = within(await canvas.findByRole('region', { name: 'Sources' }));
    await expect(
      sources.getByText('Sign in to the declared workspace with your tracker CLI.'),
    ).toBeVisible();
    await expect(sources.getByText('Set a default team in your tracker CLI.')).toBeVisible();
    await expect(canvas.getByText(progressUnavailable)).toBeVisible();
    await expect(canvas.queryAllByRole('article')).toHaveLength(0);
  },
};

export const EmptyGitHubMilestone: Story = {
  args: { plan: { ...githubPlan('empty'), trackerAsksEnabled: true } },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(await canvas.findByText('No lanes serve this goal yet')).toBeVisible();
    await expect(canvas.getByText('No lanes found')).toBeVisible();
    await expect(canvas.queryByText('Lane progress is not measured.')).toBeNull();
    const waiting = within(canvas.getByRole('region', { name: 'Waiting on you' }));
    await expect(waiting.getByText('Tracker asks are not measured.')).toBeVisible();
  },
};

function unmeasuredGitHub(
  state: 'refused' | 'refreshing' | 'retrying' | 'expired',
  reason: string,
): Story {
  return {
    args: { plan: githubPlan(state) },
    play: async ({ canvasElement }) => {
      const canvas = within(canvasElement);
      const sources = within(await canvas.findByRole('region', { name: 'Sources' }));
      const row = within(sources.getByRole('listitem'));
      await expect(row.getByText('GitHub milestone')).toBeVisible();
      await expect(row.getByText('Not measured.')).toBeVisible();
      await expect(row.getByText(reason)).toBeVisible();
      await expect(canvas.getByText('Lane progress is not measured.')).toBeVisible();
      await expect(canvas.queryByText('No lanes found')).toBeNull();
      await expect(canvas.queryByText('Open the new library')).toBeNull();
    },
  };
}

export const SignedOutOfGitHub = unmeasuredGitHub(
  'refused',
  'Sign in to GitHub with your GitHub CLI.',
);
export const RetryingGitHub = unmeasuredGitHub(
  'retrying',
  'Sign in to GitHub with your GitHub CLI.',
);
export const ReadingGitHub = unmeasuredGitHub('refreshing', 'Reading GitHub…');
export const ExpiredGitHubRead = unmeasuredGitHub('expired', 'The last read is out of date.');
