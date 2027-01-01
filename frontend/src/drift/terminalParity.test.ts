// @vitest-environment node
/* The terminal's port of the Drift card's shape against the page. Each case is the published JSON a freshly
   loaded page receives: the session row, the payload bits the page reads and the focused context's body, with
   no unsaved typing, no Show-more pages and the live monitor off. The expected view is what THIS page derives
   from it, written by `COMPASS_WRITE_DRIFT_PARITY=1 pnpm exec vitest run frontend/src/drift/terminalParity` and
   reviewed by hand. `tests/test_drift_view.py` reads the same two files, and the server's `drift_view.derive`
   applies the page's own pill gates, so no projection stands between them.

   The expected values must never be regenerated from the Python port: a file the port wrote would agree with
   the port by construction and prove nothing. A change to the page's rules rewrites them from the page, and the
   port follows. */
import { readFileSync, writeFileSync } from 'node:fs';
import { gunzipSync, gzipSync } from 'node:zlib';
import { describe, expect, it } from 'vitest';
import {
  generatedCases,
  GENERATED_FIRST_SEED,
  GENERATED_SEEDS,
  namedCases,
  RULES,
  type DriftCase,
} from './terminalParity.corpus.test.helper';
import { pageView } from './terminalParity.view.test.helper';
import { eachCase } from '../../test/cases';

const NAMED_FILE = new URL('../../test/fixtures/drift-parity.json', import.meta.url);
const GENERATED_FILE = new URL(
  '../../test/fixtures/drift-parity-generated.json.gz',
  import.meta.url,
);

interface Recorded extends DriftCase {
  readonly expected: unknown;
}
interface Fixture {
  readonly rules?: readonly string[];
  readonly cases: readonly Recorded[];
}

function record(items: readonly DriftCase[]): { kept: Recorded[]; dropped: number } {
  const kept: Recorded[] = [];
  let dropped = 0;
  for (const item of items) {
    try {
      kept.push({ ...item, expected: pageView(item) });
    } catch {
      dropped += 1;
    }
  }
  return { kept, dropped };
}

/* One case to a line, so a changed answer reads as a changed line in review. */
function write(file: URL, fixture: Fixture): void {
  const head = fixture.rules ? `"rules": ${JSON.stringify(fixture.rules)},\n` : '';
  const body = fixture.cases.map((item) => `  ${JSON.stringify(item)}`).join(',\n');
  const text = `{\n${head}"cases": [\n${body}\n]\n}\n`;
  /* The generated set is about 700 KB of JSON, so it is stored compressed. */
  writeFileSync(file, file.pathname.endsWith('.gz') ? gzipSync(text, { level: 9 }) : text);
}

const read = (file: URL): Fixture => {
  const bytes = readFileSync(file);
  const text = file.pathname.endsWith('.gz')
    ? gunzipSync(bytes).toString('utf8')
    : bytes.toString('utf8');
  return JSON.parse(text) as Fixture;
};

/* At collection, before the files are read below. */
if (process.env['COMPASS_WRITE_DRIFT_PARITY'] === '1') {
  write(NAMED_FILE, { rules: RULES, cases: record(namedCases()).kept });
  write(GENERATED_FILE, { cases: record(generatedCases()).kept });
}

describe('the shape the terminal is held to', () => {
  describe('the named cases', () => {
    const { cases } = read(NAMED_FILE);

    it('lists every rule at least once', () => {
      const covered = new Set(cases.flatMap((item) => item.rules));
      expect(RULES.filter((rule) => !covered.has(rule))).toEqual([]);
    });

    it('records the corpus the code builds, so a case cannot go stale in the file', () => {
      const built = namedCases().map(({ name, rules, session, payload, context, record }) => ({
        name,
        rules,
        session,
        payload,
        context,
        record,
      }));
      const held = cases.map(({ name, rules, session, payload, context, record }) => ({
        name,
        rules,
        session,
        payload,
        context,
        record,
      }));
      expect(JSON.parse(JSON.stringify(built))).toEqual(held);
    });

    it(
      'draws every named case as the page does',
      eachCase(
        cases.map((item) => [item.name, item] as const),
        (_name, item) => {
          expect(pageView(item)).toEqual(item.expected);
        },
      ),
    );
  });

  describe('the generated cases', () => {
    const { cases } = read(GENERATED_FILE);

    it('holds the seeded set, with a share on each harness', () => {
      expect(cases.length).toBeGreaterThan(GENERATED_SEEDS * 0.9);
      expect(String(cases[0]?.name)).toBe(`generated-${String(GENERATED_FIRST_SEED)}`);
      const harnesses = new Set(cases.map((item) => String(item.session['harness'])));
      expect([...harnesses].sort()).toEqual(['claude', 'codex', 'pi']);
    });

    it('agrees with the page on every case', () => {
      const wrong = cases.filter(
        (item) => JSON.stringify(pageView(item)) !== JSON.stringify(item.expected),
      );
      expect(wrong.map((item) => item.name)).toEqual([]);
    });
  });
});

// Assert the reader's meaning before recording the oracle: agreement alone can preserve a bug.
it('a person sees the draft direction held open even after saving only outcomes', () => {
  for (const name of [
    'a-person-keeps-the-draft-floor-after-saving-only-outcomes',
    'a-person-keeps-the-open-directions-against-a-draft',
  ]) {
    const item = namedCases().find((item) => item.name === name);
    if (!item) throw new Error(name);
    expect(pageView(item)).toMatchObject({
      lines: expect.arrayContaining([
        expect.objectContaining({ key: 'goal', state: 'cant-tell', why: 'baseline-open' }),
      ]),
    });
  }
});

it('a person has a named drawn example of every reachable level and source', () => {
  const cases = read(NAMED_FILE).cases;
  type LevelView = {
    pill: { source: string; level: string } | null;
    stale: { kind: string } | null;
  };
  const views = cases.map((item) => item.expected as LevelView);
  const shown = new Set(
    views.flatMap((view) => (view.pill ? [`${view.pill.source}:${view.pill.level}`] : [])),
  );
  const reachable = [
    ...['none_or_low', 'medium', 'high'].map((level) => `analysis:${level}`),
    ...['live', 'monitor'].flatMap((source) =>
      ['none_or_low', 'medium', 'high', 'extreme'].map((level) => `${source}:${level}`),
    ),
  ];
  expect([...shown].sort()).toEqual(reachable.sort());
  expect(shown.has('analysis:extreme')).toBe(false);
  const fallback = cases
    .filter((item) => {
      const assessment = item.session['annotation_assessment'] as
        | Record<string, unknown>
        | undefined;
      return assessment && !('evidence_through' in assessment) && 'read_at' in assessment;
    })
    .map((item) => item.expected as LevelView);
  expect(fallback.some((view) => view.stale === null)).toBe(true);
  expect(fallback.some((view) => view.stale?.kind === 'work')).toBe(true);
});

it('withdraws a departure when the refreshed Codex record holds its sole witness', () => {
  const item = structuredClone(
    namedCases().find((candidate) => candidate.name === 'a-codex-departure-reads-as-a-departure'),
  );
  if (!item) throw new Error('Missing Codex departure fixture');
  const facts = (item.context as { semantic: { facts: Record<string, unknown>[] } }).semantic.facts;
  const first = facts[0];
  if (!first) throw new Error('Missing departure witness');
  const stale = { ...first, type: 'user_message', by: 'person', at: 110 };
  Object.assign(first, stale, { codex_held: true });
  const refreshed = { ...item, record: { entries: [stale] } };
  expect(pageView(refreshed)).toMatchObject({ departures: [], cited: [] });
  facts.push({
    ...first,
    fact_id: 'independent',
    type: 'agent_message',
    by: 'agent',
    at: 111,
    codex_held: false,
  });
  const assessment = item.session['annotation_assessment'] as {
    criteria: { goal: { cites: string[] } };
  };
  assessment.criteria.goal.cites.push('independent');
  expect(pageView(refreshed)).toMatchObject({ departures: ['goal'], cited: ['independent'] });
});
