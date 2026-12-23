import { pageView } from './terminalParity.view.test.helper';
import { describe, expect, it } from 'vitest';
import { CONSISTENT, DEPARTURE } from './sentences';
import { checkScan, toolReportParts, workList } from './workList';
import { citedKind, citedLine, entryKind, verdictLine } from './result';
import { evidenceRows } from './level';
import { clock, durationSince } from '../observed';
import { checkSupports, criterion } from './shape';
import type { WorkEntry } from '../intent/work';

/* A created pull request or a launched skill shows something done and has no result to fail: the page's
   shape contract lets a reading cite either as consistent inside the window and as nothing else, the same as
   `reading_rules.check_supports`
   ([DEC-23](../../../docs/design-reading-a-session.md#amended-2026-10-23-owner-pr-and-skill-facts)). */
const entry = (subject: string, at: unknown): WorkEntry =>
  ({
    id: 'e1',
    type: 'tool_report',
    subject,
    at,
    resultAt: null,
    summary: 'example-org/example-repo#7',
    source: 'Claude Bash call result',
  }) as unknown as WorkEntry;

describe('a pull request or skill entry in the shape contract', () => {
  it.each(['pr', 'skill'])('carries a consistent inside the window (%s)', (subject) => {
    expect(checkSupports(entry(subject, 150), CONSISTENT, 100)).toBe(true);
    expect(checkSupports(entry(subject, 150), CONSISTENT, null)).toBe(true);
  });

  it.each(['pr', 'skill'])(
    'carries no departure and nothing outside the window (%s)',
    (subject) => {
      expect(checkSupports(entry(subject, 150), DEPARTURE, 100)).toBe(false);
      expect(checkSupports(entry(subject, 50), CONSISTENT, 100)).toBe(false);
      expect(checkSupports(entry(subject, null), CONSISTENT, 100)).toBe(false);
      expect(checkSupports(entry(subject, 0), CONSISTENT, null)).toBe(false);
    },
  );
});

it('shows a finished helper only from its return, without a write or check', () => {
  const helper = { ...entry('helper', 50), resultAt: 120 };
  expect(checkSupports(helper, CONSISTENT, 100)).toBe(false);
  expect(checkSupports({ ...helper, type: 'agent_message' }, CONSISTENT, 100)).toBe(false);
  expect(checkSupports(helper, CONSISTENT, 121)).toBe(false);
  expect(checkSupports(helper, DEPARTURE, 100)).toBe(false);
  expect(checkSupports(entry('helper', 50), CONSISTENT, 10)).toBe(false);
  expect(entryKind(helper)).toBe('Helper finished');
  expect(citedKind(helper)).toBe('Helper finished');
  expect(citedLine(helper)).toBe('Helper finished: example-org/example-repo#7');
  expect(toolReportParts(helper)).toMatchObject({ type: 'helper finished', check: null });
  expect(checkScan({ helpers_finished: 2 })).toContain('2 helpers finished');
});

it('shows a reader the helper only when the focused view rechecked this citation', () => {
  const helper = { ...entry('helper', 50), resultAt: 120, summary: 'The helper ran.', work: false };
  const line = (ids: string[]) =>
    criterion(
      'line_1',
      'Line 1',
      'Review src/a.py',
      { result: CONSISTENT, cites: ['e1'] },
      [helper],
      '',
      false,
      100,
      'mid-flight',
      null,
      ids,
    );
  expect(line(['e1']).result).toBe(CONSISTENT);
  expect(line([]).result).not.toBe(CONSISTENT);
  expect(JSON.stringify(line(['e1']))).not.toContain('PRIVATE');
});

it('labels the return time in cited evidence and the Work list', () => {
  const helper = { ...entry('helper', 3600), resultAt: 7200 };
  const byId = new Map([['e1', helper]]);
  const [row] = evidenceRows(['e1'], new Map([['e1', '1']]), byId);
  expect(row?.shown.head).toBe(`#1 · Helper finished · ${clock(7200)}`);
  expect(row?.at).toContain('02:00:00 UTC');
  const work = workList({
    session: {},
    payload: {},
    source: { state: 'read', entries: [helper] },
    annotation: null,
    draft: null,
    cited: new Set(),
    generated: 7260,
  });
  expect(work.rows[0]?.at).toBe(`${durationSince(7260, 7200)} ago`);
  expect(
    verdictLine({
      byId,
      level: '',
      midFlight: false,
      answer: { kind: 'departures', count: 1, departures: [{ citedIds: ['e1'] }] } as never,
    }),
  ).toContain(`a helper finishing at ${clock(7200)}`);
});

it('shows the reader only a helper returned within the saved reading on that line', () => {
  const who = { harness: 'claude', sid: 's' };
  const clause = 'Edit src/a.py';
  const line = { clause, result: CONSISTENT, cites: ['h'], why: '', detail: '' };
  const reading = {
    revision_read: 1,
    read_at: 150,
    scope: 'mid-flight',
    criteria: { line_1: line },
  };
  const session = {
    ...who,
    annotation_revision: 1,
    annotation_goal: 'Work',
    annotation_line_1: clause,
    annotation_assessment: reading,
  };
  const payload = {
    generated: 1,
    annotate: true,
    reading_routes: { claude: { provider: 'claude', destination: 'test' } },
  };
  const replay = { ...who, revision: 1, read_at: 150, lines: [{ ...line, key: 'line_1' }] };
  const cites = (result_at: number, over = {}) => {
    const context = {
      semantic: {
        facts: [
          {
            type: 'tool_report',
            subject: 'helper',
            summary: 'The helper ran.',
            evidence: { source: 'Claude helper launch and return' },
            source_session: who,
            at: 110,
            result_at,
            fact_id: 'h',
          },
        ],
      },
      sources: { work: { drift_views: [{ ...replay, ...over }] } },
    };
    return (pageView({ session, payload, context } as never) as { lines: { cites: string[] }[] })
      .lines[1]?.cites;
  };
  expect(cites(150)).toEqual(['h']);
  expect(cites(151)).toEqual([]);
  for (const over of [
    { revision: 2 },
    { read_at: 149 },
    { lines: [{ ...line, key: 'line_1', clause: 'Other' }] },
  ])
    expect(cites(150, over)).toEqual([]);
});
