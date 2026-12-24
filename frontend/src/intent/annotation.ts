import { nextNumber } from '../api/bootstrap';
import { durationSince, isRecord, type Row } from '../observed';
import { PROMPT_SOURCES } from '../sessions/intent';

/* The annotation a session row carries, read the way the legacy page reads it, and the small sentences
   built from it that the Intent log and the session page's Intent section both print. One reader for
   both, because two readings of one record is how the two surfaces came to say different things about
   the same words. Nothing here fetches or holds reader state. */

export type Annotation = Readonly<Record<string, unknown>>;

/* The fields a row publishes, spelt as `annotation_view.published` spells them (the legacy page derives its
   own copy from the same list). `known` below tests exactly these, so a field this list lacks is one the
   page would never notice arriving. */
export const ANNOTATION_FIELDS: readonly string[] = [
  'goal',
  'goal_why',
  'lines_why',
  'line_1',
  'line_1_source',
  'line_1_source_id',
  'line_2',
  'line_2_source',
  'line_2_source_id',
  'line_3',
  'line_3_source',
  'line_3_source_id',
  'line_4',
  'line_4_source',
  'line_4_source_id',
  'line_5',
  'line_5_source',
  'line_5_source_id',
  'line_6',
  'line_6_source',
  'line_6_source_id',
  'revision',
  'revision_count',
  'at',
  'goal_source',
  'goal_source_at',
  'goal_saved_at',
  'window_start',
  'binding_why',
  'settled_at',
  'settled_through',
  'settled_revision',
  'settled_facts',
  'settled_before',
  'assessment',
  'reading_count',
  'reading_withheld',
  'reading_withheld_at',
  'reading_refused',
  'not_accurate',
  'prior_departures',
  'discarded_at',
  'discarded_why',
];

/* The row's annotation, or null when it published none. Null is "nothing was typed AND no reason was
   published", which is a row from a build older than the field set and not an unannotated session: an
   unannotated row carries its absence sentences. */
export function annotationOf(session: Row | null | undefined): Annotation | null {
  if (!session) return null;
  const known = ANNOTATION_FIELDS.some((name) => {
    const value = session[`annotation_${name}`];
    return value !== undefined && value !== null && value !== '' && value !== 0;
  });
  if (!known) return null;
  return Object.fromEntries(
    ANNOTATION_FIELDS.filter(
      (name) =>
        !['settled_facts', 'settled_before'].includes(name) ||
        session[`annotation_${name}`] != null,
    ).map((name) => [name, session[`annotation_${name}`]]),
  );
}

/* The store's own bound on a line, six, spelt as `reading_records.MAX_OUTCOME_LINES` spells it. */
export const OUTCOME_LINES_MAX = 6;

export interface OutcomeLine {
  readonly k: number;
  readonly text: string;
  readonly source: string;
  readonly sourceId: string;
}

/* The expected outcome's lines, in order, as the store publishes them: flat `line_<k>` fields. A blank
   slot is not a line. */
export function annotationLines(annotation: Annotation | null | undefined): OutcomeLine[] {
  const lines: OutcomeLine[] = [];
  for (let k = 1; k <= OUTCOME_LINES_MAX; k += 1) {
    const text = String(annotation?.[`line_${String(k)}`] || '');
    if (!text.trim()) continue;
    lines.push({
      k,
      text,
      source: String(annotation?.[`line_${String(k)}_source`] || 'typed'),
      sourceId: String(annotation?.[`line_${String(k)}_source_id`] || ''),
    });
  }
  return lines;
}

/* Where a line came from, in the reader's words, for a surface with no record to number against. */
export function outcomeLineSource(line: Pick<OutcomeLine, 'source'> | null | undefined): string {
  return line?.source === 'entry' ? 'added from an entry' : 'typed';
}

/* Whether a row is a discard record rather than words. Absence, presence and discarded are three
   states: a caller that tested only `revision_count` would fold the first and third together. */
export function annotationDiscarded(annotation: Annotation | null | undefined): boolean {
  return nextNumber(annotation?.['discarded_at']) !== null;
}

export function discardStamp(
  annotation: Annotation | null | undefined,
  generated: number | null,
): string {
  if (!annotationDiscarded(annotation)) return '';
  const age = durationSince(generated, annotation?.['discarded_at']);
  return age === null ? 'discarded, and when was not recorded' : `discarded ${age} ago`;
}

/* The record's account, and the second sentence only where a raise still quotes the words it says are
   gone. Chosen from the published sentences and never composed, because they claim things about two
   stores this page cannot check. */
export function discardAccount(
  annotation: Annotation | null | undefined,
  departures: unknown,
  published: Row,
  /* False while the result of the discard just pressed stands: it says the same thing, so the record waits
     for the result to lapse rather than repeating it beside it. */
  withRecord = true,
): string[] {
  if (!annotation || !annotationDiscarded(annotation)) return [];
  const record = withRecord ? String(annotation['discarded_why'] || published['record'] || '') : '';
  const rows = Array.isArray(departures) ? departures : [];
  const standing = rows.length ? String(published['record_standing'] || '') : '';
  return [record, standing].filter(Boolean);
}

/* When the words were saved, and whether the store has started dropping the oldest. Never a revision
   number: nothing else on the page names one, and a reader cannot act on "4 of 16". Past the store's bound
   the sentence says older saves are gone, which is what the pair of numbers was there to say. */
export function revisionLine(
  annotation: Annotation | null | undefined,
  generated: number | null,
): string {
  const revision = nextNumber(annotation?.['revision']);
  const count = nextNumber(annotation?.['revision_count']);
  if (revision === null || count === null || count <= 0) return '';
  const age = durationSince(generated, annotation?.['at']);
  const goalSource = annotation?.['goal_source'];
  const verb = PROMPT_SOURCES.includes(goalSource as string) ? 'saved' : 'typed';
  const when = age === null ? `${verb}, when not recorded` : `${verb} ${age} ago`;
  return revision > count ? `${when} · older saves dropped` : when;
}

/* The store's own character class, character for character. `rows.safe_text` turns every run of
   these into ONE space, so a pasted line break was already gone at the save while the box still showed
   it. Collapsing here makes the box show what will be stored. The class is assembled from parts because
   the lint rule that forbids a control character in a pattern reads literals, and this one is the point. */
const UNSAFE_CLASS = [
  '\\u0000-\\u001f',
  '\\u007f-\\u009f',
  '\\u061c',
  '\\u200b',
  '\\u200e',
  '\\u200f',
  '\\u2028',
  '\\u2029',
  '\\u202a-\\u202e',
  '\\u2066-\\u2069',
].join('');
export const HELD_UNSAFE = new RegExp(`[${UNSAFE_CLASS}]+`, 'g');

export function scrub(text: string): string {
  return text.replace(HELD_UNSAFE, ' ');
}

export { stripPasteWrapper } from '../api/paste';

/* The rule in a direction: its first line, and within that its first sentence, so a message that goes on to
   say what to do next ("run the targeted tests, and push") does not become a standing line or the goal. A
   message with no sentence break is its own rule, whole. The reader edits what this offers; it is where
   they start, never what is saved without them. */
export function trimToRule(text: string): string {
  const first = text.split(/\r?\n/).find((part) => part.trim()) ?? '';
  const line = first.replace(/^\s*(?:\d+[.)]|[-*\u2022])\s+/, '').trim();
  // A stop after an abbreviation or a bare opener ("Yes.") is not the end of a rule: a
  // sentence under three words runs on to the next stop, or to the end of the line.
  for (const stop of line.matchAll(/[.!?](?=\s|$)/g)) {
    const head = line.slice(0, stop.index + 1);
    if (/(?:^|\s)(?:e\.g|i\.e|vs|etc)\.$/i.test(head)) continue;
    if (head.split(/\s+/).length < 3) continue;
    return head;
  }
  return line;
}

/* The server's own cap on a typed box, published as `annotate_cap`, and 800 where it did not publish one. */
export const HELD_CAP_DEFAULT = 800;

export function heldCap(payload: Row | null | undefined): number {
  const cap = nextNumber(payload?.['annotate_cap']);
  return cap !== null && cap > 0 ? Math.round(cap) : HELD_CAP_DEFAULT;
}

/* The goal's own cap, published as `annotate_goal_cap` (1,000 since 2026-10-27), so a chosen prompt fits whole.
   An outcome line keeps `heldCap`. Where none was published the line's cap stands: a box that says words fit
   when the store would clip them is the failure the published bound exists to prevent. */
export function goalCap(payload: Row | null | undefined): number {
  const cap = nextNumber(payload?.['annotate_goal_cap']);
  return cap !== null && cap > 0 ? Math.round(cap) : heldCap(payload);
}

/* The server's sentence while the annotation store cannot be read, or "". While it stands, no box may say
   nothing was typed: the words may be on disk in a file this build could not read. */
export function storeUnreadable(payload: Row | null | undefined): string {
  return String(payload?.['annotate_unreadable'] || '');
}

/* "Saved goal unavailable" for one session: its entry was written by a newer build and this one cannot show
   it (`annotation_goal_unreadable`, read from the same pass as the store). The row says the same, and
   nothing here may draft a prompt or say no goal was typed over words that exist. */
export const GOAL_UNAVAILABLE = 'Saved goal unavailable';
export const goalUnavailable = (session: Row | null | undefined): boolean =>
  session?.['annotation_goal_unreadable'] === true;

export function annotateOn(payload: Row | null | undefined): boolean {
  return isRecord(payload) && payload['annotate'] === true;
}

/* Python counts code points, so emoji consume one character of the store's bound too. */
export function characterCount(text: string): number {
  return [...text].length;
}
