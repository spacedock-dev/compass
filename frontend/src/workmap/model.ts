import type { SessionRoute } from '../router/grammar';
import type { LaneSessionsReason, PlanGroup, SessionStoreKey } from '../api/plan';
import type { PlanGoal } from '../plan/model';
import { PLAN_WORDS, SESSION_ROW_WORDS } from '../language/glossary';

export type CountedState = Exclude<PlanGroup, 'dropped'>;
export type ItemState = PlanGroup | 'unmeasured' | 'unrecognised';

export type WorkMapItem = PlanGoal['items'][number];
export type WorkMapGoal = PlanGoal;
export type WorkMapStep = WorkMapGoal['steps'][number];

export const STEP_ROWS = 25;

/* A session's state word and the ink its glyph takes. */
export const SESSION_STATES = {
  working: { word: SESSION_ROW_WORDS.working, ink: 'text-[var(--status-working-ink)]' },
  waiting: { word: SESSION_ROW_WORDS.waitingOnYou, ink: 'text-[var(--status-waiting-ink)]' },
  quiet: { word: SESSION_ROW_WORDS.quiet, ink: 'text-[var(--status-quiet-ink)]' },
  ended: { word: SESSION_ROW_WORDS.ended, ink: 'text-[var(--status-ended-ink)]' },
  unknown: { word: SESSION_ROW_WORDS.stateNotKnown, ink: 'text-[var(--ink2)]' },
} as const;

export function itemSessionAbsence(item: WorkMapItem): string | null {
  if (item.sessions?.length) return null;
  if (item.sessionsReason === 'cannot-match') return "Can't tell which sessions";
  if (item.state === 'done' || item.state === 'dropped') return null;
  if (item.sessionsReason === 'none-found') return 'No session found';
  return item.sessionsReason === 'not-checked' ? PLAN_WORDS.sessionsNotChecked : null;
}

export const SESSION_STORE_NAMES: Readonly<Record<SessionStoreKey, string>> = {
  antigravity: 'Antigravity',
  claude: 'Claude',
  codex: 'Codex',
  copilot: 'Copilot',
  cursor: 'Cursor',
  droid: 'Droid',
  gemini: 'Gemini',
  goose: 'Goose',
  opencode: 'OpenCode',
  pi: 'Pi',
};

export function sessionStoreGap(store: SessionStoreKey) {
  return `Compass couldn't read ${SESSION_STORE_NAMES[store]}'s session files. Check that Compass has read access, then refresh.`;
}

/* Counted states in bar order. Dropped work is shown but never counted. */
export const COUNTED: readonly CountedState[] = [
  'done',
  'running',
  'waiting',
  'blocked',
  'not_started',
];

export const STATE_WORDS: Readonly<Record<ItemState, string>> = {
  done: PLAN_WORDS.done,
  running: PLAN_WORDS.inProgress,
  waiting: SESSION_ROW_WORDS.waitingOnYou,
  blocked: PLAN_WORDS.blocked,
  not_started: PLAN_WORDS.planned,
  dropped: PLAN_WORDS.dropped,
  unmeasured: PLAN_WORDS.notMeasured,
  unrecognised: PLAN_WORDS.statusNotRecognised,
};

export const stateBadgeStyles: Readonly<Record<ItemState, string>> = {
  done: 'bg-[var(--status-ended-bg)] text-[var(--status-ended-ink)]',
  running: 'bg-[var(--status-working-bg)] text-[var(--status-working-ink)]',
  waiting: 'bg-[var(--status-waiting-bg)] text-[var(--status-waiting-ink)]',
  blocked: 'bg-[var(--color-danger-tint)] text-[var(--clay)]',
  not_started: 'bg-[var(--status-quiet-bg)] text-[var(--status-quiet-ink)]',
  dropped: 'border border-dashed border-[var(--line)] text-muted-foreground line-through',
  unmeasured: 'bg-[var(--sunk)] text-muted-foreground',
  unrecognised: 'bg-[var(--sunk)] text-muted-foreground',
};

export interface Tally {
  readonly counts: Readonly<Record<ItemState, number>>;
  readonly counted: number;
  readonly done: number;
  /** "2 in progress · 1 blocked", from the same counts the bar draws. */
  readonly rest: string;
  readonly label: string;
  readonly progress: string;
}

export function tally(items: readonly WorkMapItem[]): Tally {
  const counts = {
    done: 0,
    running: 0,
    waiting: 0,
    blocked: 0,
    not_started: 0,
    dropped: 0,
    unmeasured: 0,
    unrecognised: 0,
  };
  for (const item of items) counts[item.state] += 1;
  const counted = COUNTED.reduce((sum, state) => sum + counts[state], 0);
  const parts = COUNTED.slice(1)
    .filter((state) => counts[state] > 0)
    .map((state) => `${counts[state]} ${STATE_WORDS[state].toLowerCase()}`);
  if (counts.dropped > 0) parts.push(`${counts.dropped} dropped, not counted`);
  const unknown = counts.unmeasured + counts.unrecognised;
  if (unknown) parts.push(`${unknown} not measured`);
  const empty = !counted && !unknown;
  const rest = empty ? '' : parts.join(' · ') || 'All done';
  const progress = counted
    ? `${counts.done} of ${counted} done`
    : unknown
      ? 'Item progress is not measured'
      : counts.dropped
        ? 'Only dropped work, not counted'
        : 'No work is listed yet';
  const label = `${progress}${!empty && parts.length ? `, ${parts.join(', ')}` : ''}`;
  return { counts, counted, done: counts.done, rest, label, progress };
}

export function stepLabel(step: Pick<WorkMapStep, 'n' | 'name'>): string {
  return step.n === 0 ? 'Across all steps' : `Step ${step.n} · ${step.name}`;
}

export interface ItemPlacement {
  readonly goal: WorkMapGoal;
  readonly step: WorkMapStep | null;
  readonly item: WorkMapItem;
}

export function sessionMatchesIncomplete(item: WorkMapItem) {
  return (
    item.sessions === null ||
    item.sessionsReason === 'cannot-match' ||
    item.sessionsReason === 'not-checked'
  );
}

export function itemPlacements(goals: readonly WorkMapGoal[]): ItemPlacement[] {
  return goals.flatMap<ItemPlacement>((goal) =>
    goal.steps.length
      ? goal.steps.flatMap((step) => step.items.map((item) => ({ goal, step, item })))
      : goal.items.map((item) => ({ goal, step: null, item })),
  );
}

export function initiallyOpen(goals: readonly WorkMapGoal[]): ReadonlySet<string> {
  const attention = goals.filter((goal) =>
    goal.items.some((item) => item.state === 'waiting' || item.state === 'blocked'),
  );
  if (attention.length) return new Set(attention.slice(0, 3).map((goal) => goal.key));
  const working = goals.find((goal) => goal.items.some((item) => item.state === 'running'));
  return new Set(working ? [working.key] : []);
}

export type WorkMapView = 'goal' | 'status' | 'grid';

export interface Filters {
  readonly states: ReadonlySet<ItemState>;
  readonly withSession: boolean;
  readonly text: string;
}

export const noFilters: Filters = { states: new Set(), withSession: false, text: '' };

export interface WorkMapState {
  readonly view: WorkMapView;
  readonly expanded: ReadonlySet<string> | null;
  readonly closedWhileFiltering: ReadonlySet<string>;
  readonly steps: ReadonlyMap<string, number>;
  readonly expandedLists: ReadonlySet<string>;
  readonly filters: Filters;
  readonly details: {
    readonly itemId: string;
    readonly goalKey: string;
    readonly opener: string;
    readonly openVersion: number;
    readonly returningSession: string | null;
  } | null;
  readonly itemLeftMap: boolean;
}

export const initialWorkMapState: WorkMapState = {
  view: 'goal',
  expanded: null,
  closedWhileFiltering: new Set(),
  steps: new Map(),
  expandedLists: new Set(),
  filters: noFilters,
  details: null,
  itemLeftMap: false,
};

export const laneAbsences = {
  'none-found': PLAN_WORDS.foundNoSession,
  'cannot-match': PLAN_WORDS.cannotTellSessions,
  'not-checked': PLAN_WORDS.sessionsNotChecked,
} as const satisfies Record<LaneSessionsReason, string>;

/* A session opened from Plan names Plan as its origin, so its crumb and Escape come back here. */
export function fromPlan(key: SessionRoute): SessionRoute {
  return { ...key, from: 'plan' };
}

export function openerId(...parts: readonly string[]) {
  return `work-map-${encodeURIComponent(JSON.stringify(parts))}`;
}
