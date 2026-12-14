import { describe, expect, it } from 'vitest';
import { check, contextRoute, fact, mountDrift, textOf } from './testing';

/* An earlier level read on another day names that day, on the card and in the session header, so a check read
   days ago never reads as today's (the `datedClock` rule, review 2026-10-20). */
const NOW = Math.floor(Date.now() / 1000);
const READ = NOW - 3 * 86400;
const ASSESSMENT = {
  revision_read: 3,
  revision_read_at: READ - 10,
  window_start: READ - 900,
  read_at: READ,
  evidence_through: READ,
  goal_source: 'typed',
  scope: 'last-turn',
  scope_text: 'Read up to its last turn.',
  stamp: 'model · m',
  cutoff: 'Evidence read to its end.',
  coverage: {
    tail_truncated: false,
    tail_start: null,
    unlisted: 0,
    unread_checks: 0,
    goal_source: 'typed',
  },
  criteria: {
    goal: {
      result: 'departure',
      cites: ['c1'],
      detail: 'It stopped running the tests.',
      clause: 'Ship the queue',
    },
    line_1: {
      result: 'consistent with the evidence read',
      cites: ['c2'],
      detail: '',
      clause: 'Tests pass',
    },
  },
};
const FACTS = [
  check('c1', READ - 500, 'failed', { result_source: 'failed flag', summary: 'pytest -q' }),
  check('c2', READ - 400, 'passed'),
  fact('m9', NOW - 60, { type: 'agent_message', by: 'agent' }),
];
const ROW = {
  harness: 'claude',
  sid: 's1',
  revision_read: 3,
  read_at: READ,
  computed_at: READ,
  level: 'medium',
  reasons: [],
  cites: ['c1'],
};

function day(stamp: number): string {
  const d = new Date(stamp * 1000);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

describe('an earlier level read on another day', () => {
  it('a reader sees the day an earlier level was read when it was not today', async () => {
    const page = mountDrift({
      session: {
        annotation_assessment: ASSESSMENT,
        annotation_window_start: READ - 900,
        annotation_reading_count: 1,
        turn_end_at: READ - 10,
      },
      payload: { generated: NOW },
      facts: FACTS,
      routes: { '/api/project-context': contextRoute(FACTS, { analysis_levels: [ROW] }) },
    });
    await page.settle();
    await page.settle();
    expect(textOf('[data-next-session-earlier-level]')).toContain(`read ${day(READ)} `);
    expect(textOf('[data-next-earlier-level]')).toContain(`read ${day(READ)} `);
  });
});
