import { describe, expect, it } from 'vitest';
import { activityRow } from './activity.test.helper';
import { arrivedLine, resultStale } from './result';
import { workMix } from './workList';
import type { Shape } from './shape';
import type { WorkEntry } from '../intent/work';

/* The server marks the agent's facts inside a turn the reader's typed Compass command opened (`compass_turn`).
   A reading never read them, so a reading is not stale for them and "arrived since" does not count them. */
const SHAPE = { revisionRead: null } as unknown as Shape;
const RAW = { read_at: 1000, evidence_through: 1000 };
const ANNOTATION = { revision: 1, at: 900, assessment: { read_at: 1000 } };

const after = (extra: Partial<WorkEntry>): WorkEntry =>
  activityRow(1, { at: 1100, ...extra }).entry;
const message = (extra: Partial<WorkEntry> = {}): WorkEntry =>
  after({ type: 'agent_message', subject: '', summary: 'Compass printed this', ...extra });

describe('a Compass turn after a reading', () => {
  it('shows a failure as new only when it arrives after the scan', () => {
    const pending = after({ at: 15, resultAt: null, result: 'not-recorded' });
    const failure = { ...pending, result: 'failed', resultAt: 3705 };
    for (const raw of [
      { read_at: 3600, evidence_through: 15, snapshot_through: 20 },
      { read_at: 3600, evidence_through: 15 },
      { read_at: 3600 },
    ]) {
      const reply = raw.snapshot_through ? [message({ at: 20 })] : [];
      expect(resultStale(SHAPE, raw, null, [...reply, pending])).toBeNull();
      expect(
        resultStale(SHAPE, { ...raw, evidence_through: 25 }, null, [
          ...reply,
          { ...failure, resultAt: 25 },
        ]),
      ).toBeNull();
      expect(resultStale(SHAPE, raw, null, [...reply, failure])?.kind).toBe('work');
    }
  });

  it('shows the reader only work after the bounded snapshot as new', () => {
    const raw = { ...RAW, snapshot_through: 1100 };
    expect(resultStale(SHAPE, raw, ANNOTATION, [message()])).toBeNull();
    expect(resultStale(SHAPE, raw, ANNOTATION, [message({ at: 1101 })])?.kind).toBe('work');
  });

  it('is new work when the agent did it', () => {
    expect(resultStale(SHAPE, RAW, ANNOTATION, [message()])?.head).toBe(
      'New work since this analysis.',
    );
    expect(arrivedLine(ANNOTATION, [message()])).toBe('1 message arrived since this analysis.');
  });

  it('is not new work when the server marked it as Compass’s turn', () => {
    const marked = [message({ compassTurn: true }), after({ compassTurn: true })];
    expect(resultStale(SHAPE, RAW, ANNOTATION, marked)).toBeNull();
    expect(arrivedLine(ANNOTATION, marked)).toBe('');
  });

  it('still counts the work the agent did beside it', () => {
    const entries = [message({ compassTurn: true }), after({ id: 'c2', at: 1200 })];
    expect(resultStale(SHAPE, RAW, ANNOTATION, entries)?.kind).toBe('work');
    expect(arrivedLine(ANNOTATION, entries)).toBe('1 check arrived since this analysis.');
  });
});

describe('the Activity log summary line', () => {
  it('counts the marked entries as Compass’s answer, from the same entries it counts', () => {
    const entries = [
      message(),
      message({ id: 'm2', compassTurn: true }),
      after({ id: 'c2', compassTurn: true }),
    ];
    expect(workMix(entries)).toBe(
      '3 entries · 1 message the agent wrote · 2 marked as Compass’s answer · 0 observed of what it did.',
    );
  });
});
