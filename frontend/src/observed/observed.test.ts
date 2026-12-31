import { describe, expect, it } from 'vitest';
import declared from '../../test/fixtures/declared-sessions.json';
import { projectStatusBoard } from '../../test/project_boards';
import { delegatedWork, finishedRunAt, observe, pageTitleOf, readHint, sessionStop } from './index';

/* What the model says, written out, so the differential test against the legacy file is not the only
   oracle: the rules a reader depends on, each with the payload that proves it. */

const NOW = 10_000;
const board = (sessions: unknown[], extra: Record<string, unknown> = {}) => ({
  generated: NOW,
  sessions,
  ...extra,
});

describe('identity is the harness and the sid together', () => {
  it('keeps one sid under two harnesses as two sessions and attributes a request to the pair it names', () => {
    const model = observe(
      board(
        [
          { harness: 'claude', sid: 'shared', project: 'p', state: 'idle' },
          { harness: 'codex', sid: 'shared', project: 'p', state: 'idle' },
        ],
        {
          ask: true,
          asks: [{ id: 'a', harness: 'codex', session_id: 'shared', question: 'Approve?' }],
        },
      ),
    );
    expect(model.sessions.map((row) => [row.harness, row.askKnown])).toEqual([
      ['claude', false],
      ['codex', true],
    ]);
  });

  it('attributes a request that names no harness to nobody when two harnesses carry the sid, and says so on the board', () => {
    const model = observe(
      board(
        [
          { harness: 'claude', sid: 'shared', project: 'p' },
          { harness: 'codex', sid: 'shared', project: 'p' },
        ],
        { ask: true, asks: [{ id: 'a', session_id: 'shared', question: 'Approve?' }] },
      ),
    );
    expect(model.sessions.every((row) => !row.askKnown)).toBe(true);
    expect(model.boardRisks.map((risk) => [risk.kind, risk.title])).toContainEqual([
      'ask',
      'Exact request without an identified session',
    ]);
  });

  it('keeps a sid with colons and a missing harness exactly as published', () => {
    const model = observe(
      board([
        { sid: 'a:b:c', project: 'p' },
        { harness: 'claude', sid: 'a:b:c', project: 'p' },
      ]),
    );
    expect(model.sessions.map((row) => [row.harness, row.sid])).toEqual([
      ['', 'a:b:c'],
      ['claude', 'a:b:c'],
    ]);
  });
});

describe('an end is only what was observed', () => {
  it('counts only the observed stop as Quiet and still puts it in the close-the-loop queue', () => {
    const model = observe(projectStatusBoard);
    expect.soft(model.totals.quiet).toBe(1);
    expect(model.coverage.observed).toBe(
      '1 of 3 sessions carry a subject: 0 waiting on you · 0 at risk · 1 to close the loop.',
    );
    expect(model.coverage.quiet).toBe(
      'The other 2: 1 moving · 1 in no counted state; of these, 0 partially read.',
    );
  });

  it('counts only the working child as moving when its parent is waiting on it', () => {
    expect(observe(declared.payload).coverage.quiet).toBe(
      'The other 3: 1 moving · 2 in no counted state; of these, 0 partially read.',
    );
  });

  it('retires the state word on a session with an end stamp, and leaves a session without one in the state it published', () => {
    const model = observe(
      board([
        {
          harness: 'claude',
          sid: 'ended',
          project: 'p',
          state: 'working',
          active: true,
          ended_at: NOW - 60,
        },
        { harness: 'claude', sid: 'silent', project: 'p', state: 'working', active: true },
      ]),
    );
    const [ended, silent] = model.sessions;
    expect(ended).toMatchObject({
      isEnded: true,
      isWorking: false,
      isLive: false,
      isActive: false,
    });
    expect(silent).toMatchObject({ isEnded: false, isWorking: true, isLive: true, isActive: true });
    expect(ended?.landing.endKind).toBe('session-end');
    expect(silent?.landing.endKind).toBe('running');
  });

  it('does not read a zero, negative or non-numeric end stamp as an end', () => {
    const model = observe(
      board([
        { harness: 'a', sid: '1', ended_at: 0 },
        { harness: 'a', sid: '2', ended_at: -4 },
        { harness: 'a', sid: '3', ended_at: '5' },
      ]),
    );
    expect(model.sessions.map((row) => row.isEnded)).toEqual([false, false, false]);
  });

  it('keeps a held request active on an ended session, because the request has a lifecycle of its own', () => {
    const model = observe(
      board([{ harness: 'claude', sid: 's', project: 'p', state: 'idle', ended_at: NOW - 5 }], {
        ask: true,
        asks: [{ id: 'a', harness: 'claude', session_id: 's', question: 'Still there?' }],
      }),
    );
    expect(model.sessions[0]).toMatchObject({
      isEnded: true,
      askKnown: true,
      isActive: true,
      isNeeds: false,
    });
  });

  it('names the three ways an idle session is silent apart, and never a completion nobody observed', () => {
    const model = observe(
      board([
        { harness: 'claude', sid: 'stopped', state: 'idle', finished_at: NOW - 30 },
        { harness: 'claude', sid: 'plain', state: 'idle' },
        { harness: 'claude', sid: 'scan', state: 'idle', acquisition: 'scan-only' },
      ]),
    );
    expect(model.sessions.map((row) => row.landing.endKind)).toEqual([
      'turn-stop',
      'idle-unknown',
      'unobservable',
    ]);
    expect(model.sessions[1]?.landing).toMatchObject({
      endKnown: false,
      endText: 'Idle with completion unknown: no stop and no end was observed',
      claimKind: 'none',
      claimText: 'Nothing has claimed this session finished',
    });
    // Nothing corroborates the agent's own account, and the model says why instead of leaving a blank.
    expect(model.sessions[1]?.landing.independentKnown).toBe(false);
    expect(model.sessions[1]?.landing.independentText).toContain('Git state was not measured');
  });
});

describe('a session that opened with a command is worded the same on its row as on its page', () => {
  it('says it was not named, not that no title was published', () => {
    const [row] = observe(
      board([
        {
          harness: 'claude',
          sid: 'g',
          project: 'p',
          state: 'idle',
          first_prompt: '/goal a file exists',
          first_prompt_control: true,
        },
      ]),
    ).sessions;
    expect(row).toMatchObject({
      titleText: 'No name: the session opened with a command',
      titleKnown: false,
    });
  });
});

describe('a fact that was not measured says why, and never reads as a figure', () => {
  const [row] = observe(
    board([{ harness: 'cursor', sid: 's', project: 'p', state: 'working' }]),
  ).sessions;

  it('words every absence', () => {
    expect(row).toMatchObject({
      titleText: 'Title not published',
      titleKnown: false,
      rateText: 'Token rate not reported',
      rateKnown: false,
      waitedText: 'Wait duration not published',
      waitedKnown: false,
      whereText: 'Exact location not published',
      nextText: 'No pending step published',
      gitText: 'Git state was not measured',
      outcomeText: 'No stop or end observed',
      stuckText: 'No stuck signal published',
      askText: 'No exact request published',
      ownGoalText: 'This session published no goal',
    });
    expect(row?.blockText).toBe('Harness does not report blocks');
  });

  it('counts a rate only when the harness reports one and no source gap says otherwise', () => {
    const payload = (gaps: unknown[]) =>
      board([{ harness: 'claude', sid: 's', rate_per_min: 1234.4, source_gaps: gaps }], {
        harnesses: [{ key: 'claude', reports_rate: true, reports_needs_input: true }],
      });
    expect(observe(payload([])).sessions[0]).toMatchObject({
      rateKnown: true,
      rateText: '1,234 /m',
    });
    expect(observe(payload(['token accounting'])).sessions[0]).toMatchObject({ rateKnown: false });
    expect(observe(payload(['block state'])).sessions[0]).toMatchObject({
      blockText: 'Block state could not be read',
    });
  });

  it('tells a harness that reports no blocks apart from one that reports none', () => {
    const none = observe(
      board([{ harness: 'claude', sid: 's', state: 'idle' }], {
        harnesses: [{ key: 'claude', reports_needs_input: true }],
      }),
    );
    expect(none.sessions[0]).toMatchObject({ blockText: 'No reported block', blockKnown: true });
    const unreadable = observe(
      board([{ harness: 'claude', sid: 's', state: 'idle' }], {
        harnesses: [{ key: 'claude', error: 'x', reports_needs_input: true }],
      }),
    );
    expect(unreadable.sessions[0]).toMatchObject({
      blockText: 'Harness does not report blocks',
      blockKnown: false,
    });
  });
});

describe('the counts are read from the rows the page renders', () => {
  const model = observe(
    board([
      {
        harness: 'claude',
        sid: 'a',
        project: 'p',
        state: 'working',
        active: true,
        subagents: [{}, {}],
      },
      { harness: 'claude', sid: 'b', project: 'p', state: 'needs_input' },
      { harness: 'claude', sid: 'c', project: 'q', state: 'idle', ended_at: 5 },
      { harness: 'claude', sid: 'd', project: 'q', state: 'idle' },
    ]),
  );

  it('derives every total from the session list', () => {
    expect(model.totals).toMatchObject({
      sessions: 4,
      running: 1,
      needs: 1,
      ended: 1,
      quiet: 0,
      subagents: 2,
    });
    expect(model.counters.map((counter) => [counter.label, counter.value])).toEqual([
      ['EXACT REQUESTS', 0],
      ['REPORTED BLOCKS', 1],
    ]);
  });

  it('orders the active lane gate-first and the history lane by nearest activity, then sid', () => {
    const lanes = observe(
      board([
        { harness: 'h', sid: 'w2', state: 'working', last_activity: 1 },
        { harness: 'h', sid: 'g', state: 'needs_input' },
        { harness: 'h', sid: 'w1', state: 'working', last_activity: 1 },
        { harness: 'h', sid: 'old', state: 'idle', last_activity: 5 },
        { harness: 'h', sid: 'new', state: 'idle', last_activity: 9 },
      ]),
    );
    expect(lanes.active.map((row) => row.sid)).toEqual(['g', 'w1', 'w2']);
    expect(lanes.history.map((row) => row.sid)).toEqual(['new', 'old']);
  });

  it('counts a repeated session once in the shared label note on Sessions and Projects', () => {
    const unknown = { harness: 'claude', sid: 'same', project: 'shared', state: 'idle' };
    const measured = {
      ...unknown,
      sid: 'measured',
      project_key: 'path:shared',
      project_identity_source: 'working directory path',
    };
    const repeated = observe(board([unknown, { ...unknown }]));
    expect(repeated.sessions.every((row) => !row.sharedLabelKnown)).toBe(true);
    expect(repeated.projects[0]?.sharedLabelKnown).toBe(false);
    const mixed = observe(board([unknown, { ...unknown }, measured]));
    const note = 'Location not measured for 1 session with this display label';
    expect(mixed.sessions[0]?.sharedLabelText).toBe(note);
    expect(mixed.projects[0]?.sharedLabelText).toBe(note);
    const otherHarness = observe(board([unknown, { ...unknown, harness: 'codex' }]));
    expect(otherHarness.projects[0]?.sharedLabelText).toBe(
      'Location not measured for 2 sessions with this display label',
    );
    const otherLocation = { ...measured, sid: 'other', project_key: 'path:other' };
    const locations = observe(board([measured, { ...measured }, otherLocation]));
    expect(locations.sessions[0]?.sharedLabelText).toBe(
      '2 sessions share this display label across 2 measured locations',
    );
    expect(locations.projects[0]?.sharedLabelText).toBe(
      '2 sessions share this display label across 2 measured locations',
    );
  });

  it('ranks projects needs-first and states an unmeasured shared label, but not for a blank label', () => {
    const grouped = observe(
      board([
        { harness: 'h', sid: '1', project: 'same', state: 'idle' },
        { harness: 'h', sid: '2', project: 'same', state: 'idle' },
        { harness: 'h', sid: '3', project: '', state: 'idle' },
        { harness: 'h', sid: '4', project: '', state: 'idle' },
        { harness: 'h', sid: '5', project: 'needy', state: 'needs_input' },
      ]),
    );
    expect(grouped.projects.map((project) => project.key)).toEqual(['needy', '', 'same']);
    expect(
      grouped.boardRisks.filter((risk) => risk.kind === 'collision').map((risk) => risk.identity),
    ).toEqual(['same display label']);
    expect(grouped.sessions[0]?.sharedLabelText).toBe(
      'Location not measured for 2 sessions with this display label',
    );
  });
});

describe('delegated work states what it cannot see', () => {
  it('says not measured when the counts are not integers', () => {
    expect(delegatedWork({ delegated_launches: null }, NOW)).toEqual({
      draw: false,
      risky: false,
      text: 'Delegated work: not measured; Compass cannot see work this session started.',
    });
    expect(delegatedWork({ delegated_launches: 2, delegated_unpaired: -1 }, NOW).text).toContain(
      'not measured',
    );
  });

  it('does not put an ended session at risk for a launch with no recorded completion', () => {
    const row = {
      delegated_launches: 1,
      delegated_unpaired: 1,
      delegated_quiet_since: NOW - 9000,
      ended_at: NOW - 60,
    };
    const ended = delegatedWork(row, NOW);
    expect(ended).toMatchObject({ draw: true, risky: false });
    expect(ended.text).toContain('has no recorded completion');
    expect(ended.text).not.toContain('Nothing recorded for');
    expect(delegatedWork({ ...row, ended_at: null }, NOW).risky).toBe(true);
  });

  it('gives a long quiet spell in hours and a short one in minutes', () => {
    const row = { delegated_launches: 1, delegated_unpaired: 1 };
    const said = (seconds: number) =>
      delegatedWork({ ...row, delegated_quiet_since: NOW }, NOW + seconds).text;
    expect(said(707 * 60)).toContain('Nothing recorded for 11 hours 47 minutes.');
    expect(said(45 * 60)).toContain('Nothing recorded for 45 minutes.');
  });

  it('draws only where a launch was recorded, and is risky only after half an hour of silence with an unpaired launch', () => {
    const row = { delegated_launches: 1, delegated_unpaired: 1, delegated_visibility: 'partial' };
    const quiet = delegatedWork({ ...row, delegated_quiet_since: NOW - 1800 }, NOW);
    expect(quiet).toMatchObject({ draw: true, risky: true });
    expect(quiet.text).toContain('Nothing recorded for 30 minutes.');
    expect(quiet.text).toContain('Compass cannot see all work this session started.');
    expect(delegatedWork({ ...row, delegated_quiet_since: NOW - 1799 }, NOW).risky).toBe(false);
    expect(
      delegatedWork({ ...row, delegated_unpaired: 0, delegated_quiet_since: NOW - 9000 }, NOW)
        .risky,
    ).toBe(false);
    expect(delegatedWork({ ...row, delegated_launches: 0, delegated_unpaired: 0 }, NOW).draw).toBe(
      false,
    );
  });
});

describe('a turn stop is the hook’s, or the transcript’s named as the transcript’s', () => {
  it('prefers the hook, and reads the transcript stop for Claude Code and Codex, which record one', () => {
    expect(sessionStop({ harness: 'claude', finished_at: 5, turn_end_at: 9 })).toEqual({
      at: 5,
      kind: 'hook',
    });
    expect(sessionStop({ harness: 'claude', turn_end_at: 9 })).toEqual({
      at: 9,
      kind: 'transcript',
    });
    // Owner, 2026-11-02: Codex's recorded turn finish is a stop too.
    expect(sessionStop({ harness: 'codex', turn_end_at: 9 })).toEqual({
      at: 9,
      kind: 'transcript',
    });
    expect(sessionStop({ harness: 'antigravity', turn_end_at: 9 })).toBeNull();
  });

  it('shows a finished Kimi turn and names Kimi Code’s own record', () => {
    expect(sessionStop({ harness: 'kimi', turn_end_at: 9 })).toEqual({
      at: 9,
      kind: 'transcript',
    });
    const [row] = observe(
      board([{ harness: 'kimi', sid: 's', project: 'p', state: 'idle', turn_end_at: 9 }]),
    ).sessions;
    expect(row?.outcomeText).toContain("Turn stop in Kimi Code's session record");
    // Kimi is read by scanning, so the row must not also say no turn end can be observed.
    const scanned = observe(
      board([
        {
          harness: 'kimi',
          sid: 's',
          project: 'p',
          state: 'idle',
          turn_end_at: 9,
          acquisition: 'scan-only',
        },
      ]),
    ).sessions[0];
    expect(scanned?.scanOnly).toBe(false);
    expect(row?.landing.endText).toBe(
      "Kimi Code's session record shows the last turn finished; no session end was observed",
    );
  });

  it('says no turn end can be observed only of a Kimi session whose log was not read', () => {
    const scanned = (harness: string, source_gaps: readonly string[]) => {
      const [row] = observe(
        board([
          {
            harness,
            sid: 's',
            project: 'p',
            state: 'idle',
            acquisition: 'scan-only',
            source_gaps,
          },
        ]),
      ).sessions;
      return [row?.scanOnly, row?.landing.endKind];
    };
    expect(scanned('kimi', [])).toEqual([false, 'idle-unknown']);
    expect(scanned('kimi', ['block state'])).toEqual([false, 'idle-unknown']);
    expect(scanned('kimi', ['block state', 'message history'])).toEqual([true, 'unobservable']);
    expect(scanned('goose', [])).toEqual([true, 'unobservable']);
  });

  it('says a Qwen Code hook is what is missing, not that no event can reach the row', () => {
    const landed = (over: Record<string, unknown>) =>
      observe(board([{ harness: 'qwen', sid: 's', project: 'p', state: 'idle', ...over }]))
        .sessions[0]?.landing;
    expect(landed({ acquisition: 'scan-only' })?.endText).toBe(
      'No Qwen Code hook has reached Compass for this session, so no stop or end can be observed',
    );
    expect(landed({ acquisition: null })?.endKind).toBe('idle-unknown');
    expect(landed({ acquisition: 'event', finished_at: 9 })?.endText).toBe(
      'A turn stop was observed; no session end was',
    );
    // Its file records no turn end, so a value there is not one.
    expect(sessionStop({ harness: 'qwen', turn_end_at: 9 })).toBeNull();
  });

  it('does not offer a reading at a Kimi turn stop', () => {
    expect(readHint({ harness: 'kimi', state: 'idle', turn_end_at: 9 })).toBe('');
  });

  it('names the record a recorded stop came from, and never calls a Codex rollout a Claude Code transcript', () => {
    const stopped = (harness: string) =>
      observe(board([{ harness, sid: 's', project: 'p', state: 'idle', turn_end_at: 9 }]))
        .sessions[0];
    expect(stopped('claude')?.outcomeText).toContain("Turn stop in Claude Code's transcript");
    expect(stopped('codex')?.outcomeText).toContain("Turn stop in Codex's rollout");
    expect(stopped('codex')?.landing.endText).toBe(
      "Codex's rollout shows the last turn finished; no session end was observed",
    );
    expect(stopped('claude')?.landing.endText).toBe(
      "Claude Code's transcript shows the last turn finished; no session end was observed",
    );
  });

  it('says what an analysis will read before the press, and nothing where the server would refuse', () => {
    expect(readHint({ harness: 'claude', state: 'working' })).toBe(
      'Reads the work so far; the session is still running.',
    );
    expect(readHint({ harness: 'claude', state: 'idle', ended_at: 4 })).toBe(
      'Reads the session up to its end against your goal.',
    );
    expect(readHint({ harness: 'claude', state: 'idle', finished_at: 4 })).toBe(
      'Reads the session up to its last turn against your goal.',
    );
    expect(readHint({ harness: 'codex', state: 'idle', finished_at: 4 })).toBe(
      'Reads the session up to its last turn against your goal.',
    );
    expect(readHint({ harness: 'codex', state: 'idle', turn_end_at: 4 })).toBe(
      'Reads the session up to its last turn against your goal.',
    );
    expect(readHint({ harness: 'antigravity', state: 'idle', finished_at: 4 })).toBe('');
  });

  it('says an idle Claude Code or Codex session with no recorded finish is read up to its last entry', () => {
    const line =
      'Reads the session up to its last recorded entry; its last turn was not recorded as finished.';
    expect(readHint({ harness: 'claude', state: 'idle' })).toBe(line);
    expect(readHint({ harness: 'claude', state: 'idle', acquisition: 'scan-only' })).toBe(line);
    expect(readHint({ harness: 'codex', state: 'idle' })).toBe(line);
    // Another harness is still withheld there, so it is told nothing about what would be read.
    expect(readHint({ harness: 'antigravity', state: 'idle' })).toBe('');
  });
});

describe('an unreadable payload is an empty model, never an exception', () => {
  it.each([null, undefined, [], 'x', 7, {}, { sessions: 'x' }, { sessions: [null, 3, 'x', []] }])(
    '%j',
    (payload) => {
      const model = observe(payload);
      expect(model.sessions).toEqual([]);
      expect(model.totals.sessions).toBe(0);
      // Zero rows is a measured zero here, and the caller distinguishes an absent collection itself.
      expect(model.coverage.observed).toContain('0 of 0 sessions carry a subject');
    },
  );
});

describe('the session heading stands in for an identifier-only title', () => {
  const row = (extra: Record<string, unknown>) => ({
    harness: 'claude',
    sid: 'abc12345',
    title: 'DRC-4929',
    ...extra,
  });
  it('prefers the first prompt to the last one', () => {
    expect(
      pageTitleOf(
        row({
          first_prompt: 'Fix the flaky http test',
          first_prompt_at: 1,
          last_prompt: 'ok go on',
        }),
      ),
    ).toBe('Fix the flaky http test');
  });
  it('skips a copied first prompt', () => {
    expect(
      pageTitleOf(
        row({
          first_prompt: 'copied words',
          copied_prompts: [{ quoted_as: ['first_prompt'] }],
          last_prompt: 'later words',
        }),
      ),
    ).toBe('later words');
  });
  it('skips a control first prompt', () => {
    expect(
      pageTitleOf(
        row({ first_prompt: '/clear', first_prompt_control: true, last_prompt: 'later words' }),
      ),
    ).toBe('later words');
  });
  it('replaces a UUID title and a title equal to the sid', () => {
    expect(
      pageTitleOf(
        row({ title: '3f2b8c1e-1111-4222-8333-444455556666', first_prompt: 'Real words' }),
      ),
    ).toBe('Real words');
    expect(pageTitleOf(row({ title: 'abc12345', first_prompt: 'Real words' }))).toBe('Real words');
  });
  it('keeps a real title that has the shape of a short hyphenated word', () => {
    for (const title of ['gpt-4', 'utf-8', 'x-1']) {
      expect(pageTitleOf(row({ title, first_prompt: 'Other words' }))).toBe(title);
    }
  });
  it('keeps a real title and cuts a long line at 120 characters', () => {
    expect(pageTitleOf(row({ title: 'Ship the redesign', first_prompt: 'x' }))).toBe(
      'Ship the redesign',
    );
    const long = pageTitleOf(row({ first_prompt: 'a'.repeat(200) }));
    expect(long).toHaveLength(120);
    expect(long.endsWith('…')).toBe(true);
  });
});

describe('a quiet Codex exec run with a standing stop', () => {
  const session = {
    harness: 'codex',
    sid: 'exec',
    project: 'p',
    state: 'idle',
    headless: true,
    turn_end_at: NOW - 600,
    last_activity: NOW - 60,
    state_detail: 'run finished',
  };
  it('names the finished run and ages its validated stop instead of its last activity', () => {
    expect(observe(board([session])).sessions[0]?.nowText).toBe('run finished 10m ago');
  });
  it('does not let an unfinished plan step obscure the finished run', () => {
    expect(
      observe(board([{ ...session, tasks: [{ status: 'in_progress', subject: 'Old plan step' }] }]))
        .sessions[0]?.nowText,
    ).toBe('run finished 10m ago');
  });
  it('keeps interactive, unknown and other harness quiet readings', () => {
    for (const row of [
      { ...session, headless: false },
      { ...session, headless: null },
      { ...session, harness: 'claude' },
    ]) {
      expect(observe(board([row])).sessions[0]?.nowText).toBe('last active 1m ago');
    }
  });
  it('does not call an unread or resumed run finished', () => {
    expect(observe(board([{ ...session, turn_end_at: null }])).sessions[0]?.nowText).toBe(
      'last active 1m ago',
    );
    expect(
      observe(board([{ ...session, state: 'working', state_detail: 'generating' }])).sessions[0]
        ?.nowText,
    ).toBe('generating');
  });
  it('states the finish without manufacturing an age if there is no board clock', () => {
    expect(observe({ sessions: [session] }).sessions[0]?.nowText).toBe('run finished');
  });
  it('keeps an owned exact request ahead of the finished-run activity reading', () => {
    const model = observe(
      board([{ ...session, state_detail: 'Approve release?' }], {
        ask: true,
        asks: [{ id: 'a', harness: 'codex', session_id: 'exec', question: 'Approve release?' }],
      }),
    );
    expect(model.sessions[0]?.nowText).toBe('Approve release?');
    expect(model.sessions[0]?.askText).toBe('Approve release?');
  });
  it('does not supply a finished-run stop for a session that reported its own end', () => {
    expect(finishedRunAt({ ...session, ended_at: NOW - 30 })).toBeNull();
  });
  it('does not treat a zero rollout timestamp as a finished-run stop', () => {
    const source = { ...session, turn_end_at: 0 };
    expect(finishedRunAt(source)).toBeNull();
    expect(observe(board([source])).sessions[0]?.nowText).toBe('last active 1m ago');
  });
});

describe('what a row says about calls that failed', () => {
  const run = { errors: 4, failures: 4, tool: 'Bash' };
  const said = (loop: object, session: object = {}) =>
    observe(board([{ harness: 'claude', sid: 's', ...session, loop }])).sessions[0]?.stuckText;
  const ended = { ended_at: NOW - 60 };

  it('adds that later calls worked', () => {
    expect(said({ ...run, recovered: true })).toBe('4 tool failures in a row · later calls worked');
  });

  it('says nothing for an ended session whose calls worked again, and still for one that did not', () => {
    expect(said({ ...run, recovered: true }, ended)).toBe('No stuck signal published');
    expect(said(run, ended)).toBe('4 tool failures in a row');
  });

  it('counts calls sent together as tries, beside the turn total', () => {
    expect(said({ errors: 4, failures: 9, together: true })).toBe(
      '9 failures this turn · 4 failed tries in a row',
    );
    expect(said({ errors: 4, failures: 4, together: true })).toBe(
      '4 failures this turn · 4 failed tries in a row',
    );
    expect(said({ errors: 1, failures: 4, together: true })).toBe('4 failures this turn');
  });

  it('claims no turn total for a turn whose start was never read', () => {
    expect(said({ errors: 4, together: true })).toBe('4 failed tries in a row');
    expect(said({ errors: 4, together: true, recovered: true })).toBe(
      '4 failed tries in a row · later calls worked',
    );
  });
});
