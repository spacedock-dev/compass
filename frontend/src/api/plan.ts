export type PlanGroup = 'not_started' | 'running' | 'waiting' | 'blocked' | 'done' | 'dropped';
/* A tracker row's group, or the unknown-word marker; null when the lane is not measured. */
export type PublishedLaneState = PlanGroup | 'Status not recognised' | null;

export interface PublishedPlanDate {
  readonly label:
    | 'Changed'
    | 'Proposed, not merged'
    | 'from the log'
    | 'Due'
    | 'Updated'
    | 'Target'
    | 'Completed';
  readonly at: string | null;
}

interface PublishedPlanSource {
  readonly label: string;
  readonly kind: string;
  /** The short label the settings give a repository file, or null. */
  readonly fileLabel: string | null;
  /** The file's place among its repository's files of this kind, or null when it is the only one. */
  readonly position: number | null;
  readonly state: 'ok' | 'empty' | 'refused' | 'refreshing' | 'retrying' | 'expired';
  readonly reason: string | null;
  /** The page a tracker source read, after `trackerLink`; null for a file source. */
  readonly link?: string | null;
  readonly itemCap?: number;
}

const sessionStoreKeys = [
  'antigravity',
  'claude',
  'codex',
  'copilot',
  'cursor',
  'droid',
  'gemini',
  'goose',
  'kilo',
  'kimi',
  'qwen',
  'opencode',
  'pi',
  'omp',
] as const;
export type SessionStoreKey = (typeof sessionStoreKeys)[number];

/* Why a lane's list is empty or incomplete. See the published plan fields in SECURITY.md. */
export type LaneSessionsReason = 'none-found' | 'cannot-match' | 'not-checked';

interface PublishedPlanItem {
  readonly title: string;
  readonly source: string;
  readonly date: PublishedPlanDate | null;
}

interface WorkMapAskFields {
  readonly kind?: 'decision' | 'review' | 'reply';
  readonly itemId?: string;
}

export interface PublishedPlanStep {
  readonly n: number;
  readonly name: string;
  readonly doneWhen: string | null;
  readonly items: readonly string[];
}

interface PublishedPlanSessionReference {
  readonly key: string;
  readonly linkedBy?: string;
}

interface PublishedTrackerAsk extends WorkMapAskFields {
  readonly title: string;
  readonly linkHost: 'github.com' | 'linear.app';
  readonly source: string;
  readonly lane: string;
  readonly goals: readonly string[];
  /* The issue's own address under the host rule, or null: the row then links the host. */
  readonly link: string | null;
}

interface PlanRowChanges<Row> {
  readonly remove: readonly string[];
  readonly upsert: readonly Row[];
}

interface TrackerReadUpdate {
  readonly freshForMs: number;
  readonly goals: PlanRowChanges<ReadyPlan['goals'][number]>;
  readonly lanes: PlanRowChanges<ReadyPlan['lanes'][number]>;
  readonly sources: ReadyPlan['sources'];
}

export interface ReadyPlan {
  readonly state: 'ready';
  readonly goals: readonly {
    readonly id: string;
    readonly title: string;
    readonly doneWhen: string | null;
    readonly lanes: readonly string[];
    readonly steps?: readonly PublishedPlanStep[];
    readonly stepsReason?: 'no-steps' | 'unverified';
    readonly itemCap?: number;
    readonly proposal: 'Proposed, not merged' | null;
    readonly date: PublishedPlanDate | null;
    readonly additionalDates?: readonly PublishedPlanDate[];
  }[];
  readonly lanes: readonly {
    readonly id: string;
    readonly title: string;
    readonly doneWhen: string | null;
    readonly state: PublishedLaneState;
    readonly date: PublishedPlanDate | null;
    readonly additionalDates?: readonly PublishedPlanDate[];
    readonly sessions: readonly (string | PublishedPlanSessionReference)[] | null;
    readonly waitsOn?: readonly string[];
    readonly waitsOnOmitted?: number;
    readonly planFile?: { readonly href: string };
    readonly summary?: string | null;
    readonly checklist?: readonly { readonly text: string; readonly checked: boolean }[];
    readonly reason?: string | null;
    readonly step?: number;
    readonly sessionsReason?: LaneSessionsReason | null;
    /** The lane's tracker issue, after `trackerLink`. */
    readonly link?: string | null;
  }[];
  readonly asks: readonly (WorkMapAskFields & {
    readonly id: string;
    /** Null when the settings forbid the log verb's text on the board. */
    readonly text: string | null;
    readonly at: string | null;
    readonly timeLabel: 'from the log' | null;
    readonly source: string;
    readonly lane: { readonly id: string; readonly title: string } | null;
  })[];
  readonly trackerAsksEnabled: boolean;
  readonly trackerAsks: readonly PublishedTrackerAsk[] | null;
  readonly trackerAsksFreshForMs: number | null;
  readonly design: readonly (PublishedPlanItem & {
    readonly summary: string | null;
    readonly decided: boolean;
  })[];
  readonly tracker: readonly (PublishedPlanItem & {
    readonly group: PlanGroup | 'Status not recognised';
  })[];
  readonly inventory: readonly (PublishedPlanItem & {
    readonly group: 'built' | 'partial' | 'not_built' | 'Status not recognised';
  })[];
  readonly diagrams: readonly (PublishedPlanItem & {
    readonly caption: string;
    readonly kind: string;
    readonly linkHosts: readonly string[];
    readonly body: string;
  })[];
  readonly sources: readonly PublishedPlanSource[];
  readonly trackerRead: {
    readonly freshForMs: number;
    readonly localGoals: ReadyPlan['goals'];
    readonly localLanes: ReadyPlan['lanes'];
    readonly localSources?: ReadyPlan['sources'];
    readonly updates?: readonly TrackerReadUpdate[];
  } | null;
  readonly logRejected: number | null;
  readonly unreadSessionStores?: readonly SessionStoreKey[];
  readonly limits: string;
}

export type RefusedPlan = {
  readonly state: 'refused';
  readonly reason: string;
};

export type ConfiguredPlan = ReadyPlan | RefusedPlan;
export type PlanPayload = ConfiguredPlan | { readonly state: 'not-configured' };

/* What the page holds for the plan: not read yet, a read that has never succeeded, no settings file
   yet (`unconfigured`, which lists Plan and shows its setup), an authoritative absence (switched off
   or loopback only), or the last configured reply. A failed or
   unusable read after a configured one keeps that reply, so one slow Git read never hides the page. */
export type PlanReading =
  | ConfiguredPlan
  | { readonly state: 'unread' }
  | { readonly state: 'failed' }
  | { readonly state: 'unconfigured' }
  | { readonly state: 'none' };

export function planShown(reading: PlanReading): reading is ConfiguredPlan {
  return reading.state === 'ready' || reading.state === 'refused';
}

/* Plan is listed, and its page opens, for a plan to draw, a refusal to explain, or a setup to offer. */
export function planListed(
  reading: PlanReading,
): reading is ConfiguredPlan | { readonly state: 'unconfigured' } {
  return planShown(reading) || reading.state === 'unconfigured';
}

type Fields = Record<string, unknown>;

function isRecord(value: unknown): value is Fields {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}
const text = (value: unknown): value is string => typeof value === 'string';
const textOrNull = (value: unknown) => value === null || text(value);
const texts = (value: unknown): value is string[] => Array.isArray(value) && value.every(text);
const stepNumber = (value: unknown): value is number =>
  typeof value === 'number' && Number.isSafeInteger(value) && value >= 0;
const itemCap = (value: unknown) => stepNumber(value) && value > 0;
const sessionStoreKey = (value: unknown): value is SessionStoreKey =>
  (sessionStoreKeys as readonly unknown[]).includes(value);
const completeList = (value: unknown, check: (item: Fields) => boolean) =>
  Array.isArray(value) && value.every((item) => isRecord(item) && check(item));
const sessionKey = (value: unknown) => isRecord(value) && text(value['key']);
const dateLabels: readonly unknown[] = [
  'Changed',
  'Proposed, not merged',
  'from the log',
  'Due',
  'Updated',
  'Target',
  'Completed',
];
const dateFields = (value: unknown) =>
  isRecord(value) && dateLabels.includes(value['label']) && textOrNull(value['at']);
const planDate = (value: unknown) => value === null || dateFields(value);
const additionalDates = (value: unknown) =>
  value === undefined || (Array.isArray(value) && value.every(dateFields));
const place = (value: unknown) =>
  value === null || (typeof value === 'number' && Number.isInteger(value) && value >= 1);
const dated = (item: Fields) =>
  text(item['title']) && text(item['source']) && planDate(item['date']);

/* Every field the page reads, checked to its published type, one list item at a time. An item
   that fails is dropped and the rest of the plan still shows; a reply whose lists or limits sentence
   are missing is an unusable read. Either way the page never throws on a missing field. */
const ITEM_CHECKS = {
  goals: (goal: Fields) =>
    text(goal['id']) &&
    text(goal['title']) &&
    textOrNull(goal['doneWhen']) &&
    texts(goal['lanes']) &&
    planDate(goal['date']) &&
    additionalDates(goal['additionalDates']) &&
    (goal['proposal'] === null || goal['proposal'] === 'Proposed, not merged'),
  lanes: (lane: Fields) =>
    text(lane['id']) &&
    text(lane['title']) &&
    textOrNull(lane['doneWhen']) &&
    textOrNull(lane['state']) &&
    planDate(lane['date']) &&
    additionalDates(lane['additionalDates']) &&
    (lane['sessions'] === null ||
      (Array.isArray(lane['sessions']) &&
        lane['sessions'].every((session) => text(session) || sessionKey(session)))),
  // A log verb the settings declare with its text forbidden publishes an ask with no words.
  asks: (ask: Fields) =>
    text(ask['id']) &&
    textOrNull(ask['text']) &&
    text(ask['source']) &&
    textOrNull(ask['at']) &&
    (ask['timeLabel'] === null || ask['timeLabel'] === 'from the log') &&
    (ask['lane'] === null ||
      (isRecord(ask['lane']) && text(ask['lane']['id']) && text(ask['lane']['title']))),
  design: (item: Fields) =>
    dated(item) && textOrNull(item['summary']) && typeof item['decided'] === 'boolean',
  tracker: (item: Fields) => dated(item) && text(item['group']),
  diagrams: (item: Fields) => dated(item) && text(item['caption']) && texts(item['linkHosts']),
  sources: (source: Fields) =>
    text(source['label']) &&
    text(source['kind']) &&
    textOrNull(source['fileLabel']) &&
    place(source['position']) &&
    text(source['state']) &&
    ['ok', 'empty', 'refused', 'refreshing', 'retrying', 'expired'].includes(source['state']) &&
    textOrNull(source['reason']),
} as const;

export function trackerProvider({ kind }: Pick<PublishedPlanSource, 'kind'>) {
  if (kind.startsWith('github ')) return 'github';
  if (kind === 'linear project' || kind === 'linear milestone') return 'linear';
  return null;
}

export const isTrackerSource = (source: Pick<PublishedPlanSource, 'kind'>) =>
  trackerProvider(source) !== null;

export const isTrackerReadPending = (source: PublishedPlanSource) =>
  isTrackerSource(source) && (source.state === 'refreshing' || source.state === 'retrying');

export const trackerRetryReason = (reason: PublishedPlanSource['reason']) =>
  reason === null || reason === 'refreshing' ? 'plan-read-unavailable' : reason;

const LINK_HOSTS: ReadonlySet<string> = new Set(['github.com', 'linear.app']);
const sessionsReasons: readonly unknown[] = ['none-found', 'cannot-match', 'not-checked'];

/** A tracker link the page may open, or null. The server rebuilds every link from validated
    parts; this check holds the same host rule on its own: https, exactly github.com or
    linear.app, no user, password, port, query or fragment, and nothing the URL parser would
    rewrite. */
export function trackerLink(value: unknown): string | null {
  if (typeof value !== 'string' || value.length > 512) return null;
  let url: URL;
  try {
    url = new URL(value);
  } catch {
    return null;
  }
  const exact =
    url.href === value &&
    url.protocol === 'https:' &&
    LINK_HOSTS.has(url.hostname) &&
    !url.username &&
    !url.password &&
    !url.port &&
    !url.search &&
    !url.hash;
  return exact ? value : null;
}

/* A bad link or reason becomes null: the row it sits on still shows, as plain text. */
const withLink = (item: unknown) =>
  isRecord(item) ? { ...item, link: trackerLink(item['link']) } : item;

function optionalField(row: Fields, key: string, valid: (value: unknown) => boolean) {
  if (key in row && !valid(row[key])) delete row[key];
}

function validSteps(steps: unknown, lanes: unknown) {
  if (!texts(lanes)) return false;
  const unplaced = new Set(lanes);
  const numbers = new Set<number>();
  const placed = completeList(steps, (step) => {
    const { n, name, doneWhen, items } = step;
    if (
      !stepNumber(n) ||
      numbers.has(n) ||
      numbers.has(0) ||
      (n === 0 && numbers.size === 0) ||
      !text(name) ||
      !textOrNull(doneWhen) ||
      !texts(items)
    )
      return false;
    numbers.add(n);
    return items.every((id) => unplaced.delete(id));
  });
  return placed && (numbers.size === 0 || unplaced.size === 0);
}

function withGoalFields(item: unknown) {
  if (!isRecord(item)) return item;
  const goal = { ...item };
  optionalField(goal, 'itemCap', itemCap);
  const steps = goal['steps'];
  optionalField(
    goal,
    'stepsReason',
    (value) =>
      value === 'unverified' ||
      (value === 'no-steps' && Array.isArray(steps) && steps.length === 0),
  );
  if ('steps' in goal && !validSteps(steps, goal['lanes'])) {
    goal['steps'] = [];
    goal['stepsReason'] = 'unverified';
  }
  return goal;
}

function withSourceFields(item: unknown) {
  if (!isRecord(item)) return item;
  const source: Fields = { ...item, link: trackerLink(item['link']) };
  optionalField(
    source,
    'itemCap',
    (value) =>
      (source['state'] === 'ok' || source['state'] === 'empty') &&
      text(source['kind']) &&
      isTrackerSource({ kind: source['kind'] }) &&
      itemCap(value),
  );
  return source;
}

function withSessionFields(item: unknown) {
  if (!isRecord(item)) return item;
  const session = { ...item };
  optionalField(session, 'linkedBy', text);
  return session;
}

function withAskFields(item: unknown) {
  if (!isRecord(item)) return item;
  const ask = { ...item };
  optionalField(
    ask,
    'kind',
    (kind) => kind === 'decision' || kind === 'review' || kind === 'reply',
  );
  optionalField(ask, 'itemId', text);
  return ask;
}

const mapList = (value: unknown, row: (item: unknown) => unknown) =>
  Array.isArray(value) ? value.map(row) : value;

function withLaneFields(item: unknown) {
  if (!isRecord(item)) return item;
  const lane: Fields = {
    ...item,
    link: trackerLink(item['link']),
    sessionsReason: sessionsReasons.includes(item['sessionsReason'])
      ? item['sessionsReason']
      : null,
    sessions: mapList(item['sessions'], withSessionFields),
  };
  optionalField(lane, 'waitsOn', texts);
  optionalField(lane, 'waitsOnOmitted', stepNumber);
  optionalField(
    lane,
    'planFile',
    (value) =>
      isRecord(value) &&
      typeof value['href'] === 'string' &&
      trackerLink(value['href']) !== null &&
      /^https:\/\/github\.com\/[^/]+\/[^/]+\/blob\/[^/]+\/.+/.test(value['href']),
  );
  optionalField(lane, 'summary', textOrNull);
  optionalField(lane, 'checklist', (value) =>
    completeList(value, (entry) => text(entry['text']) && typeof entry['checked'] === 'boolean'),
  );
  if (Array.isArray(lane['checklist'])) {
    const entries = lane['checklist'] as NonNullable<ReadyPlan['lanes'][number]['checklist']>;
    lane['checklist'] = entries.flatMap((entry) => {
      const readable = entry.text.replace(/[\p{Cc}\u202A-\u202E\u2066-\u2069]/gu, '');
      return readable.trim() ? [{ ...entry, text: readable }] : [];
    });
  }
  optionalField(lane, 'reason', textOrNull);
  optionalField(lane, 'step', stepNumber);
  return lane;
}

function cleanUpdate(update: unknown) {
  if (!isRecord(update)) return update;
  const goals = update['goals'];
  const lanes = update['lanes'];
  return {
    ...update,
    goals: isRecord(goals) ? { ...goals, upsert: mapList(goals['upsert'], withGoalFields) } : goals,
    lanes: isRecord(lanes) ? { ...lanes, upsert: mapList(lanes['upsert'], withLaneFields) } : lanes,
    sources: mapList(update['sources'], withSourceFields),
  };
}

function cleanRows(body: Fields): Fields {
  const read = body['trackerRead'];
  return {
    ...body,
    ...('unreadSessionStores' in body
      ? {
          unreadSessionStores: Array.isArray(body['unreadSessionStores'])
            ? [...new Set(body['unreadSessionStores'].filter(sessionStoreKey))]
            : [],
        }
      : {}),
    goals: mapList(body['goals'], withGoalFields),
    lanes: mapList(body['lanes'], withLaneFields),
    asks: mapList(body['asks'], withAskFields),
    sources: mapList(body['sources'], withSourceFields),
    trackerAsks: mapList(body['trackerAsks'], (ask) => withAskFields(withLink(ask))),
    trackerRead: isRecord(read)
      ? {
          ...read,
          localGoals: mapList(read['localGoals'], withGoalFields),
          localLanes: mapList(read['localLanes'], withLaneFields),
          ...(read['localSources'] === undefined
            ? {}
            : { localSources: mapList(read['localSources'], withSourceFields) }),
          ...(read['updates'] === undefined
            ? {}
            : { updates: mapList(read['updates'], cleanUpdate) }),
        }
      : read,
  };
}

const trackerAsk = (item: Fields) =>
  text(item['title']) &&
  (item['linkHost'] === 'github.com' || item['linkHost'] === 'linear.app') &&
  text(item['source']) &&
  text(item['lane']) &&
  texts(item['goals']);

const freshness = (value: unknown): value is number =>
  typeof value === 'number' && Number.isInteger(value) && value >= 0 && value <= 30_000;

function applyRowChanges<Row extends { readonly id: string }>(
  rows: readonly Row[],
  changes: PlanRowChanges<Row>,
): readonly Row[] {
  const removed = new Set(changes.remove);
  const replacements = new Map<string, Row[]>();
  for (const row of changes.upsert) {
    const group = replacements.get(row.id);
    if (group) group.push(row);
    else replacements.set(row.id, [row]);
  }
  const replaced = new Set(replacements.keys());
  const kept = rows.flatMap((row) => {
    if (removed.has(row.id)) return [];
    if (!replaced.has(row.id)) return [row];
    const next = replacements.get(row.id) ?? [];
    replacements.delete(row.id);
    return next;
  });
  return [...kept, ...[...replacements.values()].flat()];
}

function withPublishedStepItems(
  goals: ReadyPlan['goals'],
  lanes: ReadyPlan['lanes'],
): ReadyPlan['goals'] {
  if (!goals.some((goal) => goal.steps?.length)) return goals;
  const published = new Set(lanes.map((lane) => lane.id));
  return goals.map((goal) =>
    goal.steps?.length && !goal.lanes.every((id) => published.has(id))
      ? { ...goal, steps: [], stepsReason: 'unverified' }
      : goal,
  );
}

function expireTrackerRead(plan: ReadyPlan, elapsed: number): ReadyPlan {
  let current = plan;
  while (current.trackerRead && current.trackerRead.freshForMs <= elapsed) {
    const read = current.trackerRead;
    const [update, ...updates] = read.updates ?? [];
    if (!update) {
      return {
        ...current,
        goals: withPublishedStepItems(read.localGoals, read.localLanes),
        lanes: read.localLanes,
        sources:
          read.localSources ??
          current.sources.map((source) => {
            if (!isTrackerSource(source) || (source.state !== 'ok' && source.state !== 'empty')) {
              return source;
            }
            const { itemCap: _cap, ...expired } = source;
            return { ...expired, state: 'expired', reason: 'expired' };
          }),
        trackerRead: null,
      };
    }
    const lanes = applyRowChanges(current.lanes, update.lanes);
    current = {
      ...current,
      goals: withPublishedStepItems(applyRowChanges(current.goals, update.goals), lanes),
      lanes,
      sources: update.sources,
      trackerRead: { ...read, freshForMs: update.freshForMs, updates },
    };
  }
  return current;
}

export function expirePlanReadings(plan: ReadyPlan, elapsed: number): ReadyPlan {
  const current = expireTrackerRead(plan, elapsed);
  if (current.trackerAsksFreshForMs !== null && current.trackerAsksFreshForMs <= elapsed) {
    return { ...current, trackerAsks: null, trackerAsksFreshForMs: null };
  }
  if (current === plan || current.trackerAsks === null) return current;
  return {
    ...current,
    trackerAsks: current.trackerAsks.map((ask) => ({
      ...ask,
      goals: ask.goals.filter((id) =>
        current.goals.some((goal) => goal.id === id && goal.lanes.includes(ask.lane)),
      ),
    })),
  };
}

export function failTrackerRead(plan: ReadyPlan): ReadyPlan {
  const local = expirePlanReadings(plan, Infinity);
  if (!local.sources.some(isTrackerReadPending)) {
    return local;
  }
  return {
    ...local,
    sources: local.sources.map((source) =>
      isTrackerReadPending(source)
        ? {
            ...source,
            state: 'refused',
            reason:
              source.state === 'retrying'
                ? trackerRetryReason(source.reason)
                : 'plan-read-unavailable',
          }
        : source,
    ),
  };
}

function rowChanges(value: unknown, check: (item: Fields) => boolean) {
  return isRecord(value) && texts(value['remove']) && completeList(value['upsert'], check);
}

function validUpdates(updates: unknown, initial: number): boolean {
  if (updates === undefined) return true;
  if (!Array.isArray(updates) || updates.length > 31) return false;
  let previous = initial;
  for (const update of updates) {
    if (
      !isRecord(update) ||
      !freshness(update['freshForMs']) ||
      update['freshForMs'] < previous ||
      !rowChanges(update['goals'], ITEM_CHECKS.goals) ||
      !rowChanges(update['lanes'], ITEM_CHECKS.lanes) ||
      !completeList(update['sources'], ITEM_CHECKS.sources)
    )
      return false;
    previous = update['freshForMs'];
  }
  return true;
}

/** The reply as the page may read it, or null when it is not a usable plan reply. */
export function usablePlan(reply: unknown): ConfiguredPlan | null {
  if (!isRecord(reply)) return null;
  if (reply['state'] === 'refused') return text(reply['reason']) ? (reply as RefusedPlan) : null;
  if (reply['state'] !== 'ready' || !text(reply['limits'])) return null;
  const body = cleanRows(reply);
  const lists = Object.entries(ITEM_CHECKS);
  if (!lists.every(([list]) => Array.isArray(body[list]))) return null;
  const trackerRead = body['trackerRead'];
  if (trackerRead !== null) {
    if (
      !isRecord(trackerRead) ||
      !freshness(trackerRead['freshForMs']) ||
      !completeList(trackerRead['localGoals'], ITEM_CHECKS.goals) ||
      !completeList(trackerRead['localLanes'], ITEM_CHECKS.lanes) ||
      (trackerRead['localSources'] !== undefined &&
        !completeList(trackerRead['localSources'], ITEM_CHECKS.sources)) ||
      !validUpdates(trackerRead['updates'], trackerRead['freshForMs']) ||
      !completeList(body['goals'], ITEM_CHECKS.goals) ||
      !completeList(body['lanes'], ITEM_CHECKS.lanes) ||
      !completeList(body['sources'], ITEM_CHECKS.sources)
    )
      return null;
  } else if (
    (body['sources'] as unknown[]).some(
      (source) =>
        isRecord(source) &&
        typeof source['kind'] === 'string' &&
        isTrackerSource({ kind: source['kind'] }) &&
        (source['state'] === 'ok' || source['state'] === 'empty'),
    )
  )
    return null;
  const kept = lists.map(([list, check]) => [
    list,
    (body[list] as readonly unknown[]).filter((item) => isRecord(item) && check(item)),
  ]);
  const trackerAsksEnabled = body['trackerAsksEnabled'] === true;
  const askFreshness = body['trackerAsksFreshForMs'];
  const trackerAsks =
    trackerAsksEnabled &&
    trackerRead !== null &&
    freshness(askFreshness) &&
    completeList(body['trackerAsks'], trackerAsk)
      ? body['trackerAsks']
      : null;
  const plan = {
    ...body,
    ...Object.fromEntries(kept),
    trackerAsksEnabled,
    trackerAsks,
    trackerAsksFreshForMs: trackerAsks === null ? null : askFreshness,
  } as unknown as ReadyPlan;
  const read = plan.trackerRead;
  return {
    ...plan,
    goals: withPublishedStepItems(plan.goals, plan.lanes),
    trackerRead: read && {
      ...read,
      localGoals: withPublishedStepItems(read.localGoals, read.localLanes),
    },
  };
}
