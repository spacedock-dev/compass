/* One Chromium page ran every story file in turn, and on CI runners it ran out of memory late in
   the suite ("Browser connection was closed", three times on 2026-11-22 and 23, each after about
   two thirds of the files; docs/flaky-tests.md). Each batch is a separate Vitest run with a fresh
   browser, so no page carries the whole suite, and CI runs each batch in a job of its own. */
export const SHARDS = 3;

const EVERY = Array.from({ length: SHARDS }, (_, index) => `${index + 1}/${SHARDS}`);

/* Which story batches `pnpm test:stories <args>` runs, and whether the offline proofs follow. */
export function parts(args) {
  if (args.length === 0) return { batches: EVERY, offline: true };
  if (args.length === 1 && args[0] === '--offline') return { batches: [], offline: true };
  const batch = args.length === 1 ? args[0].replace(/^--shard=/, '') : '';
  if (args.length === 1 && args[0].startsWith('--shard=') && EVERY.includes(batch))
    return { batches: [batch], offline: false };
  throw new Error(`Expected nothing, --offline or --shard=K/${SHARDS}, got ${args.join(' ')}`);
}
