import { describe, expect, it } from 'vitest';
import type { WorkEntry } from '../intent/work';
import { writesNoCheck, writesNoCheckSentence } from './result';
import type { Criterion } from './shape';
import { ASSISTANT_ONLY, CHECK_DOES_NOT_SHOW_IT, CONSISTENT, UNVERIFIABLE } from './sentences';

/* A Can't tell whose Goal rests on the agent's word in a window that changed files names that as its cause,
   from the scan's counts alone, and only where every count says Compass saw no test, lint or build run after
   the last change (#1411). Any count the scan did not measure, or any doubt, leaves the card's generic sentence. */

const GOAL = { key: 'goal', result: UNVERIFIABLE, why: ASSISTANT_ONLY } as Criterion;
const SHAPE = { criteria: [GOAL], windowStart: 100 };
/* The scan the reported session published: eight files written after the goal, six helper records read and
   no check of any kind. `test_subagent_checks.SixHelpersWroteEightFilesAndNoCheckRan` pins it. */
const SCAN = {
  window_start: 100,
  window_written_paths: 8,
  check_runs: 0,
  background: 0,
  passed: 0,
  failed: 0,
  not_recorded: 0,
  ci_passed: 0,
  ci_failed: 0,
  ci_not_recorded: 0,
  subagent_transcripts: 6,
  subagent_transcripts_unread: 0,
};
const pass = (id: string, before: boolean, subject = 'check') =>
  ({
    id,
    type: 'tool_report',
    subject,
    result: 'passed',
    at: 300,
    beforeLastChange: before,
  }) as WorkEntry;

describe('a Can’t tell over files changed with no check after them', () => {
  it('names the eight files and that nothing ran after the last change', () => {
    expect(writesNoCheck(SHAPE, SCAN, [])).toBe(8);
    expect(writesNoCheckSentence(8)).toBe(
      "The agent changed 8 files and Compass saw no test, lint or build run after the last change, so it can't place the work from the agent's account alone.",
    );
    expect(writesNoCheckSentence(1)).toBe(
      "The agent changed 1 file and Compass saw no test, lint or build run after the last change, so it can't place the work from the agent's account alone.",
    );
  });

  it('names them where every check passed before the last change and each one is listed', () => {
    const scan = { ...SCAN, check_runs: 3, passed: 1, ci_passed: 1 };
    const passes = [pass('c1', true), pass('ci1', true, 'ci_command')];
    expect(writesNoCheck(SHAPE, scan, passes)).toBe(8);
  });

  it('keeps the generic sentence where a check may have run after the last change', () => {
    const passes = [pass('c1', true), pass('c2', false)];
    for (const [label, scan, entries] of [
      ['a pass after the last change', { ...SCAN, check_runs: 2, passed: 2 }, passes],
      ['a pass the listing dropped', { ...SCAN, check_runs: 2, passed: 2 }, [pass('c1', true)]],
      ['a failed check', { ...SCAN, check_runs: 1, failed: 1 }, []],
      ['a check with no result of its own', { ...SCAN, check_runs: 1, not_recorded: 1 }, []],
      [
        'a check with no result of its own beside a pass before the last change',
        { ...SCAN, check_runs: 2, passed: 1, not_recorded: 1 },
        [pass('c1', true)],
      ],
      [
        'a listed passing command standing in for an unlisted check pass',
        { ...SCAN, check_runs: 1, passed: 1 },
        [pass('k1', true, 'command')],
      ],
      ['a background launch', { ...SCAN, background: 1 }, []],
      ['a CI read with no result', { ...SCAN, ci_not_recorded: 1 }, []],
      ['a CI read that failed', { ...SCAN, ci_failed: 1 }, []],
    ] as const) {
      expect(writesNoCheck(SHAPE, scan, entries), label).toBe(0);
    }
  });

  it('keeps the generic sentence where the scan did not read all of the work', () => {
    for (const [label, scan] of [
      ['an unread helper record', { ...SCAN, subagent_transcripts_unread: 1 }],
      ['an unread call', { ...SCAN, unread_calls: 2 }],
      ['a scan that began late', { ...SCAN, reads_from: 150 }],
      ['commands Compass cannot read', { ...SCAN, commands_unreadable: true }],
      ['a count not measured', { ...SCAN, check_runs: undefined }],
      ['a count that cannot be true', { ...SCAN, passed: -1 }],
      ['another window', { ...SCAN, window_start: 90 }],
      ['no file changed', { ...SCAN, window_written_paths: 0 }],
      ['no written count', { ...SCAN, window_written_paths: undefined }],
    ] as const) {
      expect(writesNoCheck(SHAPE, scan, []), label).toBe(0);
    }
    expect(writesNoCheck(SHAPE, null, [])).toBe(0);
  });

  it('keeps the generic sentence where the goal is not resting on the agent’s word', () => {
    for (const goal of [
      { ...GOAL, why: CHECK_DOES_NOT_SHOW_IT },
      { ...GOAL, why: '' },
      { ...GOAL, result: CONSISTENT },
    ]) {
      expect(writesNoCheck({ ...SHAPE, criteria: [goal] }, SCAN, [])).toBe(0);
    }
    expect(writesNoCheck({ ...SHAPE, criteria: [] }, SCAN, [])).toBe(0);
  });
});
