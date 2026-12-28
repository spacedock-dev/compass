import { describe, expect, it } from 'vitest';
import {
  helperTile,
  helperWords,
  loopNote,
  sessionFigures,
  sessionHealth,
  sessionMeta,
  sessionSubagents,
  turnEndedSentence,
} from './detail';

describe('the entries clause of the line under the title', () => {
  const session = { harness: 'claude', sid: 's', state: 'idle' };
  it('says a count read from the newest pages is a floor', () => {
    expect(sessionMeta(session, null, 50, null, true)).toContain('at least 50 entries');
  });
  it('states a whole record plainly', () => {
    const line = sessionMeta(session, null, 13, 4, false);
    expect(line).toContain('13 entries, 4 since your intent’s start');
    expect(line).not.toContain('at least');
  });
});

describe('a completed headless Codex run', () => {
  const session = {
    harness: 'codex',
    sid: 'exec',
    state: 'idle',
    headless: true,
    turn_end_at: 9400,
    finished_at: 9400,
    state_detail: 'run finished',
  };
  it('says the run finished with its age rather than waiting for a message', () => {
    expect(turnEndedSentence(session, 10000)).toBe('Run finished 10m ago');
    expect(sessionMeta(session, 10000, null)).toContain('Run finished 10m ago');
    expect(sessionMeta({ ...session, finished_at: null }, 10000, null)).toContain(
      'Run finished 10m ago',
    );
    expect(sessionMeta(session, 10000, null)).not.toContain('waiting');
  });
  it('keeps the interactive and other harness waiting sentence', () => {
    for (const row of [
      { ...session, headless: false },
      { ...session, headless: null },
      { ...session, harness: 'claude' },
    ]) {
      expect(turnEndedSentence(row, 10000)).toContain('waiting for you');
    }
  });
  it('withholds a finished claim without a validated stop or after new work', () => {
    expect(
      turnEndedSentence({ ...session, turn_end_at: null, finished_at: null }, 10000),
    ).toBeNull();
    expect(turnEndedSentence({ ...session, state: 'working' }, 10000)).toBeNull();
    expect(turnEndedSentence({ ...session, ended_at: 9500 }, 10000)).toBeNull();
  });
  it('does not invent an age when the payload has no clock', () => {
    expect(turnEndedSentence(session)).toBe('Run finished');
  });
});

describe('an open question after a turn', () => {
  it('keeps the current activity available for the owned question after either kind of finish', () => {
    const session = { harness: 'codex', state: 'idle', finished_at: 9400, turn_end_at: 9400 };
    expect(turnEndedSentence(session, 10000, true)).toBeNull();
    expect(turnEndedSentence({ ...session, headless: true }, 10000, true)).toBeNull();
  });
});

describe('metadata while a question is open', () => {
  it('keeps other state detail while a question is open', () => {
    expect(
      sessionMeta({ state: 'working', state_detail: 'generating' }, 10000, null, null, false, true),
    ).toBe('generating');
  });
  it('keeps completion sentences out while preserving the session age and entry count', () => {
    const session = {
      harness: 'codex',
      state: 'idle',
      started_at: 6400,
      finished_at: 9400,
      turn_end_at: 9400,
      state_detail: 'run finished',
    };
    for (const headless of [false, true]) {
      const meta = sessionMeta({ ...session, headless }, 10000, 3, null, false, true);
      expect(meta).not.toMatch(/turn ended|run finished/i);
      expect(meta).toContain('session started 1h 0m ago');
      expect(meta).toContain('3 entries');
      expect(sessionMeta({ ...session, headless }, 10000, 3)).toMatch(/Turn ended|Run finished/);
    }
  });
});

describe('At a glance', () => {
  it('shows published figures, including a measured zero and a partial record count', () => {
    expect(
      sessionFigures({ session_output_tokens: 0, turn_output_tokens: 1350 }, 14, true),
    ).toEqual([
      { label: 'Recorded entries', value: 'At least 14' },
      { label: 'Session output tokens', value: '0' },
      { label: 'Turn output tokens', value: '1,350' },
    ]);
  });

  it('omits unavailable figures instead of counting missing fields as zero', () => {
    expect(
      sessionFigures({ session_output_tokens: null, turn_output_tokens: '0' }, null, false),
    ).toEqual([]);
  });
});

/* A helper publishes only `active`. Nothing records a helper's finish, so the tile is Working or State not
   known, and the words keep what the tile cannot say. */
describe("a helper's tile in Right now", () => {
  it.each([
    [true, 'Working', ''],
    [false, 'State not known', 'Not running'],
    [null, 'State not known', 'Activity not published'],
  ] as const)('maps active %s to %s', (live, tile, word) => {
    expect(helperTile(live)).toBe(tile);
    expect(helperWords({ live, elapsed: null })).toBe(word);
  });
  it('keeps the elapsed time beside every tile, and never draws Ended', () => {
    const generated = 10_000;
    const rows = sessionSubagents(
      [
        { name: 'Docs writer', active: true, started_at: generated - 360 },
        { name: 'Test runner', active: false, started_at: generated - 360 },
      ],
      0,
      generated,
    )?.rows;
    const words = rows?.map(helperWords) ?? [];
    expect(words[0]).toMatch(/^\d/);
    expect(words[1]).toMatch(/^Not running · \d/);
    expect(rows?.map((row) => helperTile(row.live))).not.toContain('Ended');
  });
});

describe('the failed-call callout', () => {
  const loop = { errors: 4, failures: 4, tool: 'Bash' };

  it('says when later calls worked, in place of the advice to check for a loop', () => {
    const note = sessionHealth({ loop: { ...loop, recovered: true } })?.why;
    expect(note).toBe(
      '4 tool calls in a row came back as errors (most recently Bash). Later calls worked.',
    );
  });

  it('says nothing for an ended session whose calls worked again, and still for one that did not', () => {
    const ended = { ended_at: 1_900_000_000 };
    expect(sessionHealth({ ...ended, loop: { ...loop, recovered: true } })).toBeNull();
    expect(sessionHealth({ ...ended, loop })?.why).toContain('4 tool calls in a row');
  });

  it('does not call calls sent together calls made in a row', () => {
    expect(loopNote({ errors: 1, failures: 4, together: true, barren: false })).toContain(
      '4 tool calls failed this turn.',
    );
    expect(loopNote({ errors: 4, failures: 9, together: true })).toContain(
      '9 tool calls failed this turn. The longest run was 4 failed tries in a row.',
    );
  });

  it('claims no turn total for a turn whose start was never read', () => {
    expect(loopNote({ errors: 4, together: true, tool: 'Bash' })).toBe(
      '4 failed tries in a row (most recently Bash). Check the agent is working the problem rather than repeating the failure.',
    );
  });
});
