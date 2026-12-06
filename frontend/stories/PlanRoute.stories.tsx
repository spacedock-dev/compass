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
  githubAsksPlan,
  linearAsksPlan,
  linkedTrackerPlan,
  mixedTrackerPlan,
  openAskLanePlan,
  planBoard,
  readyPlan,
  refusedPlanSettings,
  unconfiguredPlan,
} from '../test/plan-fixtures';
import { fakeBackend } from '../test/storage_backends';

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
    await expect(asks.getByText("Compass can't tell which sessions work on this")).toBeVisible();
  },
};

export const OpenAskShowsUncertaintyWithoutSessionLinks: Story = {
  args: { plan: openAskLanePlan('cannot-match', null) },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const asks = within(await canvas.findByRole('list', { name: 'Open asks' }));
    await expect(asks.getByText(readyPlan.asks[0].text)).toBeVisible();
    await expect(asks.queryByRole('link', { name: /^Open session/ })).toBeNull();
    await expect(asks.getByText("Compass can't tell which sessions work on this")).toBeVisible();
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

export const NotConfigured: Story = {
  args: { plan: unconfiguredPlan },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(await canvas.findByRole('heading', { name: 'Work map', level: 1 })).toBeVisible();
    // Plan is listed in the page links and is where the reader is.
    await expect(
      (await primary(canvas)).getByRole('link', { name: 'Work map', current: 'page' }),
    ).toBeVisible();
    await expect(canvas.queryByRole('heading', { name: 'All sessions' })).toBeNull();
    await expect(canvas.getByRole('heading', { name: 'Set up Work map' })).toBeVisible();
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
    await expect(canvas.queryByRole('heading', { name: 'Work map', level: 1 })).toBeNull();
  },
};

export const PlanReadFailed: Story = {
  args: { plan: 'server-error' },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(
      await canvas.findByText(
        'Compass could not read Work map. It tries again on the next refresh.',
        { exact: true },
      ),
    ).toBeVisible();
    await expect(canvas.getByRole('heading', { name: 'Work map', level: 1 })).toBeVisible();
    await expect(canvas.queryByRole('heading', { name: 'All sessions' })).toBeNull();
    const nav = await primary(canvas);
    await expect(nav.getByRole('link', { name: 'Work map', current: 'page' })).toBeVisible();
  },
};

export const RefusedSettings: Story = {
  args: { plan: refusedPlanSettings },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(await canvas.findByRole('heading', { name: 'Work map', level: 1 })).toBeVisible();
    await expect(
      (await primary(canvas)).getByRole('link', { name: 'Work map', current: 'page' }),
    ).toBeVisible();
    await expect(
      canvas.getByText('The Work map settings did not have the expected format.', { exact: true }),
    ).toBeVisible();
    await expect(canvas.queryByRole('heading', { name: 'Goals' })).toBeNull();
    await expect(
      canvas.queryByText('The Work map settings could not be read.', { exact: true }),
    ).toBeNull();
    await expect(canvas.queryByText(/^Please set up the Compass plan board/)).toBeNull();
    await expect(
      canvas.getByText(
        'Compass reads compass-plan.json from your Compass home, which is ~/.compass unless you set COMPASS_HOME. Work map updates once the file is fixed.',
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
    await expect(await canvas.findByRole('heading', { name: 'Work map', level: 1 })).toBeVisible();
    await expect(
      canvas.getByText('Compass cannot read Work map settings on this platform.', { exact: true }),
    ).toBeVisible();
    await expect(canvas.queryByText(/^Please set up the Compass plan board/)).toBeNull();
    await expect(canvas.queryByText(/Compass reads compass-plan.json/)).toBeNull();
    await expect(canvas.queryByRole('link', { name: 'Read the full guide' })).toBeNull();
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
  await expect(nav.queryByRole('link', { name: 'Work map' })).toBeNull();
  await expect(canvas.queryByRole('heading', { name: 'Work map', level: 1 })).toBeNull();
  await expect(canvas.queryByText(/The Work map settings/)).toBeNull();
  await expect(canvas.queryByText(/^Please set up the Compass plan board/)).toBeNull();
  await expect(canvas.queryByRole('link', { name: 'Read the full guide' })).toBeNull();
}
