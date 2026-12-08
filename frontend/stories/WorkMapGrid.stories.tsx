import type { Meta, StoryObj } from '@storybook/react-vite';
import { expect, userEvent, within } from 'storybook/test';
import { arcadeBoard, arcadePlan, largePlan, reviewItem } from '../test/workmap-fixtures';
import { GridPrototype } from '../src/workmap/gridPrototype';
import { WorkMapGrid } from './WorkMapGrid';
import { atPageWidth } from './PageFit';
import { PlanBoard } from './WorkMapStoryBoard';

const smallGoals = arcadePlan.goals.filter(({ id }) => id !== 'foundation');
const smallPlan = {
  ...arcadePlan,
  goals: smallGoals,
  lanes: arcadePlan.lanes.filter(({ id }) => smallGoals.some(({ lanes }) => lanes.includes(id))),
};
const quietBoard = { ...arcadeBoard, asks: [] };

const meta = {
  title: 'Prototypes/Work map grid',
  component: PlanBoard,
  decorators: [
    (Story) => (
      <GridPrototype.Provider value={(props) => <WorkMapGrid {...props} />}>
        <Story />
      </GridPrototype.Provider>
    ),
  ],
  parameters: { layout: 'fullscreen' },
  args: { plan: smallPlan, board: quietBoard },
} satisfies Meta<typeof PlanBoard>;
export default meta;
type Story = StoryObj<typeof meta>;

async function openGrid(canvasElement: HTMLElement) {
  const canvas = within(canvasElement);
  const views = within(await canvas.findByRole('group', { name: 'View' }));
  await userEvent.click(views.getByRole('button', { name: 'Grid' }));
  await expect(views.getByRole('button', { name: 'Grid', pressed: true })).toBeVisible();
  return { canvas, grid: within(canvas.getByRole('region', { name: 'Grid' })), views };
}

export const TheReaderSeesWorkGroupedByGoalAndStep: Story = {
  name: 'Small plan',
  play: async ({ canvasElement }) => {
    const { grid } = await openGrid(canvasElement);
    const crab = within(grid.getByRole('article', { name: 'Crab Dig' }));
    const sand = within(grid.getByRole('article', { name: 'Sandcastle Words' }));
    const hosting = within(grid.getByRole('article', { name: 'Hosting' }));
    const gameRules = within(crab.getByRole('region', { name: 'Step 1 · Game rules' }));
    const done = gameRules.getByRole('button', {
      name: 'Make boards where the first dig is always safe, Done',
    });
    const running = gameRules.getByRole('button', { name: 'Add flags, In progress' });
    await expect(gameRules.getAllByRole('button')).toHaveLength(3);
    await expect(
      crab
        .getAllByRole('region')
        .map((section) => within(section).getByRole('heading').textContent),
    ).toEqual(['Step 1 · Game rules', 'Step 2 · Playable', 'Across all steps']);
    await expect(
      within(crab.getByRole('region', { name: 'Across all steps' })).getByRole('button', {
        name: 'Keep every Crab Dig screen readable at 200% zoom, In progress',
      }),
    ).toBeVisible();
    await expect(
      sand.getByRole('button', { name: 'Create friendly word lists, Waiting on you' }),
    ).toBeVisible();
    await expect(
      hosting.getByRole('button', { name: 'Give each pull request a preview address, Blocked' }),
    ).toBeVisible();
    await expect(
      within(hosting.getByRole('region', { name: 'Step 2 · Keep it cheap' })).getByText(
        'No work is listed for this step yet.',
      ),
    ).toBeVisible();
    await expect(grid.getAllByRole('button')).toHaveLength(15);
    await expect(getComputedStyle(done).backgroundColor).not.toBe(
      getComputedStyle(running).backgroundColor,
    );
    await userEvent.hover(running);
    await expect(
      await within(canvasElement.ownerDocument.body).findByRole('tooltip'),
    ).toHaveTextContent('Add flags, In progress');
  },
};

export const TheReaderCanScanALargePlanOnAPhone: Story = {
  name: 'Large plan',
  args: { plan: largePlan(1317), board: { ...quietBoard, sessions: [] } },
  parameters: {
    viewport: {
      options: { gridPhone: { name: '400 px', styles: { width: '400px', height: '800px' } } },
    },
  },
  globals: { viewport: { value: 'gridPhone', isRotated: false } },
  play: async ({ canvasElement }) =>
    atPageWidth(400, async () => {
      const { grid } = await openGrid(canvasElement);
      await expect(grid.getAllByRole('article')).toHaveLength(4);
      await expect(grid.getAllByRole('button')).toHaveLength(800);
      await expect(grid.getAllByRole('button', { name: /^Calibrate Interferometer/ })).toHaveLength(
        4,
      );
      const fourth = within(grid.getByRole('article', { name: 'Observatory 4' }));
      const step = fourth.getByRole('region', { name: 'Step 1 · Chart sector 1' });
      const squares = within(step).getAllByRole('button');
      const bounds = step.getBoundingClientRect();
      const first = squares[0]?.getBoundingClientRect();
      const last = squares.at(-1)?.getBoundingClientRect();
      await expect(squares).toHaveLength(19);
      await expect(first?.width).toBeGreaterThanOrEqual(44);
      await expect(first?.width).toBe(first?.height);
      if (window.innerWidth <= 400) {
        await expect(last?.top).toBeGreaterThan(first?.top ?? 0);
      }
      for (const square of squares) {
        await expect(square.getBoundingClientRect().right).toBeLessThanOrEqual(bounds.right + 0.5);
      }
      await atPageWidth(1360, async () => {
        if (window.innerWidth < 1360) return;
        const label = within(step).getByRole('heading').getBoundingClientRect();
        await expect(squares[0]?.getBoundingClientRect().left).toBeGreaterThanOrEqual(label.right);
      });
    }),
};

export const TheReaderCanSeeWhichItemsWereNotMeasured: Story = {
  name: 'Unmeasured items',
  args: {
    plan: {
      ...smallPlan,
      goals: [
        {
          ...smallGoals[0],
          title: 'Crab Dig',
          lanes: ['a', 'b', 'c'],
          steps: [],
          stepsReason: 'no-steps',
        },
      ],
      lanes: [
        reviewItem('a', 'Draw the board', 'done'),
        reviewItem('b', 'Check the tide table', null),
        reviewItem('c', 'Try the new tiles', 'Status not recognised'),
      ],
    },
  },
  play: async ({ canvasElement }) => {
    const { canvas, grid } = await openGrid(canvasElement);
    await expect(canvas.getByText('2 without a measured state.')).toBeVisible();
    await expect(grid.getByRole('button', { name: 'Draw the board, Done' })).toBeVisible();
    await expect(
      grid.getByRole('button', { name: 'Check the tide table, Not measured' }),
    ).toBeVisible();
    const unrecognised = grid.getByRole('button', {
      name: 'Try the new tiles, Status not recognised',
    });
    await userEvent.hover(unrecognised);
    await expect(
      await within(canvasElement.ownerDocument.body).findByRole('tooltip'),
    ).toHaveTextContent('Try the new tiles, Status not recognised');
  },
};

export const TheReaderCanNarrowTheSquaresWithFindAndFilters: Story = {
  name: 'Find narrowing',
  play: async ({ canvasElement }) => {
    const { canvas, grid, views } = await openGrid(canvasElement);
    const find = canvas.getByRole('searchbox', { name: 'Find' });
    await userEvent.type(find, 'sand');
    await expect(grid.getAllByRole('button')).toHaveLength(2);
    await expect(grid.getByRole('button', { name: 'Build the sandy grid, Planned' })).toBeVisible();
    await userEvent.click(canvas.getByRole('button', { name: 'Has a session' }));
    await expect(grid.getAllByRole('button')).toHaveLength(1);
    await expect(
      grid.getByRole('button', { name: 'Draw the sandcastle in seven stages, In progress' }),
    ).toBeVisible();
    await userEvent.click(canvas.getByRole('button', { name: /^Planned / }));
    await expect(grid.getByText('No items match these filters.')).toBeVisible();
    await expect(grid.queryByRole('button')).toBeNull();
    await userEvent.click(canvas.getByRole('button', { name: 'Clear' }));
    await userEvent.type(find, '#34');
    await expect(grid.getAllByRole('button')).toHaveLength(1);
    await expect(grid.getByRole('button', { name: 'Add flags, In progress' })).toBeVisible();
    await userEvent.click(views.getByRole('button', { name: 'By goal' }));
    await expect(canvas.getByRole('button', { name: 'Details for Add flags' })).toBeVisible();
    await expect(find).toHaveValue('#34');
    await userEvent.click(views.getByRole('button', { name: 'Grid' }));
    const reopened = within(canvas.getByRole('region', { name: 'Grid' }));
    await expect(reopened.getByRole('button', { name: 'Add flags, In progress' })).toBeVisible();
  },
};

export const TheReaderSeesWhenNoGoalsAreListed: Story = {
  name: 'Empty plan',
  args: {
    plan: { ...smallPlan, goals: [], lanes: [], asks: [] },
    board: { ...quietBoard, sessions: [] },
  },
  play: async ({ canvasElement }) => {
    const { canvas, grid } = await openGrid(canvasElement);
    await expect(canvas.getByText('No work is listed yet')).toBeVisible();
    await expect(grid.getByText('No goals are listed.')).toBeVisible();
    await expect(grid.queryByRole('button')).toBeNull();
  },
};

export const TheReaderCanOpenDetailsFromASquare: Story = {
  name: 'Item details',
  play: async ({ canvasElement }) => {
    const { canvas, grid } = await openGrid(canvasElement);
    const name = 'Add flags';
    const square = grid.getByRole('button', { name: 'Add flags, In progress' });
    await userEvent.click(square);
    const details = canvas.getByRole('complementary', { name });
    await expect(within(details).getByText('Crab Dig › Step 1 · Game rules')).toBeVisible();
    await expect(within(details).getByRole('heading', { name })).toHaveFocus();
    await userEvent.click(within(details).getByRole('button', { name: 'Close details' }));
    await expect(canvas.queryByRole('complementary', { name })).toBeNull();
    await expect(square).toHaveFocus();
    await userEvent.keyboard('{Enter}');
    await expect(canvas.getByRole('complementary', { name })).toBeVisible();
  },
};
