import { cn } from '@/lib/utils';
import { useEffect, useId, useLayoutEffect, useRef } from 'react';
import { fragmentForRoute } from '../router/grammar';
import { Button } from '../ui/button';
import { Icon } from '../ui/icons';
import { titleLink } from '../ui/link';
import { IssueLink, SessionChip, StateBadge } from './WorkMapItem';
import { RepoDate, TrackerLink } from './WorkMapSections';
import type { SessionStoreKey } from '../api/plan';
import {
  laneAbsences,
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
  return (
    <aside
      ref={panel}
      aria-labelledby={headingId}
      className="fixed top-0 right-0 bottom-0 z-20 grid w-[min(30rem,100%)] content-start overflow-y-auto border-0 border-l border-solid border-[var(--line)] bg-card shadow-[-12px_0_32px_rgb(31_41_51/0.16)]"
    >
      <div className="sticky top-0 grid gap-2 border-0 border-b border-solid border-[var(--line)] bg-card px-5 py-4">
        <div className="flex items-start gap-2">
          <span className="text-label font-semibold text-muted-foreground" data-authored>
            {goal.title}
            {step && ` › ${stepLabel(step)}`}
          </span>
          <Button
            variant="quiet"
            className="ms-auto shrink-0"
            onClick={onClose}
            aria-label="Close details"
          >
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
          {item.changed?.at && !Number.isNaN(Date.parse(item.changed.at)) ? (
            <RepoDate date={item.changed} />
          ) : (
            <span className="text-label text-muted-foreground">Change date is not known.</span>
          )}
        </div>
      </div>
      <div className="grid gap-6 p-5">
        {reason && (
          <section
            aria-label="Reason"
            className="grid gap-1 rounded-card bg-[var(--sunk)] px-3.5 py-3"
          >
            <p className="m-0 font-semibold" data-authored>
              {reason}
            </p>
            <IssueLink item={item}>Open {item.ref ?? 'the issue'}</IssueLink>
          </section>
        )}
        {item.summary?.trim() ? (
          <p className="m-0" data-authored>
            {item.summary}
          </p>
        ) : (
          <p className="m-0 text-muted-foreground">There is no summary to show.</p>
        )}
        <div className="flex flex-wrap gap-2">
          {item.link ? (
            !reason && <IssueLink item={item}>Open {item.ref ?? 'the issue'}</IssueLink>
          ) : (
            <span className="text-label text-muted-foreground">No issue link to show.</span>
          )}
          {item.planFile ? (
            <TrackerLink link={item.planFile}>Open the plan file</TrackerLink>
          ) : (
            <span className="text-label text-muted-foreground">No plan file link to show.</span>
          )}
        </div>
        <section aria-label="Sessions" className="grid gap-2">
          <h3 className="m-0 text-body font-bold">Sessions</h3>
          {(!sessions.length || item.sessionsReason === 'cannot-match') && (
            <p className="m-0 text-body text-muted-foreground">{laneAbsences[sessionAbsence]}.</p>
          )}
          {item.sessionsReason === 'cannot-match' &&
            unreadSessionStores.map((store) => (
              <p key={store} className="m-0 text-body text-muted-foreground">
                {sessionStoreGap(store)}
              </p>
            ))}
          {sessions.length > 0 && (
            <ul role="list" className="m-0 grid list-none gap-2 p-0">
              {sessions.map((session) => {
                const key = fragmentForRoute(session.key);
                return (
                  <li
                    key={key}
                    className="grid justify-items-start gap-1 rounded-card border border-solid border-[var(--line)] px-3.5 py-3"
                  >
                    <SessionChip session={session} before={() => onSession(key)} />
                    {session.linkedBy?.trim() && (
                      <span className="text-label text-muted-foreground">
                        Linked because <span data-authored>{session.linkedBy}</span>
                      </span>
                    )}
                  </li>
                );
              })}
            </ul>
          )}
        </section>
        <section aria-label="Done when" className="grid gap-2">
          <h3 className="m-0 text-body font-bold">
            Done when{' '}
            {checklist.length > 0 && (
              <span className="text-label font-normal text-muted-foreground">
                {checked} of {checklist.length} checked on the issue
              </span>
            )}
          </h3>
          {checklist.length === 0 ? (
            <p className="m-0 text-muted-foreground">There is no checklist to show.</p>
          ) : (
            <ul role="list" className="m-0 grid list-none gap-1.5 p-0">
              {checklist.map((entry, index) => (
                <li key={`${index}:${entry.text}`} className="flex items-start gap-2.5 text-body">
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
    <section aria-label={label} className="grid gap-2">
      <h3 className="m-0 text-body font-bold">{label}</h3>
      {ids?.length ? (
        <ul role="list" className="m-0 grid list-none gap-1.5 p-0">
          {[...new Set(ids)].map((id) => {
            const other = byId.get(id);
            return (
              <li key={id} className="flex flex-wrap items-center gap-2.5">
                {id === selfId ? (
                  <span>This item lists itself as a blocker.</span>
                ) : other ? (
                  <>
                    <StateBadge state={other.state} />
                    <button
                      type="button"
                      onClick={() => onOpen(id)}
                      className={cn(
                        titleLink,
                        'border-0 bg-transparent p-0 text-left font-semibold',
                      )}
                      data-authored
                    >
                      {other.ref ? `${other.ref} ` : ''}
                      {other.title}
                    </button>
                  </>
                ) : (
                  <span data-authored>{id}</span>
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
