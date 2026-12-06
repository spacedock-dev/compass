import type { Meta, StoryObj } from '@storybook/react-vite';
import { type ReactNode, useEffect, useState } from 'react';
import { expect, userEvent, waitFor, within } from 'storybook/test';
import { ControlsProvider } from '../src/controls/ControlsProvider';
import { createRouter } from '../src/router/router';
import { fakeRouterEnvironment } from '../src/router/testing';
import { ShellContext } from '../src/shell/context';
import { createShell } from '../src/shell/createShell';
import { createFakeClock, createFakeEnvironment } from '../src/transport/testing';
import { WorkMapPage } from '../src/workmap/WorkMapPage';
import { fakeBackend } from '../test/storage_backends';
import {
  goalWithNoSteps,
  incompleteRead,
  longStep,
  quietWorkMap,
  sessionsUnreadable,
  sourcesNotRead,
  workMap,
} from '../test/workmap-fixtures';
import { PlanSetup } from '../src/plan/PlanSetup';
import { overflowReport } from './a11y.audit';
import { atPageWidth } from './PageFit';

/* Prototype for owner sign-off (2026-12-06): the Work map that replaces the Plan page. */
function Shell({ children }: { readonly children: ReactNode }) {
  const [shell] = useState(() =>
    createShell({
      env: createFakeEnvironment({ clock: createFakeClock() }),
      router: createRouter(fakeRouterEnvironment('#n=plan').env),
      provider: () => fakeBackend(),
      events: { addEventListener: () => undefined, removeEventListener: () => undefined },
      search: '',
      doc: null,
      reducedMotion: () => true,
      fetch: async () => new Response(null, { status: 404 }),
    }),
  );
  useEffect(
    () => () => {
      shell.runtime.dispose();
      shell.display.dispose();
    },
    [shell],
  );
  return (
    <ShellContext.Provider value={shell}>
      <ControlsProvider controls={shell.controls}>{children}</ControlsProvider>
    </ShellContext.Provider>
  );
}

const meta = {
  title: 'Prototypes/Work map',
  component: WorkMapPage,
  parameters: { layout: 'fullscreen' },
  args: { model: workMap, initialExpanded: ['foundation'] },
  decorators: [
    (Story) => (
      <Shell>
        <Story />
      </Shell>
    ),
  ],
} satisfies Meta<typeof WorkMapPage>;
export default meta;
type Story = StoryObj<typeof meta>;

const goalCard = (canvasElement: HTMLElement, title: string) =>
  within(within(canvasElement).getByRole('article', { name: title }));

export const ByGoal: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(canvas.getByRole('heading', { level: 1, name: 'Work map' })).toBeVisible();
    await expect(
      canvas.getByRole('img', {
        name: 'All work: 10 of 25 done, 6 in progress, 1 waiting on you, 1 blocked, 7 planned, 1 dropped, not counted',
      }),
    ).toBeVisible();
    const foundation = goalCard(canvasElement, 'Arcade foundation');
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
  },
};

export const OpenAGoal: Story = {
  play: async ({ canvasElement }) => {
    const hosting = goalCard(canvasElement, 'Hosting');
    await userEvent.click(hosting.getByRole('button', { name: /Hosting/, expanded: false }));
    await expect(hosting.getByRole('button', { name: /Hosting/, expanded: true })).toBeVisible();
    await expect(hosting.getByText('No work is listed for this step yet.')).toBeVisible();
    await expect(hosting.getByRole('link', { name: 'Open issue #15 on GitHub' })).toBeVisible();
  },
};

export const ChooseAStep: Story = {
  play: async ({ canvasElement }) => {
    const foundation = goalCard(canvasElement, 'Arcade foundation');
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
  args: { initialExpanded: ['crab'] },
  play: async ({ canvasElement }) => {
    const crab = goalCard(canvasElement, 'Crab Dig');
    const across = within(crab.getByRole('region', { name: 'Across all steps' }));
    await expect(
      across.getByRole('button', {
        name: 'Details for Keep every Crab Dig screen readable at 200% zoom',
      }),
    ).toBeVisible();
    await expect(across.getByRole('link', { name: 'Open the Crab Dig plan file' })).toBeVisible();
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
      hosting.getByRole('button', { name: 'Details for Give each pull request a preview address' }),
    ).toBeVisible();
    await expect(hosting.getByText('1 of 3 items match the filters')).toBeVisible();
    await expect(
      canvas.queryByRole('button', { name: 'Details for Build the shared game frame' }),
    ).toBeNull();
  },
};

export const FindByNumber: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await userEvent.type(canvas.getByRole('searchbox', { name: 'Find' }), '#34');
    await expect(canvas.getByRole('button', { name: 'Details for Add flags' })).toBeVisible();
    await expect(
      canvas.queryByRole('button', { name: 'Details for Build the shared game frame' }),
    ).toBeNull();
  },
};

export const ItemDetails: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await userEvent.click(
      canvas.getByRole('button', { name: 'Details for Build the shared game frame' }),
    );
    const panel = within(
      canvas.getByRole('complementary', { name: 'Build the shared game frame' }),
    );
    await waitFor(() =>
      expect(
        panel.getByRole('heading', { level: 2, name: 'Build the shared game frame' }),
      ).toHaveFocus(),
    );
    await expect(panel.getByText('Arcade foundation › Step 2 · App shell')).toBeVisible();
    await expect(panel.getByText('2 of 3 checked on the issue')).toBeVisible();
    await expect(
      panel.getByText('Linked because its branch 7-game-frame names this issue'),
    ).toBeVisible();
    await expect(
      within(panel.getByRole('region', { name: 'Waits on' })).getByRole('button', {
        name: /#5 Give every game its own address/,
      }),
    ).toBeVisible();
    const unblocks = within(panel.getByRole('region', { name: 'Unblocks' }));
    await expect(unblocks.getAllByRole('button')).toHaveLength(3);
    await userEvent.click(
      unblocks.getByRole('button', { name: /#8 Remember sound and motion settings/ }),
    );
    await expect(
      canvas.getByRole('complementary', { name: 'Remember sound and motion settings' }),
    ).toBeVisible();
    await expect(
      canvas.getByText('Compass found no session for this.', { exact: false }),
    ).toBeVisible();
    await userEvent.click(canvas.getByRole('button', { name: 'Close details' }));
    await expect(canvas.queryByRole('complementary')).toBeNull();
  },
};

export const DetailsPanel: Story = {
  args: { initialOpen: '#7' },
  play: async ({ canvasElement }) => {
    const panel = within(
      within(canvasElement).getByRole('complementary', { name: 'Build the shared game frame' }),
    );
    await expect(panel.getByText('2 of 3 checked on the issue')).toBeVisible();
    await expect(panel.getByText('Not checked:', { exact: false })).toBeInTheDocument();
    await expect(panel.getByRole('link', { name: 'Open issue #7 on GitHub' })).toHaveAttribute(
      'href',
      'https://github.com/example/arcade/issues/7',
    );
  },
};

export const ShowAnAskOnTheMap: Story = {
  args: { initialExpanded: [] },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const asks = within(canvas.getByRole('list', { name: 'Open asks' }));
    const rows = asks.getAllByRole('listitem');
    await expect(rows[0]).toHaveTextContent(/^Decision/);
    await userEvent.click(
      within(rows[2] as HTMLElement).getByRole('button', { name: 'Show on the map' }),
    );
    const sand = goalCard(canvasElement, 'Sandcastle Words');
    await expect(
      sand.getByRole('button', { name: /Sandcastle Words/, expanded: true }),
    ).toBeVisible();
    const panel = within(canvas.getByRole('complementary', { name: 'Create friendly word lists' }));
    await expect(
      panel.getByText('Needs your review of the 120-word list before the game uses it.'),
    ).toBeVisible();
  },
};

export const ByStatus: Story = {
  args: { initialView: 'status' },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(canvas.getByRole('button', { name: 'By status', pressed: true })).toBeVisible();
    await userEvent.click(canvas.getByRole('button', { name: 'By goal' }));
    await expect(canvas.getByRole('heading', { level: 2, name: 'Goals' })).toBeVisible();
    await userEvent.click(canvas.getByRole('button', { name: 'By status' }));
    const board = within(canvas.getByRole('region', { name: 'By status' }));
    const order = board.getAllByRole('region').map((region) => region.getAttribute('aria-label'));
    await expect(order).toEqual(['Waiting on you', 'Blocked', 'In progress', 'Planned', 'Done']);
    const waiting = within(board.getByRole('region', { name: 'Waiting on you' }));
    await expect(waiting.getByText('Sandcastle Words › Game rules')).toBeVisible();
    await expect(
      within(board.getByRole('region', { name: 'Done' })).getAllByRole('listitem'),
    ).toHaveLength(10);
  },
};

export const NothingWaiting: Story = {
  args: { model: quietWorkMap, initialExpanded: ['hosting'] },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(canvas.getByText('Nothing is waiting on you.')).toBeVisible();
    await userEvent.click(canvas.getByRole('button', { name: /Waiting on you/, expanded: true }));
    await expect(canvas.queryByText('Nothing is waiting on you.')).toBeNull();
  },
};

export const Phone: Story = {
  args: { initialExpanded: ['foundation'] },
  parameters: {
    viewport: {
      options: { workMapPhone: { name: '400 px', styles: { width: '400px', height: '800px' } } },
    },
  },
  globals: { viewport: { value: 'workMapPhone', isRotated: false } },
  play: async ({ canvasElement }) =>
    atPageWidth(400, async () => {
      const canvas = within(canvasElement);
      await expect(canvas.getByRole('heading', { level: 1, name: 'Work map' })).toBeVisible();
      const report = overflowReport();
      await expect(report.wide).toEqual([]);
      await expect(report.page).toBeLessThanOrEqual(report.client);
    }),
};

/* The states #1316 asks for, before they are built (owner sign-off). Each says what Compass can't
   see on the first layer, with a next step where there is one. */

export const NoSettingsFile: Story = {
  render: () => (
    <PlanSetup
      heading="Work map"
      intro="The Work map shows your goals, the steps toward each one, the work in each step, and the questions waiting on you. It reads plan files, GitHub through gh and Linear through linear."
      setUp="Set up the Work map"
    />
  ),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(canvas.getByRole('heading', { level: 1, name: 'Work map' })).toBeVisible();
    await expect(
      canvas.getByRole('heading', { level: 2, name: 'Set up the Work map' }),
    ).toBeVisible();
    await expect(canvas.getByRole('button', { name: 'Copy' })).toBeVisible();
    await expect(canvas.queryByText(/of \d+ done/)).toBeNull();
    // The copied prompt still says "plan board" and "Open Plan"; renaming it is #1315's.
    await expect(canvas.queryByText(/^The plan board shows/)).toBeNull();
  },
};

export const SourcesNotRead: Story = {
  args: { model: sourcesNotRead, initialExpanded: [] },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const notice = within(canvas.getByRole('region', { name: 'Not everything is on this map' }));
    await expect(notice.getAllByRole('listitem')).toHaveLength(3);
    await expect(
      notice.getByText(
        'Hosting is still being read. Its goals appear here when the read finishes.',
      ),
    ).toBeVisible();
    await expect(
      notice.getByText(/^Compass couldn't read Boardwalk, so its work is not shown or counted\./),
    ).toBeVisible();
    await expect(notice.getByText(/Sign in to linear again, then refresh\.$/)).toBeVisible();
    await expect(notice.getByText(/^Compass didn't read Plan files/)).toBeVisible();
    await expect(canvas.getByText(/Counts cover only the work Compass read\./)).toBeVisible();
    const sources = within(canvas.getByRole('region', { name: 'Sources' }));
    await expect(sources.getByText('Reading…')).toBeVisible();
    await expect(sources.getByText(/^Couldn't read · Linear said/)).toBeVisible();
    await expect(sources.getByText(/^Refused · The goals file/)).toBeVisible();
  },
};

export const IncompleteRead: Story = {
  args: { model: incompleteRead, initialExpanded: [] },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const notice = within(canvas.getByRole('region', { name: 'Not everything is on this map' }));
    await expect(
      notice.getByText(
        'Prize counter has more than 200 items. Compass read the first 200; the rest are not shown or counted.',
      ),
    ).toBeVisible();
    const prizes = goalCard(canvasElement, 'Prize counter');
    await expect(
      prizes.getByText('Counts cover the first 200 items. Compass stopped reading there.'),
    ).toBeVisible();
    await expect(
      goalCard(canvasElement, 'Arcade foundation').queryByText(/Counts cover the first/),
    ).toBeNull();
    const sources = within(canvas.getByRole('region', { name: 'Sources' }));
    await expect(sources.getByText('Read · stopped at 200 items')).toBeVisible();
  },
};

export const GoalWithNoSteps: Story = {
  args: { model: goalWithNoSteps, initialExpanded: ['boardwalk'] },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const card = goalCard(canvasElement, 'Boardwalk lights');
    await expect(
      card.getByText('This goal has no steps, so its items are listed directly.'),
    ).toBeVisible();
    await expect(card.queryByRole('heading', { name: 'Steps' })).toBeNull();
    await expect(card.queryByText('Across all steps')).toBeNull();
    await expect(
      within(card.getByRole('list', { name: 'Boardwalk lights items' })).getAllByRole('listitem'),
    ).toHaveLength(5);
    await expect(card.getByText('1 of 4 done')).toBeVisible();
    await userEvent.click(card.getByRole('button', { name: 'Details for Light the sign at dusk' }));
    const panel = within(canvas.getByRole('complementary', { name: 'Light the sign at dusk' }));
    await expect(panel.getByText('Boardwalk lights')).toBeVisible();
  },
};

export const LongStep: Story = {
  args: { model: longStep, initialExpanded: ['tickets'] },
  play: async ({ canvasElement }) => {
    const card = goalCard(canvasElement, 'Ticket machine');
    const rows = () =>
      within(card.getByRole('list', { name: 'Step 1 · Ticket rules items' })).getAllByRole(
        'listitem',
      );
    await expect(rows()).toHaveLength(25);
    await expect(
      card.getByText('Showing 25 of 40 items. Find or a filter narrows the list.'),
    ).toBeVisible();
    await expect(
      card.getByRole('button', { name: /Ticket rules/, pressed: false }),
    ).toHaveTextContent(/14 of 40 done/);
    await userEvent.click(card.getByRole('button', { name: 'Show all 40 items' }));
    await expect(rows()).toHaveLength(40);
    await expect(card.queryByText(/^Showing 25 of/)).toBeNull();
  },
};

export const SessionsUnreadable: Story = {
  args: { model: sessionsUnreadable, initialExpanded: ['foundation'] },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const notice = within(canvas.getByRole('region', { name: 'Not everything is on this map' }));
    await expect(notice.getByText(/^Compass couldn't read Codex's session files/)).toBeVisible();
    await expect(canvas.queryByText('No session found')).toBeNull();
    const card = goalCard(canvasElement, 'Arcade foundation');
    await expect(card.getAllByText("Can't tell which sessions").length).toBeGreaterThan(0);
    await expect(card.getAllByText("Maybe others Compass can't see").length).toBeGreaterThan(0);
    await userEvent.click(
      card.getByRole('button', { name: 'Details for Remember sound and motion settings' }),
    );
    const panel = within(
      canvas.getByRole('complementary', { name: 'Remember sound and motion settings' }),
    );
    await expect(
      panel.getByText(/^Compass can't tell which sessions work on this\. Compass couldn't read/),
    ).toBeVisible();
    await expect(panel.queryByText(/Compass found no session/)).toBeNull();
  },
};
