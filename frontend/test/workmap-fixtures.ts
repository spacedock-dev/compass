/* Synthetic Work map data for the prototype stories: an invented seaside arcade, no real repository. */
import type { PlanSessionReference } from '../src/plan/model';
import type { ItemState, WorkMapGoal, WorkMapItem, WorkMapModel } from '../src/workmap/model';

const repo = 'https://github.com/example/arcade';

function session(
  harness: 'claude' | 'codex',
  id: string,
  name: string,
  state: PlanSessionReference['state'],
  branch: string,
): PlanSessionReference & { readonly linkedBy: string } {
  return {
    key: { view: 'session', project: 'Seaside arcade', harness, session: id },
    name,
    state,
    linkedBy: `its branch ${branch} names this issue`,
  };
}

function item(
  n: number,
  title: string,
  state: ItemState,
  extra: Partial<Omit<WorkMapItem, 'id' | 'ref' | 'title' | 'state'>> = {},
): WorkMapItem {
  return {
    id: `#${n}`,
    ref: `#${n}`,
    title,
    state,
    summary: null,
    changed: state === 'not_started' ? null : 'Dec 4',
    issue: { href: `${repo}/issues/${n}`, name: `Open issue #${n} on GitHub` },
    planFile: null,
    checklist: [],
    waitsOn: [],
    sessions: [],
    why: null,
    ...extra,
  };
}

const shell = session(
  'claude',
  'shell-layout',
  'Build the shared game frame',
  'working',
  '7-game-frame',
);
const theme = session('claude', 'theme', 'Seaside theme and buttons', 'working', '9-seaside-theme');
const deploy = session(
  'codex',
  'deploy',
  'Publish the arcade on every merge',
  'waiting',
  '15-publish',
);
const flags = session('claude', 'crab-flags', 'Crab Dig flags', 'working', '34-crab-flags');
const words = session(
  'claude',
  'word-list',
  'Word lists for Sandcastle Words',
  'waiting',
  '50-word-list',
);
const art = session('codex', 'sand-art', 'Sandcastle art in seven stages', 'quiet', '51-sand-art');
const scaffold = session('claude', 'scaffold', 'Scaffold the arcade app', 'ended', '1-scaffold');
const rules = session('codex', 'crab-rules', 'Digging and flood reveal', 'ended', '33-crab-rules');
const zoom = {
  ...session('claude', 'zoom', 'Zoom check across Crab Dig', 'quiet', 'crab-zoom'),
  linkedBy: 'it works in the folder the plan file names for this item',
};

const foundation: WorkMapGoal = {
  id: 'foundation',
  title: 'Arcade foundation',
  doneWhen:
    'Anyone can open the arcade, pick a game and play it in a shared frame that works with mouse, touch and keyboard.',
  source: { href: `${repo}/milestone/1`, name: 'Open the Arcade foundation project on GitHub' },
  steps: [
    {
      n: 1,
      name: 'Project scaffold',
      doneWhen: 'The app builds, lints, tests and runs in CI.',
      items: [
        item(1, 'Scaffold the app', 'done', { sessions: [scaffold] }),
        item(2, 'Add linting and formatting', 'done', { waitsOn: ['#1'] }),
        item(3, 'Set up unit and component tests', 'done', { waitsOn: ['#1'] }),
        item(4, 'Run checks on every pull request', 'done', { waitsOn: ['#2', '#3'] }),
      ],
    },
    {
      n: 2,
      name: 'App shell',
      doneWhen: 'A home page lists the games and every game opens in the same frame.',
      items: [
        item(5, 'Give every game its own address', 'done', { waitsOn: ['#1'] }),
        item(6, 'List the games on the home page', 'done', { waitsOn: ['#5'] }),
        item(7, 'Build the shared game frame', 'running', {
          summary:
            'Every game gets the same frame: title, how to play, new game, back to the arcade.',
          waitsOn: ['#5'],
          sessions: [shell],
          checklist: [
            { text: 'The frame shows the title and a back link', checked: true },
            { text: 'How to play opens in a panel', checked: true },
            { text: 'New game resets the board', checked: false },
          ],
        }),
        item(8, 'Remember sound and motion settings', 'not_started', { waitsOn: ['#7'] }),
      ],
    },
    {
      n: 3,
      name: 'Look and feel',
      doneWhen: 'The arcade has its own look and meets the accessibility baseline.',
      items: [
        item(9, 'Create the seaside theme and buttons', 'running', {
          sessions: [theme],
          waitsOn: ['#1'],
        }),
        item(10, 'Set the accessibility baseline', 'not_started', { waitsOn: ['#7', '#9'] }),
        item(11, 'Add short sound effects', 'not_started', { waitsOn: ['#8'] }),
      ],
    },
  ],
};

const hosting: WorkMapGoal = {
  id: 'hosting',
  title: 'Hosting',
  doneWhen:
    'The arcade is live, every pull request gets a preview, and the demo stays cheap and watched.',
  source: { href: `${repo}/milestone/2`, name: 'Open the Hosting project on GitHub' },
  steps: [
    {
      n: 1,
      name: 'Go live',
      doneWhen: 'Every merge publishes the arcade.',
      items: [
        item(14, 'Check the host can build this repository', 'done'),
        item(15, 'Publish the arcade on every merge', 'running', {
          sessions: [deploy],
          waitsOn: ['#14', '#4'],
          planFile: {
            href: `${repo}/blob/main/docs/decisions/hosting.md`,
            name: 'Open the hosting decision record',
            path: 'docs/decisions/hosting.md',
          },
        }),
        item(16, 'Give each pull request a preview address', 'blocked', {
          waitsOn: ['#15'],
          why: 'Previews need the host to read this repository, which it cannot do yet.',
        }),
      ],
    },
    { n: 2, name: 'Keep it cheap', doneWhen: 'Budgets and alarms watch the demo.', items: [] },
  ],
};

const crab: WorkMapGoal = {
  id: 'crab',
  title: 'Crab Dig',
  doneWhen:
    'Players can dig a board at three sizes, win or lose kindly, and try to beat their best time.',
  source: { href: `${repo}/milestone/3`, name: 'Open the Crab Dig project on GitHub' },
  steps: [
    {
      n: 1,
      name: 'Game rules',
      doneWhen: 'Board generation, digging and flags as tested rules.',
      items: [
        item(32, 'Make boards where the first dig is always safe', 'done'),
        item(33, 'Dig, count neighbours and reveal empty areas', 'done', {
          sessions: [rules],
          waitsOn: ['#32'],
        }),
        item(34, 'Add flags', 'running', { sessions: [flags], waitsOn: ['#33'] }),
      ],
    },
    {
      n: 2,
      name: 'Playable',
      doneWhen: 'A playable board with sizes and kind endings.',
      items: [
        item(35, 'Build the sandy grid', 'not_started', { waitsOn: ['#34', '#7'] }),
        item(36, 'Add a size picker', 'not_started', { waitsOn: ['#35'] }),
        item(37, 'Add gentle win and lose screens', 'not_started', { waitsOn: ['#35'] }),
      ],
    },
    {
      n: 0,
      name: 'Across all steps',
      doneWhen: null,
      items: [
        {
          ...item(0, 'Keep every Crab Dig screen readable at 200% zoom', 'running'),
          id: 'crab-zoom',
          ref: null,
          issue: null,
          sessions: [zoom],
          planFile: {
            href: `${repo}/blob/main/docs/games/crab-dig.md`,
            name: 'Open the Crab Dig plan file',
            path: 'docs/games/crab-dig.md',
          },
        },
      ],
    },
  ],
};

const sand: WorkMapGoal = {
  id: 'sand',
  title: 'Sandcastle Words',
  doneWhen: 'Players can guess words from friendly lists before the sandcastle washes away.',
  source: { href: `${repo}/milestone/4`, name: 'Open the Sandcastle Words project on GitHub' },
  steps: [
    {
      n: 1,
      name: 'Game rules',
      doneWhen: 'Guessing rules and reviewed word lists.',
      items: [
        item(49, 'Write the guessing rules', 'done'),
        item(50, 'Create friendly word lists', 'waiting', {
          sessions: [words],
          waitsOn: ['#49'],
          why: 'Needs your review of the 120-word list before the game uses it.',
        }),
      ],
    },
    {
      n: 2,
      name: 'Playable',
      doneWhen: 'Logic, words and art come together in a playable round.',
      items: [
        item(51, 'Draw the sandcastle in seven stages', 'running', { sessions: [art] }),
        item(52, 'Build the game screen', 'not_started', { waitsOn: ['#49', '#50', '#51'] }),
        item(55, 'Add a hint button', 'dropped', { why: 'Dropped from the first release.' }),
      ],
    },
  ],
};

export const workMap: WorkMapModel = {
  title: 'Seaside arcade',
  readFrom: '4 GitHub projects in example/arcade · Read 2 minutes ago',
  goals: [foundation, hosting, crab, sand],
  asks: [
    {
      id: 'reply-15',
      kind: 'reply',
      text: 'Should the security headers go in the build file or the host settings?',
      itemId: '#15',
      from: 'Codex session waiting 12 minutes',
    },
    {
      id: 'decision-16',
      kind: 'decision',
      text: 'Previews: wait for the host, or build them with the CI runner instead?',
      itemId: '#16',
      from: 'GitHub issue labelled needs-me, assigned to you',
    },
    {
      id: 'review-50',
      kind: 'review',
      text: 'Review the word list: 120 words an 8-year-old knows and can spell.',
      itemId: '#50',
      from: 'Claude session waiting 2 hours',
    },
  ],
  sources: [foundation, hosting, crab, sand].map((goal) => ({
    href: goal.source.href,
    name: goal.source.name,
    label: goal.title,
    count: goal.steps.reduce((sum, step) => sum + step.items.length, 0),
  })),
  limits:
    "Compass shows what the tracker, your plan files and your sessions say right now. It can't see work that is in none of them, it links a session to an item only when the session's branch names the issue, and it never predicts when work will finish.",
};

export const quietWorkMap: WorkMapModel = { ...workMap, asks: [], goals: [hosting] };

/* States #1316 asks for, for the owner's sign-off. All synthetic. */

function bulk(start: number, count: number, title: string, states: readonly ItemState[]) {
  return Array.from({ length: count }, (_, index) =>
    item(start + index, `${title} ${index + 1}`, states[index % states.length] ?? 'not_started'),
  );
}

function sourceOf(goal: WorkMapGoal) {
  return {
    href: goal.source.href,
    name: goal.source.name,
    label: goal.title,
    count: goal.steps.reduce((sum, step) => sum + step.items.length, 0),
  };
}

export const sourcesNotRead: WorkMapModel = {
  ...workMap,
  readFrom: '5 sources in example/arcade · Read 2 minutes ago',
  goals: [foundation, crab],
  asks: [],
  sources: [
    sourceOf(foundation),
    sourceOf(crab),
    {
      href: `${repo}/milestone/2`,
      name: 'Open the Hosting project on GitHub',
      label: 'Hosting',
      count: 0,
      state: 'reading',
    },
    {
      href: 'https://tracker.example/arcade/boardwalk',
      name: 'Open the Boardwalk project in Linear',
      label: 'Boardwalk',
      count: 0,
      state: 'failed',
      detail: 'Linear said the sign-in has expired. Sign in to linear again, then refresh.',
    },
    {
      href: `${repo}/blob/main/docs/goals.md`,
      name: 'Open the goals file',
      label: 'Plan files',
      count: 0,
      state: 'refused',
      detail: "The goals file is over 256 KB, which Compass doesn't read. Split it, then refresh.",
    },
  ],
};

const prizes: WorkMapGoal = {
  id: 'prizes',
  title: 'Prize counter',
  doneWhen: 'Every game pays out tickets and players can swap them for prizes.',
  source: { href: `${repo}/milestone/5`, name: 'Open the Prize counter project on GitHub' },
  capped: 200,
  steps: [
    {
      n: 1,
      name: 'Prize catalogue',
      doneWhen: 'Every prize has a picture, a price and a shelf.',
      items: bulk(100, 140, 'Stock prize shelf', ['done', 'done', 'running', 'not_started']),
    },
    {
      n: 2,
      name: 'Ticket swaps',
      doneWhen: 'Players can swap tickets for prizes.',
      items: bulk(240, 60, 'Swap rule', ['not_started']),
    },
  ],
};

export const incompleteRead: WorkMapModel = {
  ...workMap,
  goals: [prizes, foundation],
  asks: [],
  sources: [{ ...sourceOf(prizes), count: 200, capped: 200 }, sourceOf(foundation)],
};

const boardwalk: WorkMapGoal = {
  id: 'boardwalk',
  title: 'Boardwalk lights',
  doneWhen: 'The arcade sign and the boardwalk lights follow the time of day.',
  source: { href: `${repo}/milestone/6`, name: 'Open the Boardwalk lights milestone on GitHub' },
  steps: [
    {
      n: 0,
      name: 'Across all steps',
      doneWhen: null,
      items: [
        item(60, 'Draw the arcade sign', 'done'),
        item(61, 'Light the sign at dusk', 'running', { sessions: [theme] }),
        item(62, 'Dim the lights after closing', 'not_started', { waitsOn: ['#61'] }),
        item(63, 'Add a lights switch to settings', 'not_started'),
        item(64, 'Flash the sign on a high score', 'dropped', { why: 'Dropped: too distracting.' }),
      ],
    },
  ],
};

export const goalWithNoSteps: WorkMapModel = {
  ...workMap,
  goals: [boardwalk, foundation],
  asks: [],
  sources: [sourceOf(boardwalk), sourceOf(foundation)],
};

const tickets: WorkMapGoal = {
  id: 'tickets',
  title: 'Ticket machine',
  doneWhen: 'Every game prints tickets the prize counter accepts.',
  source: { href: `${repo}/milestone/7`, name: 'Open the Ticket machine project on GitHub' },
  steps: [
    {
      n: 1,
      name: 'Ticket rules',
      doneWhen: 'Each game says how many tickets a score earns.',
      items: bulk(300, 40, 'Ticket rule for level', ['done', 'running', 'not_started']),
    },
    {
      n: 2,
      name: 'Printing',
      doneWhen: 'The machine prints and counts tickets.',
      items: bulk(340, 3, 'Print step', ['not_started']),
    },
  ],
};

export const longStep: WorkMapModel = {
  ...workMap,
  goals: [tickets],
  asks: [],
  sources: [sourceOf(tickets)],
};

function unreadable(goal: WorkMapGoal): WorkMapGoal {
  return {
    ...goal,
    steps: goal.steps.map((step) => ({
      ...step,
      items: step.items.map((entry) => ({ ...entry, sessionsReason: 'cannot-match' as const })),
    })),
  };
}

export const sessionsUnreadable: WorkMapModel = {
  ...workMap,
  goals: workMap.goals.map(unreadable),
  sessionGap:
    "Compass couldn't read Codex's session files, so it can't tell which Codex sessions work on these items. Check that the Codex sessions folder is readable, then refresh.",
};
