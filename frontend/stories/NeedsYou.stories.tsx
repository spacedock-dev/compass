import type { Meta, StoryObj } from '@storybook/react-vite';
import { useEffect, useState } from 'react';
import { expect, userEvent, waitFor, within } from 'storybook/test';
import { SHOWN, SESSION_ROW_WORDS, GLOSSARY } from '../src/language/glossary';
import {
  TOP_LEVEL_VIEWS,
  fragmentForRoute,
  type RouteInput,
  type TopLevelView,
} from '../src/router/grammar';
import { headerBoard } from '../test/headerBoard';
import { App } from '../src/App';
import { createRouter } from '../src/router/router';
import { fakeRouterEnvironment } from '../src/router/testing';
import { createShell } from '../src/shell/createShell';
import { createFakeEnvironment } from '../src/transport/testing';
import { atPageWidth } from './PageFit';
import { fakeBackend } from '../test/storage_backends';
import { settledRect } from './settled-layout';
import { inTurn } from './inTurn';

const retryUndo = 'The board declined Undo. You can try Undo again now.';
const refreshBoard = 'The board may be out of date. To update it, press Refresh.';
const declined = 'The board declined the save. You can try again.';
const generated = new Date(2026, 10, 23, 12).getTime() / 1000;
const claude = { project: 'acme/api', harness: 'claude' };
const board = {
  generated,
  window_hours: 24,
  ask: true,
  dismiss: true,
  harnesses: [
    {
      key: 'codex',
      label: 'Codex',
      reports_needs_input: true,
      reports_needs_input_when: 'where approvals are enabled',
      reports_rate: true,
    },
    { key: 'droid', label: 'Droid' },
  ],
  asks: [
    { id: 'question', harness: 'claude', question: 'Proceed?', age_sec: 360 },
    {
      id: 'make-change',
      harness: 'claude',
      session_id: 'sign-in',
      question: 'Repeat the test?',
      age_sec: 360,
    },
  ],
  usage: [
    {
      harness: 'claude',
      state: 'ok',
      fiveH: { pct: 95, resetAt: generated + 3960, windowSec: 18000 },
      models: [{ pct: 95, label: 'fast', resetAt: generated + 3960 }],
    },
  ],
  irreversible_enabled: true,
  command_reports: [
    {
      harness: 'claude',
      sid: 'review',
      label: 'Cleanup command',
      tool_name: 'Bash',
      timestamp: generated - 240,
    },
  ],
  sessions: [
    {
      ...claude,
      sid: 'sign-in',
      title: 'Fix the flaky sign-in test',
      state: 'needs_input',
      blocked_since: generated - 360,
      state_detail: 'Waiting for command approval',
      wait_unconfirmed: true,
    },
    {
      ...claude,
      sid: 'review',
      title: 'Review pull request #482',
      ended_at: generated - 1500,
      last_activity: generated - 1500,
      dirty: true,
      changed: 2,
    },
    {
      ...claude,
      sid: 'dependencies',
      title: 'Nightly dependency check',
      state: 'idle',
      active: true,
      finished_at: generated - 10800 + 0.25,
    },
    {
      ...claude,
      sid: 'billing',
      title: 'Move billing to the new API',
      ended_at: generated - 7200,
      finished_at: generated - 7200,
      dirty: false,
    },
    {
      ...claude,
      sid: 'charts',
      title: 'Fix chart tooltips',
      ended_at: generated - 240,
      finished_at: generated - 240,
      dirty: false,
    },
    {
      ...claude,
      sid: 'delegated',
      title: 'Inspect query plans',
      state: 'idle',
      delegated_launches: 2,
      delegated_unpaired: 1,
      delegated_quiet_since: generated - 3600,
      delegated_latest_launch_at: generated - 360,
    },
    {
      ...claude,
      sid: 'untimed',
      harness: 'codex',
      title: 'Check the deployment',
      state: 'needs_input',
      state_detail: 'Awaiting confirmation',
    },
    ...['Review the guide', 'Check the screenshots', 'Update the release notes'].map(
      (title, index) => ({
        ...claude,
        sid: `clean-${index}`,
        title,
        ended_at: generated - 120,
        dirty: false,
      }),
    ),
    {
      ...claude,
      sid: 'long',
      state: 'working',
      state_detail: 'Working',
      turn: { elapsed_h: '1h 10m', eta_h: '5m', long: true },
    },
  ],
};

const absoluteTimes = [new Date(2026, 10, 23, 9), new Date(2026, 10, 23, 10)];
const absoluteReset = new Date(2026, 10, 23, 13);
const withoutClock = {
  sessions: absoluteTimes.map((time, index) => ({
    ...claude,
    sid: `checkout-${index + 1}`,
    title: `Checkout ${index + 1}`,
    project_key: `path:checkout-${index + 1}`,
    project_identity_source: 'working directory path',
    started_at: time.getTime() / 1000,
  })),
  usage: [
    {
      harness: 'claude',
      state: 'ok',
      models: [{ pct: 95, label: 'fast', resetAt: absoluteReset.getTime() / 1000 }],
    },
  ],
};

function absoluteTime(time: Date) {
  const date = time.toLocaleDateString(undefined, {
    month: 'short',
    day: 'numeric',
    year: 'numeric',
  });
  const clock = time.toLocaleTimeString(undefined, { timeStyle: 'short' });
  return `on ${date} at ${clock}`;
}

function Example({
  missingClock = false,
  canDismiss = true,
  onRefresh,
  waitingForBoard = false,
  firstReadFails = false,
  writeFails = false,
  persisted = true,
  collection = 'loaded',
  resumeAfterDismissal,
  removeOnWrite = false,
  removedSid = 'review',
  beforeWrite,
  beforeRefresh,
  quota,
  rows,
  files,
  asks,
}: {
  /** A board of these sessions alone. */
  readonly rows?: readonly object[];
  /** The file names a board sends beside those rows. */
  readonly files?: readonly object[];
  /** The questions a board sends beside those rows. */
  readonly asks?: readonly object[];
  readonly missingClock?: boolean;
  readonly waitingForBoard?: boolean;
  /** The first read fails, so no board ever arrives. */
  readonly firstReadFails?: boolean;
  readonly writeFails?: boolean;
  readonly persisted?: boolean | ((undo: boolean) => boolean);
  readonly collection?:
    | 'loaded'
    | 'empty'
    | 'missing'
    | 'failed'
    | 'partial'
    | 'same-title'
    | 'wait-and-dirty'
    | 'ended-collision';
  readonly resumeAfterDismissal?: () => boolean;
  readonly removeOnWrite?: boolean;
  readonly removedSid?: string;
  readonly beforeRefresh?: () => Promise<boolean>;
  readonly beforeWrite?: () => Promise<void>;
  readonly canDismiss?: boolean | (() => boolean);
  readonly onRefresh?: (refresh: () => Promise<void>) => void;
  /** Codex's pressure beside Claude's, with Turn off quota reading as this browser recorded it. */
  readonly quota?: 'on' | 'off';
}) {
  const [shell] = useState(() => {
    const backend = fakeBackend(
      quota === 'off' ? { 'compass.next.usage.consent': 'declined' } : {},
    );
    let wrote = false;
    let revision = 0;
    const failed = { key: 'claude', discovered: true, error: 'Read failed' };
    let payload: object = rows
      ? {
          generated,
          sessions: rows,
          ...(files ? { checkout_files: files } : {}),
          ...(asks ? { ask: true, asks } : {}),
        }
      : { ...board, dismiss: canDismiss };
    if (quota)
      payload = {
        ...board,
        dismiss: canDismiss,
        usage: [
          ...board.usage,
          {
            harness: 'codex',
            state: 'ok',
            fiveH: { pct: 88, resetAt: generated + 3960, windowSec: 18000 },
          },
        ],
      };
    if (collection === 'empty') payload = { generated, window_hours: 24, sessions: [] };
    if (collection === 'missing') payload = { generated, usage: board.usage };
    if (collection === 'failed')
      payload = { generated, sessions: [], harnesses: [failed], usage: board.usage };
    if (collection === 'partial')
      payload = {
        generated,
        sessions: [board.sessions.find(({ sid }) => sid === 'untimed')],
        harnesses: [failed, { key: 'codex', discovered: true }],
      };
    if (collection === 'same-title') {
      const review = board.sessions.find(({ sid }) => sid === 'review');
      payload = { ...board, sessions: [review, { ...review, sid: 'second', project: 'acme/web' }] };
    }
    if (collection === 'wait-and-dirty')
      payload = {
        ...board,
        sessions: board.sessions.filter(({ sid }) => sid === 'review'),
        asks: [
          { id: 'ask', harness: 'claude', session_id: 'review', question: 'Review the report?' },
        ],
      };
    if (collection === 'ended-collision')
      payload = {
        ...withoutClock,
        generated,
        sessions: withoutClock.sessions.map((row, index) =>
          index === 0 ? { ...row, ended_at: generated - 120, dirty: null } : row,
        ),
      };
    const shell = createShell({
      env: createFakeEnvironment(),
      router: createRouter(fakeRouterEnvironment('#n=attention').env),
      provider: () => backend,
      doc: null,
      search: '',
      reducedMotion: () => true,
      fetch: (url, init) => {
        if (resumeAfterDismissal?.())
          payload = {
            ...board,
            sessions: board.sessions.map((row) =>
              row.sid === 'review'
                ? { ...row, title: 'New activity', last_activity: generated + 10 }
                : row,
            ),
            generated: generated + 20,
          };
        if (typeof canDismiss === 'function') payload = { ...payload, dismiss: canDismiss() };
        const writing = url.startsWith('/api/dismiss');
        if (writing) wrote = true;
        if (wrote && beforeRefresh && url.startsWith('/api/data'))
          return beforeRefresh().then(
            (ok) =>
              new Response(JSON.stringify(payload), {
                status: ok ? 200 : 503,
                headers: { 'X-Compass-Revision': `9.${++revision}` },
              }),
          );
        const undo = writing && JSON.parse(String(init?.body)).clear === false;
        const saved = writing && typeof persisted === 'function' ? persisted(undo) : persisted;
        if (writing && saved && removeOnWrite)
          payload = undo
            ? board
            : { ...board, sessions: board.sessions.filter(({ sid }) => sid !== removedSid) };
        if (writing && beforeWrite)
          return beforeWrite().then(
            () => new Response(JSON.stringify({ ok: true, persisted: saved })),
          );
        if (url.startsWith('/api/data') && firstReadFails)
          return Promise.resolve(new Response('', { status: 503 }));
        return url.startsWith('/api/data') && waitingForBoard
          ? new Promise<Response>(() => undefined)
          : Promise.resolve(
              new Response(
                url.startsWith('/api/data')
                  ? JSON.stringify(missingClock ? withoutClock : payload)
                  : JSON.stringify({ ok: true, persisted: saved }),
                {
                  status: writeFails && url.startsWith('/api/dismiss') ? 503 : 200,
                  headers: { 'X-Compass-Revision': `9.${++revision}` },
                },
              ),
            );
      },
    });
    return shell;
  });
  useEffect(
    () =>
      onRefresh?.(async () => {
        await shell.runtime.refresh();
      }),
    [onRefresh, shell],
  );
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
  title: 'Board/Needs you',
  component: Example,
  parameters: { layout: 'fullscreen' },
} satisfies Meta<typeof Example>;
export default meta;
type Story = StoryObj<typeof meta>;

function lane(canvasElement: HTMLElement, name: string) {
  const section = canvasElement.querySelector<HTMLElement>(
    `[data-next-attention-section="${name}"]`,
  );
  if (!section) throw new Error(`Missing ${name} section`);
  return within(section);
}

const FirstBoardPending: Story = {
  args: { waitingForBoard: true },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(
      await canvas.findByText(
        'Compass is reading your sessions. The first time after a start can take a minute.',
      ),
    ).toBeVisible();
    await expect(canvas.getByRole('status', { name: 'Working sessions' })).toHaveTextContent(
      /^Reading your sessions$/,
    );
    await expect(canvas.getByRole('link', { name: 'Needs you' })).toBeVisible();
    await expect(
      canvas.queryByText(/No data has been received|first payload|Waiting for the first board/),
    ).toBeNull();
    await expect(
      canvas.queryByRole('heading', { name: /Waiting on you|Worth a look|Ready to wrap up/ }),
    ).toBeNull();
  },
};

const FirstBoardFailed: Story = {
  args: { firstReadFails: true },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(await canvas.findByText('No data has been received in this tab.')).toBeVisible();
    await expect(canvas.getByRole('status', { name: 'Working sessions' })).toHaveTextContent(
      /^Waiting for the first board\.$/,
    );
    await expect(canvas.queryByText(/reading your sessions/i)).toBeNull();
  },
};

const collectionWords = [
  'No sessions in this 24-hour payload',
  'The board published no session collection.',
  'Session counts are unavailable because the sources could not be read.',
];

function collectionState(collection: 'empty' | 'missing' | 'failed', words: string): Story {
  return {
    args: { collection },
    play: async ({ canvasElement }) => {
      const canvas = within(canvasElement);
      await expect(await canvas.findByText(words, { exact: true })).toBeVisible();
      for (const other of collectionWords.filter((text) => text !== words))
        await expect(canvas.queryByText(other, { exact: true })).toBeNull();
      await expect(
        canvas.queryByRole('heading', { name: /Waiting on you|Worth a look|Ready to wrap up/ }),
      ).toBeNull();
      await expect(canvas.getByRole('link', { name: 'Needs you' })).toBeVisible();
      if (collection === 'empty') return;
      await expect(canvas.queryByRole('heading', { name: 'Other warnings' })).toBeNull();
      await userEvent.click(canvas.getByRole('button', { name: "What Compass can't see" }));
      await waitFor(() =>
        expect(canvas.getByRole('heading', { name: 'Other warnings' })).toBeVisible(),
      );
      const warnings = lane(canvasElement, 'board-risk');
      await expect(warnings.getAllByText(/95%/)[0]).toBeVisible();
    },
  };
}

const EmptyCollection = collectionState('empty', 'No sessions in this 24-hour payload');
const MissingCollection = collectionState('missing', 'The board published no session collection.');
const UnreadableCollection = collectionState(
  'failed',
  'Session counts are unavailable because the sources could not be read.',
);

const PartialCollection: Story = {
  args: { collection: 'partial' },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(await canvas.findByRole('heading', { name: 'Waiting on you (1)' })).toBeVisible();
    await expect(canvas.getByText('Awaiting confirmation', { exact: true })).toBeVisible();
    for (const words of collectionWords)
      await expect(canvas.queryByText(words, { exact: true })).toBeNull();
    await userEvent.click(canvas.getByRole('button', { name: "What Compass can't see" }));
    await waitFor(() => expect(canvas.getByText('Harness sources: 1 failed.')).toBeVisible());
  },
};

const WaitingWithDirtyEnd: Story = {
  args: { collection: 'wait-and-dirty' },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await canvas.findByRole('heading', { name: 'Waiting on you (1)' });
    const waiting = lane(canvasElement, 'needs');
    await expect(waiting.getByText('Review the report?')).toBeVisible();
    await expect(waiting.getByText('Session ended with uncommitted work: 2 changes')).toBeVisible();
    await expect(canvas.getByRole('link', { name: 'Needs you 1' })).toBeVisible();
    await expect(canvas.queryByRole('heading', { name: /Worth a look/ })).toBeNull();
  },
};

const EndedWithSharedLabel: Story = {
  args: { collection: 'ended-collision' },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const title = await canvas.findByRole('heading', { name: 'Checkout 1' });
    const row = within(title.closest('article') as HTMLElement);
    await expect(row.getByText(/Ended 2 minutes ago/)).toBeVisible();
    await expect(row.getByText('Worth a look: Shared project label')).toBeVisible();
    await expect(row.queryByText(/Last active|Ended with uncommitted work/)).toBeNull();
  },
};

const openLaunch = {
  ...claude,
  state: 'idle',
  delegated_launches: 1,
  delegated_unpaired: 1,
  delegated_quiet_since: generated - 3600,
  delegated_latest_launch_at: generated - 3600,
};

const EndedSessionIsNotChasedForALaunch: Story = {
  args: {
    rows: [
      { ...openLaunch, sid: 'open', title: 'Run the dev server' },
      { ...openLaunch, sid: 'ended', title: 'Review the parser', ended_at: generated - 120 },
    ],
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await canvas.findByRole('heading', { name: 'Run the dev server' });
    const worth = lane(canvasElement, 'risk');
    await expect(worth.getByRole('heading', { name: 'Run the dev server' })).toBeVisible();
    await expect(worth.queryByRole('heading', { name: 'Review the parser' })).toBeNull();
  },
};

const LongQuietLaunchReadsInHours: Story = {
  args: {
    rows: [
      {
        ...openLaunch,
        sid: 'open',
        title: 'Run the dev server',
        delegated_quiet_since: generated - 707 * 60,
      },
    ],
  },
  play: async ({ canvasElement }) => {
    await within(canvasElement).findByRole('heading', { name: 'Run the dev server' });
    await expect(lane(canvasElement, 'risk').getByRole('list')).toHaveTextContent(
      'Nothing recorded for 11 hours 47 minutes.',
    );
  },
};

const failedRun = {
  ...claude,
  state: 'idle',
  loop: { errors: 4, failures: 4, tool: 'Bash', barren: false },
};
const workedAgain = { ...failedRun, loop: { ...failedRun.loop, recovered: true } };

const RecoveredFailuresSayLaterCallsWorked: Story = {
  args: {
    rows: [
      { ...workedAgain, sid: 'open', title: 'Run the checks' },
      { ...workedAgain, sid: 'finished', title: 'Review the parser', ended_at: generated - 120 },
      { ...failedRun, sid: 'stopped', title: 'Deploy the preview', ended_at: generated - 120 },
    ],
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await canvas.findByRole('heading', { name: 'Run the checks' });
    const worth = lane(canvasElement, 'risk');
    const rowOf = (name: string) =>
      within(worth.getByRole('heading', { name }).closest('article') as HTMLElement);
    const [said] = rowOf('Run the checks').getAllByText(
      '4 tool calls failed in a row, most recently Bash. Later calls worked.',
    );
    await expect(said).toBeVisible();
    await expect(rowOf('Deploy the preview').queryByText(/later calls worked/i)).toBeNull();
    await expect(worth.queryByRole('heading', { name: 'Review the parser' })).toBeNull();
  },
};

/* A transcript read from partway through a turn has no turn total, so calls sent together are
   counted only as tries. */
const PartlyReadTurnCountsOnlyTries: Story = {
  args: {
    rows: [
      {
        ...claude,
        sid: 'partial',
        title: 'Run the checks',
        state: 'idle',
        loop: { errors: 4, tool: 'Bash', together: true },
      },
    ],
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await canvas.findByRole('heading', { name: 'Run the checks' });
    const worth = lane(canvasElement, 'risk');
    const [said] = worth.getAllByText('4 failed tries in a row (most recently Bash).');
    await expect(said).toBeVisible();
    await expect(worth.queryByText(/this turn|tool calls? failed|failed 4 times/i)).toBeNull();
  },
};

export const QueuesAndBadge: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await canvas.findByRole('heading', { name: 'Waiting on you (2)' });
    const headings = canvas.getAllByRole('heading', { level: 2 });
    await expect(headings.slice(0, 3).map((node) => node.textContent)).toEqual([
      'Waiting on you (2)',
      'Worth a look (4)',
      'Ready to wrap up (5)',
    ]);
    const firstSection = headings[0]?.closest('section');
    await expect(getComputedStyle(firstSection as Element).backgroundColor).toBe(
      'rgb(255, 255, 255)',
    );
    const waiting = lane(canvasElement, 'needs');
    const flagged = lane(canvasElement, 'risk');
    const ready = lane(canvasElement, 'close');
    await expect(waiting.getAllByRole('img', { name: 'Waiting on you' })).toHaveLength(2);
    await expect(flagged.getAllByRole('img', { name: 'Worth a look' })).toHaveLength(4);
    await expect(ready.getAllByRole('img', { name: 'Ended' })).toHaveLength(3);
    await expect(ready.getByRole('button', { name: 'Show 2 more' })).toBeVisible();
    await expect(canvas.getByRole('link', { name: 'Needs you 6' })).toBeVisible();
    for (const row of canvasElement.querySelectorAll('.next-attention-session')) {
      await expect(row.textContent).not.toMatch(/\bfinished\b/i);
    }
  },
};

export const ReadableTimes: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await canvas.findByText('Waiting for command approval');
    await expect(lane(canvasElement, 'needs').getByText(/waiting 6 minutes/)).toBeVisible();
    await expect(canvas.getByText('Awaiting confirmation')).toBeVisible();
    await expect(canvas.getByText(/Ended 25 minutes ago/)).toBeVisible();
    await expect(canvas.getByText(/1 hour 10 minutes into turn/)).toBeVisible();
    await expect(canvas.getByText('1 hour 6 minutes')).not.toBeVisible();
    await expect(canvas.queryByRole('heading', { name: 'Not on this board yet' })).toBeNull();
    await userEvent.click(canvas.getByRole('button', { name: "What Compass can't see" }));
    await waitFor(() =>
      expect(canvas.getByRole('heading', { name: 'Other warnings' })).toBeVisible(),
    );
    await expect(lane(canvasElement, 'board-risk').getByText('1 hour 6 minutes')).toBeVisible();
    await waitFor(() => expect(canvas.getByText('Coverage by agent')).toBeVisible());
    await expect(
      canvas.getByText('needs-input reporting, where approvals are enabled · token-rate reporting'),
    ).toBeVisible();
    await expect(canvas.getByText('Waits not reported · Token rate not reported')).toBeVisible();
    await expect(canvas.queryByText(/Harness does not report blocks/)).toBeNull();
    await waitFor(() =>
      expect(canvas.getByRole('heading', { name: 'Not on this board yet' })).toBeVisible(),
    );
    await expect(
      canvas.getByText('A shape match does not prove the action succeeded.'),
    ).toBeVisible();
    await expect(canvas.getByText(/Bash · 4 minutes ago/)).toBeVisible();
  },
};

export const AbsoluteTimesWithoutBoardClock: Story = {
  args: { missingClock: true },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await canvas.findByRole('heading', { name: /Worth a look/ });
    await userEvent.click(canvas.getByRole('button', { name: "What Compass can't see" }));
    await waitFor(() =>
      expect(canvas.getByText(`Reset ${absoluteTime(absoluteReset)}`)).toBeVisible(),
    );
    const cards = lane(canvasElement, 'risk');
    const controls = cards.getAllByRole('button', { name: 'Show technical details' });
    for (const [index, time] of absoluteTimes.entries()) {
      const control = controls[index];
      if (!control) throw new Error('Missing location evidence');
      await userEvent.click(control);
      await waitFor(() =>
        expect(
          cards.getByText(new RegExp(`Checkout ${index + 1}.*Start time ${absoluteTime(time)}`)),
        ).toBeVisible(),
      );
    }
  },
};

const navOrder = [
  'sessions',
  'projects',
  'attention',
  'intent',
  'settings',
  'help',
] as const satisfies readonly TopLevelView[];
const headerRoutes: readonly (readonly [RouteInput, (typeof navOrder)[number]])[] = [
  ...navOrder.map((view) => [{ view }, view] as const),
  [{ view: 'project', project: 'acme/dashboard' }, 'projects'],
  [
    { view: 'session', project: 'acme/dashboard', harness: 'claude', session: 'active' },
    'projects',
  ],
  [
    {
      view: 'session',
      project: 'acme/dashboard',
      harness: 'claude',
      session: 'active',
      from: 'sessions',
    },
    'sessions',
  ],
];

function HeaderExample() {
  const [example] = useState(() => {
    const base = headerBoard();
    const fixture = {
      ...base,
      sessions: [
        ...base.sessions,
        {
          harness: 'claude',
          project: 'acme/dashboard',
          sid: 'reported-block',
          title: 'Review the settings',
          state: 'needs_input',
          state_detail: 'Permission prompt: Read settings',
        },
      ],
    };
    let data = fixture;
    let publish: () => void = () => undefined;
    const firstBoard = new Promise<void>((resolve) => {
      publish = resolve;
    });
    const router = createRouter(fakeRouterEnvironment('#n=sessions').env);
    const shell = createShell({
      env: createFakeEnvironment(),
      router,
      provider: () => fakeBackend(),
      doc: null,
      search: '',
      reducedMotion: () => true,
      fetch: async (url) => {
        if (!url.startsWith('/api/data')) return new Response('{}');
        await firstBoard;
        return new Response(JSON.stringify(data));
      },
    });
    return {
      shell,
      publish,
      stopWork: () => {
        data = {
          ...fixture,
          generated: fixture.generated + 1,
          sessions: fixture.sessions.filter(
            (session) => !('state' in session) || session.state !== 'working',
          ),
        };
        return shell.runtime.refresh();
      },
    };
  });
  useEffect(
    () => () => {
      example.shell.runtime.dispose();
      example.shell.display.dispose();
    },
    [example],
  );
  return (
    <>
      <App shell={example.shell} />
      <button type="button" onClick={example.publish}>
        Publish the first board
      </button>
      <button type="button" onClick={() => void example.stopWork()}>
        Publish a board with no working sessions
      </button>
      {headerRoutes.map(([route]) => {
        const fragment = fragmentForRoute(route);
        return (
          <button type="button" key={fragment} onClick={() => example.shell.router.navigate(route)}>
            Visit {fragment}
          </button>
        );
      })}
    </>
  );
}

export const HeaderTracksTheCurrentPageAndBoard: Story = {
  render: () => <HeaderExample />,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const primary = within(canvas.getByRole('navigation', { name: SHOWN.primary }));
    const pill = canvas.getByRole('status', { name: SHOWN.workingSessions });
    await expect(pill).toHaveTextContent(SHOWN.readingSessionsShort);
    await expect(primary.getByRole('link', { name: SHOWN.attention })).toBeVisible();
    await userEvent.click(canvas.getByRole('button', { name: 'Publish the first board' }));
    const count = SHOWN.workingCountMany.replace('{count}', '2');
    await waitFor(() => expect(pill).toHaveTextContent(count));
    await expect(new Set(navOrder)).toEqual(
      new Set(TOP_LEVEL_VIEWS.filter((view) => view !== 'plan')),
    );
    for (const [route, current] of headerRoutes) {
      await userEvent.click(
        canvas.getByRole('button', { name: `Visit ${fragmentForRoute(route)}` }),
      );
      const links = primary.getAllByRole('link');
      await expect(links.map((link) => link.textContent?.trim().replace(/\s+\d+$/, ''))).toEqual(
        navOrder.map((view) => SHOWN[view]),
      );
      await waitFor(() =>
        expect(primary.getAllByRole('link', { current: 'page' })).toEqual([
          links[navOrder.indexOf(current)],
        ]),
      );
      await expect(pill).toHaveTextContent(count);
      if (current === 'attention') {
        const rows = (section: string) =>
          canvasElement.querySelectorAll(
            `[data-next-attention-section="${section}"] > ol > li:not([hidden])`,
          ).length;
        const waiting = rows('needs');
        const worth = rows('risk');
        await expect(waiting).toBe(3);
        await expect(worth).toBe(1);
        await expect(
          canvas.getByRole('heading', { name: `${SESSION_ROW_WORDS.waitingOnYou} (${waiting})` }),
        ).toBeVisible();
        await expect(
          canvas.getByRole('heading', { name: `${SESSION_ROW_WORDS.worthALook} (${worth})` }),
        ).toBeVisible();
        await expect(
          primary.getByRole('link', { name: `${SHOWN.attention} ${waiting + worth}` }),
        ).toBeVisible();
        await expect(canvas.getByText('Approve the command?')).toBeVisible();
        await expect(
          canvas.getByText('Permission prompt: Read settings', { exact: false }),
        ).toBeVisible();
      }
      if (route.view === 'session') {
        const details = canvas.getAllByRole('button', {
          name: GLOSSARY.showTechnicalDetails.plain,
        });
        await expect(details).toHaveLength(1);
        await expect(details[0]).toHaveAttribute('aria-expanded', 'false');
      }
    }
    await userEvent.click(canvas.getByRole('button', { name: 'Visit #n=sessions' }));
    await userEvent.click(
      canvas.getByRole('button', { name: 'Publish a board with no working sessions' }),
    );
    await waitFor(() => expect(pill).toHaveTextContent(SHOWN.nothingWorking));
  },
};

export const DismissAndUndo: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await canvas.findByRole('heading', { name: /Worth a look/ });
    const article = canvas
      .getByRole('heading', { name: 'Review pull request #482' })
      .closest('article');
    if (!article) throw new Error('Missing the flagged session');
    const row = within(article);
    await expect(row.getByText('Worth a look: Ended with uncommitted work')).toBeVisible();
    const [facts] = row.getAllByText('2 changes');
    await expect(facts).toBeVisible();
    await userEvent.click(row.getByRole('button', { name: 'Show technical details' }));
    await expect(row.getByRole('button', { name: 'Hide technical details' })).toBeVisible();
    await expect(canvas.getByRole('button', { name: "What Compass can't see" })).toHaveAttribute(
      'aria-expanded',
      'false',
    );
    await userEvent.click(row.getByRole('button', { name: 'Dismiss' }));
    await waitFor(() =>
      expect(canvasElement.querySelector('[data-next-dismiss-receipt]')).toHaveTextContent(
        'Dismissed.',
      ),
    );
    await userEvent.click(canvas.getByRole('button', { name: 'Undo' }));
    await waitFor(() =>
      expect(canvasElement.querySelector('[data-next-dismiss-receipt]')).toHaveTextContent(
        'Restored.',
      ),
    );
  },
};

const DismissFails: Story = {
  args: { writeFails: true },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const title = await canvas.findByRole('heading', { name: 'Review pull request #482' });
    const row = within(title.closest('article') as HTMLElement);
    await userEvent.click(row.getByRole('button', { name: 'Dismiss' }));
    await expect(await row.findByText(declined)).toBeVisible();
    await expect(row.getByRole('button', { name: 'Dismiss' })).toBeEnabled();
    await expect(title).toBeVisible();
    await expect(canvas.queryByRole('button', { name: 'Undo' })).toBeNull();
    const other = canvas
      .getByRole('heading', { name: 'Move billing to the new API' })
      .closest('article');
    await expect(other).not.toHaveTextContent(declined);
    await userEvent.click(row.getByRole('button', { name: 'Dismiss' }));
    await expect(row.getByText('Saving…')).toBeVisible();
    await expect(row.queryByText(declined)).toBeNull();
    await expect(await row.findByText(declined)).toBeVisible();
  },
};

const ReaderCanRetryARejectedUndo: Story = {
  play: async ({ canvasElement, mount }) => {
    let reject = true;
    let enabled = true;
    let refresh: (() => Promise<void>) | undefined;
    await mount(
      <Example
        removeOnWrite
        persisted={(undo) => !undo || !reject}
        canDismiss={() => enabled}
        onRefresh={(run) => {
          refresh = run;
        }}
      />,
    );
    const canvas = within(canvasElement);
    const title = 'Review pull request #482';
    const row = (await canvas.findByRole('heading', { name: title })).closest(
      'article',
    ) as HTMLElement;
    await userEvent.click(within(row).getByRole('button', { name: 'Dismiss' }));
    await waitFor(() => expect(row).not.toBeInTheDocument());
    const undo = () => canvas.getByRole('button', { name: 'Undo' });
    await userEvent.click(undo());
    const receipt = canvasElement.querySelector('[data-next-dismiss-receipt]');
    await waitFor(() => expect(receipt).toHaveTextContent(retryUndo));
    enabled = false;
    await refresh?.();
    await waitFor(() => expect(receipt).toHaveTextContent('Dismissals are unavailable.'));
    await expect(receipt).not.toHaveTextContent(/try .*again/i);
    await expect(canvas.queryByRole('button', { name: 'Undo' })).toBeNull();
    enabled = true;
    await refresh?.();
    await waitFor(() => expect(receipt).toHaveTextContent(retryUndo));
    await expect(undo()).not.toHaveAttribute('aria-disabled', 'true');
    reject = false;
    await userEvent.click(undo());
    await expect(await canvas.findByRole('heading', { name: title })).toBeVisible();
    await expect(receipt).toHaveTextContent('Restored.');
  },
};

const MarkReadWasNotSaved: Story = {
  args: { persisted: false },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const title = await canvas.findByRole('heading', { name: 'Move billing to the new API' });
    const row = within(title.closest('article') as HTMLElement);
    row.getByRole('button', { name: 'Mark as read' }).scrollIntoView({ block: 'center' });
    await userEvent.click(row.getByRole('button', { name: 'Mark as read' }));
    await expect(await row.findByText(declined)).toBeVisible();
    await expect(row.getByRole('button', { name: 'Mark as read' })).toBeEnabled();
    await expect(title).toBeVisible();
    await expect(row.queryByText(/Marked as read/)).toBeNull();
    await expect(row.queryByRole('button', { name: 'Undo' })).toBeNull();
  },
};

export const KeyboardDismissMovesToUndo: Story = {
  args: { removeOnWrite: true },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const title = await canvas.findByRole('heading', { name: 'Review pull request #482' });
    const row = within(title.closest('article') as HTMLElement);
    row.getByRole('button', { name: 'Dismiss' }).focus();
    await userEvent.keyboard('{Enter}');
    await waitFor(() => expect(title).not.toBeInTheDocument());
    await expect(canvas.getByRole('button', { name: 'Undo' })).toHaveFocus();
  },
};

const DismissalSaving: Story = {
  play: async ({ canvasElement, mount }) => {
    let release: () => void = () => undefined;
    const hold = new Promise<void>((resolve) => {
      release = resolve;
    });
    await mount(<Example beforeWrite={() => hold} />);
    const canvas = within(canvasElement);
    const flagged = await canvas.findByRole('heading', { name: 'Review pull request #482' });
    const read = canvas.getAllByRole('button', { name: 'Mark as read' })[0] as HTMLElement;
    const dismiss = within(flagged.closest('article') as HTMLElement).getByRole('button', {
      name: 'Dismiss',
    });
    try {
      await userEvent.click(dismiss);
      await expect(dismiss).toHaveAttribute('aria-busy', 'true');
      await expect(within(dismiss).getByText('Saving…')).toBeVisible();
      await expect(read).toBeDisabled();
    } finally {
      release();
    }
    await waitFor(() => expect(read).toBeEnabled());
    await expect(canvas.getByRole('button', { name: 'Undo' })).toBeVisible();
  },
};

const DismissalsOff: Story = {
  args: { canDismiss: false },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await canvas.findByRole('heading', { name: /Worth a look/ });
    await expect(canvas.queryByRole('button', { name: 'Dismiss' })).toBeNull();
    await expect(canvas.queryByRole('button', { name: 'Mark as read' })).toBeNull();
  },
};

export const WrapUpStaysOpen: Story = {
  play: async ({ canvasElement, mount }) => {
    let refresh: (() => Promise<void>) | undefined;
    await mount(
      <Example
        onRefresh={(run) => {
          refresh = run;
        }}
      />,
    );
    const canvas = within(canvasElement);
    await canvas.findByRole('heading', { name: /Ready to wrap up/ });
    const section = lane(canvasElement, 'close');
    await expect(section.getAllByRole('listitem')).toHaveLength(3);
    await userEvent.click(section.getByRole('button', { name: 'Show 2 more' }));
    await expect(section.getAllByRole('listitem')).toHaveLength(5);
    if (!refresh) throw new Error('Missing the board refresh');
    await refresh();
    await expect(section.getByRole('button', { name: 'Show fewer (hide 2)' })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
    await expect(section.getAllByRole('listitem')).toHaveLength(5);
  },
};

function fit(width: number): Story {
  return {
    play: ({ canvasElement }) =>
      atPageWidth(width, async () => {
        const canvas = within(canvasElement);
        await canvas.findByRole('heading', { name: 'Waiting on you (2)' });
        await userEvent.click(canvas.getByRole('button', { name: "What Compass can't see" }));
        await waitFor(() =>
          expect(canvas.getByRole('heading', { name: 'Not on this board yet' })).toBeVisible(),
        );
        const view = within(
          canvasElement.querySelector('[data-next-view-body="attention"]') as HTMLElement,
        );
        const controls = [...view.getAllByRole('button'), ...view.getAllByRole('link')];
        for (const box of await Promise.all(controls.map(settledRect))) {
          await expect(box.width).toBeGreaterThanOrEqual(44);
          await expect(box.height).toBeGreaterThanOrEqual(44);
          await expect(box.left).toBeGreaterThanOrEqual(0);
          await expect(box.right).toBeLessThanOrEqual(window.innerWidth);
        }
      }),
  };
}

export const Fits390 = fit(390);
export const Fits375 = fit(375);
export const Fits320 = fit(320);

/* Turn off quota reading hides Claude's quota pressure in Needs you as it does on the Sessions strip, whichever
   source published the figure, and Codex's local reading stays. With the switch on, both are listed. */
export const QuotaPressureWithReadingOn: Story = {
  args: { quota: 'on' },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    // Board-level warnings sit under Other warnings, so presence is what is asserted.
    await expect(await canvas.findByText('codex · 5-hour window')).toBeInTheDocument();
    await expect(canvas.getByText('claude · 5-hour window')).toBeInTheDocument();
    await expect(canvas.getByText('source · claude vendor quota')).toBeInTheDocument();
  },
};

export const QuotaReadingOffHidesClaudesPressure: Story = {
  args: { quota: 'off' },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(await canvas.findByText('codex · 5-hour window')).toBeInTheDocument();
    await expect(canvas.queryByText('claude · 5-hour window')).toBeNull();
    await expect(canvas.queryByText(/claude vendor quota/)).toBeNull();
  },
};

const savingBelowFold = (mode: 'slow' | 'fast' | 'failed'): Story => ({
  play: async ({ canvasElement, mount }) => {
    let releasePost: () => void = () => undefined;
    let releaseRefresh: () => void = () => undefined;
    let refreshing = false;
    let recover = false;
    let refreshBoard: (() => Promise<void>) | undefined;
    const post = new Promise<void>((resolve) => {
      releasePost = resolve;
    });
    const refresh = new Promise<void>((resolve) => {
      releaseRefresh = resolve;
    });
    await mount(
      <div style={{ paddingTop: '110vh' }}>
        <Example
          removeOnWrite={mode !== 'failed'}
          onRefresh={(run) => {
            refreshBoard = run;
          }}
          removedSid={mode === 'fast' ? 'billing' : 'review'}
          beforeWrite={async () => {
            if (mode === 'slow') await post;
          }}
          beforeRefresh={async () => {
            refreshing = true;
            if (mode === 'slow') await refresh;
            return mode !== 'failed' || recover;
          }}
        />
      </div>,
    );
    const canvas = within(canvasElement);
    const title = await canvas.findByRole('heading', {
      name: mode === 'fast' ? 'Move billing to the new API' : 'Review pull request #482',
    });
    const row = within(title.closest('article') as HTMLElement);
    const button = row.getByRole('button', { name: mode === 'fast' ? 'Mark as read' : 'Dismiss' });
    button.scrollIntoView({ block: 'center' });
    try {
      await userEvent.click(button);
      await expect(button).toHaveAttribute('aria-busy', 'true');
      await new Promise((resolve) => setTimeout(resolve, 100));
      await expect(within(button).getByText('Saving…')).toBeVisible();
      if (mode === 'slow') {
        await expect(refreshing).toBe(false);
        releasePost();
        await waitFor(() => expect(refreshing).toBe(true));
        await expect(button).toHaveAttribute('aria-busy', 'true');
        await expect(await canvas.findByRole('button', { name: 'Undo' })).toHaveAttribute(
          'aria-disabled',
          'true',
        );
        releaseRefresh();
      }
      const undo = await canvas.findByRole('button', { name: 'Undo' });
      await waitFor(() => expect(undo).not.toHaveAttribute('aria-disabled', 'true'));
      await waitFor(() => {
        const rect = undo.getBoundingClientRect();
        expect(rect.top).toBeGreaterThanOrEqual(0);
        expect(rect.bottom).toBeLessThanOrEqual(window.innerHeight);
      });
      if (mode === 'failed') {
        await expect(row.getByText(/press Refresh/)).toBeVisible();
        const receipt = canvasElement.querySelector('[data-next-dismiss-receipt]');
        await expect(receipt).toHaveTextContent('press Refresh');
        if (!refreshBoard) throw new Error('Missing board refresh');
        recover = true;
        await refreshBoard();
        await waitFor(() => expect(receipt).not.toHaveTextContent('press Refresh'));
        await expect(receipt).toHaveTextContent('Dismissed.');
        await expect(title).toBeVisible();
        await expect(row.queryByText(/press Refresh/)).toBeNull();
      } else await expect(title).not.toBeInTheDocument();
    } finally {
      releasePost();
      releaseRefresh();
    }
  },
});
const ReaderSeesSavingThroughRefresh = savingBelowFold('slow');
const ReaderSeesEvenAFastSave = savingBelowFold('fast');
const ReaderCanRefreshAfterASavedDismissal = savingBelowFold('failed');

export const ReaderCanRetryUndoAfterAnotherSave: Story = {
  play: async ({ canvasElement, mount }) => {
    let writes = 0;
    await mount(<Example persisted={() => ++writes !== 2} beforeRefresh={async () => false} />);
    const canvas = within(canvasElement);
    const row = async (name: string) =>
      within((await canvas.findByRole('heading', { name })).closest('article') as HTMLElement);
    const first = await row('Review pull request #482');
    const second = await row('Move billing to the new API');
    await userEvent.click(first.getByRole('button', { name: 'Dismiss' }));
    await first.findByText(/press Refresh/);
    const undo = canvas.getByRole('button', { name: 'Undo' });
    undo.focus();
    await userEvent.keyboard('{Enter}');
    await waitFor(() =>
      expect(undo.closest('[data-next-dismiss-receipt]')).toHaveTextContent(
        retryUndo + ' ' + refreshBoard,
      ),
    );
    await expect(undo).toHaveFocus();
    await userEvent.click(second.getByRole('button', { name: 'Mark as read' }));
    await second.findByText(/press Refresh/);
    await expect(canvas.getAllByRole('button', { name: 'Undo' })).toHaveLength(2);
    await expect(undo.closest('[data-next-dismiss-receipt]')).toHaveTextContent(
      'Review pull request #482',
    );
    undo.focus();
    await userEvent.keyboard('{Enter}');
    await waitFor(() => expect(undo).not.toBeInTheDocument());
    await expect(
      canvas.getByRole('button', { name: 'Undo' }).closest('[data-next-dismiss-receipt]'),
    ).toHaveTextContent('Move billing to the new API');
  },
};

const ReaderKeepsUndoWhenMarkAsReadFails: Story = {
  play: async ({ canvasElement, mount }) => {
    let writes = 0;
    let refresh: (() => Promise<void>) | undefined;
    let recovered = false;
    await mount(
      <Example
        persisted={() => ++writes !== 2}
        beforeRefresh={async () => recovered}
        onRefresh={(run) => {
          refresh = run;
        }}
      />,
    );
    const canvas = within(canvasElement);
    const row = async (name: string) =>
      within((await canvas.findByRole('heading', { name })).closest('article') as HTMLElement);
    const first = await row('Review pull request #482');
    const second = await row('Move billing to the new API');
    await userEvent.click(first.getByRole('button', { name: 'Dismiss' }));
    await first.findByText(/press Refresh/);
    await userEvent.click(second.getByRole('button', { name: 'Mark as read' }));
    await second.findByText(declined);
    await expect(first.getByRole('button', { name: 'Dismiss' })).toBeDisabled();
    await expect(canvas.getByRole('button', { name: 'Undo' })).toHaveAccessibleDescription(
      'Review pull request #482 · acme/api',
    );
    await refresh?.();
    await expect(first.getByText(/press Refresh/)).toBeVisible();
    recovered = true;
    await refresh?.();
    await waitFor(() => expect(first.queryByText(/press Refresh/)).toBeNull());
    await expect(first.getByRole('button', { name: 'Dismiss' })).toBeEnabled();
    await expect(second.getByText(declined)).toBeVisible();
    await expect(second.getByRole('button', { name: 'Mark as read' })).toBeEnabled();
    await expect(canvas.getByRole('button', { name: 'Undo' })).toHaveAccessibleDescription(
      'Review pull request #482 · acme/api',
    );
  },
};

export const ReaderCanTellSameTitledUndosApart: Story = {
  play: async ({ canvasElement, mount }) => {
    await mount(<Example collection="same-title" beforeRefresh={async () => false} />);
    const canvas = within(canvasElement);
    const buttons = await canvas.findAllByRole('button', { name: 'Dismiss' });
    await expect(buttons).toHaveLength(2);
    for (const button of buttons) {
      await userEvent.click(button);
      await within(button.closest('article') as HTMLElement).findByText(/press Refresh/);
    }
    for (const project of ['acme/api', 'acme/web']) {
      const label = 'Review pull request #482 · ' + project;
      await expect(canvas.getByText(label)).toBeVisible();
      await expect(canvas.getByRole('button', { name: 'Undo', description: label })).toBeVisible();
    }
  },
};

const ReaderChecksTheBoardAfterALostReply: Story = {
  play: async ({ mount, canvasElement }) => {
    let refresh: (() => Promise<void>) | undefined;
    await mount(
      <Example
        removeOnWrite
        beforeWrite={async () => {
          throw new Error('Lost reply');
        }}
        onRefresh={(run) => {
          refresh = run;
        }}
      />,
    );
    const canvas = within(canvasElement);
    const title = await canvas.findByRole('heading', { name: 'Review pull request #482' });
    const row = within(title.closest('article') as HTMLElement);
    await userEvent.click(row.getByRole('button', { name: 'Dismiss' }));
    await expect(
      await row.findByText(
        'Compass could not confirm that change. Press Refresh before trying again.',
      ),
    ).toBeVisible();
    await expect(canvas.queryByRole('button', { name: 'Undo' })).toBeNull();
    await expect(row.getByRole('button', { name: 'Dismiss' })).toBeDisabled();
    await refresh?.();
    await waitFor(() => expect(title).not.toBeInTheDocument());
    await expect(canvasElement.querySelector('[data-next-dismiss-receipt]')).toBeNull();
    await expect(canvas.queryAllByText(/Press Refresh before trying again/)).toHaveLength(0);
  },
};

const ReaderCanRetryWhenRefreshStillShowsTheRow: Story = {
  play: async ({ mount, canvasElement }) => {
    let refresh: (() => Promise<void>) | undefined;
    await mount(
      <Example
        beforeWrite={async () => {
          throw new Error('Lost reply');
        }}
        onRefresh={(run) => {
          refresh = run;
        }}
      />,
    );
    const canvas = within(canvasElement);
    const title = await canvas.findByRole('heading', { name: 'Review pull request #482' });
    const row = within(title.closest('article') as HTMLElement);
    const dismiss = row.getByRole('button', { name: 'Dismiss' });
    await userEvent.click(dismiss);
    await row.findByText(/Press Refresh before trying again/);
    await expect(dismiss).toBeDisabled();
    await refresh?.();
    await waitFor(() =>
      expect(canvas.queryAllByText(/Press Refresh before trying again/)).toHaveLength(0),
    );
    await expect(dismiss).toBeEnabled();
  },
};

const ReaderReturnsToUndoAfterRefreshFails: Story = {
  play: async ({ mount, canvasElement }) => {
    await mount(<Example beforeRefresh={async () => false} />);
    const canvas = within(canvasElement);
    const title = await canvas.findByRole('heading', { name: 'Review pull request #482' });
    const row = within(title.closest('article') as HTMLElement);
    await userEvent.click(row.getByRole('button', { name: 'Dismiss' }));
    await row.findByText(/press Refresh/);
    const nav = () => within(canvas.getByRole('navigation', { name: 'Primary' }));
    await userEvent.click(nav().getByRole('link', { name: 'Sessions' }));
    await waitFor(() =>
      expect(canvasElement.querySelector('[data-next-view-body="sessions"]')).toBeVisible(),
    );
    await userEvent.click(nav().getByRole('link', { name: /^Needs you/ }));
    const undo = await canvas.findByRole('button', { name: 'Undo' });
    await expect(undo.closest('[data-next-dismiss-receipt]')).toHaveTextContent('press Refresh');
    await userEvent.click(undo);
    await waitFor(() =>
      expect(canvasElement.querySelector('[data-next-dismiss-receipt]')).toHaveTextContent(
        'Restored.',
      ),
    );
  },
};

const ReaderKeepsUndoAfterOnlineRejection: Story = {
  play: async ({ mount, canvasElement }) => {
    let writes = 0;
    await mount(<Example removeOnWrite persisted={() => ++writes !== 2} />);
    const canvas = within(canvasElement);
    const title = await canvas.findByRole('heading', { name: 'Review pull request #482' });
    await userEvent.click(
      within(title.closest('article') as HTMLElement).getByRole('button', { name: 'Dismiss' }),
    );
    await waitFor(() => expect(title).not.toBeInTheDocument());
    const second = within(
      canvas
        .getByRole('heading', { name: 'Move billing to the new API' })
        .closest('article') as HTMLElement,
    );
    await userEvent.click(second.getByRole('button', { name: 'Mark as read' }));
    await second.findByText(declined);
    await expect(canvas.getByRole('button', { name: 'Undo' })).toHaveAccessibleDescription(
      'Review pull request #482 · acme/api',
    );
  },
};

export const ReaderReturnsToNewActivityWithoutUndo: Story = {
  play: async ({ mount, canvasElement }) => {
    let resumed = false;
    let refresh: (() => Promise<void>) | undefined;
    await mount(
      <Example
        removeOnWrite
        resumeAfterDismissal={() => resumed}
        onRefresh={(run) => {
          refresh = run;
        }}
      />,
    );
    const canvas = within(canvasElement);
    const title = await canvas.findByRole('heading', { name: 'Review pull request #482' });
    await userEvent.click(
      within(title.closest('article') as HTMLElement).getByRole('button', { name: 'Dismiss' }),
    );
    await waitFor(() => expect(title).not.toBeInTheDocument());
    await expect(canvas.getByRole('button', { name: 'Undo' })).toBeVisible();
    const nav = () => within(canvas.getByRole('navigation', { name: 'Primary' }));
    await userEvent.click(nav().getByRole('link', { name: 'Sessions' }));
    await waitFor(() =>
      expect(canvasElement.querySelector('[data-next-view-body="sessions"]')).toBeVisible(),
    );
    resumed = true;
    await refresh?.();
    await userEvent.click(nav().getByRole('link', { name: /^Needs you/ }));
    await expect(await canvas.findByRole('heading', { name: 'New activity' })).toBeVisible();
    await expect(canvas.queryByRole('button', { name: 'Undo' })).toBeNull();
    await expect(canvasElement.querySelector('[data-next-dismiss-receipt]')).toBeNull();
  },
};

const dirtyEnd = {
  ...claude,
  sid: 'left',
  title: 'Tidy the parser',
  state: 'idle',
  ended_at: generated - 7200,
  finished_at: generated - 7200,
  dirty: true,
  changed: 1,
  git_reading: { read_at: generated, state: 'read' },
};
const namesFor = (...names: string[]) => [{ harness: claude.harness, sid: 'left', names }];

/* The flag, then the facts, on the lines the session's page uses. */
const uncommittedSays =
  (facts: string): NonNullable<Story['play']> =>
  async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await canvas.findByRole('heading', { name: 'Tidy the parser' });
    const risk = lane(canvasElement, 'risk');
    await expect(
      risk.getByText('Worth a look: Ended with uncommitted work', { exact: true }),
    ).toBeVisible();
    const [line] = risk.getAllByText(facts, { exact: true });
    await expect(line).toBeVisible();
  };

const UncommittedWorkNamesOneFile: Story = {
  args: { rows: [dirtyEnd], files: namesFor('notes.txt') },
  play: uncommittedSays('1 change: notes.txt'),
};

const UncommittedWorkNamesTheFirstFiles: Story = {
  args: { rows: [{ ...dirtyEnd, changed: 5 }], files: namesFor('a.txt', 'b.py', 'c.md') },
  play: uncommittedSays('5 changes: a.txt, b.py, c.md and 2 more'),
};

const UnreadableCheckoutGivesItsAge: Story = {
  args: {
    rows: [{ ...dirtyEnd, git_reading: { read_at: generated - 10_800, state: 'unreadable' } }],
    files: namesFor('notes.txt'),
  },
  play: uncommittedSays(
    '1 change: notes.txt · the checkout could not be read; last read 3 hours ago',
  ),
};

const WaitingAfterUncommittedEndNamesFilesAndAge: Story = {
  args: {
    rows: [
      {
        ...dirtyEnd,
        git_reading: { read_at: generated - 10_800, state: 'unreadable' },
      },
    ],
    files: namesFor('notes.txt'),
    asks: [
      { id: 'q', harness: claude.harness, session_id: 'left', question: 'Keep it?', age_sec: 60 },
    ],
  },
  play: async ({ canvasElement }) => {
    await within(canvasElement).findByRole('heading', { name: 'Tidy the parser' });
    await expect(
      lane(canvasElement, 'needs').getByText(
        /: 1 change: notes\.txt · the checkout could not be read; last read 3 hours ago$/,
      ),
    ).toBeVisible();
  },
};

const OldReadingSaysWhenItWasRead: Story = {
  args: { rows: [{ ...dirtyEnd, git_reading: { read_at: generated - 300, state: 'read' } }] },
  play: uncommittedSays('1 change · read 5 minutes ago'),
};

const noLongerListed: NonNullable<Story['play']> = async ({ canvasElement }) => {
  const canvas = within(canvasElement);
  await canvas.findByRole('link', { name: /^Needs you/ });
  await waitFor(() => expect(canvasElement.querySelector('[aria-busy="true"]')).toBeNull());
  await expect(canvas.queryByText(/with uncommitted work|\d changes?\b|\bsaved\b/i)).toBeNull();
};

const GoneCheckoutIsNotListed: Story = {
  args: {
    rows: [
      {
        ...dirtyEnd,
        dirty: null,
        changed: null,
        git_reading: { read_at: generated, state: 'gone' },
      },
    ],
  },
  play: noLongerListed,
};

const CleanCheckoutIsNotListed: Story = {
  args: { rows: [{ ...dirtyEnd, dirty: false, changed: 0 }] },
  play: noLongerListed,
};

export const BoardNotReadableYet: Story = inTurn(meta, {
  'first board pending': FirstBoardPending,
  'first board failed': FirstBoardFailed,
  'empty collection': EmptyCollection,
  'missing collection': MissingCollection,
  'unreadable collection': UnreadableCollection,
  'partial collection': PartialCollection,
});

export const EndedAndQuietRows: Story = inTurn(meta, {
  'waiting with dirty end': WaitingWithDirtyEnd,
  'ended with shared label': EndedWithSharedLabel,
  'ended session is not chased for a launch': EndedSessionIsNotChasedForALaunch,
  'long quiet launch reads in hours': LongQuietLaunchReadsInHours,
  'recovered failures say later calls worked': RecoveredFailuresSayLaterCallsWorked,
  'partly read turn counts only tries': PartlyReadTurnCountsOnlyTries,
});

export const UncommittedWorkRows: Story = inTurn(meta, {
  'uncommitted work names one file': UncommittedWorkNamesOneFile,
  'uncommitted work names the first files': UncommittedWorkNamesTheFirstFiles,
  'unreadable checkout gives its age': UnreadableCheckoutGivesItsAge,
  'waiting after uncommitted end names files and age': WaitingAfterUncommittedEndNamesFilesAndAge,
  'old reading says when it was read': OldReadingSaysWhenItWasRead,
  'gone checkout is not listed': GoneCheckoutIsNotListed,
  'clean checkout is not listed': CleanCheckoutIsNotListed,
});

export const DismissingThatCannotBeDone: Story = inTurn(meta, {
  'dismiss fails': DismissFails,
  'mark read was not saved': MarkReadWasNotSaved,
  'dismissal saving': DismissalSaving,
  'dismissals off': DismissalsOff,
});

export const UndoAfterSomethingWentWrong: Story = inTurn(meta, {
  'reader can retry a rejected undo': ReaderCanRetryARejectedUndo,
  'reader keeps undo when mark as read fails': ReaderKeepsUndoWhenMarkAsReadFails,
  'reader checks the board after a lost reply': ReaderChecksTheBoardAfterALostReply,
  'reader can retry when refresh still shows the row': ReaderCanRetryWhenRefreshStillShowsTheRow,
  'reader returns to undo after refresh fails': ReaderReturnsToUndoAfterRefreshFails,
  'reader keeps undo after online rejection': ReaderKeepsUndoAfterOnlineRejection,
});

export const SavingADismissalBelowTheFold: Story = inTurn(meta, {
  'reader sees saving through refresh': ReaderSeesSavingThroughRefresh,
  'reader sees even a fast save': ReaderSeesEvenAFastSave,
  'reader can refresh after a saved dismissal': ReaderCanRefreshAfterASavedDismissal,
});
