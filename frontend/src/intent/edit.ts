import { compatSessKey } from '../api/identity';
import { type Row } from '../observed';
import { annotationDiscarded, characterCount, goalCap, heldCap, scrub } from './annotation';
import { pendingHas, type Ctx, announce } from './context';
import {
  goalBaseline,
  goalDraftValue,
  goalKey,
  intentKey,
  linesDraft,
  linesKey,
  linesOrigins,
  SESSION_GOAL,
  type DraftInput,
} from './derive';
import { sessionGoalCandidate } from '../sessions/intent';
import {
  goalOverLimit,
  INTENT_CHOSEN_SAID,
  INTENT_DETECTED_SAID,
  LINES_FULL,
  lineOverLimit,
} from './sentences';
import { OUTCOME_LINES_MAX } from './annotation';

/* The reader's own edits, one function each. Every one changes only what is held, saves nothing and sends
   nothing: a keystroke, a pick, a removed line and an Escape are all drafts until Save intent is pressed.
   Each returns the scrubbed text for the native node. Over-limit text stays held until the reader
   edits it down; the save, rather than the keystroke, enforces the bound. */

/* Said once, as a box goes over its limit. The sentence under the box holds each new length and is wired to
   the box by aria-describedby, so saying it on every keystroke past the limit would only repeat it; coming
   back under forgets it, so the next crossing is said again. */
function sayWhenOver(
  ctx: Ctx,
  key: string,
  before: string,
  after: string,
  cap: number,
  sentence: (length: number) => string,
): void {
  const guard = `${key}:over`;
  const length = characterCount(after);
  if (length <= cap) ctx.shell.announcer.forget(guard);
  else if (characterCount(before) <= cap) announce(ctx, guard, sentence(length));
}

/* A keystroke in the goal box. The goal's own cue goes (the next press is a fresh attempt on different
   words), and so does the footer's save mark. */
export function typeGoal(ctx: Ctx, input: DraftInput, raw: string): string {
  const key = goalKey(input.session);
  ctx.held.editingGoals.add(key);
  const value = scrub(raw);
  const baseline = goalBaseline(input);
  const before = goalDraftValue(input);
  const sessionKey = compatSessKey(input.session);
  const found = ctx.held.found.get(sessionKey);
  if (found?.receipt && before !== value)
    ctx.held.found.set(sessionKey, { ...found, edited: true });
  const cap = goalCap(input.payload);
  sayWhenOver(ctx, key, before, value, cap, (length) => goalOverLimit(length, cap));
  ctx.held.clearActionFeedback(compatSessKey(input.session));
  if (value === '') ctx.held.cleared.add(key);
  else if (value === baseline) ctx.held.cleared.delete(key);
  /* The stored goal typed back over a choice is no change at all; a kept choice would leave Undo hidden and
     Save inert beside a box that still read as edited. */
  const stored = annotationDiscarded(input.annotation)
    ? ''
    : String(input.annotation?.['goal'] || '');
  if (stored.trim() && value === stored) ctx.held.chosen.delete(key);
  ctx.held.goals.set(key, value);
  ctx.held.drop(key);
  ctx.held.drop(intentKey(input.session));
  ctx.held.notify();
  return value;
}

/* A keystroke in one outcome line. A line past the list is created, so a box typed into before the list
   knew it exists still lands in its place. */
export function typeLine(ctx: Ctx, input: DraftInput, index: number, raw: string): string {
  const { held, session, annotation } = input;
  held.clearActionFeedback(compatSessKey(session));
  held.editingGoals.add(goalKey(session));
  const key = linesKey(session);
  const value = scrub(raw);
  const draft = linesDraft(held, session, annotation);
  const cap = heldCap(input.payload);
  sayWhenOver(ctx, `${key}:${String(index)}`, draft[index] ?? '', value, cap, (length) =>
    lineOverLimit(index + 1, length, cap),
  );
  const origins = linesOrigins(held, key, draft);
  while (draft.length <= index) {
    draft.push('');
    origins.push(null);
  }
  draft[index] = value;
  held.lines.set(key, draft);
  held.origins.set(key, origins);
  held.drop(key);
  held.drop(intentKey(session));
  held.notify();
  return value;
}

/* Emptying the box is an edit, not a save: the cleared field then differs from the store, so Save intent
   goes live and the reader commits the clearing deliberately. */
export function clearGoal(ctx: Ctx, input: DraftInput): void {
  const key = goalKey(input.session);
  ctx.held.clearActionFeedback(compatSessKey(input.session));
  ctx.held.cleared.add(key);
  ctx.held.found.delete(compatSessKey(input.session));
  ctx.held.goals.set(key, '');
  ctx.held.chosen.delete(key);
  ctx.held.drop(key);
  ctx.held.drop(intentKey(input.session));
  ctx.held.requestFocus(key);
}

/* Escape in the goal box: drop the draft rather than write the saved value back into it, because the
   render reads the store whenever there is no draft, so this is the one place the two cannot disagree. A
   chosen prompt goes with it. Not under a save still being answered: its words stay in the box. */
export function escapeGoal(ctx: Ctx, input: DraftInput): boolean {
  if (pendingHas(ctx, `${intentKey(input.session)}:save`)) return false;
  const key = goalKey(input.session);
  ctx.held.clearActionFeedback(compatSessKey(input.session));
  ctx.held.cleared.delete(key);
  ctx.held.goals.delete(key);
  ctx.held.chosen.delete(key);
  ctx.held.drop(key);
  ctx.held.drop(intentKey(input.session));
  ctx.held.requestFocus(key);
  return true;
}

/* Escape in a line: the whole list goes back to what is saved, added and removed lines included. The draft
   is one array, and dropping it is the one place the render and the store cannot disagree. */
export function escapeLines(ctx: Ctx, input: DraftInput): boolean {
  if (pendingHas(ctx, `${intentKey(input.session)}:save`)) return false;
  const key = linesKey(input.session);
  ctx.held.clearActionFeedback(compatSessKey(input.session));
  ctx.held.lines.delete(key);
  ctx.held.origins.delete(key);
  ctx.held.drop(key);
  ctx.held.drop(intentKey(input.session));
  ctx.held.requestFocus(`${key}:0`);
  return true;
}

/* A new empty outcome line, focused, or the six-line refusal said in place. */
export function addLine(ctx: Ctx, input: DraftInput): void {
  const { held, session, annotation } = input;
  held.editingGoals.add(goalKey(session));
  held.clearActionFeedback(compatSessKey(session));
  const key = linesKey(session);
  const draft = linesDraft(held, session, annotation);
  const origins = linesOrigins(held, key, draft);
  if (draft.length >= OUTCOME_LINES_MAX) {
    /* Refused in place: nothing is added, and the sentence beside the control is said aloud, because an
       inert control that goes silent reads as a dead one. */
    announce(ctx, key, LINES_FULL);
    return;
  }
  /* An empty list is drawn as one empty box, and a last row nobody has typed in is a box already waiting:
     adding goes to that box rather than stacking a blank above the text the reader is about to type. */
  const last = Math.max(0, draft.length - 1);
  if (!draft.length || !String(draft[last] ?? '').trim()) {
    held.requestFocus(`${key}:${String(last)}`);
    return;
  }
  draft.push('');
  origins.push(null);
  held.lines.set(key, draft);
  held.origins.set(key, origins);
  held.drop(key);
  held.drop(intentKey(session));
  held.requestFocus(`${key}:${String(Math.max(0, draft.length - 1))}`);
}

export function removeLine(input: DraftInput, index: number): void {
  const { held, session, annotation } = input;
  held.clearActionFeedback(compatSessKey(session));
  const key = linesKey(session);
  const draft = linesDraft(held, session, annotation);
  const origins = linesOrigins(held, key, draft);
  draft.splice(index, 1);
  origins.splice(index, 1);
  held.lines.set(key, draft);
  held.origins.set(key, origins);
  held.drop(key);
  held.drop(intentKey(session));
  held.requestFocus(`${key}:${String(Math.max(0, draft.length - 1))}`);
}

/* Undo changes: what Escape does in each box, for both at once. The drafts are dropped rather than
   overwritten with the saved words. Never under a save still being answered: its words stay in the box. */
export function undoChanges(ctx: Ctx, input: DraftInput): void {
  const { held, session } = input;
  held.clearActionFeedback(compatSessKey(session));
  if (pendingHas(ctx, `${intentKey(session)}:save`)) return;
  held.cleared.delete(goalKey(session));
  held.chosen.delete(goalKey(session));
  held.goals.delete(goalKey(session));
  held.drop(goalKey(session));
  held.lines.delete(linesKey(session));
  held.origins.delete(linesKey(session));
  held.drop(linesKey(session));
  held.drop(intentKey(session));
  held.requestFocus(`${intentKey(session)}:undo`);
}

/* Choosing a prompt fills the box and saves nothing: the choice replaces whatever the box held, as a
   pending adoption the reader then saves, edits or undoes. Focus stays on the select, so arrowing through
   it where each arrow is a change previews each prompt in the box without throwing the reader into it. */
export function choosePrompt(
  ctx: Ctx,
  input: DraftInput,
  factId: string,
  choices: readonly {
    readonly factId: string;
    readonly text: string;
    readonly at: number | null;
  }[],
): void {
  if (factId === SESSION_GOAL) {
    takeDetectedGoal(ctx, input);
    return;
  }
  const found = choices.find((choice) => choice.factId === factId);
  if (!found) return;
  const key = goalKey(input.session);
  ctx.held.clearActionFeedback(compatSessKey(input.session));
  ctx.held.cleared.delete(key);
  ctx.held.editingGoals.add(key);
  ctx.held.chosen.set(key, { factId: found.factId, text: found.text, at: found.at });
  ctx.held.goals.delete(key);
  ctx.held.drop(key);
  ctx.held.drop(intentKey(input.session));
  announce(ctx, `${key}:chosen`, INTENT_CHOSEN_SAID);
  ctx.held.requestFocus(`${key}:prompt`);
}

/* The goal the session set with /goal, put in the box as a pending adoption: from the prompt list, or from the
   offer a later /goal earns over saved words. Like a chosen prompt it saves nothing; Save intent records its
   source and time. */
export function takeDetectedGoal(ctx: Ctx, input: DraftInput): void {
  const found = sessionGoalCandidate(input.session);
  if (!found || found.at === null) return;
  const key = goalKey(input.session);
  ctx.held.clearActionFeedback(compatSessKey(input.session));
  ctx.held.cleared.delete(key);
  ctx.held.editingGoals.add(key);
  ctx.held.chosen.set(key, {
    factId: '',
    text: found.text,
    at: found.at,
    cut: found.cut,
    source: SESSION_GOAL,
  });
  ctx.held.goals.delete(key);
  ctx.held.drop(key);
  ctx.held.drop(intentKey(input.session));
  announce(ctx, `${key}:chosen`, INTENT_DETECTED_SAID);
  ctx.held.requestFocus(key);
}

/* "Keep my goal": the offer for this /goal and any older one is declined, and a later /goal asks again. */
export function keepSavedGoal(ctx: Ctx, input: DraftInput): void {
  const found = sessionGoalCandidate(input.session);
  if (!found || found.at === null) return;
  ctx.held.kept.set(goalKey(input.session), found.at);
  ctx.held.requestFocus(goalKey(input.session));
}

/* The selected later direction, kept for the life of the tab. */
export function pickDirection(ctx: Ctx, session: Row, factId: string): void {
  ctx.held.clearActionFeedback(compatSessKey(session));
  ctx.held.picks.set(compatSessKey(session), factId);
  ctx.held.notify();
}

export function openGoalEditor(ctx: Ctx, session: Row): void {
  const key = goalKey(session);
  ctx.held.editingGoals.add(key);
  ctx.held.requestFocus(key);
}
