import { describe, expect, it } from 'vitest';
import { linearAsksPlan, linearPlan, mixedTrackerPlan } from '../../test/plan-fixtures';
import { expirePlanReadings, type ReadyPlan, usablePlan } from './plan';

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
