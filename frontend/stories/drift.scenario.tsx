import { useEffect, useState } from 'react';
import { contextKey } from '../src/api/identity';
import type { ContextEntry } from '../src/store/board';
import { App } from '../src/App';
import { createShell } from '../src/shell/createShell';
import { createRouter } from '../src/router/router';
import { fakeRouterEnvironment } from '../src/router/testing';
import { createFakeClock, createFakeEnvironment } from '../src/transport/testing';
import { fakeBackend } from '../test/storage_backends';

/* One whole page over a scripted backend, for the stories that hold the Intent and drift card by stage, by
   harness and by route. The real provider, router and Drift card run; only the network is a double, and a
   path nobody scripted answers `{}`, so a request nobody meant to make cannot reach a model or a session.
   Not a story file, so Storybook lists nothing from it and the route-reason guard can import its table. */

export type Harness =
  'claude' | 'pi' | 'omp' | 'codex' | 'antigravity' | 'gemini' | 'kimi' | 'qwen';

/* A route as the server publishes it (`reading_route.Route`), so a story edits only what it is about. */
export interface RouteFields {
  readonly provider: string;
  readonly label: string;
  readonly reason: string;
  readonly note: string;
  readonly fallback: boolean;
}

export function routeOf(harness: string, fields: RouteFields): Record<string, unknown> {
  const reads = fields.provider !== '';
  const claude = fields.provider === 'claude';
  const parts = reads
    ? [
        fields.note,
        `This sends the session to ${fields.label}.`,
        'Your saved words.',
        ...(harness === 'claude' ? ['The agent messages and tool output are included.'] : []),
      ]
    : [];
  return {
    harness,
    provider: fields.provider,
    label: fields.label,
    vendor: '',
    model: reads ? 'm' : '',
    reason: fields.reason,
    note: fields.note,
    disclosure: parts.join(' '),
    disclosure_parts: parts,
    fallback: fields.fallback,
    destination: claude ? 'api' : '',
    tool_output: claude ? 'Tool output goes to the api.' : '',
    words_destination: reads ? 'api' : '',
    ci_read: 'on',
    ...(reads ? { consent_token: 'a'.repeat(64) } : {}),
  };
}

/* Every harness has a reader on a healthy machine: Claude Code reads its own, Codex reads its own, and Pi, OMP
   and Antigravity have no producer of their own, so Codex reads them. */
export function healthyRoute(harness: Harness): Record<string, unknown> {
  if (harness === 'claude') {
    return routeOf(harness, {
      provider: 'claude',
      label: 'Claude Code',
      reason: 'own-harness',
      note: "This session's own harness reads it.",
      fallback: false,
    });
  }
  return harness === 'codex'
    ? routeOf(harness, {
        provider: 'codex',
        label: 'Codex',
        reason: 'own-harness',
        note: "This session's own harness reads it.",
        fallback: false,
      })
    : routeOf(harness, {
        provider: 'codex',
        label: 'Codex',
        reason: 'no-own-producer',
        note: 'This harness has no reading producer of its own, so Codex reads this session.',
        fallback: false,
      });
}

export interface ReadingScenario {
  readonly receiptOnlyId?: string;
  readonly replies: readonly (Record<string, unknown> | null)[];
  readonly posts: Record<string, unknown>[];
  finish: (() => Promise<void>) | null;
}

export const readingScenario = (
  replies: readonly (Record<string, unknown> | null)[],
): ReadingScenario => ({ replies, posts: [], finish: null });

/* The Live monitor's lease as a server holds it: what `POST /api/live-monitor` answers with and the focused
   context publishes. A story changes `state` to be the server that ended it, and reads `posts` for what the page
   sent. */
export interface LeaseScenario {
  state: Record<string, unknown>;
  readonly posts: Record<string, unknown>[];
  /** Answer a start with this refusal instead of a lease. */
  refuse?: string;
  /** What a beat finds: the lease still held, or gone, as `state` then says. */
  beat?: 'held' | 'gone';
  /** The state the server holds after the reader answers its question. */
  onConfirm?: (answer: string) => Record<string, unknown>;
  /** Leave a start unanswered until `release` is called, as a slow server leaves it. */
  hold?: boolean;
  release?: () => void;
}

export const leaseState = (over: Record<string, unknown> = {}): Record<string, unknown> => ({
  on: true,
  started_at: 1000,
  banner_due_at: 2200,
  deadline: 2800,
  confirm_by: null,
  visible: true,
  last_end: null,
  level: null,
  label: 'Live monitor · Haiku',
  model: 'claude-haiku-5-5',
  destination: 'api.anthropic.com',
  disclosure:
    "Sends to api.anthropic.com through your Claude Code, to Haiku, about once a minute while Live monitor is on and you are viewing this session: your saved goal, and your recent messages, the agent's replies, the commands of tests and builds with their result, every other command's line with its exit status, and the paths of files written. Recent turns are sent again in later checks, and again each time Live monitor is turned off and on. Everything is redacted first. No file or tool output is sent. Pause all AI use stops it. It turns itself off after a while unless you say you still want it.",
  interval_sec: 60,
  now: 1100,
  ...over,
});

export const leaseScenario = (state: Record<string, unknown> = leaseState()): LeaseScenario => ({
  state,
  posts: [],
});

/* The goal check as the board holds it: what `GET /api/auto-steer` publishes. `answer` is the server's reply to
   one press, and the state it returns is what every later read finds. */
export interface GoalCheckScenario {
  state: Record<string, unknown>;
  readonly posts: Record<string, unknown>[];
  gets?: number;
  /** Hold a read's answer until this settles. The state it carries is the one it began with. */
  slowRead?: Promise<void>;
  /** Hold a press's answer until this settles, as a board with a long history does. */
  slowPost?: Promise<void> | undefined;
  readonly answer?: (
    asked: Record<string, unknown>,
    state: Record<string, unknown>,
  ) => {
    readonly reason?: string;
    readonly state?: Record<string, unknown>;
    readonly status?: number;
  };
}

export interface Scenario {
  readonly goalCheck?: GoalCheckScenario;
  readonly longHistory?: {
    readonly value: unknown;
    gets: number;
    readonly posts: Record<string, unknown>[];
    readonly discard: { readonly body: unknown; readonly status: number };
  };
  readonly longPlan?: { readonly descriptor: unknown; gets: number };
  readonly goalAdoption?: {
    readonly posts: Record<string, unknown>[];
    readonly refreshedPlan: unknown;
  };
  readonly reading?: ReadingScenario;
  /** A delayed permission reply, with a newer board arriving before it and a failed follow-up read. */
  readonly permissionReply?: {
    readonly body: Record<string, unknown> | null;
    readonly posts: Record<string, unknown>[];
    readonly status?: number;
    boardReading?: Record<string, unknown>;
    boardRevision?: string;
    failRefresh?: boolean;
    release?: () => void;
  };
  /** The Live monitor's lease, for a story about the switch, its level, its notes or its question. */
  readonly lease?: LeaseScenario;
  /** Filled in on mount: the tab, which a story hides and shows as a reader's browser does. */
  readonly tab?: { hide?: () => void; show?: () => void };
  /** Filled in on mount: the fake clock, which a story moves to beat the lease or run out its question. */
  readonly clock?: { advance?: (ms: number) => void };

  readonly harness?: Harness;
  /** What the board publishes for this session, over the saved intent below. */
  readonly session?: Record<string, unknown>;
  /** A session with no saved words: the first prompt is drafted into the goal box and nothing is stored. */
  readonly unsaved?: boolean;
  readonly initialView?: 'attention' | 'sessions' | 'projects';
  /** A clipboard that takes every write, so Copy's answer is the page's and not the browser's permission. */
  readonly clipboard?: boolean;
  readonly payload?: Record<string, unknown>;
  /** Other sessions the board publishes after this one, for a story about the Project card's counts. */
  readonly others?: readonly Record<string, unknown>[];
  readonly facts?: readonly unknown[];
  readonly recordPage?: (before: string | null) => unknown;
  readonly work?: Record<string, unknown>;
  /** The route for this harness, where a story is about a machine that is not the healthy one. */
  readonly route?: Record<string, unknown>;
  /** Every `POST /api/reading` body that set the GitHub read, for a story about its page switch. */
  readonly ciPosts?: Record<string, unknown>[];
  /** Whether `POST /api/annotate` keeps a Not accurate mark, as the store does, so the next board carries it. */
  readonly keepsMarks?: boolean;
  /** What `POST /api/correction` answers, as `correction.compose` would for this session. */
  readonly correction?: Record<string, unknown>;
  readonly copyRegistration?: Record<string, unknown>;
  /** The words `POST /api/direction` opens each direction as, for a story about what a quote shows. */
  readonly directionText?: string;
  /** Every `POST /api/correction` body the page sent, for a story about what the request carries. */
  readonly correctionPosts?: Record<string, unknown>[];
  /** Answers `POST /api/reading` with the refusal and
      publishes `after` on every board read from then on, as the server would once it has noticed. */
  readonly readingRefusal?: {
    readonly status: 400 | 409 | 503;
    readonly body: Record<string, unknown>;
    readonly after?: Record<string, unknown>;
    posts: number;
  };
  /** Filled in on mount: the browser's Back, which a story cannot press through the page's own links. */
  readonly nav?: { back?: () => void; go?: (fragment: string) => void };
  /** Filled in on mount: one more board read, over the scenario as the story has since changed it. */
  readonly board?: {
    refresh?: () => Promise<void>;
    focusedReply?: (reply: Response) => Promise<Response>;
    focused?: () => ContextEntry | undefined;
  };
}

export const fact = (
  id: string,
  at: number,
  extra: Record<string, unknown> = {},
  harness: string = 'claude',
) => ({
  fact_id: id,
  type: 'tool_report',
  by: 'agent',
  summary: `Entry ${id}`,
  at,
  source_session: { harness, sid: 's1' },
  evidence: { source: 'transcript', confidence: 'exact' },
  ...extra,
});

/* Two different commands, so a later pass of one does not stand over the failure of the other. */
export const failedCheck = (id: string, at: number, harness = 'claude') =>
  fact(
    id,
    at,
    { subject: 'check', result: 'failed', result_source: 'failed flag', summary: 'pytest -q' },
    harness,
  );
export const passedCheck = (id: string, at: number, harness = 'claude') =>
  fact(
    id,
    at,
    { subject: 'check', result: 'passed', result_source: 'passed flag', summary: 'ruff check .' },
    harness,
  );
export const written = (id: string, at: number, path: string, harness = 'claude') =>
  fact(id, at, { subject: 'write', summary: path }, harness);

/* The saved words every stage but the first reads against. */
const SAVED = {
  annotation_goal: 'Ship the queue',
  annotation_line_1: 'Tests pass',
  annotation_revision: 3,
  annotation_revision_count: 1,
  annotation_at: 990,
  annotation_goal_saved_at: 990,
  annotation_window_start: 100,
};

/* What the server publishes on every row while annotations are on (`reading_ledger.press_eligibility`). Each story
   mounts a running session, which every harness may be read while it runs, so the press is open and a story
   that asserts Analyze is asserting what the server would let the reader press. A withheld press is the
   board's own refusal and is not what these stories are about. */
const ELIGIBLE = { ok: true, reason: null, until: null, sentence: null };

const POLICY = {
  consent: true,
  off: false,
  reason: '',
  providers: { claude: true, codex: true },
  words: { claude: true, codex: true },
  tool_output: { claude: ['api'] },
  used: 1,
  limit: 100,
};

/* A story's recorders are shared with its play function, so each mount empties them before the fake
   server writes. Kept outside the component, where Biome's React Compiler rule would read this as
   mutating a prop during render. */
function resetRecorders(scenario: Scenario): void {
  scenario.ciPosts?.splice(0);
  scenario.goalCheck?.posts.splice(0);
  if (scenario.reading) scenario.reading.posts.length = 0;
  if (scenario.longPlan) scenario.longPlan.gets = 0;
  if (scenario.goalAdoption) scenario.goalAdoption.posts.length = 0;
  if (scenario.longHistory) {
    scenario.longHistory.gets = 0;
    scenario.longHistory.posts.length = 0;
  }
  if (scenario.readingRefusal) scenario.readingRefusal.posts = 0;
}

/* Hands a story the controls it asked for: the ones its scenario carries a slot for. */
function bindControls(
  scenario: Scenario,
  controls: {
    readonly advance: (ms: number) => void;
    readonly hide: () => void;
    readonly show: () => void;
    readonly back: () => void;
    readonly go: (fragment: string) => void;
    readonly refresh: () => Promise<void>;
    readonly focused: () => ContextEntry | undefined;
    readonly finish: () => Promise<void>;
  },
): void {
  if (scenario.clock) scenario.clock.advance = controls.advance;
  if (scenario.tab) {
    scenario.tab.hide = controls.hide;
    scenario.tab.show = controls.show;
  }
  if (scenario.nav) {
    scenario.nav.back = controls.back;
    scenario.nav.go = controls.go;
  }
  if (scenario.board) {
    scenario.board.refresh = controls.refresh;
    scenario.board.focused = controls.focused;
  }
  if (scenario.reading) scenario.reading.finish = controls.finish;
}

function DriftScenario({ scenario }: { readonly scenario: Scenario }) {
  const [shell] = useState(() => {
    const harness = scenario.harness ?? 'claude';
    const clock = createFakeClock();
    const history = fakeRouterEnvironment(
      scenario.initialView === 'attention'
        ? '#n=attention'
        : scenario.initialView === 'sessions'
          ? '#n=sessions'
          : scenario.initialView === 'projects'
            ? '#n=projects'
            : `#n=session:demo:${harness}:s1`,
    );
    const env = createFakeEnvironment({ clock });
    let generation = 1000;
    let marked: boolean | null = null;
    const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
    let job: Record<string, unknown> | null = null;
    /* The page's switch for the GitHub read: a server that holds it, and `flag-off` is the run's own flag,
       which a press cannot lift. */
    let ciRead = String(scenario.route?.['ci_read'] ?? 'on');
    const ciPosts = scenario.ciPosts;
    resetRecorders(scenario);
    let reading = scenario.payload?.['reading'] ?? POLICY;
    let adoptedGoal: Record<string, unknown> | null = null;
    let afterRefusal: Record<string, unknown> = {};
    const shell = createShell({
      env,
      router: createRouter(history.env),
      provider: () => fakeBackend(),
      events: { addEventListener: () => undefined, removeEventListener: () => undefined },
      search: '',
      doc: null,
      reducedMotion: () => true,
      ...(scenario.clipboard ? { clipboard: () => ({ writeText: async () => undefined }) } : {}),
      fetch: async (url, init) => {
        if (url.startsWith('/api/reading-long-history')) {
          if (scenario.longHistory) scenario.longHistory.gets += 1;
          return json({ ok: true, long_history: scenario.longHistory?.value ?? null });
        }
        if (url.startsWith('/api/reading-long-discard')) {
          const fixture = scenario.longHistory;
          fixture?.posts.push(JSON.parse(String(init?.body ?? '{}')) as Record<string, unknown>);
          return new Response(JSON.stringify(fixture?.discard.body ?? { ok: false }), {
            status: fixture?.discard.status ?? 503,
          });
        }
        if (url.startsWith('/api/reading-long-plan')) {
          if (scenario.longPlan) scenario.longPlan.gets += 1;
          return json({
            ok: true,
            long_plan: adoptedGoal
              ? scenario.goalAdoption?.refreshedPlan
              : (scenario.longPlan?.descriptor ?? null),
          });
        }
        if (scenario.goalAdoption && url.startsWith('/api/annotate')) {
          const body = JSON.parse(String(init?.body ?? '{}')) as Record<string, unknown>;
          scenario.goalAdoption.posts.push(body);
          adoptedGoal = {
            annotation_goal: body['expected_prompt'],
            annotation_goal_source: body['adopt'],
            annotation_goal_source_at: body['expected_prompt_at'],
            annotation_revision: 4,
          };
          return json({
            ok: true,
            persisted: true,
            outcome: 'stored',
            revision: 4,
            saved_revision: 4,
          });
        }
        if (
          url.startsWith('/api/reading') &&
          scenario.readingRefusal &&
          (!scenario.reading || scenario.reading.posts.length >= scenario.reading.replies.length)
        ) {
          scenario.readingRefusal.posts += 1;
          afterRefusal = scenario.readingRefusal.after ?? {};
          return json(scenario.readingRefusal.body, scenario.readingRefusal.status);
        }
        if (url.startsWith('/api/reading') && ciPosts) {
          const body = JSON.parse(String(init?.body ?? '{}')) as Record<string, unknown>;
          if (typeof body['ci_read'] === 'string') {
            ciPosts.push(body);
            if (ciRead !== 'flag-off') ciRead = body['ci_read'];
            return json({ ok: true, ci_read: ciRead });
          }
        }
        if (url.startsWith('/api/reading') && scenario.reading) {
          const body = JSON.parse(String(init?.body ?? '{}')) as Record<string, unknown>;
          const index = scenario.reading.posts.length;
          scenario.reading.posts.push(body);
          if (typeof body['unasked_grant'] === 'boolean') {
            if (scenario.permissionReply) {
              const permission = scenario.permissionReply;
              permission.posts.push(body);
              return new Promise<Response>((resolve) => {
                permission.release = () => resolve(json(permission.body, permission.status ?? 200));
              });
            }
            reading = {
              ...POLICY,
              words: { codex: body['unasked_grant'] },
              rebind: {},
              dormant: {},
            };
            return json({ ok: true, produced: false, reading });
          }
          if (body['consent'] === 'off') {
            reading = { consent: false, off: true, reason: 'model-calls-paused' };
            return json({ ok: true, reading });
          }
          reading = POLICY;
          if (body['consent'] === 'on') return json({ ok: true, reading });
          const notice = scenario.reading.replies[index];
          const id = scenario.reading.receiptOnlyId;
          job =
            id === undefined
              ? { ...JOB, id: `notice-${index}`, ...(notice ? { notice } : {}) }
              : { ...JOB, id };
          return new Response(JSON.stringify({ ok: true, job, ...(notice ? { notice } : {}) }), {
            status: 202,
          });
        }
        if (scenario.goalCheck && url.startsWith('/api/auto-steer')) {
          const check = scenario.goalCheck;
          if (!init?.body) {
            check.gets = (check.gets ?? 0) + 1;
            const reply = json({ state: check.state });
            await check.slowRead;
            return reply;
          }
          const body = JSON.parse(String(init.body)) as Record<string, unknown>;
          check.posts.push(body);
          await check.slowPost;
          const { reason = '', state, status = 200 } = check.answer?.(body, check.state) ?? {};
          check.state = { ...check.state, ...state };
          return json({ ok: !reason, reason, state: check.state }, status);
        }
        /* A story that is not about the lease still turns the switch on, so the server it talks to holds the
           lease it is asked for. */
        if (!scenario.lease && url.startsWith('/api/live-monitor'))
          return json({ ok: true, reason: '', state: leaseState() });
        if (scenario.lease && url.startsWith('/api/live-monitor')) {
          const lease = scenario.lease;
          const body = JSON.parse(String(init?.body ?? '{}')) as Record<string, unknown>;
          lease.posts.push(body);
          if (body['action'] === 'start' && lease.hold)
            return new Promise<Response>((resolve) => {
              lease.release = () => resolve(json({ ok: true, reason: '', state: lease.state }));
            });
          if (body['action'] === 'start' && lease.refuse)
            return json({ ok: false, reason: lease.refuse, state: { ...lease.state, on: false } });
          if (body['action'] === 'confirm' && lease.onConfirm)
            lease.state = lease.onConfirm(String(body['answer']));
          if (body['action'] === 'beat' && lease.beat === 'gone')
            return json({ ok: false, reason: 'not-monitoring', state: lease.state });
          return json({ ok: true, reason: '', state: lease.state });
        }
        if (scenario.keepsMarks && url.startsWith('/api/annotate')) {
          const body = JSON.parse(String(init?.body ?? '{}')) as Record<string, unknown>;
          if (typeof body['not_accurate'] === 'boolean') {
            marked = body['not_accurate'];
            return json({ ok: true, outcome: 'stored', persisted: true });
          }
        }
        if (scenario.directionText !== undefined && url.startsWith('/api/direction')) {
          const body = JSON.parse(String(init?.body ?? '{}')) as Record<string, unknown>;
          const opened = { ok: true, text: scenario.directionText, clipped: false };
          return json(
            Array.isArray(body['fact_ids'])
              ? { ok: true, results: body['fact_ids'].map(() => opened) }
              : opened,
          );
        }
        if (scenario.correction && url.startsWith('/api/correction/copied'))
          return json(scenario.copyRegistration ?? { ok: true });
        if (scenario.correction && url.startsWith('/api/correction')) {
          scenario.correctionPosts?.push(
            JSON.parse(String(init?.body ?? '{}')) as Record<string, unknown>,
          );
          return json(scenario.correction);
        }
        if (url.startsWith('/api/data') && scenario.permissionReply?.failRefresh)
          return new Response('{}', { status: 503 });
        if (url.startsWith('/api/data')) {
          const response = json({
            generated: generation++,
            annotate: true,
            annotate_cap: 240,
            annotate_goal_cap: 1000,
            reading_check: 'passed',
            reading_routes: {
              [harness]: { ...(scenario.route ?? healthyRoute(harness)), ci_read: ciRead },
            },
            ...(scenario.payload ?? {}),
            ...afterRefusal,
            reading: scenario.permissionReply?.boardReading ?? reading,
            ...(job ? { reading_jobs: { [`${harness}:s1`]: job } } : {}),
            sessions: [
              {
                harness,
                sid: 's1',
                project: 'demo',
                project_key: '/demo',
                title: 'Synthetic session',
                state: 'working',
                first_prompt: 'Ship the queue worker',
                first_prompt_at: 100,
                reading_eligibility: ELIGIBLE,
                ...(scenario.unsaved ? {} : SAVED),
                ...(scenario.session ?? {}),
                ...(adoptedGoal ?? {}),
                ...(marked === null ? {} : { annotation_not_accurate: marked }),
              },
              ...(scenario.others ?? []),
            ],
          });
          response.headers.set('X-Compass-Revision', scenario.permissionReply?.boardRevision ?? '');
          return response;
        }
        if (url.startsWith('/api/project-context')) {
          const reply = json({
            semantic: { facts: scenario.facts ?? [] },
            sources: {
              work: {
                tool_reports: [],
                ...(scenario.lease ? { live_monitor: scenario.lease.state } : {}),
                ...(scenario.work ?? {}),
              },
            },
          });
          if (scenario.board?.focusedReply && url.includes('&session='))
            return scenario.board.focusedReply(reply);
          return reply;
        }
        if (url.startsWith('/api/session-record'))
          return json(
            scenario.recordPage?.(new URL(url, 'http://127.0.0.1').searchParams.get('before')) ?? {
              state: 'ok',
              entries: [],
              next: null,
              reached_start: true,
            },
          );
        if (url.startsWith('/api/annotations'))
          return json({ annotations: [], intent_revision: 'r1' });
        return json({});
      },
    });
    bindControls(scenario, {
      focused: () =>
        shell.runtime.store.getSnapshot().contexts.get(contextKey('/demo', { harness, sid: 's1' })),
      advance: (ms) => clock.advance(ms),
      hide: () => env.fireHidden(),
      show: () => env.fireVisible(),
      back: () => {
        history.back();
        history.flush();
      },
      go: (fragment) => {
        history.type(fragment);
        history.flush();
      },
      refresh: async () => {
        await shell.runtime.refresh({ manual: true });
      },
      finish: async () => {
        job = null;
        await shell.runtime.refresh({ manual: true });
      },
    });
    return shell;
  });
  useEffect(
    () => () => {
      shell.runtime.dispose();
      shell.display.dispose();
    },
    [shell],
  );
  return <App shell={shell} />;
}

export { DriftScenario };

/* A stored reading of `Ship the queue`: the goal departs on a failed check, the one outcome line is
   consistent on a passing one. Read at 1000 against revision 3. */
export const DEPARTURE_READING = {
  revision_read: 3,
  revision_read_at: 990,
  window_start: 100,
  read_at: 1000,
  evidence_through: 1000,
  goal_source: 'typed',
  scope: 'last-turn',
  scope_text: 'Read up to its last turn.',
  stamp: 'model · m',
  cutoff: 'Evidence read to its end.',
  coverage: {
    tail_truncated: false,
    tail_start: null,
    unlisted: 0,
    unread_checks: 0,
    goal_source: 'typed',
  },
  criteria: {
    goal: {
      result: 'departure',
      cites: ['c1'],
      detail: 'It stopped running the tests.',
      clause: 'Ship the queue',
    },
    line_1: {
      result: 'consistent with the evidence read',
      cites: ['c2'],
      detail: '',
      clause: 'Tests pass',
    },
  },
};

export const STORED_READING = {
  annotation_assessment: DEPARTURE_READING,
  annotation_reading_count: 1,
};

/* A running reading as `reading_slot.published_jobs` publishes it: the three phases in the order they happen, worded
   by `reading_slot.PHASE_TEXT` with the receiver's label filled in. `drift.reasons.test.ts` reads both from the
   producer, so a reworded or renamed phase fails there before a story passes over a step that is gone. */
export const JOB_STEPS = [
  { phase: 'preparing', text: 'Preparing what is sent' },
  { phase: 'waiting', text: 'Waiting for Claude Code' },
  { phase: 'checking', text: 'Checking the reply' },
];
export const JOB = {
  id: 'j1',
  phase: 'waiting',
  phase_at: 995,
  started_at: 990,
  provider: 'claude',
  cancelling: false,
  steps: JOB_STEPS,
};

/* The analysis level the server derives from the stored reading and publishes beside it
   (`focused_reading.analysis_levels`): it is the level the card draws over a result. */
export const analysisRow = (harness: Harness, level = 'high') => ({
  harness,
  sid: 's1',
  revision_read: 3,
  read_at: 1000,
  computed_at: 1000,
  level,
  reasons: ['failed-check'],
  cites: ['c1'],
});
