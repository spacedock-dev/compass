import { act, fireEvent } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { REGION_IDS } from '../shell/announcer';
import {
  ROUTE,
  byAction,
  check,
  driftBoard,
  json,
  mountDrift,
  press,
  readingPosts,
  textOf,
} from './testing';

/* A press acts on what the reader was shown. The card can be held while a board arrives (a focused correction
   box), and then the board the handler reads is newer than the card the reader read; what a press sends is the
   card's, and where the two differ nothing is sent and the reader is told. */
const ASSESSMENT = {
  revision_read: 3,
  revision_read_at: 990,
  window_start: 100,
  read_at: 1000,
  evidence_through: 1000,
  goal_source: 'typed',
  scope: 'last-turn',
  criteria: {
    goal: { result: 'departure', cites: ['c1'], detail: 'It stopped.', clause: 'Ship the queue' },
  },
};
const session = { annotation_assessment: ASSESSMENT, annotation_window_start: 100 };
const FACTS = [
  check('c1', 500, 'failed', { result_source: 'failed flag' }),
  check('c2', 1100, 'passed'),
];
const PARTS = ['Your last check failed', { entry: 'c1' }, '. Fix it.'];
const routes = {
  '/api/correction': () => json({ ok: true, parts: PARTS }),
  '/api/reading': () => json({ ok: true, produced: false }),
  '/api/annotate': () => json({ ok: true, outcome: 'stored', persisted: true }),
};
const later = (extra: Record<string, unknown>, sessionExtra: Record<string, unknown> = {}) => ({
  ...driftBoard({ session: { ...session, ...sessionExtra }, payload: extra }),
  generated: 1300,
});

/* The reader opens Steer back, which takes focus, so the card is held from here on. */
async function hold(page: ReturnType<typeof mountDrift>) {
  await press(byAction('steer-back'));
  await page.settle();
  const box = document.querySelector<HTMLTextAreaElement>('#next-cockpit-correction');
  expect(box).not.toBeNull();
  box?.focus();
  return box;
}

describe('Resume changes only the master switch', () => {
  const off = { reading: { consent: false, off: true, reason: 'model-calls-paused' } };
  const open = async (route: Record<string, unknown> = ROUTE) => {
    const page = mountDrift({
      session,
      facts: FACTS,
      payload: { ...off, reading_routes: { claude: route } },
      routes,
    });
    await page.settle();
    await page.settle();
    await hold(page);
    return page;
  };
  const moved = (patch: Record<string, unknown>) =>
    later({ ...off, reading_routes: { claude: { ...ROUTE, ...patch } } });

  it.each([
    [
      'where the words go',
      { words_destination: 'evil.example' },
      /Where this session would be sent changed/,
    ],
    [
      'where tool output goes',
      { destination: 'evil.example' },
      /Where this session would be sent changed/,
    ],
    ['who reads it', { provider: 'codex' }, /The reader for this session changed/],
    ['the model', { model: 'other' }, /The reader for this session changed/],
  ])(
    'resumes without sending session text when %s moved while the card was held',
    async (_name, patch, _said) => {
      const page = await open();
      await page.poll(moved(patch));
      await press(byAction('reading-on'));
      await page.settle();
      expect(readingPosts(page)).toHaveLength(1);
      expect(readingPosts(page)[0]?.body).toEqual({
        consent: 'on',
        press: true,
        observer_model: 1,
      });
      await page.advance(5_000);
      expect(readingPosts(page)).toHaveLength(1);
    },
  );

  it('resumes without a provider or destination when nothing moved', async () => {
    const page = await open();
    await press(byAction('reading-on'));
    await page.settle();
    expect(readingPosts(page)).toHaveLength(1);
    expect(readingPosts(page)[0]?.body).toMatchObject({
      consent: 'on',
      press: true,
      observer_model: 1,
    });
  });
});

describe('a press uses the settings and revision the reader saw', () => {
  it.each(['drawn', 'live'])(
    'asks the reader to update before spending when only the %s route lacks a token',
    async (side) => {
      const missing = { ...ROUTE, consent_token: undefined };
      const page = mountDrift({
        session,
        facts: FACTS,
        routes,
        payload: { reading_routes: { claude: side === 'drawn' ? missing : ROUTE } },
      });
      await page.settle();
      await page.settle();
      await hold(page);
      await page.poll(later({ reading_routes: { claude: side === 'live' ? missing : ROUTE } }));
      await press(byAction('reading-ask'));
      await page.settle();
      expect(readingPosts(page)).toEqual([]);
      expect(textOf('[aria-labelledby="next-session-drift-heading"]')).toContain(
        'Update and restart Compass on the computer running the board.',
      );
      expect(textOf('[aria-labelledby="next-session-drift-heading"]')).not.toContain(
        'Check settings changed.',
      );
    },
  );

  it('stops the reader before sending if a held card still shows the old check settings', async () => {
    const page = mountDrift({ session, facts: FACTS, routes });
    await page.settle();
    await page.settle();
    await hold(page);
    const route = { ...ROUTE, consent_token: 'b'.repeat(64), ci_read: 'off' };
    await page.poll(later({ reading_routes: { claude: route } }));
    await press(byAction('reading-ask'));
    await page.settle();
    expect(readingPosts(page)).toEqual([]);
    expect(textOf('[aria-labelledby="next-session-drift-heading"]')).toContain(
      'Check settings changed. No check started.',
    );
    expect(document.querySelector('[data-next-ci-switch="off"]')).not.toBeNull();
  });

  it('stops directing the reader to a stale result’s unavailable check after a poll', async () => {
    const page = mountDrift({
      session,
      facts: FACTS,
      routes: {
        ...routes,
        '/api/reading': () => json({ ok: false, reason: 'page-outdated' }, 400),
      },
    });
    await page.settle();
    await page.settle();
    expect(byAction('next-step-check')).not.toBeNull();
    await press(byAction('reading-ask'));
    await page.settle();
    await page.poll(later({}));
    expect(textOf('[data-next-result-stale]')).toContain('Out of date');
    expect(textOf('[aria-labelledby="next-session-drift-heading"]')).not.toContain(
      'Check progress again',
    );
    expect(byAction('next-step-check')).toBeNull();
    expect(readingPosts(page)).toHaveLength(1);
  });

  it('moves the reader’s focus to the reload notice outside the editor', async () => {
    const page = mountDrift({
      routes: { '/api/reading': () => json({ ok: false, reason: 'page-outdated' }, 400) },
    });
    await page.settle();
    await press(byAction('reading-ask'));
    await page.settle();
    const notice = document.querySelector('[data-next-reading-no-reader]');
    expect(notice?.textContent).toContain('Reload this page and review What is sent.');
    expect(document.activeElement).toBe(notice);
    expect(document.getElementById(REGION_IDS.cue)?.textContent).not.toContain('Reload this page');
  });

  it('keeps the reader editing a correction when the first press needs a page reload', async () => {
    const page = mountDrift({
      session,
      facts: FACTS,
      routes: {
        ...routes,
        '/api/reading': () => json({ ok: false, reason: 'page-outdated' }, 400),
      },
    });
    await page.settle();
    const editor = await hold(page);
    if (!editor) throw new Error('Missing correction box');
    const draft = 'Keep the queue tests.';
    await act(async () => {
      fireEvent.input(editor, { target: { value: draft } });
      editor.setSelectionRange(5, 14);
    });
    const announce = vi.spyOn(page.shell.announcer, 'announce');
    await press(byAction('reading-ask'));
    await page.settle();
    const refusal =
      'Compass could not confirm what this check would send. No check started. Reload this page and review What is sent.';
    expect(document.activeElement).toBe(editor);
    expect(editor.value).toBe(draft);
    expect([editor.selectionStart, editor.selectionEnd]).toEqual([5, 14]);
    expect(textOf('[aria-labelledby="next-session-drift-heading"]').split(refusal)).toHaveLength(2);
    const cue = document.getElementById(REGION_IDS.cue);
    expect(cue?.getAttribute('aria-live')).toBe('polite');
    expect(cue?.textContent).toBe(refusal);
    const live = document.querySelectorAll('[role="status"], [role="alert"], [aria-live]');
    expect([...live].filter((node) => node.textContent?.includes(refusal))).toEqual([cue]);
    await page.poll(later({}));
    expect(announce.mock.calls.filter(([, message]) => message === refusal)).toHaveLength(1);
    expect(byAction('reading-ask')).toBeNull();
    expect(readingPosts(page)).toHaveLength(1);
  });

  it('keeps the reviewed route visible while the reader holds the editor through a retry and refusal', async () => {
    const page = mountDrift({
      session,
      facts: FACTS,
      payload: { reading_routes: { claude: { ...ROUTE, ci_read: 'on' } } },
      routes: { ...routes, '/api/reading': () => 'hold' },
    });
    await page.settle();
    await page.settle();
    const editor = await hold(page);
    const next = { ...ROUTE, consent_token: 'b'.repeat(64), ci_read: 'off' };
    await page.poll(later({ reading_routes: { claude: next } }));
    const reviewed = () => {
      expect(document.activeElement).toBe(editor);
      expect(document.querySelector('[data-next-ci-switch="off"]')).not.toBeNull();
      expect(document.querySelector('[data-next-ci-switch="on"]')).toBeNull();
    };
    await press(byAction('reading-ask'));
    await page.settle();
    expect(readingPosts(page)).toEqual([]);
    reviewed();
    await press(byAction('reading-ask'));
    await page.settle();
    expect(readingPosts(page).map((r) => r.body)).toMatchObject([
      { consent_token: next.consent_token },
    ]);
    reviewed();
    await page.release('/api/reading', json({ ok: false, reason: 'annotation-store-busy' }, 503));
    await page.settle();
    expect(readingPosts(page)).toHaveLength(1);
    reviewed();
  });

  it('refuses with the revision sentence, sending nothing, when the words moved on under a held card', async () => {
    const page = mountDrift({ session, facts: FACTS, routes });
    await page.settle();
    await page.settle();
    await hold(page);
    await page.poll(later({}, { annotation_revision: 4, annotation_revision_count: 4 }));
    await press(byAction('reading-ask'));
    await page.settle();
    expect(readingPosts(page)).toEqual([]);
    expect(textOf('[aria-labelledby="next-session-drift-heading"]')).toContain(
      'your goal changed since this page was drawn',
    );
  });
});

describe('Not accurate acts on the state the card showed', () => {
  it('marks, rather than un-marks, when another tab marked it while the card was held', async () => {
    const page = mountDrift({ session, facts: FACTS, routes });
    await page.settle();
    await page.settle();
    expect(byAction('not-accurate')?.textContent).toBe('This reading looks wrong');
    await hold(page);
    await page.poll(later({}, { annotation_not_accurate: true }));
    await act(async () => {
      fireEvent.click(byAction('not-accurate') as Element);
    });
    await page.settle();
    const posts = page.state.requests.filter(
      (r) => r.method === 'POST' && r.path === '/api/annotate',
    );
    expect(posts).toHaveLength(1);
    expect(posts[0]?.body).toMatchObject({ not_accurate: true, read_at: 1000 });
  });
});
