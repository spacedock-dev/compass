/* The one plain next step under every reason a progress check says "Can't tell", and the control that
   does it.

   Compass chooses each step from a closed token it already holds (a level reason, a line's `why`, the
   stored reason a check was withheld, or which absence the card is drawing). No model writes it and none
   is asked for one: the owner's 2026-12-01 ruling is that the step is Compass's, and that a reading's
   reply shape and prompt do not change
   ([the Can't tell next-step ruling](../../../docs/design-reading-a-session.md#amended-2026-12-01-owner-every-cant-tell-says-one-plain-next-step)).

   A step names a control only where the page has one that does it. Where nothing the reader can do
   would help, the step says so and names none, so no reason is left without a next step.
   `nextStep.test.ts` enumerates every token against the producer's own vocabulary. */

import { annotationLines } from '../intent/annotation';
import { recordedChecks } from './result';
import { isOutcomeLine } from './shape';
import type { DriftModel } from './model';
import { BASELINE_OPEN, STORED_WHY } from './sentences';

export function checkStep({ shape, annotation, source, entries }: DriftModel, line = true) {
  const coverage = shape?.coverage;
  if (coverage && ['excerpt', 'unroomed'].includes(coverage.goal_source)) return 'excerptGoal';
  if (coverage?.unread_checks) return 'raisePrompt';
  const runs = recordedChecks(shape, source.scan, entries);
  if (runs === 'unknown') return 'checkAgain';
  if (runs === 'zero') return 'nameResult';
  return line &&
    (annotationLines(annotation).length || shape?.criteria.some((row) => isOutcomeLine(row.key)))
    ? 'runCheckLine'
    : 'runCheck';
}

export type NextControl =
  | 'direction'
  | 'goal-editor'
  | 'add-line'
  | 'prompt-size'
  | 'check-progress'
  | 'resume-ai';

export interface NextStep {
  readonly sentence: string;
  /** The control that does it, or null where nothing on the page does. */
  readonly control: NextControl | null;
}

/* The terminal says the same step in words for a place instead of a control: `terminalNextStep.ts`, which
   the page does not ship. */
function step(control: NextControl | null, sentence: string): NextStep {
  return { sentence, control };
}

/* What a step is, once, so a token only names which one. */
export const STEPS = {
  settleDirection: step(
    'direction',
    'Settle the direction on the Compass board, then check progress again.',
  ),
  directionUnavailable: step(
    'check-progress',
    'Check progress again to see whether the later direction still matters.',
  ),
  checkFirst: step('check-progress', 'Check progress to read the record against your goal.'),
  checkAgain: step('check-progress', 'Check progress again.'),
  checkAgainNow: step(
    'check-progress',
    'Check progress again for a reading of the work and goal as they are now.',
  ),
  tryAgain: step('check-progress', 'Check progress again to try once more.'),
  checkSmaller: step(
    'check-progress',
    'Check progress again. Until you change the Prompt size limit, it reads less of the session.',
  ),
  waitThenCheck: step('check-progress', 'Wait a few seconds, then check progress again.'),
  retryRestart: step(
    'check-progress',
    'Check progress again in a moment. If it keeps happening, restart Compass.',
  ),
  moreWork: step('check-progress', 'Let the session do some more work, then check progress again.'),
  finishTurn: step('check-progress', 'Check progress again once the session finishes a turn.'),
  checkWhileWorking: step(
    'check-progress',
    'Check progress while the session is working, or after it ends.',
  ),
  resumeSession: step(
    null,
    'Nothing on this page changes it: these words were saved after the session ended. Resume the session and let it do some work, then check progress again.',
  ),
  checkAiOn: step('check-progress', 'Make sure AI use is on, then check progress again.'),
  noWorkOnRecord: step(
    'check-progress',
    'Check progress again once Compass has recorded some work from this session.',
  ),
  readInFull: step(
    'check-progress',
    'Check progress again once Compass has read the record in full.',
  ),
  installCli: step(
    'check-progress',
    'Make sure the command that reads this session is installed on this machine, then check progress again.',
  ),
  signIn: step(
    'check-progress',
    'Sign in to Claude Code on this machine, then check progress again.',
  ),
  waitLimit: step(
    'check-progress',
    'Wait until the Claude Code usage limit lifts, then check progress again.',
  ),
  updateClaude: step('check-progress', 'Update Claude Code, then check progress again.'),
  modelUnavailable: step(
    'check-progress',
    'Make sure your Claude Code account can use the model Compass asked for, then check progress again.',
  ),
  reconnect: step('check-progress', 'Reconnect to the network, then check progress again.'),
  nameResult: step(
    'goal-editor',
    'Check progress again, or edit your goal to name a recorded result, such as a created issue, a merged pull request or a file.',
  ),
  continueSession: step(
    'check-progress',
    'Ask the agent to continue in its session, then check progress again.',
  ),
  runCheck: step(
    'check-progress',
    'Run a check that shows your goal is done (a test, lint or build), then check progress again.',
  ),
  runCheckLine: step(
    'check-progress',
    'Run a check that shows this line is done (a test, lint or build), then check progress again.',
  ),
  recordCheck: step(
    'check-progress',
    'Run the check again where Compass can record its result, then check progress again.',
  ),
  foregroundCheck: step(
    'check-progress',
    'Run the check in the foreground so its result is known, then check progress again.',
  ),
  rerunCheck: step(
    'check-progress',
    'Run the check again so it covers the latest work, then check progress again.',
  ),
  fixCheck: step(
    'check-progress',
    'Fix the failing check and run it again, then check progress again.',
  ),
  askToShow: step(
    'check-progress',
    'Ask the agent to back up what it said with a check, then check progress again.',
  ),
  raisePrompt: step(
    'prompt-size',
    'Raise the Prompt size limit in Settings so the check reads more of the record, then check progress again. A larger check uses more of your AI allowance.',
  ),
  lowerPrompt: step(
    'prompt-size',
    'Lower the Prompt size limit in Settings so the session fits in one check, then check progress again.',
  ),
  addGoal: step(
    'goal-editor',
    'Edit the goal to say what should be true when the work is done, then check progress again.',
  ),
  rewriteGoal: step(
    'goal-editor',
    'Edit the goal to say what should be true when the work is done, then check progress again.',
  ),
  excerptGoal: step(
    'goal-editor',
    'Edit the goal to say what done looks like, then check progress again. The saved goal is only an excerpt of the first prompt.',
  ),
  rewriteLine: step(
    'goal-editor',
    'Reword the line to say what the work should show, not what the agent should tell you, then check progress again.',
  ),
  nameFolder: step(
    'goal-editor',
    'Name a folder in your goal or lines if you want Compass to weigh where files went.',
  ),
  checkFolders: step(
    'goal-editor',
    'Look at where the files went. If that is right, name those folders in your goal, then check progress again.',
  ),
  addLine: step(
    'add-line',
    'On the Compass board, add a line that says what done looks like, then check progress again.',
  ),
  resumeAi: step('resume-ai', 'Resume AI use on the Compass board.'),
  steerBack: step(null, 'Use Steer back, below, to send the agent a correction.'),
  loadEntry: step(
    null,
    'Use Show more under the list of work to load the entry this finding cites, then look again.',
  ),
  adminSettings: step(
    null,
    'Nothing on this page changes it. Ask your administrator to change the Claude Code managed settings, then check progress again.',
  ),
  biggerWindow: step(
    null,
    'Nothing on this page changes it. Choose a Claude Code route with a larger context window, then check progress again.',
  ),
  noAction: step(
    null,
    'Nothing on this page changes it: this only limits how exactly written files are placed.',
  ),
  noEvents: step(
    null,
    'Nothing on this page changes it: this harness sends Compass no events, so no check can rest on one.',
  ),
  titlesOnly: step(
    null,
    'Nothing on this page changes it: Compass reads only the prompts and titles from this harness, not its work.',
  ),
  noChecks: step(
    null,
    'Nothing on this page changes it: this harness gives Compass no checks to read.',
  ),
  noReader: step(
    null,
    'Nothing on this page changes it: a progress check needs the Claude Code or Codex CLI working on this machine.',
  ),
  reloadUpdate: step(null, 'Reload the page. If it still shows this, update Compass.'),
  noSavedGoalState: step(null, 'Reload the page. If Compass still cannot tell, restart it.'),
} as const satisfies Readonly<Record<string, NextStep>>;

export type StepName = keyof typeof STEPS;

/* A check withheld, by the closed token the store keeps (`reading_wording.WITHHELD`). Every token is one name here;
   the test holds the two lists equal. */
export const STEP_OF_WITHHELD: Readonly<Record<string, StepName>> = {
  'context-limit': 'lowerPrompt',
  'context-limit-sized': 'checkSmaller',
  'context-admission': 'lowerPrompt',
  'context-small-window': 'biggerWindow',
  'context-config': 'adminSettings',
  'context-no-room': 'adminSettings',
  'context-dynamic': 'adminSettings',
  'context-compaction': 'adminSettings',
  'context-fallback': 'adminSettings',
  'settings-refused': 'adminSettings',
  'context-config-after-reserve': 'adminSettings',
  'long-settings-refused': 'adminSettings',
  'turn-stop': 'checkWhileWorking',
  'idle-unknown': 'checkWhileWorking',
  'after-stop': 'finishTurn',
  unobservable: 'noEvents',
  settling: 'waitThenCheck',
  'stop-settling': 'waitThenCheck',
  'revision-after-end': 'resumeSession',
  'window-empty': 'moreWork',
  'ledger-empty': 'noWorkOnRecord',
  'record-unread': 'retryRestart',
  'record-error': 'retryRestart',
  'no-record-reader': 'titlesOnly',
  'model-unavailable': 'installCli',
  'claude-unavailable': 'installCli',
  'model-failed': 'tryAgain',
  'claude-failed': 'tryAgain',
  'codex-failed': 'tryAgain',
  'claude-timed-out': 'tryAgain',
  interrupted: 'tryAgain',
  'job-unrecorded': 'tryAgain',
  unstopped: 'tryAgain',
  stopping: 'tryAgain',
  oversized: 'tryAgain',
  unstored: 'tryAgain',
  cancelled: 'tryAgain',
  'cancelled-unsent': 'tryAgain',
  'long-interrupted': 'tryAgain',
  'long-incomplete': 'tryAgain',
  'long-context-changed': 'tryAgain',
  'long-intent-changed': 'tryAgain',
  'long-fault': 'tryAgain',
  'long-permission-changed': 'checkAiOn',
  'claude-not-logged-in': 'signIn',
  'claude-auth-rejected': 'signIn',
  'claude-rate-limited': 'waitLimit',
  'claude-model-unavailable': 'modelUnavailable',
  'claude-network-error': 'reconnect',
  'claude-option-refused': 'updateClaude',
  'nothing-typed': 'addGoal',
  discarded: 'addGoal',
};

/* A line's `why` (`reading_wording.WHY_TOKENS`, and `baseline-open`, which the page derives). */
export const STEP_OF_LINE: Readonly<Record<string, StepName>> = {
  'baseline-open': 'settleDirection',
  'not-asked': 'checkAgain',
  'lines-no-room': 'raisePrompt',
  unreadable: 'checkAgain',
  uncited: 'checkAgain',
  'no-work-shown': 'runCheckLine',
  'board-quoting-itself': 'checkAgain',
  uncorroborated: 'runCheckLine',
  'verdict-stated': 'checkAgain',
  'check-does-not-show-it': 'runCheckLine',
  'failed-check-unread': 'raisePrompt',
  'changed-after-check': 'rerunCheck',
  'check-read-incomplete': 'raisePrompt',
  'checks-not-read': 'raisePrompt',
  'tells-the-person': 'rewriteLine',
  'failed-check-on-record': 'fixCheck',
  'claim-uncited': 'checkAgain',
  'claim-record-unread': 'raisePrompt',
  'recorded-write': 'loadEntry',
  'recorded-command': 'loadEntry',
  'long-reconciliation-coverage': 'raisePrompt',
};

/* A level's reasons, every key of `BLOCKER_LINES` and `REASON_LINES`. The three `SILENT_REASONS` draw no
   sentence, so they have no step either. */
export const STEP_OF_LEVEL: Readonly<Record<string, StepName>> = {
  'no-passing-check': 'runCheck',
  'check-not-recorded': 'recordCheck',
  'background-run': 'foregroundCheck',
  'command-after-pass': 'rerunCheck',
  'pass-older-than-read': 'rerunCheck',
  'later-direction': 'settleDirection',
  'entries-not-listed': 'noAction',
  'intent-names-no-folder': 'nameFolder',
  'scan-incomplete': 'readInFull',
  'line-not-shown-by-a-check': 'runCheckLine',
  'outcome-not-reached': 'moreWork',
  'no-outcome-line': 'addLine',
  'goal-unclear': 'rewriteGoal',
  'reading-malformed': 'checkAgain',
  'record-changed': 'checkAgainNow',
  'failed-check': 'fixCheck',
  departure: 'steerBack',
  'pass-then-write': 'rerunCheck',
  'pass-then-command': 'rerunCheck',
  'claim-contradicted': 'askToShow',
  'claim-not-shown': 'askToShow',
  'writes-outside-folders': 'checkFolders',
  'most-writes-outside-folders': 'checkFolders',
};

/* What the card draws in place of a level, where no row reason says it: the absences of
   `DriftLevelView`, each a step of its own. */
const ABSENCE = {
  'out-of-date': 'checkAgainNow',
  'unreadable-reading': 'reloadUpdate',
  'goal-unclear': 'rewriteGoal',
  'too-early': 'moreWork',
  'excerpt-goal': 'excerptGoal',
  'no-lines': 'addLine',
  'cut-short': 'raisePrompt',
  'no-check-shown': 'runCheck',
  'goal-state-unknown': 'noSavedGoalState',
  'check-unreadable': 'checkAgainNow',
  'no-goal': 'addGoal',
  'not-checked': 'checkFirst',
  'harness-limit': 'noChecks',
  'no-reader': 'noReader',
} as const satisfies Readonly<Record<string, StepName>>;

export type AbsenceCase = keyof typeof ABSENCE;

export const SILENT_LEVEL_REASONS: readonly string[] = ['draft-unsaved', 'floor-met', 'no-reading'];

/* What the three lists hold, for the test that holds them to the producer's own. */
export const WITHHELD_STEP_TOKENS: readonly string[] = Object.keys(STEP_OF_WITHHELD);
export const LINE_STEP_TOKENS: readonly string[] = Object.keys(STEP_OF_LINE);
export const LEVEL_STEP_TOKENS: readonly string[] = Object.keys(STEP_OF_LEVEL);
export const ABSENCE_CASES = Object.keys(ABSENCE) as readonly AbsenceCase[];

const known = (table: Readonly<Record<string, StepName>>, token: string): StepName | undefined =>
  Object.hasOwn(table, token) ? table[token] : undefined;

/* A level's reason: its step, or null for a silent reason, which says nothing. */
export function levelStep(token: string): NextStep | null {
  const name = known(STEP_OF_LEVEL, token);
  return name ? STEPS[name] : null;
}

/* A criterion carries the sentence that explains its row, not the token it came from, so the token is read
   back from the sentence: every stored reason has one sentence of its own (`nextStep.test.ts` holds that),
   and `baseline-open`'s is the page's. */
const TOKEN_OF_SENTENCE: ReadonlyMap<string, string> = new Map([
  ...Object.entries(STORED_WHY).map(([token, sentence]) => [sentence, token] as const),
  [BASELINE_OPEN, 'baseline-open'],
]);

/* The step for a criterion, from the sentences its `why` and `limit` hold. A limit that is not a stored
   reason is the harness's own: it records no checks, so nothing the reader does would add one. */
export function lineStepOf(why: string, limit: string, failed = false): NextStep {
  const token = TOKEN_OF_SENTENCE.get(why) ?? TOKEN_OF_SENTENCE.get(limit);
  return failedStep(token ? lineStep(token) : lineStep('', limit !== ''), failed);
}

/* Where the reading's answer is a failed check, fixing it comes before running one, so the generic
   run-a-check step names the failure instead. `drift_steps.failed` is the panel's and terminal's copy. */
export function failedStep(step: NextStep, failed: boolean): NextStep {
  return failed && (step === STEPS.runCheck || step === STEPS.runCheckLine) ? STEPS.fixCheck : step;
}

/* Why a line reads "Can't tell". An empty `why` is a line the reading could neither show nor contradict: run
   a check. A harness that records no checks has nothing the reader can do, so it says so. */
export function lineStep(why: string, limited = false): NextStep {
  if (limited) return STEPS.noChecks;
  const name = known(STEP_OF_LINE, why);
  return name ? STEPS[name] : STEPS.runCheckLine;
}

/* The steps that name a cause to fix before any press: paused AI use does not replace them, because
   resuming would not make the check work. Every other withheld step is only "try again", which a paused
   board cannot do until the reader resumes AI use. */
const CAUSE_FIXES: readonly StepName[] = [
  'adminSettings',
  'biggerWindow',
  'installCli',
  'signIn',
  'waitLimit',
  'updateClaude',
  'modelUnavailable',
  'reconnect',
  'lowerPrompt',
  'titlesOnly',
  'noEvents',
  'resumeSession',
  'addGoal',
];

/* Why a check was withheld, by the token the store keeps. A token this build does not know, or a check
   stored before the token was published, is still a check to try again, which is true of every unnamed
   cause. Paused AI use is the one cause the reader undoes on this page, and while it is paused no press can
   run, so a plain retry becomes Resume AI use. */
export function withheldStepName(token: string, paused = false): StepName {
  const name = known(STEP_OF_WITHHELD, token) ?? 'tryAgain';
  if (!paused) return name;
  if (token === 'long-permission-changed' || !token) return 'resumeAi';
  return CAUSE_FIXES.includes(name) ? name : 'resumeAi';
}

export function withheldStep(token: string, paused = false): NextStep {
  return STEPS[withheldStepName(token, paused)];
}

/* A level's reasons, the one step to say. A note that only limits what Compass can weigh (`noAction`,
   `nameFolder`) is never the answer while a reason the reader can act on is listed, whatever order the
   producer listed them in. */
const INFORMATIONAL: readonly NextStep[] = [STEPS.noAction, STEPS.nameFolder];

export function reasonsStep(reasons: readonly unknown[]): NextStep | null {
  const steps = reasons
    .map((token) => (typeof token === 'string' ? levelStep(token) : null))
    .filter((step): step is NextStep => step !== null);
  return steps.find((step) => !INFORMATIONAL.includes(step)) ?? steps[0] ?? null;
}

export function absenceStep(kind: AbsenceCase): NextStep {
  return STEPS[ABSENCE[kind]];
}
