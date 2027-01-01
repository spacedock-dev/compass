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
    'const send = vi.fn(); send(); expect(send).toHaveBeenCalled();',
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
  'a soft check of two literals': ['expect.soft(1).toBe(1);', 'constants-only'],
  'a soft check': ['expect.soft(page.textContent).toBe("saved");', null],
  'a polled check': ['await expect.poll(() => page.textContent).toBe("saved");', null],
  'a call it cannot read': ['openBoard(page);', null],
  'a method it cannot read': ['new Board(page).shows("saved");', null],
  'a constant worked out by a call': ['expect(DOC).toContain("saved");', null],
  'a count of one': ['expect(send).toHaveBeenCalledOnce();', null],
  'a notice that must go': ['await waitForElementToBeRemoved(notice);', null],
  'an action and then true': ['render(page); expect(true).toBe(true);', 'constants-only'],
  'a literal held in a name': [
    "const found = 'saved'; render(page); expect(found).toBe('saved');",
    'constants-only',
  ],
  'only rendering and clicking': [
    'render(page); await userEvent.click(page); page.items.map(String);',
    'no-assertion',
  ],
};

// Written as they are: title -> [the whole statement, its pattern, or undefined when it is no test]
const WRITTEN = {
  'with a timeout': ["it('with a timeout', async () => { render(page); }, 10000);", 'no-assertion'],
  'a tagged table': ["it.each`\n a\n ${1}\n`('a tagged table', () => {});", 'no-assertion'],
  'a skipped test': ["it.skip('a skipped test', () => {});", undefined],
  'a helper of the same name': [
    "describe('a', () => { const shows = () => expect(page.a).toBe(1); it('x', () => shows()); });" +
      "describe('b', () => { const shows = () => render(page); });",
    null,
  ],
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
  SpreadImported: ['...Saved', null],
  SpreadUnread: ['...build()', null],
};

// A story file that keeps one name out, and re-exports another.
const EXPORTS = `
export default { excludeStories: ['data'] };
export const data = {};
const Reexported = { play: async ({ canvas }) => canvas.getByRole('status') };
export { Reexported };
`;

test('a writer is refused for an empty test or story and not for a normal one', (t) => {
  const root = mkdtempSync(join(tmpdir(), 'patterns-'));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  mkdirSync(join(root, 'frontend/test'), { recursive: true });
  writeFileSync(join(root, 'frontend/test/helpers.ts'), HELPERS);
  writeFileSync(
    join(root, 'frontend/test/base.stories.tsx'),
    'export const Saved = { play: async ({ canvas }) => { canvas.getByRole("status"); } };',
  );
  const head =
    "import { expectSaved, sentOnce, settle } from './helpers';\n" +
    "import { Saved } from './base.stories';\nconst DOC = load();\n";
  const spec = Object.entries(TESTS).map(
    ([title, [body]]) => `it('${title}', async () => { ${body} });`,
  );
  const stories = Object.entries(STORIES).map(
    ([name, [fields]]) => `export const ${name} = { ${fields} };`,
  );
  const found = rows(root, [
    ['frontend/test/rows.test.ts', `${head}describe('rows', () => {\n${spec.join('\n')}\n});`],
    [
      'frontend/test/written.test.ts',
      Object.values(WRITTEN)
        .map(([code]) => code)
        .join('\n'),
    ],
    ['frontend/test/exports.stories.tsx', EXPORTS],
    [
      'frontend/test/docs.stories.tsx',
      "export default { tags: ['!test'] };\nexport const Notes = {};",
    ],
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
  const more = [
    ...Object.entries(WRITTEN)
      .filter(([, [, pattern]]) => pattern !== undefined)
      .map(([title, [, pattern]]) => [
        `frontend/test/written.test.ts::${title === 'a helper of the same name' ? 'a > x' : title}`,
        pattern,
      ]),
    ['frontend/test/exports.stories.tsx::Reexported', null],
  ];
  assert.deepEqual(
    found.map((row) => [row.id, row.pattern]),
    [
      ...expected.slice(0, Object.keys(TESTS).length),
      ...more,
      ...expected.slice(Object.keys(TESTS).length),
    ],
  );
});
