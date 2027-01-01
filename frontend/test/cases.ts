/* One test over a table of inputs to one behaviour. It takes the rows as `it.each` does, clears the page
   between rows, and puts the failing row at the front of the assertion message. */
export function eachCase<T extends unknown[] | []>(
  rows: readonly T[],
  run: (...row: T) => unknown,
): () => Promise<void>;
export function eachCase<T>(rows: readonly T[], run: (row: T) => unknown): () => Promise<void>;
export function eachCase(
  rows: readonly unknown[],
  run: (...row: unknown[]) => unknown,
): () => Promise<void> {
  return async () => {
    if (rows.length === 0) throw new Error('A table test was given no rows');
    const spread = rows.every(Array.isArray);
    const page =
      typeof document === 'undefined' ? undefined : await import('@testing-library/react');
    for (const [index, row] of rows.entries()) {
      try {
        await run(...(spread ? (row as unknown[]) : [row]));
      } catch (error) {
        // A new error, because a DOMException's message is a getter and assigning to it throws.
        throw new Error(`case ${index} ${label(row)}: ${String(error)}`, { cause: error });
      } finally {
        page?.cleanup();
      }
    }
  };
}

function label(row: unknown): string {
  try {
    return (JSON.stringify(row) ?? String(row)).slice(0, 160);
  } catch {
    return String(row).slice(0, 160);
  }
}
