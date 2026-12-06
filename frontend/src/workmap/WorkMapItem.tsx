import type { ReactNode } from 'react';
import { cn } from '@/lib/utils';
import { SESSION_ROW_WORDS } from '../language/glossary';
import type { PlanSessionReference } from '../plan/model';
import { fragmentForRoute } from '../router/grammar';
import { RouteAnchor } from '../sessions/RouteAnchor';
import { Icon, SESSION_TILE_ICONS } from '../ui/icons';
import { titleLink } from '../ui/link';
import { fromPlan, STATE_WORDS, type ItemState, type WorkMapItem } from './model';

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

export function StateBadge({ state }: { readonly state: ItemState }) {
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

export function SessionChip({
  session,
  before,
}: {
  readonly session: PlanSessionReference;
  readonly before?: (() => void) | undefined;
}) {
  const { word, ink } = sessionStates[session.state];
  return (
    <RouteAnchor
      route={fromPlan(session.key)}
      {...(before
        ? { before, extra: { 'data-panel-session': fragmentForRoute(session.key) } }
        : {})}
      label={`Open session ${session.name}, ${word}`}
      className="inline-flex min-h-8 max-w-full items-center gap-1.5 rounded-pill border border-solid border-[var(--line)] bg-card px-2.5 text-label font-semibold text-foreground no-underline hover:border-foreground"
    >
      <span role="img" aria-label={word} className={cn('grid place-items-center', ink)}>
        <Icon name={SESSION_TILE_ICONS[word]} size={14} />
      </span>
      <span className={cn('min-w-0', !before && 'max-w-[22ch] truncate')} data-authored>
        {session.name}
      </span>
    </RouteAnchor>
  );
}

export function IssueLink({
  item,
  children,
}: {
  readonly item: WorkMapItem;
  readonly children?: ReactNode;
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
        className={cn(titleLink, 'inline-flex items-center gap-1 text-label text-muted-foreground')}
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
