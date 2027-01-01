import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { CORRECTION_CAP, CORRECTION_COMPOSITION_REFUSED, UNVERIFIABLE } from './sentences';
import { criterion } from './shape';

describe('the line budgets shared with the runtime', () => {
  it('keeps the frontend correction cap equal to the copy route', () => {
    const runtime = readFileSync(
      'compass/skills/compass/compass_runtime/copied_corrections.py',
      'utf8',
    );
    expect(Number(runtime.match(/^CORRECTION_CAP_CHARS = (\d+)$/m)?.[1])).toBe(CORRECTION_CAP);
    expect(CORRECTION_CAP).toBe(9700);
    expect(CORRECTION_COMPOSITION_REFUSED).toContain('9,700 characters');
  });
  it('says why the prompt did not pose the lines', () => {
    const row = criterion(
      'line_1',
      'Outcome',
      'Tests pass',
      { result: UNVERIFIABLE, why: 'lines-no-room', cites: [] },
      [],
      '',
      false,
    );
    expect(row.limit).toBe("Not asked: your goal and lines did not fit in this reading's prompt.");
  });
});
