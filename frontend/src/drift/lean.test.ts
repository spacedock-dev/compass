import { describe, expect, it } from 'vitest';
import { annotationOf } from '../intent/annotation';
import { steerOffer } from './correction';
import { analysisShown } from './level';
import { driftAnswer, leanLine, leanSummary, resultState, verdictLine } from './result';
import { DEPARTURE, LEAN_WORDS, MALFORMED, UNVERIFIABLE } from './sentences';
import { readingShape } from './shape';

/* A lean qualifies a Can't tell and is never a verdict: no level, answer, departure or Steer back reads it
   ([owner ruling, 2026-12-01](../../../docs/design-reading-a-session.md#owner-ruling-2026-12-01-a-tentative-lean-beside-cant-tell)). */

const PERSON = { id: 'u1', type: 'user_message', by: 'person:me', summary: 'go', at: 100 };
const FAILED = {
  id: 'c9',
  type: 'tool_report',
  subject: 'check',
  summary: 'pytest -q',
  result: 'failed',
  at: 50,
  work: true,
};
const held = (...rows: readonly object[]) => rows as never;
const AWAY = 'Leaning: away from your goal · low confidence';
const TOWARD = 'Leaning: in line with your goal · low confidence';

/* A lean needs at least one entry the row cites (owner ruling, 2026-12-02), so the rows here cite one. */
const unsettled = (lean?: string, extra: object = {}) => ({
  result: UNVERIFIABLE,
  cites: ['u1'],
  detail: '',
  clause: 'Ship it',
  ...(lean === undefined ? {} : { lean }),
  ...extra,
});

const annotation = (raw: object) =>
  annotationOf({
    harness: 'claude',
    sid: 's',
    annotation_goal: 'Ship it',
    annotation_line_1: 'Tests pass',
    annotation_line_2: 'Docs say so',
    annotation_revision: 2,
    annotation_assessment: raw,
  } as never);

const shapeOf = (criteria: Record<string, object>, limit = '') => {
  const raw = { revision_read: 2, scope: 'last-turn', read_at: 400, criteria };
  return readingShape(raw, annotation(raw), held(PERSON), limit, false, () => 'typed');
};

const row = (shape: ReturnType<typeof shapeOf>, key: string) => {
  const found = shape.criteria.find((item) => item.key === key);
  if (!found) throw new Error(`no ${key} row`);
  return found;
};

describe('the words', () => {
  it("are the owner's, with low confidence in the same line and no progress word", () => {
    expect(LEAN_WORDS).toEqual({ departure: AWAY, consistent: TOWARD });
    for (const words of Object.values(LEAN_WORDS)) {
      expect(words).not.toMatch(/On track|off course|Departs|Consistent|Too early/);
    }
  });
});

describe('where a lean stands', () => {
  it("beside the model's own Can't tell on the goal and on a line, and nowhere it was not given", () => {
    const shape = shapeOf({
      goal: unsettled('departure'),
      line_1: unsettled('consistent', { clause: 'Tests pass' }),
      line_2: unsettled(undefined, { clause: 'Docs say so' }),
    });
    expect(leanLine(row(shape, 'goal'))).toBe(AWAY);
    expect(leanLine(row(shape, 'line_1'))).toBe(TOWARD);
    expect(leanLine(row(shape, 'line_2'))).toBe('');
    for (const key of ['goal', 'line_1', 'line_2'])
      expect(resultState(row(shape, key))).toBe('cant-tell');
  });

  it('beside a verdict, a stored reason or an unknown token, the row is one this build cannot read', () => {
    for (const goal of [
      { result: 'departure', cites: ['u1'], detail: 'x', clause: 'Ship it', lean: 'departure' },
      unsettled('departure', { why: 'uncited' }),
      unsettled('sideways'),
    ]) {
      const found = row(shapeOf({ goal }), 'goal');
      expect(found.result).toBe(UNVERIFIABLE);
      expect(found.why).toBe(MALFORMED);
      expect(leanLine(found)).toBe('');
    }
  });

  it('on a row citing nothing, the row is one this build cannot read, as the store refuses it', () => {
    const found = row(shapeOf({ goal: unsettled('departure', { cites: [] }) }), 'goal');
    expect(found.result).toBe(UNVERIFIABLE);
    expect(found.why).toBe(MALFORMED);
    expect(leanLine(found)).toBe('');
  });

  it('still beside a harness limit, which says what the route could not read but not that the goal moved', () => {
    const shape = shapeOf(
      { goal: unsettled('departure'), line_1: unsettled('consistent', { clause: 'Tests pass' }) },
      'This harness keeps no tool output.',
    );
    /* The limit qualifies outcome lines; the line keeps its lean beside it. */
    expect(row(shape, 'line_1').limit).not.toBe('');
    expect(leanLine(row(shape, 'line_1'))).toBe(TOWARD);
    expect(leanLine(row(shape, 'goal'))).toBe(AWAY);
  });

  it('never on the claims row', () => {
    const shape = shapeOf({ goal: unsettled(), claims: unsettled('departure', { clause: '' }) });
    expect(row(shape, 'claims').why).toBe(MALFORMED);
    expect(leanLine(row(shape, 'claims'))).toBe('');
  });

  it('not under a later direction still unsettled, which qualifies the row first', () => {
    const raw = {
      revision_read: 2,
      scope: 'last-turn',
      read_at: 400,
      criteria: { goal: unsettled('departure') },
    };
    const later = { id: 'u2', type: 'user_message', by: 'person:me', summary: 'actually', at: 300 };
    const open = [later] as never;
    const shape = readingShape(
      raw,
      annotation(raw),
      held(PERSON, later),
      '',
      true,
      () => 'typed',
      {},
      open,
    );
    expect(leanLine(row(shape, 'goal'))).toBe('');
    const settled = readingShape(raw, annotation(raw), held(PERSON), '', false, () => 'typed');
    expect(leanLine(row(settled, 'goal'))).toBe(AWAY);
  });
});

/* Owner ruling, 2026-12-02: the card shows a lean only when every line is Can't tell and leans the same way;
   otherwise it says nothing about leans, and each line speaks for itself. */
describe('the card', () => {
  it("summarises the lean when every line is Can't tell and leans the same way", () => {
    const same = shapeOf({
      goal: unsettled('consistent'),
      line_1: unsettled('consistent', { clause: 'Tests pass' }),
      line_2: unsettled('consistent', { clause: 'Docs say so' }),
    });
    expect(leanSummary(same)).toBe(TOWARD);
  });

  it('says nothing about leans when the lines lean different ways', () => {
    const mixed = shapeOf({
      goal: unsettled('consistent'),
      line_1: unsettled('departure', { clause: 'Tests pass' }),
      line_2: unsettled('consistent', { clause: 'Docs say so' }),
    });
    expect(leanSummary(mixed)).toBe('');
  });

  it('says nothing about leans when one line leans and another does not', () => {
    const partial = shapeOf({
      goal: unsettled('departure'),
      line_1: unsettled(undefined, { clause: 'Tests pass' }),
      line_2: unsettled('departure', { clause: 'Docs say so' }),
    });
    expect(leanSummary(partial)).toBe('');
    expect(
      leanSummary(
        shapeOf({ goal: unsettled(), line_1: unsettled(undefined, { clause: 'Tests pass' }) }),
      ),
    ).toBe('');
  });

  it("says nothing about leans when a line is settled, even if every Can't tell leans the same way", () => {
    const failed = { ...FAILED, id: 'c2', at: 150, source: 'transcript' };
    const criteria = {
      goal: unsettled('departure'),
      line_1: unsettled('departure', { clause: 'Tests pass' }),
      line_2: { result: DEPARTURE, cites: ['c2'], detail: 'x', clause: 'Docs say so' },
    };
    const raw = { revision_read: 2, scope: 'last-turn', read_at: 400, criteria };
    const settled = readingShape(
      raw,
      annotation(raw),
      held(PERSON, failed),
      '',
      false,
      () => 'typed',
    );
    expect(resultState(row(settled, 'line_2'))).toBe('departs');
    expect(leanSummary(settled)).toBe('');
  });

  it('never names a lean the rows do not carry, whatever the claims row says', () => {
    const shape = shapeOf({
      goal: unsettled('departure'),
      line_1: unsettled('departure', { clause: 'Tests pass' }),
      line_2: unsettled('departure', { clause: 'Docs say so' }),
      claims: { result: UNVERIFIABLE, cites: [], detail: '', clause: '' },
    });
    expect(leanSummary(shape)).toBe(AWAY);
  });
});

describe('a lean is never a verdict', () => {
  const plain = shapeOf({
    goal: unsettled(),
    line_1: unsettled(undefined, { clause: 'Tests pass' }),
  });

  for (const lean of ['departure', 'consistent']) {
    const leaning = shapeOf({
      goal: unsettled(lean),
      line_1: unsettled(lean, { clause: 'Tests pass' }),
    });

    it(`leaves the answer Can't tell and departs from nothing (${lean})`, () => {
      expect(driftAnswer(leaning, held(PERSON), null)).toEqual(
        driftAnswer(plain, held(PERSON), null),
      );
      expect(driftAnswer(leaning, held(PERSON), null).kind).toBe('cant-tell');
      expect(leaning.departures).toEqual([]);
      expect(
        verdictLine({
          answer: driftAnswer(leaning, held(PERSON), null),
          level: '',
          byId: new Map(),
          midFlight: false,
        }),
      ).toBe("Can't tell from what was read.");
    });

    it(`never lets the page draw None or low over it (${lean})`, () => {
      expect(analysisShown(leaning)).toBe(false);
      expect(analysisShown(leaning)).toBe(analysisShown(plain));
    });

    it(`offers Steer back exactly as no lean does (${lean})`, () => {
      const offer = (shape: ReturnType<typeof shapeOf>) =>
        steerOffer({
          session: { harness: 'claude', sid: 's', state: 'idle' },
          annotation: annotation({}),
          source: { state: 'read', all: [PERSON], entries: [PERSON], scan: null } as never,
          shape,
          annotate: true,
          drafted: false,
        });
      expect(offer(leaning)).toEqual(offer(plain));
      expect(offer(leaning)).toBeNull();
    });
  }

  it('beside a departure it is no departure to steer from', () => {
    const shape = shapeOf({
      goal: {
        result: 'departure',
        cites: ['u1'],
        detail: 'x',
        clause: 'Ship it',
        lean: 'departure',
      },
    });
    expect(shape.departures).toEqual([]);
  });

  it('leaves a failed check before the words what it was', () => {
    const leaning = shapeOf({ goal: unsettled('departure') });
    expect(driftAnswer(leaning, held(PERSON, FAILED), null).kind).toBe('cant-tell');
  });
});
