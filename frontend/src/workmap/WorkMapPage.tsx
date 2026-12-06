import { useEffect, useId } from 'react';
import { cn } from '@/lib/utils';
import { SESSION_ROW_WORDS } from '../language/glossary';
import type { PlanModel, PlanSessionReference } from '../plan/model';
import { fragmentForRoute } from '../router/grammar';
import { useControls, useValueStore } from '../controls/kit';
import { PlanFileSections, PlanSources, RepoDate, WaitingOnYou } from './WorkMapSections';
import { RouteAnchor } from '../sessions/RouteAnchor';
import { Button } from '../ui/button';
import { Card } from '../ui/card';
import { Icon, SESSION_TILE_ICONS } from '../ui/icons';
import { Input } from '../ui/input';
import { titleLink } from '../ui/link';
import {
  COUNTED,
  STATE_WORDS,
  initiallyOpen,
  fromPlan,
  laneAbsences,
  noFilters,
  type Filters,
  type CountedState,
  stepLabel,
  tally,
  type ItemState,
  type Tally,
  type WorkMapGoal,
  type WorkMapItem,
} from './model';

const segment: Readonly<Record<CountedState, string>> = {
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
  unmeasured: 'bg-[var(--sunk)] text-muted-foreground',
  unrecognised: 'bg-[var(--sunk)] text-muted-foreground',
};

const sessionStates = {
  working: { word: SESSION_ROW_WORDS.working, ink: 'text-[var(--status-working-ink)]' },
  waiting: { word: SESSION_ROW_WORDS.waitingOnYou, ink: 'text-[var(--status-waiting-ink)]' },
  quiet: { word: SESSION_ROW_WORDS.quiet, ink: 'text-[var(--status-quiet-ink)]' },
  ended: { word: SESSION_ROW_WORDS.ended, ink: 'text-[var(--status-ended-ink)]' },
  unknown: { word: SESSION_ROW_WORDS.stateNotKnown, ink: 'text-[var(--ink2)]' },
} as const;

/* Attention first: what waits on the reader, then what cannot move, then the rest. */
const COLUMN_ORDER: readonly CountedState[] = [
  'waiting',
  'blocked',
  'running',
  'not_started',
  'done',
];

const chip =
  'inline-flex min-h-9 items-center gap-2 rounded-pill border border-solid px-3 py-1.5 text-body';

function findQuery(text: string) {
  const query = text.trim().toLowerCase();
  return query === '#' ? '' : query;
}

function matchesFind(item: WorkMapItem, query: string) {
  if (!query) return true;
  const reference = item.ref?.toLowerCase();
  if (query === reference) return true;
  if (query.startsWith('#')) return false;
  return (
    item.title.toLowerCase().includes(query) ||
    (/^\d+$/.test(query) && (reference === `#${query}` || reference?.endsWith(`-${query}`)))
  );
}

function matches(item: WorkMapItem, filters: Filters): boolean {
  return (
    (filters.states.size === 0 || filters.states.has(item.state)) &&
    (!filters.withSession || !!item.sessions?.length) &&
    !!matchesFind(item, findQuery(filters.text))
  );
}

function filtering(filters: Filters): boolean {
  return filters.states.size > 0 || filters.withSession || findQuery(filters.text) !== '';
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

function SessionChip({ session }: { readonly session: PlanSessionReference }) {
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
      <span className="max-w-[22ch] truncate" data-authored>
        {session.name}
      </span>
    </RouteAnchor>
  );
}

const inlineItemSessions = 3;

function ItemRow({
  item,
  byId,
}: {
  readonly item: WorkMapItem;
  readonly byId: ReadonlyMap<string, WorkMapItem>;
}) {
  const waiting = item.waitsOn.filter((id) => byId.get(id)?.state !== 'done');
  const open = item.state !== 'done' && item.state !== 'dropped';
  const sessions = item.sessions ?? [];
  const reason = item.sessionsReason;
  return (
    <li className="flex flex-wrap items-center gap-x-4 gap-y-2 border-0 border-t border-solid border-[var(--rule)] px-3.5 py-3 first:border-t-0">
      <StateBadge state={item.state} />
      <div className="grid min-w-0 flex-[1_1_18rem] gap-0.5">
        {item.link ? (
          <a
            href={item.link.href}
            target="_blank"
            rel="noreferrer"
            data-authored
            className={cn(titleLink, 'w-fit font-semibold')}
          >
            {item.title}
          </a>
        ) : (
          <span className="font-semibold" data-authored>
            {item.title}
          </span>
        )}
        {item.additionalDates?.map((date) => (
          <RepoDate key={date.kind} date={date} />
        ))}
        {waiting.length > 0 && open && (
          <span className="text-label text-[var(--clay)]">
            Waits on {waiting.map((id) => byId.get(id)?.ref ?? 'a plan item').join(', ')}
          </span>
        )}
      </div>
      {(sessions.length > 0 || (open && reason)) && (
        <div className="flex min-w-0 flex-wrap items-center gap-1.5">
          {sessions.slice(0, inlineItemSessions).map((session) => (
            <SessionChip key={fragmentForRoute(session.key)} session={session} />
          ))}
          {sessions.length > inlineItemSessions && (
            <span className="text-label text-muted-foreground">
              and {sessions.length - inlineItemSessions} more
            </span>
          )}
          {open && reason && (reason === 'cannot-match' || !sessions.length) && (
            <span className="text-label text-muted-foreground">{laneAbsences[reason]}</span>
          )}
        </div>
      )}
      {item.link && item.ref && (
        <a
          href={item.link.href}
          target="_blank"
          rel="noreferrer"
          data-authored
          aria-label={
            item.link.href.startsWith('https://github.com/')
              ? `Open issue ${item.ref} on GitHub`
              : `Open issue ${item.ref} in Linear`
          }
          className={cn(
            titleLink,
            'inline-flex items-center gap-1 text-label text-muted-foreground',
          )}
        >
          {item.ref} <Icon name="go-to-page" aria-hidden="true" />
        </a>
      )}
    </li>
  );
}

function ItemList({
  rows,
  byId,
  empty,
}: {
  readonly rows: readonly WorkMapItem[];
  readonly byId: ReadonlyMap<string, WorkMapItem>;
  readonly empty: string;
}) {
  return rows.length ? (
    <ul
      role="list"
      className="m-0 list-none overflow-hidden rounded-card border border-solid border-[var(--rule)] bg-card p-0"
    >
      {rows.map((item) => (
        <ItemRow key={item.id} item={item} byId={byId} />
      ))}
    </ul>
  ) : (
    <p className="m-0 text-body text-muted-foreground">{empty}</p>
  );
}

function GoalCard({
  goal,
  filters,
  open,
  onToggle,
  byId,
  step,
  setStep,
}: {
  readonly goal: WorkMapGoal;
  readonly filters: Filters;
  readonly open: boolean;
  readonly onToggle: () => void;
  readonly byId: ReadonlyMap<string, WorkMapItem>;
  readonly step: number | null;
  readonly setStep: (step: number | null) => void;
}) {
  const headingId = useId();
  const panelId = useId();
  const items = goal.items;
  const counts = tally(items);
  const shown = items.filter((item) => matches(item, filters));
  const sessions = new Map(
    items.flatMap((item) =>
      (item.sessions ?? []).map((session) => [fragmentForRoute(session.key), session] as const),
    ),
  );
  const live = [...sessions.values()].filter((s) => s.state === 'working' || s.state === 'waiting');
  const working = live.filter((s) => s.state === 'working').length;
  const liveText = [
    working > 0 && `${working} ${working === 1 ? 'session' : 'sessions'} working`,
    live.length - working > 0 && `${live.length - working} waiting on you`,
  ]
    .filter(Boolean)
    .join(' · ');
  const incomplete = items.some(
    (item) =>
      item.sessions === null ||
      item.sessionsReason === 'cannot-match' ||
      item.sessionsReason === 'not-checked',
  );
  const unknownState = [...sessions.values()].some((session) => session.state === 'unknown');
  const filtered = filtering(filters);
  const selectedStep = goal.steps.some((group) => group.n === step) ? step : null;
  const stepRows = goal.steps
    .filter((group) => filtered || selectedStep === null || group.n === selectedStep)
    .map((group) => ({ group, rows: group.items.filter((item) => matches(item, filters)) }))
    .filter(({ rows }) => !filtered || rows.length > 0);
  const shownInSteps = stepRows.reduce((count, { rows }) => count + rows.length, 0);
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
        <div className="grid min-w-0 flex-[1_1_18rem] gap-2">
          <ProgressBar counts={counts} label={`${goal.title}: ${counts.label}`} />
          <p className="m-0 text-body">
            <span className="font-bold">{counts.progress}</span>
            {counts.rest && <span className="text-muted-foreground"> · {counts.rest}</span>}
          </p>
        </div>
        <div className="grid flex-[0_1_14rem] justify-items-start gap-1">
          {liveText && (
            <span className="text-label font-semibold text-[var(--status-working-ink)]">
              {liveText}
            </span>
          )}
          {incomplete && (
            <span className="text-label text-muted-foreground">Session matches are incomplete</span>
          )}
          {unknownState && (
            <span className="text-label text-muted-foreground">
              Some session states are not known
            </span>
          )}
          {!liveText && !incomplete && !unknownState && (
            <span className="text-label text-muted-foreground">No session is working on this</span>
          )}
          {goal.date && <RepoDate date={goal.date} />}
          {goal.additionalDates?.map((date) => (
            <RepoDate key={date.kind} date={date} />
          ))}
          {goal.proposal && (
            <span className="text-label text-muted-foreground">{goal.proposal}</span>
          )}
        </div>
      </div>
      {open && (
        <div
          id={panelId}
          className="grid gap-4 border-0 border-t border-solid border-[var(--rule)] bg-[var(--raise)] px-5 pt-4 pb-5"
        >
          {goal.steps.length ? (
            <>
              <div className="flex flex-wrap items-center gap-2">
                <h4 className="m-0 text-label font-bold text-muted-foreground">Steps</h4>
                <button
                  type="button"
                  aria-pressed={selectedStep === null}
                  onClick={() => setStep(null)}
                  className={cn(
                    chip,
                    selectedStep === null
                      ? 'border-foreground bg-foreground text-[var(--panel)]'
                      : 'border-[var(--line)] bg-card',
                  )}
                >
                  All steps
                </button>
                <span className="text-label text-muted-foreground">
                  {filtered
                    ? `${shownInSteps} of ${items.length} items match the filters`
                    : 'Choose a step to show only its work'}
                </span>
              </div>
              <ul
                role="list"
                aria-label={`${goal.title} steps`}
                className="m-0 grid list-none grid-cols-[repeat(auto-fit,minmax(min(100%,13rem),1fr))] gap-3 p-0"
              >
                {goal.steps.map((s) => {
                  const stepCounts = tally(s.items);
                  const on = selectedStep === s.n;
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
                          <span className="font-bold">{stepCounts.progress}</span>
                          {stepCounts.rest && (
                            <span className="text-muted-foreground"> · {stepCounts.rest}</span>
                          )}
                        </span>
                      </button>
                    </li>
                  );
                })}
              </ul>
              {stepRows.map(({ group, rows }) => (
                <section key={group.n} aria-label={stepLabel(group)} className="grid gap-1">
                  <h4 className="m-0 text-body font-bold" data-authored>
                    {stepLabel(group)}
                  </h4>
                  <ItemList rows={rows} byId={byId} empty="No work is listed for this step yet." />
                </section>
              ))}
            </>
          ) : (
            <ItemList
              rows={shown}
              byId={byId}
              empty={
                items.length
                  ? 'No work in this goal matches the filters.'
                  : 'No items serve this goal yet.'
              }
            />
          )}
        </div>
      )}
    </Card>
  );
}

export function WorkMapPage({ model }: { readonly model: PlanModel }) {
  const headingId = useId();
  const findId = useId();
  const { workMap: store } = useControls();
  const state = useValueStore(store);
  const { filters, steps, view } = state;
  const expanded = state.expanded ?? initiallyOpen(model.goals);
  useEffect(() => {
    // Wait until a goal is available so the first tracker result can supply the defaults.
    const current = store.get();
    if (current.expanded === null && model.goals.length)
      store.set({ ...current, expanded: initiallyOpen(model.goals) });
  }, [model.goals, store]);
  const filtered = filtering(filters);
  const setFilters = (filters: Filters) =>
    store.set({ ...state, filters, closedWhileFiltering: new Set() });
  const setAllOpen = (open: boolean) => {
    const keys = new Set(model.goals.map((goal) => goal.key));
    store.set({
      ...state,
      expanded: open ? keys : new Set(),
      closedWhileFiltering: !open && filtered ? keys : new Set(),
    });
  };
  const isOpen = (goal: WorkMapGoal) =>
    expanded.has(goal.key) ||
    (filtered &&
      !state.closedWhileFiltering.has(goal.key) &&
      goal.items.some((item) => matches(item, filters)));
  const toggleGoal = (goal: WorkMapGoal) => {
    const next = new Set(expanded);
    const closed = new Set(state.closedWhileFiltering);
    if (isOpen(goal)) {
      next.delete(goal.key);
      if (filtered) closed.add(goal.key);
    } else {
      next.add(goal.key);
      closed.delete(goal.key);
    }
    store.set({ ...state, expanded: next, closedWhileFiltering: closed });
  };
  const setStep = (key: string, selected: number | null) => {
    const next = new Map(steps);
    if (selected === null) next.delete(key);
    else next.set(key, selected);
    store.set({ ...state, steps: next });
  };
  const byId = new Map(
    model.goals.flatMap((goal) => goal.items.map((item) => [item.id, item] as const)),
  );
  const counts = tally([...byId.values()]);
  const unmeasured = counts.counts.unmeasured + counts.counts.unrecognised;
  const coverage = [
    model.trackerIncomplete && 'Some tracker sources are not measured.',
    model.fileWorkIncomplete && 'Some work files could not be fully read.',
  ]
    .filter(Boolean)
    .join(' ');
  const progress =
    coverage && counts.counted === 0 ? 'Item progress is not measured' : counts.progress;
  const progressLabel = counts.label.replace(counts.progress, progress);
  const toggleState = (state: ItemState) => {
    const states = new Set(filters.states);
    if (states.has(state)) states.delete(state);
    else states.add(state);
    setFilters({ ...filters, states });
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
              disabled={key === 'status'}
              className={cn(
                'min-h-10 rounded-control border-0 px-4 font-semibold',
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

      <WaitingOnYou
        asks={model.asks}
        trackerAsks={model.trackerAsks}
        waitingSessions={model.waitingSessions}
      />

      <Card as="section" aria-label="All work" className="grid gap-4 p-5">
        <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1">
          <h2 className="m-0 text-value font-bold">All work</h2>
          <p className="m-0 text-head font-extrabold">{progress}</p>
          <p className="m-0 text-label text-muted-foreground">
            {counts.counts.dropped > 0 && `${counts.counts.dropped} dropped, not counted. `}
            {unmeasured > 0 && `${unmeasured} without a measured state. `}
            {coverage || (counts.counted > 0 && 'Progress reflects the items Compass could read.')}
          </p>
        </div>
        <ProgressBar
          counts={counts}
          label={`All work: ${progressLabel}${coverage ? `. ${coverage}` : ''}`}
        />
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
            <Button variant="quiet" onClick={() => setFilters(noFilters)}>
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
              placeholder="Title, issue number or key"
              className="w-52"
            />
          </div>
        </div>
      </Card>

      <section aria-labelledby={`${headingId}-goals`} className="grid gap-3.5">
        <div className="flex flex-wrap items-baseline gap-x-4 gap-y-2">
          <h2 id={`${headingId}-goals`} className="m-0 text-head font-bold">
            Goals
          </h2>
          <p className="m-0 text-body text-muted-foreground">Open a goal to see its work.</p>
          <div className="ms-auto flex gap-2">
            <Button variant="quiet" onClick={() => setAllOpen(true)}>
              Open all
            </Button>
            <Button variant="quiet" onClick={() => setAllOpen(false)}>
              Close all
            </Button>
          </div>
        </div>
        {model.goals.length === 0 ? (
          <p className="m-0 text-muted-foreground">
            {coverage ? 'Item progress is not measured.' : 'No goals are listed.'}
          </p>
        ) : (
          model.goals.map((goal) => (
            <GoalCard
              key={goal.key}
              goal={goal}
              filters={filters}
              open={isOpen(goal)}
              onToggle={() => toggleGoal(goal)}
              byId={byId}
              step={steps.get(goal.key) ?? null}
              setStep={(selected) => setStep(goal.key, selected)}
            />
          ))
        )}
      </section>
      <PlanFileSections {...model.fileSections} />
      <PlanSources sources={model.sources} limits={model.limits} />
    </div>
  );
}
