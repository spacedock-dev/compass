import { groupOf, groupName } from './declared';
import { unmeasuredLocationNote, measuredLocation } from '../observed/location';
import { nextNumber } from '../api/bootstrap';
import { SHOWN } from '../language/glossary';
import { isRecord, promptCopied, trimmed, type Row } from '../observed';
import { assignmentOf, firstPromptSource, PROMPT_SENT, sessionInstruction } from './intent';
import { SESSION_LIST_WORDS, SESSION_ROW_WORDS } from '../language/glossary';
import {
  checkedAgainstCurrentWords,
  hasSavedWords,
  noGoalYet,
  type GoalCell,
  rowState,
  type SessionRow,
  type RowLevel,
  type SessionsContext,
  type SessionsScreen,
  type StateSegment,
} from './rows';
import { worktreeOf } from './worktree';

/* Sessions search and filters, as data: which drawn rows a reader's words and choices keep, how many each
   choice would keep, and what the choices hide. A pure function of the rows the screen draws, so every
   count is derived from the rows rendered and none is authored. The rules and their copy belong to
   docs/design-sessions-search.md#how-filters-combine-and-count and the sections after it. */

export type DateField = 'started' | 'active';
export type When = 'any' | 'hour' | 'today' | 'yesterday' | 'week' | 'unstamped';
export type Facet =
  'project' | 'group' | 'harness' | 'headless' | 'state' | 'drift' | 'goal' | 'progress';
export type DriftValue = 'recorded' | 'checked' | 'unchecked';
export type GoalValue = 'saved' | 'drafted' | 'none';
export type SessionSegment = 'all' | 'worth' | StateSegment;

export const SEGMENT_LABELS: Readonly<Record<SessionSegment, string>> = {
  all: SESSION_LIST_WORDS.allTab,
  waiting: SESSION_ROW_WORDS.waitingOnYou,
  worth: SESSION_ROW_WORDS.worthALook,
  working: SESSION_ROW_WORDS.working,
  quiet: SESSION_ROW_WORDS.quiet,
  ended: SESSION_ROW_WORDS.ended,
};

export interface FilterState {
  readonly segment: SessionSegment;
  readonly byGroup: boolean;
  readonly group: readonly string[];
  readonly query: string;
  readonly dateField: DateField;
  readonly when: When;
  readonly includeUnstamped: boolean;
  readonly project: readonly string[];
  readonly harness: readonly string[];
  readonly headless: readonly string[];
  readonly state: readonly string[];
  readonly progress: readonly string[];
  readonly drift: readonly string[];
  readonly goal: readonly string[];
}

export const EMPTY_FILTERS: FilterState = {
  segment: 'all',
  byGroup: false,
  group: [],
  query: '',
  dateField: 'started',
  when: 'any',
  includeUnstamped: false,
  project: [],
  harness: [],
  headless: [],
  state: [],
  progress: [],
  drift: [],
  goal: [],
};

export const FACETS: readonly Facet[] = [
  'project',
  'group',
  'harness',
  'headless',
  'state',
  'drift',
  'goal',
  'progress',
];
export const QUERY_LIMIT = 200;

/* Fixed orders, so a poll never moves an option under the pointer. */
export const STATE_VALUES = [
  'Waiting on you',
  'Working',
  'Quiet',
  'Ended',
  'Waiting on child',
  'State not published',
] as const;
export const DRIFT_OPTIONS: readonly { readonly value: DriftValue; readonly label: string }[] = [
  { value: 'recorded', label: SESSION_LIST_WORDS.departureRecorded },
  { value: 'checked', label: 'Checked against your current words, none recorded' },
  { value: 'unchecked', label: 'Not checked against your current words' },
];
export const PROGRESS_OPTIONS = [
  { value: 'medium', label: SESSION_ROW_WORDS.slightlyOffCourse },
  { value: 'high', label: SESSION_ROW_WORDS.offCourse },
  { value: 'extreme', label: SESSION_ROW_WORDS.wayOffCourse },
  { value: 'no-goal', label: SESSION_ROW_WORDS.noGoalYet },
] as const;

type ProgressValue = 'no-goal' | 'has-goal';

/* The Progress check chip's "No goal yet" and the Goal source chip's are one predicate, `noGoalYet` in
   rows.ts, so both keep exactly the rows whose Goal cell reads No goal yet. A drafted row is a goal the
   reader can check, so it is "has goal" here, as it is for the row's Not checked yet. Null where the board
   publishes nothing to partition. */
function progressValue(
  source: Row | undefined,
  context: SessionsContext,
  goal: GoalCell,
): ProgressValue | null {
  if (noGoalYet(source, context, goal)) return 'no-goal';
  if (!context.annotate || context.unreadable || !source) return null;
  if (source['annotation_goal_unreadable'] === true) return null;
  const discarded = nextNumber(source['annotation_discarded_at']);
  return typeof source['annotation_goal'] === 'string' &&
    (hasSavedWords(source) ||
      trimmed(source['annotation_goal_why']) ||
      (discarded !== null && discarded > 0))
    ? 'has-goal'
    : null;
}

export const GOAL_OPTIONS: readonly { readonly value: GoalValue; readonly label: string }[] = [
  { value: 'saved', label: 'Goal saved' },
  { value: 'drafted', label: 'Drafted from a prompt, not saved' },
  { value: 'none', label: SESSION_ROW_WORDS.noGoalYet },
];
export const HEADLESS_OPTIONS = [
  { value: 'headless', label: 'Headless' },
  { value: 'other', label: 'Interactive or unknown' },
] as const;
export const WHENS: readonly When[] = ['any', 'hour', 'today', 'yesterday', 'week', 'unstamped'];
const WHEN_LABELS: Readonly<Record<Exclude<When, 'unstamped'>, string>> = {
  any: 'Any time',
  hour: 'Last hour',
  today: 'Today',
  yesterday: 'Yesterday',
  week: 'Last 7 days',
};

export function whenLabel(when: When, field: DateField): string {
  if (when === 'unstamped')
    return field === 'started' ? 'Start not published' : 'Activity time not published';
  return WHEN_LABELS[when];
}

export const dateFieldLabel = (field: DateField): string =>
  field === 'started' ? 'Started' : 'Last active';

export const collator = new Intl.Collator('en');

/* "A", "A and B", "A, B and C". */
export function joinNames(names: readonly string[]): string {
  if (names.length <= 1) return names[0] ?? '';
  return `${names.slice(0, -1).join(', ')} and ${names[names.length - 1] ?? ''}`;
}

const plural = (count: number, one: string, many: string): string =>
  `${String(count)} ${count === 1 ? one : many}`;

/* ---- Words ---- */

/* Case and accents fold away (NFKD with the combining marks removed), and runs of space read as one. */
export function normalize(text: string): string {
  return text.normalize('NFKD').replace(/\p{M}/gu, '').toLowerCase().replace(/\s+/g, ' ').trim();
}

/* The reader's words as terms: a "quoted phrase" is one term, and every term must match somewhere. */
export function queryTerms(query: string): string[] {
  const terms: string[] = [];
  for (const match of query.slice(0, QUERY_LIMIT).matchAll(/"([^"]*)"|(\S+)/g)) {
    const term = normalize((match[1] ?? match[2] ?? '').replace(/"/g, ''));
    if (term) terms.push(term);
  }
  return terms;
}

/* A run this long of id characters may be a pasted session id; a shorter one would match too many. */
const ID_TERM = /^[0-9a-z_-]{6,}$/;

interface Field {
  readonly name: string;
  readonly text: string;
  readonly folded: string;
}

const field = (name: string, value: unknown): Field | null => {
  const text = typeof value === 'string' ? value.replace(/\s+/g, ' ').trim() : '';
  return text ? { name, text, folded: normalize(text) } : null;
};

/* What a reader would have to open the session to see, named the way the hint says it. */
const HIDDEN = {
  first: 'your first prompt',
  sent: 'the message another session sent',
  latest: 'your latest prompt',
  slashGoal: 'its /goal',
  outcome: 'your expected outcome',
  task: 'a task',
  currentTask: 'its current task',
} as const;

export interface Stamp {
  readonly at: number;
  /** The first message's time stands in for a start the harness did not publish. */
  readonly fromFirstMessage: boolean;
}

/* The order `SessionAge` reads: the published start, then the first message. */
export function startStamp(source: Row | undefined): Stamp | null {
  const started = nextNumber(source?.['started_at']);
  if (started !== null && started > 0) return { at: started, fromFirstMessage: false };
  const first = nextNumber(source?.['first_prompt_at']);
  return first !== null && first > 0 ? { at: first, fromFirstMessage: true } : null;
}

export function activityStamp(source: Row | undefined): Stamp | null {
  const at = nextNumber(source?.['last_activity']);
  return at !== null && at > 0 ? { at, fromFirstMessage: false } : null;
}

export interface IndexedRow {
  readonly row: SessionRow;
  readonly shown: readonly Field[];
  readonly hidden: readonly Field[];
  readonly sid: string;
  readonly state: string;
  /** Null while the annotation store is off or unreadable: nothing is published to partition. */
  readonly drift: DriftValue | null;
  readonly goal: GoalValue | null;
  readonly progress: ProgressValue | null;
  readonly progressLevel: RowLevel | null;
  readonly started: Stamp | null;
  readonly active: Stamp | null;
}

/* Built once per payload, so a keystroke folds no text. Placeholder sentences ("No goal yet", "Title not
   published") are never fields, because a reader searching for them would match a fact nobody published.
   The current task is shown only where the row draws it (`assignmentOf`, on an active row); a history row
   does not, so a match there is named in a hint like any other field the row does not show. */
export function indexRow(row: SessionRow, context: SessionsContext): IndexedRow {
  const readable = context.annotate && !context.unreadable;
  const { session, source, goal } = row;
  const titleShown = session.titleKnown ? session.titleText : '';
  const fallback = !session.titleKnown && session.promptKnown ? session.promptText : '';
  const task = sessionInstruction(source, 'asked');
  const drawnTask = row.history ? '' : assignmentOf(source);
  const shown = [
    field('title', titleShown || fallback),
    field('goal', goal.known ? goal.text : ''),
    field('task', drawnTask),
    field('project', session.project),
    field('group', groupOf(source)),
    field('worktree', worktreeOf(source)),
    field('harness', row.harnessLabel),
  ].filter((one): one is Field => one !== null);
  const first =
    source && source['first_prompt_control'] !== true && !promptCopied(source, 'first_prompt')
      ? field(
          firstPromptSource(source) === PROMPT_SENT ? HIDDEN.sent : HIDDEN.first,
          source['first_prompt'],
        )
      : null;
  const latest =
    source && session.titleKnown && !promptCopied(source, 'last_prompt')
      ? field(HIDDEN.latest, source['last_prompt'])
      : null;
  const stated = source?.['session_goal'];
  const outcome = [1, 2, 3, 4, 5, 6].map((n) =>
    field(HIDDEN.outcome, source?.[`annotation_line_${String(n)}`]),
  );
  const tasks = Array.isArray(source?.['tasks'])
    ? (source['tasks'] as unknown[]).map((one) =>
        field(HIDDEN.task, isRecord(one) ? one['subject'] : ''),
      )
    : [];
  const hidden = [
    first,
    latest,
    drawnTask ? null : field(HIDDEN.currentTask, task ? task['text'] : ''),
    field(HIDDEN.slashGoal, isRecord(stated) ? stated['text'] : ''),
    ...outcome,
    ...tasks,
  ].filter((one): one is Field => one !== null);
  const progress = readable ? progressValue(source, context, goal) : null;
  const checked = checkedAgainstCurrentWords(source, context);
  const level = row.progress;
  return {
    row,
    shown,
    hidden,
    sid: normalize(session.sid),
    state: rowState(session),
    progress,
    progressLevel: level === 'medium' || level === 'high' || level === 'extreme' ? level : null,
    drift: !readable ? null : row.drift ? 'recorded' : checked ? 'checked' : 'unchecked',
    goal:
      progress === null ? null : hasSavedWords(source) ? 'saved' : goal.known ? 'drafted' : 'none',
    started: startStamp(source),
    active: activityStamp(source),
  };
}

export function indexScreen(screen: SessionsScreen): IndexedRow[] {
  return [...screen.active, ...screen.history].map((row) => indexRow(row, screen.context));
}

const EXCERPT = 80;

/* About eighty characters of the field around the match, so the reader can tell which prompt it was. */
export function excerpt(text: string, term: string): string {
  if (text.length <= EXCERPT) return text;
  const folded = normalize(text);
  // Folding keeps the length for most text; where it does not, the excerpt starts at the beginning.
  const at = folded.length === text.length ? Math.max(0, folded.indexOf(term)) : 0;
  const start = Math.max(0, Math.min(at - 20, text.length - EXCERPT));
  const end = Math.min(text.length, start + EXCERPT);
  return `${start > 0 ? '…' : ''}${text.slice(start, end).trim()}${end < text.length ? '…' : ''}`;
}

export interface RowHint {
  readonly text: string;
  readonly authoredExcerpt?: string;
}

interface SearchResult {
  readonly match: boolean;
  /** Set when a term matched only something the row does not show. */
  readonly hint: RowHint | null;
}

export function searchRow(indexed: IndexedRow, terms: readonly string[]): SearchResult {
  let hint: RowHint | null = null;
  for (const term of terms) {
    if (indexed.shown.some((one) => one.folded.includes(term))) continue;
    const hidden = indexed.hidden.find((one) => one.folded.includes(term));
    const byId = !hidden && ID_TERM.test(term) && indexed.sid.startsWith(term);
    if (!hidden && !byId) return { match: false, hint: null };
    if (!hint)
      hint = hidden
        ? { text: `Matched in ${hidden.name}`, authoredExcerpt: excerpt(hidden.text, term) }
        : { text: 'Matched in the session ID' };
  }
  return { match: true, hint };
}

/* ---- Dates ---- */

export interface DayEdges {
  readonly generated: number;
  readonly hour: number;
  readonly today: number;
  readonly yesterday: number;
  readonly week: number;
}

/* Local midnights around the board's own clock, never the browser's. Each edge is built from the calendar
   date, so a day that a daylight-saving change makes 23 or 25 hours long still starts at midnight. Walking
   back from today's start did not: where the clocks jump at midnight (America/Santiago) that day begins at
   01:00, and every earlier edge inherited the hour. Such a day's own edge is its first instant, 01:00. Last
   7 days is today and the six days before it. */
export function dayEdges(generated: number): DayEdges {
  const now = new Date(generated * 1000);
  const start = (daysBack: number) =>
    new Date(now.getFullYear(), now.getMonth(), now.getDate() - daysBack).getTime() / 1000;
  return {
    generated,
    hour: generated - 3600,
    today: start(0),
    yesterday: start(1),
    week: start(6),
  };
}

export function inWhen(at: number, when: When, edges: DayEdges): boolean {
  if (when === 'hour') return at >= edges.hour;
  if (when === 'today') return at >= edges.today;
  if (when === 'yesterday') return at >= edges.yesterday && at < edges.today;
  if (when === 'week') return at >= edges.week;
  return true;
}

/* Where a dated choice begins, for the sentence about sessions the board did not load. */
export function whenStart(when: When, edges: DayEdges): number | null {
  if (when === 'hour') return edges.hour;
  if (when === 'today') return edges.today;
  if (when === 'yesterday') return edges.yesterday;
  if (when === 'week') return edges.week;
  return null;
}

export const isDated = (when: When): boolean => when !== 'any' && when !== 'unstamped';

export const stampOf = (indexed: IndexedRow, dateField: DateField): Stamp | null =>
  dateField === 'started' ? indexed.started : indexed.active;

function datePasses(indexed: IndexedRow, filters: FilterState, edges: DayEdges | null): boolean {
  // With no published clock the control is disabled, and a choice made earlier filters nothing.
  if (filters.when === 'any' || edges === null) return true;
  const stamp = stampOf(indexed, filters.dateField);
  if (filters.when === 'unstamped') return stamp === null;
  if (stamp === null) return filters.includeUnstamped;
  return inWhen(stamp.at, filters.when, edges);
}

/* ---- Combining ---- */

export function facetValue(indexed: IndexedRow, facet: Facet): string | null {
  if (facet === 'project') return indexed.row.session.project;
  if (facet === 'group') return groupOf(indexed.row.source);
  if (facet === 'harness') return indexed.row.session.harness;
  if (facet === 'headless') return indexed.row.source?.['headless'] === true ? 'headless' : 'other';
  if (facet === 'state') return indexed.state;
  if (facet === 'drift') return indexed.drift;
  if (facet === 'progress') return indexed.progressLevel ?? indexed.progress;
  return indexed.goal;
}

function hasEndedRequest(row: IndexedRow) {
  return row.row.session.isEnded && row.row.stateSegments?.includes('waiting');
}

function inSegment(row: SessionRow, segment: SessionSegment): boolean {
  if (segment === 'all') return true;
  if (segment === 'worth') return Boolean(row.worthALook);
  return row.stateSegments?.includes(segment) ?? false;
}

export const SESSION_SEGMENTS = ['all', 'waiting', 'worth', 'working', 'quiet', 'ended'] as const;

export function segmentCounts(indexed: readonly IndexedRow[]): Record<SessionSegment, number> {
  const counts: Record<SessionSegment, number> = {
    all: indexed.length,
    waiting: 0,
    worth: 0,
    working: 0,
    quiet: 0,
    ended: 0,
  };
  const segments = SESSION_SEGMENTS.slice(1);
  for (const { row } of indexed) {
    for (const segment of segments) {
      if (inSegment(row, segment)) counts[segment] += 1;
    }
  }
  return counts;
}

type Part = 'search' | 'date' | Facet;

export interface Prepared {
  readonly filters: FilterState;
  readonly terms: readonly string[];
  readonly edges: DayEdges | null;
  /** False while annotations are off or unreadable: drift and goal then have nothing to partition. */
  readonly annotated: boolean;
  readonly progressAvailable: boolean;
}

export function prepare(
  filters: FilterState,
  generated: number | null,
  annotated: boolean,
  progressAvailable = false,
): Prepared {
  return {
    filters,
    terms: queryTerms(filters.query),
    edges: generated === null ? null : dayEdges(generated),
    annotated,
    progressAvailable,
  };
}

/* The facets that read the annotation store. */
export const ANNOTATION_FACETS: ReadonlySet<Facet> = new Set<Facet>(['drift', 'goal']);

/* Values inside one facet widen (OR); facets, the date and the words narrow each other (AND). A facet whose
   rows publish nothing to partition (drift and goal with annotations off) filters nothing. */
export function passes(indexed: IndexedRow, prepared: Prepared, skip: Part | null = null): boolean {
  const { filters, terms, edges } = prepared;
  if (!inSegment(indexed.row, filters.segment)) return false;
  if (skip !== 'search' && terms.length && !searchRow(indexed, terms).match) return false;
  if (skip !== 'date' && !datePasses(indexed, filters, edges)) return false;
  for (const facet of FACETS) {
    if (facet === skip) continue;
    const chosen = filters[facet];
    if (!chosen.length) continue;
    const value = facetValue(indexed, facet);
    if (facet === 'progress') {
      if (
        prepared.annotated &&
        !(value !== null && chosen.includes(value)) &&
        !(indexed.progress === 'no-goal' && chosen.includes('no-goal'))
      )
        return false;
      continue;
    }
    if (facet === 'goal' && !prepared.progressAvailable) continue;
    if (facet === 'goal' && value === null) return false;
    if (value === null || chosen.includes(value)) continue;
    if (
      facet === 'state' &&
      chosen.includes(SESSION_ROW_WORDS.waitingOnYou) &&
      hasEndedRequest(indexed)
    )
      continue;
    return false;
  }
  return true;
}

/* Whether any choice can change which rows show. A choice the board cannot apply (a date with no published
   clock, drift or goal with annotations off) keeps its chip but counts as nothing, so the result line never
   reads "Showing 12 of 12" for a filter that hides nothing. */
export function filtersActive(prepared: Prepared): boolean {
  const { filters, terms, edges, annotated } = prepared;
  return (
    terms.length > 0 ||
    filters.segment !== 'all' ||
    (edges !== null && filters.when !== 'any') ||
    FACETS.some((facet) =>
      facet === 'progress'
        ? annotated && filters.progress.length > 0
        : filters[facet].length > 0 &&
          (facet === 'goal'
            ? prepared.progressAvailable
            : annotated || !ANNOTATION_FACETS.has(facet)),
    )
  );
}

export interface Filtered {
  readonly active: boolean;
  readonly keys: ReadonlySet<string>;
  /** Lines a kept row adds under its identity: where the words matched, and which time dated it. */
  readonly hints: ReadonlyMap<string, readonly RowHint[]>;
  readonly shown: number;
  readonly total: number;
}

export function applyFilters(
  indexed: readonly IndexedRow[],
  prepared: Prepared,
  formatStamp: (at: number) => string | null,
): Filtered {
  const active = filtersActive(prepared);
  const keys = new Set<string>();
  const hints = new Map<string, RowHint[]>();
  const { filters, terms, edges } = prepared;
  const dated = edges !== null && filters.when !== 'any' && filters.when !== 'unstamped';
  for (const one of indexed) {
    if (active && !passes(one, prepared)) continue;
    keys.add(one.row.key);
    const lines: RowHint[] = [];
    const found = terms.length ? searchRow(one, terms).hint : null;
    if (found) lines.push(found);
    const stamp = dated ? stampOf(one, filters.dateField) : null;
    const when = stamp ? formatStamp(stamp.at) : null;
    if (stamp && when)
      lines.push({
        text: `${dateFieldLabel(filters.dateField)} ${when}${stamp.fromFirstMessage ? ', from the first message' : ''}`,
      });
    if (lines.length) hints.set(one.row.key, lines);
  }
  return { active, keys, hints, shown: keys.size, total: indexed.length };
}

/* ---- Counts ---- */

/* Faceted: how many rows carry this value among those every other filter keeps. The facet's own choice is
   left out, so a count does not move under the pointer when a sibling value is pressed; with a sibling
   already chosen, choosing this one shows both, which is more than this number. */
export function facetCounts(
  indexed: readonly IndexedRow[],
  prepared: Prepared,
  facet: Facet,
): Map<string, number> {
  const counts = new Map<string, number>();
  for (const one of indexed) {
    if (!passes(one, prepared, facet)) continue;
    const value = facetValue(one, facet);
    if (value === null) continue;
    counts.set(value, (counts.get(value) ?? 0) + 1);
    if (facet === 'progress' && one.progress === 'no-goal' && value !== 'no-goal') {
      counts.set('no-goal', (counts.get('no-goal') ?? 0) + 1);
    }
    if (facet === 'state' && hasEndedRequest(one)) {
      const waiting = SESSION_ROW_WORDS.waitingOnYou;
      counts.set(waiting, (counts.get(waiting) ?? 0) + 1);
    }
  }
  return counts;
}

export interface DateCounts {
  readonly byWhen: ReadonlyMap<When, number>;
  /** Rows with no stamp in the chosen field that every other choice keeps. */
  readonly unstamped: number;
  /** Their harness labels, for the sentence that names who publishes no stamp. */
  readonly unstampedHarnesses: readonly string[];
}

export function dateCounts(indexed: readonly IndexedRow[], prepared: Prepared): DateCounts {
  const { filters, edges } = prepared;
  const kept = indexed.filter((one) => passes(one, prepared, 'date'));
  const byWhen = new Map<When, number>();
  for (const when of WHENS)
    byWhen.set(when, kept.filter((one) => datePasses(one, { ...filters, when }, edges)).length);
  const missing = kept.filter((one) => stampOf(one, filters.dateField) === null);
  return {
    byWhen,
    unstamped: missing.length,
    unstampedHarnesses: [...new Set(missing.map((one) => one.row.harnessLabel))].sort(
      collator.compare,
    ),
  };
}

/* The rows a dated choice is hiding only because they publish no stamp. Zero unless a dated choice stands
   and the reader has not asked for them. */
export function unstampedHidden(dates: DateCounts, prepared: Prepared): number {
  const { filters, edges } = prepared;
  return edges !== null && isDated(filters.when) && !filters.includeUnstamped ? dates.unstamped : 0;
}

/* ---- Options ---- */

export interface Option {
  readonly value: string;
  readonly label: string;
  /** Null where no count can be stated, as for a store that could not be read. */
  readonly count: number | null;
  readonly note: string;
  readonly disabled: boolean;
}

/* Two blank labels of different lengths are two options, never merged, so each says its length. */
export function projectLabel(value: string): string {
  if (value === '') return 'No project published';
  if (value.trim()) return value;
  return `Blank project label (${plural(value.length, 'character', 'characters')})`;
}

/* Only measured keys establish locations; a collector label fallback remains unknown. */
export function sharedLocationLabels(indexed: readonly IndexedRow[]): Set<string> {
  const keys = new Map<string, Set<string>>();
  for (const one of indexed) {
    const key = measuredLocation(one.row.source ?? {});
    if (!key) continue;
    const label = one.row.session.project;
    const found = keys.get(label) ?? new Set<string>();
    found.add(key);
    keys.set(label, found);
  }
  return new Set([...keys].filter(([, found]) => found.size >= 2).map(([label]) => label));
}

/* Collator order, the blank label after the named ones and the empty label last, and a chosen label the
   board no longer carries kept where the reader can still clear it. */
export function projectOptions(indexed: readonly IndexedRow[], prepared: Prepared): Option[] {
  const counts = facetCounts(indexed, prepared, 'project');
  const shared = sharedLocationLabels(indexed);
  const unmeasured = (label: string) =>
    unmeasuredLocationNote(
      indexed.filter((one) => one.row.session.project === label).map((one) => one.row.source ?? {}),
    );
  const labels = [...new Set(indexed.map((one) => one.row.session.project))];
  const rank = (label: string) => (label === '' ? 2 : label.trim() ? 0 : 1);
  labels.sort((a, b) => rank(a) - rank(b) || collator.compare(a, b));
  const options: Option[] = labels.map((value) => ({
    value,
    label: projectLabel(value),
    count: counts.get(value) ?? 0,
    note: [shared.has(value) ? 'Label shared by more than one location' : '', unmeasured(value)]
      .filter(Boolean)
      .join('. '),
    disabled: false,
  }));
  for (const value of prepared.filters.project)
    if (!labels.includes(value))
      options.push({
        value,
        label: projectLabel(value),
        count: null,
        note: 'Not on the board now',
        disabled: false,
      });
  return options;
}

export function groupOptions(indexed: readonly IndexedRow[], prepared: Prepared): Option[] {
  const counts = facetCounts(indexed, prepared, 'group');
  const values = [...new Set(indexed.map((one) => groupOf(one.row.source)))].sort((a, b) =>
    a ? (b ? collator.compare(a, b) : -1) : 1,
  );
  for (const value of prepared.filters.group) if (!values.includes(value)) values.push(value);
  return values.map((value) => ({
    value,
    label: groupName(value),
    count:
      counts.get(value) ?? (indexed.some((one) => groupOf(one.row.source) === value) ? 0 : null),
    note: indexed.some((one) => groupOf(one.row.source) === value) ? '' : 'Not on the board now',
    disabled: false,
  }));
}

export function sourceStep(code?: string): string {
  if (code === 'check_opencode') return 'Check your sessions in OpenCode.';
  if (code === 'check_kilo') return 'Check your sessions in Kilo Code.';
  if (!code || code === 'refresh_board') return 'Try refreshing the board.';
  return 'Check that the session source is readable.';
}
export interface HarnessMeta {
  readonly nextStep?: string;
  readonly key: string;
  readonly label: string;
  readonly discovered: boolean;
  readonly error: boolean;
  /** What the harness's wait reporting depends on, where it depends on anything. */
  readonly waitWhen: string;
  readonly reportsWait: boolean;
}

export function harnessMeta(payload: Row): HarnessMeta[] {
  const rows = Array.isArray(payload['harnesses']) ? payload['harnesses'].filter(isRecord) : [];
  return rows
    .map((row) => ({
      key: trimmed(row['key']),
      label: trimmed(row['label']) || trimmed(row['key']),
      discovered: row['discovered'] === true,
      error: Boolean(row['error']),
      nextStep: trimmed(row['next_step']),
      waitWhen: trimmed(row['reports_needs_input_when']),
      reportsWait: row['reports_needs_input'] === true,
    }))
    .filter((row) => row.key);
}

/* Only harnesses whose store was found are listed: ten options at zero would read as ten stores searched. */
export function harnessOptions(
  indexed: readonly IndexedRow[],
  prepared: Prepared,
  harnesses: readonly HarnessMeta[],
): Option[] {
  const counts = facetCounts(indexed, prepared, 'harness');
  return harnesses
    .filter((one) => one.discovered)
    .map((one) => ({
      value: one.key,
      label: one.label,
      count: one.error ? null : (counts.get(one.key) ?? 0),
      note: one.error
        ? one.nextStep
          ? `Store could not be read. ${sourceStep(one.nextStep)}`
          : 'Store could not be read'
        : '',
      disabled: one.error,
    }));
}

export function fixedOptions(
  indexed: readonly IndexedRow[],
  prepared: Prepared,
  facet: 'state' | 'drift' | 'goal' | 'headless',
  countsAvailable = true,
): Option[] {
  const unavailable = !countsAvailable || (facet === 'goal' && !prepared.progressAvailable);
  const counts = facet === 'drift' || unavailable ? null : facetCounts(indexed, prepared, facet);
  const list =
    facet === 'state'
      ? STATE_VALUES.map((value) => ({ value, label: value }))
      : facet === 'drift'
        ? DRIFT_OPTIONS
        : facet === 'headless'
          ? HEADLESS_OPTIONS
          : GOAL_OPTIONS;
  return list.map((one) => ({
    value: one.value,
    label: one.label,
    count: counts ? (counts.get(one.value) ?? 0) : null,
    note: '',
    disabled: unavailable,
  }));
}

export function optionLabel(
  facet: Facet,
  value: string,
  harnesses: readonly HarnessMeta[],
): string {
  if (facet === 'project') return projectLabel(value);
  if (facet === 'group') return groupName(value);
  if (facet === 'harness') return harnesses.find((one) => one.key === value)?.label ?? value;
  if (facet === 'progress')
    return PROGRESS_OPTIONS.find((one) => one.value === value)?.label ?? value;
  if (facet === 'drift') return DRIFT_OPTIONS.find((one) => one.value === value)?.label ?? value;
  if (facet === 'goal') return GOAL_OPTIONS.find((one) => one.value === value)?.label ?? value;
  if (facet === 'headless')
    return HEADLESS_OPTIONS.find((one) => one.value === value)?.label ?? value;
  return value;
}

/* The "Find a project" field narrows the list it is above; it never chooses. */
export function narrowOptions(options: readonly Option[], text: string): Option[] {
  const terms = queryTerms(text);
  if (!terms.length) return [...options];
  return options.filter((one) => terms.every((term) => normalize(one.label).includes(term)));
}

/* ---- Guards ---- */

export function hiddenWaiting(
  indexed: readonly IndexedRow[],
  filtered: Filtered,
): readonly IndexedRow[] {
  if (!filtered.active) return [];
  return indexed.filter(
    (one) =>
      (one.state === SESSION_ROW_WORDS.waitingOnYou || hasEndedRequest(one)) &&
      !filtered.keys.has(one.row.key),
  );
}

/* Who could be waiting without the page knowing, by cause. A harness is named as not reporting a wait only
   when the payload says so; a row of a harness that does report one, but whose wait state could not be read
   (the server's "block state" gap, which a Pi or OpenCode row carries until its adapter sends an event), is
   counted on a line of its own, as its BLOCKED cell says. Then the harnesses on the board whose reporting
   holds only in some setups. Kilo Code's limit is which tool asked, which no setup changes, so it has a line
   of its own. A reported end rules out an inferred wait. Exact requests are counted separately. */
export function waitCoverage(
  indexed: readonly IndexedRow[],
  harnesses: readonly HarnessMeta[],
): string[] {
  const meta = new Map(harnesses.map((one) => [one.key, one]));
  const reports = (one: IndexedRow) => {
    const harness = meta.get(one.row.session.harness);
    return harness?.reportsWait === true;
  };
  const silent = indexed.filter((one) => !one.row.session.blockKnown && one.state !== 'Ended');
  const mute = silent.filter((one) => !reports(one));
  const unread = silent.filter(reports);
  const namesOf = (rows: readonly IndexedRow[]) =>
    [...new Set(rows.map((one) => one.row.harnessLabel))].sort(collator.compare);
  const names = namesOf(mute);
  const onBoard = new Set(indexed.map((one) => one.row.session.harness));
  const limited = harnesses.filter(
    (one) => onBoard.has(one.key) && one.reportsWait && one.waitWhen,
  );
  const qualified = limited
    .filter((one) => one.key !== 'kilo')
    .map((one) => one.label)
    .sort(collator.compare);
  const byTool = limited.find((one) => one.key === 'kilo');
  const lines: string[] = [];
  if (names.length)
    lines.push(
      `${joinNames(names)} ${names.length === 1 ? 'does' : 'do'} not report when a session is waiting, so ${
        mute.length === 1
          ? `${names.length === 1 ? 'its' : 'their'} 1 session`
          : `${String(mute.length)} of ${names.length === 1 ? 'its' : 'their'} sessions`
      } could be waiting without showing here.`,
    );
  if (unread.length)
    lines.push(
      `The wait state of ${String(unread.length)} ${joinNames(namesOf(unread))} ${
        unread.length === 1 ? 'session' : 'sessions'
      } could not be read, so ${unread.length === 1 ? 'it' : 'they'} could be waiting without showing here.`,
    );
  if (qualified.length)
    lines.push(
      `${joinNames(qualified)} ${qualified.length === 1 ? 'reports' : 'report'} a wait only in some setups. See coverage on ${SHOWN.attention}.`,
    );
  if (byTool)
    lines.push(
      `${byTool.label} reports a wait only for some of its tools. See coverage on ${SHOWN.attention}.`,
    );
  return lines;
}

/* ---- Sentences ---- */

const UNAVAILABLE_RESULTS = 'Search results are unavailable because the sources could not be read.';

export function resultLine(
  filtered: Filtered,
  board: {
    readonly showAll: boolean;
    readonly hours: number | null;
    readonly countsAvailable?: boolean;
  },
): string {
  if (board.countsAvailable === false) return UNAVAILABLE_RESULTS;
  if (filtered.active)
    return `Showing ${String(filtered.shown)} of ${plural(filtered.total, 'session', 'sessions')}. ${SESSION_LIST_WORDS.atAGlance} counts the whole board.`;
  if (board.showAll) return `${plural(filtered.total, 'stored session', 'stored sessions')}.`;
  if (board.hours !== null && board.hours > 0)
    return `${plural(filtered.total, 'session', 'sessions')} active in the last ${plural(board.hours, 'hour', 'hours')}.`;
  return `${plural(filtered.total, 'session', 'sessions')} on this board.`;
}

/* Whether the reader has chosen anything, applicable or not: words, a date or a facet value. The Date
   popover's "Filter by" mode and its checkbox are settings of a date choice, not choices of their own. */
export function hasChoices(filters: FilterState): boolean {
  return (
    queryTerms(filters.query).length > 0 ||
    filters.segment !== 'all' ||
    filters.when !== 'any' ||
    FACETS.some((facet) => filters[facet].length > 0)
  );
}

/* What the cue region says after the reader's own change, from the choices before it to the choices after.
   "Filters cleared" only when the change took the last choice away: a press that adds a choice the board
   cannot apply, or changes a setting while nothing is chosen, clears nothing. Never the words they typed. */
export function announcement(
  filtered: Filtered,
  next: FilterState,
  before: FilterState,
  countsAvailable = true,
): string {
  if (!countsAvailable) return UNAVAILABLE_RESULTS;
  const all = `Showing all ${String(filtered.total)} sessions.`;
  if (!filtered.active) {
    if (hasChoices(next)) return `${all} The filters you chose cannot be applied to this board.`;
    return hasChoices(before) ? `Filters cleared. ${all}` : all;
  }
  if (filtered.shown === 0) return SESSION_LIST_WORDS.nothingMatches;
  return `Showing ${String(filtered.shown)} of ${String(filtered.total)} sessions.`;
}

export function unstampedLine(count: number, dateField: DateField): string {
  if (count === 0) return '';
  const what = dateField === 'started' ? 'start time' : 'activity time';
  return count === 1
    ? `1 session has no published ${what} and is not shown.`
    : `${String(count)} sessions have no published ${what} and are not shown.`;
}

export function waitingLine(count: number): string {
  return count === 1
    ? '1 session waiting on you is hidden by these filters.'
    : `${String(count)} sessions waiting on you are hidden by these filters.`;
}

export function groupEmptyLine(total: number, group: string): string {
  return total === 1
    ? `The 1 session in ${group} does not match these filters.`
    : `None of the ${String(total)} sessions in ${group} match these filters.`;
}

/* The chip's words, and a shorter form for a long list. */
export function chipText(name: string, values: readonly string[]): { full: string; short: string } {
  const full = `${name}: ${values.join(', ')}`;
  const short =
    full.length > 40 && values.length > 1
      ? `${name}: ${values[0] ?? ''} +${String(values.length - 1)} more`
      : full;
  return { full, short };
}

export function dateChip(filters: FilterState, unstamped: number): string {
  if (filters.when === 'any') return '';
  if (filters.when === 'unstamped') return whenLabel('unstamped', filters.dateField);
  const base = `${dateFieldLabel(filters.dateField)}: ${whenLabel(filters.when, filters.dateField)}`;
  if (!filters.includeUnstamped) return base;
  const what = filters.dateField === 'started' ? 'start time' : 'activity time';
  return `${base}, plus ${String(unstamped)} with no ${what}`;
}

export function toggled(list: readonly string[], value: string): string[] {
  return list.includes(value) ? list.filter((one) => one !== value) : [...list, value];
}
