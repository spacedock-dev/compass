// @vitest-environment node
/* The gate the owner asked for: no reason renders "Can't tell" alone. Every token a check can be withheld
   for, every line's `why`, every level reason and every absence the card draws has one plain next step,
   and a step that names a control says the control's own words. The lists are the producer's own
   (`frontend/test/fixtures/vocabulary.json`), so a reason added there fails here until it has a step. */
import { describe, expect, it } from 'vitest';
import vocabulary from '../../test/fixtures/vocabulary.json';
import {
  ABSENCE_CASES,
  absenceStep,
  LEVEL_STEP_TOKENS,
  levelStep,
  lineStepOf,
  LINE_STEP_TOKENS,
  lineStep,
  SILENT_LEVEL_REASONS,
  STEPS,
  WITHHELD_STEP_TOKENS,
  withheldStep,
  type NextControl,
  type NextStep,
} from './nextStep';
import { TERMINAL_OVERRIDES, terminalStep } from './terminalNextStep';
import {
  BASELINE_OPEN,
  BLOCKER_LINES,
  REASON_LINES,
  SILENT_REASONS,
  STORED_WHY,
} from './sentences';

const sorted = (list: readonly string[]) => [...list].sort();

/* The words a step must say for the control it names, so a sentence cannot point at one control and link
   another. */
const CUES: Readonly<Record<NextControl, RegExp>> = {
  direction: /direction on the Compass board|direction on the session page/,
  'goal-editor': /goal|line/,
  'add-line': /[Aa]dd a line/,
  'prompt-size': /Prompt size limit/,
  'check-progress': /[Cc]heck progress/,
  'resume-ai': /Resume AI use/,
};

function expectAStep(step: NextStep | null, name: string) {
  expect(step, name).not.toBeNull();
  if (!step) return;
  expect(step.sentence.trim(), name).not.toBe('');
  if (step.control) {
    expect(step.sentence, name).toMatch(CUES[step.control]);
  } else {
    // No control: it says nothing on the page does it, or points at a place already on screen.
    expect(step.sentence, name).toMatch(/^(Nothing on this page|Use |Reload)/);
  }
  // The first layer's own words: no code font, flag or raw token.
  expect(step.sentence, name).not.toMatch(/[`_]|--|\bnot_enough\b/);
}

describe('every reason has one plain next step', () => {
  it('holds a step for each token a check can be withheld for', () => {
    expect(sorted(WITHHELD_STEP_TOKENS)).toEqual(sorted(vocabulary.withheldReasons));
    for (const token of vocabulary.withheldReasons) {
      expectAStep(withheldStep(token), `withheld ${token}`);
    }
  });

  it('holds a step for each reason a line can read Can’t tell for', () => {
    expect(sorted(LINE_STEP_TOKENS)).toEqual(sorted([...vocabulary.whyTokens, 'baseline-open']));
    expect(sorted(Object.keys(STORED_WHY))).toEqual(sorted(vocabulary.whyTokens));
    for (const token of LINE_STEP_TOKENS) expectAStep(lineStep(token), `line ${token}`);
    // A line with no reason of its own, and a harness that records no checks.
    expectAStep(lineStep(''), 'line with no why');
    expectAStep(lineStep('', true), 'line under a harness limit');
    expect(lineStep('', true).control).toBeNull();
    expect(lineStep('', true).sentence).toMatch(/gives Compass no checks to read/);
  });

  it('reads the step of a line back from the sentence its row holds, by exactly one token each', () => {
    const sentences = Object.values(STORED_WHY);
    expect(new Set(sentences).size).toBe(sentences.length);
    for (const [token, sentence] of Object.entries(STORED_WHY)) {
      expect(lineStepOf(sentence, ''), token).toBe(lineStep(token));
      expect(lineStepOf('', sentence), token).toBe(lineStep(token));
    }
    expect(lineStepOf(BASELINE_OPEN, '')).toBe(lineStep('baseline-open'));
    // A limit that is no stored reason is the harness's own, and a row with neither is run-a-check.
    expect(lineStepOf('', 'Gemini publishes no demonstrated work results.')).toBe(STEPS.noChecks);
    expect(lineStepOf('', '')).toBe(STEPS.runCheckLine);
  });

  it('holds a step for each level reason, and none for the silent ones', () => {
    const named = [...Object.keys(BLOCKER_LINES), ...Object.keys(REASON_LINES)];
    expect(sorted(LEVEL_STEP_TOKENS)).toEqual(sorted(named));
    expect(sorted([...named, ...SILENT_REASONS])).toEqual(sorted(vocabulary.levelReasons));
    expect(sorted(SILENT_LEVEL_REASONS)).toEqual(sorted(SILENT_REASONS));
    expect(BLOCKER_LINES['background-run']).toBe(
      'A check ran in the background, so its result is not known.',
    );
    expect(levelStep('background-run')).toBe(STEPS.foregroundCheck);
    for (const token of named) expectAStep(levelStep(token), `level ${token}`);
    for (const token of SILENT_REASONS) expect(levelStep(token), `silent ${token}`).toBeNull();
  });

  it('holds a step for each absence the card draws', () => {
    expect(ABSENCE_CASES).toEqual([
      'out-of-date',
      'unreadable-reading',
      'goal-unclear',
      'too-early',
      'excerpt-goal',
      'no-lines',
      'cut-short',
      'no-check-shown',
      'goal-state-unknown',
      'check-unreadable',
      'no-goal',
      'not-checked',
      'harness-limit',
      'no-reader',
    ]);
    for (const kind of ABSENCE_CASES) expectAStep(absenceStep(kind), `absence ${kind}`);
  });
});

describe('the control each step names', () => {
  it('sends a later direction to the question and a missing one back to the press', () => {
    expect(levelStep('later-direction')?.control).toBe('direction');
    expect(lineStep('baseline-open').control).toBe('direction');
    expect(STEPS.settleDirection.sentence).toBe(
      'Settle the direction on the Compass board, then check progress again.',
    );
    expect(STEPS.directionUnavailable).toEqual({
      control: 'check-progress',
      sentence: 'Check progress again to see whether the later direction still matters.',
    });
  });

  it('sends the not-enough-evidence causes to the goal, the lines, Settings or the press', () => {
    expect(absenceStep('excerpt-goal').control).toBe('goal-editor');
    expect(absenceStep('no-lines').control).toBe('add-line');
    expect(absenceStep('cut-short').control).toBe('prompt-size');
    expect(absenceStep('cut-short').sentence).toMatch(/uses more of your AI allowance/);
    expect(absenceStep('no-check-shown').control).toBe('check-progress');
    expect(absenceStep('goal-unclear').control).toBe('goal-editor');
  });

  it('says a too-large check wants a smaller Prompt size limit, and a cut-short read a larger one', () => {
    expect(withheldStep('context-limit').control).toBe('prompt-size');
    expect(withheldStep('context-limit').sentence).toMatch(/^Lower the Prompt size limit/);
    expect(withheldStep('context-admission').sentence).toMatch(/^Lower the Prompt size limit/);
    expect(lineStep('checks-not-read').sentence).toMatch(/^Raise the Prompt size limit/);
  });

  it('names the sign-in, the limit and the network where the cause is one', () => {
    expect(withheldStep('claude-not-logged-in').sentence).toMatch(/Sign in to Claude Code/);
    expect(withheldStep('claude-auth-rejected').sentence).toMatch(/Sign in to Claude Code/);
    expect(withheldStep('claude-rate-limited').sentence).toMatch(/usage limit lifts/);
    expect(withheldStep('claude-network-error').sentence).toMatch(/Reconnect/);
    expect(withheldStep('nothing-typed').control).toBe('goal-editor');
    expect(withheldStep('ledger-empty').sentence).toMatch(/recorded some work/);
  });

  it('says plainly where nothing on the page helps', () => {
    for (const token of ['unobservable', 'no-record-reader', 'context-small-window']) {
      expect(withheldStep(token).control, token).toBeNull();
      expect(withheldStep(token).sentence, token).toMatch(/^Nothing on this page changes it/);
    }
    expect(withheldStep('context-dynamic').control).toBeNull();
    expect(absenceStep('harness-limit').control).toBeNull();
  });

  it('offers Resume AI use only for a pause, and tries again for anything unnamed', () => {
    expect(withheldStep('long-permission-changed', true).control).toBe('resume-ai');
    expect(withheldStep('long-permission-changed', false).control).toBe('check-progress');
    expect(withheldStep('', true).control).toBe('resume-ai');
    expect(withheldStep('').control).toBe('check-progress');
    expect(withheldStep('a-token-this-build-never-heard-of')).toBe(STEPS.tryAgain);
    expect(withheldStep('claude-rate-limited', true).control).toBe('check-progress');
  });
});

/* The steps each control must keep giving, held before the review fixes so a correction to one reason cannot
   move another (regression guard of the L1 review). */
describe('the steps that were right stay right', () => {
  it('keeps each control on the reason that owns it', () => {
    expect(levelStep('later-direction')).toBe(STEPS.settleDirection);
    expect(absenceStep('excerpt-goal').control).toBe('goal-editor');
    expect(absenceStep('no-lines').control).toBe('add-line');
    expect(absenceStep('no-lines').sentence).toMatch(/add a line/);
    expect(withheldStep('context-limit').control).toBe('prompt-size');
    expect(withheldStep('context-limit').sentence).toMatch(
      /^Lower the Prompt size limit in Settings/,
    );
    expect(withheldStep('claude-not-logged-in').sentence).toBe(
      'Sign in to Claude Code on this machine, then check progress again.',
    );
    expect(withheldStep('long-permission-changed', true).sentence).toBe(
      'Resume AI use on the Compass board.',
    );
    expect(withheldStep('long-permission-changed', true).control).toBe('resume-ai');
    expect(absenceStep('harness-limit').sentence).toMatch(
      /^Nothing on this page changes it: this harness gives Compass no checks to read/,
    );
  });
});

/* The L1 review's findings, each reproduced here before it was fixed. */
describe('a withheld cause says what actually opens a reading', () => {
  it('R1: a harness read only while a turn runs, or after the session ends, is told exactly that', () => {
    for (const token of ['turn-stop', 'idle-unknown']) {
      expect(withheldStep(token).sentence, token).toBe(
        'Check progress while the session is working, or after it ends.',
      );
      expect(withheldStep(token).control, token).toBe('check-progress');
    }
  });

  it('R1: words saved after the session ended cannot be read until the session works again', () => {
    const step = withheldStep('revision-after-end');
    expect(step.sentence).toMatch(/^Nothing on this page changes it: .*after the session ended/);
    expect(step.sentence).toMatch(/Resume the session/);
    expect(step.control).toBeNull();
  });

  it('R4: while AI use is paused, a plain retry is Resume AI use, which is the control the page has', () => {
    for (const token of ['claude-failed', 'model-failed', 'settling', 'idle-unknown', 'unstored']) {
      expect(withheldStep(token, true).control, token).toBe('resume-ai');
    }
    // A cause the reader has to fix first stays that fix.
    for (const token of ['claude-not-logged-in', 'claude-rate-limited', 'context-limit']) {
      expect(withheldStep(token, true), token).toBe(withheldStep(token, false));
    }
  });

  it('R5: a long check stopped by a permission change, with AI use on, says to make sure it is on', () => {
    expect(withheldStep('long-permission-changed', false).sentence).toBe(
      'Make sure AI use is on, then check progress again.',
    );
    expect(withheldStep('long-permission-changed', false).control).toBe('check-progress');
  });
});

describe('a goal written in the terminal is saved with the goal command', () => {
  it('R6: the terminal never sends a reader to the session page for the goal', () => {
    for (const name of [
      'addGoal',
      'rewriteGoal',
      'excerptGoal',
      'checkFolders',
      'nameResult',
    ] as const) {
      expect(terminalStep(name), name).toMatch(/goal command/);
      expect(terminalStep(name), name).not.toMatch(/session page/);
    }
    // A line has no terminal command: the session page is where it is edited.
    expect(terminalStep('addLine')).toMatch(/session page/);
    expect(terminalStep('rewriteLine')).toMatch(/session page/);
  });
});

describe('the terminal words a step that names a page control for itself', () => {
  it('D5: a step that points at a control the terminal lacks has its own terminal words', () => {
    const named = (Object.keys(STEPS) as (keyof typeof STEPS)[]).filter((name) =>
      ['direction', 'goal-editor', 'add-line', 'prompt-size', 'resume-ai'].includes(
        String(STEPS[name].control),
      ),
    );
    for (const name of named) expect(TERMINAL_OVERRIDES, name).toContain(name);
    for (const name of TERMINAL_OVERRIDES) {
      expect(terminalStep(name), name).not.toBe(STEPS[name].sentence);
      expect(terminalStep(name), name).not.toMatch(/[`_]|--/);
    }
    // Every other step reads the same on both.
    expect(terminalStep('checkAgain')).toBe(STEPS.checkAgain.sentence);
  });
});
