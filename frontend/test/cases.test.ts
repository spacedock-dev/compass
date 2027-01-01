import { describe, expect, it } from 'vitest';
import { eachCase } from './cases';

describe('eachCase, the table test helper', () => {
  it('spreads a row into arguments only when every row is an array, as it.each does', async () => {
    const seen: unknown[][] = [];
    const keep = (...args: unknown[]) => {
      seen.push(args);
    };
    await eachCase<unknown>([null, [], [1, 2]], keep)();
    await eachCase([[3, 4]], keep)();
    expect(seen).toEqual([[null], [[]], [[1, 2]], [3, 4]]);
  });

  it('fails a table with no rows', async () => {
    await expect(eachCase([], () => 'never run')()).rejects.toThrow(
      'A table test was given no rows',
    );
  });

  it('names the failing row and keeps a DOM exception, whose message cannot be rewritten', async () => {
    const thrown = new DOMException('Invalid selector', 'SyntaxError');
    const failing = eachCase(['fine', 'broken'], (row) => {
      if (row === 'broken') throw thrown;
    });
    await expect(failing()).rejects.toMatchObject({
      message: 'case 1 "broken": SyntaxError: Invalid selector',
      cause: thrown,
    });
  });
});
