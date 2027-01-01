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
    const page =
      typeof document === 'undefined' ? undefined : await import('@testing-library/react');
    for (const [index, row] of rows.entries()) {
      try {
        await run(...(Array.isArray(row) ? row : [row]));
      } catch (error) {
        if (error instanceof Error) error.message = `case ${index} ${label(row)}: ${error.message}`;
        throw error;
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
