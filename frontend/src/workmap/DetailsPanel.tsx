import { cn } from '@/lib/utils';
import { useEffect, useId, useLayoutEffect, useRef } from 'react';
import { fragmentForRoute } from '../router/grammar';
import { RouteAnchor } from '../sessions/RouteAnchor';
import { Button, buttonVariants } from '../ui/button';
import { Icon } from '../ui/icons';
import { StatusTile } from '../ui/status-tile';
import { IssueLink, StateBadge, StateDot } from './WorkMapItem';
import { RepoDate, TrackerLink } from './WorkMapSections';
import type { SessionStoreKey } from '../api/plan';
import {
  fromPlan,
  laneAbsences,
  SESSION_STATES,
  sessionStoreGap,
  stepLabel,
  type ItemPlacement,
  type WorkMapItem,
} from './model';

export function DetailsPanel({
  placement: { item, goal, step },
  unreadSessionStores,
  byId,
  openVersion,
  returningSession,
  onSession,
  onOpen,
  onClose,
}: {
  readonly placement: ItemPlacement;
  readonly unreadSessionStores: readonly SessionStoreKey[];
  readonly byId: ReadonlyMap<string, WorkMapItem>;
  readonly openVersion: number;
  readonly returningSession: string | null;
  readonly onSession: (key: string) => void;
  readonly onOpen: (id: string) => void;
  readonly onClose: () => void;
}) {
  const headingId = useId();
  const heading = useRef<HTMLHeadingElement>(null);
  const panel = useRef<HTMLElement>(null);
  const lastOpen = useRef<number | null>(null);
  useLayoutEffect(() => {
    if (lastOpen.current === openVersion) return;
    const returning = lastOpen.current === null ? returningSession : null;
    lastOpen.current = openVersion;
    const link = returning
      ? [
          ...(panel.current?.querySelectorAll<HTMLAnchorElement>('[data-panel-session]') ?? []),
        ].find((node) => node.dataset['panelSession'] === returning)
      : undefined;
    (link ?? heading.current)?.focus();
  }, [openVersion, returningSession]);
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented || event.isComposing) return;
      event.preventDefault();
      onClose();
    };
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, [onClose]);

  const others = [...byId.values()].filter((other) => other.id !== item.id);
  const unblocks = others.flatMap((other) => (other.waitsOn?.includes(item.id) ? [other.id] : []));
  const reverseIncomplete = others.some((other) => !other.waitsOn || other.waitsOnOmitted > 0);
  const anyRead = others.some((other) => other.waitsOn || other.waitsOnOmitted > 0);
  const reverseNotice = reverseIncomplete
    ? unblocks.length
      ? 'Other items may also wait on this.'
      : anyRead
        ? 'Compass could not check every item.'
        : 'Compass could not tell which items wait on this.'
    : null;
  const checklist = item.checklist ?? [];
  const checked = checklist.filter((entry) => entry.checked).length;
  const sessions = item.sessions ?? [];
  const reason =
    (item.state === 'blocked' || item.state === 'waiting' || item.state === 'dropped') &&
    item.reason?.trim();
  const sessionAbsence = item.sessionsReason ?? 'not-checked';
  const panelLinks = (item.link || item.planFile) && (
    <div className="flex flex-wrap items-center gap-2">
      {item.link && (
        <IssueLink
          item={item}
          className={cn(buttonVariants({ emphasis: 'secondary' }), 'no-underline')}
        >
          Open issue{item.ref ? ` ${item.ref}` : ''}
          {item.link.href.startsWith('https://github.com/') ? ' on GitHub' : ' in Linear'}
        </IssueLink>
      )}
      {item.planFile && (
        <TrackerLink
          link={item.planFile}
          className={cn(buttonVariants({ emphasis: 'secondary' }), 'no-underline')}
        >
          Open the plan file
        </TrackerLink>
      )}
    </div>
  );
  return (
    <aside
      ref={panel}
      aria-labelledby={headingId}
      className="fixed top-0 right-0 bottom-0 z-20 grid w-[min(30rem,100%)] grid-cols-[minmax(0,1fr)] content-start overflow-y-auto border-0 border-l border-solid border-[var(--rule)] bg-card shadow-[-12px_0_32px_rgb(31_41_51/0.12)]"
    >
      <div className="sticky top-0 grid grid-cols-[minmax(0,1fr)] gap-3 border-0 border-b border-solid border-[var(--sunk)] bg-card px-6 py-4">
        <div className="flex items-center gap-3">
          <span
            className="min-w-0 flex-1 truncate text-label text-muted-foreground"
            title={`${goal.title}${step ? ` › ${stepLabel(step)}` : ''}`}
            data-authored
          >
            {goal.title}
            {step && ` › ${stepLabel(step)}`}
          </span>
          <Button variant="quiet" className="shrink-0" onClick={onClose} aria-label="Close details">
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
        <div className="flex flex-wrap items-center gap-3">
          <StateBadge state={item.state} fit />
          {item.changed?.at && !Number.isNaN(Date.parse(item.changed.at)) ? (
            <RepoDate date={item.changed} />
          ) : (
            <span className="text-label text-muted-foreground">Change date is not known.</span>
          )}
        </div>
      </div>
      <div className="grid grid-cols-[minmax(0,1fr)] gap-7 px-6 pt-6 pb-8">
        <div className="grid grid-cols-[minmax(0,1fr)] gap-4">
          {reason && (
            <section aria-label="Reason" className="rounded-card bg-[var(--sunk)] px-3.5 py-3">
              <p className="m-0 font-semibold" data-authored>
                {reason}
              </p>
            </section>
          )}
          {item.summary?.trim() ? (
            <p className="m-0 leading-relaxed" data-authored>
              {item.summary}
            </p>
          ) : (
            <p className="m-0 text-muted-foreground">There is no summary to show.</p>
          )}
          {/* A tracker item has no plan file, and a file item may have no issue, so an absent link
              is only worth saying when there is neither. */}
          {panelLinks || (
            <p className="m-0 text-label text-muted-foreground">
              No issue or plan file link to show.
            </p>
          )}
        </div>
        <section aria-label="Sessions" className="grid grid-cols-[minmax(0,1fr)] gap-2.5">
          <h3 className="m-0 text-body font-bold">Sessions</h3>
          {!sessions.length && (
            <p className="m-0 text-body text-muted-foreground">{laneAbsences[sessionAbsence]}.</p>
          )}
          {sessions.length > 0 && (
            <ul
              role="list"
              className="m-0 list-none overflow-hidden rounded-card border border-solid border-[var(--rule)] p-0"
            >
              {sessions.map((session) => {
                const key = fragmentForRoute(session.key);
                const { word } = SESSION_STATES[session.state];
                const linkedBy = session.linkedBy?.trim();
                return (
                  <li
                    key={key}
                    className="border-0 border-t border-solid border-[var(--sunk)] first:border-t-0"
                  >
                    <RouteAnchor
                      route={fromPlan(session.key)}
                      before={() => onSession(key)}
                      extra={{ 'data-panel-session': key }}
                      label={`Open session ${session.name}, ${word}`}
                      className="flex items-center gap-3 px-3.5 py-3 text-foreground no-underline hover:bg-[var(--bg)] focus-visible:-outline-offset-2"
                    >
                      <StatusTile state={word} size="small" focusable={false} rowState={null} />
                      <span className="grid min-w-0 flex-1 gap-0.5">
                        <span className="truncate font-semibold" data-authored>
                          {session.name}
                        </span>
                        <span className="text-label text-muted-foreground">
                          {word}
                          {linkedBy && (
                            <>
                              {' · '}
                              <span data-authored>{linkedBy}</span>
                            </>
                          )}
                        </span>
                      </span>
                      <Icon
                        name="caret-right"
                        aria-hidden="true"
                        className="flex-none text-muted-foreground"
                      />
                    </RouteAnchor>
                  </li>
                );
              })}
            </ul>
          )}
          {sessions.length > 0 && item.sessionsReason === 'cannot-match' && (
            <p className="m-0 text-label text-muted-foreground">
              Other sessions may also work on this.
            </p>
          )}
          {item.sessionsReason === 'cannot-match' &&
            unreadSessionStores.map((store) => (
              <p key={store} className="m-0 text-label text-muted-foreground">
                {sessionStoreGap(store)}
              </p>
            ))}
        </section>
        <section aria-label="Done when" className="grid grid-cols-[minmax(0,1fr)] gap-3">
          <h3 className="m-0 flex flex-wrap items-baseline gap-x-2.5 text-body font-bold">
            Done when
            {checklist.length > 0 && (
              <span className="text-label font-normal text-muted-foreground">
                {checked} of {checklist.length} checked on the issue
              </span>
            )}
          </h3>
          {checklist.length === 0 ? (
            <p className="m-0 text-muted-foreground">There is no checklist to show.</p>
          ) : (
            <ul role="list" className="m-0 grid list-none gap-2.5 p-0">
              {checklist.map((entry, index) => (
                <li key={`${index}:${entry.text}`} className="flex items-start gap-3 text-body">
                  {/* A mark, not a control: the issue owns the checklist, so it never looks like a field. */}
                  <span
                    aria-hidden
                    className={cn(
                      'mt-[3px] box-border grid size-4 flex-none place-items-center rounded-[4px]',
                      entry.checked
                        ? 'bg-[var(--accent)] text-[var(--on-accent)]'
                        : 'border-[1.5px] border-solid border-[var(--line)]',
                    )}
                  >
                    {entry.checked && <Icon name="check" size={11} />}
                  </span>
                  <span data-authored>
                    <span className="sr-only">{entry.checked ? 'Checked: ' : 'Not checked: '}</span>
                    {entry.text}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </section>

        <Dependencies
          label="Waits on"
          ids={item.waitsOn}
          selfId={item.id}
          omitted={item.waitsOnOmitted}
          empty="No blockers were found."
          byId={byId}
          onOpen={onOpen}
        />
        <Dependencies
          label="Unblocks"
          ids={unblocks}
          omitted={0}
          empty={reverseNotice ?? 'No items on the map are shown waiting on this.'}
          notice={unblocks.length ? reverseNotice : null}
          byId={byId}
          onOpen={onOpen}
        />
      </div>
    </aside>
  );
}

function Dependencies({
  label,
  ids,
  omitted,
  empty,
  selfId,
  notice,
  byId,
  onOpen,
}: {
  readonly label: string;
  readonly ids: readonly string[] | undefined;
  readonly omitted: number;
  readonly empty: string;
  readonly selfId?: string;
  readonly notice?: string | null;
  readonly byId: ReadonlyMap<string, WorkMapItem>;
  readonly onOpen: (id: string) => void;
}) {
  return (
    <section aria-label={label} className="grid grid-cols-[minmax(0,1fr)] gap-2.5">
      <h3 className="m-0 text-body font-bold">{label}</h3>
      {ids?.length ? (
        <ul
          role="list"
          className="m-0 list-none overflow-hidden rounded-card border border-solid border-[var(--rule)] p-0"
        >
          {[...new Set(ids)].map((id) => {
            const other = byId.get(id);
            return (
              <li
                key={id}
                className="border-0 border-t border-solid border-[var(--sunk)] first:border-t-0"
              >
                {id === selfId ? (
                  <span className="block px-3.5 py-3">This item lists itself as a blocker.</span>
                ) : other ? (
                  <button
                    type="button"
                    onClick={() => onOpen(id)}
                    title={`${other.ref ? `${other.ref} ` : ''}${other.title}`}
                    className="flex min-h-12 w-full cursor-pointer items-center gap-3 border-0 bg-transparent px-3.5 py-2.5 text-left text-body text-foreground hover:bg-[var(--bg)] focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring"
                  >
                    <StateDot state={other.state} />
                    <span className="min-w-0 flex-1 truncate" data-authored>
                      {other.ref && (
                        <>
                          <span className="text-muted-foreground">{other.ref}</span>{' '}
                        </>
                      )}
                      {other.title}
                    </span>
                  </button>
                ) : (
                  <span className="block px-3.5 py-3" data-authored>
                    {id}
                  </span>
                )}
              </li>
            );
          })}
        </ul>
      ) : (
        (!ids || !omitted) && (
          <p className="m-0 text-muted-foreground">
            {ids ? empty : 'Compass could not read what this waits on.'}
          </p>
        )
      )}
      {notice && <p className="m-0 text-muted-foreground">{notice}</p>}
      {omitted > 0 && (
        <p className="m-0 text-muted-foreground">
          {ids?.length
            ? `and ${omitted} more not shown`
            : omitted === 1
              ? '1 blocker is not shown.'
              : `${omitted} blockers are not shown.`}
        </p>
      )}
    </section>
  );
}
