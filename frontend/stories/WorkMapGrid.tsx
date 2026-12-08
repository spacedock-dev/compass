import { useId } from 'react';
import { cn } from '../src/lib/utils';
import { Card } from '../src/ui/card';
import { Icon, type IconName } from '../src/ui/icons';
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '../src/ui/tooltip';
import type { GridPrototypeProps } from '../src/workmap/gridPrototype';
import {
  openerId,
  stateBadgeStyles,
  STATE_WORDS,
  stepLabel,
  type ItemState,
  type WorkMapItem,
} from '../src/workmap/model';
import './WorkMapGrid.css';

const stateIcons: Record<ItemState, IconName> = {
  done: 'check',
  running: 'working',
  waiting: 'waiting',
  blocked: 'worth-a-look',
  not_started: 'unrecorded',
  dropped: 'remove',
  unmeasured: 'state-not-known',
  unrecognised: 'state-not-known',
};

function ItemSquares({
  goalKey,
  items,
  onOpen,
}: {
  readonly goalKey: string;
  readonly items: readonly WorkMapItem[];
  readonly onOpen: GridPrototypeProps['onOpen'];
}) {
  return (
    <ul role="list" className="m-0 flex list-none flex-wrap gap-1.5 p-0">
      {items.map((item) => {
        const id = openerId('grid', goalKey, item.id);
        const label = `${item.title}, ${STATE_WORDS[item.state]}`;
        return (
          <li key={item.id}>
            <Tooltip>
              <TooltipTrigger
                id={id}
                aria-label={label}
                className={cn(
                  'box-border grid size-11 cursor-pointer place-items-center rounded-control border border-solid border-[var(--line)] p-0 hover:border-foreground',
                  stateBadgeStyles[item.state],
                )}
                onClick={() => onOpen(item.id, goalKey, id)}
              >
                <Icon name={stateIcons[item.state]} size={18} />
              </TooltipTrigger>
              <TooltipContent data-authored>{label}</TooltipContent>
            </Tooltip>
          </li>
        );
      })}
    </ul>
  );
}

export function WorkMapGrid({ model, filtered, matchesItem, onOpen }: GridPrototypeProps) {
  const headingId = useId();
  const seen = new Set<string>();
  const goals = model.goals.flatMap((goal) => {
    const uniqueMatches = (items: readonly WorkMapItem[]) =>
      items.filter((item) => {
        // A shared item gets one square, under its first placement in plan order.
        if (seen.has(item.id) || !matchesItem(item)) return false;
        seen.add(item.id);
        return true;
      });
    const steps = goal.steps.flatMap((step) => {
      const items = uniqueMatches(step.items);
      return items.length || (!filtered && step.items.length === 0)
        ? [{ key: step.n, label: stepLabel(step), items }]
        : [];
    });
    const direct = goal.steps.length ? [] : uniqueMatches(goal.items);
    if (!steps.length && !direct.length && (filtered || goal.items.length)) return [];
    return [{ goal, steps, direct }];
  });

  return (
    <section aria-labelledby={headingId} className="grid min-w-0 gap-3.5">
      <h2 id={headingId} className="m-0 text-head font-bold">
        Grid
      </h2>
      {!goals.length && (
        <p className="m-0 text-body text-muted-foreground">
          {model.goals.length
            ? 'No items match these filters.'
            : model.workIncomplete
              ? 'Item progress is not measured.'
              : 'No goals are listed.'}
        </p>
      )}
      <TooltipProvider>
        {goals.map(({ goal, steps, direct }, index) => {
          const goalId = `${headingId}-goal-${index}`;
          return (
            <Card as="article" aria-labelledby={goalId} key={goal.key} className="p-0">
              <h3 id={goalId} data-authored className="m-0 px-5 py-3 text-value font-bold">
                {goal.title}
              </h3>
              {steps.map(({ key, label, items }) => (
                <section
                  key={key}
                  aria-label={label}
                  className="work-map-grid-step grid items-center gap-2 border-0 border-t border-solid border-[var(--rule)] px-5 py-2.5"
                >
                  <h4 className="m-0 text-body font-semibold" data-authored>
                    {label}
                  </h4>
                  {items.length ? (
                    <ItemSquares goalKey={goal.key} items={items} onOpen={onOpen} />
                  ) : (
                    <p className="m-0 text-body text-muted-foreground">
                      No work is listed for this step yet.
                    </p>
                  )}
                </section>
              ))}
              {!steps.length && (
                <div className="grid gap-2 border-0 border-t border-solid border-[var(--rule)] px-5 py-2.5">
                  {direct.length ? (
                    <>
                      {!goal.noStepsMeasured && (
                        <p className="m-0 text-body text-muted-foreground">
                          Compass couldn't tell how these items fit into steps.
                        </p>
                      )}
                      <ItemSquares goalKey={goal.key} items={direct} onOpen={onOpen} />
                    </>
                  ) : (
                    <p className="m-0 text-body text-muted-foreground">
                      {goal.emptyProjectPrefix
                        ? `No issues were found in the first ${goal.itemCap} project items.`
                        : 'No items serve this goal yet.'}
                    </p>
                  )}
                </div>
              )}
            </Card>
          );
        })}
      </TooltipProvider>
    </section>
  );
}
