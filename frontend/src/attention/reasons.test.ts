import { describe, expect, it } from 'vitest';
import { worthALookBoard, GENERATED } from '../../test/worthALookBoard';
import { sessionKey, type Row } from '../observed';
import { attentionSelectionFor } from './select';
import { KIND_LABELS } from './text';
import { eachCase } from '../../test/cases';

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
      log: null,
    });
  });

  it(
    'a reader of an unreadable folder is told what to check',
    eachCase(
      [
        [{ changed: 3 }, '3 changes · the checkout could not be read; last read 5 minutes ago'],
        [{}, 'The checkout could not be read; last read 5 minutes ago'],
      ],
      (fields, detail) => {
        const [reason] = reasons({
          ...ended,
          dirty: true,
          ...fields,
          git_reading: { read_at: GENERATED - 300, state: 'unreadable' },
        });
        expect(reason).toMatchObject({
          detail,
          step: 'Check that the session’s folder is still there and can be opened.',
        });
      },
    ),
  );

  it('a reader of failures hears that later calls worked, in the words of the row', () => {
    const [reason] = reasons({
      state: 'working',
      loop: { errors: 5, tool: 'mcp__claude_ai_Linear__CreateIssue', recovered: true },
    });
    expect(reason).toMatchObject({
      label: 'Repeated tool failures',
      detail:
        '5 tool calls failed in a row, most recently Linear · CreateIssue. Later calls worked.',
      log: { needs: 'failure' },
    });
  });

  it(
    'a reader is sent only to a place their session has',
    eachCase(
      [
        [{ headless: false }, 'terminal'],
        [{ focusable: true }, 'terminal'],
        [{}, 'transcript'],
        [{ headless: true }, 'transcript'],
        [{ headless: false, ended_at: GENERATED - 50, state: 'idle' }, 'transcript'],
      ],
      (fields, place) => {
        const [reason] = reasons({ state: 'working', loop: { errors: 5 }, ...fields });
        expect(reason?.step).toBe(`Look at the last failure in the session’s ${place}.`);
      },
    ),
  );

  it(
    'a reader of background work can do the step',
    eachCase(
      [
        [{ headless: false }, 'Look in the session’s terminal to see whether it is still running.'],
        [
          { headless: true },
          'Check whether anything this session started is still running on this computer.',
        ],
      ],
      (fields, step) => {
        expect(reasons({ ...launch, ...fields })[0]?.step).toBe(step);
      },
    ),
  );

  it('a reader of quiet background work is told plainly what has no end and what Compass misses', () => {
    const [reason] = reasons(launch);
    expect(reason).toMatchObject({
      label: 'Background work with no recent activity',
      detail:
        '1 background task this session started has no recorded end. Nothing recorded for 47 minutes. A server left running can also show here. Compass cannot see all work this session started.',
      log: null,
    });
  });

  it(
    'a reader is given no count when the two counts contradict',
    eachCase(
      [
        [{ delegated_launches: 1, delegated_unpaired: 2 }],
        [{ delegated_launches: 0, delegated_unpaired: 1 }],
      ],
      (counts) => {
        const [reason] = reasons({ ...launch, ...counts });
        expect(reason?.detail).toMatch(
          /^Background work this session started has no recorded end\. /,
        );
        expect(reason?.detail).not.toMatch(/\d (of|background)/);
      },
    ),
  );

  it('a reader of two unfinished tasks sees the plural', () => {
    expect(reasons({ ...launch, delegated_unpaired: 2 })[0]?.detail).toContain(
      '2 background tasks this session started have no recorded end.',
    );
  });

  it(
    'a reader is told Compass may miss work unless all of it is seen',
    eachCase(
      [
        ['linked', false],
        ['recorded', false],
        ['partial', true],
        ['unattributed', true],
        ['not-recorded', true],
        [undefined, true],
        ['a-new-value', true],
      ],
      (visibility, limited) => {
        const [reason] = reasons({ ...launch, delegated_visibility: visibility });
        expect(reason?.detail.includes('Compass cannot see all work')).toBe(limited);
      },
    ),
  );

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

  it(
    'a reader of a shared label is sent only to what is shown',
    eachCase(
      [
        [
          {},
          'Check the session ID in Show technical details to be sure this is the session you meant.',
        ],
        [
          { started_at: GENERATED - 500 },
          'Check the start time under the title to be sure this is the session you meant.',
        ],
        [
          { first_prompt_at: GENERATED - 500, worktree: 'fix' },
          'Check the worktree and start time under the title to be sure this is the session you meant.',
        ],
        [
          { worktree: 'fix' },
          'Check the worktree under the title to be sure this is the session you meant.',
        ],
      ],
      (fields, step) => {
        const [first, second] = twins;
        const [reason] = reasonsOf([{ ...first, ...fields }, second as Row]);
        expect(reason?.step).toBe(step);
      },
    ),
  );

  it('a reader is told of a shared label beside the reason that lists the session', () => {
    const [first, second] = twins;
    const said = reasonsOf([{ ...first, loop: { errors: 5 } }, second as Row]);
    expect(said.map((reason) => reason.kind)).toEqual(['loop', 'collision']);
  });

  it('a reader of a stopped session is told of its uncommitted work as a second reason', () => {
    const said = reasons({ ...quiet, dirty: true, changed: 2, loop: { errors: 5 } });
    expect(said.map((reason) => reason.label)).toContain('Uncommitted work');
    expect(said.find((reason) => reason.kind === 'stop-dirty')?.detail).toBe('2 changes');
    expect(said[0]?.kind).not.toBe('stop-dirty');
  });

  it('a reader of a session that has not stopped is not told its work is left uncommitted', () => {
    const said = reasons({ state: 'working', dirty: true, changed: 2, loop: { errors: 5 } });
    expect(said.map((reason) => reason.kind)).not.toContain('stop-dirty');
  });

  it('a reader is told of a signal that only a second copy of the session carries', () => {
    const row = { ...base, ...ended, dirty: true, changed: 2 };
    const said = reasonsOf([row, { ...row, project: 'other', loop: { errors: 5 } }]);
    expect(said.map((reason) => reason.kind)).toEqual(['end-dirty', 'loop']);
  });

  it('a reader sees the reason leave with the listing', () => {
    expect(reasons({ ...ended, dirty: false, loop: { errors: 5, recovered: true } })).toEqual([]);
  });
});
