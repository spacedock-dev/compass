/* The next step in the terminal's words, for the one place they differ from the page's: a step that names
   a page control. The terminal has no control to press, so it names where the thing is done instead. A step
   not listed here reads the same on both. This file is read by the parity test that writes
   `terminal-wording.json` and by nothing the page loads, so none of it ships in the built page.
   [The Can't tell next-step ruling](../../../docs/design-reading-a-session.md#amended-2026-12-01-owner-every-cant-tell-says-one-plain-next-step) */

import { STEPS, type StepName } from './nextStep';

/* The goal has a terminal command of its own (the goal command, `--goal` outside a session), so it is never
   sent to the session page; outcome lines have none and are edited there. */
// The terminal view carries no inventory of checks that ran.
const NAME_RESULT =
  'Check progress again, or use the goal command to name a recorded result, such as a created issue, a merged pull request or a file.';
const TERMINAL_WORDS: Readonly<Partial<Record<StepName, string>>> = {
  nameResult: NAME_RESULT,
  runCheckLine: NAME_RESULT,
  settleDirection: 'Settle the direction on the session page, then check progress again.',
  raisePrompt:
    'Raise the Prompt size limit in Settings on the board so the check reads more of the record, then check progress again. A larger check uses more of your AI allowance.',
  lowerPrompt:
    'Lower the Prompt size limit in Settings on the board so the session fits in one check, then check progress again.',
  addGoal:
    'Save a goal with the goal command that says what should be true when the work is done, then check progress again.',
  rewriteGoal:
    'Save new goal words with the goal command that say what should be true when the work is done, then check progress again.',
  excerptGoal:
    'Save new goal words with the goal command that say what done looks like, then check progress again. The saved goal is only an excerpt of the first prompt.',
  rewriteLine:
    'Reword the line on the session page to say what the work should show, not what the agent should tell you, then check progress again.',
  nameFolder:
    'Name a folder in your goal, with the goal command, or in your lines on the session page, if you want Compass to weigh where files went.',
  checkFolders:
    'Look at where the files went. If that is right, name those folders in your goal with the goal command, then check progress again.',
  addLine:
    'Add a line on the session page that says what done looks like, then check progress again.',
  resumeAi: 'Resume AI use on the board, then check progress again.',
  loadEntry:
    'Open the session page and use Show more under the list of work to load the entry this finding cites.',
};

export const terminalStep = (name: StepName): string =>
  TERMINAL_WORDS[name] ?? STEPS[name].sentence;

/* The steps that name a page control, which the terminal must word for itself. */
export const TERMINAL_OVERRIDES: readonly StepName[] = Object.keys(TERMINAL_WORDS) as StepName[];
