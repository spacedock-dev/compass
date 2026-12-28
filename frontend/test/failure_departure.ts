/* The recorded page charged a turn's failures to the last failing tool ("Bash failed 7 times"). The board
   says how many calls failed and names that tool as the most recent. This reads the board's sentence back
   into the recorded shape; the run length is new and is held by AttentionView.test.tsx.
   docs/design-frontend-migration.md#held-to-recorded-answers */
const SAID =
  /(\d+) tool calls? failed(?: in a row)?(?:, most recently ([^,.]+?))?(, and nothing succeeded)?(?:\. The longest run was \d+(?: tries)? in a row)?(?=$|"| · |\.)/g;

export function recordedFailureWords<T>(value: T): T {
  if (typeof value === 'string')
    return value.replace(
      SAID,
      (_, count: string, tool: string | undefined, barren: string | undefined) =>
        `${tool ? `${tool} failed` : 'Tool failures reported'} ${count} times${barren ? ', nothing succeeded' : ''}`,
    ) as T;
  if (Array.isArray(value)) return value.map(recordedFailureWords) as T;
  if (!value || typeof value !== 'object') return value;
  return Object.fromEntries(
    Object.entries(value).map(([key, item]) => [key, recordedFailureWords(item)]),
  ) as T;
}
