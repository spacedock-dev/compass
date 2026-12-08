import { useLayoutEffect, useRef } from 'react';
import { cn } from '@/lib/utils';
import { useControls } from '../controls/kit';
import { Button } from '../ui/button';
import { IssueLink, ItemTitle, SessionChip } from './WorkMapItem';
import {
  type CountedState,
  type ItemPlacement,
  itemSessionAbsence,
  openerId,
  STATE_WORDS,
  STEP_ROWS,
} from './model';

export function StatusColumns({
  placed,
  showEmpty,
  incompleteMatches,
  order,
  segment,
  expandedLists,
  onOpen,
}: {
  readonly placed: readonly ItemPlacement[];
  readonly showEmpty: boolean;
  readonly incompleteMatches: boolean;
  readonly order: readonly CountedState[];
  readonly segment: Readonly<Record<CountedState, string>>;
  readonly expandedLists: ReadonlySet<string>;
  readonly onOpen: (id: string, goalKey: string, opener: string) => void;
}) {
  return (
    <div
      role="region"
      aria-label="Status columns"
      tabIndex={0}
      className="min-w-0 overflow-x-auto pb-2"
    >
      {/* 12rem keeps all five columns on a 1100px page; narrower windows scroll the row instead. */}
      <div className="grid grid-cols-[repeat(5,minmax(12rem,1fr))] items-start gap-3">
        {order.map((state) => (
          <StatusColumn
            key={state}
            state={state}
            cards={placed.filter(({ item }) => item.state === state)}
            showEmpty={showEmpty}
            waitingIncomplete={state === 'waiting' && incompleteMatches}
            swatch={segment[state]}
            showAll={expandedLists.has(statusListKey(state))}
            onOpen={onOpen}
          />
        ))}
      </div>
    </div>
  );
}

function statusListKey(state: CountedState) {
  return `status:${state}`;
}

function StatusColumn({
  state,
  cards,
  showEmpty,
  waitingIncomplete,
  swatch,
  showAll,
  onOpen,
}: {
  readonly state: CountedState;
  readonly cards: readonly ItemPlacement[];
  readonly showEmpty: boolean;
  readonly waitingIncomplete: boolean;
  readonly swatch: string;
  readonly showAll: boolean;
  readonly onOpen: (id: string, goalKey: string, opener: string) => void;
}) {
  const { workMap: store } = useControls();
  const focusRevealedCard = useRef(false);
  const list = useRef<HTMLUListElement>(null);
  useLayoutEffect(() => {
    if (showAll && focusRevealedCard.current) {
      focusRevealedCard.current = false;
      list.current?.children[STEP_ROWS]?.querySelector('button')?.focus();
    }
  }, [showAll]);
  const expand = () => {
    focusRevealedCard.current = true;
    const current = store.get();
    store.set({
      ...current,
      expandedLists: new Set([...current.expandedLists, statusListKey(state)]),
    });
  };
  const limited = !showAll && cards.length > STEP_ROWS;
  const shown = limited ? cards.slice(0, STEP_ROWS) : cards;
  return (
    <section
      aria-label={STATE_WORDS[state]}
      className="grid min-w-0 gap-2 rounded-standard-card bg-[var(--sunk)] p-3"
    >
      <h3 className="m-0 flex items-center gap-2 px-1 text-body font-bold">
        <span aria-hidden="true" className={cn('size-3 flex-none rounded-[4px]', swatch)} />
        {STATE_WORDS[state]}{' '}
        <span className="ms-auto font-semibold text-muted-foreground">{cards.length}</span>
      </h3>
      {cards.length === 0 && showEmpty && (
        <p className="m-0 px-1 text-label text-muted-foreground">
          {waitingIncomplete ? 'No items are marked as waiting on you.' : 'Nothing here.'}
        </p>
      )}
      {waitingIncomplete && (
        <p className="m-0 px-1 text-label text-muted-foreground">Session matches are incomplete.</p>
      )}
      <ul ref={list} role="list" className="m-0 grid list-none gap-2 p-0">
        {shown.map(({ item, goal, step }) => {
          const id = openerId('status', goal.key, item.id);
          const session = item.sessions?.[0];
          const absence = itemSessionAbsence(item);
          const where = `${goal.title}${step ? ` › ${step.n === 0 ? 'Across all steps' : step.name}` : ''}`;
          return (
            <li
              key={id}
              /* One minmax(0,1fr) track: an auto track grows to a session name's unwrapped width and
                 pushes the card's contents past its edge. */
              className="grid min-w-0 grid-cols-[minmax(0,1fr)] gap-1.5 rounded-card border border-solid border-[var(--rule)] bg-card px-3.5 py-3"
            >
              <span
                className="line-clamp-2 text-label text-muted-foreground"
                title={where}
                data-authored
              >
                {where}
              </span>
              <ItemTitle
                item={item}
                id={id}
                onOpen={(opener) => onOpen(item.id, goal.key, opener)}
              />
              {/* Wraps rather than cutting short: a narrow column puts the session on its own line
                  at the card's full width, where its name can still be read. */}
              <span className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 text-label text-muted-foreground">
                <IssueLink item={item} />
                {session && <SessionChip session={session} />}
                {absence && <span>{absence}</span>}
              </span>
            </li>
          );
        })}
      </ul>
      {limited && (
        <div className="grid justify-items-start gap-1 px-1">
          <span className="text-label text-muted-foreground">
            Showing {STEP_ROWS} of {cards.length}
          </span>
          <Button variant="quiet" onClick={expand}>
            Show all {cards.length}
          </Button>
        </div>
      )}
    </section>
  );
}
