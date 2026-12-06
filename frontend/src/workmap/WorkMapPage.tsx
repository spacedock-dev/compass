/* Work map prototype for owner sign-off: the redesigned Plan page. Goals open like an accordion to
   their steps (tracker milestones) and items; a second view sorts every item by status. Not routed
   yet; frontend/stories/WorkMapPage.stories.tsx drives it with synthetic data. */
import { useEffect, useId, useRef, useState, type ReactNode } from 'react';
import { cn } from '@/lib/utils';
import { SESSION_ROW_WORDS } from '../language/glossary';
import type { PlanSessionReference } from '../plan/model';
import type { SessionRoute } from '../router/grammar';
import { RouteAnchor } from '../sessions/RouteAnchor';
import { Button } from '../ui/button';
import { Card } from '../ui/card';
import { Icon, SESSION_TILE_ICONS } from '../ui/icons';
import { Input } from '../ui/input';
import { titleLink } from '../ui/link';
import {
  COUNTED,
  STATE_WORDS,
  STEP_ROWS,
  goalItems,
  stepLabel,
  stepless,
  tally,
  type ItemState,
  type Tally,
  type WorkMapAsk,
  type WorkMapGoal,
  type WorkMapItem,
  type WorkMapLink,
  type WorkMapModel,
  type WorkMapSource,
  type SessionsReason,
} from './model';

export type WorkMapView = 'goal' | 'status';

const segment: Readonly<Record<Exclude<ItemState, 'dropped'>, string>> = {
  done: 'bg-[var(--accent)]',
  running: 'bg-[var(--status-working-ink)]',
  waiting: 'bg-[var(--status-waiting-bar)]',
  blocked:
    '[background:repeating-linear-gradient(135deg,var(--clay)_0_4px,var(--destructive-solid)_4px_8px)]',
  not_started: 'bg-[var(--sunk)] shadow-[inset_0_0_0_1px_var(--line)]',
};

const badge: Readonly<Record<ItemState, string>> = {
  done: 'bg-[var(--status-ended-bg)] text-[var(--status-ended-ink)]',
  running: 'bg-[var(--status-working-bg)] text-[var(--status-working-ink)]',
  waiting: 'bg-[var(--status-waiting-bg)] text-[var(--status-waiting-ink)]',
  blocked: 'bg-[var(--color-danger-tint)] text-[var(--clay)]',
  not_started: 'bg-[var(--status-quiet-bg)] text-[var(--status-quiet-ink)]',
  dropped: 'border border-dashed border-[var(--line)] text-muted-foreground line-through',
};

const sessionStates = {
  working: { word: SESSION_ROW_WORDS.working, ink: 'text-[var(--status-working-ink)]' },
  waiting: { word: SESSION_ROW_WORDS.waitingOnYou, ink: 'text-[var(--status-waiting-ink)]' },
  quiet: { word: SESSION_ROW_WORDS.quiet, ink: 'text-[var(--status-quiet-ink)]' },
  ended: { word: SESSION_ROW_WORDS.ended, ink: 'text-[var(--status-ended-ink)]' },
  unknown: { word: SESSION_ROW_WORDS.stateNotKnown, ink: 'text-[var(--ink2)]' },
} as const;

const noSession: Readonly<Record<SessionsReason, string>> = {
  'none-found': 'No session found',
  'cannot-match': "Can't tell which sessions",
  'not-checked': 'Sessions not checked yet',
};

const askKinds: Readonly<Record<WorkMapAsk['kind'], { word: string; tone: string }>> = {
  decision: { word: 'Decision', tone: badge.waiting },
  reply: { word: 'Reply', tone: badge.running },
  review: { word: 'Review', tone: badge.not_started },
};

/* Attention first: what waits on the reader, then what cannot move, then the rest. */
const COLUMN_ORDER: readonly Exclude<ItemState, 'dropped'>[] = [
  'waiting',
  'blocked',
  'running',
  'not_started',
  'done',
];

const chip =
  'inline-flex min-h-9 items-center gap-2 rounded-pill border border-solid px-3 py-1.5 text-body';

interface Filters {
  readonly states: ReadonlySet<ItemState>;
  readonly withSession: boolean;
  readonly text: string;
}

function matches(item: WorkMapItem, filters: Filters): boolean {
  const text = filters.text.trim().toLowerCase().replace(/^#/, '');
  return (
    (filters.states.size === 0 || filters.states.has(item.state)) &&
    (!filters.withSession || item.sessions.length > 0) &&
    (!text || item.title.toLowerCase().includes(text) || item.ref?.replace(/^#/, '') === text)
  );
}

function filtering(filters: Filters): boolean {
  return filters.states.size > 0 || filters.withSession || filters.text.trim() !== '';
}

function ProgressBar({
  counts,
  label,
  thin,
}: {
  readonly counts: Tally;
  readonly label?: string;
  readonly thin?: boolean;
}) {
  return (
    <div
      role="img"
      aria-label={label ?? counts.label}
      className={cn(
        'flex gap-0.5 overflow-hidden rounded-pill bg-[var(--sunk)]',
        thin ? 'h-2' : 'h-3',
      )}
    >
      {COUNTED.filter((state) => counts.counts[state] > 0).map((state) => (
        <span
          key={state}
          data-state={state}
          className={segment[state]}
          style={{ flex: `${counts.counts[state]} 1 0` }}
        />
      ))}
    </div>
  );
}

function StateBadge({ state }: { readonly state: ItemState }) {
  return (
    <span
      className={cn(
        'inline-flex min-w-28 flex-none items-center justify-center rounded-pill px-2.5 py-0.5 text-label font-bold',
        badge[state],
      )}
    >
      {STATE_WORDS[state]}
    </span>
  );
}

function ExternalLink({
  link,
  className,
  children,
}: {
  readonly link: WorkMapLink;
  readonly className?: string;
  readonly children: ReactNode;
}) {
  return (
    <a
      href={link.href}
      target="_blank"
      rel="noreferrer"
      aria-label={link.name}
      className={cn(titleLink, 'inline-flex items-center gap-1', className)}
    >
      {children}
      <Icon name="go-to-page" aria-hidden="true" />
    </a>
  );
}

/* A session opened from here names Plan as its origin, so its crumb and Escape come back here. */
function fromPlan(key: SessionRoute): SessionRoute {
  return { ...key, from: 'plan' };
}

function SessionChip({
  session,
  full = false,
}: {
  readonly session: PlanSessionReference;
  /** In the details panel there is room for the whole name. */
  readonly full?: boolean;
}) {
  const { word, ink } = sessionStates[session.state];
  return (
    <RouteAnchor
      route={fromPlan(session.key)}
      label={`Open session ${session.name}, ${word}`}
      className="inline-flex min-h-8 items-center gap-1.5 rounded-pill border border-solid border-[var(--line)] bg-card px-2.5 text-label font-semibold text-foreground no-underline hover:border-foreground"
    >
      <span role="img" aria-label={word} className={cn('grid place-items-center', ink)}>
        <Icon name={SESSION_TILE_ICONS[word]} size={14} />
      </span>
      <span className={full ? undefined : 'max-w-[22ch] truncate'} data-authored>
        {session.name}
      </span>
    </RouteAnchor>
  );
}

function ItemRow({
  item,
  byId,
  selected,
  onOpen,
}: {
  readonly item: WorkMapItem;
  readonly byId: ReadonlyMap<string, WorkMapItem>;
  readonly selected: boolean;
  readonly onOpen: (id: string) => void;
}) {
  const waiting = item.waitsOn.filter((id) => byId.get(id)?.state !== 'done');
  const open = item.state !== 'done' && item.state !== 'dropped';
  return (
    <li
      className={cn(
        'flex flex-wrap items-center gap-x-4 gap-y-2 border-0 border-t border-solid border-[var(--rule)] px-3.5 py-3 first:border-t-0',
        selected && 'bg-[var(--status-ended-bg)] shadow-[inset_3px_0_0_var(--accent)]',
      )}
    >
      <StateBadge state={item.state} />
      <div className="grid min-w-0 flex-[1_1_18rem] gap-0.5">
        <button
          type="button"
          onClick={() => onOpen(item.id)}
          aria-label={`Details for ${item.title}`}
          className={cn(titleLink, 'w-fit border-0 bg-transparent p-0 text-left font-semibold')}
          data-authored
        >
          {item.title}
        </button>
        <span className="text-label text-muted-foreground">
          {item.changed && `Changed ${item.changed}`}
          {waiting.length > 0 && open && (
            <span className="text-[var(--clay)]">
              {item.changed && ' · '}Waits on{' '}
              {waiting.map((id) => byId.get(id)?.ref ?? 'a plan item').join(', ')}
            </span>
          )}
        </span>
      </div>
      <div className="flex flex-wrap items-center gap-1.5">
        {item.sessions.slice(0, 2).map((session) => (
          <SessionChip key={session.key.session} session={session} />
        ))}
        {item.sessions.length > 2 && (
          <span className="text-label text-muted-foreground">
            and {item.sessions.length - 2} more
          </span>
        )}
        {item.sessions.length === 0 && open && (
          <span className="text-label text-muted-foreground">
            {noSession[item.sessionsReason ?? 'none-found']}
          </span>
        )}
        {item.sessions.length > 0 && item.sessionsReason === 'cannot-match' && open && (
          <span className="text-label text-muted-foreground">Maybe others Compass can't see</span>
        )}
      </div>
      {item.issue ? (
        <ExternalLink link={item.issue} className="text-label text-muted-foreground">
          {item.ref}
        </ExternalLink>
      ) : (
        item.planFile && (
          <ExternalLink link={item.planFile} className="text-label text-muted-foreground">
            Plan file
          </ExternalLink>
        )
      )}
    </li>
  );
}

/* A step longer than STEP_ROWS shows its first rows and says how many more there are; the counts
   above it always cover every item. */
function ItemList({
  items,
  label,
  empty,
  filters,
  byId,
  openId,
  onOpen,
}: {
  readonly items: readonly WorkMapItem[];
  readonly label: string;
  readonly empty: string;
  readonly filters: Filters;
  readonly byId: ReadonlyMap<string, WorkMapItem>;
  readonly openId: string | null;
  readonly onOpen: (id: string) => void;
}) {
  const [all, setAll] = useState(false);
  const rows = items.filter((item) => matches(item, filters));
  if (rows.length === 0) return <p className="m-0 text-body text-muted-foreground">{empty}</p>;
  const shown = all ? rows : rows.slice(0, STEP_ROWS);
  return (
    <>
      <ul
        role="list"
        aria-label={label}
        className="m-0 list-none overflow-hidden rounded-card border border-solid border-[var(--rule)] bg-card p-0"
      >
        {shown.map((item) => (
          <ItemRow
            key={item.id}
            item={item}
            byId={byId}
            selected={openId === item.id}
            onOpen={onOpen}
          />
        ))}
      </ul>
      {shown.length < rows.length && (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 pt-1">
          <span className="text-label text-muted-foreground">
            Showing {shown.length} of {rows.length} items. Find or a filter narrows the list.
          </span>
          <Button variant="quiet" onClick={() => setAll(true)}>
            Show all {rows.length} items
          </Button>
        </div>
      )}
    </>
  );
}

function GoalCard({
  goal,
  filters,
  expanded,
  onToggle,
  byId,
  openId,
  onOpen,
}: {
  readonly goal: WorkMapGoal;
  readonly filters: Filters;
  readonly expanded: boolean;
  readonly onToggle: () => void;
  readonly byId: ReadonlyMap<string, WorkMapItem>;
  readonly openId: string | null;
  readonly onOpen: (id: string) => void;
}) {
  const headingId = useId();
  const panelId = useId();
  const [step, setStep] = useState<number | null>(null);
  const items = goalItems(goal);
  const counts = tally(items);
  const shown = items.filter((item) => matches(item, filters));
  const live = items
    .flatMap((item) => item.sessions)
    .filter((s) => s.state === 'working' || s.state === 'waiting');
  const working = live.filter((s) => s.state === 'working').length;
  const liveText = [
    working > 0 && `${working} ${working === 1 ? 'session' : 'sessions'} working`,
    live.length - working > 0 && `${live.length - working} waiting for you`,
  ]
    .filter(Boolean)
    .join(' · ');
  const open = expanded || (filtering(filters) && shown.length > 0);
  return (
    <Card as="article" aria-labelledby={headingId} className="overflow-hidden p-0">
      <div className="flex flex-wrap items-center gap-x-6 gap-y-3 px-5 py-4">
        <h3 className="m-0 min-w-0 flex-[1_1_22rem]">
          <button
            type="button"
            aria-expanded={open}
            aria-controls={panelId}
            onClick={onToggle}
            className="flex w-full items-start gap-3 border-0 bg-transparent p-0 text-left"
          >
            <span
              className={cn(
                'mt-1 grid transition-transform motion-reduce:transition-none',
                open && 'rotate-90',
              )}
            >
              <Icon name="caret-right" aria-hidden="true" />
            </span>
            <span className="grid min-w-0 gap-1">
              <span id={headingId} className="text-value font-bold" data-authored>
                {goal.title}
              </span>
              <span className="text-body font-normal text-muted-foreground">
                <span className="font-semibold">Done when </span>
                <span data-authored={goal.doneWhen !== null || undefined}>
                  {goal.doneWhen ?? 'No completion condition is listed.'}
                </span>
              </span>
            </span>
          </button>
        </h3>
        <div className="grid min-w-64 flex-[1_1_18rem] gap-2">
          <ProgressBar counts={counts} label={`${goal.title}: ${counts.label}`} />
          <p className="m-0 text-body">
            <span className="font-bold">
              {counts.done} of {counts.counted} done
            </span>
            <span className="text-muted-foreground"> · {counts.rest}</span>
          </p>
          {goal.capped !== undefined && (
            <p className="m-0 text-label text-[var(--clay)]">
              Counts cover the first {goal.capped} items. Compass stopped reading there.
            </p>
          )}
        </div>
        <div className="grid flex-[0_1_14rem] justify-items-start gap-1">
          <span
            className={cn(
              'text-label font-semibold',
              live.length
                ? 'text-[var(--status-working-ink)]'
                : 'font-normal text-muted-foreground',
            )}
          >
            {liveText || 'No session is working on this'}
          </span>
          <ExternalLink link={goal.source} className="text-label">
            Source
          </ExternalLink>
        </div>
      </div>
      {open && (
        <div
          id={panelId}
          className="grid gap-4 border-0 border-t border-solid border-[var(--rule)] bg-[var(--raise)] px-5 pt-4 pb-5"
        >
          {stepless(goal) ? (
            <section aria-label={`${goal.title} items`} className="grid gap-1">
              <p className="m-0 text-label text-muted-foreground">
                {filtering(filters)
                  ? `${shown.length} of ${items.length} items match the filters`
                  : 'This goal has no steps, so its items are listed directly.'}
              </p>
              <ItemList
                items={items}
                label={`${goal.title} items`}
                empty={
                  items.length
                    ? 'No work in this goal matches the filters.'
                    : 'No work is listed for this goal yet.'
                }
                filters={filters}
                byId={byId}
                openId={openId}
                onOpen={onOpen}
              />
            </section>
          ) : (
            <>
              <div className="flex flex-wrap items-center gap-2">
                <h4 className="m-0 text-label font-bold text-muted-foreground">Steps</h4>
                <button
                  type="button"
                  aria-pressed={step === null}
                  onClick={() => setStep(null)}
                  className={cn(
                    chip,
                    step === null
                      ? 'border-foreground bg-foreground text-[var(--panel)]'
                      : 'border-[var(--line)] bg-card',
                  )}
                >
                  All steps
                </button>
                <span className="text-label text-muted-foreground">
                  {filtering(filters)
                    ? `${shown.length} of ${items.length} items match the filters`
                    : 'Choose a step to show only its work'}
                </span>
              </div>
              <ul
                role="list"
                aria-label={`${goal.title} steps`}
                className="m-0 grid list-none grid-cols-[repeat(auto-fit,minmax(13rem,1fr))] gap-3 p-0"
              >
                {goal.steps.map((s) => {
                  const stepCounts = tally(s.items);
                  const on = step === s.n;
                  return (
                    <li key={s.n} className="grid">
                      <button
                        type="button"
                        aria-pressed={on}
                        onClick={() => setStep(on ? null : s.n)}
                        className={cn(
                          'grid content-start gap-2 rounded-card border border-solid bg-card px-3.5 py-3 text-left hover:border-foreground',
                          on
                            ? 'border-[var(--accent)] shadow-[0_0_0_3px_var(--status-ended-bg)]'
                            : 'border-[var(--line)]',
                        )}
                      >
                        <span className="flex items-center gap-2 font-bold">
                          <span className="grid size-6 place-items-center rounded-pill bg-[var(--sunk)] text-label">
                            {s.n === 0 ? 'All' : s.n}
                          </span>
                          <span data-authored>{s.n === 0 ? 'Across all steps' : s.name}</span>
                        </span>
                        <span
                          className="text-label text-muted-foreground"
                          data-authored={s.doneWhen !== null || undefined}
                        >
                          {s.n === 0
                            ? 'Work that serves the whole goal. Counted once, in the goal bar only.'
                            : (s.doneWhen ?? 'No completion condition is listed.')}
                        </span>
                        <ProgressBar counts={stepCounts} thin />
                        <span className="text-label">
                          <span className="font-bold">
                            {stepCounts.done} of {stepCounts.counted} done
                          </span>
                          <span className="text-muted-foreground"> · {stepCounts.rest}</span>
                        </span>
                      </button>
                    </li>
                  );
                })}
              </ul>
              {goal.steps
                .filter((s) => step === null || s.n === step)
                .map((s) => (
                  <section key={s.n} aria-label={stepLabel(s)} className="grid gap-1">
                    <h4 className="m-0 text-body font-bold" data-authored>
                      {stepLabel(s)}
                    </h4>
                    <ItemList
                      items={s.items}
                      label={`${stepLabel(s)} items`}
                      empty={
                        s.items.length
                          ? 'No work in this step matches the filters.'
                          : 'No work is listed for this step yet.'
                      }
                      filters={filters}
                      byId={byId}
                      openId={openId}
                      onOpen={onOpen}
                    />
                  </section>
                ))}
            </>
          )}
        </div>
      )}
    </Card>
  );
}

function StatusColumns({
  model,
  filters,
  onOpen,
}: {
  readonly model: WorkMapModel;
  readonly filters: Filters;
  readonly onOpen: (id: string) => void;
}) {
  const placed = model.goals.flatMap((goal) =>
    goal.steps.flatMap((step) =>
      step.items.map((item) => ({
        item,
        where: stepless(goal)
          ? goal.title
          : `${goal.title} › ${step.n === 0 ? 'Across all steps' : step.name}`,
      })),
    ),
  );
  return (
    <div className="overflow-x-auto pb-2">
      <div className="grid grid-cols-[repeat(5,minmax(15rem,1fr))] items-start gap-3">
        {COLUMN_ORDER.map((state) => {
          const cards = placed.filter(({ item }) => item.state === state && matches(item, filters));
          return (
            <section
              key={state}
              aria-label={STATE_WORDS[state]}
              className="grid gap-2 rounded-standard-card bg-[var(--sunk)] p-3"
            >
              <h3 className="m-0 flex items-center gap-2 text-body font-bold">
                <span aria-hidden="true" className={cn('size-3 rounded-[4px]', segment[state])} />
                {STATE_WORDS[state]}
                <span className="font-semibold text-muted-foreground">{cards.length}</span>
              </h3>
              {cards.length === 0 && (
                <p className="m-0 text-label text-muted-foreground">Nothing here.</p>
              )}
              <ul role="list" className="m-0 grid list-none gap-2 p-0">
                {cards.map(({ item, where }) => (
                  <li
                    key={item.id}
                    className="grid gap-1.5 rounded-card border border-solid border-[var(--rule)] bg-card p-3"
                  >
                    <span className="text-label font-semibold text-muted-foreground" data-authored>
                      {where}
                    </span>
                    <button
                      type="button"
                      onClick={() => onOpen(item.id)}
                      aria-label={`Details for ${item.title}`}
                      className={cn(
                        titleLink,
                        'border-0 bg-transparent p-0 text-left font-semibold',
                      )}
                      data-authored
                    >
                      {item.title}
                    </button>
                    <span className="flex flex-wrap items-center gap-1.5 text-label text-muted-foreground">
                      {item.issue && <ExternalLink link={item.issue}>{item.ref}</ExternalLink>}
                      {item.sessions.slice(0, 1).map((session) => (
                        <SessionChip key={session.key.session} session={session} />
                      ))}
                    </span>
                  </li>
                ))}
              </ul>
            </section>
          );
        })}
      </div>
    </div>
  );
}

function DetailsPanel({
  item,
  where,
  byId,
  onOpen,
  onClose,
  sessionGap,
}: {
  readonly item: WorkMapItem;
  readonly where: string;
  readonly sessionGap?: string | undefined;
  readonly byId: ReadonlyMap<string, WorkMapItem>;
  readonly onOpen: (id: string) => void;
  readonly onClose: () => void;
}) {
  const headingId = useId();
  const heading = useRef<HTMLHeadingElement>(null);
  // biome-ignore lint/correctness/useExhaustiveDependencies: opening another item moves focus to its heading.
  useEffect(() => heading.current?.focus(), [item.id]);
  const related = (ids: readonly string[]) =>
    ids.flatMap((id) => {
      const other = byId.get(id);
      return other ? [other] : [];
    });
  const unblocks = [...byId.values()].filter((other) => other.waitsOn.includes(item.id));
  const checked = item.checklist.filter((entry) => entry.checked).length;
  return (
    <aside
      aria-labelledby={headingId}
      className="fixed top-0 right-0 bottom-0 z-20 grid w-[min(30rem,100%)] content-start overflow-y-auto border-0 border-l border-solid border-[var(--rule)] bg-card shadow-[-12px_0_32px_rgb(31_41_51/0.16)]"
    >
      <div className="sticky top-0 grid gap-2 border-0 border-b border-solid border-[var(--rule)] bg-card px-5 py-4">
        <div className="flex items-center gap-2">
          <span className="text-label font-semibold text-muted-foreground" data-authored>
            {where}
          </span>
          <Button variant="quiet" className="ms-auto" onClick={onClose} aria-label="Close details">
            <Icon name="remove" aria-hidden="true" />
          </Button>
        </div>
        <h2
          id={headingId}
          ref={heading}
          tabIndex={-1}
          className="m-0 text-head leading-tight font-bold"
          data-authored
        >
          {item.title}
        </h2>
        <div className="flex flex-wrap items-center gap-2">
          <StateBadge state={item.state} />
          {item.changed && (
            <span className="text-label text-muted-foreground">Changed {item.changed}</span>
          )}
        </div>
      </div>
      <div className="grid gap-6 p-5">
        {item.why && (
          <p
            className={cn('m-0 rounded-card px-3.5 py-3 font-semibold', badge[item.state])}
            data-authored
          >
            {item.why}
          </p>
        )}
        {item.summary && (
          <p className="m-0" data-authored>
            {item.summary}
          </p>
        )}
        <div className="flex flex-wrap gap-2">
          {item.issue && (
            <ExternalLink link={item.issue} className="font-semibold">
              Open {item.ref}
            </ExternalLink>
          )}
          {item.planFile && (
            <ExternalLink link={item.planFile} className="font-semibold">
              Open the plan file
            </ExternalLink>
          )}
        </div>
        <section aria-label="Sessions" className="grid gap-2">
          <h3 className="m-0 text-body font-bold">Sessions</h3>
          {item.sessionsReason === 'cannot-match' && (
            <p className="m-0 text-body text-muted-foreground">
              Compass can't tell which sessions work on this.{sessionGap ? ` ${sessionGap}` : ''}
            </p>
          )}
          {item.sessionsReason === 'not-checked' && item.sessions.length === 0 && (
            <p className="m-0 text-body text-muted-foreground">
              Sessions not checked yet. Compass joins sessions to items after the first full read.
            </p>
          )}
          {item.sessions.length === 0 ? (
            (item.sessionsReason ?? 'none-found') === 'none-found' && (
              <p className="m-0 text-body text-muted-foreground">
                Compass found no session for this. A session joins an item when its branch names the
                issue.
              </p>
            )
          ) : (
            <ul role="list" className="m-0 grid list-none gap-2 p-0">
              {item.sessions.map((session) => (
                <li
                  key={session.key.session}
                  className="grid justify-items-start gap-1 rounded-card border border-solid border-[var(--rule)] px-3.5 py-3"
                >
                  <SessionChip session={session} full />
                  <span className="text-label text-muted-foreground">
                    Linked because {session.linkedBy}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </section>
        {item.checklist.length > 0 && (
          <section aria-label="Done when" className="grid gap-2">
            <h3 className="m-0 text-body font-bold">
              Done when{' '}
              <span className="text-label font-normal text-muted-foreground">
                {checked} of {item.checklist.length} checked on the issue
              </span>
            </h3>
            <ul role="list" className="m-0 grid list-none gap-1.5 p-0">
              {item.checklist.map((entry) => (
                <li key={entry.text} className="flex items-start gap-2.5 text-body">
                  <span
                    aria-hidden
                    className={cn(
                      'mt-0.5 grid size-[18px] flex-none place-items-center rounded-[5px]',
                      entry.checked
                        ? 'bg-[var(--accent)] text-[var(--on-accent)]'
                        : 'border-[1.5px] border-solid border-[var(--line)]',
                    )}
                  >
                    {entry.checked && <Icon name="check" size={12} />}
                  </span>
                  <span data-authored>
                    <span className="sr-only">{entry.checked ? 'Checked: ' : 'Not checked: '}</span>
                    {entry.text}
                  </span>
                </li>
              ))}
            </ul>
          </section>
        )}
        {[
          { label: 'Waits on', list: related(item.waitsOn) },
          { label: 'Unblocks', list: unblocks },
        ]
          .filter(({ list }) => list.length > 0)
          .map(({ label, list }) => (
            <section key={label} aria-label={label} className="grid gap-2">
              <h3 className="m-0 text-body font-bold">{label}</h3>
              <ul role="list" className="m-0 grid list-none gap-1.5 p-0">
                {list.map((other) => (
                  <li key={other.id} className="flex flex-wrap items-center gap-2.5">
                    <StateBadge state={other.state} />
                    <button
                      type="button"
                      onClick={() => onOpen(other.id)}
                      className={cn(
                        titleLink,
                        'border-0 bg-transparent p-0 text-left font-semibold',
                      )}
                      data-authored
                    >
                      {other.ref ? `${other.ref} ` : ''}
                      {other.title}
                    </button>
                  </li>
                ))}
              </ul>
            </section>
          ))}
      </div>
    </aside>
  );
}

function sourceGap(source: WorkMapSource): string | null {
  const name = source.label;
  switch (source.state) {
    case 'reading':
      return `${name} is still being read. Its goals appear here when the read finishes.`;
    case 'failed':
      return `Compass couldn't read ${name}, so its work is not shown or counted. ${source.detail ?? ''}`.trim();
    case 'refused':
      return `Compass didn't read ${name}, so its work is not shown or counted. ${source.detail ?? ''}`.trim();
    default:
      return source.capped === undefined
        ? null
        : `${name} has more than ${source.capped} items. Compass read the first ${source.capped}; the rest are not shown or counted.`;
  }
}

/* Every absence the map has, on the first layer: a source not read, a read that stopped at its cap,
   a session store Compass could not read. Silence here means everything was read. */
function NotOnTheMap({ model }: { readonly model: WorkMapModel }) {
  const gaps = model.sources.flatMap((source) => {
    const text = sourceGap(source);
    return text ? [{ key: source.href, text }] : [];
  });
  if (model.sessionGap) gaps.push({ key: 'sessions', text: model.sessionGap });
  if (gaps.length === 0) return null;
  return (
    <Card
      as="section"
      aria-label="Not everything is on this map"
      className="grid gap-2 border-l-4 border-solid border-l-[var(--amber)] px-5 py-4"
    >
      <h2 className="m-0 flex items-center gap-2 text-value font-bold">
        <span className="grid text-[var(--amber)]">
          <Icon name="help" aria-hidden="true" />
        </span>
        Not everything is on this map
      </h2>
      <ul role="list" className="m-0 grid list-disc gap-1 ps-5">
        {gaps.map((gap) => (
          <li key={gap.key} className="text-body">
            {gap.text}
          </li>
        ))}
      </ul>
    </Card>
  );
}

function WaitingOnYou({
  asks,
  byId,
  onShow,
}: {
  readonly asks: readonly WorkMapAsk[];
  readonly byId: ReadonlyMap<string, WorkMapItem>;
  readonly onShow: (id: string) => void;
}) {
  const headingId = useId();
  const [open, setOpen] = useState(true);
  const ordered = [...asks].sort(
    (a, b) => Number(a.kind !== 'decision') - Number(b.kind !== 'decision'),
  );
  return (
    <Card as="section" aria-labelledby={headingId} className="overflow-hidden p-0">
      <h2 className="m-0">
        <button
          type="button"
          aria-expanded={open}
          onClick={() => setOpen(!open)}
          className="flex w-full flex-wrap items-center gap-3 border-0 bg-transparent px-5 py-4 text-left"
        >
          <span className="grid text-[var(--amber)]">
            <Icon name="waiting" aria-hidden="true" />
          </span>
          <span id={headingId} className="text-value font-bold">
            Waiting on you
          </span>
          <span className={cn('rounded-pill px-2.5 text-label font-bold', badge.waiting)}>
            {asks.length}
          </span>
          <span className="text-label font-normal text-muted-foreground">
            Decisions first, then replies and reviews
          </span>
          <span
            className={cn(
              'ms-auto grid transition-transform motion-reduce:transition-none',
              open && 'rotate-180',
            )}
          >
            <Icon name="caret-down" aria-hidden="true" />
          </span>
        </button>
      </h2>
      {open &&
        (asks.length === 0 ? (
          <p className="m-0 px-5 pb-4 text-muted-foreground">Nothing is waiting on you.</p>
        ) : (
          <ul role="list" aria-label="Open asks" className="m-0 list-none px-5 pb-2">
            {ordered.map((ask) => {
              const item = byId.get(ask.itemId);
              return (
                <li
                  key={ask.id}
                  className="flex flex-wrap items-center gap-x-4 gap-y-2 border-0 border-t border-solid border-[var(--rule)] py-3.5"
                >
                  <span
                    className={cn(
                      'min-w-20 rounded-pill px-2.5 py-0.5 text-center text-label font-bold',
                      askKinds[ask.kind].tone,
                    )}
                  >
                    {askKinds[ask.kind].word}
                  </span>
                  <div className="grid min-w-0 flex-[1_1_24rem] gap-0.5">
                    <p className="m-0 font-semibold" data-authored>
                      {ask.text}
                    </p>
                    <p className="m-0 text-label text-muted-foreground" data-authored>
                      {item ? `${item.title}${item.ref ? ` · ${item.ref}` : ''} · ` : ''}
                      {ask.from}
                    </p>
                  </div>
                  <Button variant="quiet" onClick={() => onShow(ask.itemId)}>
                    Show on the map
                  </Button>
                </li>
              );
            })}
          </ul>
        ))}
    </Card>
  );
}

export function WorkMapPage({
  model,
  initialView = 'goal',
  initialExpanded = [],
  initialOpen = null,
}: {
  readonly model: WorkMapModel;
  readonly initialView?: WorkMapView;
  readonly initialExpanded?: readonly string[];
  readonly initialOpen?: string | null;
}) {
  const headingId = useId();
  const findId = useId();
  const [view, setView] = useState<WorkMapView>(initialView);
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(() => new Set(initialExpanded));
  const [openId, setOpenId] = useState<string | null>(initialOpen);
  const [filters, setFilters] = useState<Filters>({
    states: new Set(),
    withSession: false,
    text: '',
  });
  const byId = new Map<string, WorkMapItem>();
  const whereOf = new Map<string, { goal: WorkMapGoal; where: string }>();
  for (const goal of model.goals) {
    for (const step of goal.steps) {
      for (const item of step.items) {
        byId.set(item.id, item);
        whereOf.set(item.id, {
          goal,
          where: stepless(goal) ? goal.title : `${goal.title} › ${stepLabel(step)}`,
        });
      }
    }
  }
  const all = [...byId.values()];
  const counts = tally(all);
  const opened = openId ? byId.get(openId) : undefined;
  const toggleState = (state: ItemState) => {
    const states = new Set(filters.states);
    if (states.has(state)) states.delete(state);
    else states.add(state);
    setFilters({ ...filters, states });
  };
  const showOnMap = (id: string) => {
    const goal = whereOf.get(id)?.goal;
    setView('goal');
    if (goal) setExpanded(new Set([...expanded, goal.id]));
    setOpenId(id);
  };
  return (
    <div
      className="mx-auto grid max-w-7xl gap-7 px-4 py-6 leading-relaxed [overflow-wrap:anywhere] sm:px-6 sm:py-8"
      data-next-view-body="plan"
    >
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div className="grid gap-1.5">
          <h1 id={headingId} className="m-0 text-hero leading-tight font-extrabold">
            Work map
          </h1>
          <p className="m-0 text-muted-foreground" data-authored>
            {model.title} · {model.readFrom}
          </p>
        </div>
        <div
          role="group"
          aria-label="View"
          className="flex gap-1 rounded-control bg-[var(--sunk)] p-1"
        >
          {(
            [
              ['goal', 'By goal'],
              ['status', 'By status'],
            ] as const
          ).map(([key, label]) => (
            <button
              key={key}
              type="button"
              aria-pressed={view === key}
              onClick={() => setView(key)}
              className={cn(
                'min-h-10 rounded-[9px] border-0 px-4 font-semibold',
                view === key
                  ? 'bg-card text-foreground shadow-[0_1px_2px_rgb(31_41_51/0.12)]'
                  : 'bg-transparent text-muted-foreground',
              )}
            >
              {label}
            </button>
          ))}
        </div>
      </div>

      <NotOnTheMap model={model} />

      <WaitingOnYou asks={model.asks} byId={byId} onShow={showOnMap} />

      <Card as="section" aria-label="All work" className="grid gap-4 p-5">
        <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1">
          <h2 className="m-0 text-value font-bold">All work</h2>
          <p className="m-0 text-head font-extrabold">
            {counts.done} of {counts.counted} done
          </p>
          <p className="m-0 text-label text-muted-foreground">
            {counts.counts.dropped > 0 && `${counts.counts.dropped} dropped, not counted. `}
            {model.sources.some((source) => sourceGap(source)) &&
              'Counts cover only the work Compass read. '}
            No dates are predicted: progress is what the tracker and your sessions show today.
          </p>
        </div>
        <ProgressBar counts={counts} label={`All work: ${counts.label}`} />
        <div className="flex flex-wrap items-center gap-2">
          <span className="me-1 text-label font-semibold text-muted-foreground">Show</span>
          {COLUMN_ORDER.map((state) => {
            const on = filters.states.has(state);
            return (
              <button
                key={state}
                type="button"
                aria-pressed={on}
                onClick={() => toggleState(state)}
                className={cn(
                  chip,
                  on
                    ? 'border-foreground bg-foreground text-[var(--panel)]'
                    : 'border-[var(--line)] bg-card',
                )}
              >
                <span aria-hidden="true" className={cn('size-3 rounded-[4px]', segment[state])} />
                {STATE_WORDS[state]} <span className="font-bold">{counts.counts[state]}</span>
              </button>
            );
          })}
          <button
            type="button"
            aria-pressed={filters.withSession}
            onClick={() => setFilters({ ...filters, withSession: !filters.withSession })}
            className={cn(
              chip,
              filters.withSession
                ? 'border-foreground bg-foreground text-[var(--panel)]'
                : 'border-[var(--line)] bg-card',
            )}
          >
            Has a session
          </button>
          {filtering(filters) && (
            <Button
              variant="quiet"
              onClick={() => setFilters({ states: new Set(), withSession: false, text: '' })}
            >
              Clear
            </Button>
          )}
          <div className="ms-auto flex items-center gap-2">
            <label htmlFor={findId} className="text-label font-semibold text-muted-foreground">
              Find
            </label>
            <Input
              id={findId}
              type="search"
              value={filters.text}
              onChange={(event) => setFilters({ ...filters, text: event.target.value })}
              placeholder="Title or #number"
              className="w-52"
            />
          </div>
        </div>
      </Card>

      {view === 'goal' ? (
        <section aria-labelledby={`${headingId}-goals`} className="grid gap-3.5">
          <div className="flex flex-wrap items-baseline gap-x-4 gap-y-2">
            <h2 id={`${headingId}-goals`} className="m-0 text-head font-bold">
              Goals
            </h2>
            <p className="m-0 text-body text-muted-foreground">
              Open a goal to see its steps and the work in each.
            </p>
            <div className="ms-auto flex gap-2">
              <Button
                variant="quiet"
                onClick={() => setExpanded(new Set(model.goals.map((goal) => goal.id)))}
              >
                Open all
              </Button>
              <Button variant="quiet" onClick={() => setExpanded(new Set())}>
                Close all
              </Button>
            </div>
          </div>
          {model.goals.length === 0 ? (
            <p className="m-0 text-muted-foreground">No goals are listed.</p>
          ) : (
            model.goals.map((goal) => (
              <GoalCard
                key={goal.id}
                goal={goal}
                filters={filters}
                expanded={expanded.has(goal.id)}
                onToggle={() => {
                  const next = new Set(expanded);
                  if (next.has(goal.id)) next.delete(goal.id);
                  else next.add(goal.id);
                  setExpanded(next);
                }}
                byId={byId}
                openId={openId}
                onOpen={setOpenId}
              />
            ))
          )}
        </section>
      ) : (
        <section aria-labelledby={`${headingId}-status`} className="grid gap-3.5">
          <div className="flex flex-wrap items-baseline gap-x-4 gap-y-2">
            <h2 id={`${headingId}-status`} className="m-0 text-head font-bold">
              By status
            </h2>
            <p className="m-0 text-body text-muted-foreground">
              Every item, sorted by what needs attention first. Each card names its goal and step.
            </p>
          </div>
          <StatusColumns model={model} filters={filters} onOpen={setOpenId} />
        </section>
      )}

      <footer className="grid grid-cols-[repeat(auto-fit,minmax(18rem,1fr))] gap-6 border-0 border-t border-solid border-[var(--rule)] pt-6">
        <section aria-label="Sources" className="grid content-start gap-2">
          <h2 className="m-0 text-value font-bold">Sources</h2>
          <ul role="list" className="m-0 grid list-none gap-1 p-0">
            {model.sources.map((source) => (
              <li key={source.href} className="flex flex-wrap items-baseline gap-x-2.5">
                <ExternalLink link={source} className="font-semibold">
                  {source.label}
                </ExternalLink>
                <span className="text-label text-muted-foreground">
                  {source.state === 'reading'
                    ? 'Reading…'
                    : source.state === 'failed'
                      ? `Couldn't read · ${source.detail ?? ''}`
                      : source.state === 'refused'
                        ? `Refused · ${source.detail ?? ''}`
                        : source.capped !== undefined
                          ? `Read · stopped at ${source.capped} items`
                          : `Read · ${source.count} items`}
                </span>
              </li>
            ))}
          </ul>
        </section>
        <section aria-label="What Compass can't see" className="grid content-start gap-2">
          <h2 className="m-0 text-value font-bold">What Compass can't see</h2>
          <p className="m-0 max-w-[var(--measure)] text-muted-foreground">{model.limits}</p>
        </section>
      </footer>

      {opened && (
        <DetailsPanel
          item={opened}
          where={whereOf.get(opened.id)?.where ?? ''}
          byId={byId}
          onOpen={setOpenId}
          onClose={() => setOpenId(null)}
          sessionGap={model.sessionGap}
        />
      )}
    </div>
  );
}
