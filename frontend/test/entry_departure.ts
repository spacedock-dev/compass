/* The recorded page counted uncommitted work in "changed entries", and wrote "1 changed entries". The
   board now says "1 change" and "3 changes". Only its count lines and checkout fields are read that way:
   a title or any other authored text with the same words is compared unchanged.
   docs/design-frontend-migration.md#held-to-recorded-answers */

/* Fields that are a count line: the count starts them. */
const FIELDS = new Set(['git', 'gitText', 'independentText']);
/* Fields holding drawn text: the count follows one of the labels the page draws it after. */
const DRAWN = new Set(['text', 'summary', 'body']);

const said = (count: string) => `${count} ${count === '1' ? 'change' : 'changes'}`;

export function recordedEntryNoun<T>(value: T, key = ''): T {
  if (typeof value === 'string') {
    if (FIELDS.has(key))
      return value.replace(/^(\d+) changed (?:entries|entry)/, (_, n: string) => said(n)) as T;
    if (DRAWN.has(key))
      return value.replace(
        /(?<=GIT STATE|observed · |claimed this session finished|reported it finished)(\d+) changed (?:entries|entry)/g,
        (_, n: string) => said(n),
      ) as T;
    return value;
  }
  if (Array.isArray(value)) return value.map((item) => recordedEntryNoun(item, key)) as T;
  if (!value || typeof value !== 'object') return value;
  return Object.fromEntries(
    Object.entries(value).map(([name, item]) => [name, recordedEntryNoun(item, name)]),
  ) as T;
}
