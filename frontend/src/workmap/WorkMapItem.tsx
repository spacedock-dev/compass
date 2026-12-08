import type { ReactNode } from 'react';
import { cn } from '@/lib/utils';
import type { PlanSessionReference } from '../plan/model';
import { RouteAnchor } from '../sessions/RouteAnchor';
import { Icon, SESSION_TILE_ICONS } from '../ui/icons';
import { titleLink } from '../ui/link';
import { fromPlan, SESSION_STATES, STATE_WORDS, type ItemState, type WorkMapItem } from './model';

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

export function StateBadge({
  state,
  fit = false,
}: {
  readonly state: ItemState;
  /** Sized to its word. Without it the badge keeps a fixed width so a column of rows lines up. */
  readonly fit?: boolean;
}) {
  return (
    <span
      className={cn(
        'inline-flex flex-none items-center justify-center rounded-pill px-2.5 py-0.5 text-label font-bold',
        !fit && 'min-w-28',
        badge[state],
      )}
    >
      {STATE_WORDS[state]}
    </span>
  );
}

const dot: Readonly<Record<ItemState, string>> = {
  done: 'bg-[var(--accent)]',
  running: 'bg-[var(--status-working-ink)]',
  waiting: 'bg-[var(--status-waiting-bar)]',
  blocked: 'bg-[var(--clay)]',
  not_started: 'border-[1.5px] border-solid border-[var(--line)]',
  dropped: 'border-[1.5px] border-dashed border-[var(--line)]',
  unmeasured: 'border-[1.5px] border-dashed border-[var(--line)]',
  unrecognised: 'border-[1.5px] border-dashed border-[var(--line)]',
};

/* A state as a dot and its word, for lists where a full badge would push the title to its own line.
   The fixed width lines every title up, and fits the longest word, Waiting on you. */
export function StateDot({ state }: { readonly state: ItemState }) {
  return (
    <span className="inline-flex w-28 flex-none items-center gap-1.5 text-label font-semibold whitespace-nowrap text-muted-foreground">
      <span
        aria-hidden="true"
        className={cn('box-border size-2 flex-none rounded-pill', dot[state])}
      />
      {STATE_WORDS[state]}
    </span>
  );
}

export function SessionChip({ session }: { readonly session: PlanSessionReference }) {
  const { word, ink } = SESSION_STATES[session.state];
  return (
    <RouteAnchor
      route={fromPlan(session.key)}
      label={`Open session ${session.name}, ${word}`}
      className="inline-flex min-h-8 max-w-full min-w-0 items-center gap-1.5 rounded-pill border border-solid border-[var(--line)] bg-card px-2.5 text-label font-semibold text-foreground no-underline hover:border-foreground"
    >
      <span role="img" aria-label={word} className={cn('grid flex-none place-items-center', ink)}>
        <Icon name={SESSION_TILE_ICONS[word]} size={14} />
      </span>
      <span className="max-w-[22ch] min-w-0 truncate" data-authored>
        {session.name}
      </span>
    </RouteAnchor>
  );
}

export function IssueLink({
  item,
  children,
  className,
}: {
  readonly item: WorkMapItem;
  readonly children?: ReactNode;
  /** Replaces the quiet inline look, as the details panel's outlined link does. */
  readonly className?: string;
}) {
  const ref = item.ref ? ` ${item.ref}` : '';
  return (
    item.link && (
      <a
        href={item.link.href}
        target="_blank"
        rel="noreferrer"
        data-authored
        aria-label={
          item.link.href.startsWith('https://github.com/')
            ? `Open issue${ref} on GitHub`
            : `Open issue${ref} in Linear`
        }
        className={
          className ??
          cn(titleLink, 'inline-flex flex-none items-center gap-1 text-label text-muted-foreground')
        }
      >
        {children ?? item.ref ?? 'Open issue'} <Icon name="go-to-page" aria-hidden="true" />
      </a>
    )
  );
}

export function ItemTitle({
  item,
  id,
  onOpen,
}: {
  readonly item: WorkMapItem;
  readonly id: string;
  readonly onOpen: (opener: string) => void;
}) {
  return (
    <button
      type="button"
      id={id}
      aria-label={`Details for ${item.title}`}
      onClick={() => onOpen(id)}
      className={cn(titleLink, 'w-fit border-0 bg-transparent p-0 text-left font-semibold')}
      data-authored
    >
      {item.title}
    </button>
  );
}
