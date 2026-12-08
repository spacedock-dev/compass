import { memo, useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef } from 'react';
import { cn } from '@/lib/utils';
import { SHOWN } from '../language/glossary';
import { type PlanModel, sourceGap } from '../plan/model';
import { fragmentForRoute } from '../router/grammar';
import { useControls, useValueStore } from '../controls/kit';
import {
  MapAbsences,
  PlanFileSections,
  PlanSources,
  RepoDate,
  WaitingOnYou,
} from './WorkMapSections';
import { Button } from '../ui/button';
import { Card } from '../ui/card';
import { Icon } from '../ui/icons';
import { Input } from '../ui/input';
import { IssueLink, ItemTitle, SessionChip, StateBadge } from './WorkMapItem';
import { DetailsPanel } from './DetailsPanel';
import { StatusColumns } from './StatusColumns';
import {
  COUNTED,
  STATE_WORDS,
  initiallyOpen,
  itemPlacements,
  itemSessionAbsence,
  STEP_ROWS,
  noFilters,
  sessionMatchesIncomplete,
  openerId,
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

/* Work reads left to right toward done: planned first, then what waits on the reader, what cannot
   move, what is under way, and what finished. The owner chose this order on 2026-12-08. */
const COLUMN_ORDER: readonly CountedState[] = [
  'not_started',
  'waiting',
  'blocked',
  'running',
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

function matchingItems(items: readonly WorkMapItem[], filters: Filters) {
  const includes = (item: WorkMapItem) => matches(item, filters);
  // A broad Find can open another goal while leaving most of the lists already on screen intact.
  return items.every(includes) ? items : items.filter(includes);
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

const inlineItemSessions = 3;

const ItemRow = memo(function ItemRow({
  item,
  byId,
  goalKey,
  onOpen,
}: {
  readonly item: WorkMapItem;
  readonly byId: ReadonlyMap<string, WorkMapItem>;
  readonly goalKey: string;
  readonly onOpen: (id: string, goalKey: string, opener: string) => void;
}) {
  const waiting = (item.waitsOn ?? []).filter((id) => byId.get(id)?.state !== 'done');
  const open = item.state !== 'done' && item.state !== 'dropped';
  const sessions = item.sessions ?? [];
  const absence = itemSessionAbsence(item);
  return (
    <li className="flex flex-wrap items-center gap-x-4 gap-y-2 border-0 border-t border-solid border-[var(--rule)] px-3.5 py-3 first:border-t-0">
      <StateBadge state={item.state} />
      <div className="grid min-w-0 flex-[1_1_18rem] gap-0.5">
        <ItemTitle
          item={item}
          id={openerId('goal', goalKey, item.id)}
          onOpen={(id) => onOpen(item.id, goalKey, id)}
        />
        {item.additionalDates?.map((date) => (
          <RepoDate key={date.kind} date={date} />
        ))}
        {waiting.length > 0 && open && (
          <span className="text-label text-[var(--clay)]">
            Waits on{' '}
            {waiting
              .map((id) => (byId.has(id) ? (byId.get(id)?.ref ?? 'an item on the map') : id))
              .join(', ')}
          </span>
        )}
      </div>
      {(sessions.length > 0 || absence) && (
        <div className="flex min-w-0 flex-wrap items-center gap-1.5">
          {sessions.slice(0, inlineItemSessions).map((session) => (
            <SessionChip key={fragmentForRoute(session.key)} session={session} />
          ))}
          {sessions.length > inlineItemSessions && (
            <span className="text-label text-muted-foreground">
              and {sessions.length - inlineItemSessions} more
            </span>
          )}
          {absence && <span className="text-label text-muted-foreground">{absence}</span>}
        </div>
      )}
      {item.ref && <IssueLink item={item} />}
    </li>
  );
});

const ItemList = memo(function ItemList({
  rows,
  byId,
  goalKey,
  onOpen,
  empty,
  label,
  listKey,
  showAll,
}: {
  readonly rows: readonly WorkMapItem[];
  readonly byId: ReadonlyMap<string, WorkMapItem>;
  readonly goalKey: string;
  readonly onOpen: (id: string, goalKey: string, opener: string) => void;
  readonly empty: string;
  readonly label: string;
  readonly listKey: string;
  readonly showAll: boolean;
}) {
  const { workMap: store } = useControls();
  const focusRevealedRow = useRef(false);
  const list = useRef<HTMLUListElement>(null);
  useLayoutEffect(() => {
    if (showAll && focusRevealedRow.current) {
      focusRevealedRow.current = false;
      list.current?.children[STEP_ROWS]?.querySelector('button')?.focus();
    }
  }, [showAll]);
  const expandList = () => {
    focusRevealedRow.current = true;
    const current = store.get();
    store.set({ ...current, expandedLists: new Set([...current.expandedLists, listKey]) });
  };
  if (!rows.length) return <p className="m-0 text-body text-muted-foreground">{empty}</p>;

  const limited = !showAll && rows.length > STEP_ROWS;
  const shown = limited ? rows.slice(0, STEP_ROWS) : rows;
  return (
    <>
      <ul
        ref={list}
        role="list"
        aria-label={label}
        className="m-0 list-none overflow-hidden rounded-card border border-solid border-[var(--rule)] bg-card p-0"
      >
        {shown.map((item) => (
          <ItemRow key={item.id} item={item} byId={byId} goalKey={goalKey} onOpen={onOpen} />
        ))}
      </ul>
      {limited && (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <span className="text-label text-muted-foreground">
            Showing {STEP_ROWS} of {rows.length}
          </span>
          <Button variant="quiet" onClick={expandList}>
            Show all {rows.length}
          </Button>
        </div>
      )}
    </>
  );
});

function GoalCard({
  goal,
  filters,
  open,
  onToggle,
  expandedLists,
  byId,
  onOpen,
  step,
  setStep,
}: {
  readonly goal: WorkMapGoal;
  readonly filters: Filters;
  readonly open: boolean;
  readonly onToggle: () => void;
  readonly expandedLists: ReadonlySet<string>;
  readonly byId: ReadonlyMap<string, WorkMapItem>;
  readonly onOpen: (id: string, goalKey: string, opener: string) => void;
  readonly step: number | null;
  readonly setStep: (step: number | null) => void;
}) {
  const headingId = useId();
  const panelId = useId();
  const items = goal.items;
  const counts = tally(items);
  const emptyPrefix = goal.emptyProjectPrefix
    ? `No issues were found in the first ${goal.itemCap} project items.`
    : null;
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
  const incomplete = items.some(sessionMatchesIncomplete);
  const unknownState = [...sessions.values()].some((session) => session.state === 'unknown');
  const filtered = filtering(filters);
  const selectedStep = goal.steps.some((group) => group.n === step) ? step : null;
  const stepRows = goal.steps
    .filter((group) => filtered || selectedStep === null || group.n === selectedStep)
    .map((group) => ({ group, rows: filtered ? matchingItems(group.items, filters) : group.items }))
    .filter(({ rows }) => !filtered || rows.length > 0);
  const shownInSteps = stepRows.reduce((count, { rows }) => count + rows.length, 0);
  const directListKey = openerId('goal-list', goal.key);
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
          <ProgressBar counts={counts} label={`${goal.title}: ${emptyPrefix ?? counts.label}`} />
          <p className="m-0 text-body">
            <span className="font-bold">{emptyPrefix ?? counts.progress}</span>
            {counts.rest && <span className="text-muted-foreground"> · {counts.rest}</span>}
          </p>
          {goal.itemCap !== undefined && (
            <p className="m-0 text-label text-muted-foreground">
              Counts cover the first {goal.itemCap} items.
            </p>
          )}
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
          {goal.itemCap === undefined && !liveText && !incomplete && !unknownState && (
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
              {stepRows.map(({ group, rows }) => {
                const listKey = openerId('step-list', goal.key, String(group.n));
                return (
                  <section key={group.n} aria-label={stepLabel(group)} className="grid gap-1">
                    <h4 className="m-0 text-body font-bold" data-authored>
                      {stepLabel(group)}
                    </h4>
                    <ItemList
                      rows={rows}
                      label={`${stepLabel(group)} items`}
                      listKey={listKey}
                      showAll={expandedLists.has(listKey)}
                      byId={byId}
                      goalKey={goal.key}
                      onOpen={onOpen}
                      empty="No work is listed for this step yet."
                    />
                  </section>
                );
              })}
            </>
          ) : (
            <>
              {!emptyPrefix && (
                <p className="m-0 text-body text-muted-foreground">
                  {goal.noStepsMeasured
                    ? 'This goal has no steps, so its items are listed directly.'
                    : "Compass couldn't tell how these items fit into steps."}
                </p>
              )}
              <ItemList
                rows={filtered ? matchingItems(items, filters) : items}
                label={`${goal.title} items`}
                listKey={directListKey}
                showAll={expandedLists.has(directListKey)}
                byId={byId}
                goalKey={goal.key}
                onOpen={onOpen}
                empty={
                  items.length
                    ? 'No work in this goal matches the filters.'
                    : (emptyPrefix ?? 'No items serve this goal yet.')
                }
              />
            </>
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
  const { details, filters, steps, view } = state;
  const heading = useRef<HTMLHeadingElement>(null);
  const goalViewButton = useRef<HTMLButtonElement>(null);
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
  const placed = useMemo(() => itemPlacements(model.goals), [model.goals]);
  const byId = useMemo(() => new Map(placed.map(({ item }) => [item.id, item])), [placed]);
  const opened =
    placed.find(({ item, goal }) => item.id === details?.itemId && goal.key === details.goalKey) ??
    placed.find(({ item }) => item.id === details?.itemId);
  const itemLeft = details !== null && opened === undefined;
  useEffect(() => {
    if (itemLeft && store.get().details === details) {
      store.set({ ...store.get(), details: null, itemLeftMap: true });
    }
  }, [details, itemLeft, store]);

  useLayoutEffect(() => {
    // The panel has restored its focus in the layout pass. Another visit starts at its heading.
    const current = store.get();
    if (current.details?.returningSession) {
      store.set({ ...current, details: { ...current.details, returningSession: null } });
    }
  }, [store]);

  const selectDetails = useCallback(
    (itemId: string, goalKey: string, opener: string) => ({
      itemId,
      goalKey,
      opener,
      openVersion: (store.get().details?.openVersion ?? 0) + 1,
      returningSession: null,
    }),
    [store],
  );
  const openDetails = useCallback(
    (itemId: string, goalKey: string, opener: string) =>
      store.set({
        ...store.get(),
        details: selectDetails(itemId, goalKey, opener),
        itemLeftMap: false,
      }),
    [selectDetails, store],
  );
  const closeDetails = () => {
    store.set({ ...store.get(), details: null });
    const opener = details && document.getElementById(details.opener);
    (opener ?? heading.current)?.focus();
  };
  const showOnMap = (id: string, opener: string) => {
    const placement = placed.find(({ item }) => item.id === id);
    if (!placement) return;
    const { goal, step } = placement;
    const nextSteps = new Map(steps);
    if (step && nextSteps.has(goal.key)) nextSteps.set(goal.key, step.n);
    else nextSteps.delete(goal.key);
    store.set({
      ...store.get(),
      view: 'goal',
      expanded: new Set([...expanded, goal.key]),
      steps: nextSteps,
      details: selectDetails(id, goal.key, opener),
      itemLeftMap: false,
    });
  };
  const counts = tally([...byId.values()]);
  const unmeasured = counts.counts.unmeasured + counts.counts.unrecognised;
  const gaps = model.sources.flatMap((source) => {
    const message = sourceGap(source);
    return message ? [{ id: source.id, message }] : [];
  });
  const coverage = gaps.length ? 'Counts cover only the work Compass read.' : '';
  const progress =
    model.workIncomplete && counts.counted === 0
      ? 'Item progress is not measured'
      : counts.progress;
  const progressLabel = counts.label.replace(counts.progress, progress);
  const statusMatches =
    view === 'status' ? placed.filter(({ item }) => matches(item, filters)) : [];
  const statusCards = statusMatches.filter(({ item }) =>
    COUNTED.some((state) => state === item.state),
  );
  const statusUnmeasured = model.workIncomplete || unmeasured > 0;
  const noStatusMatches = filtered && statusCards.length === 0;
  const matchingUnmeasured =
    noStatusMatches &&
    statusMatches.every(({ item }) => item.state === 'unmeasured' || item.state === 'unrecognised')
      ? new Set(statusMatches.map(({ item }) => item.id)).size
      : 0;
  const toggleState = (state: ItemState) => {
    const states = new Set(filters.states);
    if (states.has(state)) states.delete(state);
    else states.add(state);
    setFilters({ ...filters, states });
  };
  return (
    <div
      className="mx-auto grid min-w-0 max-w-7xl gap-7 px-4 py-6 leading-relaxed [overflow-wrap:anywhere] sm:px-6 sm:py-8"
      data-next-view-body="plan"
    >
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div className="grid gap-1.5">
          <h1
            id={headingId}
            ref={heading}
            tabIndex={-1}
            className="m-0 text-hero leading-tight font-extrabold"
          >
            {SHOWN.plan}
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
              ref={key === 'goal' ? goalViewButton : undefined}
              aria-pressed={view === key}
              onClick={() => store.set({ ...store.get(), view: key })}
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

      <MapAbsences gaps={gaps} unreadSessionStores={model.unreadSessionStores} />
      <WaitingOnYou
        asks={model.asks}
        trackerAsks={model.trackerAsks}
        waitingSessions={model.waitingSessions}
        items={byId}
        onShow={showOnMap}
      />

      <Card as="section" aria-label="All work" className="grid gap-4 p-5">
        <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1">
          <h2 className="m-0 text-value font-bold">All work</h2>
          <p className="m-0 text-head font-extrabold">{progress}</p>
          <p className="m-0 text-label text-muted-foreground">
            {counts.counts.dropped > 0 && `${counts.counts.dropped} dropped, not counted. `}
            {unmeasured > 0 && `${unmeasured} without a measured state. `}
            {coverage && <span>{coverage}</span>}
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

      {(itemLeft || state.itemLeftMap) && (
        <p role="status" className="m-0 text-muted-foreground">
          This item is no longer on the Work map.
        </p>
      )}
      {view === 'goal' ? (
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
              {model.workIncomplete ? 'Item progress is not measured.' : 'No goals are listed.'}
            </p>
          ) : (
            model.goals.map((goal) => (
              <GoalCard
                key={goal.key}
                goal={goal}
                filters={filters}
                open={isOpen(goal)}
                onToggle={() => toggleGoal(goal)}
                expandedLists={state.expandedLists}
                byId={byId}
                onOpen={openDetails}
                step={steps.get(goal.key) ?? null}
                setStep={(selected) => setStep(goal.key, selected)}
              />
            ))
          )}
        </section>
      ) : (
        <section aria-labelledby={`${headingId}-status`} className="grid min-w-0 gap-3.5">
          <h2 id={`${headingId}-status`} className="m-0 text-head font-bold">
            By status
          </h2>
          <p className="m-0 text-body text-muted-foreground">
            A shared item has a card for each goal it serves.
          </p>
          {statusUnmeasured && (
            <p className="m-0 text-body text-muted-foreground">
              {counts.counted === 0
                ? 'Item progress is not measured.'
                : [coverage, unmeasured > 0 && `${unmeasured} without a measured state.`]
                    .filter(Boolean)
                    .join(' ')}
            </p>
          )}
          {matchingUnmeasured > 0 ? (
            <div className="flex flex-wrap items-center gap-2">
              <p role="status" className="m-0 text-body text-muted-foreground">
                {matchingUnmeasured === 1
                  ? 'The matching item has no measured state.'
                  : 'The matching items have no measured state.'}
              </p>
              <Button
                variant="quiet"
                onClick={() => {
                  store.set({ ...store.get(), view: 'goal', closedWhileFiltering: new Set() });
                  goalViewButton.current?.focus();
                }}
              >
                View by goal
              </Button>
            </div>
          ) : (
            noStatusMatches && (
              <p className="m-0 text-body text-muted-foreground">No items match these filters.</p>
            )
          )}
          <StatusColumns
            placed={statusCards}
            showEmpty={!statusUnmeasured && !noStatusMatches}
            incompleteMatches={[...byId.values()].some(sessionMatchesIncomplete)}
            order={COLUMN_ORDER}
            segment={segment}
            expandedLists={state.expandedLists}
            onOpen={openDetails}
          />
        </section>
      )}
      <PlanFileSections {...model.fileSections} />
      <PlanSources
        sources={model.sources}
        limits={model.limits}
        unreadSessionStores={model.unreadSessionStores}
      />
      {details && opened && (
        <DetailsPanel
          key={opened.item.id}
          placement={opened}
          unreadSessionStores={model.unreadSessionStores}
          byId={byId}
          openVersion={details.openVersion}
          returningSession={details.returningSession}
          onSession={(key) =>
            store.set({ ...store.get(), details: { ...details, returningSession: key } })
          }
          onOpen={(id) => {
            const placement =
              placed.find(({ item, goal }) => item.id === id && goal.key === opened.goal.key) ??
              placed.find(({ item }) => item.id === id);
            if (placement) openDetails(id, placement.goal.key, details.opener);
          }}
          onClose={closeDetails}
        />
      )}
    </div>
  );
}
