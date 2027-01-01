import { describe, expect, it } from 'vitest';
import { type WorkEntry, entryNumbering, workEntries } from '../intent/work';
import { driftReasons } from './level';
import { departureTitle, departureWhat, titledEntry } from './result';
import { CHECK_DOES_NOT_SHOW_IT, CONSISTENT, DEPARTURE, UNCITED, UNVERIFIABLE } from './sentences';
import { checkSupports, criterion } from './shape';
import { toolReportParts } from './workList';
import { eachCase } from '../../test/cases';

/* A tier 3 command and a tier 2 CI read carry a verdict the way a check does, and the page words them as what
   they are
   ([DEC-29](../../../docs/design-reading-a-session.md#dec-29-a-commands-result-is-evidence-by-tier-and-a-command-that-cannot-fail-never-passes)). */
const entry = (subject: string, result: string, extra: Partial<WorkEntry> = {}): WorkEntry =>
  ({
    id: `${subject}-1`,
    type: 'tool_report',
    subject,
    result,
    at: 150,
    resultAt: null,
    summary: 'make release',
    source: 'Claude Bash call and paired result',
    ...extra,
  }) as unknown as WorkEntry;

describe('a command or CI read in the shape contract', () => {
  function outcome(clause: string, fields: Record<string, unknown>, harness = 'claude') {
    const session = { harness, sid: 's' };
    const entries = workEntries(session, {
      facts: [
        {
          source_session: session,
          type: 'tool_report',
          fact_id: 'a',
          at: 150,
          result: 'passed',
          evidence: { source: 'Claude tool call' },
          ...fields,
        },
      ],
    });
    return criterion(
      'line_1',
      'Outcome',
      clause,
      { result: CONSISTENT, cites: ['a'] },
      entries,
      '',
      false,
      100,
    );
  }

  it(
    'shows the reader a wrapped read-only command as work without letting its saved pass prove an outcome',
    eachCase(
      [
        'env env env env cat f',
        'command env env env cat f',
        'env env env nice git status',
        'command env env env pytest',
        'xargs -n 1 git log',
        'nice xargs pytest',
      ],
      (summary) => {
        const session = { harness: 'claude', sid: 's' };
        for (const subject of ['command', 'check']) {
          const fact = {
            subject,
            summary,
            type: 'tool_report',
            source_session: session,
            result: 'passed',
            at: 150,
          };
          expect(workEntries(session, { facts: [fact] })[0]).toMatchObject({ work: true });
          for (const marker of [{}, { read_only: false }]) {
            expect(outcome('Tests pass', { ...fact, ...marker })).toMatchObject({
              result: UNVERIFIABLE,
              citedIds: [],
            });
          }
        }
      },
    ),
  );

  it(
    'lets the reader cite a saved write made by a sed script',
    eachCase(
      [
        "sed -n '1p;w out' input",
        "sed -n '1p;2w out' f",
        "sed -n -e'w out' input",
        "sed -n '-ew out' input",
        "sed -n '/foo bar/w out' f",
        "sed -n 's/a b/c/w out' f",
      ],
      (summary) => {
        for (const subject of ['command', 'check']) {
          expect(outcome('Done', { subject, summary })).toMatchObject({
            result: CONSISTENT,
            citedIds: ['a'],
          });
        }
      },
    ),
  );

  it(
    'tells the reader a saved lookup cannot prove an outcome without a server marker',
    eachCase(
      [
        'env nice -n 3 git status',
        'X=1 cat f',
        'env --unset NAME -- cat f',
        'rtk proxy cat f',
        'rtk read f',
        'ionice -c 2 cat f',
        'sudo -u joe cat f',
        'timeout -k 1 .5s cat f',
        'poetry run -- cat f',
        'pipenv run -- cat f',
        'pnpm exec -- cat f',
        'npx --yes cat f',
        'bunx cat f',
        'git branch --points-at HEAD main',
        'git -C . branch --points-at HEAD main',
        'git branch --points-at=HEAD main',
        'git --exec-path=/tmp status',
        'git --git-dir=.git status',
        'git -Csub status',
        'git -c color.ui=false status',
        'git -ccolor.ui=false status',
        'nice sleep 5',
        'seq 1 5',
        'test -f foo',
        'find . -name f',
        'tree .',
        'less f',
        'date -u',
        "gh api --jq='.[] | .id' repos/a/b/issues",
        "git -C 'my folder' --no-pager status",
        'gh api --hostname github.com -q . repos/a/b/issues',
        'git -C sub status',
        'git --no-pager log -1',
        'git -C sub branch --unknown',
        'git --no-pager branch --unknown',
        '/usr/bin/git branch --abbrev=8',
        '/usr/bin/git branch --unknown',
        '/bin/cat f',
        '/usr/bin/git status',
        'env rtk git branch --abbrev=8',
        'git branch --unknown old',
        'ls -la',
        'gh api --paginate repos/a/b/issues',
        'git branch --unknown',
        'sed --unknown 1p f',
        'sed 1p f',
        'command -- env rtk git branch -vv',
        'timeout 5 uv run --python 3.12 /usr/bin/git -C sub status',
      ],
      (summary) => {
        for (const subject of ['check', 'command']) {
          expect(outcome('Done', { subject, summary, cannot_fail: false })).toMatchObject({
            result: UNVERIFIABLE,
            citedIds: [],
            unloaded: 0,
          });
        }
      },
    ),
  );

  it(
    'keeps the reader’s saved read-only citation available without proving the outcome',
    eachCase(
      [
        'gh api repos/a/b/issues/1',
        'cat results.txt',
        'git status',
        'gh api -X GET repos/a/b/issues',
        'git branch --list main',
        'git branch --abbrev=8 --sort refname',
        'git branch --abbrev=8 --',
        'git branch --abbrev=8 --contains=HEAD main',
        'git branch --abbrev=8',
        'git branch --unknown',
        'sed --unknown 1p f',
        'sed -n 1p f',
        'sed 1p f',
      ],
      (summary) => {
        for (const harness of ['claude', 'codex']) {
          const session = { harness, sid: 's' };
          for (const listed of [{}, { listed_by_reader: true }]) {
            for (const flags of [{}, { cannot_fail: false }]) {
              for (const marker of [{}, { read_only: true }]) {
                const fact = { subject: 'check', summary, ...listed, ...flags, ...marker };
                const [saved] = workEntries(session, {
                  facts: [
                    {
                      ...fact,
                      source_session: session,
                      type: 'tool_report',
                      fact_id: 'a',
                      at: 150,
                      result: 'passed',
                    },
                  ],
                });
                expect(saved).toMatchObject({ id: 'a', work: false });
                if (saved) expect(checkSupports(saved, CONSISTENT, 100)).toBe(false);
                expect(outcome('Tests pass', fact, harness)).toMatchObject({
                  result: UNVERIFIABLE,
                  citedIds: [],
                  unloaded: 0,
                });
              }
            }
          }
        }
      },
    ),
  );

  it(
    'keeps the reader’s saved evidence for a command that may have changed something',
    eachCase(
      [
        { summary: 'gh api -X POST repos/a/b/issues' },
        { summary: 'gh api repos/a/b/issues extra' },
        { summary: 'nice -- -tool cat f' },
        { summary: 'find . -delete' },
        { summary: 'tree -o out' },
        { summary: 'less -o out f' },
        { summary: 'date -s tomorrow' },
        { summary: 'git branch --points-at HEAD -d old' },
        { summary: 'git branch --points-at=HEAD -qD old' },
        { summary: 'git -C . branch -qD old' },
        { summary: 'git -C . branch -u origin/main' },
        { summary: 'gh api graphql' },
        { summary: 'git branch --unset-upstream' },
        { summary: 'git branch --list -d old' },
        { summary: 'git branch --abbrev=8 --sort refname new' },
        { summary: 'git branch --format x newname' },
        { summary: "sed -n '1,2w out' f" },
        { summary: "sed -n '/x/w out' f" },
        { summary: "sed --expression='1w out' f" },
        { summary: 'sed -n 1w out f' },
        { summary: 'sed --in-place 1d f' },
        { summary: "sed -n 's/a/b/w out' f" },
        { summary: 'sed -n 1p f', multiline_sed_write: true },
        { summary: 'git -C sub log --output=file' },
        { summary: '/usr/bin/git --no-pager branch -d old' },
        { summary: 'command -- env rtk git status', output_redirected: true, cannot_fail: false },
        { summary: 'sed 1p f', output_redirected: true, cannot_fail: false },
        { summary: '/bin/sed -i 1d f', subject: 'command' },
        { summary: 'timeout 5 env pytest' },
        { summary: 'gh api repos/a/b/issues -f title=example' },
        { summary: 'git branch --abbrev=8 -d old' },
        { summary: 'git branch new' },
        { summary: 'sed -ni 1p f' },
        { summary: 'sed -n 1w out f', multiline_sed_write: true },
        { summary: 'cat f', output_redirected: true, cannot_fail: false },
        { summary: 'bazel test //...', listed_by_reader: true },
      ],
      (fact) => {
        expect(outcome('Done', { subject: 'check', ...fact })).toMatchObject({
          result: CONSISTENT,
          citedIds: ['a'],
        });
      },
    ),
  );

  it('respects the current classification and requires more than a redirect flag for a saved write', () => {
    for (const fields of [
      { summary: 'ls -la', read_only: true },
      { summary: 'cat f', output_redirected: true },
    ]) {
      expect(outcome('Done', { subject: 'check', ...fields }).result).toBe(UNVERIFIABLE);
    }
    expect(
      outcome('Done', { subject: 'check', summary: 'sed -n 1p f', read_only: false }).result,
    ).toBe(CONSISTENT);
  });

  it('shows the reader only the history of a deleted artifact after later commands', () => {
    const deleted = {
      subject: 'command',
      created_artifact: true,
      creation_reversal: 'deleted',
      changed_after: true,
    };
    for (const line of [
      'Release v1 was created',
      'Issue #2 has been created.',
      'İssue #2 was created',
      'ıssue #2 was created',
      'Project İtem #2 was created',
      'Project ıtem #2 was created',
      'The project Démo was created',
    ]) {
      expect(outcome(line, deleted)).toMatchObject({ result: CONSISTENT, citedIds: ['a'] });
    }
    expect(outcome('Issue #2 was created and remains available', deleted)).toMatchObject({
      result: UNVERIFIABLE,
      citedIds: [],
    });
    expect(
      outcome('Release v1 is still available at the URL where it was created', deleted),
    ).toMatchObject({ result: UNVERIFIABLE, citedIds: [] });
  });

  it('lets the reader distinguish creation from current availability', () => {
    const release = { subject: 'command', created_artifact: true, before_last_change: true };
    const closed = { subject: 'pr', creation_reversal: 'closed' };
    expect(outcome('Release v1 is available', release)).toMatchObject({
      result: CONSISTENT,
      citedIds: ['a'],
    });
    expect(
      outcome('Release v1 is available', { ...release, creation_reversal: 'deleted' }),
    ).toMatchObject({ result: UNVERIFIABLE, citedIds: [] });
    expect(outcome('PR #2 is open', closed)).toMatchObject({ result: UNVERIFIABLE, citedIds: [] });
    expect(outcome('PR #2 was created', closed)).toMatchObject({
      result: CONSISTENT,
      citedIds: ['a'],
    });
  });

  it(
    'lets the reader cite the write a sed script was parsed to make',
    eachCase(
      ["sed -n '# print 1w out' input", "sed --quiet -e '# note w out' input"],
      (summary) => {
        expect(
          outcome('Write the file', { subject: 'command', summary, multiline_sed_write: true }),
        ).toMatchObject({ result: CONSISTENT, citedIds: ['a'] });
      },
    ),
  );

  it('gives the reader no citation for a check marked unable to fail', () => {
    const fact = { subject: 'check', summary: 'pytest', listed_by_reader: true, cannot_fail: true };
    expect(outcome('Tests pass', fact)).toMatchObject({
      result: UNVERIFIABLE,
      citedIds: [],
    });
    const session = { harness: 'claude', sid: 's' };
    expect(
      workEntries(session, {
        facts: [{ ...fact, type: 'tool_report', source_session: session }],
      })[0]?.work,
    ).toBe(false);
    expect(outcome('Tests pass', { ...fact, cannot_fail: false })).toMatchObject({
      result: CONSISTENT,
      citedIds: ['a'],
    });
    expect(
      outcome('Tests pass', { subject: 'ci_command', summary: 'gh pr checks 1' }),
    ).toMatchObject({ result: CONSISTENT, citedIds: ['a'] });
  });

  it('keeps a stale check from supporting the reader’s line even with a creation flag', () => {
    expect(
      outcome('Tests pass', {
        subject: 'check',
        summary: 'pytest',
        created_artifact: true,
        before_last_change: true,
      }),
    ).toMatchObject({ result: UNVERIFIABLE, citedIds: [] });
  });

  it('resolves a loaded read without counting it as work or a forced exit', () => {
    const session = { harness: 'claude', sid: 's' };
    const fact = {
      source_session: session,
      type: 'tool_report',
      at: 150,
      result: 'passed',
      evidence: { source: 'Claude tool call' },
    };
    const entries = workEntries(session, {
      facts: [
        {
          ...fact,
          fact_id: 'read',
          subject: 'command',
          summary: 'gh issue view 1',
          read_only: true,
        },
        { ...fact, fact_id: 'test', subject: 'check', summary: 'pytest' },
      ],
    });
    const resolve = (cites: string[]) =>
      criterion(
        'goal',
        'Goal',
        'Tests pass',
        { result: CONSISTENT, cites },
        entries,
        '',
        false,
        100,
      );
    expect(resolve(['read'])).toMatchObject({
      why: CHECK_DOES_NOT_SHOW_IT,
      citedIds: [],
      unloaded: 0,
    });
    expect(resolve(['read', 'test'])).toMatchObject({ citedIds: ['test'], unloaded: 0 });
    expect(resolve(['missing'])).toMatchObject({ why: UNCITED, unloaded: 1 });
    expect(entries[0]?.work).toBe(false);
    expect(entries[0]?.cannotFail).toBeUndefined();
    expect(entryNumbering(session, { entries }, {}).all.map((row) => row.id)).toEqual(['test']);
  });

  it(
    'keeps a saved lookup out of the reader’s evidence',
    eachCase(['command', 'check'], (subject) => {
      const session = { harness: 'claude', sid: 's' };
      for (const cannot_fail of [undefined, false, true]) {
        const [row] = workEntries(session, {
          facts: [
            {
              source_session: session,
              type: 'tool_report',
              subject,
              summary: 'gh issue view 1',
              listed_by_reader: subject === 'check',
              cannot_fail,
              result: 'passed',
              at: 150,
            },
          ],
        });
        expect(row?.work).toBe(false);
        expect(row && checkSupports(row, CONSISTENT, 100)).toBe(false);
      }
    }),
  );

  it(
    'lets the reader count a genuine check or CI read',
    eachCase(
      [
        ['check', 'pytest'],
        ['ci_command', 'gh pr checks 1'],
      ],
      (subject, summary) => {
        const session = { harness: 'claude', sid: 's' };
        const [row] = workEntries(session, {
          facts: [
            {
              source_session: session,
              type: 'tool_report',
              subject,
              summary,
              listed_by_reader: subject === 'check',
              result: 'passed',
              at: 150,
            },
          ],
        });
        expect(row?.work).toBe(true);
        expect(row && checkSupports(row, CONSISTENT, 100)).toBe(true);
      },
    ),
  );

  it('lets the reader keep a verified creation after a later write', () => {
    const session = { harness: 'claude', sid: 's' };
    const fact = {
      source_session: session,
      type: 'tool_report',
      subject: 'command',
      at: 150,
      result: 'passed',
      changed_after: true,
      created_artifact: true,
      before_last_change: true,
    };
    const [creation] = workEntries(session, { facts: [fact] });
    expect(creation && checkSupports(creation, CONSISTENT, 100)).toBe(true);
    expect(creation && checkSupports(creation, CONSISTENT, 151)).toBe(false);
    const [plain] = workEntries(session, {
      facts: [{ ...fact, changed_after: false, created_artifact: false }],
    });
    expect(plain && checkSupports(plain, CONSISTENT, 100)).toBe(false);
  });

  it(
    'lets a command or CI read carry a consistent or a departure',
    eachCase(['command', 'ci_command'], (subject) => {
      expect(checkSupports(entry(subject, 'passed'), CONSISTENT, 100)).toBe(true);
      expect(checkSupports(entry(subject, 'failed'), DEPARTURE, 100)).toBe(true);
    }),
  );

  it(
    'lets a command or CI read carry nothing once it cannot fail',
    eachCase(['command', 'ci_command'], (subject) => {
      const forced = entry(subject, 'passed', { cannotFail: true });
      expect(checkSupports(forced, CONSISTENT, 100)).toBe(false);
      expect(checkSupports(forced, DEPARTURE, 100)).toBe(false);
    }),
  );
});

describe('a departure that rests on a command', () => {
  const failed = entry('command', 'failed');
  it('prefers a failed command to the first entry', () => {
    const said = entry('x', '', { type: 'agent_message', subject: '' });
    expect(titledEntry([said, failed])).toBe(failed);
  });
  it('names a command, never a check or the record', () => {
    expect(departureTitle([failed])).toMatch(/^A command exited non-zero at /);
    expect(departureWhat([failed])).toMatch(/a command exited non-zero: make release\.$/);
    const ci = entry('ci_command', 'failed', { summary: 'gh pr checks 7' });
    expect(departureTitle([ci])).toMatch(/^A CI check failed at /);
  });
});

describe('a failed command or CI read that holds the live floor', () => {
  const reasons = (fact: WorkEntry) =>
    driftReasons('not_enough', ['failed-check'], [fact.id], [fact], new Map(), new Set(), 1000)
      .blockers;
  it('is worded as itself and says its entry is listed', () => {
    expect(reasons(entry('command', 'failed'))).toEqual([
      expect.stringMatching(/^Command make release exited non-zero .* ago/),
    ]);
    expect(reasons(entry('ci_command', 'failed', { summary: 'gh pr checks 7' }))).toEqual([
      expect.stringMatching(/^CI check gh pr checks 7 failed .* ago/),
    ]);
    expect(reasons(entry('command', 'failed')).join()).not.toMatch(/not listed/);
  });
});

describe('a CI poll of a pull request the session is not bound to', () => {
  const unbound = entry('command', 'passed', {
    resultSource: 'flag',
    cannotFail: true,
    resultReason: 'ci_poll_unbound',
    summary: 'gh pr checks 99 --repo other/old',
  });
  it('keeps its exit status and says why it counts for nothing', () => {
    expect(toolReportParts(unbound).notes).toEqual([
      'exited 0; Compass does not know what it checks',
      'a CI poll of a pull request or repository this session is not bound to',
    ]);
    expect(checkSupports(unbound, CONSISTENT, 100)).toBe(false);
  });
  it('still gives a forced status its own reason', () => {
    const forced = entry('command', 'not-recorded', { cannotFail: true });
    expect(toolReportParts(forced).notes.at(-1)).toBe(
      'a later command forces the exit status to 0',
    );
  });
});
