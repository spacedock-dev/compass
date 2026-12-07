import { cn } from '@/lib/utils';
import { IssueLink, ItemTitle, SessionChip } from './WorkMapItem';
import {
  type CountedState,
  type ItemPlacement,
  itemSessionAbsence,
  openerId,
  STATE_WORDS,
} from './model';

export function StatusColumns({
  placed,
  showEmpty,
  incompleteMatches,
  order,
  segment,
  onOpen,
}: {
  readonly placed: readonly ItemPlacement[];
  readonly showEmpty: boolean;
  readonly incompleteMatches: boolean;
  readonly order: readonly CountedState[];
  readonly segment: Readonly<Record<CountedState, string>>;
  readonly onOpen: (id: string, goalKey: string, opener: string) => void;
}) {
  return (
    <div
      role="region"
      aria-label="Status columns"
      tabIndex={0}
      className="min-w-0 overflow-x-auto pb-2"
    >
      <div className="grid grid-cols-[repeat(5,minmax(15rem,1fr))] items-start gap-3">
        {order.map((state) => {
          const cards = placed.filter(({ item }) => item.state === state);
          const waitingIncomplete = state === 'waiting' && incompleteMatches;
          return (
            <section
              key={state}
              aria-label={STATE_WORDS[state]}
              className="grid min-w-0 gap-2 rounded-standard-card bg-[var(--sunk)] p-3"
            >
              <h3 className="m-0 flex items-center gap-2 text-body font-bold">
                <span aria-hidden="true" className={cn('size-3 rounded-[4px]', segment[state])} />
                {STATE_WORDS[state]}{' '}
                <span className="font-semibold text-muted-foreground">{cards.length}</span>
              </h3>
              {cards.length === 0 && showEmpty && (
                <p className="m-0 text-label text-muted-foreground">
                  {waitingIncomplete ? 'No items are marked as waiting on you.' : 'Nothing here.'}
                </p>
              )}
              {waitingIncomplete && (
                <p className="m-0 text-label text-muted-foreground">
                  Session matches are incomplete.
                </p>
              )}
              <ul role="list" className="m-0 grid list-none gap-2 p-0">
                {cards.map(({ item, goal, step }) => {
                  const id = openerId('status', goal.key, item.id);
                  const session = item.sessions?.[0];
                  const absence = itemSessionAbsence(item);
                  return (
                    <li
                      key={id}
                      className="grid min-w-0 gap-1.5 rounded-card border border-solid border-[var(--line)] bg-card p-3"
                    >
                      <span
                        className="text-label font-semibold text-muted-foreground"
                        data-authored
                      >
                        {goal.title}
                        {step && ` › ${step.n === 0 ? 'Across all steps' : step.name}`}
                      </span>
                      <ItemTitle
                        item={item}
                        id={id}
                        onOpen={(opener) => onOpen(item.id, goal.key, opener)}
                      />
                      <span className="flex flex-wrap items-center gap-1.5 text-label text-muted-foreground">
                        <IssueLink item={item} />
                        {session && <SessionChip session={session} />}
                        {absence && <span>{absence}</span>}
                      </span>
                    </li>
                  );
                })}
              </ul>
            </section>
          );
        })}
      </div>
    </div>
  );
}
