import type { GoalCheckSetting } from '../api/types';
import { isSampleSession } from '../intent/liveMonitor';
import { isRecord, type Row } from '../observed';
import { clock, datedClock, endedAt } from '../observed/values';
import type { SentCheck, Situation } from './GoalCheckCard';

/* What `GET /api/auto-steer` publishes, read strictly: a state this cannot read draws no card, because a card
   that guessed could show words nobody approved. */

const ORDER: readonly GoalCheckSetting[] = ['ask', 'finish', 'keep'];
const SAYS = ['done', 'open', 'changed', 'unsaid'] as const;
type Says = (typeof SAYS)[number];

export interface GoalCheckState {
  readonly on: boolean;
  readonly setting: GoalCheckSetting;
  readonly wordsChanged: boolean;
  readonly paused: boolean;
  readonly stopped: boolean;
  readonly sessionLimit: number | null;
  readonly computerFullUntil: number | null;
  readonly press: { readonly at: number; readonly expired: boolean } | null;
  readonly steppedFrom: GoalCheckSetting | null;
  readonly goal: {
    readonly text: string;
    readonly lines: readonly string[];
    readonly words: string;
  } | null;
  readonly message: string;
  readonly draft: string;
  readonly notes: readonly {
    readonly id: string;
    readonly at: number;
    readonly text: string;
    readonly pressed: boolean;
    readonly notUseful: boolean;
    readonly received: boolean;
    readonly says: readonly { readonly line: string; readonly says: Says }[] | null;
  }[];
}

const isSetting = (value: unknown): value is GoalCheckSetting =>
  (ORDER as readonly unknown[]).includes(value);
const text = (value: unknown): string => (typeof value === 'string' ? value : '');
const stamp = (value: unknown): number | null =>
  typeof value === 'number' && Number.isFinite(value) ? value : null;

function parseNote(value: unknown): GoalCheckState['notes'][number] | null {
  if (!isRecord(value)) return null;
  const at = stamp(value['at']);
  const id = text(value['id']);
  if (at === null || !id) return null;
  const says = value['agent_says'];
  return {
    id,
    at,
    text: text(value['text']),
    pressed: value['pressed'] === true,
    notUseful: value['not_useful'] === true,
    received: value['state'] === 'received',
    says: Array.isArray(says)
      ? says.filter(isRecord).map((one) => ({
          line: text(one['text']),
          // Anything unknown is "didn't say": this never guesses at done.
          says: SAYS.find((word) => word === one['says']) ?? 'unsaid',
        }))
      : null,
  };
}

/** Whether a check can ever go into this session: the board refuses every other harness. */
export function goalCheckShown(session: Row, payload: Row): boolean {
  return (
    session['harness'] === 'claude' &&
    Boolean(session['sid']) &&
    payload['annotate'] === true &&
    endedAt(session) === null &&
    !isSampleSession(session)
  );
}

export function parseGoalCheck(value: unknown): GoalCheckState | null {
  if (!isRecord(value) || typeof value['on'] !== 'boolean' || !isSetting(value['setting']))
    return null;
  const { goal, press, notes } = value;
  const pressedAt = isRecord(press) ? stamp(press['at']) : null;
  const words = isRecord(goal) ? text(goal['words']) : '';
  return {
    on: value['on'],
    setting: value['setting'],
    wordsChanged: value['words_changed'] === true,
    paused: value['paused'] === true,
    stopped: value['stopped'] === true,
    sessionLimit: value['limit'] === 'session-limit' ? stamp(value['automatic_limit']) : null,
    computerFullUntil: stamp(value['machine_full_until']),
    press:
      isRecord(press) && pressedAt !== null
        ? { at: pressedAt, expired: press['expired'] === true }
        : null,
    steppedFrom: isSetting(value['stepped_from']) ? value['stepped_from'] : null,
    goal:
      isRecord(goal) && words
        ? {
            text: text(goal['text']),
            lines: Array.isArray(goal['lines']) ? goal['lines'].map(text).filter(Boolean) : [],
            words,
          }
        : null,
    message: text(value['message']),
    draft: text(value['draft']),
    notes: Array.isArray(notes) ? notes.map(parseNote).filter((note) => note !== null) : [],
  };
}

/** Whether this only turns checks down, which the server takes without the words. */
export const lowers = (from: GoalCheckSetting, to: GoalCheckSetting): boolean =>
  ORDER.indexOf(to) < ORDER.indexOf(from);

/* The one thing the card is waiting on. What stops every check comes before what stops only automatic ones,
   and a stopped agent comes before the limits, because the message to paste is not counted by either. */
export function situationOf(state: GoalCheckState): Situation | undefined {
  if (state.paused) return { kind: 'ai-paused' };
  if (state.wordsChanged) return { kind: 'words-changed' };
  if (state.press && !state.press.expired)
    return { kind: 'asked', since: datedClock(state.press.at) };
  if (state.stopped && state.message) return { kind: 'stopped', message: state.message };
  if (state.computerFullUntil !== null)
    return { kind: 'computer-limit', until: clock(state.computerFullUntil) };
  if (state.press) return { kind: 'lapsed', since: datedClock(state.press.at) };
  if (state.sessionLimit !== null) return { kind: 'session-limit', limit: state.sessionLimit };
  return undefined;
}

/** The checks, newest first. */
export function checksOf(state: GoalCheckState): SentCheck[] {
  return state.notes.toReversed().map((note) => {
    const when = datedClock(note.at);
    return {
      id: note.id,
      sentAt: when === clock(note.at) ? `Today at ${when}` : when,
      text: note.text,
      pressed: note.pressed,
      state: note.received ? 'received' : 'sent',
      notUseful: note.notUseful,
      ...(note.says ? { answers: note.says } : {}),
    };
  });
}
