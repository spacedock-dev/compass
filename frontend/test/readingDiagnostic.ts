/* Synthetic `annotation_reading_diagnostic` values for the closed failure copy and a sized press. */
const input = (outcome: string, prompt_bytes = 400_000) => ({
  kind: 'actual-input',
  prompt_bytes,
  elapsed_ms: 1,
  outcome,
  attempt_reserved: true,
  model_invoked: true,
});

export const CONTEXT_LIMIT_DIAGNOSTIC = {
  version: 1,
  input: input('context-limit'),
  capacity: null,
  cli_failure: {
    reason: 'context-limit',
    source: 'stdout',
    returncode: 1,
    api_status: null,
    reported_tokens: 215_000,
    reported_limit: 200_000,
  },
};

export const HTTP_STATUS_DIAGNOSTIC = {
  version: 1,
  input: input('error'),
  capacity: null,
  cli_failure: {
    reason: 'unknown',
    source: 'stdout',
    returncode: 1,
    api_status: 529,
    reported_tokens: null,
    reported_limit: null,
  },
};

export const UNRECOGNISED_DIAGNOSTIC = {
  version: 1,
  input: input('error'),
  capacity: null,
  cli_failure: {
    reason: 'unknown',
    source: 'none',
    returncode: 1,
    api_status: null,
    reported_tokens: null,
    reported_limit: null,
  },
};

export const SIZED_DIAGNOSTIC = {
  version: 1,
  input: input('ok', 270_000),
  capacity: null,
  sizing: {
    configured_prompt_bytes: 524_288,
    sized_prompt_bytes: 279_069,
    reported_limit: 200_000,
  },
};

export const CONTEXT_LIMIT_SIZED_SENTENCE =
  'This session is too large for Claude Code to read in one check. The check was counted and nothing was saved. The next check will read less of the session.';
