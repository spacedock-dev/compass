import { describe, expect, it } from 'vitest';
import { createApiClient } from '../api/client';
import { attentionModel } from '../attention/model';
import { subjectNow } from '../attention/text';
import { attachCheckoutNames, changedEntries, checkoutText } from './checkout';
import { landingOf } from './landing';
import { observeSession } from './session';

const NOW = 1_700_000_000;
const row = (extra: Record<string, unknown> = {}) => ({
  dirty: true,
  changed: 1,
  git_reading: { read_at: NOW, state: 'read' },
  ...extra,
});

describe('what a reader is told about uncommitted work', () => {
  it('counts one entry and many entries with the right noun', () => {
    expect(changedEntries(1)).toBe('1 changed entry');
    expect(changedEntries(2)).toBe('2 changed entries');
  });

  it('names one file', () => {
    expect(checkoutText(row({ checkout_names: ['notes.txt'] }), NOW)).toBe(
      '1 changed entry: notes.txt',
    );
  });

  it('names the first files and counts the rest', () => {
    const many = row({ changed: 5, checkout_names: ['a.txt', 'b.py', 'c.md'] });
    expect(checkoutText(many, NOW)).toBe('5 changed entries: a.txt, b.py, c.md and 2 more');
  });

  it('says how old the reading is when the checkout cannot be read', () => {
    const old = row({ git_reading: { read_at: NOW - 10_800, state: 'unreadable' } });
    expect(checkoutText(old, NOW)).toBe(
      '1 changed entry · the checkout could not be read; last read 3 hours ago',
    );
  });

  it('says when a reading is no longer current', () => {
    const old = row({ git_reading: { read_at: NOW - 300, state: 'read' } });
    expect(checkoutText(old, NOW)).toBe('1 changed entry · read 5 minutes ago');
  });

  it('gives no count it was not sent', () => {
    expect(checkoutText({ dirty: true }, NOW)).toBe('Uncommitted work observed');
  });

  it('puts the names a board sends beside its rows on the rows they belong to', () => {
    const board = attachCheckoutNames({
      sessions: [
        { harness: 'claude', sid: 'a' },
        { harness: 'codex', sid: 'a' },
      ],
      checkout_files: [{ harness: 'codex', sid: 'a', names: ['x', 3] }],
    });
    expect(board.sessions).toEqual([
      { harness: 'claude', sid: 'a' },
      { harness: 'codex', sid: 'a', checkout_names: ['x'] },
    ]);
  });
});

describe('what each surface says about an ended session', () => {
  const ended = (extra: Record<string, unknown> = {}) => ({
    harness: 'claude',
    sid: 'a',
    state: 'idle',
    ended_at: NOW - 60,
    ...row(extra),
  });
  const gone = ended({
    dirty: null,
    changed: null,
    git_reading: { read_at: NOW, state: 'gone' },
  });
  const boardText = (session: Record<string, unknown>) => {
    const model = attentionModel({ generated: NOW, sessions: [session], asks: [] });
    return [...model.needs, ...model.risk, ...model.close, ...model.next]
      .flatMap((subject) => subjectNow(subject, model))
      .map((now) => now.text);
  };

  it('says a checkout is gone wherever it would have said the work was uncommitted', () => {
    const observed = observeSession(gone, [], undefined, NOW, '');
    expect(observed.outcomeText).toBe('Session ended; checkout no longer there');
    expect(observed.gitText).toBe('The checkout read at the end is no longer there');
    expect(landingOf(gone, true, false).independentText).toContain(
      'a checkout that is no longer there, and nothing says what became of it',
    );
    expect(boardText(gone).join()).toContain('The checkout read at the end is no longer there');
  });

  it('names the file and the age on an ended session', () => {
    const unreadable = ended({
      checkout_names: ['notes.txt'],
      git_reading: { read_at: NOW - 10_800, state: 'unreadable' },
    });
    expect(boardText(unreadable).join()).toContain(
      '1 changed entry: notes.txt · the checkout could not be read; last read 3 hours ago',
    );
  });

  it('names files the server sent beside the rows', async () => {
    const api = createApiClient({
      fetch: () =>
        Promise.resolve(
          new Response(
            JSON.stringify({
              sessions: [{ harness: 'claude', sid: 'a' }],
              checkout_files: [{ harness: 'claude', sid: 'a', names: ['notes.txt'] }],
            }),
          ),
        ),
    });
    const result = await api.getData({ showAll: false, usage: false });
    expect(result.kind === 'ok' && result.body).toMatchObject({
      sessions: [{ checkout_names: ['notes.txt'] }],
    });
  });
});
