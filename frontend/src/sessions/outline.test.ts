// @vitest-environment node
import { describe, expect, it } from 'vitest';
import type { Outline, OutlineBlock, OutlineCoverage } from '../api/outline';
import {
  PROMPT_CHARS,
  STAMP_FAILED,
  blockLine,
  coverageNotes,
  noOutline,
  outlineStamp,
  outlineView,
  trimPrompt,
} from './outline';

const CLAUDE: OutlineCoverage = {
  complete: true,
  startOffset: 0,
  agentReplies: 'read',
  checksAndFiles: 'read',
  unread: [],
};

it('tells the reader how many helper records the outline read before it reached its limit', () => {
  const notes = coverageNotes(
    {
      ...CLAUDE,
      complete: false,
      unread: [{ reason: 'outline_state_limit' }],
      records: { mainComplete: true, helpersComplete: 40, helpersTotal: 57 },
    },
    0,
  );
  expect(notes).toContain('Compass read the main record and 40 of 57 helper records in full.');
});
const CODEX: OutlineCoverage = {
  ...CLAUDE,
  agentReplies: 'not_read',
  checksAndFiles: 'not_admitted',
};

const block = (over: Partial<OutlineBlock> = {}): OutlineBlock => ({
  prompt: { factId: 'p1', title: 'Add retry with backoff.', at: 1900000000 },
  opening: true,
  partial: false,
  span: { first: 'p1', last: 'c2', entries: 9, fromAt: 1900000000 },
  counts: {
    checks: 3,
    checksFailed: 1,
    checksFixed: 0,
    checksUnknown: 0,
    files: 4,
    agentMessages: 2,
    subagentEntries: 0,
  },
  failures: [{ factId: 'c1', title: 'pytest tests/test_webhook.py' }],
  folders: [
    { folder: 'src/webhook', files: 3 },
    { folder: '', files: 1 },
  ],
  ...over,
});

const outline = (over: Partial<Outline> = {}): Outline => ({
  state: 'ok',
  reason: null,
  coverage: CLAUDE,
  blocks: [block()],
  moreBlocks: 0,
  ...over,
});

describe('the outline card model', () => {
  it('draws one block per prompt as short sentences, with no entry numbers and no repeated count', () => {
    const view = outlineView(outline(), { loaded: true, failed: false }, 'Claude Code');
    expect(view.kind).toBe('blocks');
    if (view.kind !== 'blocks') return;
    const [only] = view.blocks;
    expect(only?.prompt).toBe('Add retry with backoff.');
    // A failing check has its own line, so the sentence does not count it a second time.
    const line = only?.line.map((part) => (typeof part === 'string' ? part : part.folder)).join('');
    expect(line).toBe(
      'The agent replied 2 times, ran 3 checks and wrote 4 files in src/webhook and the project root.',
    );
    expect(only?.failures).toEqual([{ factId: 'c1', title: 'pytest tests/test_webhook.py' }]);
    expect(only?.moreFailures).toBe(0);
    expect(line).not.toMatch(/#|\(\d+\)|messages with|Starts at|Entries/);
    expect(only).not.toHaveProperty('first');
  });

  it('says a failing run that a later pass followed was fixed, and lists no failure for it', () => {
    const fixed = block({
      counts: { ...block().counts, checksFailed: 0, checksFixed: 1 },
      failures: [],
    });
    const line = blockLine(fixed, CLAUDE);
    expect(line).toContain('A check that failed passed on a later run.');
    expect(line).not.toMatch(/failing|still failing/);
    const view = outlineView(outline({ blocks: [fixed] }), { loaded: true, failed: false }, 'x');
    expect(view.kind === 'blocks' && view.blocks[0]?.failures).toEqual([]);
    expect(view.kind === 'blocks' && view.blocks[0]?.moreFailures).toBe(0);
    expect(blockLine(block({ counts: { ...fixed.counts, checksFixed: 2 } }), CLAUDE)).toContain(
      '2 checks that failed passed on a later run.',
    );
  });

  it('says a failure whose fix may sit in unread work is unknown, not failing', () => {
    const unknown = block({
      counts: { ...block().counts, checksFailed: 0, checksUnknown: 1 },
      failures: [],
    });
    const line = blockLine(unknown, CLAUDE);
    expect(line).toContain(
      'A check failed here; Compass did not read whether a later run fixed it.',
    );
    expect(line).not.toMatch(/still failing/);
    expect(blockLine(block({ counts: { ...unknown.counts, checksUnknown: 2 } }), CLAUDE)).toContain(
      '2 checks failed here; Compass did not read whether a later run fixed them.',
    );
  });

  it('counts a run check once in the sentence, whether it passed or failed', () => {
    // "ran N checks" is every run; the red row under the part is the same check, not another.
    expect(blockLine(block(), CLAUDE)).toContain('ran 3 checks');
  });

  it('names failures not listed, so a bounded list never hides how many are red', () => {
    const view = outlineView(
      outline({
        blocks: [
          block({ counts: { ...block().counts, checksFailed: 5 }, failures: block().failures }),
        ],
      }),
      { loaded: true, failed: false },
      'x',
    );
    expect(view.kind === 'blocks' && view.blocks[0]?.moreFailures).toBe(4);
  });

  it('says what a part wrote even when only some folders are listed', () => {
    const more = block({
      counts: { ...block().counts, files: 7 },
      folders: [{ folder: 'src', files: 3 }],
    });
    expect(blockLine(more, CLAUDE)).toContain('wrote 7 files, mostly in src');
    const single = block({
      counts: { ...block().counts, checks: 0, agentMessages: 0, files: 1 },
      folders: [{ folder: 'tests/adapter/dbt_adapter', files: 1 }],
    });
    expect(blockLine(single, CLAUDE)).toBe('The agent wrote 1 file in tests/adapter/dbt_adapter.');
  });

  it('says so when nothing is recorded under a message, and counts a floor as one', () => {
    const bare = block({
      counts: {
        checks: 0,
        checksFailed: 0,
        checksFixed: 0,
        checksUnknown: 0,
        files: 0,
        agentMessages: 0,
        subagentEntries: 0,
      },
      failures: [],
      folders: [],
    });
    expect(blockLine(bare, CLAUDE)).toBe('No agent work is recorded under this message.');
    expect(blockLine({ ...block(), partial: true }, CLAUDE)).toMatch(
      /Counted only as far as Compass read\.$/,
    );
  });

  it('never counts checks or files, or agent replies, where the harness does not outline them', () => {
    expect(blockLine(block(), CODEX)).toBe('');
    /* Codex's checks and files are read for a reading, so the note says the outline leaves them out,
       never that they are not read. */
    expect(coverageNotes(CODEX, 0)).toEqual([
      'Only your messages are outlined for this harness: the outline has no agent replies, checks or files.',
    ]);
    expect(coverageNotes({ ...CODEX, agentReplies: 'read' }, 0)).toEqual([
      'The outline has no checks or files: they are not outlined for this harness.',
    ]);
  });

  it('keeps incomplete progress separate from hidden display parts, clearing it only at completion', () => {
    const partial: OutlineCoverage = { ...CLAUDE, complete: false, unread: [{ reason: 'bytes' }] };
    expect(coverageNotes(partial, 3)).toEqual([
      'This outline is partial. Compass will try to read more on later updates.',
      '3 earlier parts of this session are not shown here.',
    ]);
    expect(coverageNotes({ ...partial, unread: [] }, 0)).toEqual([
      'This outline is partial. Some recorded work is not included.',
    ]);
    expect(coverageNotes(CLAUDE, 3)).toEqual([
      '3 earlier parts of this session are not shown here.',
    ]);
    expect(coverageNotes({ ...partial, unread: [{ reason: 'before_window' }] }, 0)).not.toEqual(
      expect.arrayContaining([expect.stringMatching(/first message and the newest/)]),
    );
  });

  it('does not promise progress through permanent gaps or an outline limit', () => {
    for (const reason of [
      'outline_line_limit',
      'oversized_line',
      'outline_input_limit',
      'outline_boundary_limit',
      'outline_state_limit',
      'outline_stream_limit',
      'outline_dependency_limit',
    ]) {
      const notes = coverageNotes(
        { ...CLAUDE, complete: false, unread: [{ reason }, { reason: 'bytes' }] },
        0,
      );
      expect(notes.join(' ')).toMatch(/not included/);
      expect(notes.join(' ')).not.toMatch(/later updates|reads again|try to read more/);
    }
    expect(
      coverageNotes({ ...CLAUDE, complete: false, unread: [{ reason: 'partial_line' }] }, 0).join(
        ' ',
      ),
    ).toContain('unfinished entry');
    expect(
      coverageNotes(
        { ...CLAUDE, complete: false, unread: [{ reason: 'unreadable_subagent' }] },
        0,
      ).join(' '),
    ).toContain("A subagent's record could not be read");
  });

  it('distinguishes pending check reconciliation from unread transcript bytes', () => {
    const notes = coverageNotes(
      { ...CLAUDE, complete: false, unread: [{ reason: 'classification_pending' }] },
      0,
    );
    expect(notes).toEqual([
      'Compass is updating recorded checks. Check counts may change on later updates.',
    ]);
    expect(notes.join(' ')).not.toMatch(/read more|not included|complete/);
  });

  it('says earlier parts are being checked again while a grown record is unconfirmed', () => {
    const notes = coverageNotes(
      { ...CLAUDE, complete: false, unread: [{ reason: 'unconfirmed' }] },
      0,
    );
    expect(notes).toContain(
      'Compass is checking earlier parts of this record again. The outline may change on a later update.',
    );
    expect(notes.join(' ')).not.toMatch(/partial|read more|not included/);
  });

  it('never treats missing or malformed completeness as a complete outline', () => {
    expect(coverageNotes(null, 0)).toEqual([
      'Compass has not confirmed how much of the record this outline covers.',
    ]);
    expect(coverageNotes({ ...CLAUDE, complete: null }, 0)).toEqual([
      'Compass has not confirmed how much of the record this outline covers.',
    ]);
  });

  it('names busy reads and resource refusals instead of saying the record is missing', () => {
    expect(noOutline(outline({ state: 'unavailable', reason: 'outline_stream_limit' }), 'x')).toBe(
      'Compass reached an outline limit before it could read the main record or any helper records.',
    );
    expect(noOutline(outline({ state: 'unavailable', reason: 'outline_busy' }), 'x')).toBe(
      'Compass is updating this outline. It will be checked again on the next update.',
    );
    expect(noOutline(outline({ state: 'unavailable', reason: 'time' }), 'x')).toMatch(
      /time.*next update/,
    );
    for (const reason of [
      'outline_state_limit',
      'outline_stream_limit',
      'outline_dependency_limit',
    ]) {
      expect(noOutline(outline({ state: 'unavailable', reason }), 'x')).toMatch(/outline limit/);
      expect(noOutline(outline({ state: 'unavailable', reason }), 'x')).not.toMatch(
        /next update|could not find/,
      );
    }
  });

  it('says why there is no outline in the reader’s words', () => {
    const pi = outline({ state: 'unsupported', reason: 'no_paged_record', blocks: [] });
    expect(noOutline(pi, 'Pi')).toMatch(/^Pi keeps no record Compass can page through/);
    const view = outlineView(pi, { loaded: true, failed: false }, 'Pi');
    expect(view).toEqual({ kind: 'none', sentence: noOutline(pi, 'Pi') });
    expect(noOutline(outline({ state: 'stale' }), 'x')).toMatch(
      /changed while Compass was reading/,
    );
    expect(
      noOutline(outline({ state: 'unavailable', reason: 'session_not_matched' }), 'x'),
    ).toMatch(/exactly one session/);
  });

  it('tells the reader when the record limit interrupted the final check', () => {
    const limited = outline({ state: 'unavailable', reason: 'outline_finish_stream_limit' });
    expect(outlineView(limited, { loaded: true, failed: false }, 'Claude Code')).toEqual({
      kind: 'none',
      sentence:
        'Compass reached an outline limit while checking the records. A complete outline is not available.',
    });
  });

  it('is loading until the focused answer lands, and failed only when nothing is held', () => {
    expect(outlineView(null, { loaded: false, failed: false }, 'x')).toEqual({ kind: 'loading' });
    expect(outlineView(null, { loaded: false, failed: true }, 'x')).toEqual({ kind: 'failed' });
    expect(outlineView(null, { loaded: true, failed: false }, 'x')).toEqual({ kind: 'absent' });
  });

  /* The server cuts a title at 112 characters, at a word with an ellipsis, so the page never meets a longer one
     from it. This is the page's own backstop for text with no bound of its own, held to the same rule. */
  it('trims a long prompt at a word, never inside one', () => {
    const long = `${'word '.repeat(80)}end`;
    const trimmed = trimPrompt(long);
    expect(trimmed.length).toBeLessThanOrEqual(PROMPT_CHARS);
    expect(trimmed.endsWith('word…')).toBe(true);
    const title = `${'Implement the launch grant card. '.repeat(5)}The launch-grant card still says allowed when this dashboard started after Turning`;
    for (const cut of [title, `${title.slice(0, PROMPT_CHARS - 1)} tail words`]) {
      const out = trimPrompt(cut);
      expect(out.endsWith('…')).toBe(true);
      expect(cut.startsWith(out.slice(0, -1))).toBe(true);
      // The character after what was kept is a break, so no word was cut.
      expect(cut.charAt(out.length - 1)).toMatch(/^\s?$/);
      expect(/\S\s*$/.test(out.slice(0, -1))).toBe(true);
    }
    // One word with no break to keep is cut where it stands.
    expect(trimPrompt('x'.repeat(400))).toHaveLength(PROMPT_CHARS);
    expect(trimPrompt('A short prompt.')).toBe('A short prompt.');
    const view = outlineView(
      outline({ blocks: [block({ prompt: null })] }),
      { loaded: true, failed: false },
      'x',
    );
    expect(view.kind === 'blocks' && view.blocks[0]?.prompt).toBeNull();
  });

  it('stamps when the board was read and whether the session is still running', () => {
    expect(outlineStamp(null, true)).toBe('still running');
    expect(outlineStamp(null, false)).toBe('');
    expect(outlineStamp(1900000000, true)).toMatch(/^updated \d\d:\d\d · still running$/);
    // A failed refresh is not dated as an update.
    expect(outlineStamp(1900000000, false, true)).toBe(STAMP_FAILED);
  });
});
