import type { LaneSessionsReason } from '../src/api/plan';

export const planLimits =
  'Compass cannot detect health information or confidential text typed into these sources.';

export const hostileDiagramBody =
  '<img src="https://diagram-canary.example.test/plan-image" onerror="window.planDiagramRan=true">' +
  '<script>window.planDiagramRan=true</script>' +
  '<a href="javascript:window.planDiagramRan=true">Run diagram</a>';

export const planBoard = {
  sessions: [
    {
      harness: 'codex',
      sid: 'shelf:review',
      project: 'Library pickup',
      title: 'Review the shelf layout',
      state: 'needs_input',
    },
    {
      harness: 'claude',
      sid: 'rota',
      project: 'Library pickup',
      title: 'Check the weekend rota',
      state: 'working',
    },
    // Waiting on you through the harness's own hook, with no ask sent through Compass.
    {
      harness: 'claude',
      sid: 'pytest',
      project: 'Library pickup',
      title: 'Run the shelf checks',
      state: 'needs_input',
      state_detail: 'Approve running the shelf checks',
    },
    {
      harness: 'claude',
      sid: 'labels',
      project: 'Library pickup',
      title: 'Print the shelf labels',
      state: 'needs_input',
    },
  ],
  harnesses: [
    { key: 'codex', label: 'Codex' },
    { key: 'claude', label: 'Claude Code' },
  ],
  ask: true,
  asks: [
    {
      harness: 'codex',
      session_id: 'shelf:review',
      question: 'Please confirm which shelves to keep clear.',
    },
  ],
};

/* What each waiting session says on Plan: the ask it sent, the request its harness published, or a plain
   sentence when neither was published. */
export const planWaiting = [
  [
    'Review the shelf layout',
    'Codex · Library pickup',
    'Please confirm which shelves to keep clear.',
  ],
  ['Run the shelf checks', 'Claude Code · Library pickup', 'Approve running the shelf checks'],
  [
    'Print the shelf labels',
    'Claude Code · Library pickup',
    'The agent is waiting for your input.',
  ],
] as const;

export const refusedPlanSettings = { state: 'refused', reason: 'malformed settings' } as const;
export const unconfiguredPlan = { state: 'not-configured' } as const;

export const readyPlan = {
  state: 'ready',
  trackerRead: null,
  trackerAsksEnabled: false,
  trackerAsks: null,
  trackerAsksFreshForMs: null,
  goals: [
    {
      id: 'pickup',
      title: 'Make library pickup easier',
      doneWhen: 'Readers can collect a reserved book without joining the main queue.',
      lanes: ['shelf', 'weekends', 'signs', 'unpublished', 'shelf'],
      proposal: null,
      date: null,
    },
    {
      id: 'returns',
      title: 'Make after-hours returns easier',
      doneWhen: 'Readers can return books whenever the library is closed.',
      lanes: [],
      proposal: 'Proposed, not merged',
      date: null,
    },
  ],
  lanes: [
    {
      id: 'shelf',
      title: 'Set up the pickup shelf',
      doneWhen: null,
      date: null,
      state: null,
      sessions: ['session:["codex","shelf:review"]', 'session:["codex","missing"]'],
    },
    {
      id: 'weekends',
      title: 'Agree on weekend hours',
      doneWhen: null,
      date: null,
      state: null,
      sessions: null,
    },
    {
      id: 'signs',
      title: 'Put up signs at the entrance',
      doneWhen: null,
      date: null,
      state: null,
      sessions: [],
    },
  ],
  asks: [
    {
      id: 'hours',
      text: 'Should the pickup shelf stay open on Sundays?',
      at: '2026-11-26T13:15:00Z',
      timeLabel: 'from the log',
      source: 'Library plan log',
      lane: { id: 'shelf', title: 'Set up the pickup shelf' },
    },
    {
      id: 'untimed',
      text: 'Who can check the entrance signs?',
      at: null,
      timeLabel: null,
      source: 'Library plan log',
      lane: null,
    },
  ],
  design: [
    {
      title: 'Use the entrance alcove for pickups',
      summary: null,
      decided: true,
      source: 'Library design notes',
      date: { label: 'Changed', at: '2026-11-24' },
    },
  ],
  tracker: [
    {
      title: 'Print labels for the pickup shelf',
      group: 'done',
      source: 'Pickup tracker',
      date: null,
    },
    {
      title: 'Confirm the Saturday rota',
      group: 'Status not recognised',
      source: 'Pickup tracker',
      date: null,
    },
  ],
  inventory: [],
  diagrams: [
    {
      title: 'From the library entrance to the pickup shelf',
      caption: 'From the library entrance to the pickup shelf',
      kind: 'flowchart',
      source: 'Library diagrams',
      date: null,
      linkHosts: ['diagrams.example.org'],
      body: 'flowchart LR\nEntrance --> Shelf',
    },
  ],
  sources: [
    {
      label: 'Library goals',
      kind: 'goals',
      fileLabel: null,
      position: null,
      state: 'ok',
      reason: null,
    },
    {
      label: 'Annex design notes',
      kind: 'decisions',
      fileLabel: null,
      position: null,
      state: 'refused',
      reason: 'private',
    },
    {
      label: 'Pickup tracker',
      kind: 'tracker',
      fileLabel: null,
      position: null,
      state: 'ok',
      reason: null,
    },
    {
      label: 'Library diagrams',
      kind: 'diagrams',
      fileLabel: null,
      position: null,
      state: 'ok',
      reason: null,
    },
  ],
  logRejected: 0,
  limits: planLimits,
} as const;

type WireSource = {
  readonly label: string;
  readonly kind: string;
  readonly fileLabel: string | null;
  readonly position: number | null;
  readonly state: 'ok' | 'refused';
  readonly reason: string | null;
};

function wireSource(
  label: string,
  kind: string,
  { position = null, fileLabel = null, reason = null }: Partial<WireSource> = {},
): WireSource {
  return { label, kind, fileLabel, position, state: reason === null ? 'ok' : 'refused', reason };
}

const briefSlugs = ['deck', 'hull', 'keel', 'lamp', 'mast', 'paint', 'rigging', 'sails'] as const;

/* One repository with three inventory files (the second not committed, the third labelled in the
   settings), a draft branch that does not exist yet, and eight lane briefs, one of them refused. */
export const crowdedSources: readonly WireSource[] = [
  wireSource('Model ship', 'goals'),
  wireSource('Model ship', 'inventory', { position: 1 }),
  wireSource('Model ship', 'inventory', { position: 2, reason: 'not in branch' }),
  wireSource('Model ship', 'inventory', { position: 3, fileLabel: 'Spare parts' }),
  wireSource('Model ship', 'draft goals', { reason: 'branch missing' }),
  wireSource('Model ship', 'draft inventory', { position: 1, reason: 'branch missing' }),
  wireSource('Model ship', 'draft inventory', { position: 2, reason: 'branch missing' }),
  wireSource('Model ship', 'draft inventory', {
    position: 3,
    fileLabel: 'Spare parts',
    reason: 'branch missing',
  }),
  wireSource('Lane briefs', 'lane briefs'),
  ...briefSlugs.map((slug) =>
    wireSource(slug, 'lane brief', slug === 'mast' ? { reason: 'malformed' } : {}),
  ),
  wireSource('Coordination', 'event log'),
];

/* What each Sources row reads, in order, for crowdedSources. */
export const crowdedSourceRows = [
  'Model ship · goalsRead',
  'Model ship · inventory 1Read',
  'Model ship · inventory 2Refused · The file is not on the branch.',
  'Model ship · Spare partsRead',
  'Model ship · draftRefused · The branch is missing.',
  'Item briefs7 read',
  'Item brief · mastRefused · The source did not have the expected format.',
  'CoordinationRead',
] as const;

export function githubPlan(
  state: 'ok' | 'empty' | 'refused' | 'refreshing' | 'retrying' | 'expired',
) {
  const measured = state === 'ok' || state === 'empty';
  const reason = state === 'refused' || state === 'retrying' ? 'signed-out' : state;
  return {
    ...readyPlan,
    goals: measured
      ? [
          {
            id: 'github-milestone',
            title: 'Open the new library',
            doneWhen: null,
            proposal: null,
            lanes: state === 'ok' ? ['github-issue'] : [],
            date: { label: 'Due', at: '2026-12-08' } as const,
          },
        ]
      : [],
    lanes:
      state === 'ok'
        ? [
            {
              id: 'github-issue',
              title: 'Put up the welcome sign',
              doneWhen: null,
              state: 'done' as const,
              date: { label: 'Updated', at: '2026-11-27' } as const,
              sessions: ['session:["codex","shelf:review"]'],
            },
          ]
        : [],
    asks: [],
    trackerAsksEnabled: false,
    trackerAsks: null,
    trackerAsksFreshForMs: null,
    design: [],
    tracker: [],
    inventory: [],
    diagrams: [],
    sources: [
      {
        label: 'GitHub milestone',
        kind: 'github milestone',
        fileLabel: null,
        position: null,
        state,
        reason: measured ? null : reason,
      },
    ],
    trackerRead: measured ? { freshForMs: 30_000, localGoals: [], localLanes: [] } : null,
    logRejected: null,
  } as const;
}

const githubMilestonePlan = githubPlan('ok');
export const githubPlanWithLog = {
  ...githubMilestonePlan,
  asks: readyPlan.asks,
  sources: [...githubMilestonePlan.sources, wireSource('Library plan log', 'event log')],
  logRejected: 0,
};

export function githubAsksPlan(state: 'present' | 'none' | 'not measured') {
  const plan = githubPlan('ok');
  const title = 'Approve the sign lettering';
  return {
    ...plan,
    lanes:
      state === 'present'
        ? plan.lanes.map((lane) => ({ ...lane, title, state: 'not_started' as const }))
        : plan.lanes,
    asks: readyPlan.asks,
    trackerAsksEnabled: true,
    trackerAsksFreshForMs: state === 'not measured' ? null : 30_000,
    trackerAsks:
      state === 'present'
        ? [
            {
              title,
              source: 'GitHub milestone',
              linkHost: 'github.com' as const,
              lane: 'github-issue',
              goals: ['github-milestone'],
              link: 'https://github.com/paper-kite/atlas/issues/21' as string | null,
            },
          ]
        : state === 'none'
          ? []
          : null,
  } as const;
}

export const linearPlan = {
  ...githubPlan('ok'),
  goals: [
    {
      id: 'linear-project-orchard',
      title: 'Survey the orchard',
      doneWhen: null,
      proposal: null,
      lanes: ['linear-issue-plot'],
      date: { label: 'Target', at: '2026-11-06' },
      additionalDates: [
        { label: 'Updated', at: '2026-11-05T12:00:00Z' },
        { label: 'Completed', at: '2026-11-05T16:00:00Z' },
      ],
    },
    {
      id: 'linear-milestone-north',
      title: 'Finish the north plot',
      doneWhen: null,
      proposal: null,
      lanes: ['linear-issue-plot'],
      date: { label: 'Target', at: '2026-11-04' },
      additionalDates: [],
    },
  ],
  lanes: [
    {
      id: 'linear-issue-plot',
      title: 'Map the old apple trees',
      doneWhen: null,
      state: 'done',
      date: { label: 'Updated', at: '2026-11-04T16:00:00Z' },
      additionalDates: [
        { label: 'Due', at: '2026-11-03' },
        { label: 'Completed', at: '2026-11-03T16:00:00Z' },
      ],
      sessions: ['session:["codex","shelf:review"]'],
    },
  ],
  sources: [
    wireSource('Linear project', 'linear project'),
    wireSource('Linear project milestone', 'linear milestone'),
  ],
  trackerRead: { freshForMs: 20_000, localGoals: [], localLanes: [] },
} as const;

export const linearAsksPlan = {
  ...linearPlan,
  lanes: linearPlan.lanes.map((lane) => ({
    ...lane,
    state: 'not_started' as const,
    additionalDates: lane.additionalDates.filter(({ label }) => label !== 'Completed'),
  })),
  trackerAsksEnabled: true,
  trackerAsksFreshForMs: 20_000,
  trackerAsks: [
    {
      title: 'Map the old apple trees',
      source: 'Linear project milestone',
      linkHost: 'linear.app',
      lane: 'linear-issue-plot',
      goals: ['linear-milestone-north', 'linear-project-orchard'],
      link: 'https://linear.app/orchard-labs/issue/ORC-3' as string | null,
    },
  ],
} as const;

const githubAsks = githubAsksPlan('present');
export const mixedTrackerPlan = {
  ...githubAsks,
  goals: [...linearPlan.goals, ...githubAsks.goals],
  lanes: [...linearPlan.lanes, ...githubAsks.lanes],
  sources: [...linearPlan.sources, ...githubAsks.sources],
  trackerRead: {
    ...linearPlan.trackerRead,
    updates: [
      {
        freshForMs: 30_000,
        goals: { remove: linearPlan.goals.map(({ id }) => id), upsert: [] },
        lanes: { remove: linearPlan.lanes.map(({ id }) => id), upsert: [] },
        sources: [
          ...linearPlan.sources.map(
            (source) => ({ ...source, state: 'expired', reason: 'expired' }) as const,
          ),
          ...githubAsks.sources,
        ],
      },
    ],
  },
};

const trackerSource = (
  label: string,
  kind: string,
  link: string | null,
  position: number | null = null,
) => ({ label, kind, fileLabel: null, position, state: 'ok', reason: null, link }) as const;

/* Every tracker source kind with its rebuilt link, beside sources that must stay plain text: a file
   source, a tracker source with no validated address, and one whose link value is hostile. */
export const linkedTrackerPlan = {
  ...githubPlan('ok'),
  goals: [
    {
      id: 'github-milestone',
      title: 'Open the new library',
      doneWhen: null,
      proposal: null,
      lanes: ['github-issue', 'linear-issue', 'hostile-issue'],
      date: null,
    },
  ],
  lanes: [
    {
      id: 'github-issue',
      title: 'Put up the welcome sign',
      doneWhen: null,
      state: 'running',
      date: null,
      // Matched by its checkout's branch: the plan declares no lane folder for it.
      sessions: ['session:["codex","shelf:review"]'],
      sessionsReason: null,
      link: 'https://github.com/paper-kite/atlas/issues/1180',
    },
    {
      id: 'linear-issue',
      title: 'Map the old apple trees',
      doneWhen: null,
      state: 'not_started',
      date: null,
      sessions: [],
      sessionsReason: 'none-found',
      link: 'https://linear.app/orchard-labs/issue/ORC-3',
    },
    {
      id: 'hostile-issue',
      title: 'Check the lending desk',
      doneWhen: null,
      state: 'not_started',
      date: null,
      sessions: null,
      sessionsReason: 'cannot-match',
      link: 'javascript:alert(1)',
    },
  ],
  sources: [
    trackerSource(
      'GitHub milestone',
      'github milestone',
      'https://github.com/paper-kite/atlas/milestone/7',
      1,
    ),
    trackerSource('GitHub milestone', 'github milestone', null, 2),
    trackerSource(
      'GitHub parent issue',
      'github parent-issue',
      'https://github.com/paper-kite/atlas/issues/18',
    ),
    trackerSource(
      'GitHub project',
      'github project',
      'https://github.com/orgs/paper-kite/projects/12',
      1,
    ),
    trackerSource(
      'GitHub project',
      'github project',
      'https://github.com/users/chart-reader/projects/4',
      2,
    ),
    trackerSource(
      'Linear project',
      'linear project',
      'https://linear.app/orchard-labs/project/25fb972bc19d',
      1,
    ),
    trackerSource('Linear project', 'linear project', 'https://github.com.evil.example/x', 2),
    trackerSource(
      'Linear project milestone',
      'linear milestone',
      'https://linear.app/orchard-labs/project/25fb972bc19d',
    ),
    { ...wireSource('Library plan log', 'event log'), link: null },
  ],
} as const;

/* One tracker lane with no session, saying which absence applies. */
export function laneAbsencePlan(
  reason: 'none-found' | 'cannot-match' | 'not-checked',
  state: 'not_started' | 'done' | 'dropped' = 'not_started',
) {
  const plan = githubPlan('ok');
  return {
    ...plan,
    lanes: plan.lanes.map((lane) => ({
      ...lane,
      state,
      sessions: reason === 'none-found' ? [] : null,
      sessionsReason: reason,
    })),
  } as const;
}

/* A Done lane with a partial list beside an open one with no match. */
export function closedBesideOpenPlan() {
  const plan = laneAbsencePlan('none-found');
  return {
    ...plan,
    goals: plan.goals.map((goal) => ({ ...goal, lanes: ['done-lane', ...goal.lanes] })),
    lanes: [
      {
        id: 'done-lane',
        title: 'Hang the old map',
        doneWhen: null,
        state: 'done' as const,
        date: null,
        sessions: ['session:["codex","shelf:review"]'],
        sessionsReason: 'cannot-match' as const,
      },
      ...plan.lanes,
    ],
  } as const;
}

/* A lane the server joined to a session the board's rows do not list yet. */
export function unlistedSessionPlan() {
  const plan = githubPlan('ok');
  return {
    ...plan,
    lanes: plan.lanes.map((lane) => ({
      ...lane,
      state: 'not_started' as const,
      sessions: ['session:["codex","not-on-the-board"]'],
      sessionsReason: null,
    })),
  } as const;
}

export function openAskLanePlan(
  sessionsReason: LaneSessionsReason,
  sessions: readonly string[] | null,
) {
  return {
    ...readyPlan,
    lanes: readyPlan.lanes.map((lane) =>
      lane.id === 'shelf' ? { ...lane, sessions, sessionsReason } : lane,
    ),
  };
}
