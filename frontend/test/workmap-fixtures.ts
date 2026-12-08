import contract from '../../compass/skills/compass/tests/fixtures/work-map/published-plan.json';
import { type PlanGroup, type ReadyPlan, usablePlan } from '../src/api/plan';
import { planBoard } from './plan-fixtures';

const repo = 'https://github.com/example/arcade';

type PublishedItem = ReadyPlan['lanes'][number];
type PublishedGoal = ReadyPlan['goals'][number];
type FixtureItem = PublishedItem & {
  readonly boardSessions: readonly (typeof planBoard.sessions)[number][];
};
type FixtureGoal = Omit<PublishedGoal, 'lanes' | 'steps'> & {
  readonly steps: readonly {
    readonly n: number;
    readonly name: string;
    readonly doneWhen: string | null;
    readonly items: readonly FixtureItem[];
  }[];
};

function session(harness: string, sid: string, title: string, state: string) {
  return { harness, sid, title, state, project: 'Seaside arcade' };
}

function item(
  n: number,
  title: string,
  state: PlanGroup,
  extra: Partial<FixtureItem> = {},
): FixtureItem {
  return {
    id: `arcade:${n}`,
    title,
    state,
    doneWhen: null,
    date: null,
    link: `${repo}/issues/${n}`,
    sessions: [],
    sessionsReason: 'none-found',
    boardSessions: [],
    ...extra,
  };
}

const shell = session('claude', 'shell-layout', 'Build the shared game frame', 'working');
const theme = session('claude', 'theme', 'Seaside theme and buttons', 'working');
const deploy = session('codex', 'deploy', 'Publish the arcade on every merge', 'needs_input');
const flags = session('claude', 'crab-flags', 'Crab Dig flags', 'working');
const words = session('claude', 'word-list', 'Word lists for Sandcastle Words', 'needs_input');
const art = session('codex', 'sand-art', 'Sandcastle art in seven stages', 'quiet');
const scaffold = session('claude', 'scaffold', 'Scaffold the arcade app', 'ended');
const rules = session('codex', 'crab-rules', 'Digging and flood reveal', 'ended');
const zoom = session('claude', 'zoom', 'Zoom check across Crab Dig', 'quiet');

const foundation: FixtureGoal = {
  id: 'foundation',
  title: 'Arcade foundation',
  doneWhen:
    'Anyone can open the arcade, pick a game and play it in a shared frame that works with mouse, touch and keyboard.',
  date: null,
  proposal: null,
  steps: [
    {
      n: 1,
      name: 'Project scaffold',
      doneWhen: 'The app builds, lints, tests and runs in CI.',
      items: [
        item(1, 'Scaffold the app', 'done', { boardSessions: [scaffold] }),
        item(2, 'Add linting and formatting', 'done', { waitsOn: ['arcade:1'] }),
        item(3, 'Set up unit and component tests', 'done', { waitsOn: ['arcade:1'] }),
        item(4, 'Run checks on every pull request', 'done', { waitsOn: ['arcade:2', 'arcade:3'] }),
      ],
    },
    {
      n: 2,
      name: 'App shell',
      doneWhen: 'A home page lists the games and every game opens in the same frame.',
      items: [
        item(5, 'Give every game its own address', 'done', { waitsOn: ['arcade:1'] }),
        item(6, 'List the games on the home page', 'done', { waitsOn: ['arcade:5'] }),
        item(7, 'Build the shared game frame', 'running', {
          waitsOn: ['arcade:5'],
          boardSessions: [shell],
        }),
        item(8, 'Remember sound and motion settings', 'not_started', { waitsOn: ['arcade:7'] }),
      ],
    },
    {
      n: 3,
      name: 'Look and feel',
      doneWhen: 'The arcade has its own look and meets the accessibility baseline.',
      items: [
        item(9, 'Create the seaside theme and buttons', 'running', {
          boardSessions: [theme],
          waitsOn: ['arcade:1'],
        }),
        item(10, 'Set the accessibility baseline', 'not_started', {
          waitsOn: ['arcade:7', 'arcade:9'],
        }),
        item(11, 'Add short sound effects', 'not_started', { waitsOn: ['arcade:8'] }),
      ],
    },
  ],
};

const hosting: FixtureGoal = {
  id: 'hosting',
  title: 'Hosting',
  doneWhen:
    'The arcade is live, every pull request gets a preview, and the demo stays cheap and watched.',
  date: null,
  proposal: null,
  steps: [
    {
      n: 1,
      name: 'Go live',
      doneWhen: 'Every merge publishes the arcade.',
      items: [
        item(14, 'Check the host can build this repository', 'done'),
        item(15, 'Publish the arcade on every merge', 'running', {
          boardSessions: [deploy],
          waitsOn: ['arcade:14', 'arcade:4'],
        }),
        item(16, 'Give each pull request a preview address', 'blocked', {
          waitsOn: ['arcade:15'],
        }),
      ],
    },
    { n: 2, name: 'Keep it cheap', doneWhen: 'Budgets and alarms watch the demo.', items: [] },
  ],
};

const crab: FixtureGoal = {
  id: 'crab',
  title: 'Crab Dig',
  doneWhen:
    'Players can dig a board at three sizes, win or lose kindly, and try to beat their best time.',
  date: null,
  proposal: null,
  steps: [
    {
      n: 1,
      name: 'Game rules',
      doneWhen: 'Board generation, digging and flags as tested rules.',
      items: [
        item(32, 'Make boards where the first dig is always safe', 'done'),
        item(33, 'Dig, count neighbours and reveal empty areas', 'done', {
          boardSessions: [rules],
          waitsOn: ['arcade:32'],
        }),
        item(34, 'Add flags', 'running', { boardSessions: [flags], waitsOn: ['arcade:33'] }),
      ],
    },
    {
      n: 2,
      name: 'Playable',
      doneWhen: 'A playable board with sizes and kind endings.',
      items: [
        item(35, 'Build the sandy grid', 'not_started', { waitsOn: ['arcade:34', 'arcade:7'] }),
        item(36, 'Add a size picker', 'not_started', { waitsOn: ['arcade:35'] }),
        item(37, 'Add gentle win and lose screens', 'not_started', { waitsOn: ['arcade:35'] }),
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
          link: null,
          boardSessions: [zoom],
        },
      ],
    },
  ],
};

const sand: FixtureGoal = {
  id: 'sand',
  title: 'Sandcastle Words',
  doneWhen: 'Players can guess words from friendly lists before the sandcastle washes away.',
  date: null,
  proposal: null,
  steps: [
    {
      n: 1,
      name: 'Game rules',
      doneWhen: 'Guessing rules and reviewed word lists.',
      items: [
        item(49, 'Write the guessing rules', 'done'),
        item(50, 'Create friendly word lists', 'waiting', {
          boardSessions: [words],
          waitsOn: ['arcade:49'],
        }),
      ],
    },
    {
      n: 2,
      name: 'Playable',
      doneWhen: 'Logic, words and art come together in a playable round.',
      items: [
        item(51, 'Draw the sandcastle in seven stages', 'running', { boardSessions: [art] }),
        item(52, 'Build the game screen', 'not_started', {
          waitsOn: ['arcade:49', 'arcade:50', 'arcade:51'],
        }),
        item(55, 'Add a hint button', 'dropped'),
      ],
    },
  ],
};

const fixtureGoals = [foundation, hosting, crab, sand];
const items = fixtureGoals.flatMap((goal) => goal.steps.flatMap((step) => step.items));
export const arcadeBoard = { ...planBoard, sessions: items.flatMap((item) => item.boardSessions) };

const published = usablePlan(contract);
if (published?.state !== 'ready') throw new Error('The Work map fixture must parse as ready.');
export const contractPlan: ReadyPlan = published;

export const arcadePlan: ReadyPlan = {
  ...contractPlan,
  goals: fixtureGoals.map(({ steps, ...goal }) => ({
    ...goal,
    lanes: steps.flatMap((step) => step.items.map((item) => item.id)),
    steps: steps.map((step) => ({ ...step, items: step.items.map((item) => item.id) })),
  })),
  lanes: items.map(({ boardSessions, ...item }) => ({
    ...item,
    sessions: boardSessions.map(({ harness, sid }) => `session:${JSON.stringify([harness, sid])}`),
    sessionsReason: boardSessions.length ? null : (item.sessionsReason ?? null),
  })),
};

export const reviewItem = (id: string, title: string, state: unknown, fields = {}) => ({
  id,
  title,
  state,
  doneWhen: null,
  date: null,
  sessions: [],
  sessionsReason: 'none-found',
  ...fields,
});
export const reviewGoal = (
  lanes: readonly string[],
  title = 'Orbit chart',
  steps: ReadyPlan['goals'][number]['steps'] = [],
) => ({
  id: 'chart',
  title,
  lanes,
  steps,
  doneWhen: null,
  date: null,
  proposal: null,
});
export const reviewSource = (
  kind: string,
  state: ReadyPlan['sources'][number]['state'],
  reason: string | null = null,
) => ({
  label: 'Planetarium',
  kind,
  state,
  reason,
  position: null,
  fileLabel: null,
});

export function largePlan(seed: number) {
  const states = ['done', 'running', 'not_started', null, 'new tracker state'] as const;
  const lanes = [];
  const goals = [];
  const sources = [];
  for (let source = 0; source < 4; source += 1) {
    const project = 'Observatory ' + (source + 1);
    const goalLanes: string[] = [];
    for (let index = 0; index < 200; index += 1) {
      seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
      const number = 8000 + source * 200 + index;
      const id = 'observatory-' + number;
      const title =
        index === 1
          ? 'Calibrate ' + 'InterferometerCalibrationReference'.repeat(6)
          : 'Trace the telescope alignment and record the result for survey ' + number;
      const state =
        index === 0 ? (source % 2 ? 'blocked' : 'waiting') : states[seed % states.length];
      lanes.push(
        reviewItem(id, title, state, {
          link: 'https://github.com/example/observatory/issues/' + number,
        }),
      );
      goalLanes.push(id);
    }
    const steps = Array.from({ length: 10 }, (_, step) => ({
      n: step + 1,
      name: 'Chart sector ' + (step + 1),
      doneWhen: 'The chart is ready to check.',
      items: goalLanes.slice(step * 20 + 1, (step + 1) * 20),
    }));
    const shared = {
      n: 0,
      name: 'Across all steps',
      doneWhen: null,
      items: goalLanes.filter((_, index) => index % 20 === 0),
    };
    if (source > 0) {
      // The same item also appears under Across all steps in each later goal.
      const common = 'observatory-8001';
      goalLanes.push(common);
      shared.items.push(common);
    }
    goals.push({ ...reviewGoal(goalLanes, project, [...steps, shared]), id: project });
    sources.push({ ...reviewSource('github project', 'ok'), label: project, position: source + 1 });
  }
  return {
    ...arcadePlan,
    goals,
    lanes,
    sources,
    asks: [],
    trackerRead: { freshForMs: 30_000, localGoals: [], localLanes: [], updates: [] },
  };
}
