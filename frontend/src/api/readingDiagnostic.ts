/* The closed copy of a failed Claude Code call and a sized-down press, from the published
   `annotation_reading_diagnostic`. The server's validator owns the contract; this projection admits
   only the same closed fields and drops anything else, so no word reaches the page.
   [The ruling](../../../docs/design-reading-a-session.md#owner-ruling-2026-12-01-the-next-press-reads-less) */

export const CLI_FAILURE_REASONS = [
  'unknown',
  'context-limit',
  'login-required',
  'authentication-rejected',
  'rate-limited',
  'model-unavailable',
  'network-error',
  'cli-option-error',
] as const;

export interface CliFailure {
  readonly reason: (typeof CLI_FAILURE_REASONS)[number];
  readonly source: (typeof CLI_FAILURE_SOURCES)[number];
  readonly returncode: number;
  readonly api_status: number | null;
  readonly reported_tokens: number | null;
  readonly reported_limit: number | null;
}

export interface PromptSizing {
  readonly configured_prompt_bytes: number;
  readonly sized_prompt_bytes: number;
  readonly reported_limit: number;
  readonly learned_at?: number;
}

export const CLI_FAILURE_SOURCES = ['stdout', 'stderr', 'none'] as const;

/* The server validator's bounds, held equal to it through the generated vocabulary fixture
   (`frontend/src/api/vocabulary.test.ts`). Exit codes are Claude Code's own on POSIX: a signal (a
   Cancel, a stop) is never its failure. */
export const CHECK_FAILURE_BOUNDS = {
  returncodes: [1, 255],
  statuses: [400, 599],
  reportedMax: 999_999_999,
  sizingFloor: 16_384,
  sizingCeiling: 2_097_152,
} as const;
const { returncodes, statuses, reportedMax, sizingFloor, sizingCeiling } = CHECK_FAILURE_BOUNDS;

const record = (value: unknown, names: readonly string[]): value is Record<string, unknown> =>
  typeof value === 'object' &&
  value !== null &&
  !Array.isArray(value) &&
  Object.keys(value).length === names.length &&
  names.every((key) => Object.hasOwn(value, key));
const whole = (value: unknown, low: number, high: number): value is number =>
  typeof value === 'number' && Number.isSafeInteger(value) && value >= low && value <= high;
const oneOf = <T extends string>(value: unknown, values: readonly T[]): value is T =>
  typeof value === 'string' && (values as readonly string[]).includes(value);

const FAILURE_KEYS = [
  'reason',
  'source',
  'returncode',
  'api_status',
  'reported_tokens',
  'reported_limit',
] as const;

const section = (diagnostic: unknown, name: string): unknown =>
  typeof diagnostic === 'object' && diagnostic !== null && !Array.isArray(diagnostic)
    ? (diagnostic as Record<string, unknown>)[name]
    : null;

export function cliFailure(diagnostic: unknown): CliFailure | null {
  const value = section(diagnostic, 'cli_failure');
  if (!record(value, FAILURE_KEYS)) return null;
  const { reason, source, returncode, api_status, reported_tokens, reported_limit } = value;
  if (!oneOf(reason, CLI_FAILURE_REASONS) || !oneOf(source, CLI_FAILURE_SOURCES)) return null;
  if (!whole(returncode, ...returncodes)) return null;
  if (api_status !== null && !whole(api_status, ...statuses)) return null;
  const numbers = reported_tokens !== null || reported_limit !== null;
  if (
    numbers &&
    !(
      whole(reported_tokens, 1, reportedMax) &&
      whole(reported_limit, 1, reportedMax) &&
      reason === 'context-limit'
    )
  )
    return null;
  const named = reason !== 'unknown' || api_status !== null || numbers;
  if ((source === 'none') === named) return null;
  return {
    reason,
    source,
    returncode,
    api_status: api_status as number | null,
    reported_tokens: reported_tokens as number | null,
    reported_limit: reported_limit as number | null,
  };
}

/* Whether the press this record measures reached the model, which is what `sizing` may be said of. */
export function modelInvoked(diagnostic: unknown): boolean {
  const input = section(diagnostic, 'input');
  return (
    typeof input === 'object' &&
    input !== null &&
    (input as Record<string, unknown>)['model_invoked'] === true
  );
}

/** UTC time of an observation, over the same closed range as the server. */
export function learnedDate(at: unknown): string | null {
  if (!whole(at, 1, 253_402_300_799)) return null;
  return `${new Date(at * 1000).toISOString().slice(0, 19).replace('T', ' ')} UTC`;
}

export function promptSizing(diagnostic: unknown): PromptSizing | null {
  return parsePromptSizing(section(diagnostic, 'sizing'), true);
}

export function parsePromptSizing(value: unknown, allowLearnedDate = false): PromptSizing | null {
  const keys = ['configured_prompt_bytes', 'sized_prompt_bytes', 'reported_limit'];
  if (!record(value, keys) && !(allowLearnedDate && record(value, [...keys, 'learned_at'])))
    return null;
  const { configured_prompt_bytes, sized_prompt_bytes, reported_limit, learned_at } = value;
  if (
    !whole(configured_prompt_bytes, sizingFloor + 1, sizingCeiling) ||
    !whole(sized_prompt_bytes, sizingFloor, configured_prompt_bytes - 1) ||
    !whole(reported_limit, 1, reportedMax) ||
    ('learned_at' in value && learnedDate(learned_at) === null)
  )
    return null;
  return {
    configured_prompt_bytes,
    sized_prompt_bytes,
    reported_limit,
    ...(typeof learned_at === 'number' ? { learned_at } : {}),
  };
}
