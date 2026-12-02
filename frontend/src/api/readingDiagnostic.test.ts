import { describe, expect, it } from 'vitest';
import {
  CONTEXT_LIMIT_DIAGNOSTIC,
  HTTP_STATUS_DIAGNOSTIC,
  SIZED_DIAGNOSTIC,
  UNRECOGNISED_DIAGNOSTIC,
} from '../../test/readingDiagnostic';
import { cliFailure, promptSizing } from './readingDiagnostic';

const failureWith = (change: Record<string, unknown>) => ({
  ...CONTEXT_LIMIT_DIAGNOSTIC,
  cli_failure: { ...CONTEXT_LIMIT_DIAGNOSTIC.cli_failure, ...change },
});

describe('the closed copy of a failed Claude Code call', () => {
  it('admits the closed shapes the server publishes', () => {
    expect(cliFailure(CONTEXT_LIMIT_DIAGNOSTIC)).toEqual(CONTEXT_LIMIT_DIAGNOSTIC.cli_failure);
    expect(cliFailure(HTTP_STATUS_DIAGNOSTIC)?.api_status).toBe(529);
    expect(cliFailure(UNRECOGNISED_DIAGNOSTIC)?.source).toBe('none');
    expect(cliFailure(SIZED_DIAGNOSTIC)).toBeNull();
    expect(cliFailure(null)).toBeNull();
  });

  it.each([
    ['an extra word field', { message: 'PRIVATE' }],
    ['an open reason', { reason: 'PRIVATE' }],
    ['a zero exit', { returncode: 0 }],
    ['a signal ending the call', { returncode: -9 }],
    ['an exit code above the POSIX range', { returncode: 256 }],
    ['a status outside the error range', { api_status: 600 }],
    ['a lone reported figure', { reported_tokens: null }],
    ['figures beside another reason', { reason: 'rate-limited' }],
    [
      'a source with nothing named',
      { reason: 'unknown', reported_tokens: null, reported_limit: null },
    ],
    ['a string figure', { reported_limit: '200000' }],
  ])('drops %s', (_name, change) => {
    expect(cliFailure(failureWith(change))).toBeNull();
  });

  it('admits a sizing only below the setting and at or above the floor', () => {
    expect(promptSizing(SIZED_DIAGNOSTIC)).toEqual(SIZED_DIAGNOSTIC.sizing);
    for (const change of [
      { sized_prompt_bytes: 524_288 },
      { sized_prompt_bytes: 16_383 },
      { configured_prompt_bytes: 2_097_153 },
      { reported_limit: 0 },
      { learned_at: 'PRIVATE' },
      { learned_at: 0 },
      { learned_at: 253_402_300_800 },
    ]) {
      expect(promptSizing({ sizing: { ...SIZED_DIAGNOSTIC.sizing, ...change } })).toBeNull();
    }
  });
});
