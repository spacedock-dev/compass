import {
  type LaneSessionsReason,
  trackerProvider,
  trackerRetryReason,
  type PublishedPlanDate,
  type ReadyPlan,
  isTrackerSource,
} from '../api/plan';
import type { PayloadData } from '../api/types';
import { PLAN_WORDS } from '../language/glossary';
import { SESSION_TEXT_ORIGIN, sessionKey, sessionState, sessionTile, type Row } from '../observed';
import { observedFor } from '../observed/select';
import { harnessLabels } from '../sessions/rows';
import type { SessionRoute } from '../router/grammar';
import { COUNTED, type ItemState } from '../workmap/model';

export type PlanTrackerAsk = NonNullable<ReadyPlan['trackerAsks']>[number] & {
  /* The issue, or null when no address was validated: the page then links the tracker's host. */
  readonly issue: PlanLink | null;
};

export interface PlanModel {
  readonly asks: readonly PlanAsk[];
  readonly trackerAsks: readonly PlanTrackerAsk[] | null | undefined;
  readonly waitingSessions: readonly PlanWaitingSession[];
  readonly goals: readonly PlanGoal[];
  readonly sources: readonly PlanSource[];
  readonly limits: string;
  readonly workIncomplete: boolean;
  readonly unreadSessionStores: NonNullable<ReadyPlan['unreadSessionStores']>;
  readonly fileSections: {
    readonly design: FileSection<PlanNote & { readonly decided: boolean }>;
    readonly tracker: FileSection<PlanNote & { readonly state: ItemState }>;
    readonly diagrams: FileSection<PlanNote>;
  };
}

export interface PlanSessionReference {
  readonly key: SessionRoute;
  readonly name: string;
  readonly state: 'working' | 'waiting' | 'quiet' | 'ended' | 'unknown';
  readonly linkedBy?: string;
}

export interface PlanGoal {
  readonly itemCap?: number;
  readonly noStepsMeasured: boolean;
  readonly emptyProjectPrefix: boolean;
  readonly key: string;
  readonly title: string;
  readonly doneWhen: string | null;
  readonly proposal?: 'Proposed, not merged';
  readonly date?: PlanRepoDate | undefined;
  readonly additionalDates?: readonly PlanRepoDate[];
  readonly steps: readonly {
    readonly n: number;
    readonly name: string;
    readonly doneWhen: string | null;
    readonly items: PlanGoal['items'];
  }[];
  readonly items: readonly {
    readonly id: string;
    readonly title: string;
    readonly ref: string | null;
    readonly waitsOn: readonly string[] | undefined;
    readonly waitsOnOmitted: number;
    readonly summary: string | null | undefined;
    readonly checklist: ReadyPlan['lanes'][number]['checklist'];
    readonly reason: string | null | undefined;
    readonly changed: PlanRepoDate | undefined;
    readonly planFile: PlanLink | null;
    readonly state: ItemState;
    readonly additionalDates?: readonly PlanRepoDate[];
    readonly sessions: readonly PlanSessionReference[] | null;
    readonly sessionsReason?: LaneSessionsReason | null;
    /** The lane's tracker issue, and the accessible name saying it opens there. */
    readonly link?: PlanLink | null;
  }[];
}

export interface PlanLink {
  readonly href: string;
  readonly name: string;
}

export interface PlanAsk extends Pick<ReadyPlan['asks'][number], 'kind' | 'itemId'> {
  readonly id: string;
  readonly text: string | null;
  readonly at: string | null;
  readonly timeLabel: 'from the log' | null;
  readonly source: string;
  readonly lane?: { readonly id: string; readonly title: string };
  readonly sessions: readonly PlanSessionReference[] | null;
  readonly sessionsReason?: LaneSessionsReason | null;
}

interface PlanWaitingSession {
  readonly key: SessionRoute;
  readonly title: string;
  readonly harnessLabel: string;
  readonly request: string;
  /** False for the plain sentence Compass shows when the session published no request. */
  readonly requestAuthored: boolean;
}

export type PlanRepoDate = {
  readonly kind: 'changed' | 'proposed' | 'due' | 'target' | 'updated' | 'completed';
  readonly at: string | null;
};

export interface PlanNote {
  readonly title: string;
  readonly source: string;
  readonly date: PlanRepoDate | undefined;
  readonly summary?: string | null;
  readonly linkHosts?: readonly string[];
}

type FileSection<Row> = {
  readonly rows: readonly Row[];
  readonly incomplete: boolean;
} | null;

/* The closed reasons the server gives for a refused source, each with its plain sentence. The page
   shows the sentence and never the server's words; a reason not on this list reads as unreadable. */
export const SOURCE_REFUSALS = {
  missing: 'The file is missing.',
  unreadable: 'The source could not be read.',
  'not an owned regular file': 'The file is not a regular file you own.',
  'symbolic link': 'The file is a symbolic link.',
  'hard link': 'The same file has another name.',
  private: 'Marked private.',
  'over the byte cap': 'The file is larger than Compass reads.',
  'over the row cap': 'The file has more rows than Compass reads.',
  'over the brief folder entry cap': 'The item brief folder has more entries than Compass reads.',
  'guarded plan reads are unavailable on this platform':
    'Compass cannot read plan files on this platform.',
  'file changed before it could be read': 'The file changed while Compass read it.',
  malformed: 'The source did not have the expected format.',
  'Status not recognised': 'Compass did not recognise a status the source needs.',
  'not named in settings': 'The Work map settings do not name this file.',
  'outside declared root': 'The file is outside the folder the Work map settings declare.',
  'git reads are off': 'Git reads are off.',
  'git timed out': 'Git did not answer in time.',
  'git unavailable': 'Git is not available.',
  'branch missing': 'The branch is missing.',
  'not in branch': 'The file is not on the branch.',
  'not a regular file in branch': 'The file on the branch is not a regular file.',
  disabled: 'Tracker reads are off.',
  'cli-missing': 'The GitHub CLI is unavailable.',
  'signed-out': 'Sign in to GitHub with your GitHub CLI.',
  'rate-limited': 'GitHub is limiting reads.',
  timeout: 'GitHub did not answer in time.',
  'not-found-or-inaccessible': 'The source is missing or unavailable to your account.',
  'partial-result': 'GitHub returned an incomplete read.',
  'unreadable-output': 'The GitHub reply could not be read.',
  'limit-exceeded': 'The source has more items than Compass reads.',
  'cli-failed': 'The GitHub CLI could not read the source.',
  'unknown-workspace': 'Sign in to the declared workspace with your tracker CLI.',
  'missing-team-scope': 'Set a default team in your tracker CLI.',
  expired: 'The last read is out of date.',
  'plan-read-unavailable': 'Compass could not refresh Work map.',
  refreshing: PLAN_WORDS.readingGitHub,
  'unsafe lane identifier': 'Compass could not use this brief’s file name.',
} as const;

export type PlanRefusalReason = keyof typeof SOURCE_REFUSALS;

/* What each tracker source's link opens. A Linear milestone has no page of its own, so its link
   opens the project it belongs to and says so. */
const SOURCE_PAGES: Readonly<Record<string, string>> = {
  'github milestone': 'opens the milestone on GitHub',
  'github parent-issue': 'opens the issue on GitHub',
  'github project': 'opens the project on GitHub',
  'linear project': 'opens the project in Linear',
  'linear milestone': 'opens its project in Linear',
};

function planLink(
  href: string | null | undefined,
  name: string,
  opens: string | undefined,
): PlanLink | null {
  return href && opens ? { href, name: `${name}, ${opens}` } : null;
}

function issueOpens(href: string | null | undefined) {
  if (href?.startsWith('https://github.com/')) return 'opens the issue on GitHub';
  if (href?.startsWith('https://linear.app/')) return 'opens the issue in Linear';
  return undefined;
}

function issueReference(href: string | null | undefined) {
  const github = href?.match(/^https:\/\/github\.com\/[^/]+\/[^/]+\/issues\/(\d+)$/);
  if (github) return `#${github[1]}`;
  return (
    href?.match(
      /^https:\/\/linear\.app\/[^/]+\/issue\/([A-Z][A-Z0-9]{0,9}-[1-9][0-9]{0,8})(?:\/[^/]+)?$/,
    )?.[1] ?? null
  );
}

const LINEAR_SOURCE_DETAILS: Partial<Record<PlanRefusalReason, string>> = {
  'cli-missing': 'The Linear CLI is unavailable.',
  'signed-out': 'Sign in to Linear with your Linear CLI.',
  'rate-limited': 'Linear is limiting reads.',
  timeout: 'Linear did not answer in time.',
  'partial-result': 'Linear returned an incomplete read.',
  'unreadable-output': 'The Linear reply could not be read.',
  'cli-failed': 'The Linear CLI could not read the source.',
  refreshing: PLAN_WORDS.readingLinear,
};

export type PlanSource = {
  readonly id: string;
  readonly name: string;
} & (
  | {
      readonly status: 'ok';
      /** The lane-brief folder's row: how many briefs were read, when the folder held any. */
      readonly read?: number;
    }
  | { readonly status: 'refused'; readonly reason: PlanRefusalReason }
  | {
      readonly status: 'tracker';
      readonly provider: 'github' | 'linear';
      readonly state: ReadyPlan['sources'][number]['state'];
      readonly detail: string;
      readonly reason: PlanRefusalReason;
      readonly itemCap?: number;
      readonly link?: PlanLink | null;
    }
);

const fileNextSteps: Partial<Record<keyof typeof SOURCE_REFUSALS, string>> = {
  private: 'Choose a source you want Compass to show.',
  'over the byte cap': 'Choose a smaller file in Work map settings.',
  'over the row cap': 'Choose a smaller file in Work map settings.',
  'over the brief folder entry cap': 'Choose a folder with fewer item briefs.',
  'branch missing': 'Check the branch named in Work map settings.',
  'git reads are off': 'Turn on Git reads to include this source.',
  'guarded plan reads are unavailable on this platform':
    'Open Work map on a computer that supports plan file reads.',
};

function trackerGapDetail(source: Extract<PlanSource, { status: 'tracker' }>) {
  if (source.reason === 'signed-out') {
    return source.provider === 'linear'
      ? 'Sign in to linear again, then refresh.'
      : 'Sign in to gh again, then refresh.';
  }
  const next =
    source.reason === 'cli-missing'
      ? 'Install the CLI, then refresh.'
      : source.reason === 'disabled'
        ? 'Turn on tracker reads to include this source.'
        : source.reason === 'limit-exceeded'
          ? 'Choose a smaller source in Work map settings.'
          : 'Check the source and refresh Work map.';
  return `${source.detail} ${next}`;
}

export function sourceGap(source: PlanSource): string | null {
  const { name } = source;
  if (source.status === 'ok') return null;
  if (source.status === 'refused') {
    const next =
      fileNextSteps[source.reason] ?? 'Check the source in Work map settings, then refresh.';
    return `Compass didn't read ${name}. ${SOURCE_REFUSALS[source.reason]} ${next}`;
  }
  if (source.state === 'refreshing') {
    return `${name} is still being read. Its goals appear here when the read finishes.`;
  }
  if (source.itemCap !== undefined) {
    return `${name} has more than ${source.itemCap} items. Compass read the first ${source.itemCap}. The rest are outside the map and its counts. Open the source to see the rest.`;
  }
  if (source.state === 'ok' || source.state === 'empty') return null;
  return `Compass couldn't read ${name}, so its work is not shown or counted. ${trackerGapDetail(source)}`;
}

const sessionStates = {
  Working: 'working',
  'Waiting on you': 'waiting',
  Quiet: 'quiet',
  Ended: 'ended',
  'State not known': 'unknown',
} as const;

function repoDate(date: PublishedPlanDate | null): PlanRepoDate | undefined {
  if (date?.label === 'Due') return { kind: 'due', at: date.at };
  if (date?.label === 'Target') return { kind: 'target', at: date.at };
  if (date?.label === 'Updated') return { kind: 'updated', at: date.at };
  if (date?.label === 'Completed') return { kind: 'completed', at: date.at };
  if (date?.label === 'Changed') return { kind: 'changed', at: date.at };
  if (date?.label === 'Proposed, not merged') return { kind: 'proposed', at: date.at };
  return undefined;
}

function repoDates(dates: readonly PublishedPlanDate[] | undefined) {
  return (dates ?? []).flatMap((date) => repoDate(date) ?? []);
}

function sourceRefusal(reason: string | null): PlanRefusalReason {
  return reason !== null && Object.hasOwn(SOURCE_REFUSALS, reason)
    ? (reason as PlanRefusalReason)
    : 'unreadable';
}

type PublishedSource = ReadyPlan['sources'][number];

/* The file kinds a repository declares. A draft branch's copy of one publishes as "draft <kind>". */
const repositoryKinds: readonly string[] = [
  'goals',
  'decisions',
  'inventory',
  'tracker',
  'diagrams',
];
const draftPrefix = 'draft ';

function readIncomplete(source: PublishedSource) {
  return source.state !== 'ok' && source.state !== 'empty';
}

function workIncomplete(source: PublishedSource) {
  if (isTrackerSource(source)) return source.itemCap !== undefined || readIncomplete(source);
  const kind = source.kind.startsWith(draftPrefix)
    ? source.kind.slice(draftPrefix.length)
    : source.kind;
  return ['goals', 'tracker', 'lane brief', 'lane briefs'].includes(kind) && readIncomplete(source);
}

function sourceStatus(source: PublishedSource) {
  return source.state === 'ok'
    ? ({ status: 'ok' } as const)
    : ({ status: 'refused', reason: sourceRefusal(source.reason) } as const);
}

const pathShapedLabel = /(?:^|\s)(?:[A-Za-z][A-Za-z0-9+.-]*:[/\\]|(?:~|\.\.?)?[/\\])(?=\S|$)/;

/* One row per source, with three exceptions that kept a long plan's list unreadable: a draft branch
   that does not exist yet is one row for its repository, the briefs that were read are counted on
   the lane-brief folder's row (a refused brief keeps its own, and refused briefs with no lane name
   share one per reason), and a repository file is named by the
   label its settings give it, or by its kind and its place among that repository's files of the
   kind. A label shown once on the list is enough on its own. */
function planSources(sources: readonly PublishedSource[]): PlanSource[] {
  // Older servers can still put a path in an authored label.
  const replacements = new Map<string, string>();
  const reserved = new Set(sources.map(({ label }) => label.trim().toLowerCase()));
  const published = sources.map((source, index) => {
    const { label, fileLabel } = source;
    if (pathShapedLabel.test(label) && !replacements.has(label)) {
      const base = `Repository ${index + 1}`;
      let safeLabel = base;
      for (let suffix = 2; reserved.has(safeLabel.toLowerCase()); suffix++) {
        safeLabel = `${base} (${suffix})`;
      }
      reserved.add(safeLabel.toLowerCase());
      replacements.set(label, safeLabel);
    }
    return {
      ...source,
      label: replacements.get(label) ?? label,
      fileLabel: fileLabel && pathShapedLabel.test(fileLabel) ? null : fileLabel,
    };
  });
  const labels = new Map<string, number>();
  for (const { label } of published) labels.set(label, (labels.get(label) ?? 0) + 1);
  const named = (label: string, ...parts: readonly (string | null)[]) =>
    label && labels.get(label) === 1 ? label : [label, ...parts].filter(Boolean).join(' · ');
  const briefs = published.filter((source) => source.kind === 'lane brief');
  const briefsRead = briefs.filter((source) => source.state === 'ok').length;
  // A brief refused before its lane was named has no name to show, so those count by reason.
  const unnamedBriefs = new Map<PlanRefusalReason, number>();
  for (const brief of briefs) {
    const status = sourceStatus(brief);
    if (!brief.label && status.status === 'refused') {
      unnamedBriefs.set(status.reason, (unnamedBriefs.get(status.reason) ?? 0) + 1);
    }
  }
  const missingDrafts = new Set<string>();
  const rows: PlanSource[] = [];
  published.forEach((source, index) => {
    const id = String(index);
    const { label, kind } = source;
    const provider = trackerProvider(source);
    if (provider) {
      const reason = sourceRefusal(
        source.state === 'retrying' ? trackerRetryReason(source.reason) : source.reason,
      );
      const name = source.position === null ? label : `${label} ${source.position}`;
      rows.push({
        id,
        name,
        link: planLink(source.link, name, SOURCE_PAGES[kind]),
        status: 'tracker',
        provider,
        state: source.state,
        reason,
        ...(source.itemCap === undefined ? {} : { itemCap: source.itemCap }),
        detail:
          (provider === 'linear' ? LINEAR_SOURCE_DETAILS[reason] : undefined) ??
          SOURCE_REFUSALS[reason],
      });
      return;
    }
    const draft = kind.startsWith(draftPrefix);
    const fileKind = draft ? kind.slice(draftPrefix.length) : kind;
    if (kind === 'lane brief') {
      const status = sourceStatus(source);
      if (status.status === 'ok') return;
      if (label) {
        rows.push({ id, name: `Item brief · ${label}`, ...status });
        return;
      }
      const count = unnamedBriefs.get(status.reason);
      if (count === undefined) return;
      unnamedBriefs.delete(status.reason);
      rows.push({ id, name: count === 1 ? 'Item brief' : `${count} item briefs`, ...status });
      return;
    }
    if (!repositoryKinds.includes(fileKind)) {
      // Any brief, read or refused, puts a count on the folder's row, so "0 read" is said outright.
      const counted = kind === 'lane briefs' && source.state === 'ok' && briefs.length > 0;
      rows.push({
        id,
        name:
          kind === 'lane briefs' && label === 'Lane briefs'
            ? 'Item briefs'
            : named(
                label,
                kind === 'lane briefs'
                  ? 'item briefs'
                  : kind === 'lane folder'
                    ? 'item folder'
                    : kind,
              ),
        ...sourceStatus(source),
        ...(counted ? { read: briefsRead } : {}),
      });
      return;
    }
    const status = sourceStatus(source);
    if (draft && status.status === 'refused' && status.reason === 'branch missing') {
      if (!missingDrafts.has(label)) rows.push({ id, name: named(label, 'draft'), ...status });
      missingDrafts.add(label);
      return;
    }
    const file =
      source.fileLabel ?? (source.position === null ? fileKind : `${fileKind} ${source.position}`);
    rows.push({ id, name: named(label, draft ? 'draft' : null, file), ...status });
  });
  return rows;
}

/* The ask a session sent through Compass, else the request its harness published with the wait, else
   the plain sentence Needs you uses. An unconfirmed wait's note is not a request, so it is not shown. */
function waitingRequest(row: ReturnType<typeof observedFor>['sessions'][number]): {
  readonly request: string;
  readonly requestAuthored: boolean;
} {
  if (row.askKnown) return { request: row.askText, requestAuthored: true };
  if (row[SESSION_TEXT_ORIGIN].blockNote) return { request: row.blockNote, requestAuthored: true };
  return { request: 'The agent is waiting for your input.', requestAuthored: false };
}

function itemState(state: unknown): ItemState {
  if (state === 'Status not recognised') return 'unrecognised';
  if (state === 'dropped') return 'dropped';
  return COUNTED.find((known) => known === state) ?? 'unmeasured';
}

export function planModel(plan: ReadyPlan, board: PayloadData | null): PlanModel {
  const labels = harnessLabels((board ?? {}) as Row);
  const bySession = new Map<string, PlanSessionReference>();
  const waitingSessions: PlanWaitingSession[] = [];
  for (const row of observedFor(board).sessions) {
    if (!row.harness.trim() || !row.sid.trim()) continue;
    const key: SessionRoute = {
      view: 'session',
      harness: row.harness,
      session: row.sid,
      project: row.project,
    };
    const state = sessionState(row);
    const identity = sessionKey(row);
    if (bySession.has(identity)) continue;
    bySession.set(identity, {
      key,
      name: row.titleText,
      state: sessionStates[sessionTile(row, state)],
    });
    if (state === 'Waiting on you') {
      waitingSessions.push({
        key,
        title: row.titleText,
        harnessLabel: labels.get(row.harness) ?? row.harness,
        ...waitingRequest(row),
      });
    }
  }

  const lanes = new Map<string, PlanGoal['items'][number]>();
  for (const lane of plan.lanes) {
    const sessionRefs = new Map<string, string | undefined>();
    for (const ref of lane.sessions ?? []) {
      const key = typeof ref === 'string' ? ref : ref.key;
      const linkedBy = typeof ref === 'string' ? undefined : ref.linkedBy;
      sessionRefs.set(key, sessionRefs.get(key) ?? linkedBy);
    }
    const sessions =
      lane.sessions &&
      [...sessionRefs].flatMap(([key, linkedBy]) => {
        const session = bySession.get(key);
        return session ? [linkedBy ? { ...session, linkedBy } : session] : [];
      });
    // plan/publish.py's _settled supplies 'none-found' for a confirmed empty list.
    // An empty result can also mean the board hasn't caught up with the published keys.
    const sessionCheckPending =
      lane.sessionsReason !== 'cannot-match' &&
      !sessions?.length &&
      (lane.sessionsReason == null || !!lane.sessions?.length);
    const additionalDates = repoDates(lane.additionalDates);
    const state = itemState(lane.state);
    const previous = lanes.get(lane.id);
    lanes.set(lane.id, {
      id: lane.id,
      title: lane.title,
      // The payload gives no state precedence. Once rows disagree, later rows cannot settle it.
      state: previous && previous.state !== state ? 'unmeasured' : state,
      ref: issueReference(lane.link),
      waitsOn: lane.waitsOn,
      waitsOnOmitted: lane.waitsOnOmitted ?? 0,
      summary: lane.summary,
      checklist: lane.checklist,
      reason: lane.reason,
      changed:
        additionalDates.find((date) => date.kind === 'changed') ??
        (lane.date?.label === 'Changed' ? repoDate(lane.date) : undefined),
      planFile: lane.planFile ? { href: lane.planFile.href, name: 'Open the plan file' } : null,
      additionalDates,
      sessions,
      sessionsReason: sessionCheckPending ? 'not-checked' : (lane.sessionsReason ?? null),
      link: planLink(lane.link, lane.title, issueOpens(lane.link)),
    });
  }

  function fileSection<Row>(kind: string, rows: readonly Row[]): FileSection<Row> {
    const sources = plan.sources.filter((source) => source.kind === kind);
    return sources.length ? { rows, incomplete: sources.some(readIncomplete) } : null;
  }
  const goalOccurrences = new Map<string, number>();
  return {
    workIncomplete: plan.sources.some(workIncomplete),
    unreadSessionStores: plan.unreadSessionStores ?? [],
    trackerAsks: plan.trackerAsksEnabled
      ? (plan.trackerAsks?.map((ask) => ({
          ...ask,
          issue: planLink(ask.link, ask.title, issueOpens(ask.link)),
        })) ?? null)
      : undefined,
    waitingSessions,
    fileSections: {
      design: fileSection(
        'decisions',
        plan.design.map((item) => ({
          title: item.title,
          source: item.source,
          date: repoDate(item.date),
          summary: item.summary,
          decided: item.decided,
        })),
      ),
      tracker: fileSection(
        'tracker',
        plan.tracker.map((item) => ({
          title: item.title,
          source: item.source,
          date: repoDate(item.date),
          state: itemState(item.group),
        })),
      ),
      diagrams: fileSection(
        'diagrams',
        plan.diagrams.map(({ title, caption, source, date, linkHosts }) => ({
          title,
          source,
          date: repoDate(date),
          summary: caption === title ? null : caption,
          linkHosts,
        })),
      ),
    },
    goals: plan.goals.map((goal) => {
      // File goals can share an ID. Only identical titles need a positional fallback.
      const identity = JSON.stringify([goal.id, goal.title]);
      const occurrence = goalOccurrences.get(identity) ?? 0;
      goalOccurrences.set(identity, occurrence + 1);
      const items = (ids: readonly string[]) =>
        [...new Set(ids)].flatMap((id) => lanes.get(id) ?? []);
      return {
        key: `${identity}:${occurrence}`,
        title: goal.title,
        doneWhen: goal.doneWhen,
        ...(goal.itemCap === undefined ? {} : { itemCap: goal.itemCap }),
        date:
          goal.date?.label === 'Due' || goal.date?.label === 'Target'
            ? repoDate(goal.date)
            : undefined,
        additionalDates: repoDates(goal.additionalDates),
        ...(goal.proposal ? { proposal: goal.proposal } : {}),
        items: items(goal.lanes),
        emptyProjectPrefix: goal.itemCap !== undefined && goal.lanes.length === 0,
        noStepsMeasured: goal.stepsReason === 'no-steps',
        steps: (goal.steps ?? []).map((step) => ({ ...step, items: items(step.items) })),
      };
    }),
    asks: plan.asks.map(({ lane, ...ask }) => {
      const itemId = ask.itemId ?? lane?.id;
      const details = itemId === undefined ? undefined : lanes.get(itemId);
      return {
        ...ask,
        ...(lane ? { lane } : {}),
        sessions: details?.sessions ?? null,
        sessionsReason: details?.sessionsReason ?? null,
      };
    }),
    sources: planSources(plan.sources),
    limits: plan.limits,
  };
}
