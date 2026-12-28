/* The recorded page wrote "1 changed entries". The count now agrees with its noun; every other word
   is compared unchanged. docs/design-frontend-migration.md#held-to-recorded-answers */
export function recordedEntryNoun<T>(value: T): T {
  if (typeof value === 'string')
    return value.replace(/(?<!\d)1 changed entries/g, '1 changed entry') as T;
  if (Array.isArray(value)) return value.map(recordedEntryNoun) as T;
  if (!value || typeof value !== 'object') return value;
  return Object.fromEntries(
    Object.entries(value).map(([key, item]) => [key, recordedEntryNoun(item)]),
  ) as T;
}
