import { formatDurationWords, observationAge } from '../shell/format';
import { isRecord, type Row } from './values';

/* What the board says about an ended session's uncommitted work. `terminal_sessions.py` says the
   same words from the same fields. */

/* A reading older than this says when it was taken: two of the server's one-minute re-reads. */
const STALE_SECONDS = 120;

export const CHECKOUT_GONE = 'The checkout read at the end is no longer there';

export function changedEntries(count: number): string {
  /* One `git status --porcelain` line is a change and not always a file: an untracked folder is one line. */
  return `${String(count)} ${count === 1 ? 'change' : 'changes'}`;
}

export function checkoutGone(source: Row): boolean {
  const reading = source['git_reading'];
  return isRecord(reading) && reading['state'] === 'gone';
}

/* What qualifies a git reading that may not be current, or nothing. */
export function checkoutAge(source: Row, generated: number | null): string {
  const reading = source['git_reading'];
  if (!isRecord(reading)) return '';
  const age = observationAge(generated, reading['read_at']);
  const since = age === null ? null : formatDurationWords(age);
  if (reading['state'] === 'unreadable')
    return ` · the checkout could not be read${since ? `; last read ${since} ago` : ''}`;
  return age === null || age < STALE_SECONDS ? '' : ` · read ${String(since)} ago`;
}

/* The count and, where the board was sent them, the first names; nothing without a count. */
export function checkoutEntries(source: Row): string | null {
  const count = source['changed'];
  if (typeof count !== 'number' || !Number.isInteger(count) || count < 0) return null;
  const names = Array.isArray(source['checkout_names']) ? source['checkout_names'].map(String) : [];
  if (!names.length) return changedEntries(count);
  const rest = count > names.length ? ` and ${String(count - names.length)} more` : '';
  return `${changedEntries(count)}: ${names.join(', ')}${rest}`;
}

export function checkoutText(source: Row, generated: number | null): string {
  return (checkoutEntries(source) ?? 'Uncommitted work observed') + checkoutAge(source, generated);
}

/* File names arrive beside the rows, never on one, so that no model prompt built from a row on the
   server can carry them. The page puts each list back on its row. */
export function attachCheckoutNames<T>(payload: T): T {
  if (!isRecord(payload)) return payload;
  const files = payload['checkout_files'];
  const sessions = payload['sessions'];
  if (!Array.isArray(files) || !Array.isArray(sessions)) return payload;
  const key = (row: Row) => JSON.stringify([row['harness'], row['sid']]);
  const named = new Map(
    files
      .filter(isRecord)
      .map((entry) => [
        key(entry),
        Array.isArray(entry['names'])
          ? entry['names'].filter((name) => typeof name === 'string')
          : [],
      ]),
  );
  return {
    ...payload,
    sessions: sessions.map((row: unknown) => {
      const names = isRecord(row) ? named.get(key(row)) : undefined;
      return isRecord(row) && names?.length ? { ...row, checkout_names: names } : row;
    }),
  };
}
