/* The recorded page counted uncommitted work in "changed entries", and wrote "1 changed entries". The
   board now says "1 change" and "3 changes"; every other word is compared unchanged.
   docs/design-frontend-migration.md#held-to-recorded-answers */
export function recordedEntryNoun<T>(value: T): T {
  if (typeof value === 'string')
    return value
      .replace(/(?<!\d)1 changed (entries|entry)/g, '1 change')
      .replace(/(\d) changed entries/g, '$1 changes') as T;
  if (Array.isArray(value)) return value.map(recordedEntryNoun) as T;
  if (!value || typeof value !== 'object') return value;
  return Object.fromEntries(
    Object.entries(value).map(([key, item]) => [key, recordedEntryNoun(item)]),
  ) as T;
}
