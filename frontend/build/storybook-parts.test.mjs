import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { test } from 'node:test';
import { SHARDS, parts } from '../storybook/parts.mjs';

const every = Array.from({ length: SHARDS }, (_, index) => `${index + 1}/${SHARDS}`);

test('the jobs that split the stories run every batch once and the offline proofs once', () => {
  assert.deepEqual(parts([]), { batches: every, offline: true });
  const split = every.map((batch) => parts([`--shard=${batch}`]));
  assert.deepEqual(
    split.flatMap((part) => part.batches),
    every,
  );
  assert.ok(split.every((part) => !part.offline));
  assert.deepEqual(parts(['--offline']), { batches: [], offline: true });

  // The runner itself, beside a stand-in Vitest that records what it was started with.
  const root = mkdtempSync(join(tmpdir(), 'compass-story-runner-'));
  try {
    const put = (path, text) => {
      mkdirSync(dirname(join(root, path)), { recursive: true });
      writeFileSync(join(root, path), text);
    };
    for (const name of ['run.mjs', 'parts.mjs'])
      put(
        `frontend/storybook/${name}`,
        readFileSync(new URL(`../storybook/${name}`, import.meta.url)),
      );
    put('node_modules/vitest/package.json', '{"name":"vitest","type":"module"}');
    put(
      'node_modules/vitest/vitest.mjs',
      `import { appendFileSync } from 'node:fs';
appendFileSync('started.txt', process.argv.at(-1) + '\\n');
process.exitCode = Number(process.env.STORY_EXIT);
`,
    );
    for (const exit of [0, 1]) {
      writeFileSync(join(root, 'started.txt'), '');
      const { status } = spawnSync(
        process.execPath,
        ['frontend/storybook/run.mjs', 'test', `--shard=2/${SHARDS}`],
        { cwd: root, env: { ...process.env, STORY_EXIT: String(exit) } },
      );
      assert.equal(readFileSync(join(root, 'started.txt'), 'utf8'), `--shard=2/${SHARDS}\n`);
      assert.equal(status, exit);
    }
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});

test('a batch the runner does not split into is refused, so no story is left unrun', () => {
  for (const args of [
    [`--shard=1/${SHARDS + 1}`],
    [`--shard=${SHARDS + 1}/${SHARDS}`],
    [`--shard=0/${SHARDS}`],
    ['--shard=1'],
    ['--ofline'],
    ['--offline', `--shard=1/${SHARDS}`],
  ]) {
    assert.throws(() => parts(args), /Expected/, args.join(' '));
  }
});
