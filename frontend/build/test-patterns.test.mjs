import assert from 'node:assert/strict';
import { mkdtempSync, mkdirSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { rows } from './test-patterns.mjs';

const HELPERS = `
export const expectSaved = (page) => { expect(page.textContent).toBe('saved'); };
export function settle() {}
export const sentOnce = (send) => expect(send).toHaveBeenCalled();
`;

// title -> [the body of one test, the pattern it breaks or null]
const TESTS = {
  'nothing is checked': ['render(page);', 'no-assertion'],
  'only a helper that checks nothing': ['settle();', 'no-assertion'],
  'two literals': ['expect(1).toBe(1);', 'constants-only'],
  'a constant and its value': ['expect(config.LIMIT).toEqual(5);', 'constants-only'],
  'a mock was called': [
    'const send = vi.fn(); send(); expect(send).toHaveBeenCalledOnce();',
    'mock-only',
  ],
  'a helper only checks a mock': ['sentOnce(vi.fn());', 'mock-only'],
  'two tables that must agree': ['expect(a.NAMES).toEqual(b.PATCHABLE);', null],
  'what the reader sees': ['expect(render(page).textContent).toBe("saved");', null],
  'what the mock was called with': ['expect(send).toHaveBeenCalledWith(1);', null],
  'nothing was sent': ['expect(send).not.toHaveBeenCalled();', null],
  'a count of calls': ['expect(send).toHaveBeenCalledTimes(3);', null],
  'a query that throws': ['await screen.findByText("saved");', null],
  'a shared helper': ['expectSaved(render(page));', null],
  'a helper handed on': ['[page].forEach(expectSaved);', null],
  'a helper it cannot find': ['mounted.checkSaved();', null],
};

// name -> [the story's fields, the pattern it breaks or null]
const STORIES = {
  NoPlay: ['args: {}', 'no-assertion'],
  Empty: ['play: async () => {}', 'no-assertion'],
  Reads: [
    'play: async ({ canvas }) => { await expect(canvas.getByRole("status")).toBeVisible(); }',
    null,
  ],
  Inherited: ['...Reads, args: {}', null],
  Borrowed: ['play: Reads.play', null],
  Called: ['play: async (context) => Reads.play?.(context)', null],
  Excluded: ["tags: ['!test']", undefined],
  Shared: ['play: async ({ canvasElement }) => expectSaved(canvasElement)', null],
};

test('a writer is refused for an empty test or story and not for a normal one', (t) => {
  const root = mkdtempSync(join(tmpdir(), 'patterns-'));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  mkdirSync(join(root, 'frontend/test'), { recursive: true });
  writeFileSync(join(root, 'frontend/test/helpers.ts'), HELPERS);
  const head = "import { expectSaved, sentOnce, settle } from './helpers';\n";
  const spec = Object.entries(TESTS).map(
    ([title, [body]]) => `it('${title}', async () => { ${body} });`,
  );
  const stories = Object.entries(STORIES).map(
    ([name, [fields]]) => `export const ${name} = { ${fields} };`,
  );
  const found = rows(root, [
    ['frontend/test/rows.test.ts', `${head}describe('rows', () => {\n${spec.join('\n')}\n});`],
    ['frontend/test/rows.stories.tsx', `${head}export default {};\n${stories.join('\n')}`],
  ]);
  const expected = [
    ...Object.entries(TESTS).map(([title, [, pattern]]) => [
      `frontend/test/rows.test.ts::rows > ${title}`,
      pattern,
    ]),
    ...Object.entries(STORIES)
      .filter(([, [, pattern]]) => pattern !== undefined)
      .map(([name, [, pattern]]) => [`frontend/test/rows.stories.tsx::${name}`, pattern]),
  ];
  assert.deepEqual(
    found.map((row) => [row.id, row.pattern]),
    expected,
  );
});
