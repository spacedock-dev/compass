import { CHECKOUT_GONE, checkoutGone, checkoutText } from '../observed/checkout';
import { nextNumber } from '../api/bootstrap';
import { type BoardRisk, delegatedWork, isRecord, promptCopied, type Row } from '../observed';
import { UNCONFIRMED_WAIT_NOTE } from '../observed/session';
import type { RouteInput } from '../router/grammar';
import { expandDurationUnits, formatDurationWords, formatTimestamp } from '../shell/format';
import {
  type AttentionModel,
  type Signal,
  type Subject,
  subjectAge,
  subjectIdentity,
} from './model';

/* The sentences an Attention subject is read through: why it is here, whose outcome it serves, what it
   observes now, what is next and where the claim came from. The legacy page's `nextAttention*` text
   builders, ported with the model and held to them by the same differential. Each returns what the board
   published and a word for what it did not, and none of them reads a clock: an age is the payload's own
   `generated` against a published stamp, so a subject ages only when a new board arrives. */

export const KIND_LABELS = new Map<string, string>([
  ['ask', 'Question waiting'],
  ['input', 'Input signal observed'],
  ['attribution', 'Attribution conflict'],
  ['loop', 'Repeated tool failures'],
  ['quota', 'Quota pressure'],
  ['long-turn', 'Long-running turn'],
  ['collision', 'Label shared across locations'],
  ['checkout', 'Concurrent sessions in one checkout'],
  ['quiet-launch', 'Background work with no recent activity'],
  ['stop-dirty', 'Stop observed with uncommitted work'],
  ['stop-clean', 'Stop observed; git state clean'],
  ['stop-unknown', 'Stop observed; git state not measured'],
  ['end-dirty', 'Session ended with uncommitted work'],
  ['end-clean', 'Session ended; git state clean'],
  ['end-unknown', 'Session ended; git state not measured'],
  ['task', 'Published task'],
]);

const FALLBACK_KIND = 'Source signal observed';

export function kindLabel(kind: string): string {
  return KIND_LABELS.get(kind) ?? FALLBACK_KIND;
}

const text = (value: unknown): string => String(value == null ? '' : value);

export function harnessLabel(model: AttentionModel, harness: unknown): string {
  const key = text(harness);
  const row = model.coverage.gates.rows.find((item) => String((item as Row)['key'] || '') === key);
  const label = text(row && row['label'] != null ? row['label'] : '').trim();
  return label || key || 'Source not identified';
}

function askedAssignment(session: Row | null): string {
  const instruction = session?.['instruction'];
  if (
    !isRecord(instruction) ||
    instruction['label'] !== 'asked' ||
    typeof instruction['text'] !== 'string' ||
    promptCopied(session, 'instruction')
  ) {
    return '';
  }
  return instruction['text'].trim();
}

/* The workflow's goal, but only when every workflow the session reports agrees on one. Two goals is not
   a goal. */
function workflowGoal(session: Row | null): string {
  const spacedock = session?.['spacedock'];
  const workflows =
    isRecord(spacedock) && Array.isArray(spacedock['workflows'])
      ? (spacedock['workflows'] as unknown[])
      : [];
  const goals: string[] = [];
  for (const workflow of workflows) {
    const goal =
      isRecord(workflow) && typeof workflow['goal'] === 'string' ? workflow['goal'].trim() : '';
    if (goal && !goals.includes(goal)) goals.push(goal);
  }
  return goals.length === 1 ? (goals[0] as string) : '';
}

export function identityText(
  subject: Subject | { readonly session: Row | null },
  model: AttentionModel,
): string {
  if ('kind' in subject && subject.kind === 'quota') {
    const identity = subjectIdentity(subject);
    return `${harnessLabel(model, identity?.['harness'])} · ${String((identity && identity['project']) || 'Quota window')}`;
  }
  if ('kind' in subject && subject.kind === 'collision') {
    const detail = subject.signals[0]?.detail ?? {};
    return `${detail.label ? `${detail.label} display label` : 'Across display labels'} · ${String(Number(detail.memberCount) || 0)} exact sessions`;
  }
  const identity = subjectIdentity(subject);
  if (identity) {
    const project = text(identity['project']) || 'Unlabelled display';
    const harness = harnessLabel(model, identity['harness']);
    const sid = text(identity['sid']) || 'identity not reported';
    return `${project} · ${harness} · ${sid}`;
  }
  const ask = 'asks' in subject && Array.isArray(subject.asks) ? (subject.asks[0] ?? null) : null;
  const project = text(ask?.['project']) || 'Unlabelled display';
  const harness = harnessLabel(model, ask?.['harness']);
  const sid = text(ask?.['session_id']) || 'identity not reported';
  return `${project} · ${harness} · ${sid}`;
}

export interface Outcome {
  readonly label: 'OUTCOME' | 'IDENTITY';
  readonly text: string;
}

/* The reader's own assignment when the session was asked one, else the one goal its workflows agree on,
   else only who the subject is: an outcome is never composed. */
export function subjectOutcome(subject: Subject, model: AttentionModel): Outcome {
  const assignment = askedAssignment(subject.session);
  if (assignment) return { label: 'OUTCOME', text: assignment };
  const goal = workflowGoal(subject.session);
  if (goal) return { label: 'OUTCOME', text: goal };
  return { label: 'IDENTITY', text: identityText(subject, model) };
}

function attributionNow(detail: Signal['detail'], generated: number | null): string {
  if (detail.ask && detail.owner) {
    const askProject = text(detail.ask['project']);
    const ownerProject = text(detail.owner['project']);
    return `Sources disagree · request display label: ${askProject} · session display label: ${ownerProject}`;
  }
  const readings: string[] = [];
  if (detail.state) readings.push(`state: ${detail.state}`);
  if (detail.active === true) readings.push('active: true');
  const stop = formatTimestamp(detail.finishedAt, generated);
  if (stop) readings.push(`stop observed ${stop}`);
  if (detail.dirty != null) readings.push(`dirty: ${String(detail.dirty)}`);
  if (detail.changed != null) readings.push(`changed entries: ${String(detail.changed)}`);
  return readings.length ? `Sources disagree · ${readings.join(' · ')}` : 'Sources disagree';
}

/* Shared by the stop and end kinds because the git half of the sentence is the same reading either way;
   only what happened to the session differs. */
function closeText(kind: string, detail: Signal['detail'], generated: number | null): string {
  if (kind.endsWith('-dirty'))
    return checkoutText(
      detail.checkout ?? { changed: detail.changedEntries ?? undefined },
      generated,
    );
  if (checkoutGone(detail.checkout ?? {})) return CHECKOUT_GONE;
  if (kind.endsWith('-clean')) return 'Git state reported clean';
  return 'Git state was not measured';
}

export function dirtyEndText(detail: Signal['detail'], generated: number | null): string {
  return `${kindLabel('end-dirty')}: ${closeText('end-dirty', detail, generated)}`;
}

export interface NowRow {
  readonly text: string;
  readonly note: string;
}

export function inputNow(session: Row | null): NowRow {
  const text = String(session?.['state_detail'] || '').trim() || 'Needs-input state reported';
  const note = session?.['wait_unconfirmed'] ? expandDurationUnits(UNCONFIRMED_WAIT_NOTE) : '';
  return { text, note };
}

/* The record keeps only the last failing tool, so the count is never charged to it: a turn's failures
   can come from several tools. The longest run is said when it is smaller than the total. */
export function loopNow(detail: Signal['detail']): NowRow {
  const tool = text(detail.tool).trim();
  const recent = tool ? `, most recently ${tool}` : '';
  const note = detail.recovered === true ? 'Later calls worked' : '';
  const run = detail.errors as number;
  // Calls sent together are one try, and with no turn total the run of tries is all there is.
  if (detail.triesOnly === true) {
    const tries = `${String(run)} failed tries in a row`;
    return { text: tool ? `${tries} (most recently ${tool})` : tries, note };
  }
  // The model passes the turn total only where it is bigger than the peak run.
  const split = detail.failures != null;
  const total = detail.failures ?? run;
  const calls = `${String(total)} tool ${total === 1 ? 'call' : 'calls'} failed`;
  const inARow = !split && detail.together !== true && total > 1 ? ' in a row' : '';
  const barren = detail.barren === true ? ', and nothing succeeded' : '';
  const longest =
    split && run > 1
      ? `. The longest run was ${String(run)}${detail.together ? ' tries' : ''} in a row`
      : '';
  return { text: `${calls}${inARow}${recent}${barren}${longest}`, note };
}

function signalNow(signal: Signal, subject: Subject, model: AttentionModel): NowRow {
  const detail = signal.detail;
  if (signal.kind === 'ask') {
    const ask = detail.ask;
    const question = text(ask?.['question']).trim();
    const choices = ask?.['options'];
    const options = Array.isArray(choices) ? choices.length : 0;
    return { text: question, note: options ? `${String(options)} published options` : '' };
  }
  if (signal.kind === 'input') return inputNow(subject.session);
  if (signal.kind === 'attribution') {
    return { text: attributionNow(detail, model.generated), note: '' };
  }
  if (signal.kind === 'loop') return loopNow(detail);
  if (signal.kind === 'quota') {
    /* The pace is stated beside the level whenever it was measured, because the level alone cannot say
       why a row at 34% is here and a row at 88% is not. */
    const pace = nextNumber(detail.paceRatio);
    return {
      text:
        pace === null
          ? `${String(detail.pct)}% reported`
          : `${String(detail.pct)}% reported, ${pace.toFixed(1)}× the pace this window sustains`,
      note: '',
    };
  }
  if (signal.kind === 'long-turn') {
    const session = subject.session ?? detail.session ?? {};
    const state = text(session['state_detail'] || 'Working').trim() || 'Working';
    const turn = session['turn'];
    const elapsed =
      isRecord(turn) && typeof turn['elapsed_h'] === 'string' ? turn['elapsed_h'].trim() : '';
    return {
      text: elapsed ? `${state} · ${expandDurationUnits(elapsed)} elapsed` : state,
      note: '',
    };
  }
  if (signal.kind === 'quiet-launch') {
    return {
      text: delegatedAttentionText(detail.session, model.generated),
      note: 'Recorded activity only; not a process check.',
    };
  }
  if (signal.kind === 'collision' || signal.kind === 'checkout') {
    return {
      text: text(detail.text),
      note: 'Compare title, worktree, id and start time',
    };
  }
  if (signal.kind.startsWith('stop-'))
    return { text: closeText(signal.kind, detail, model.generated), note: '' };
  if (signal.kind.startsWith('end-')) {
    /* The age of the END and never of the stop: they are different moments, and an ended row usually
       carries no stop at all. */
    const since = formatTimestamp(detail.endedAt, model.generated, { style: 'same-day-relative' });
    const sentence = closeText(signal.kind, detail, model.generated);
    return {
      text: since ? `${sentence} · ended ${since}` : sentence,
      note: 'This session id reported its own end',
    };
  }
  if (signal.kind === 'task') {
    return {
      text: subject.checkpoint?.status === 'in_progress' ? 'In progress' : 'Pending',
      note: '',
    };
  }
  return { text: 'Source signal observed', note: '' };
}

/* A task may stay attached to a stronger signal on its own session. Location warnings never own it. */
function signalAttribution(signal: Signal, model: AttentionModel): string {
  const session = signal.detail.session;
  return session ? identityText({ session }, model) : '';
}

export function subjectNow(subject: Subject, model: AttentionModel): NowRow[] {
  const rows: NowRow[] = [];
  for (const [index, signal] of subject.signals.entries()) {
    if (signal.kind === 'task' && subject.primaryKind !== 'task') continue;
    const row = signalNow(signal, subject, model);
    if (!row.text) continue;
    const secondary = index > 0;
    const label = kindLabel(signal.kind);
    const attribution = signalAttribution(signal, model);
    const prefix = [attribution, secondary ? label : ''].filter(Boolean).join(' · ');
    rows.push({ ...row, text: prefix ? `${prefix}: ${row.text}` : row.text });
  }
  return rows;
}

function checkpointText(subject: Subject, generated: number | null): string {
  const checkpoint = subject.checkpoint;
  if (!checkpoint) return '';
  const task = text(checkpoint.activeForm || checkpoint.subject).trim();
  if (task) return task;
  const reset = formatTimestamp(checkpoint.resetAt, generated, { style: 'clock' });
  return reset ? `Reset ${reset}` : '';
}

export function checkpointRows(subject: Subject, model: AttentionModel): string[] {
  const rows: string[] = [];
  for (const signal of subject.signals) {
    if (signal.kind !== 'task') continue;
    const task = signal.detail.task;
    const label = text(task && (task['activeForm'] || task['subject'])).trim();
    if (!label) continue;
    const attribution = signalAttribution(signal, model);
    rows.push(attribution ? `${attribution}: ${label}` : label);
  }
  if (rows.length) return rows;
  const checkpoint = checkpointText(subject, model.generated);
  return checkpoint ? [checkpoint] : [];
}

export function subjectSource(subject: Subject, model: AttentionModel): string {
  const identity = subjectIdentity(subject);
  const ask = subject.asks[0] ?? null;
  const harness = (identity && identity['harness']) || (ask && ask['harness']) || '';
  const parts: string[] = [];
  if (subject.responsibility) parts.push(subject.responsibility);
  parts.push(harnessLabel(model, harness));
  if (subject.section === 'needs') {
    const age = formatDurationWords(subjectAge(subject, model.generated));
    if (age) parts.push(`waiting ${age}`);
  }
  if (subject.section === 'close') {
    const stop = formatTimestamp(subject.signals[0]?.detail.finishedAt, model.generated);
    if (stop) parts.push(`stop observed ${stop}`);
  }
  return parts.join(' · ');
}

export function riskSourceText(risk: BoardRisk): string {
  const age = formatDurationWords(risk.waitAge);
  return `source · ${risk.src}${age ? ` · waiting ${age}` : ''}`;
}

export function delegatedAttentionText(session: Row | undefined, generated: number | null): string {
  return delegatedWork(session, generated, (stamp) => formatTimestamp(stamp, generated)).text;
}

/* The session a subject opens, or the Sessions list when the subject names none exactly. A display id is
   never a route: it needs a project and a sid. */
export function subjectRoute(subject: Subject): RouteInput {
  if (subject.kind === 'collision')
    return subject.identity?.project
      ? { view: 'project', project: subject.identity.project }
      : { view: 'sessions' };
  const identity = subjectIdentity(subject);
  const project = text(identity && identity['project']);
  const harness = text(identity && identity['harness']);
  const sid = text(identity && identity['sid']);
  return project && sid
    ? { view: 'session', project, harness, session: sid }
    : { view: 'sessions' };
}

export function subjectTitle(subject: Subject): {
  readonly title: string;
  readonly secondary: string;
} {
  const extra = subject.signals.length - 1;
  return {
    title: kindLabel(subject.primaryKind),
    secondary:
      extra > 0 ? ` · ${String(extra)} additional source signal${extra === 1 ? '' : 's'}` : '',
  };
}
