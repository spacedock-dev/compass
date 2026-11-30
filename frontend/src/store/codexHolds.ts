import type { PayloadData, ProjectContext } from '../api/types';
import { compatSessKey } from '../api/identity';
import { isRecord, type Row } from '../observed/values';

/* undefined belongs to an older board. null means the tab cannot classify this row. */
export function holdVersion(row: unknown): string | null | undefined {
  if (!isRecord(row) || row['harness'] !== 'codex') return undefined;
  const version = row['codex_hold_version'];
  const fields = row['codex_held_prompt_fields'];
  if (
    typeof version === 'string' &&
    version &&
    Array.isArray(fields) &&
    fields.every((field) => field === 'first_prompt' || field === 'title')
  )
    return version;
  return fields === null || version !== undefined || row['codexHoldEpoch'] !== undefined
    ? null
    : undefined;
}

export function holdProof(row: unknown): string | undefined {
  const version = holdVersion(row);
  if (!version || !isRecord(row)) return undefined;
  return `${String(row['codexHoldEpoch'] ?? 0)}:${version}`;
}

/* A response can confirm the request's epoch only by naming the ranges it actually read. */
export function responseHoldProof(row: unknown, version: unknown): string | undefined {
  return typeof version === 'string' && version === holdVersion(row) ? holdProof(row) : undefined;
}

export function contextHoldProofs(data: PayloadData | null, body: ProjectContext) {
  const versions = new Map<string, string>();
  const sessions = data?.sessions;
  for (const session of Array.isArray(sessions) ? sessions : []) {
    if (session?.harness !== 'codex') continue;
    const proof = responseHoldProof(session, body?.codex_hold_versions?.[session.sid]);
    if (proof) versions.set(compatSessKey(session), proof);
  }
  return versions;
}

export function holdsUnclassifiable(row: Row, cached?: unknown): boolean {
  const current = holdVersion(row);
  return current === null || (current !== undefined && cached !== holdProof(row));
}
