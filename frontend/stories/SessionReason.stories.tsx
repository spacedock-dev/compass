import type { Meta, StoryObj } from '@storybook/react-vite';
import { useEffect, useState } from 'react';
import { expect, userEvent, waitFor, within } from 'storybook/test';
import { App } from '../src/App';
import type { Row } from '../src/observed';
import { createRouter } from '../src/router/router';
import { fakeRouterEnvironment } from '../src/router/testing';
import { createShell } from '../src/shell/createShell';
import { createFakeClock, createFakeEnvironment } from '../src/transport/testing';
import { fakeBackend } from '../test/storage_backends';
import { healthyRoute } from './drift.scenario';
import { inTurn } from './inTurn';

/* Why "Needs you" listed a session, on the session's own page. The page is the real one: which sessions
   carry the card, and its words, come from the selector the list uses. */

const meta = { title: 'Sessions/Why Needs you listed this session' } satisfies Meta;
export default meta;
type Story = StoryObj<typeof meta>;

const G = 1900000000;
const SESSION = { harness: 'claude', sid: 's1' } as const;

const entry = (n: number, extra: Row) => ({
  fact_id: `e${String(n)}`,
  at: G - 1800 + n * 60,
  type: 'agent_message',
  by: 'agent',
  source_session: SESSION,
  summary: 'Looking at how the queue retries a failed job.',
  evidence: { source: 'transcript', confidence: 'exact' },
  ordinal: n,
  ...extra,
});
const ENTRIES = [
  entry(3, { summary: 'The missing fixture was the cause. The tests run now.' }),
  entry(2, {
    type: 'tool_report',
    subject: 'check',
    result: 'failed',
    result_source: 'flag',
    summary: 'pytest tests/queue',
  }),
  entry(1, {}),
];

function Page({
  session,
  payload = {},
  others = [],
  hash = '#n=session:demo:claude:s1',
  facts = ENTRIES,
}: {
  readonly session: Row;
  readonly payload?: Row;
  readonly others?: readonly Row[];
  readonly hash?: string;
  /** What the board's context holds of the session's record, which Activity log draws. */
  readonly facts?: readonly Row[];
}) {
  const [shell] = useState(() => {
    const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200 });
    const board = {
      generated: G,
      annotate: true,
      annotate_cap: 240,
      annotate_goal_cap: 1000,
      dismiss: true,
      reading_check: 'passed',
      reading: {
        consent: true,
        off: false,
        reason: '',
        providers: { claude: true },
        words: { claude: true },
        tool_output: { claude: ['api'] },
        used: 1,
        limit: 100,
      },
      reading_routes: { claude: healthyRoute('claude') },
      harnesses: [
        {
          key: 'claude',
          label: 'Claude Code',
          reports_rate: true,
          reports_needs_input: true,
          discovered: true,
        },
      ],
      ...payload,
      sessions: [
        {
          ...SESSION,
          project: 'demo',
          project_key: '/demo',
          title: 'Retry failed queue jobs',
          worktree: 'queue-retry',
          started_at: G - 5400,
          last_activity: G - 1500,
          reading_eligibility: { ok: true, reason: null, until: null, sentence: null },
          annotation_goal: 'A failed job is retried three times, then reported',
          annotation_revision: 1,
          annotation_revision_count: 1,
          annotation_at: G - 5000,
          annotation_goal_saved_at: G - 5000,
          annotation_window_start: G - 5400,
          ...session,
        },
        ...others,
      ],
    };
    return createShell({
      env: createFakeEnvironment({ clock: createFakeClock() }),
      router: createRouter(fakeRouterEnvironment(hash).env),
      provider: () => fakeBackend(),
      events: { addEventListener: () => undefined, removeEventListener: () => undefined },
      search: '',
      doc: null,
      reducedMotion: () => true,
      fetch: async (url) => {
        if (url.startsWith('/api/data')) return json(board);
        if (url.startsWith('/api/project-context'))
          return json({ semantic: { facts }, sources: { work: { tool_reports: [] } } });
        if (url.startsWith('/api/session-record'))
          return json({
            state: 'ok',
            session: SESSION,
            entries: facts,
            next: null,
            reached_start: true,
          });
        if (url.startsWith('/api/annotations'))
          return json({ annotations: [], intent_revision: 'r1' });
        return json({});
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

const ENDED = { state: 'idle', finished_at: G - 1560, ended_at: G - 1500 };
const UNCOMMITTED = {
  ...ENDED,
  dirty: true,
  changed: 3,
  checkout_names: ['src/queue/retry.ts', 'src/queue/worker.ts'],
};
const WORKING = {
  state: 'working',
  headless: false,
  state_detail: 'running Bash',
  tasks: [{ subject: 'Add the retry limit', status: 'in_progress' }],
};
const STOPPED = { state: 'idle', finished_at: G - 2700 };
const FAILURES = { loop: { errors: 5, tool: 'Bash' } };

const FILES = '3 changes: src/queue/retry.ts, src/queue/worker.ts and 1 more';
const COMMIT = 'Open the session’s folder and commit the changes you want to keep.';
const UNCOMMITTED_LINE = ['Ended with uncommitted work', FILES, COMMIT] as const;
const CHECK_LOG = 'Check the failures in the Activity log. It may not list every one.';
const FIVE = '5 tool calls failed in a row, most recently Bash.';
/* A message and a check that passed: nothing in the record shows a failure. */
const NO_FAILURE = [
  entry(3, { summary: 'Looking again.' }),
  entry(2, {
    type: 'tool_report',
    subject: 'check',
    result: 'passed',
    result_source: 'flag',
    summary: 'pytest tests/queue',
  }),
];

async function page(canvasElement: HTMLElement) {
  const canvas = within(canvasElement);
  await canvas.findByRole('heading', { level: 1, name: 'Retry failed queue jobs' });
  await canvas.findByRole('region', { name: 'Goal' });
  return canvas;
}

async function card(canvasElement: HTMLElement) {
  const canvas = await page(canvasElement);
  return canvas.getByRole('region', { name: 'Worth a look' });
}

/* The card's lines in order, so a story states every word it shows. */
async function says(canvasElement: HTMLElement, lines: readonly string[]) {
  const region = await card(canvasElement);
  await expect(region).toBeVisible();
  await expect(
    [...region.querySelectorAll('h2, p, button')].map((node) => node.textContent),
  ).toEqual(['Worth a look', ...lines]);
}

async function saysNothing(canvasElement: HTMLElement) {
  const canvas = await page(canvasElement);
  await expect(canvas.queryByRole('region', { name: 'Worth a look' })).toBeNull();
}

export const UncommittedWork: Story = {
  render: () => <Page session={UNCOMMITTED} />,
  play: async ({ canvasElement }) => {
    await says(canvasElement, UNCOMMITTED_LINE);
    const region = within(await card(canvasElement));
    await expect(region.getByText(FILES).hasAttribute('data-authored')).toBe(true);
  },
};

export const AnUnreadableFolder: Story = {
  render: () => (
    <Page
      session={{
        ...ENDED,
        dirty: true,
        git_reading: { state: 'unreadable', read_at: G - 600 },
      }}
    />
  ),
  play: ({ canvasElement }) =>
    says(canvasElement, [
      'Ended with uncommitted work',
      'The checkout could not be read; last read 10 minutes ago',
      'Check that the session’s folder is still there and can be opened.',
    ]),
};

const RepeatedFailuresThatRecovered: Story = {
  render: () => (
    <Page session={{ ...WORKING, loop: { errors: 5, tool: 'Bash', recovered: true } }} />
  ),
  play: async ({ canvasElement }) => {
    await says(canvasElement, [
      'Repeated tool failures',
      `${FIVE} Later calls worked.`,
      CHECK_LOG,
      'Open Activity log',
    ]);
    const region = within(await card(canvasElement));
    await expect(region.getByText(/tool calls failed/).hasAttribute('data-authored')).toBe(false);
  },
};

const FailuresFromDifferentTools: Story = {
  render: () => (
    <Page
      session={{ ...WORKING, loop: { errors: 5, failures: 8, tool: 'Read', recovered: true } }}
    />
  ),
  play: ({ canvasElement }) =>
    says(canvasElement, [
      'Repeated tool failures',
      '8 tool calls failed, most recently Read. The longest run was 5 in a row. Later calls worked.',
      CHECK_LOG,
      'Open Activity log',
    ]),
};

/* The long turn beside it needs only an entry, so its button says the record has arrived. */
const FailuresTheLogDoesNotHold: Story = {
  render: () => (
    <Page
      session={{ ...WORKING, ...FAILURES, turn: { long: true, elapsed_h: '47m' } }}
      facts={NO_FAILURE}
    />
  ),
  play: async ({ canvasElement }) => {
    const region = within(await card(canvasElement));
    await region.findByRole('button', { name: 'Open Activity log' });
    await says(canvasElement, [
      'Repeated tool failures',
      FIVE,
      'Look at the last failure in the session’s terminal.',
      'Long-running turn',
      '47 minutes into turn',
      'Check the latest activity to see whether it is still moving.',
      'Open Activity log',
    ]);
  },
};

const NoRecordToOpen: Story = {
  render: () => <Page session={{ ...STOPPED, ...FAILURES }} facts={[]} />,
  play: ({ canvasElement }) =>
    says(canvasElement, [
      'Repeated tool failures',
      FIVE,
      'Look at the last failure in the session’s transcript.',
    ]),
};

export const ALongTurnWithNoRecord: Story = {
  render: () => (
    <Page session={{ ...WORKING, turn: { long: true, elapsed_h: '47m' } }} facts={[]} />
  ),
  play: ({ canvasElement }) =>
    says(canvasElement, [
      'Long-running turn',
      '47 minutes into turn',
      'Look in the session’s terminal to see whether it is still moving.',
    ]),
};

const LONG_RECORD = [...ENTRIES, ...Array.from({ length: 30 }, (_, index) => entry(index + 4, {}))];

export const TheFailureStepOpensActivityLog: Story = {
  parameters: {
    viewport: {
      options: { laptop: { name: 'Laptop', styles: { width: '1280px', height: '700px' } } },
    },
  },
  globals: { viewport: { value: 'laptop', isRotated: false } },
  render: () => <Page session={{ ...WORKING, ...FAILURES }} facts={LONG_RECORD} />,
  play: async ({ canvasElement }) => {
    const region = within(await card(canvasElement));
    const open = await region.findByRole('button', { name: 'Open Activity log' });
    open.focus();
    await userEvent.keyboard('{Enter}');
    const canvas = within(canvasElement);
    const tab = await canvas.findByRole('tab', { name: 'Activity log', selected: true });
    await waitFor(() => expect(tab).toHaveFocus());
    const log = canvasElement.querySelector('[data-next-session-full-activity]') as HTMLElement;
    await waitFor(() => {
      expect(Math.abs(log.getBoundingClientRect().top)).toBeLessThan(window.innerHeight / 4);
    });
    await expect(canvas.getByText('pytest tests/queue')).toBeVisible();
  },
};

export const QuietBackgroundWork: Story = {
  render: () => (
    <Page
      session={{
        ...STOPPED,
        delegated_launches: 1,
        delegated_unpaired: 1,
        delegated_visibility: 'linked',
        delegated_latest_launch_at: G - 2820,
        delegated_quiet_since: G - 2820,
      }}
    />
  ),
  play: ({ canvasElement }) =>
    says(canvasElement, [
      'Background work with no recent activity',
      '1 background task this session started has no recorded end. Nothing recorded for 47 minutes. A server left running can also show here.',
      'Check whether anything this session started is still running on this computer.',
    ]),
};

export const LongRunningTurn: Story = {
  render: () => <Page session={{ ...WORKING, turn: { long: true, elapsed_h: '47m' } }} />,
  play: ({ canvasElement }) =>
    says(canvasElement, [
      'Long-running turn',
      '47 minutes into turn',
      'Check the latest activity to see whether it is still moving.',
      'Open Activity log',
    ]),
};

export const RecordsThatDisagree: Story = {
  render: () => <Page session={{ ...STOPPED, active: true }} />,
  play: ({ canvasElement }) =>
    says(canvasElement, [
      'A stop was recorded while the session still reported activity',
      'Compass cannot tell from this whether the session has ended.',
      'Check the latest activity to see whether it has really ended.',
      'Open Activity log',
    ]),
};

const PLACE = { project_identity_source: 'working directory path' };

export const SharedProjectLabel: Story = {
  render: () => (
    <Page
      session={{ ...STOPPED, ...PLACE, project_key: 'path:one' }}
      others={[
        {
          harness: 'claude',
          sid: 's2',
          project: 'demo',
          project_key: 'path:two',
          title: 'Another queue job',
          ...PLACE,
          ...STOPPED,
        },
      ]}
    />
  ),
  play: async ({ canvasElement }) => {
    const region = within(await card(canvasElement));
    await expect(region.getByText('Shared project label')).toBeVisible();
    await expect(
      region.getByText(
        'Check the worktree and start time under the title to be sure this is the session you meant.',
      ),
    ).toBeVisible();
  },
};

export const TwoReasons: Story = {
  render: () => <Page session={{ ...UNCOMMITTED, ...FAILURES }} />,
  play: async ({ canvasElement }) => {
    await says(canvasElement, [
      ...UNCOMMITTED_LINE,
      'Repeated tool failures',
      FIVE,
      CHECK_LOG,
      'Open Activity log',
    ]);
    const region = within(await card(canvasElement));
    const ink = (words: string) => getComputedStyle(region.getByText(words)).color;
    const orange = ink('Worth a look');
    await expect(ink('Ended with uncommitted work')).toBe(orange);
    await expect(ink('Repeated tool failures')).not.toBe(orange);
  },
};

export const StoppedWithUncommittedWork: Story = {
  render: () => (
    <Page
      session={{
        ...STOPPED,
        ...FAILURES,
        dirty: true,
        changed: 3,
        checkout_names: ['src/queue/retry.ts', 'src/queue/worker.ts'],
      }}
    />
  ),
  play: ({ canvasElement }) =>
    says(canvasElement, [
      'Repeated tool failures',
      FIVE,
      CHECK_LOG,
      'Open Activity log',
      'Uncommitted work',
      FILES,
      COMMIT,
    ]),
};

export const TheRowAndThePageSayTheSame: Story = {
  render: () => <Page session={{ ...WORKING, ...FAILURES }} hash="#n=attention" />,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const row = within(
      await waitFor(() => {
        const node = canvasElement.querySelector<HTMLElement>(
          '[data-next-attention-section="risk"] article',
        );
        if (!node) throw new Error('no row yet');
        return node;
      }),
    );
    await expect(row.getByText('Worth a look: Repeated tool failures')).toBeVisible();
    const [line] = row.getAllByText(FIVE);
    await expect(line).toBeVisible();
    await userEvent.click(row.getByRole('link', { name: 'Open session' }));
    await says(canvasElement, ['Repeated tool failures', FIVE, CHECK_LOG, 'Open Activity log']);
    await expect(canvas.queryByText(/tool failures in a row/)).toBeNull();
  },
};

const QUESTION = 'Should a job that times out count as a failure?';

/* The page already leads with the question and its answers. */
const AWaitingQuestionAddsNoCard: Story = {
  render: () => (
    <Page
      session={{ ...WORKING, ...FAILURES }}
      payload={{
        ask: true,
        asks: [
          {
            id: 'q1',
            session_id: 's1',
            harness: 'claude',
            project: 'demo',
            question: QUESTION,
            options: ['Yes, retry it', 'No, report it'],
            age_sec: 360,
          },
        ],
      }}
    />
  ),
  play: async ({ canvasElement }) => {
    const canvas = await page(canvasElement);
    await expect(await canvas.findByRole('button', { name: /Yes, retry it/ })).toBeVisible();
    await saysNothing(canvasElement);
  },
};

const ReadyToWrapUpAddsNoCard: Story = {
  render: () => <Page session={{ ...ENDED, dirty: false }} />,
  play: ({ canvasElement }) => saysNothing(canvasElement),
};

const NotListedShowsNoCard: Story = {
  render: () => <Page session={WORKING} />,
  play: ({ canvasElement }) => saysNothing(canvasElement),
};

/* The right column falls below the goal here, so the card comes first, on screen and in reading order. */
export const OnAPhone: Story = {
  parameters: {
    viewport: {
      options: { phone390: { name: 'Phone', styles: { width: '390px', height: '844px' } } },
    },
  },
  globals: { viewport: { value: 'phone390', isRotated: false } },
  render: () => <Page session={UNCOMMITTED} />,
  play: async ({ canvasElement }) => {
    const region = await card(canvasElement);
    const goal = within(canvasElement).getByRole('region', { name: 'Goal' });
    await expect(
      region.compareDocumentPosition(goal) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    await expect(region.getBoundingClientRect().bottom).toBeLessThanOrEqual(
      goal.getBoundingClientRect().top,
    );
    await expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(window.innerWidth);
  },
};

export const OnAWideScreenItLeadsTheRightColumn: Story = {
  parameters: {
    viewport: {
      options: { wide1280: { name: 'Wide', styles: { width: '1280px', height: '900px' } } },
    },
  },
  globals: { viewport: { value: 'wide1280', isRotated: false } },
  render: () => <Page session={UNCOMMITTED} />,
  play: async ({ canvasElement }) => {
    const region = await card(canvasElement);
    const columns = canvasElement.querySelectorAll('.next-session-column');
    await waitFor(() => expect(columns[1]?.firstElementChild).toHaveAccessibleName('Worth a look'));
    await expect(region).toBeVisible();
  },
};

export const FailureReasons: Story = inTurn(meta, {
  'repeated failures that recovered': RepeatedFailuresThatRecovered,
  'failures from different tools': FailuresFromDifferentTools,
  'failures the log does not hold': FailuresTheLogDoesNotHold,
  'no record to open': NoRecordToOpen,
});

export const SessionsThatAddNoCard: Story = inTurn(meta, {
  'a waiting question adds no card': AWaitingQuestionAddsNoCard,
  'ready to wrap up adds no card': ReadyToWrapUpAddsNoCard,
  'not listed shows no card': NotListedShowsNoCard,
});
