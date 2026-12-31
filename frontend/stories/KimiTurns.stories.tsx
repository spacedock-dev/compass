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

/* Kimi Code writes its own turn end into its session record. The page shows it as a finished turn and
   names that record. Compass reads none of the session's work, so no progress check is offered. */

const meta = { title: 'Sessions/Kimi Code turns' } satisfies Meta;
export default meta;
type Story = StoryObj<typeof meta>;

const G = 1900000000;

/* One Kimi Code session as the board publishes it, with its log read. */
const row = (over: Record<string, unknown> = {}) => ({
  harness: 'kimi',
  sid: 'exec',
  project: 'synthetic',
  title: 'Synthetic Kimi session',
  state: 'idle',
  state_detail: 'awaiting your message',
  acquisition: 'scan-only',
  started_at: G - 3600,
  last_activity: G - 60,
  turn_end_at: null,
  finished_at: null,
  ended_at: null,
  source_gaps: [],
  ...over,
});

const UNREAD = ['block state', 'message history', 'token accounting'];

function Page({
  sessions,
  hash = '#n=session:synthetic:kimi:exec',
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

/* Opens the technical details and the tab that says how the session ended. */
const landed = async (canvasElement: HTMLElement) => {
  const root = within(canvasElement);
  await waitFor(() =>
    expect(root.getByRole('heading', { level: 1 })).toHaveTextContent('Synthetic Kimi session'),
  );
  await userEvent.click(root.getByRole('button', { name: /technical details/i }));
  await userEvent.click(await root.findByRole('tab', { name: 'Reports' }));
  const heading = await root.findByRole('heading', { name: 'HOW IT LANDED' });
  await waitFor(() => expect(heading).toBeVisible());
  return root;
};

export const FinishedTurn: Story = {
  render: () => <Page sessions={[row({ turn_end_at: G - 600 })]} />,
  play: async ({ canvasElement }) => {
    const root = await landed(canvasElement);
    await expect(
      root.getByText(
        "Kimi Code's session record shows the last turn finished; no session end was observed",
      ),
    ).toBeVisible();
    await expect(canvasElement.textContent).not.toContain("Claude Code's transcript");
  },
};

/* An interrupted turn carries no turn end, so nothing calls it finished. Compass read the record, so
   nothing says a stop could not be observed either. */
export const NoRecordedFinish: Story = {
  render: () => <Page sessions={[row()]} />,
  play: async ({ canvasElement }) => {
    const root = await landed(canvasElement);
    await expect(
      root.getByText(
        "Kimi Code's session record shows no finished turn; no session end was observed",
      ),
    ).toBeVisible();
    await expect(canvasElement.textContent).not.toContain('shows the last turn finished');
    await expect(canvasElement.textContent).not.toContain('no stop or end can be observed');
    await expect(canvasElement.textContent).not.toContain('no turn end can be observed');
  },
};

export const UnreadLog: Story = {
  render: () => <Page sessions={[row({ source_gaps: UNREAD })]} />,
  play: async ({ canvasElement }) => {
    const root = await landed(canvasElement);
    await expect(
      root.getByText(
        'No event from this harness can reach this row, so no stop or end can be observed',
      ),
    ).toBeVisible();
  },
};

/* On the list, only the session whose log was not read says it cannot tell when a turn ends. */
export const ListRows: Story = {
  render: () => (
    <Page
      hash="#n=sessions"
      sessions={[
        row({ sid: 'a', title: 'Kimi asking', state: 'needs_input', blocked_since: G - 60 }),
        row({ sid: 'b', title: 'Kimi working', state: 'working', state_detail: 'thinking' }),
        row({ sid: 'c', title: 'Kimi interrupted' }),
        row({ sid: 'd', title: 'Kimi unread', source_gaps: UNREAD }),
      ]}
    />
  ),
  play: async ({ canvasElement }) => {
    const root = within(canvasElement);
    await waitFor(() => expect(root.getByText('Kimi unread')).toBeVisible());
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
  harness: 'kimi',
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
