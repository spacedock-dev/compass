import type { PayloadData } from '../api/types';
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
  return fields === null || version != null || row['codexHoldEpoch'] !== undefined
    ? null
    : undefined;
}

export function holdProof(row: unknown): string | undefined {
  const version = holdVersion(row);
  if (!version || !isRecord(row)) return undefined;
  return `${String(row['codexHoldEpoch'] ?? 0)}:${version}`;
}

export function holdVersions(data: PayloadData | null): ReadonlyMap<string, string> {
  const versions = new Map<string, string>();
  const sessions = data?.sessions;
  for (const session of Array.isArray(sessions) ? sessions : []) {
    const version = holdProof(session);
    if (version) versions.set(compatSessKey(session), version);
  }
  return versions;
}

export function holdsUnclassifiable(row: Row, cached?: unknown): boolean {
  const current = holdVersion(row);
  return current === null || (current !== undefined && cached !== holdProof(row));
}
