import { useId, type ReactNode } from 'react';
import {
  jobActive,
  type Shown,
  type StoredSummary,
  type SummaryBullet,
  type SummaryGrant,
  type SummaryPhase,
  type SummaryJob,
} from '../api/summary';
import { Disclosure, disclosureKey, useControls } from '../controls';
import { useDrift } from '../drift/context';
import { ModelNotice, NoticeBody } from '../drift/ModelNotice';
import { pendingPause } from '../drift/sentences';
import { Why } from '../drift/Why';
import { ActionButton } from '../intent/ActionButton';
import { SampleMark } from '../sample/SampleMark';
import { clock } from '../observed';
import { useShell } from '../shell/context';
import { GLOSSARY } from '../language/glossary';
import { formatSize, formatTimestamp } from '../shell/format';
import {
  FRESHNESS_UNKNOWN,
  LEDE_LAST,
  PLACE_LINES,
  REPLY_CUT,
  SUMMARY_HOLDS,
  SUMMARY_INCOMPLETE,
  SUMMARY_LABEL,
  SUMMARY_NOT_CLAUDE,
  SUMMARY_OFF,
  SUMMARY_RELEVANCE,
  SUMMARY_REWRITTEN,
  SUMMARY_STARTING,
  SUMMARY_WORKING_KEEP,
  deleteArmed,
  summaryDeleted,
  withheldTitle,
  unlinkedSentence,
  blockName,
  bulletWords,
  gapSentence,
  hiddenKey,
  hiddenSentence,
  ledeWords,
  outOfDateLine,
  partsKept,
  phaseId,
  progressLine,
  readSize,
  reasonSentence,
  summaryNotes,
  withheldSentence,
} from './summary';
import {
  cancelSummary,
  disarmDeleteSummary,
  pressDeleteSummary,
  setSummaries,
  startSummary,
} from './summaryActions';
import { useSummaryMarks, type DepartureMark } from './summaryMarks';
import type { SummaryState } from './summaryState';
import { showEvidence } from './fullActivityKey';

/* The summary half of the What the session has done card: its notice, its controls and the summary itself,
   drawn in the regions the card leaves for them. Every string a model wrote is drawn as text. */

function Line({
  children,
  ...rest
}: {
  readonly children: ReactNode;
  readonly [k: string]: unknown;
}) {
  return (
    <p className="next-cockpit-define" {...rest}>
      {children}
    </p>
  );
}

function Turn({
  state,
  on,
  quiet = false,
}: {
  readonly state: SummaryState;
  readonly on: boolean;
  /** A control that must not read as one of the card's actions beside it: the off switch beside Cancel. */
  readonly quiet?: boolean;
}) {
  const shell = useShell();
  const control = `summary-grant:${state.key}`;
  const paused = state.grant?.reason === 'model-calls-paused';
  const reasonId = useId();
  return (
    <>
      <ActionButton
        weight={quiet ? 'quiet' : 'secondary'}
        {...(quiet
          ? {
              className:
                'border-transparent bg-transparent text-primary hover:border-transparent hover:underline',
            }
          : {})}
        inert={paused}
        {...(paused ? { describedBy: reasonId } : {})}
        label={on ? 'Turn summaries on' : 'Turn off summaries'}
        busyLabel={on ? 'Turning on…' : 'Turning off…'}
        pendingKey={control}
        focusKey={control}
        action={on ? 'summary-on' : 'summary-off'}
        onPress={() => {
          if (!paused && state.identity) void setSummaries(shell, state.identity, on);
        }}
      />
      {paused ? <Line id={reasonId}>Model calls are paused</Line> : null}
    </>
  );
}

function Press({
  state,
  action,
  label,
  primary = false,
  focus = '',
}: {
  readonly state: SummaryState;
  readonly action: 'start' | 'update' | 'rerun';
  readonly label: string;
  readonly primary?: boolean;
  /** Tells two presses on one card apart for focus; they share the one start in flight. */
  readonly focus?: string;
}) {
  const shell = useShell();
  const control = `summary:${state.key}`;
  return (
    <ActionButton
      weight={primary ? 'primary' : 'secondary'}
      label={label}
      busyLabel="Starting…"
      pendingKey={control}
      focusKey={focus ? `${control}:${focus}` : control}
      action={`summary-${action}`}
      onPress={() => {
        if (state.identity) void startSummary(shell, state.identity, action, 'press');
      }}
    />
  );
}

/* Off is the grant's own `off`, not its reason: at the cap while off the server publishes `daily-cap`, because
   the cap outranks off in the reason. */
const summariesOff = (grant: SummaryGrant): boolean =>
  grant.off || grant.reason === 'summaries-off';

/* What is sent, one press away beside Summarize, with the off switch inside it, or the on switch while off. */
const receiverOf = (grant: SummaryGrant): string =>
  grant.provider === 'claude' ? 'Claude Code' : grant.provider;

function Sent({ state }: { readonly state: SummaryState }) {
  const { model } = useDrift();
  if (!state.grant?.disclosure) return null;
  const receiver = receiverOf(state.grant);
  const bytes = state.plan?.windowBytes ?? state.reasons.largest?.windowBytes ?? 0;
  const size = bytes > 0 ? formatSize(bytes) : null;
  return (
    <Why name="summary-sent" searchable={false} summary={`What is sent to ${receiver}`}>
      <p className="next-cockpit-reading-why">{state.grant.disclosure}</p>
      {size ? (
        <>
          <Line>{`Up to ${size} per part.`}</Line>
          <Disclosure
            variant="menu"
            disclosureKey={disclosureKey({
              project: model.project,
              scope: model.key,
              name: 'summary-sent-limit',
            })}
            summary="Exact byte limits"
          >
            <Line>{`${bytes.toLocaleString()} bytes per part.`}</Line>
          </Disclosure>
        </>
      ) : null}
      {!state.stored || summariesOff(state.grant) ? (
        <Turn state={state} on={summariesOff(state.grant)} />
      ) : null}
    </Why>
  );
}

/* Pause model calls clears every notice on the server, the summary's included, so a notice this tab still
   holds is stale while paused and is not drawn beside an inert Turn off summaries. */
function noticeOf(state: SummaryState): Readonly<Record<string, unknown>> | null {
  const notice = state.held.notice ?? (jobActive(state.job) ? state.job?.notice : null) ?? null;
  return notice &&
    state.grant &&
    !summariesOff(state.grant) &&
    state.grant.reason !== 'model-calls-paused'
    ? notice
    : null;
}

/* The off switch one press from the card wherever the notice, which carries its own, is not drawn. It stands
   apart from Cancel and quieter: it turns summaries off for every session, where Cancel stops this one run, and
   the two once sat side by side as equal buttons. */
function OffSwitch({ state }: { readonly state: SummaryState }) {
  if (!state.grant || summariesOff(state.grant) || noticeOf(state)) return null;
  return (
    <div className="mt-1 flex flex-wrap items-center gap-2" data-next-summary-off>
      <Turn state={state} on={false} quiet />
    </div>
  );
}

export function ReadySummaryOff({ state }: { readonly state: SummaryState }) {
  if (
    !state.stored ||
    !state.grant ||
    jobActive(state.job) ||
    state.grant.reason ||
    summariesOff(state.grant)
  )
    return null;
  return <Turn state={state} on={false} quiet />;
}

/* The notice the first summary on this machine shows, and again when where it goes or what it sends changes:
   the same notice card a reading's notice uses, with Turn off summaries beside it. It is the whole card while a
   request runs, and once the summary stands it folds to one line that names what it holds: it once stayed open
   above the finished summary and pushed the opening down about 300px. */
function Notice({
  state,
  collapsed = false,
}: {
  readonly state: SummaryState;
  readonly collapsed?: boolean;
}) {
  const notice = noticeOf(state);
  if (!notice || !state.grant) return null;
  const parts = state.grant.disclosure ? [state.grant.disclosure] : [];
  if (collapsed)
    return (
      <div data-next-summary-notice data-next-summary-notice-folded>
        <Why name="summary-notice" summary="What this request sent to Claude Code">
          <NoticeBody notice={notice} provider="Claude Code" parts={parts} />
        </Why>
      </div>
    );
  return (
    <div data-next-summary-notice>
      <ModelNotice
        notice={notice}
        name="Summary request notice"
        provider="Claude Code"
        parts={parts}
      >
        <Turn state={state} on={false} quiet />
      </ModelNotice>
    </div>
  );
}

/* What the reader can do about the summary now, above whatever the slot draws. */
export function SummaryControls({
  state,
  outline,
}: {
  readonly state: SummaryState;
  readonly outline: { readonly entries: number | null; readonly more: boolean };
}) {
  const shell = useShell();
  const { model } = useDrift();
  const { grant, stored, job, held } = state;
  const failed = held.failed ? <Line data-next-summary-failed>{held.failed}</Line> : null;
  if (!grant) return null;
  if (state.harness !== 'claude')
    return (
      <Line data-next-summary-state="unsupported">
        {SUMMARY_NOT_CLAUDE(state.harnessLabel, outline.entries !== null)}
      </Line>
    );
  const warning = grant.reason === 'model-calls-paused' ? pendingPause(grant.pausePending) : '';
  if (jobActive(job) && job) {
    const control = `summary-cancel:${state.key}`;
    return (
      <div className="flex flex-col gap-2" data-next-summary-state="working">
        <Notice state={state} />
        <p className="m-0 text-body text-foreground" data-next-summary-progress>
          {progressLine(job)}
        </p>
        {warning ? <Line data-next-summary-reason={grant.reason}>{warning}</Line> : null}
        <Line>{SUMMARY_WORKING_KEEP}</Line>
        {job.state === 'running' ? (
          <div className="flex flex-wrap items-center gap-2">
            <ActionButton
              weight="secondary"
              label="Cancel"
              busyLabel="Cancelling…"
              pendingKey={control}
              focusKey={control}
              action="summary-cancel"
              onPress={() => {
                if (state.identity) void cancelSummary(shell, state.identity);
              }}
            />
          </div>
        ) : null}
        <OffSwitch state={state} />
        {failed}
      </div>
    );
  }
  if (summariesOff(grant)) {
    const also = grant.reason && grant.reason !== 'summaries-off' ? grant.reason : '';
    return (
      <div className="flex flex-col gap-2" data-next-summary-state="off">
        <Line>{warning ? 'Summaries are turned off for every session.' : SUMMARY_OFF}</Line>
        {also ? (
          <Line data-next-summary-reason={also}>
            {warning || reasonSentence(also, state.reasons)}
          </Line>
        ) : null}
        <div className="flex flex-wrap items-center gap-2">
          <Turn state={state} on />
        </div>
        {failed}
      </div>
    );
  }
  /* Above a saved summary the notice folds to a one-line control, because the full text once pushed the opening
     down about 300px. The foot of the card holds the Sent disclosure, with Turn off summaries inside. */
  const notice = <Notice state={state} />;
  if (grant.reason) {
    return (
      <div className="flex flex-col gap-2" data-next-summary-state="blocked">
        {notice}
        <Line data-next-summary-reason={grant.reason}>
          {warning || reasonSentence(grant.reason, state.reasons)}
        </Line>
        <OffSwitch state={state} />
        {failed}
      </div>
    );
  }
  /* Why the last attempt ended, from this tab's own press or from the job the server last ran. */
  const refusal = held.refusal;
  const stop =
    job && !jobActive(job) && job.state !== 'complete' && job.reason
      ? `${reasonSentence(job.reason, state.reasons)} ${partsKept(job)}`.trim()
      : '';
  const why = refusal ? reasonSentence(refusal.reason, state.reasons) : stop;
  if (stored) {
    const outdated = outOfDateLine(stored, state.reasons);
    const unfinished = incomplete(stored, job);
    const retryRefusal =
      job?.state === 'refused' &&
      (job.reason === 'stopped-by-pause' ||
        job.reason === 'model-calls-paused' ||
        job.reason === 'permission-unconfirmed');
    const again = outdated?.action !== 'rerun' && (retryRefusal || unfinished);
    return (
      <div className="flex flex-col gap-2 empty:hidden" data-next-summary-state="ready">
        <Notice state={state} collapsed />
        {outdated ? (
          <div className="flex flex-wrap items-center gap-x-3 gap-y-2" data-next-summary-outdated>
            <p className="m-0 text-body text-foreground">{outdated.sentence}</p>
            <Press
              state={state}
              action={outdated.action}
              label={outdated.action === 'update' ? 'Update summary' : 'Summarize again'}
            />
          </div>
        ) : null}
        {again ? (
          <div className="flex flex-wrap items-center gap-x-3 gap-y-2" data-next-summary-incomplete>
            {!unfinished ? null : (
              <p className="m-0 text-body text-foreground">{SUMMARY_INCOMPLETE}</p>
            )}
            <Press state={state} action="rerun" label="Summarize again" focus="incomplete" />
          </div>
        ) : null}
        {stored.outOfDate?.kind === 'unavailable' ? (
          <Line data-next-summary-fresh="unknown">{FRESHNESS_UNKNOWN}</Line>
        ) : null}
        {why ? (
          <Line data-next-summary-reason={refusal?.reason ?? job?.reason ?? ''}>{why}</Line>
        ) : null}
        {failed}
      </div>
    );
  }
  const opening = state.due;
  /* The header's count and this one are read from the numbered list the rows render from, so one session never
     says 13, 20 and 22 in three places; the outline's own total stands in only until that list is read. */
  const size = readSize(
    model.entryCount ?? outline.entries,
    outline.more || (model.entryCount !== null && model.entriesPartial),
    state.plan,
  );
  if (held.opening)
    return (
      <div className="flex flex-col gap-2" data-next-summary-state="starting">
        {notice}
        <Line>{SUMMARY_STARTING}</Line>
      </div>
    );
  return (
    <div className="flex flex-col gap-2" data-next-summary-state="none">
      {notice}
      {held.deletedAt > 0 ? (
        <Line data-next-summary-deleted>{summaryDeleted(clock(held.deletedAt / 1000))}</Line>
      ) : null}
      {why ? (
        <Line data-next-summary-reason={refusal?.reason ?? job?.reason ?? ''}>{why}</Line>
      ) : null}
      {state.focused?.state === 'unavailable' ? (
        /* An unmatched session says so: blaming the store sent a reader to a store that read fine. */
        <Line data-next-summary-reason={unavailableReason(state.focused.reason)}>
          {reasonSentence(unavailableReason(state.focused.reason), state.reasons)}
        </Line>
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
            {opening ? null : <Press state={state} action="start" label="Summarize" primary />}
            {size ? <Line data-next-summary-size>{size}</Line> : null}
            <Sent state={state} />
          </div>
        </>
      )}
      {failed}
    </div>
  );
}

/* A summary that stopped partway compares as unchanged against its own snapshot, so freshness offers nothing;
   Summarize again is what covers the rest. A gap no rerun would fill, a session longer than one summary reads
   or a summary at its largest saved size, does not offer it. */
const RERUN_FILLS_NOTHING = new Set(['before_window', 'bytes']);
const STOPPED_JOBS = new Set(['partial', 'cancelled', 'interrupted']);
function incomplete(stored: StoredSummary, job: SummaryJob | null): boolean {
  return (
    stored.ledeReason === 'stopped' ||
    stored.blocks.some((block) => block.gap !== null && !RERUN_FILLS_NOTHING.has(block.gap)) ||
    (job !== null && !jobActive(job) && STOPPED_JOBS.has(job.state))
  );
}

function ShownText({
  value,
  cited,
  subject,
}: {
  readonly value: Shown;
  readonly cited?: string;
  /** What was withheld, where it is not a line. */
  readonly subject?: string;
}) {
  if ('withheld' in value)
    return (
      <span className="text-muted-foreground" data-next-summary-withheld={value.withheld}>
        {withheldSentence(value.withheld, subject)}
      </span>
    );
  return (
    <span
      data-authored
      className="[overflow-wrap:anywhere]"
      {...(cited ? { 'data-next-summary-text': '' } : {})}
    >
      {subject === 'opening summary' ? ledeWords(value.text) : value.text}
    </span>
  );
}

/* The words a chip's name gives for the bullet it supports. */
const spoken = (bullet: SummaryBullet): string =>
  'text' in bullet.text ? bulletWords(bullet.kind, bullet.text.text) : 'a hidden line';

const counted = (n: number, one: string, many: string) => `${String(n)} ${n === 1 ? one : many}`;

/* Whether a chip can follow a citation. A message id is the record's own, so a chip on the agent's or the
   person's words reads older record pages for it. Record pages hold no checks or files, so a line that may cite
   one gets a chip only once the page holds an entry under that id, and its press reads nothing; an earlier run or
   write has no entry of its own (docs/design-session-summary.md#source-and-outline-contract). Those are counted
   once at the foot of the card, not said after every line. */
type Reads = boolean | ReadonlySet<string>;
const followable = (
  id: string,
  reads: Reads,
  known: ReadonlySet<string> | { has(id: string): boolean },
) => reads === true || known.has(id) || (reads instanceof Set && reads.has(id));

function Cites({
  cites,
  cut = 0,
  purpose,
  quote,
  reads,
  chip,
}: {
  readonly cites: readonly string[];
  readonly cut?: number;
  readonly purpose: string;
  readonly quote?: string | undefined;
  /** True when every id is a message id; a set names the ids known to be messages. */
  readonly reads: Reads;
  readonly chip: (id: string, purpose: string, quote?: string) => ReactNode;
}) {
  const { model } = useDrift();
  const linked = cites.filter((id) => followable(id, reads, model.byId));
  if (!cites.length && !cut) return null;
  return (
    <span className="[overflow-wrap:anywhere]" data-next-summary-cites>
      {linked.map((id) => (
        <span key={id} className="ml-1.5">
          {chip(id, purpose, quote)}
        </span>
      ))}
      {cut ? (
        <span className="text-label text-muted-foreground" data-next-summary-cites-cut={cut}>
          {`${counted(cut, 'more citation was', 'more citations were')} cut`}
        </span>
      ) : null}
    </span>
  );
}

function Bullet({
  bullet,
  chip,
}: {
  readonly bullet: SummaryBullet;
  readonly chip: (id: string, purpose: string, quote?: string) => ReactNode;
}) {
  const value: Shown =
    'text' in bullet.text
      ? { text: bulletWords(bullet.kind, bullet.text.text), cut: bullet.text.cut }
      : bullet.text;
  return (
    <li
      className={'text-body text-foreground [overflow-wrap:anywhere]'}
      data-next-summary-bullet={bullet.kind}
    >
      <ShownText value={value} cited="yes" />
      <Cites
        cites={bullet.cites}
        cut={bullet.citesCut}
        purpose="cited for"
        quote={spoken(bullet)}
        reads={bullet.kind === 'said' || bullet.kind === 'asked'}
        chip={chip}
      />
    </li>
  );
}

/* A phase's bullets in order, each withheld run of them gathered into one. */
function runs(
  bullets: readonly SummaryBullet[],
): { readonly at: number; readonly hidden: boolean; readonly bullets: SummaryBullet[] }[] {
  const out: { at: number; hidden: boolean; bullets: SummaryBullet[] }[] = [];
  bullets.forEach((bullet, at) => {
    const hidden = !('text' in bullet.text);
    const last = out.at(-1);
    if (hidden && last?.hidden) last.bullets.push(bullet);
    else out.push({ at, hidden, bullets: [bullet] });
  });
  return out;
}

const reasonOf = (bullet: SummaryBullet): string =>
  'withheld' in bullet.text ? bullet.text.withheld : '';

/* A run of withheld lines, said once and muted: how many, why, and the entries they cite, with each line's own
   reason and citations one press away. No result label leads it: a withheld failed line once read "Failed as the
   tool reported: Left out: ...", a result put on words nobody can see. */
function Hidden({
  bullets,
  name,
  chip,
}: {
  readonly bullets: readonly SummaryBullet[];
  readonly name: string;
  readonly chip: (id: string, purpose: string, quote?: string) => ReactNode;
}) {
  const reasons = bullets.map(reasonOf);
  return (
    <li
      className="text-body text-muted-foreground [overflow-wrap:anywhere]"
      data-next-summary-hidden={bullets.length}
    >
      <span data-next-summary-hidden-line>{hiddenSentence(reasons, '')}</span>
      <Why name={name} summary={bullets.length === 1 ? 'Why it was hidden' : 'Why each was hidden'}>
        <ol className="m-0 flex flex-col gap-1 pl-5">
          {bullets.map((bullet, n) => (
            <li
              key={String(n)}
              className="text-label text-muted-foreground"
              data-next-summary-withheld={reasonOf(bullet)}
            >
              {withheldSentence(reasonOf(bullet))}
              <Cites
                cites={bullet.cites}
                cut={bullet.citesCut}
                purpose="cited for a hidden line"
                reads={bullet.kind === 'said' || bullet.kind === 'asked'}
                chip={chip}
              />
            </li>
          ))}
        </ol>
      </Why>
    </li>
  );
}

const unavailableReason = (reason: string) =>
  reason === 'session_not_matched' ? reason : 'store-unavailable';

/* A flag stays outside the phase trigger so opening the evidence and opening the phase
   are separate actions, each reachable with the keyboard. */
function Mark({
  marks,
  before,
  tour,
}: {
  readonly marks: readonly DepartureMark[];
  readonly before: number | null;
  readonly tour: boolean;
}) {
  const { model } = useDrift();
  const controls = useControls();
  if (!marks.length) return null;
  const wording = before === null ? 'Off course here' : 'Off course here before newer work';
  const since = before === null ? '' : `, from the ${clock(before)} progress check`;
  return (
    <span className="contents" data-next-summary-holds={before === null ? '' : 'before-newer-work'}>
      <span className="sr-only">{SUMMARY_HOLDS}</span>
      {tour ? <SampleMark id="phase" /> : null}
      {marks.map((mark) => (
        <JumpButton
          key={mark.key}
          target={`departure-head:${model.key}:${mark.key}`}
          label={
            <span className="rounded-pill bg-[var(--status-waiting-bg)] px-2 py-1">{wording}</span>
          }
          name={`${wording}: evidence for ${mark.name}${since}`}
          className="inline-flex min-h-[44px] items-center rounded-control border-0 bg-transparent px-1 text-label font-semibold text-[color:var(--clay)] hover:underline focus-visible:outline-2 focus-visible:outline-solid focus-visible:outline-ring focus-visible:outline-offset-2"
          onJump={(focus) => showEvidence(controls, model.project, model.session, focus)}
        />
      ))}
    </span>
  );
}

/* A phase is a disclosure that arrives closed (owner, 2026-10-23); this is its reader-state key, shared with the
   jump that opens it. */
const phaseDisclosureKey = (project: string, scope: string, place: string) =>
  disclosureKey({ project, scope, name: `summary-phase:${place}` });

const phaseGroup = (project: string, scope: string) =>
  disclosureKey({ project, scope, name: 'summary-phases' });

function PhaseHeading({ phase }: { readonly phase: SummaryPhase }) {
  const { model } = useDrift();
  const first = phase.bullets.find((bullet) => 'text' in bullet.text);
  // A subset of the citations cannot establish the earliest timestamp.
  const times = phase.bullets.flatMap((bullet) => bullet.cites.map((id) => model.byId.get(id)?.at));
  const start =
    times.length &&
    times.every((at): at is number => typeof at === 'number' && Number.isFinite(at) && at > 0)
      ? Math.min(...times)
      : null;
  const at = formatTimestamp(start, model.generated, { style: 'clock' });
  return (
    /* The time sits in a fixed column that stays when a phase has no time, so every title starts at the same
       place, as the canvas draws the list (owner, 2026-11-24). An auto column moved each title by its time's
       width and put an untimed title at the left edge. */
    <span className="grid w-full min-w-0 grid-cols-[5rem_minmax(0,1fr)] items-baseline gap-x-3 text-left [overflow-wrap:anywhere] max-[620px]:grid-cols-[4.25rem_minmax(0,1fr)]">
      {at ? (
        <time
          className="text-label font-normal text-muted-foreground"
          dateTime={start === null ? undefined : new Date(start * 1000).toISOString()}
        >
          {at.replace(/^at /, '')}
        </time>
      ) : (
        <span aria-hidden="true" data-next-summary-no-time />
      )}
      <span className="grid min-w-0 gap-1">
        {'text' in phase.title ? (
          <span data-authored data-next-summary-phase-title>
            {phase.title.text}
          </span>
        ) : (
          <span
            className="font-normal text-muted-foreground"
            data-next-summary-withheld={phase.title.withheld}
          >
            {withheldTitle(phase.title.withheld)}
          </span>
        )}
        {first ? (
          <span
            className="line-clamp-2 text-body font-normal text-muted-foreground"
            data-next-summary-preview
          >
            {'text' in first.text ? (
              <span data-authored>{bulletWords(first.kind, first.text.text)}</span>
            ) : null}
          </span>
        ) : null}
      </span>
    </span>
  );
}

/* A press that moves focus to another card on this page. It reads, so the sample keeps it live, as it keeps the
   jump from a cited entry back to its finding. */
export function JumpButton({
  target,
  label,
  name,
  className = 'cursor-pointer border-0 bg-transparent p-0 text-label text-[var(--clay)] underline',
  onJump,
}: {
  readonly target: string;
  readonly label: ReactNode;
  readonly name: string;
  readonly className?: string;
  /** Move focus after revealing a target inside a closed disclosure. */
  readonly onJump?: (focus: () => void) => void;
}) {
  const focus = () => {
    const node = document.getElementById(target);
    if (!node) return;
    node.focus({ preventScroll: true });
    node.scrollIntoView({
      behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches
        ? 'instant'
        : 'smooth',
      block: 'center',
    });
  };
  return (
    <button
      type="button"
      className={className}
      aria-label={name}
      data-next-cockpit-action="finding-jump"
      data-next-summary-jump={target}
      onClick={() => {
        if (onJump) onJump(focus);
        else focus();
      }}
    >
      {label}
    </button>
  );
}

/* Delete summary, quieter than the reading's own controls and in two presses. The first arms it and says what
   goes and what stays with the sentence the second press acts on; Keep summary and Escape take the offer back. */
const DELETE_ARMED_ID = 'next-summary-delete-armed';

function DeleteSummary({ state }: { readonly state: SummaryState }) {
  const shell = useShell();
  const control = `summary-delete:${state.key}`;
  const armed = state.held.deleteArmedAt > 0;
  const sentence = state.grant ? deleteArmed(receiverOf(state.grant)) : '';
  return (
    <div
      className="flex flex-wrap items-center gap-2"
      onKeyDown={(event) => {
        if (event.key !== 'Escape' || !state.identity) return;
        if (disarmDeleteSummary(shell, state.identity)) {
          event.preventDefault();
          event.stopPropagation();
        }
      }}
    >
      <ActionButton
        weight={armed ? 'secondary' : 'quiet'}
        tone="muted"
        strongBorder={armed}
        label={armed ? 'Confirm delete' : 'Delete summary'}
        busyLabel="Deleting…"
        pendingKey={control}
        focusKey={control}
        action="summary-delete"
        describes={armed ? DELETE_ARMED_ID : ''}
        onPress={(detail) => {
          if (state.identity) pressDeleteSummary(shell, state.identity, detail, sentence);
        }}
      />
      {armed ? (
        <>
          <ActionButton
            weight="quiet"
            tone="muted"
            label="Keep summary"
            focusKey={`${control}:keep`}
            action="summary-delete-keep"
            onPress={() => {
              if (state.identity) disarmDeleteSummary(shell, state.identity);
            }}
          />
          <Line id={DELETE_ARMED_ID} data-next-summary-delete-armed>
            {sentence}
          </Line>
        </>
      ) : null}
    </div>
  );
}

/* The summary itself: the lede, then each part's phases as headings with their bullets, a gap or a withheld
   string said where it stands. */
export function SummaryView({
  state,
  chip,
}: {
  readonly state: SummaryState;
  readonly chip: (id: string, purpose: string, quote?: string) => ReactNode;
}) {
  const { model } = useDrift();
  const marks = useSummaryMarks();
  const stored = state.stored;
  if (!stored) return null;
  const running = jobActive(state.job);
  const madeAt = formatTimestamp(stored.madeAt, model.generated, { style: 'clock' });
  const lede = stored.lede;
  /* The lede may cite a check or a file, which no record page holds, so it reads older pages only for ids a
     `said` or `asked` bullet also cites: those are message ids, as the bullets' own chips already treat them. */
  const messageIds = new Set(
    stored.blocks.flatMap((block) =>
      block.phases.flatMap((phase) =>
        phase.bullets.flatMap((bullet) =>
          bullet.kind === 'said' || bullet.kind === 'asked' ? bullet.cites : [],
        ),
      ),
    ),
  );
  /* The citations no chip can follow, counted once for the whole summary and said at its foot. */
  const unlinked = new Set<string>();
  const countUnlinked = (cites: readonly string[], reads: Reads) => {
    for (const id of cites) if (!followable(id, reads, model.byId)) unlinked.add(id);
  };
  countUnlinked(stored.ledeCites, messageIds);
  for (const block of stored.blocks)
    for (const phase of block.phases)
      for (const row of phase.bullets)
        countUnlinked(row.cites, row.kind === 'said' || row.kind === 'asked');
  /* The sample's tour notes the first phase that holds a departure, once. */
  const toured = stored.blocks.flatMap((block, b) =>
    block.gap
      ? []
      : block.phases
          .map((_phase, p) => `${String(b)}:${String(p)}`)
          .filter((place) => (marks.phases.get(place) ?? []).length > 0),
  )[0];
  return (
    <section className="flex flex-col gap-3" aria-label="Summary" data-next-summary>
      <p className="m-0 text-label text-muted-foreground" data-next-summary-label>
        {SUMMARY_LABEL}
        {!running && madeAt ? ` · ${madeAt.replace(/^at /, '')}` : ''}
        {running ? ' · still summarizing' : state.running ? ' · session still running' : ''}
      </p>
      {state.held.rewritten && running ? (
        <Line data-next-summary-rewritten>{SUMMARY_REWRITTEN}</Line>
      ) : null}
      {summaryNotes(stored, '').map((note) => (
        <Line key={note} data-next-summary-note>
          {note}
        </Line>
      ))}
      {lede ? (
        <p className="m-0 max-w-[45rem] text-body text-foreground" data-next-summary-lede>
          <ShownText value={lede} cited="yes" subject="opening summary" />
          <Cites
            cites={stored.ledeCites}
            purpose="cited for the opening summary"
            quote={'text' in lede ? lede.text : undefined}
            reads={messageIds}
            chip={chip}
          />
        </p>
      ) : (
        <Line data-next-summary-lede="none">
          {running
            ? LEDE_LAST
            : stored.ledeReason
              ? `No opening summary: ${reasonSentence(stored.ledeReason, state.reasons)}`
              : 'No opening summary.'}
        </Line>
      )}
      {stored.blocks.some((block) =>
        block.phases.some((phase) =>
          phase.bullets.some((bullet) => bullet.kind === 'failed' && 'text' in bullet.text),
        ),
      ) ? (
        <p className="m-0 text-label text-muted-foreground">
          Failed means the tool reported a failure.
        </p>
      ) : null}
      {stored.blocks.map((block, b) =>
        block.gap ? (
          <p
            key={`${block.first}:${String(b)}`}
            className="next-cockpit-define m-0 border-l-2 border-dashed border-[var(--rule)] pl-3"
            data-next-summary-gap={block.gap}
          >
            {`${gapSentence(block, running)} ${block.entries ? `(${String(block.entries)} ${block.entries === 1 ? 'entry' : 'entries'})` : ''}`.trim()}
          </p>
        ) : (
          <div
            key={`${block.first}:${String(b)}`}
            className="flex flex-col gap-1"
            data-next-summary-block={b}
          >
            {block.phases.map((phase, p) => {
              const place = `${String(b)}:${String(p)}`;
              const held = marks.phases.get(place) ?? [];
              return (
                <section
                  key={place}
                  className="flex flex-col gap-0"
                  data-next-summary-phase={place}
                  {...(held.length ? { 'data-next-summary-marked': '' } : {})}
                  aria-labelledby={phaseId(state.key, place)}
                >
                  <Disclosure
                    disclosureKey={phaseDisclosureKey(model.project, model.key, place)}
                    exclusiveGroup={phaseGroup(model.project, model.key)}
                    className="next-summary-phase border-0 border-t border-solid border-[var(--rule)] py-1"
                    triggerClassName="[inline-size:100%]! gap-2 font-semibold text-foreground"
                    headerProps={{
                      render: <h3 className="m-0 text-body font-semibold text-foreground" />,
                      id: phaseId(state.key, place),
                      tabIndex: -1,
                    }}
                    summary={<PhaseHeading phase={phase} />}
                    aside={
                      held.length ? (
                        <Mark marks={held} before={marks.before} tour={place === toured} />
                      ) : null
                    }
                  >
                    <ul className="m-0 flex flex-col gap-1.5 pl-5">
                      {runs(phase.bullets).map((run) =>
                        run.hidden ? (
                          <Hidden
                            key={String(run.at)}
                            bullets={run.bullets}
                            name={`summary-hidden:${place}:${hiddenKey(run.bullets, run.at)}`}
                            chip={chip}
                          />
                        ) : (
                          <Bullet
                            key={String(run.at)}
                            bullet={run.bullets[0] as SummaryBullet}
                            chip={chip}
                          />
                        ),
                      )}
                    </ul>
                    {phase.bulletsCut ? (
                      <Line>{`${String(phase.bulletsCut)} more ${phase.bulletsCut === 1 ? 'line was' : 'lines were'} cut from this phase.`}</Line>
                    ) : null}
                  </Disclosure>
                </section>
              );
            })}
            {block.withheldPhases ? (
              <Line data-next-summary-withheld="phase">
                {`${String(block.withheldPhases)} ${block.withheldPhases === 1 ? 'phase was' : 'phases were'} left out of ${blockName(stored, b)}: ${block.withheldPhases === 1 ? 'it' : 'they'} could not be shown in a form Compass accepts.`}
              </Line>
            ) : null}
            {block.phasesCut ? (
              <Line>{`${String(block.phasesCut)} more ${block.phasesCut === 1 ? 'phase was' : 'phases were'} cut from this part.`}</Line>
            ) : null}
            {block.replyCut ? <Line data-next-summary-reply-cut>{REPLY_CUT}</Line> : null}
          </div>
        ),
      )}
      <Line>{SUMMARY_RELEVANCE}</Line>
      {unlinked.size ? (
        <Line data-next-summary-unlinked={unlinked.size}>{unlinkedSentence(unlinked.size)}</Line>
      ) : null}
      {state.grant && !running ? (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
          <Sent state={state} />
          <DeleteSummary state={state} />
        </div>
      ) : null}
    </section>
  );
}

/* On the departure card: where its evidence sits in What the session has done, linked to the phase that holds
   it, or the sentence saying where it falls outside every phase. Nothing while no summary stands or the reading
   is not the current account. */
export function DepartureSummaryLine({ row }: { readonly row: string }) {
  const { model } = useDrift();
  const { disclosures } = useControls();
  const marks = useSummaryMarks();
  const mark = marks.departures.get(row);
  if (!mark || !marks.summary) return null;
  const key = model.key;
  const titles = mark.placement.phases.map((place) => {
    const [b, p] = place.split(':').map(Number);
    const title = marks.summary?.blocks[b ?? 0]?.phases[p ?? 0]?.title;
    return {
      place,
      title: title && 'text' in title ? title.text : 'a phase whose title was withheld',
    };
  });
  return (
    <p
      className="m-0 flex flex-wrap items-center gap-x-2 text-label text-muted-foreground"
      data-next-departure-summary={mark.placement.where}
    >
      <span>{`In ${GLOSSARY.whatsHappened.plain}:`}</span>
      {mark.placement.where === 'phase' ? (
        titles.map(({ place, title }) => (
          <JumpButton
            key={place}
            target={phaseId(key, place)}
            label={title}
            name={`Go to the summary phase that holds this evidence: ${title}`}
            onJump={(focus) => {
              disclosures.set(
                phaseDisclosureKey(model.project, key, place),
                true,
                phaseGroup(model.project, key),
              );
              focus();
            }}
          />
        ))
      ) : (
        <span>{PLACE_LINES[mark.placement.where]}</span>
      )}
    </p>
  );
}
