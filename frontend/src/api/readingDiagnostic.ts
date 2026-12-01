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
  readonly source: 'stdout' | 'stderr' | 'none';
  readonly returncode: number;
  readonly api_status: number | null;
  readonly reported_tokens: number | null;
  readonly reported_limit: number | null;
}

export interface PromptSizing {
  readonly configured_prompt_bytes: number;
  readonly sized_prompt_bytes: number;
  readonly reported_limit: number;
}

const REPORTED_MAX = 999_999_999;
const SIZING_FLOOR = 16_384;
const SIZING_CEILING = 2_097_152;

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
  if (!oneOf(reason, CLI_FAILURE_REASONS) || !oneOf(source, ['stdout', 'stderr', 'none'] as const))
    return null;
  if (!whole(returncode, -255, 255) || returncode === 0) return null;
  if (api_status !== null && !whole(api_status, 400, 599)) return null;
  const numbers = reported_tokens !== null || reported_limit !== null;
  if (
    numbers &&
    !(
      whole(reported_tokens, 1, REPORTED_MAX) &&
      whole(reported_limit, 1, REPORTED_MAX) &&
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

export function promptSizing(diagnostic: unknown): PromptSizing | null {
  const value = section(diagnostic, 'sizing');
  if (!record(value, ['configured_prompt_bytes', 'sized_prompt_bytes', 'reported_limit']))
    return null;
  const { configured_prompt_bytes, sized_prompt_bytes, reported_limit } = value;
  if (
    !whole(configured_prompt_bytes, SIZING_FLOOR + 1, SIZING_CEILING) ||
    !whole(sized_prompt_bytes, SIZING_FLOOR, configured_prompt_bytes - 1) ||
    !whole(reported_limit, 1, REPORTED_MAX)
  )
    return null;
  return { configured_prompt_bytes, sized_prompt_bytes, reported_limit };
}
