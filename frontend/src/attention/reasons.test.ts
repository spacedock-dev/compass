import { describe, expect, it } from 'vitest';
import { worthALookBoard, GENERATED } from '../../test/worthALookBoard';
import { sessionKey, type Row } from '../observed';
import { attentionSelectionFor } from './select';
import { KIND_LABELS } from './text';

const base = { harness: 'claude', sid: 's1', project: 'demo', last_activity: GENERATED - 100 };
const ended = { state: 'idle', ended_at: GENERATED - 100 };
const quiet = { state: 'idle', finished_at: GENERATED - 120 };
const launch = {
  ...quiet,
  delegated_launches: 2,
  delegated_unpaired: 1,
  delegated_visibility: 'partial',
  delegated_quiet_since: GENERATED - 2820,
};

function reasonsOf(rows: Row[], sid = 's1', extra: Row = {}) {
  const body = { generated: GENERATED, ...extra, sessions: rows };
  const selection = attentionSelectionFor(body);
  return selection?.reasons.get(sessionKey({ harness: 'claude', sid })) ?? [];
}
const reasons = (fields: Row, extra: Row = {}) => reasonsOf([{ ...base, ...fields }], 's1', extra);

const location = { project: 'shared', project_identity_source: 'working directory path' };
const twins = [
  { ...base, ...quiet, ...location, sid: 's1', project_key: 'path:one' },
  { ...base, ...quiet, ...location, sid: 's2', project_key: 'path:two' },
];

/* One board per kind the list knows. A kind added to `KIND_LABELS` without a row here fails the walk. */
const LISTED: Readonly<Record<string, () => readonly unknown[]>> = {
  'end-dirty': () => reasons({ ...ended, dirty: true, changed: 3 }),
  loop: () => reasons({ state: 'working', loop: { errors: 5 } }),
  'quiet-launch': () => reasons(launch),
  'long-turn': () => reasons({ state: 'working', turn: { long: true, elapsed_h: '47m' } }),
  attribution: () => reasons({ ...quiet, active: true }),
  collision: () => reasonsOf(twins),
};
const NOT_LISTED: Readonly<Record<string, () => readonly unknown[]>> = {
  // The page already leads with the question and its answers.
  ask: () =>
    reasons(
      { state: 'working' },
      { ask: true, asks: [{ id: 'q', harness: 'claude', session_id: 's1', question: 'Go?' }] },
    ),
  input: () => reasons({ state: 'needs_input' }),
  // Ready to wrap up.
  'end-clean': () => reasons({ ...ended, dirty: false }),
  // Board-wide notes, which belong to no one session.
  quota: () => reasons(quiet, { usage: [{ harness: 'claude', state: 'ok', fiveH: { pct: 95 } }] }),
  checkout: () =>
    reasonsOf(
      twins.map((row, index) => ({
        ...row,
        project: `p${String(index)}`,
        project_key: 'path:one',
        checkout_key: 'one',
      })),
    ),
  'stop-dirty': () => reasons({ ...quiet, dirty: true, changed: 2 }),
  'stop-clean': () => reasons({ ...quiet, dirty: false }),
  'stop-unknown': () => reasons(quiet),
  'end-unknown': () => reasons(ended),
  task: () => reasons({ state: 'working', tasks: [{ status: 'pending', subject: 'Next' }] }),
};

describe('a session Needs you lists says why on its page', () => {
  it.each([...KIND_LABELS.keys()])('a reader can tell what to do about %s', (kind) => {
    const listed = LISTED[kind];
    const build = listed ?? NOT_LISTED[kind];
    expect(build, `no board here decides whether ${kind} lists a session`).toBeDefined();
    const said = (build as () => readonly unknown[])() as unknown as readonly Row[];
    // A stop with uncommitted work also reads as evidence that disagrees, so it is listed as that.
    if (!listed) {
      expect(said.map((reason) => reason['kind'])).not.toContain(kind);
      return;
    }
    expect(said[0]).toMatchObject({ kind });
    expect(String(said[0]?.['label'])).not.toBe('');
    expect(String(said[0]?.['step'])).toMatch(/\.$/);
  });

  it('a reader is shown a reason for every session listed, and for no other', () => {
    const selection = attentionSelectionFor(worthALookBoard());
    const listed = [...(selection?.worthALook.keys() ?? [])].map(sessionKey);
    expect([...(selection?.reasons.keys() ?? [])].sort()).toEqual(listed.sort());
  });

  it('a reader of uncommitted work sees how many changes and which files', () => {
    const [reason] = reasons({
      ...ended,
      dirty: true,
      changed: 3,
      checkout_names: ['src/retry.ts', 'src/worker.ts'],
      git_reading: { read_at: GENERATED - 300, state: 'read' },
    });
    expect(reason).toMatchObject({
      label: 'Ended with uncommitted work',
      detail: '3 changes: src/retry.ts, src/worker.ts and 1 more · read 5 minutes ago',
      step: 'Open the session’s folder and commit the changes you want to keep.',
      log: false,
    });
  });

  it('a reader of failures hears that later calls worked, in the words of the row', () => {
    const [reason] = reasons({
      state: 'working',
      loop: { errors: 5, tool: 'mcp__claude_ai_Linear__CreateIssue', recovered: true },
    });
    expect(reason).toMatchObject({
      label: 'Repeated tool failures',
      detail: 'Linear · CreateIssue failed 5 times. Later calls worked.',
      log: true,
    });
  });

  it('a reader of quiet background work is told plainly what has no end and what Compass misses', () => {
    const [reason] = reasons(launch);
    expect(reason).toMatchObject({
      label: 'Background work with no recent activity',
      detail:
        '1 of 2 background tasks has no recorded end. Nothing recorded for 47 minutes. A server left running can also show here. Compass cannot see all work this session started.',
      step: 'Look in the session’s terminal to see whether it is still running.',
      log: false,
    });
  });

  it('a reader with two reasons gets both, the one that lists the session first', () => {
    const said = reasons({
      ...ended,
      dirty: true,
      changed: 1,
      loop: { errors: 5, tool: 'Bash' },
    });
    expect(said.map((reason) => reason.label)).toEqual([
      'Ended with uncommitted work',
      'Repeated tool failures',
    ]);
  });

  it('a reader is told a reason once when one session is published twice', () => {
    const row = { ...base, ...ended, dirty: true, changed: 2 };
    expect(reasonsOf([row, { ...row, project: 'other' }])).toHaveLength(1);
  });

  it('a reader of a shared label is not sent to a worktree the page does not show', () => {
    expect((reasonsOf(twins) as unknown as readonly Row[])[0]?.['step']).toBe(
      'Check the start time under the title to be sure this is the session you meant.',
    );
  });

  it('a reader is told nothing is hidden from Compass only when that is so', () => {
    const [reason] = reasons({ ...launch, delegated_visibility: 'full' });
    expect(reason?.detail).not.toContain('cannot see');
    expect(reason?.detail).not.toContain('latest one started');
  });

  it('a reader sees the reason leave with the listing', () => {
    expect(reasons({ ...ended, dirty: false, loop: { errors: 5, recovered: true } })).toEqual([]);
  });
});
