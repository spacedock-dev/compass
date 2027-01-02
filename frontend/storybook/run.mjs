import { fileURLToPath } from 'node:url';
import { spawnSync } from 'node:child_process';
import { parts } from './parts.mjs';

const mode = process.argv[2];
const commands = {
  dev: [
    'storybook/internal/bin/dispatcher',
    'dev',
    '--config-dir',
    'frontend/.storybook',
    '--host',
    '127.0.0.1',
    '--port',
    '6006',
    '--ci',
    '--no-version-updates',
  ],
  build: [
    'storybook/internal/bin/dispatcher',
    'build',
    '--config-dir',
    'frontend/.storybook',
    '--output-dir',
    '.storybook-build',
    '--disable-telemetry',
    '--test',
  ],
  test: [
    'vitest/vitest.mjs',
    'run',
    '--config',
    'frontend/.storybook/vitest.config.mts',
    '--project',
    'storybook',
    '--maxWorkers=1',
  ],
};
if (!Object.hasOwn(commands, mode)) throw new Error('Expected dev, build or test');
const [entry, ...args] = commands[mode];
const plan = mode === 'test' ? parts(process.argv.slice(3)) : { batches: [], offline: false };
const run = (extra) =>
  spawnSync(
    process.execPath,
    [
      fileURLToPath(
        mode === 'test'
          ? new URL('./vitest.mjs', import.meta.resolve('vitest/package.json'))
          : import.meta.resolve(entry),
      ),
      ...args,
      ...extra,
    ],
    {
      stdio: 'inherit',
      env: {
        ...process.env,
        STORYBOOK_DISABLE_TELEMETRY: '1',
        STORYBOOK_DISABLE_UPDATE_CHECK: '1',
      },
    },
  );
for (const extra of mode === 'test' ? plan.batches.map((batch) => [`--shard=${batch}`]) : [[]]) {
  const result = run(extra);
  if (result.error) throw result.error;
  process.exitCode = result.status ?? 1;
  if (process.exitCode !== 0) break;
}

if (plan.offline && (process.exitCode ?? 0) === 0) {
  for (const args of [
    ['--test', 'frontend/storybook/browser.test.mjs'],
    ['frontend/storybook/offline.mjs'],
  ]) {
    const offline = spawnSync(process.execPath, args, { stdio: 'inherit' });
    if (offline.error) throw offline.error;
    process.exitCode = offline.status ?? 1;
    if (process.exitCode !== 0) break;
  }
}
