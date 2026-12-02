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

export const LEARNED_SIZING_DIAGNOSTIC = {
  ...SIZED_DIAGNOSTIC,
  input: input('ok', 19_370),
  sizing: {
    configured_prompt_bytes: 524_288,
    sized_prompt_bytes: 19_674,
    reported_limit: 151_000,
    learned_at: 1_700_000_100,
  },
};

/* A sized press the guard refused before any call: its budget is recorded, but it read nothing. */
export const REFUSED_SIZED_DIAGNOSTIC = {
  ...SIZED_DIAGNOSTIC,
  input: { ...input('refused', 270_000), attempt_reserved: false, model_invoked: false },
};

/* A press a Cancel ended: the call ran and failed, and the store keeps no failure copy for it. */
export const CANCELLED_DIAGNOSTIC = {
  version: 1,
  input: input('error'),
  capacity: null,
};

export const CONTEXT_LIMIT_SIZED_SENTENCE =
  'This session is too large for Claude Code to read in one check. The check was counted and nothing was saved. Until you change the Prompt size limit, checks will read less of the session.';

export const CANCELLED_SENTENCE =
  'The progress check was cancelled before it finished. Nothing is shown from it, the attempt still counts, and a fresh press is the only retry.';
