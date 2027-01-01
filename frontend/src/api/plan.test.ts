import publishedPlan from '../../../compass/skills/compass/tests/fixtures/work-map/published-plan.json';
import { describe, expect, it } from 'vitest';
import { linearAsksPlan, linearPlan, mixedTrackerPlan, readyPlan } from '../../test/plan-fixtures';
import { expirePlanReadings, type ReadyPlan, usablePlan } from './plan';
import { eachCase } from '../../test/cases';

it('keeps the ask and drops its expired project goal while the milestone is fresh', () => {
  const [project, milestone] = linearAsksPlan.goals;
  const [projectSource, milestoneSource] = linearAsksPlan.sources;
  const plan = {
    ...linearAsksPlan,
    trackerAsksFreshForMs: 30_000,
    trackerRead: {
      ...linearAsksPlan.trackerRead,
      updates: [
        {
          freshForMs: 30_000,
          goals: { remove: [project.id], upsert: [] },
          lanes: { remove: [], upsert: [] },
          sources: [{ ...projectSource, state: 'expired', reason: 'expired' }, milestoneSource],
        },
      ],
    },
  } as const;

  expect(expirePlanReadings(plan, 19_999)).toBe(plan);
  const expired = expirePlanReadings(plan, 20_000);
  expect(expired.goals).toEqual([milestone]);
  expect(expired.trackerAsks).toEqual([
    { ...linearAsksPlan.trackerAsks[0], goals: [milestone.id] },
  ]);
  expect(expired.trackerAsksFreshForMs).toBe(30_000);
  expect(expirePlanReadings(expired, 30_000).trackerAsks).toBeNull();
});

describe('tracker links', () => {
  const lane = linearPlan.lanes[0];
  const source = linearPlan.sources[0];
  const withLinks = (link: unknown, reason: unknown) =>
    usablePlan({
      ...linearPlan,
      lanes: [{ ...lane, link, sessions: [], sessionsReason: reason }],
      sources: [{ ...source, link }, linearPlan.sources[1]],
    }) as ReadyPlan;

  it('keeps an https link on github.com or linear.app exactly as published', () => {
    for (const link of [
      'https://github.com/paper-kite/atlas/issues/1180',
      'https://github.com/orgs/paper-kite/projects/12',
      'https://linear.app/orchard-labs/issue/ORC-3',
      'https://linear.app/orchard-labs/project/25fb972bc19d',
    ]) {
      const plan = withLinks(link, 'none-found');
      expect(plan.lanes[0]?.link).toBe(link);
      expect(plan.sources[0]?.link).toBe(link);
    }
  });

  it('turns a hostile or off-host link into no link and keeps the row', () => {
    for (const link of [
      'javascript:alert(1)',
      'data:text/html,<script>alert(1)</script>',
      'http://github.com/paper-kite/atlas/issues/1',
      'https://github.com.evil.example/paper-kite/atlas',
      'https://evil.example/github.com',
      'https://user@github.com/paper-kite/atlas',
      'https://user:pass@linear.app/orchard-labs/issue/ORC-3',
      'https://github.com:8443/paper-kite/atlas',
      'https:\\\\github.com\\paper-kite',
      'https://github.com\\@evil.example/x',
      'https://GITHUB.COM/paper-kite/atlas',
      'https://github.com/paper-kite/atlas?next=https://evil.example',
      'https://github.com/paper-kite/atlas#x',
      ' https://github.com/paper-kite/atlas',
      '//github.com/paper-kite/atlas',
      'https://xn--github-xyz.com/a',
      `https://github.com/${'a'.repeat(600)}`,
      42,
      {},
      undefined,
    ]) {
      const plan = withLinks(link, 'none-found');
      expect(plan.lanes).toHaveLength(1);
      expect(plan.lanes[0]?.link).toBeNull();
      expect(plan.sources).toHaveLength(2);
      expect(plan.sources[0]?.link).toBeNull();
    }
  });

  describe('on a tracker ask', () => {
    const [ask] = linearAsksPlan.trackerAsks;
    const withAskLink = (link: unknown) =>
      usablePlan({ ...linearAsksPlan, trackerAsks: [{ ...ask, link }] }) as ReadyPlan;

    it('keeps an issue address exactly as published', () => {
      const link = 'https://linear.app/orchard-labs/issue/ORC-3';
      expect(withAskLink(link).trackerAsks?.[0]?.link).toBe(link);
    });

    it('turns a hostile, off-host or absent address into null without losing the measurement', () => {
      for (const link of [
        'javascript:alert(1)',
        'http://github.com/paper-kite/atlas/issues/1',
        'https://github.com.evil.example/paper-kite/atlas/issues/1',
        'https://user@github.com/paper-kite/atlas/issues/1',
        'https://github.com:8443/paper-kite/atlas/issues/1',
        'https://github.com/paper-kite/atlas/issues/1?next=x',
        42,
        undefined,
      ]) {
        const plan = withAskLink(link);
        expect(plan.trackerAsks).toHaveLength(1);
        expect(plan.trackerAsks?.[0]?.link).toBeNull();
        expect(plan.trackerAsks?.[0]?.title).toBe(ask.title);
      }
    });
  });

  it('reads a closed set of session absences and nothing else', () => {
    for (const reason of ['none-found', 'cannot-match', 'not-checked'] as const) {
      expect(withLinks(null, reason).lanes[0]?.sessionsReason).toBe(reason);
    }
    for (const reason of ['nobody', 7, undefined, null]) {
      expect(withLinks(null, reason).lanes[0]?.sessionsReason).toBeNull();
    }
  });

  it('cleans links inside pending tracker updates too', () => {
    const plan = usablePlan({
      ...mixedTrackerPlan,
      trackerRead: {
        ...mixedTrackerPlan.trackerRead,
        localLanes: [{ ...lane, link: 'javascript:alert(1)' }],
        localSources: [{ ...source, link: 'http://linear.app/x' }],
        updates: mixedTrackerPlan.trackerRead.updates.map((update) => ({
          ...update,
          lanes: { remove: [], upsert: [{ ...lane, link: 'https://evil.example/' }] },
          sources: update.sources.map((row) => ({ ...row, link: 'data:,x' })),
        })),
      },
    }) as ReadyPlan;
    const read = plan.trackerRead;
    expect(read?.localLanes[0]?.link).toBeNull();
    expect(read?.localSources?.[0]?.link).toBeNull();
    expect(read?.updates?.[0]?.lanes.upsert[0]?.link).toBeNull();
    expect(read?.updates?.[0]?.sources.every((row) => row.link === null)).toBe(true);
  });
});

describe('Work map contract', () => {
  it('lets the reader keep three ordered steps, whole-goal work and a goal with no steps', () => {
    const parsed = usablePlan(JSON.parse(JSON.stringify(publishedPlan)));
    expect(parsed).toEqual(publishedPlan);
    expect(usablePlan(JSON.parse(JSON.stringify(parsed)))).toEqual(parsed);
  });

  it('lets the reader use the same Plan without any Work map fields', () => {
    const parsed = usablePlan(readyPlan) as ReadyPlan;
    const [goal] = parsed.goals;
    const [lane] = parsed.lanes;
    expect(goal).not.toHaveProperty('steps');
    expect(lane).not.toHaveProperty('step');
    expect(parsed.goals.map((row) => row.lanes)).toEqual(readyPlan.goals.map((row) => row.lanes));
  });

  it(
    'keeps the reader’s published item, session and ask details',
    eachCase(
      [
        ['decision', null, 'Waiting for the paper model'],
        ['review', 'Label Mars on the paper model', null],
      ],
      (kind, summary, reason) => {
        const details = {
          waitsOn: ['draw-orbits'],
          summary,
          checklist: [{ text: 'Label Mars', checked: false }],
          reason,
          step: 0,
          sessions: ['codex:sky', { key: 'codex:chart', linkedBy: 'Its branch names the issue.' }],
        };
        const logAsk = { ...readyPlan.asks[0], kind: 'reply', itemId: 'large-print' };
        const trackerAsk = {
          ...linearAsksPlan.trackerAsks[0],
          kind,
          itemId: 'large-print',
        };
        const parsed = usablePlan({
          ...linearAsksPlan,
          lanes: [{ ...linearAsksPlan.lanes[0], ...details }],
          asks: [logAsk],
          trackerAsks: [trackerAsk],
        }) as ReadyPlan;
        expect(parsed.lanes[0]).toMatchObject(details);
        expect(parsed.asks).toEqual([logAsk]);
        expect(parsed.trackerAsks).toEqual([trackerAsk]);
      },
    ),
  );

  const [firstShow, secondShow] = publishedPlan.goals;
  if (!firstShow || !secondShow) throw new Error('Expected two goals');
  const [chart, cards, rehearsal, across] = firstShow.steps;
  if (!chart || !cards || !rehearsal || !across) throw new Error('Expected four groups');
  const whole = { ...chart, items: firstShow.lanes };

  it(
    'lets the reader keep the flat goal when the goal tree is unusable',
    eachCase(
      [
        ['non-array steps', {}],
        ['non-object step', [null]],
        ['non-array items', [{ ...whole, items: {} }]],
        ['missing name', [{ ...whole, name: 3 }]],
        ['invalid completion condition', [{ ...whole, doneWhen: false }]],
        ['invalid item ID', [{ ...whole, items: [...whole.items, 1] }]],
        ['unlisted item', [{ ...whole, items: [...whole.items, 'unlisted'] }]],
        ['repeated placement', [chart, cards, rehearsal, { ...across, items: whole.items }]],
        ['partial placement', [chart]],
        ['only step 0', [{ ...whole, n: 0 }]],
        ['step 0 first', [across, chart, cards, rehearsal]],
        ['step 0 in the middle', [chart, across, cards, rehearsal]],
        ['duplicate number', [chart, { ...cards, n: chart.n }, rehearsal, across]],
        ['negative number', [{ ...whole, n: -1 }]],
        ['unsafe number', [{ ...whole, n: Number.MAX_SAFE_INTEGER + 1 }]],
      ],
      (_case, steps) => {
        const flat = { ...firstShow, steps: [], stepsReason: 'unverified' };
        const base = { ...publishedPlan, goals: [flat, secondShow] };
        expect(usablePlan({ ...base, goals: [{ ...firstShow, steps }, secondShow] })).toEqual(
          usablePlan(base),
        );
      },
    ),
  );

  it('keeps the reader’s other items when a placed item has no published row', () => {
    const lanes = publishedPlan.lanes.filter((lane) => lane.id !== 'large-print');
    const parsed = usablePlan({ ...publishedPlan, lanes }) as ReadyPlan;
    expect(parsed.goals).toEqual([
      { ...firstShow, steps: [], stepsReason: 'unverified' },
      secondShow,
    ]);
    expect(parsed.lanes).toEqual(lanes);
  });

  it('lets the reader keep a valid upsert until a later deadline removes a placed item', () => {
    const localLanes = publishedPlan.lanes.filter((lane) => lane.id !== 'large-print');
    const renamed = { ...firstShow, title: 'Rehearsal show' };
    const flat = { ...firstShow, steps: [], stepsReason: 'unverified' };
    const delta = { remove: [], upsert: [] };
    const parsed = usablePlan({
      ...publishedPlan,
      trackerRead: {
        freshForMs: 1,
        localGoals: [firstShow, secondShow],
        localLanes,
        updates: [
          { freshForMs: 2, goals: { ...delta, upsert: [renamed] }, lanes: delta, sources: [] },
          {
            freshForMs: 3,
            goals: delta,
            lanes: { ...delta, remove: ['large-print'] },
            sources: [],
          },
        ],
      },
    }) as ReadyPlan;
    expect(parsed.goals).toEqual([firstShow, secondShow]);
    expect(parsed.trackerRead?.localGoals).toEqual([flat, secondShow]);
    expect(expirePlanReadings(parsed, 1).goals).toEqual([renamed, secondShow]);
    const partial = expirePlanReadings(parsed, 2);
    expect(partial.goals).toEqual([
      { ...renamed, steps: [], stepsReason: 'unverified' },
      secondShow,
    ]);
    expect(partial.lanes).toEqual(localLanes);
    const local = expirePlanReadings(parsed, 3);
    expect(local.goals).toEqual([flat, secondShow]);
    expect(local.lanes).toEqual(localLanes);
  });

  it(
    'lets the reader keep the item when one of its fields is malformed',
    eachCase(
      [
        ['waitsOn', ['draw-orbits', 1]],
        ['summary', {}],
        ['checklist', [{ text: 'Label Mars', checked: 'no' }]],
        ['checklist', [{ text: 1, checked: false }]],
        ['checklist', { text: 'Label Mars', checked: false }],
        ['checklist', [null]],
        ['reason', []],
        ['step', 1.5],
      ],
      (field, value) => {
        const [lane, ...rest] = publishedPlan.lanes;
        expect(
          usablePlan({ ...publishedPlan, lanes: [{ ...lane, [field]: value }, ...rest] }),
        ).toEqual(usablePlan(publishedPlan));
      },
    ),
  );

  it(
    'lets the reader keep either kind of ask when one is malformed',
    eachCase(
      [
        ['kind', 'approval'],
        ['itemId', 3],
      ],
      (field, value) => {
        const logAsk = readyPlan.asks[0];
        const trackerAsk = linearAsksPlan.trackerAsks[0];
        const base = { ...linearAsksPlan, asks: [logAsk] };
        expect(
          usablePlan({
            ...base,
            asks: [{ ...logAsk, [field]: value }],
            trackerAsks: [{ ...trackerAsk, [field]: value }],
          }),
        ).toEqual(usablePlan(base));
      },
    ),
  );

  it('keeps the reader’s other goal when one goal has non-array membership', () => {
    const parsed = usablePlan({
      ...publishedPlan,
      goals: [{ ...firstShow, lanes: {} }, secondShow],
    }) as ReadyPlan;
    expect(parsed.goals).toEqual([secondShow]);
    expect(parsed.lanes).toEqual(publishedPlan.lanes);
  });

  it('keeps the reader’s valid lane when a different session reference has a non-string key', () => {
    const [lane, ...rest] = publishedPlan.lanes;
    const parsed = usablePlan({
      ...publishedPlan,
      lanes: [
        { ...lane, sessions: [{ key: 17, linkedBy: 'Its branch names the issue.' }] },
        ...rest,
      ],
    }) as ReadyPlan;
    expect(parsed.lanes).toEqual(rest);
    expect(parsed.goals).toEqual([
      { ...firstShow, steps: [], stepsReason: 'unverified' },
      secondShow,
    ]);
  });

  it('lets the reader keep session keys when a link explanation is malformed', () => {
    const [lane, ...rest] = publishedPlan.lanes;
    const base = {
      ...publishedPlan,
      lanes: [{ ...lane, sessions: [{ key: 'codex:chart' }, 'codex:sky'] }, ...rest],
    };
    const input = {
      ...publishedPlan,
      lanes: [
        { ...lane, sessions: [{ key: 'codex:chart', linkedBy: ['a branch'] }, 'codex:sky'] },
        ...rest,
      ],
    };
    expect(usablePlan(input)).toEqual(usablePlan(base));
    expect((usablePlan(input) as ReadyPlan).lanes[0]?.sessions).toEqual(base.lanes[0]?.sessions);
  });

  it('lets the reader keep local and refreshed tracker rows with malformed Work map fields', () => {
    const [goal] = publishedPlan.goals;
    const [lane] = publishedPlan.lanes;
    const base = {
      ...linearPlan,
      trackerRead: {
        ...linearPlan.trackerRead,
        localGoals: [goal],
        localLanes: [lane],
        updates: [
          {
            freshForMs: 30_000,
            goals: { remove: [], upsert: [goal] },
            lanes: { remove: [], upsert: [lane] },
            sources: [],
          },
        ],
      },
    };
    if (!goal) throw new Error('Expected the first show goal');
    const flat = { ...goal, steps: [], stepsReason: 'unverified' };
    const brokenGoal = { ...flat, steps: {} };
    const brokenLane = { ...lane, reason: false };
    const input = usablePlan({
      ...base,
      trackerRead: {
        ...base.trackerRead,
        localGoals: [brokenGoal],
        localLanes: [brokenLane],
        updates: [
          {
            freshForMs: 30_000,
            goals: { remove: [], upsert: [brokenGoal] },
            lanes: { remove: [], upsert: [brokenLane] },
            sources: [],
          },
        ],
      },
    }) as ReadyPlan;
    expect(input.trackerRead?.localGoals).toEqual([flat]);
    expect(input.trackerRead?.localLanes).toEqual([lane]);
    expect(expirePlanReadings(input, 20_000).goals).toContainEqual(flat);
    expect(expirePlanReadings(input, 20_000).lanes).toContainEqual(lane);
  });
});

it('keeps readable checklist text and drops entries left blank by cleaning', () => {
  const plan = usablePlan({
    ...readyPlan,
    lanes: [
      {
        ...readyPlan.lanes[0],
        checklist: [
          { text: '   ', checked: true },
          { text: '\u0000\u0007\u001B\u007F\u0085', checked: true },
          {
            text: 'FIRST\u202ASECOND\u202B\u202C\u202D\u202E \u2066\u2067שלום\u2068\u2069',
            checked: true,
          },
          { text: 'العربية', checked: false },
        ],
      },
    ],
  });
  expect(plan?.state === 'ready' && plan.lanes[0]?.checklist).toEqual([
    { text: 'FIRSTSECOND שלום', checked: true },
    { text: 'العربية', checked: false },
  ]);
});

it('keeps a canonical GitHub file address for the reader', () => {
  const href = 'https://github.com/paper-kite/atlas/blob/main/docs/plan.md';
  const plan = usablePlan({
    ...readyPlan,
    lanes: [{ ...readyPlan.lanes[0], planFile: { href } }],
  });
  expect(plan?.state === 'ready' && plan.lanes[0]?.planFile).toEqual({ href });
});

it(
  'keeps the item without a plan-file link when its address is unusable',
  eachCase(
    [
      ['a query', 'https://github.com/paper-kite/atlas/blob/main/docs/plan.md?plain=1'],
      ['a fragment', 'https://github.com/paper-kite/atlas/blob/main/docs/plan.md#plan'],
      ['excessive length', `https://github.com/paper-kite/atlas/blob/main/${'x'.repeat(512)}.md`],
      ['a GitHub issue', 'https://github.com/paper-kite/atlas/issues/12'],
      ['a Linear URL', 'https://linear.app/paper-kite/issue/ATLAS-12'],
    ],
    (_, href) => {
      const plan = usablePlan({
        ...readyPlan,
        lanes: [{ ...readyPlan.lanes[0], planFile: { href } }],
      });
      expect(plan?.state).toBe('ready');
      expect(plan?.state === 'ready' && plan.lanes[0]).toMatchObject({
        title: readyPlan.lanes[0].title,
      });
      expect(plan?.state === 'ready' && plan.lanes[0]?.planFile).toBeUndefined();
    },
  ),
);

describe('Work map coverage fields', () => {
  const capped = (itemCap: unknown, unreadSessionStores: unknown) =>
    usablePlan({
      ...linearPlan,
      goals: [{ ...linearPlan.goals[0], itemCap }, ...linearPlan.goals.slice(1)],
      sources: [{ ...linearPlan.sources[0], itemCap }, ...linearPlan.sources.slice(1)],
      unreadSessionStores,
    }) as ReadyPlan;

  it('keeps a positive item cap and each known session store once', () => {
    const plan = capped(200, ['codex', 'omp', 'codex']);
    expect(plan.goals[0]?.itemCap).toBe(200);
    expect(plan.sources[0]?.itemCap).toBe(200);
    expect(plan.unreadSessionStores).toEqual(['codex', 'omp']);
  });

  it('keeps Kilo Code among the session stores it says went unread', () => {
    expect(capped(200, ['kilo']).unreadSessionStores).toEqual(['kilo']);
  });

  it('keeps Kimi Code among the session stores it says went unread', () => {
    expect(capped(200, ['kimi']).unreadSessionStores).toEqual(['kimi']);
  });

  it('keeps Qwen Code among the session stores it says went unread', () => {
    expect(capped(200, ['qwen']).unreadSessionStores).toEqual(['qwen']);
  });

  it(
    'omits a malformed cap and refuses unknown session store tokens',
    eachCase([0, -1, 1.5, Number.MAX_SAFE_INTEGER + 1, '200', {}, null], (itemCap) => {
      const plan = capped(itemCap, ['codex', '/a/private/path', 'https://example.com', {}]);
      expect(plan.goals[0]).not.toHaveProperty('itemCap');
      expect(plan.sources[0]).not.toHaveProperty('itemCap');
      expect(plan.unreadSessionStores).toEqual(['codex']);
      expect(capped(itemCap, 'codex').unreadSessionStores).toEqual([]);
    }),
  );
});

it('keeps measured stepless goals and withdraws that claim for invalid or legacy placements', () => {
  const [goal] = publishedPlan.goals;
  const steps = [{ n: 1, name: 'Charts', doneWhen: null, items: ['missing'] }];
  const read = usablePlan({
    ...publishedPlan,
    goals: [
      { ...goal, id: 'measured', steps: [], stepsReason: 'no-steps' },
      { ...goal, id: 'unverified', steps: [], stepsReason: 'unverified' },
      { ...goal, id: 'malformed', steps: [], stepsReason: '/tmp/step-canary' },
      { ...goal, id: 'legacy', steps: [] },
      { ...goal, id: 'invalid', steps, stepsReason: 'no-steps' },
      {
        ...goal,
        id: 'missing',
        lanes: ['gone'],
        steps: [{ ...steps[0], items: ['gone'] }],
        stepsReason: 'no-steps',
      },
    ],
  }) as ReadyPlan;
  expect(read.goals.map(({ stepsReason }) => stepsReason)).toEqual([
    'no-steps',
    'unverified',
    undefined,
    undefined,
    'unverified',
    'unverified',
  ]);
  expect(read.goals.every((row) => row.steps?.length === 0)).toBe(true);
});

it('admits a source cap only for a retained tracker read', () => {
  const source = { ...linearPlan.sources[0], itemCap: 200 };
  const plan = usablePlan({
    ...linearPlan,
    sources: [
      { ...source, kind: 'goals', state: 'ok' },
      { ...source, state: 'refused' },
      { ...source, state: 'ok' },
      { ...source, state: 'empty' },
    ],
  }) as ReadyPlan;
  expect(plan.sources.map(({ itemCap }) => itemCap)).toEqual([undefined, undefined, 200, 200]);
});

it('withdraws the source cap on expiry when an older payload omits localSources', () => {
  const plan = usablePlan({
    ...linearPlan,
    sources: [{ ...linearPlan.sources[0], itemCap: 200 }],
    trackerRead: { freshForMs: 1000, localGoals: [], localLanes: [] },
  }) as ReadyPlan;
  expect(expirePlanReadings(plan, 999).sources[0]?.itemCap).toBe(200);
  const expired = expirePlanReadings(plan, 1000);
  expect(expired.sources[0]).toMatchObject({ state: 'expired', reason: 'expired' });
  expect(expired.sources[0]).not.toHaveProperty('itemCap');
});
