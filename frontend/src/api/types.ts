/* Types for the finite route set `http_api.py` serves. They describe what the
   client reads, not the whole payload: the parsed body is kept as the server
   sent it, so a field this file does not name is carried, never dropped.
   Optional means the server may omit the key, and `null` means it published an
   absent value. The two are not interchangeable. */

export interface SessionIdentity {
  readonly harness: string;
  readonly sid: string;
}

export interface PayloadSession {
  readonly harness: string;
  readonly sid: string;
  /** The display id, never an action identity. */
  readonly session?: string;
  readonly project?: string;
  readonly project_key?: string;
  readonly project_name?: string;
  /** The linked worktree's directory name; null for a main checkout. */
  readonly worktree?: string | null;
  readonly state?: string;
  readonly state_detail?: string;
  readonly active?: boolean;
  readonly focusable?: boolean;
  readonly provider?: string | null;
  readonly model?: string | null;
  readonly title?: string | null;
  readonly started_at?: number | null;
  readonly ended_at?: number | null;
  readonly finished_at?: number | null;
  readonly last_activity?: number;
  readonly source_gaps?: readonly unknown[];
  readonly annotation_revision?: number | null;
  readonly annotation_revision_count?: number;
}

export interface PayloadAsk {
  readonly id: string;
  readonly harness: string;
  readonly session_id: string;
  readonly project: string;
  readonly question: string;
  readonly options: readonly string[];
  /* The question's length before Compass shortened it; null when it was not. */
  readonly question_sent_chars?: number | null;
  /* How many options past the most a card offers were not shown. */
  readonly dropped_options?: number;
  readonly age_sec: number;
}

export interface PayloadHarness {
  readonly next_step?: string;
  readonly key: string;
  readonly label?: string;
  /** Whether the harness's store was found at all, which is not whether it holds sessions. */
  readonly discovered?: boolean;
  readonly error?: string;
  readonly reports_rate?: boolean;
  readonly reports_needs_input?: boolean;
}

export interface PayloadData {
  readonly update_check?: { readonly version: string; readonly checked_at: number } | null;
  readonly generated?: number;
  readonly build?: string;
  readonly show_all?: boolean;
  readonly sessions?: readonly PayloadSession[];
  readonly asks?: readonly PayloadAsk[];
  readonly harnesses?: readonly PayloadHarness[];
  readonly ask?: boolean;
  readonly dismiss?: boolean;
  readonly annotate?: boolean;
  readonly usage_fetch?: boolean;
  readonly native_notify?: string;
  readonly ci_read?: 'on' | 'off' | 'flag-off';
  readonly reading?: {
    readonly pause_id?: string;
    readonly pause_pending?: string;
    readonly consent?: boolean;
    readonly off?: boolean;
    readonly reason?: string;
  };
  readonly summaries?: unknown;
  readonly reading_jobs?: unknown;
  readonly reading_routes?: unknown;
}

export interface ModelNoticeRecord {
  readonly kind: string;
  readonly provider: string;
  readonly destination: string;
  readonly content: number;
  readonly tool_output: string;
  readonly at: number;
}

export interface ObserverModelOffer {
  readonly notice?: ModelNoticeRecord;
  readonly enabled?: boolean;
  readonly disclosure?: string;
}

export interface ProjectContext {
  readonly semantic?: { readonly facts?: readonly SemanticFact[] };
  readonly codex_hold_versions?: Readonly<Record<string, string | null>>;
  readonly prompt_hold_version?: string | null;
  readonly observer_model?: ObserverModelOffer;
  readonly observers?: readonly {
    readonly harness: string;
    readonly sid: string;
    readonly goal?: string;
    readonly model?: { readonly status?: string };
  }[];
  readonly prompt_choices?: readonly {
    readonly fact_id: string;
    readonly text: string;
    readonly at?: number;
    readonly cut?: boolean;
  }[];
}

export interface SemanticFact {
  readonly fact_id: string;
  readonly at: number;
  readonly type: string;
  readonly source_session: SessionIdentity;
  readonly [field: string]: unknown;
}

export interface SessionRecord {
  readonly session: SessionIdentity;
  readonly hold_version?: string | null;
  readonly entries: readonly SemanticFact[];
  readonly state: 'ok' | 'stale' | 'unsupported' | 'unavailable';
  readonly next: string | null;
  readonly reached_start: boolean;
  readonly bound: 'bytes' | 'time' | null;
  readonly scanned_bytes: number;
  readonly kinds: readonly ('user_message' | 'agent_message')[];
}

export interface AnnotationsBody {
  readonly annotations?: readonly unknown[];
  readonly intent_revision?: string;
}

export interface InteractionOrigin {
  readonly state?: 'registered' | 'unavailable' | string;
}

export type AnnotateOutcome =
  'stored' | 'unchanged' | 'refused' | 'unwritable' | 'untrusted' | 'unreadable';

export type AnnotateRefusal =
  | {
      readonly code: 'line_too_long';
      readonly line: number;
      readonly length: number;
      readonly cap: number;
    }
  | { readonly code: 'too_many_lines'; readonly count: number; readonly max: number }
  | { readonly code: 'unreadable_revision'; readonly message: string }
  | { readonly code: 'unmatchable_session'; readonly message?: string }
  | { readonly code: 'stale_found_goal' };

export interface AnnotateReceipt {
  readonly reason?: AnnotateRefusal | null;
  readonly ok?: boolean;
  readonly outcome?: AnnotateOutcome | string;
  readonly persisted?: boolean;
  readonly revision?: number;
  readonly saved_revision?: number;
  readonly revision_count?: number;
  /** When the session's discard record was made, or null where none exists. */
  readonly discarded?: number | null;
  readonly withdrew?: boolean;
  /** What a discard did to the session's summary: `deleted`, `absent`, `stopped`, a refusal token, or `untouched`. */
  readonly summary?: string;
  /** How many revisions a discard took, counted under the store's lock; null on an arm that is not a discard. */
  readonly removed?: number | null;
}

export interface DirectionReceipt {
  readonly ok?: boolean;
  readonly hold_version?: string;
  readonly text?: string;
  readonly clipped?: boolean;
  readonly why?: string;
  readonly reason?: 'not_found' | 'out_of_reach' | 'changed' | 'unavailable';
}

export interface DirectionBatchReceipt {
  readonly results?: readonly DirectionReceipt[];
}

export interface CorrectionReceipt {
  readonly ok?: boolean;
  readonly parts?: unknown;
  readonly reason?: string;
  readonly why?: string;
}

export interface ReadingReceipt {
  readonly board_revision?: string;
  readonly notice?: ModelNoticeRecord;
  readonly ok?: boolean;
  readonly produced?: boolean;
  readonly reason?: string;
  readonly adoption_refused?: unknown;
  readonly job?: unknown;
}

/* `POST /api/goal/find`: what one "Find goal" press answers. `found` is the goal and the prompts it quotes, or
   null with `why` naming the closed reason none was shown. A refusal answers `reading`, the policy, as a
   reading's does. */
export interface GoalFindReceipt {
  readonly ok?: boolean;
  readonly produced?: boolean;
  readonly reason?: string;
  readonly why?: string;
  readonly found?: unknown;
  readonly route?: unknown;
  readonly reading?: unknown;
  readonly notice?: ModelNoticeRecord;
}

export interface ReadingCancelReceipt {
  readonly ok?: boolean;
  readonly cancelling?: boolean;
  readonly reason?: string;
}

export interface FocusReceipt {
  readonly focused?: boolean;
}

export interface TripwireReceipt {
  readonly ok?: boolean;
  readonly error?: string;
}

export interface AnswerReceipt {
  readonly answered?: boolean;
}

export interface DismissReceipt {
  readonly ok?: boolean;
  readonly persisted?: boolean;
}

export interface NotifyReceipt {
  readonly ok?: boolean;
  readonly suppressed?: string;
}

/** A request the server received and settled is a status plus a body that may not be JSON. */
export type ApiResult<T> =
  | { readonly kind: 'ok'; readonly status: number; readonly body: T; readonly revision: string }
  | {
      readonly kind: 'http-error';
      readonly status: number;
      readonly body: unknown;
      /** Seconds from a 503's `Retry-After`: the dashboard answers its full connection cap that way,
          before it reads the request, so a retry is never a second write. A route's own 503 has none. */
      readonly retryAfter?: number;
    }
  | { readonly kind: 'malformed'; readonly status: number }
  | { readonly kind: 'network-error' }
  | { readonly kind: 'aborted' };

export type ApiFailure = Exclude<ApiResult<unknown>, { kind: 'ok' }>;

export type FocusRefusal = { readonly state: 'refused'; readonly message: string };
export type FocusOutcome =
  'sent' | 'declined' | 'throttled' | 'stale' | 'failed' | 'unavailable' | FocusRefusal;

export interface UnaskedGrantRequest extends SessionIdentity {
  readonly provider: string;
  readonly model: string;
  readonly words_destination: string;
  readonly unasked_grant: boolean;
  readonly press: true;
  readonly observer_model: 1;
}

interface ReadingPress extends SessionIdentity {
  readonly provider: string;
  readonly press: true;
  readonly observer_model: 1;
  readonly expected_revision: number;
  readonly [adoption: string]: unknown;
}

export type ReadingRequest = ReadingPress &
  (
    | {
        readonly mode?: never;
        readonly consent_token: string;
        readonly model?: string;
      }
    | {
        readonly mode: 'long';
        readonly plan_binding: string;
        readonly destination: string;
        readonly words_destination: string;
        readonly model: string;
        readonly consent_token?: never;
      }
  );

export interface GoalFindRequest extends SessionIdentity {
  readonly pause_id?: string;
  readonly provider: string;
  readonly model?: string;
  readonly press: true;
  readonly observer_model: 1;
}

export interface AnnotateRequest {
  readonly expected_resume_id?: string;
  readonly harness: string;
  readonly sid: string;
  readonly expected_revision?: number;
  readonly [field: string]: unknown;
}

export interface TripwireRequest {
  readonly action: string;
  readonly id: string;
  readonly stage: string;
  readonly expected_revision: string;
}

/* `POST /api/summary`: exactly one of these shapes. `open` is only ever a start. */
export type SummaryRequest =
  | (SessionIdentity & {
      readonly action: 'start' | 'update' | 'rerun';
      readonly origin: 'press' | 'open';
    })
  | { readonly consent: 'off' | 'on' };

/* Every summary route answers a JSON object: `{ok, job, notice?}`, `{ok, summaries}`, `{ok: false, reason, ...}`,
   `{ok, cancelling}` or `{outcome}`. Read through `api/summary.ts`, never cast further. */
export type SummaryReceipt = Readonly<Record<string, unknown>>;

/* `POST /api/live-monitor`: the Live monitor's lease for one Claude Code session
   (docs/design-reading-a-session.md, the 2026-10-23 amendments). `observer_model` is asserted on `start`
   alone, the one action that begins to spend. */
export type LiveMonitorAction = 'start' | 'beat' | 'confirm' | 'stop';

export interface LiveMonitorRequest extends SessionIdentity {
  readonly action: LiveMonitorAction;
  readonly tab_id: string;
  readonly observer_model?: 1;
  /** A beat: whether the tab is showing the session. A hidden tab keeps the lease and pauses the checks. */
  readonly visible?: boolean;
  readonly answer?: 'yes' | 'no';
}

export interface LiveMonitorReceipt {
  readonly ok: boolean;
  /** Why the lease refused: `ended`, `paused`, `unsupported-harness`, `sample`, `unknown-session`,
      `no-observer-model` or `not-monitoring`. */
  readonly reason: string;
  /** The lease as the server holds it, the same shape the focused context publishes. */
  readonly state: Readonly<Record<string, unknown>>;
}

export type GoalCheckSetting = 'ask' | 'finish' | 'keep';

/** What one press on the goal check card asks for. Exactly one kind per request. */
export type GoalCheckRequest =
  | { readonly on: false }
  /** `words` is the digest of the words on screen, so words changed since are refused, not approved. */
  | { readonly on: true; readonly setting?: GoalCheckSetting; readonly words?: string }
  | { readonly check: boolean }
  | { readonly note: string; readonly not_useful: boolean };

export interface GoalCheckReceipt {
  readonly ok?: boolean;
  readonly reason?: string;
  /** `auto_steer.published`. Read it with `parseGoalCheck`. */
  readonly state?: unknown;
}

/** One of the reader's settings as the server bounds it: the value a missing setting reads as, and the
    inclusive range a write must fall in. */
export interface SettingLimit {
  readonly key: string;
  readonly default: number;
  readonly minimum: number;
  readonly maximum: number;
}

/** A route estimate, never an actual-input measurement or proof of model fit. */
export interface PromptCapacityPreview {
  readonly kind: 'capacity-preview';
  readonly policy: 'analyze-context-v1';
  readonly maximum_prompt_bytes: number;
  readonly window_tokens: number | null;
  readonly window_source: 'documented' | 'configured' | 'learned' | 'unknown';
  readonly generation_reserve_tokens: number;
  readonly cli_reserve_tokens: number;
  readonly estimated_system_tokens: number;
  readonly estimate_method: 'utf8-bytes-div-3' | 'legacy-byte-cap';
  readonly fit_verified: false;
  readonly policy_verified: false;
  readonly configuration_reason:
    | 'managed-mcp'
    | ''
    | 'context-config'
    | 'dynamic-policy'
    | 'compaction-policy-conflict'
    | 'fallback-policy-conflict';
  readonly reason:
    | 'settings-refused'
    | 'estimated'
    | 'context-config'
    | 'context-no-room'
    | 'context-dynamic'
    | 'context-compaction'
    | 'context-fallback'
    | 'unavailable';
  readonly can_lower_prompt_setting: boolean;
}

/** `GET /api/settings`, and the answer to every accepted `POST`: the values in force and their limits. */
export interface SettingsBody {
  readonly store_readable?: boolean;
  readonly update_check?: {
    readonly disabled: boolean;
    readonly default_enabled: boolean;
    readonly cli_disabled: boolean;
  };
  readonly values: Readonly<Record<string, number>>;
  readonly limits: readonly SettingLimit[];
  readonly capacities?: Readonly<Record<'claude' | 'codex', PromptCapacityPreview | null>>;
}

/** A subset of the keys; `null` restores that key's default. */
export interface SettingsRequest {
  readonly values: Readonly<Record<string, number | boolean | null>>;
}
