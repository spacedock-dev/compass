import assert from 'node:assert/strict';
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
