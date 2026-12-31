import type { Meta, StoryObj } from '@storybook/react-vite';
import { expect, userEvent, waitFor, within } from 'storybook/test';
import { useEffect, useState } from 'react';
import { App } from '../src/App';
import { createRouter } from '../src/router/router';
import { fakeRouterEnvironment } from '../src/router/testing';
import { createShell } from '../src/shell/createShell';
import { createFakeClock, createFakeEnvironment } from '../src/transport/testing';
import { fakeBackend } from '../test/storage_backends';

/* Kimi Code writes its own turn end into its session record. The page shows it as a finished turn and
   names that record. */

const meta = { title: 'Sessions/Kimi Code turns' } satisfies Meta;
export default meta;
type Story = StoryObj<typeof meta>;

const G = 1900000000;

function Page({ turnEnd }: { readonly turnEnd: number | null }) {
  const [shell] = useState(() => {
    const history = fakeRouterEnvironment('#n=session:synthetic:kimi:exec');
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
          ? json({
              generated: G,
              annotate: true,
              ask: false,
              asks: [],
              sessions: [
                {
                  harness: 'kimi',
                  sid: 'exec',
                  project: 'synthetic',
                  title: 'Synthetic Kimi session',
                  state: 'idle',
                  state_detail: 'awaiting your message',
                  acquisition: 'scan-only',
                  started_at: G - 3600,
                  last_activity: G - 60,
                  turn_end_at: turnEnd,
                  finished_at: null,
                  ended_at: null,
                },
              ],
            })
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
  render: () => <Page turnEnd={G - 600} />,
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

/* An interrupted turn carries no turn end, so nothing calls it finished. */
export const NoRecordedFinish: Story = {
  render: () => <Page turnEnd={null} />,
  play: async ({ canvasElement }) => {
    const root = await landed(canvasElement);
    await expect(
      root.getByText(
        'No event from this harness can reach this row, so no stop or end can be observed',
      ),
    ).toBeVisible();
    await expect(canvasElement.textContent).not.toContain('shows the last turn finished');
  },
};
