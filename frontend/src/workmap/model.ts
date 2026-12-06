/* Prototype for owner sign-off: the Work map's three levels, goal > step > item. Not wired to
   /api/plan yet; the stories feed it synthetic data. Rulings: owner, 2026-12-06 (Work map name,
   "built, not shown" counts as done, "Across all steps", "item" on the page, two views). */
import type { PlanSessionReference } from '../plan/model';

export type ItemState = 'done' | 'running' | 'waiting' | 'blocked' | 'not_started' | 'dropped';

export interface WorkMapLink {
  readonly href: string;
  /** The accessible name, saying where the link opens. */
  readonly name: string;
}

export interface WorkMapItem {
  readonly id: string;
  /** The issue number or key a reader sees, or null for an item read only from a plan file. */
  readonly ref: string | null;
  readonly title: string;
  readonly state: ItemState;
  readonly summary: string | null;
  readonly changed: string | null;
  readonly issue: WorkMapLink | null;
  readonly planFile: (WorkMapLink & { readonly path: string }) | null;
  readonly checklist: readonly { readonly text: string; readonly checked: boolean }[];
  /** Item ids this item waits on. */
  readonly waitsOn: readonly string[];
  readonly sessions: readonly (PlanSessionReference & { readonly linkedBy: string })[];
  /** The tracker's own sentence for a blocked, waiting or dropped item. */
  readonly why: string | null;
}

export interface WorkMapStep {
  /** 0 is the "Across all steps" group: work that serves the whole goal. */
  readonly n: number;
  readonly name: string;
  readonly doneWhen: string | null;
  readonly items: readonly WorkMapItem[];
}

export interface WorkMapGoal {
  readonly id: string;
  readonly title: string;
  readonly doneWhen: string | null;
  readonly source: WorkMapLink;
  readonly steps: readonly WorkMapStep[];
}

export interface WorkMapAsk {
  readonly id: string;
  readonly kind: 'decision' | 'reply' | 'review';
  readonly text: string;
  readonly itemId: string;
  readonly from: string;
}

export interface WorkMapModel {
  readonly title: string;
  readonly readFrom: string;
  readonly goals: readonly WorkMapGoal[];
  readonly asks: readonly WorkMapAsk[];
  readonly sources: readonly (WorkMapLink & { readonly label: string; readonly count: number })[];
  readonly limits: string;
}

/* Counted states in bar order. Dropped work is shown but never counted. */
export const COUNTED: readonly Exclude<ItemState, 'dropped'>[] = [
  'done',
  'running',
  'waiting',
  'blocked',
  'not_started',
];

export const STATE_WORDS: Readonly<Record<ItemState, string>> = {
  done: 'Done',
  running: 'In progress',
  waiting: 'Waiting on you',
  blocked: 'Blocked',
  not_started: 'Planned',
  dropped: 'Dropped',
};

export interface Tally {
  readonly counts: Readonly<Record<ItemState, number>>;
  readonly counted: number;
  readonly done: number;
  /** "2 in progress · 1 blocked", from the same counts the bar draws. */
  readonly rest: string;
  readonly label: string;
}

export function tally(items: readonly WorkMapItem[]): Tally {
  const counts = { done: 0, running: 0, waiting: 0, blocked: 0, not_started: 0, dropped: 0 };
  for (const item of items) counts[item.state] += 1;
  const counted = COUNTED.reduce((sum, state) => sum + counts[state], 0);
  const parts = COUNTED.slice(1)
    .filter((state) => counts[state] > 0)
    .map((state) => `${counts[state]} ${STATE_WORDS[state].toLowerCase()}`);
  if (counts.dropped > 0) parts.push(`${counts.dropped} dropped, not counted`);
  const rest =
    counted === 0 && counts.dropped === 0
      ? 'No work is listed yet'
      : parts.join(' · ') || 'All done';
  const label = `${counts.done} of ${counted} done${parts.length ? `, ${parts.join(', ')}` : ''}`;
  return { counts, counted, done: counts.done, rest, label };
}

export function goalItems(goal: WorkMapGoal): readonly WorkMapItem[] {
  return goal.steps.flatMap((step) => step.items);
}

export function stepLabel(step: Pick<WorkMapStep, 'n' | 'name'>): string {
  return step.n === 0 ? 'Across all steps' : `Step ${step.n} · ${step.name}`;
}
