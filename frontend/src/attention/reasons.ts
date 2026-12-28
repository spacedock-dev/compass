import { expandDurationUnits, formatDurationWords, formatTimestamp } from '../shell/format';
import { checkoutAge, checkoutEntries } from '../observed/checkout';
import { humanTool } from '../observed/toolName';
import type { ObservedSession, Row } from '../observed';
import { worktreeOf } from '../sessions/worktree';
import type { Signal } from './model';
import { kindLabel, loopNow } from './text';

/* One reason a session is listed, said the same way on its "Needs you" row and on its own page: what was
   found, the facts behind it, and one thing the reader can do about it today. */

export const SHARED_LABEL = 'Shared project label';

/* Details that carry file names or another source's sentence, which keep their own spelling. */
export const AUTHORED_REASONS: ReadonlySet<string> = new Set(['end-dirty', 'collision']);

export interface SessionReason {
  readonly kind: string;
  readonly label: string;
  readonly detail: string;
  readonly step: string;
  /** Whether the step can be taken in the page's Activity log. */
  readonly log: boolean;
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

/* The selector has already decided the launch is quiet, so the counts and the stamp are numbers. */
function quietLaunch(source: Row, generated: number | null): string {
  const launches = Number(source['delegated_launches']);
  const open = Number(source['delegated_unpaired']);
  const quiet = formatDurationWords((generated ?? 0) - Number(source['delegated_quiet_since']));
  const many = launches === 1 ? '' : 's';
  const counted =
    launches === 1
      ? '1 background task'
      : `${String(open)} of ${String(launches)} background task${many}`;
  const unseen = ['partial', 'unattributed', 'not-recorded'].includes(
    String(source['delegated_visibility'] || 'not-recorded'),
  )
    ? ' Compass cannot see all work this session started.'
    : '';
  const latest = Number(source['delegated_latest_launch_at']);
  const at = latest > 0 ? formatTimestamp(latest, generated) : null;
  const started = at ? ` The latest one started ${at}.` : '';
  return (
    `${counted} ${open === 1 ? 'has' : 'have'} no recorded end. Nothing recorded for ${String(quiet)}. ` +
    `A server left running can also show here.${started}${unseen}`
  );
}

function said(kind: string, from: ReasonSource): Omit<SessionReason, 'kind'> {
  const { row, source, generated } = from;
  switch (kind) {
    case 'end-dirty':
      return {
        label: 'Ended with uncommitted work',
        detail: [checkoutEntries(source), checkoutAge(source, generated).replace(/^ · /, '')]
          .filter(Boolean)
          .join(' · '),
        step: 'Open the session’s folder and commit the changes you want to keep.',
        log: false,
      };
    case 'loop': {
      const detail = from.signal?.detail ?? {};
      const now = loopNow({ ...detail, ...(detail.tool ? { tool: humanTool(detail.tool) } : {}) });
      return {
        label: from.label,
        detail: now.note ? `${now.text}. ${now.note}.` : now.text,
        step: 'Read the last failure to see whether it still matters.',
        log: true,
      };
    }
    case 'quiet-launch':
      return {
        label: from.label,
        detail: quietLaunch(source, generated),
        step: 'Look in the session’s terminal to see whether it is still running.',
        log: false,
      };
    case 'long-turn':
      return {
        label: from.label,
        detail: expandDurationUnits(row.turnText),
        step: 'Check the latest activity to see whether it is still moving.',
        log: true,
      };
    case 'attribution':
      return {
        label: from.label,
        detail: 'Compass cannot tell from this whether the session has ended.',
        step: 'Check the latest activity to see whether it has really ended.',
        log: true,
      };
    case 'collision':
      return {
        label: SHARED_LABEL,
        detail: from.warning,
        step: `Check the ${worktreeOf(source) ? 'worktree and ' : ''}start time under the title to be sure this is the session you meant.`,
        log: false,
      };
    // A kind with no words here has no step, which the walk over `KIND_LABELS` refuses.
    default:
      return { label: from.label, detail: '', step: '', log: false };
  }
}

export function sessionReason(kind: string, from: ReasonSource): SessionReason {
  const reason = said(kind, from);
  return { kind, ...reason, label: reason.label || kindLabel(kind) };
}
