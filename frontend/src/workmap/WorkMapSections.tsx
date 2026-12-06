import { type ReactNode, useId, useState } from 'react';
import { PLAN_WORDS, SESSION_ROW_WORDS } from '../language/glossary';
import { cn } from '../lib/utils';
import { fragmentForRoute, type SessionRoute } from '../router/grammar';
import { RouteAnchor } from '../sessions/RouteAnchor';
import { Button } from '../ui/button';
import { Badge } from '../ui/badge';
import { Card } from '../ui/card';
import { Icon, SESSION_TILE_ICONS } from '../ui/icons';
import { titleLink } from '../ui/link';
import {
  fromPlan,
  laneAbsences,
  openerId,
  SESSION_STORE_NAMES,
  sessionStoreGap,
  STATE_WORDS,
  type WorkMapItem,
} from './model';
import {
  SOURCE_REFUSALS,
  type PlanLink,
  type PlanModel,
  type PlanNote,
  type PlanRepoDate,
  type PlanSessionReference,
  type PlanSource,
} from '../plan/model';

const sessionStates = {
  working: { word: SESSION_ROW_WORDS.working, ink: 'text-[var(--status-working-ink)]' },
  waiting: { word: SESSION_ROW_WORDS.waitingOnYou, ink: 'text-[var(--status-waiting-ink)]' },
  quiet: { word: SESSION_ROW_WORDS.quiet, ink: 'text-[var(--status-quiet-ink)]' },
  ended: { word: SESSION_ROW_WORDS.ended, ink: 'text-[var(--status-ended-ink)]' },
  unknown: { word: SESSION_ROW_WORDS.stateNotKnown, ink: 'text-[var(--ink2)]' },
} as const;

/* A tracker page opens in a new tab; its accessible name says where it goes. */
export function TrackerLink({
  link,
  className,
  children,
}: {
  readonly link: PlanLink;
  readonly className?: string;
  readonly children: ReactNode;
}) {
  return (
    <a
      href={link.href}
      target="_blank"
      rel="noreferrer"
      aria-label={link.name}
      className={cn(titleLink, className)}
      data-authored
    >
      {children}
    </a>
  );
}

const datePrefixes = {
  changed: 'Changed ',
  proposed: '',
  due: 'Due ',
  target: `${PLAN_WORDS.target} `,
  updated: `${PLAN_WORDS.updated} `,
  completed: `${PLAN_WORDS.completed} `,
} satisfies Record<PlanRepoDate['kind'], string>;

export function RepoDate({ date }: { readonly date: PlanRepoDate }) {
  const parsed = date.at ? new Date(date.at) : null;
  const hasDate = parsed !== null && !Number.isNaN(parsed.getTime());
  if (date.kind !== 'proposed' && !hasDate) return null;

  return (
    <p className="m-0 flex flex-wrap gap-x-2 text-label text-muted-foreground">
      {date.kind === 'proposed' && <span>Proposed, not merged</span>}
      {hasDate && (
        <time dateTime={date.at ?? undefined}>
          {datePrefixes[date.kind]}
          {parsed.toLocaleDateString(undefined, {
            dateStyle: 'medium',
            ...(/^\d{4}-\d{2}-\d{2}$/.test(date.at ?? '') ? { timeZone: 'UTC' } : {}),
          })}
        </time>
      )}
    </p>
  );
}

function PlanSessionRef({
  route,
  name,
  state,
}: Pick<PlanSessionReference, 'name' | 'state'> & { readonly route: SessionRoute }) {
  const { word, ink } = sessionStates[state];
  return (
    <RouteAnchor
      route={route}
      label={`Open session ${name}, ${word}`}
      className={cn(
        titleLink,
        'inline-flex items-center justify-start gap-1.5 rounded-control text-label text-muted-foreground sm:justify-end',
      )}
    >
      <span role="img" aria-label={word} className={cn('grid shrink-0 place-items-center', ink)}>
        <Icon name={SESSION_TILE_ICONS[word]} size={16} />
      </span>
      <span className="max-w-[28ch] truncate" data-authored>
        {name}
      </span>
    </RouteAnchor>
  );
}

function SessionReferences({
  sessions,
}: {
  readonly sessions: readonly PlanSessionReference[] | null;
}) {
  if (!sessions?.length) return null;
  const shown = sessions.slice(0, 3);
  const remaining = sessions.length - shown.length;
  return (
    <div className="flex max-w-full flex-none flex-col items-start sm:items-end">
      {shown.map(({ key, name, state }) => (
        <PlanSessionRef
          key={fragmentForRoute(key)}
          route={fromPlan(key)}
          name={name}
          state={state}
        />
      ))}
      {remaining > 0 && (
        <p className="m-0 text-label text-muted-foreground">and {remaining} more</p>
      )}
    </div>
  );
}

const askKinds = {
  decision: {
    word: 'Decision',
    tone: 'bg-[var(--status-waiting-bg)] text-[var(--status-waiting-ink)]',
  },
  review: { word: 'Review', tone: 'bg-[var(--status-quiet-bg)] text-[var(--status-quiet-ink)]' },
  reply: { word: 'Reply', tone: 'bg-[var(--status-working-bg)] text-[var(--status-working-ink)]' },
} as const;

function AskKind({ kind }: { readonly kind: keyof typeof askKinds }) {
  const { word, tone } = askKinds[kind];
  return (
    <span
      className={cn(
        'inline-block min-w-20 rounded-pill px-2.5 text-center text-label font-bold',
        tone,
      )}
    >
      {word}
    </span>
  );
}

export function WaitingOnYou({
  asks,
  waitingSessions,
  trackerAsks,
  items,
  onShow,
}: Pick<PlanModel, 'asks' | 'waitingSessions' | 'trackerAsks'> & {
  readonly items: ReadonlyMap<string, WorkMapItem>;
  readonly onShow: (itemId: string, opener: string) => void;
}) {
  const waitingId = useId();
  const [open, setOpen] = useState(true);
  const count = asks.length + (trackerAsks?.length ?? 0) + waitingSessions.length;
  const local = asks.filter(({ kind }) => !kind);
  const tracker = (trackerAsks ?? []).filter(({ kind }) => !kind);
  const typed = (['decision', 'review', 'reply'] as const).flatMap((kind) => [
    ...(trackerAsks ?? []).filter((ask) => ask.kind === kind).map((ask) => ({ ask, kind })),
    ...asks.filter((ask) => ask.kind === kind).map((ask) => ({ ask, kind })),
  ]);
  const mapAction = (item: WorkMapItem | undefined, id: string) =>
    item ? (
      <Button id={id} variant="quiet" onClick={() => onShow(item.id, id)}>
        Show on the map
      </Button>
    ) : (
      <span className="text-label text-muted-foreground">This item is not on the Work map.</span>
    );

  const trackerTitle = ({
    title,
    issue,
    linkHost,
  }: NonNullable<PlanModel['trackerAsks']>[number]) =>
    issue ? (
      <TrackerLink link={issue} className="w-fit max-w-[var(--measure)] font-semibold">
        {title}
      </TrackerLink>
    ) : (
      <a
        href={`https://${linkHost}`}
        target="_blank"
        rel="noreferrer"
        className={cn(titleLink, 'w-fit max-w-[var(--measure)] font-semibold')}
        data-authored
      >
        {title}
      </a>
    );
  return (
    <Card as="section" aria-labelledby={waitingId} className="overflow-hidden p-0">
      <h2 className="m-0">
        <button
          type="button"
          aria-expanded={open}
          onClick={() => setOpen(!open)}
          className="flex w-full items-center gap-3 border-0 bg-transparent px-5 py-4 text-left"
        >
          <Icon name="waiting" className="text-[var(--amber)]" />
          <span id={waitingId} className="text-value font-bold">
            {SESSION_ROW_WORDS.waitingOnYou}
          </span>
          {(count > 0 || trackerAsks !== null) && (
            <span className="rounded-pill bg-[var(--status-waiting-bg)] px-2.5 text-label font-bold text-[var(--status-waiting-ink)]">
              {count}
            </span>
          )}
          {trackerAsks === null && (
            <span className="text-body font-normal text-muted-foreground">
              {PLAN_WORDS.trackerAsksNotMeasured}
            </span>
          )}
          <Icon name="caret-down" className={cn('ms-auto', open && 'rotate-180')} />
        </button>
      </h2>
      {open && (
        <div className="grid gap-4 px-5 pb-4">
          {trackerAsks?.length === 0 && (
            <p className="m-0 text-muted-foreground">{PLAN_WORDS.noTrackerAsks}</p>
          )}
          {count === 0 ? (
            trackerAsks === undefined && (
              <p className="m-0 text-muted-foreground">
                No open asks or sessions waiting for a reply are listed.
              </p>
            )
          ) : (
            <div className="grid gap-4">
              {typed.length > 0 && (
                <ul role="list" aria-label="Open asks" className="m-0 list-none p-0">
                  {typed.map(({ ask, kind }) => {
                    const isTracker = 'linkHost' in ask;
                    const id = isTracker
                      ? openerId('tracker-ask', ask.lane)
                      : openerId('ask', ask.id);
                    const itemId = ask.itemId ?? (isTracker ? ask.lane : ask.lane?.id);
                    const item = itemId === undefined ? undefined : items.get(itemId);
                    return (
                      <li
                        key={id}
                        className="flex flex-wrap items-center gap-x-4 gap-y-2 border-0 border-t border-solid border-[var(--line)] py-3.5"
                      >
                        <AskKind kind={kind} />
                        <div className="grid min-w-0 flex-[1_1_20rem] gap-0.5">
                          {isTracker ? (
                            trackerTitle(ask)
                          ) : (
                            <p
                              className="m-0 font-semibold"
                              data-authored={ask.text !== null || undefined}
                            >
                              {ask.text ?? PLAN_WORDS.askWithoutText}
                            </p>
                          )}
                          <p className="m-0 text-label text-muted-foreground" data-authored>
                            {item ? `${item.title}${item.ref ? ` · ${item.ref}` : ''} · ` : ''}
                            {ask.source}
                          </p>
                        </div>
                        {mapAction(item, id)}
                      </li>
                    );
                  })}
                </ul>
              )}
              {local.length > 0 && (
                <div className="grid gap-2">
                  <h3 className="m-0 flex items-center gap-2 text-value font-bold">
                    <Icon name="help" className="shrink-0 text-[var(--amber)]" />
                    Open asks
                  </h3>
                  <ul
                    role="list"
                    aria-label={typed.length ? 'Log asks' : 'Open asks'}
                    className="m-0 grid list-none gap-3 p-0"
                  >
                    {local.map(
                      ({
                        id,
                        text,
                        at,
                        timeLabel,
                        source,
                        lane,
                        sessions,
                        sessionsReason,
                        itemId,
                      }) => {
                        const resolvedId = itemId ?? lane?.id;
                        const item = resolvedId === undefined ? undefined : items.get(resolvedId);
                        const itemTitle =
                          item?.title ?? (itemId === undefined ? lane?.title : undefined);
                        const date = at && timeLabel ? new Date(at) : null;
                        const hasDate = date !== null && !Number.isNaN(date.getTime());
                        return (
                          <li key={id} className="flex flex-wrap items-start justify-between gap-2">
                            <div
                              className={cn(
                                'grid min-w-0 flex-1 gap-1',
                                !!sessions?.length && 'sm:mt-2.5',
                              )}
                            >
                              {text === null ? (
                                <p className="m-0 max-w-[var(--measure)] font-semibold">
                                  {PLAN_WORDS.askWithoutText}
                                </p>
                              ) : (
                                <p
                                  className="m-0 max-w-[var(--measure)] font-semibold"
                                  data-authored
                                >
                                  {text}
                                </p>
                              )}
                              <p className="m-0 text-label leading-relaxed text-muted-foreground">
                                {hasDate ? (
                                  <>
                                    Asked{' '}
                                    <time dateTime={at ?? undefined}>
                                      {date.toLocaleString(undefined, {
                                        dateStyle: 'medium',
                                        timeStyle: 'short',
                                      })}
                                    </time>
                                    {` · ${timeLabel} · `}
                                  </>
                                ) : (
                                  ''
                                )}
                                <span data-authored>{source}</span>
                              </p>
                              {itemTitle && (
                                <p className="m-0 text-label leading-relaxed text-muted-foreground">
                                  Item · <span data-authored>{itemTitle}</span>
                                </p>
                              )}
                              {sessionsReason === 'cannot-match' && (
                                <p className="m-0 text-label text-muted-foreground">
                                  {laneAbsences[sessionsReason]}
                                </p>
                              )}
                            </div>
                            <SessionReferences sessions={sessions} />
                            {mapAction(item, openerId('ask', id))}
                          </li>
                        );
                      },
                    )}
                  </ul>
                </div>
              )}
              {tracker.length > 0 && (
                <div className="grid gap-2">
                  <h3 className="m-0 flex items-center gap-2 text-value font-bold">
                    <Icon name="help" className="shrink-0 text-[var(--amber)]" />
                    {PLAN_WORDS.trackerAsks}
                  </h3>
                  <ul
                    role="list"
                    aria-label={PLAN_WORDS.trackerAsks}
                    className="m-0 grid list-none gap-3 p-0"
                  >
                    {tracker.map((ask) => {
                      const item = items.get(ask.itemId ?? ask.lane);
                      return (
                        <li key={ask.lane} className="grid min-w-0 gap-1">
                          {trackerTitle(ask)}
                          <p className="m-0 text-label leading-relaxed text-muted-foreground">
                            {ask.source} · {ask.linkHost}
                          </p>
                          {item && item.title !== ask.title && (
                            <p className="m-0 text-label text-muted-foreground">
                              Item · <span data-authored>{item.title}</span>
                            </p>
                          )}
                          <div>{mapAction(item, openerId('tracker-ask', ask.lane))}</div>
                        </li>
                      );
                    })}
                  </ul>
                </div>
              )}
              {waitingSessions.length > 0 && (
                <div className="grid gap-2">
                  <h3 className="m-0 flex items-center gap-2 text-value font-bold">
                    <Icon name="waiting" className="shrink-0 text-[var(--amber)]" />
                    Sessions waiting for a reply
                  </h3>
                  <ul
                    role="list"
                    aria-label="Sessions waiting for a reply"
                    className="m-0 grid list-none gap-3 p-0"
                  >
                    {waitingSessions.map(
                      ({ key, title, harnessLabel, request, requestAuthored }, index) => {
                        const descriptorId = `${waitingId}-${index}-descriptor`;
                        const requestId = `${waitingId}-${index}-request`;
                        return (
                          <li key={fragmentForRoute(key)}>
                            <AskKind kind="reply" />
                            <RouteAnchor
                              route={fromPlan(key)}
                              label={title}
                              extra={{ 'aria-describedby': `${descriptorId} ${requestId}` }}
                              className="group grid gap-1 rounded-control text-foreground no-underline"
                            >
                              <span
                                className="max-w-[var(--measure)] font-semibold underline-offset-[3px] group-hover:underline group-focus-visible:underline"
                                data-authored
                              >
                                {title}
                              </span>
                              <span id={descriptorId} className="text-label text-muted-foreground">
                                {harnessLabel}
                                {key.project.trim() && (
                                  <>
                                    {' · '}
                                    <span data-authored>{key.project}</span>
                                  </>
                                )}
                              </span>
                              <span
                                id={requestId}
                                className="max-w-[var(--measure)] text-muted-foreground"
                                data-authored={requestAuthored || undefined}
                              >
                                {request}
                              </span>
                            </RouteAnchor>
                          </li>
                        );
                      },
                    )}
                  </ul>
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </Card>
  );
}

function PlanSection({
  title,
  sourceLabels = [],
  children,
}: {
  readonly title: string;
  readonly sourceLabels?: readonly string[];
  readonly children: ReactNode;
}) {
  const headingId = useId();
  return (
    <section aria-labelledby={headingId} className="grid min-w-0 gap-3">
      <div>
        <h2 id={headingId} className="m-0 text-head font-bold">
          {title}
        </h2>
        {sourceLabels.length > 0 && (
          <p className="m-0 text-label text-muted-foreground">
            From <span data-authored>{[...new Set(sourceLabels)].join(', ')}</span>
          </p>
        )}
      </div>
      {children}
    </section>
  );
}

function NotesList({
  notes,
  label,
}: {
  readonly notes: readonly PlanNote[];
  readonly label?: string;
}) {
  return (
    <ul role="list" aria-label={label} className="m-0 grid list-none gap-4 p-0">
      {notes.map(({ title, summary, date, linkHosts }, index) => (
        <li key={`${title}:${index}`} className="grid gap-1">
          <p className="m-0 max-w-[var(--measure)] font-semibold" data-authored>
            {title}
          </p>
          {summary && (
            <p className="m-0 max-w-[var(--measure)] text-muted-foreground" data-authored>
              {summary}
            </p>
          )}
          {date && <RepoDate date={date} />}
          {linkHosts && linkHosts.length > 0 && (
            <p className="m-0 text-label text-muted-foreground" data-authored>
              {linkHosts.join(', ')}
            </p>
          )}
        </li>
      ))}
    </ul>
  );
}

export function PlanFileSections({ design, tracker, diagrams }: PlanModel['fileSections']) {
  const decisionGroups = design && [
    { label: PLAN_WORDS.productDecisions, notes: design.rows.filter((note) => note.decided) },
    { label: PLAN_WORDS.notDecidedYet, notes: design.rows.filter((note) => !note.decided) },
  ];
  return (
    <>
      {design && (
        <PlanSection title="Design" sourceLabels={design.rows.map((note) => note.source)}>
          {design.rows.length === 0 ? (
            <p className="m-0 text-muted-foreground">
              {design.incomplete ? PLAN_WORDS.notMeasured : 'No product decisions are listed.'}
            </p>
          ) : (
            <Card className="grid gap-4 max-sm:p-4">
              {decisionGroups
                ?.filter(({ notes }) => notes.length)
                .map(({ label, notes }) => (
                  <div
                    key={label}
                    className="grid gap-3 border-0 border-solid border-[var(--rule)] not-first:border-t not-first:pt-4"
                  >
                    <h3 className="m-0 text-value font-bold">{label}</h3>
                    <NotesList notes={notes} label={label} />
                  </div>
                ))}
            </Card>
          )}
        </PlanSection>
      )}
      {tracker && (
        <PlanSection title="Tracker" sourceLabels={tracker.rows.map((item) => item.source)}>
          {tracker.rows.length === 0 ? (
            <p className="m-0 text-muted-foreground">
              {tracker.incomplete ? PLAN_WORDS.notMeasured : 'No tracker items are listed.'}
            </p>
          ) : (
            <Card className="max-sm:p-4">
              <ul role="list" className="m-0 grid list-none gap-4 p-0">
                {tracker.rows.map(({ title, state, date }, index) => (
                  <li
                    key={`${title}:${index}`}
                    className="flex flex-wrap items-start justify-between gap-x-4 gap-y-1.5"
                  >
                    <div className="grid min-w-0 gap-1">
                      <p className="m-0 max-w-[var(--measure)] font-semibold" data-authored>
                        {title}
                      </p>
                      {date && <RepoDate date={date} />}
                    </div>
                    {state === 'unrecognised' ? (
                      <span className="text-label text-muted-foreground">
                        {PLAN_WORDS.statusNotRecognised}
                      </span>
                    ) : (
                      <Badge>{state === 'waiting' ? PLAN_WORDS.waiting : STATE_WORDS[state]}</Badge>
                    )}
                  </li>
                ))}
              </ul>
            </Card>
          )}
        </PlanSection>
      )}
      {diagrams && (
        <PlanSection title="Diagrams" sourceLabels={diagrams.rows.map((note) => note.source)}>
          {diagrams.rows.length === 0 ? (
            <p className="m-0 text-muted-foreground">
              {diagrams.incomplete ? PLAN_WORDS.notMeasured : 'No diagrams are listed.'}
            </p>
          ) : (
            <Card className="max-sm:p-4">
              <NotesList notes={diagrams.rows} />
            </Card>
          )}
        </PlanSection>
      )}
    </>
  );
}

export function MapAbsences({
  gaps,
  unreadSessionStores,
}: Pick<PlanModel, 'unreadSessionStores'> & {
  readonly gaps: readonly { readonly id: string; readonly message: string }[];
}) {
  const heading = useId();
  if (!gaps.length && !unreadSessionStores.length) return null;

  return (
    <Card
      as="section"
      aria-labelledby={heading}
      className="grid gap-2 border-l-4 border-l-[var(--amber)] px-5 py-4"
    >
      <h2 id={heading} className="m-0 flex items-center gap-2 text-value font-bold">
        <Icon name="help" aria-hidden="true" className="shrink-0 text-[var(--amber)]" />
        Not everything is on this map
      </h2>
      <ul role="list" className="m-0 grid list-disc gap-1 ps-5 text-muted-foreground">
        {gaps.map(({ id, message }) => (
          <li key={id}>{message}</li>
        ))}
        {unreadSessionStores.map((store) => (
          <li key={store}>{sessionStoreGap(store)}</li>
        ))}
      </ul>
    </Card>
  );
}

function SourceStatus({ source }: { readonly source: PlanSource }) {
  if (source.status === 'ok') return source.read === undefined ? 'Read' : `${source.read} read`;
  if (source.status === 'refused') {
    return (
      <>
        Refused · <span>{SOURCE_REFUSALS[source.reason]}</span>
      </>
    );
  }
  if (source.itemCap !== undefined) return `Read · stopped at ${source.itemCap} items`;
  if (source.state === 'ok') return 'Read';
  if (source.state === 'empty') return PLAN_WORDS.noItemsFound;
  if (source.state === 'refreshing') return 'Reading…';
  return (
    <>
      Couldn't read · <span>{source.detail}</span>
    </>
  );
}

export function PlanSources({
  sources,
  limits,
  unreadSessionStores,
}: Pick<PlanModel, 'sources' | 'limits' | 'unreadSessionStores'>) {
  return (
    <footer className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,18rem),1fr))] gap-6 border-0 border-t border-solid border-[var(--rule)] pt-6">
      <section aria-label="Sources" className="grid content-start gap-2">
        <h2 className="m-0 text-value font-bold">Sources</h2>
        {sources.length === 0 && unreadSessionStores.length === 0 ? (
          <p className="m-0 text-muted-foreground">No sources are listed.</p>
        ) : (
          <ul role="list" className="m-0 grid list-none gap-2 p-0">
            {sources.map((source) => (
              <li key={source.id} className="flex flex-wrap items-baseline gap-x-3">
                {source.status === 'tracker' && source.link ? (
                  <TrackerLink link={source.link} className="font-semibold">
                    {source.name}
                  </TrackerLink>
                ) : (
                  <span className="font-semibold" data-authored>
                    {source.name}
                  </span>
                )}
                <span className="min-w-0 text-label text-muted-foreground">
                  <SourceStatus source={source} />
                </span>
              </li>
            ))}
            {unreadSessionStores.map((store) => (
              <li key={store} className="flex flex-wrap items-baseline gap-x-3">
                <span className="font-semibold">{SESSION_STORE_NAMES[store]} session files</span>
                <span className="text-label text-muted-foreground">Couldn't read</span>
              </li>
            ))}
          </ul>
        )}
      </section>
      <section aria-label="What Compass can't see" className="grid content-start gap-2">
        <h2 className="m-0 text-value font-bold">What Compass can't see</h2>
        <p className="m-0 max-w-[var(--measure)] text-muted-foreground">{limits}</p>
      </section>
    </footer>
  );
}
