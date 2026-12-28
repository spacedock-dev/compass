import { expandDurationUnits, formatDurationWords } from '../shell/format';
import { checkoutAge, checkoutEntries } from '../observed/checkout';
import { humanTool } from '../observed/toolName';
import { isRecord } from '../observed/values';
import type { ObservedSession, Row } from '../observed';
import { sessionAge } from '../sessions/age';
import { worktreeOf } from '../sessions/worktree';
import type { Signal } from './model';
import { kindLabel, loopNow } from './text';

/* One reason a session is listed, said the same way on its "Needs you" row and on its own page: what was
   found, the facts behind it, and one thing the reader can do about it today. */

export const SHARED_LABEL = 'Shared project label';

/* Details that carry file names, which keep their own spelling. */
export const AUTHORED_REASONS: ReadonlySet<string> = new Set(['end-dirty', 'stop-dirty']);

export interface SessionReason {
  readonly kind: string;
  readonly label: string;
  readonly detail: string;
  /** The step for a reader with no use for the Activity log. */
  readonly step: string;
  /** The step that sends the reader to the Activity log, and what the log must hold to keep it. */
  readonly log: { readonly needs: 'failure' | 'entry'; readonly step: string } | null;
}

export interface ReasonSource {
  readonly row: ObservedSession;
  readonly source: Row;
  /** The words the list leads with, for a reason that came from a risk signal. */
  readonly label: string;
  readonly signal: Signal | undefined;
  readonly warning: string;
  readonly generated: number | null;
}

/* A terminal is named only where the record says there is one. An ended session's may be closed, and
   `headless` is unpublished on most harnesses. */
function hasTerminal({ row, source }: ReasonSource): boolean {
  return !row.isEnded && (source['headless'] === false || source['focusable'] === true);
}

/* An allow list, on the first layer: a value this page does not know is not evidence nothing is hidden. */
function seesAllWork(visibility: unknown): boolean {
  return visibility === 'linked' || visibility === 'recorded';
}

/* The selector has already decided the launch is quiet, so the counts and the stamp are numbers. The two
   counts cover different work (helpers' launches are in the total only), so only the session's own
   unfinished count is said, and none where it exceeds the total. */
function quietLaunch(source: Row, generated: number | null): string {
  const launches = Number(source['delegated_launches']);
  const open = Number(source['delegated_unpaired']);
  const quiet = formatDurationWords((generated ?? 0) - Number(source['delegated_quiet_since']));
  const counted =
    open <= launches
      ? `${String(open)} background task${open === 1 ? '' : 's'} this session started ${open === 1 ? 'has' : 'have'} no recorded end.`
      : 'Background work this session started has no recorded end.';
  const unseen = seesAllWork(source['delegated_visibility'])
    ? ''
    : ' Compass cannot see all work this session started.';
  return `${counted} Nothing recorded for ${String(quiet)}. A server left running can also show here.${unseen}`;
}

/* A folder Compass could not read cannot be committed in on its say-so, so that step says what to check. */
function uncommitted(label: string, { source, generated }: ReasonSource) {
  const facts = [checkoutEntries(source), checkoutAge(source, generated).replace(/^ · /, '')]
    .filter(Boolean)
    .join(' · ');
  const reading = source['git_reading'];
  return {
    label,
    // With no count the line is the reading's own clause, which has to start as a sentence.
    detail: facts.charAt(0).toUpperCase() + facts.slice(1),
    step:
      isRecord(reading) && reading['state'] === 'unreadable'
        ? 'Check that the session’s folder is still there and can be opened.'
        : 'Open the session’s folder and commit the changes you want to keep.',
    log: null,
  };
}

function sharedStep({ source, generated }: ReasonSource): string {
  const shown = [
    ...(worktreeOf(source) ? ['worktree'] : []),
    ...(sessionAge(source, generated) ? ['start time'] : []),
  ];
  return shown.length
    ? `Check the ${shown.join(' and ')} under the title to be sure this is the session you meant.`
    : 'Check the session ID in Show technical details to be sure this is the session you meant.';
}

/* A reason whose step is to look: in the Activity log where it holds what is looked for, else where the
   session itself is. */
function look(
  from: ReasonSource,
  needs: 'failure' | 'entry',
  inLog: string,
  object: string,
  purpose: string,
): Pick<SessionReason, 'step' | 'log'> {
  const place = hasTerminal(from) ? 'terminal' : 'transcript';
  return {
    step: `${object} in the session’s ${place}${purpose}.`,
    log: { needs, step: inLog },
  };
}

function said(kind: string, from: ReasonSource): Omit<SessionReason, 'kind'> {
  const { row, source, generated } = from;
  switch (kind) {
    case 'end-dirty':
      return uncommitted('Ended with uncommitted work', from);
    case 'stop-dirty':
      return uncommitted('Uncommitted work', from);
    case 'loop': {
      const detail = from.signal?.detail ?? {};
      const now = loopNow({ ...detail, ...(detail.tool ? { tool: humanTool(detail.tool) } : {}) });
      return {
        label: from.label,
        detail: now.note ? `${now.text}. ${now.note}.` : `${now.text}.`,
        ...look(
          from,
          'failure',
          'Check the failures in the Activity log. It may not list every one.',
          'Look at the last failure',
          '',
        ),
      };
    }
    case 'quiet-launch':
      return {
        label: from.label,
        detail: quietLaunch(source, generated),
        step: hasTerminal(from)
          ? 'Look in the session’s terminal to see whether it is still running.'
          : 'Check whether anything this session started is still running on this computer.',
        log: null,
      };
    case 'long-turn':
      return {
        label: from.label,
        detail: expandDurationUnits(row.turnText),
        ...look(
          from,
          'entry',
          'Check the latest activity to see whether it is still moving.',
          'Look',
          ' to see whether it is still moving',
        ),
      };
    case 'attribution':
      return {
        label: from.label,
        detail: 'Compass cannot tell from this whether the session has ended.',
        ...look(
          from,
          'entry',
          'Check the latest activity to see whether it has really ended.',
          'Look',
          ' to see whether it has really ended',
        ),
      };
    case 'collision':
      return { label: SHARED_LABEL, detail: from.warning, step: sharedStep(from), log: null };
    // A kind with no words here has no step, which the walk over `KIND_LABELS` refuses.
    default:
      return { label: from.label, detail: '', step: '', log: null };
  }
}

export function sessionReason(kind: string, from: ReasonSource): SessionReason {
  const reason = said(kind, from);
  return { kind, ...reason, label: reason.label || kindLabel(kind) };
}
