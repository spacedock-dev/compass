import type { Meta, StoryObj } from '@storybook/react-vite';
import { expect, userEvent, waitFor, within } from 'storybook/test';
import { useEffect, useState } from 'react';
import { App } from '../src/App';
import { createRouter } from '../src/router/router';
import { fakeRouterEnvironment } from '../src/router/testing';
import { createShell } from '../src/shell/createShell';
import { createFakeClock, createFakeEnvironment } from '../src/transport/testing';
import { fakeBackend } from '../test/storage_backends';
import { DriftScenario, type Scenario } from './drift.scenario';

/* Qwen Code's file records no turn end and no question. Both arrive from hooks the reader adds by hand,
   so the page says what it cannot see until one has. */

const meta = { title: 'Sessions/Qwen Code turns' } satisfies Meta;
export default meta;
type Story = StoryObj<typeof meta>;

const G = 1900000000;
const UNREAD = ['block state'];

/* One Qwen Code session as the board publishes it before any of its hooks has arrived. */
const row = (over: Record<string, unknown> = {}) => ({
  harness: 'qwen',
  sid: 'exec',
  project: 'synthetic',
  title: 'Synthetic Qwen session',
  state: 'idle',
  state_detail: 'awaiting your message',
  acquisition: 'scan-only',
  started_at: G - 3600,
  last_activity: G - 60,
  turn_end_at: null,
  finished_at: null,
  ended_at: null,
  source_gaps: UNREAD,
  ...over,
});

function Page({
  sessions,
  hash = '#n=session:synthetic:qwen:exec',
}: {
  readonly sessions: readonly Record<string, unknown>[];
  readonly hash?: string;
}) {
  const [shell] = useState(() => {
    const history = fakeRouterEnvironment(hash);
    const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200 });
    return createShell({
      env: createFakeEnvironment({ clock: createFakeClock() }),
      router: createRouter(history.env),
      provider: () => fakeBackend(),
      events: { addEventListener: () => undefined, removeEventListener: () => undefined },
      search: '',
      doc: null,
      reducedMotion: () => true,
      fetch: async (url) =>
        url.startsWith('/api/data')
          ? json({ generated: G, annotate: true, ask: false, asks: [], sessions })
          : json({}),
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

/* The same session once a hook has reported it. */
const hooked = (over: Record<string, unknown> = {}) =>
  row({ acquisition: 'event', source_gaps: [], ...over });

/* Opens the technical details and the tab that says how the session ended. */
const landed = async (canvasElement: HTMLElement) => {
  const root = within(canvasElement);
  await waitFor(() =>
    expect(root.getByRole('heading', { level: 1 })).toHaveTextContent('Synthetic Qwen session'),
  );
  await userEvent.click(root.getByRole('button', { name: /technical details/i }));
  await userEvent.click(await root.findByRole('tab', { name: 'Reports' }));
  const heading = await root.findByRole('heading', { name: 'HOW IT LANDED' });
  await waitFor(() => expect(heading).toBeVisible());
  return root;
};

export const WithoutHooks: Story = {
  render: () => <Page sessions={[row()]} />,
  play: async ({ canvasElement }) => {
    const root = await landed(canvasElement);
    await expect(
      root.getByText(
        'No Qwen Code hook has reached Compass for this session, so no stop or end can be observed',
      ),
    ).toBeVisible();
  },
};

export const FinishedTurn: Story = {
  render: () => <Page sessions={[hooked({ finished_at: G - 600 })]} />,
  play: async ({ canvasElement }) => {
    const root = await landed(canvasElement);
    await expect(root.getByText('A turn stop was observed; no session end was')).toBeVisible();
    await expect(canvasElement.textContent).not.toContain('can be observed');
  },
};

/* A refused question ends the turn with no finish. The hooks are there, so nothing says a finish could
   not have been seen. */
export const NoFinishSeen: Story = {
  render: () => <Page sessions={[hooked({ acquisition: null })]} />,
  play: async ({ canvasElement }) => {
    const root = await landed(canvasElement);
    await expect(
      root.getByText('Idle with completion unknown: no stop and no end was observed'),
    ).toBeVisible();
    await expect(canvasElement.textContent).not.toContain('can be observed');
  },
};

export const EndedSession: Story = {
  render: () => (
    <Page sessions={[hooked({ acquisition: null, ended_at: G - 60, finished_at: G - 90 })]} />
  ),
  play: async ({ canvasElement }) => {
    const root = await landed(canvasElement);
    await expect(root.getByText('A session end was observed')).toBeVisible();
  },
};

/* On the list, only the session no hook has reported says it cannot tell when a turn ends. */
export const ListRows: Story = {
  render: () => (
    <Page
      hash="#n=sessions"
      sessions={[
        hooked({
          sid: 'a',
          title: 'Qwen asking',
          state: 'needs_input',
          state_detail: 'Waiting for input · 1m',
          blocked_since: G - 60,
        }),
        hooked({ sid: 'b', title: 'Qwen working', state: 'working', state_detail: 'thinking' }),
        hooked({ sid: 'c', title: 'Qwen interrupted', acquisition: null }),
        row({ sid: 'd', title: 'Qwen without hooks' }),
      ]}
    />
  ),
  play: async ({ canvasElement }) => {
    const root = within(canvasElement);
    await waitFor(() => expect(root.getByText('Qwen without hooks')).toBeVisible());
    await expect(root.getAllByText('Waiting for input · 1m')[0] as HTMLElement).toBeVisible();
    await expect(root.getByText('Idle, no finished turn seen')).toBeVisible();
    await expect(
      root.getAllByText('Read by scanning: no turn end can be observed here'),
    ).toHaveLength(1);
  },
};

/* The board withholds the check in every state, a running one included, and says why beside it. */
const WHY =
  "Compass reads only this session's prompts and titles, not its work, so there is nothing to read your words against. No reading was made and nothing was spent.";
const OFF: Scenario = {
  harness: 'qwen',
  session: {
    state: 'working',
    reading_eligibility: { ok: false, reason: 'no-record-reader', until: null, sentence: WHY },
  },
};

export const CheckProgressOff: Story = {
  render: () => <DriftScenario scenario={OFF} />,
  play: async ({ canvasElement }) => {
    const root = within(canvasElement);
    const press = (
      await root.findAllByRole('button', { name: 'Check progress' })
    )[0] as HTMLElement;
    await expect(press).toHaveAttribute('aria-disabled', 'true');
    await expect(
      await root.findByText(
        'Compass reads only prompts and titles here, so Check progress stays off.',
      ),
    ).toBeVisible();
    await expect(canvasElement.textContent).not.toContain('Reads the work so far');
    await userEvent.click(press);
    await waitFor(() => expect(root.getByText(WHY)).toBeVisible());
  },
};
