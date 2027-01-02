import { act, fireEvent, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { json } from './testing';
import { editGoal, board, control, goalBox, mountSession, text, type } from './panel.testing';

/* Discard everything: one act over two stores, armed by the first press and performed by the second, with
   every sentence the server's. A double-click, a held key and a slip are all one press, never two. */

const SENTENCES = {
  why: 'This deletes all you asked and the stored reading.',
  armed: 'Nothing has been deleted yet. Press again to delete all you asked.',
  stored: 'Discarded. These words are gone.',
  refused: 'Nothing was discarded: the store refused.',
  unwritable: 'The discard could not be written.',
  stored_no_summary: 'Discarded. There was no stored summary.',
  summary_kept: 'Discarded, but the summary is still stored. Delete summary removes it.',
  summary_unavailable: 'Discarded. The summary store could not be read.',
  summary_stopped: 'Discarded. There was no stored summary, and the one being written was stopped.',
  summary_unknown: 'Discarded. Compass could not tell what happened to the summary.',
  unwithdrawn: 'Discarded here. The departure store could not be written.',
  unwithdrawn_deleted: 'Discarded here. The departure store could not be written. Summary deleted.',
  unwithdrawn_absent: 'Discarded here. The departure store could not be written. No summary.',
  unwithdrawn_stopped: 'Discarded here. The departure store could not be written. Job stopped.',
  unwithdrawn_kept: 'Discarded here. The departure store could not be written. Summary kept.',
  unwithdrawn_unavailable: 'Discarded here. The departure store could not be written. Unreadable.',
  unwithdrawn_unknown: 'Discarded here. The departure store could not be written. Unknown.',
  nothing: 'Nothing to discard.',
  already: 'Already discarded. The earlier record stands.',
  record: 'You discarded these words.',
};
const withSentences = (data: object) => ({ ...data, annotate_discard: SENTENCES });

const settle = async (page: { settle: () => Promise<void> }) => {
  await page.settle();
  await page.settle();
  editGoal();
};
const press = async (button: Element | null, detail = 1) => {
  await act(async () => {
    fireEvent.click(button as Element, { detail });
  });
};
const discard = () => control('held-discard');

function mount(
  routes: Parameters<typeof mountSession>[0] extends infer O
    ? O extends { routes?: infer R }
      ? R
      : never
    : never = {},
) {
  return mountSession({
    store: { goal: 'Saved goal', revision: 2 },
    routes,
  });
}

async function armed(page: ReturnType<typeof mount>) {
  page.state.data = withSentences(page.state.data as object);
  await page.poll(page.state.data);
  await press(discard());
}

describe('Discard everything', () => {
  it('is offered only over words that exist, in edit mode', async () => {
    const page = mountSession();
    await settle(page);
    expect(discard()).toBeNull();
    page.unmount();
    const saved = mount();
    await settle(saved);
    expect(discard()?.textContent).toBe('Discard everything');
  });

  it('draws no lone More under a discarded form that holds no words', async () => {
    const page = mountSession({
      session: {
        first_prompt: '',
        first_prompt_at: null,
        annotation_discarded_at: 990,
        annotation_revision_count: 0,
        annotation_revision: 0,
      },
    });
    await settle(page);
    const kept = document.querySelector('[data-next-intent-kept]');
    expect(kept).not.toBeNull();
    expect(kept?.querySelector('button')).toBeNull();
    expect(kept?.textContent).not.toContain('More');
  });

  it('arms on the first press, sends nothing, warns assertively and describes the armed control by the warning', async () => {
    const page = mount({
      '/api/annotate': () => json({ ok: true, outcome: 'stored', persisted: true }),
    });
    await settle(page);
    await armed(page);
    expect(page.posts()).toBe(0);
    expect(discard()?.textContent).toBe('Confirm discard');
    expect(text('#next-cockpit-cue-alert')).toBe(SENTENCES.armed);
    expect(discard()?.getAttribute('aria-describedby')).toBe('next-cockpit-discard-armed');
    expect(text('#next-cockpit-discard-armed')).toBe(SENTENCES.armed);
    // The question is the card's own, not the menu's: it needs the menu open for neither its warning nor its press.
    const armedBlock = document.querySelector('[data-next-intent-armed-discard]');
    expect(armedBlock?.contains(discard() ?? null)).toBe(true);
    expect(armedBlock?.closest('[data-slot=popover-content]')).toBeNull();
    // The card holds the one discard press, the armed one: the menu's offer is not drawn beside it.
    expect(document.querySelectorAll('[data-next-cockpit-action="held-discard"]')).toHaveLength(1);
  });

  it('keeps the words on Keep my words and on Escape, and the offer is back in the menu', async () => {
    const page = mount({
      '/api/annotate': () => json({ ok: true, outcome: 'stored', persisted: true }),
    });
    await settle(page);
    await armed(page);
    const keep = [...document.querySelectorAll('button')].find(
      (button) => button.textContent === 'Keep my words',
    );
    await press(keep ?? null);
    expect(document.querySelector('[data-next-intent-armed-discard]')).toBeNull();
    expect(page.posts()).toBe(0);
    expect(discard()?.textContent).toBe('Discard everything');
    await armed(page);
    fireEvent.keyDown(discard() as Element, { key: 'Escape' });
    await page.settle();
    expect(document.querySelector('[data-next-intent-armed-discard]')).toBeNull();
    expect(page.posts()).toBe(0);
  });

  it('treats a press inside the dwell, and a double-click, as another arm and never as a confirmation', async () => {
    const page = mount({
      '/api/annotate': () => json({ ok: true, outcome: 'stored', persisted: true }),
    });
    await settle(page);
    await armed(page);
    await act(async () => {
      page.clock.advance(1_000);
    });
    await press(discard());
    expect(page.posts()).toBe(0);
    await act(async () => {
      page.clock.advance(1_300);
    });
    await press(discard(), 2);
    expect(page.posts()).toBe(0);
    expect(discard()?.textContent).toBe('Confirm discard');
  });

  it('performs on the second press after the dwell, naming the exact session, once', async () => {
    const page = mount({
      '/api/annotate': () => {
        page.state.data = withSentences(board({}, { discarded: true }));
        return json({ ok: true, outcome: 'stored', persisted: true, withdrew: true });
      },
    });
    await settle(page);
    await armed(page);
    await act(async () => {
      page.clock.advance(1_300);
    });
    await press(discard());
    await settle(page);
    expect(page.allPosts()).toHaveLength(1);
    expect(page.allPosts()[0]?.body).toEqual({
      harness: 'claude',
      sid: 's1',
      clear: true,
      expected_revision: 2,
    });
    expect(text('.next-cockpit-held-discard .next-cockpit-held-cue')).toBe(SENTENCES.stored);
    expect(text('#next-cockpit-cue-status')).toBe(SENTENCES.stored);
    // The alert region no longer holds a warning that says nothing was deleted.
    expect(text('#next-cockpit-cue-alert')).toBe('');
  });

  it('drops the drafts with the annotation, so the next save does not mint revision 1 of discarded words', async () => {
    const page = mount({
      '/api/annotate': () => {
        page.state.data = withSentences(board({}, { discarded: true }));
        return json({ ok: true, outcome: 'stored', persisted: true, withdrew: true });
      },
    });
    await settle(page);
    type(goalBox(), 'half-typed words');
    page.state.data = withSentences(page.state.data as object);
    await page.poll(page.state.data);
    await press(discard());
    await act(async () => {
      page.clock.advance(1_300);
    });
    await press(discard());
    await settle(page);
    expect(goalBox().value).not.toBe('half-typed words');
  });

  it('starts the form empty after a discard, and never refills it from the drafted prompt', async () => {
    const DISCARDED = { annotation_discarded_at: 1000, annotation_revision_count: 0 };
    const page = mount({
      '/api/annotate': () => {
        page.state.data = withSentences(board(DISCARDED));
        return json({ ok: true, outcome: 'stored', persisted: true, withdrew: true });
      },
    });
    await settle(page);
    expect(goalBox().value).toBe('Saved goal');
    await armed(page);
    await act(async () => {
      page.clock.advance(1_300);
    });
    await press(discard());
    await settle(page);
    // The board's first prompt is still there to draft from, and is offered as an action only.
    expect(goalBox().value).toBe('');
    expect(text('[data-next-cockpit-held-kind="goal"] ~ *')).not.toContain('Ship the queue worker');
    expect(document.body.textContent).not.toContain('Draft from your first prompt');
    expect(control('held-save')?.getAttribute('aria-disabled')).toBe('true');
  });

  it('says it once after a discard: the result, and not the record under it as well', async () => {
    const DISCARDED = { annotation_discarded_at: 1000, annotation_revision_count: 0 };
    const page = mount({
      '/api/annotate': () => {
        page.state.data = withSentences({
          ...board(DISCARDED),
          annotate_discard: { ...SENTENCES },
        });
        return json({ ok: true, outcome: 'stored', persisted: true, withdrew: true });
      },
    });
    await settle(page);
    await armed(page);
    await act(async () => {
      page.clock.advance(1_300);
    });
    await press(discard());
    await settle(page);
    const goal = () =>
      within(
        document.querySelector('[aria-labelledby="next-session-intent-heading"]') as HTMLElement,
      );
    expect(goal().getByText(SENTENCES.stored)).toBeVisible();
    const said = text('[aria-labelledby="next-session-intent-heading"]');
    expect(said).not.toContain(SENTENCES.record);
    // The record stands once the result's own thirty seconds have lapsed.
    await act(async () => {
      page.clock.advance(31_000);
    });
    await page.settle();
    expect(goal().getByText(SENTENCES.record)).toBeVisible();
    expect(text('[aria-labelledby="next-session-intent-heading"]')).not.toContain(SENTENCES.stored);
  });

  it('names a summary the server could not delete, and says Delete summary finishes it', async () => {
    const DISCARDED = { annotation_discarded_at: 1000, annotation_revision_count: 0 };
    const page = mount({
      '/api/annotate': () => {
        page.state.data = withSentences(board(DISCARDED));
        return json({
          ok: true,
          outcome: 'stored',
          persisted: true,
          withdrew: true,
          summary: 'unwritable',
        });
      },
    });
    await settle(page);
    await armed(page);
    await act(async () => {
      page.clock.advance(1_300);
    });
    await press(discard());
    await settle(page);
    expect(text('.next-cockpit-held-discard .next-cockpit-held-cue')).toBe(SENTENCES.summary_kept);
  });

  /* The sentence is chosen by what the server says happened to the summary store, never by the fact that one
     was asked for: "its summary" over a session that had none was the defect. */
  it.each([
    ['deleted', { summary: 'deleted', removed: 2 }, 'stored'],
    ['absent', { summary: 'absent', removed: 2 }, 'stored_no_summary'],
    ['unavailable', { summary: 'unavailable', removed: 2 }, 'summary_unavailable'],
    ['unwritable', { summary: 'unwritable', removed: 2 }, 'summary_kept'],
    ['a refusal from the store', { summary: 'refused', removed: 2 }, 'summary_kept'],
    ['a job stopped with nothing stored', { summary: 'stopped', removed: 2 }, 'summary_stopped'],
    ['a token this page does not know', { summary: 'queued', removed: 2 }, 'summary_unknown'],
    ['an older server that names neither', {}, 'stored'],
    [
      'the departure store failing, summary deleted',
      { summary: 'deleted', withdrew: false, removed: 2 },
      'unwithdrawn_deleted',
    ],
    [
      'the departure store failing, no summary',
      { summary: 'absent', withdrew: false, removed: 2 },
      'unwithdrawn_absent',
    ],
    [
      'the departure store failing, job stopped',
      { summary: 'stopped', withdrew: false, removed: 2 },
      'unwithdrawn_stopped',
    ],
    [
      'the departure store failing, summary kept',
      { summary: 'unwritable', withdrew: false, removed: 2 },
      'unwithdrawn_kept',
    ],
    [
      'the departure store failing, summary unread',
      { summary: 'unavailable', withdrew: false, removed: 2 },
      'unwithdrawn_unavailable',
    ],
    [
      'the departure store failing, unknown token',
      { summary: 'queued', withdrew: false, removed: 2 },
      'unwithdrawn_unknown',
    ],
    [
      'the departure store failing, an older server',
      { withdrew: false, removed: 2 },
      'unwithdrawn',
    ],
  ] as const)('says what happened to the summary store: %s', async (_name, answer, sentence) => {
    const DISCARDED = { annotation_discarded_at: 1000, annotation_revision_count: 0 };
    const page = mount({
      '/api/annotate': () => {
        page.state.data = withSentences(board(DISCARDED));
        return json({ ok: true, outcome: 'stored', persisted: true, withdrew: true, ...answer });
      },
    });
    await settle(page);
    await armed(page);
    await act(async () => {
      page.clock.advance(1_300);
    });
    await press(discard());
    await settle(page);
    expect(text('.next-cockpit-held-discard .next-cockpit-held-cue')).toBe(SENTENCES[sentence]);
  });

  it('says nothing was discarded when the store counted no revision, and keeps the drafts', async () => {
    const page = mount({
      '/api/annotate': () =>
        json({
          ok: true,
          outcome: 'stored',
          persisted: true,
          withdrew: true,
          summary: 'untouched',
          removed: 0,
        }),
    });
    await settle(page);
    type(goalBox(), 'half-typed words');
    page.state.data = withSentences(page.state.data as object);
    await page.poll(page.state.data);
    await press(discard());
    await act(async () => {
      page.clock.advance(1_300);
    });
    await press(discard());
    await settle(page);
    expect(text('.next-cockpit-held-discard .next-cockpit-held-cue')).toBe(SENTENCES.nothing);
    expect(goalBox().value).toBe('half-typed words');
  });

  /* A repeat press removes nothing, like a press over words never typed, but it is a different fact: the
     reply's `discarded` stamp is set, so "nothing was typed" would be false. The drafts go, because a stale
     tab still holding them would mint a new revision of words that were already discarded. */
  it('says a repeat discard was already done, and drops the drafts over the discarded words', async () => {
    const page = mount({
      '/api/annotate': () =>
        json({
          ok: true,
          outcome: 'stored',
          persisted: true,
          withdrew: true,
          summary: 'untouched',
          removed: 0,
          discarded: 1_760_001_000,
        }),
    });
    await settle(page);
    type(goalBox(), 'half-typed words');
    page.state.data = withSentences(page.state.data as object);
    await page.poll(page.state.data);
    await press(discard());
    await act(async () => {
      page.clock.advance(1_300);
    });
    await press(discard());
    await settle(page);
    expect(text('.next-cockpit-held-discard .next-cockpit-held-cue')).toBe(SENTENCES.already);
    expect(goalBox().value).not.toBe('half-typed words');
  });

  it('disarms on Escape without leaving the page, and the next arm is a new warning', async () => {
    const page = mount();
    await settle(page);
    await armed(page);
    const before = page.router.getRoute();
    fireEvent.keyDown(discard() as Element, { key: 'Escape' });
    await page.settle();
    expect(discard()?.textContent).toBe('Discard everything');
    expect(text('#next-cockpit-cue-alert')).toBe('');
    expect(page.router.getRoute()).toEqual(before);
    await press(discard());
    expect(text('#next-cockpit-cue-alert')).toBe(SENTENCES.armed);
  });

  it('lapses on its own after thirty seconds, leaving a disarmed control', async () => {
    const page = mount();
    await settle(page);
    await armed(page);
    await act(async () => {
      page.clock.advance(31_000);
    });
    await page.settle();
    expect(discard()?.textContent).toBe('Discard everything');
    // The assertive region holds a warning only while that arm stands, so a lapse takes it back.
    expect(text('#next-cockpit-cue-alert')).toBe('');
    expect(page.posts()).toBe(0);
  });

  it('says the server refused, and that it cannot tell when no answer came, never "discarded"', async () => {
    const refused = mount({
      '/api/annotate': () => json({ ok: true, outcome: 'refused', persisted: false }),
    });
    await settle(refused);
    await armed(refused);
    await act(async () => {
      refused.clock.advance(1_300);
    });
    await press(discard());
    await settle(refused);
    expect(text('.next-cockpit-held-discard .next-cockpit-held-cue')).toBe(SENTENCES.refused);
    refused.unmount();
    const silent = mount({ '/api/annotate': () => new Response('<html>', { status: 200 }) });
    await settle(silent);
    await armed(silent);
    await act(async () => {
      silent.clock.advance(1_300);
    });
    await press(discard());
    await settle(silent);
    expect(text('.next-cockpit-held-discard .next-cockpit-held-cue')).toBe(
      'Compass did not answer, so this page cannot tell whether the words were discarded.',
    );
    expect(silent.allPosts()).toHaveLength(1);
  });

  /* Another tab or dashboard saved newer words after this page drew revision 2. The discard names the revision
     the reader was shown, so the server refuses it rather than taking words the reader never saw. */
  it('tells a reader whose tab is stale that nothing was discarded, and shows the newer words it kept', async () => {
    const page = mount({
      '/api/annotate': (request) => {
        const body = request.body as Record<string, unknown>;
        if (body['expected_revision'] !== 2) {
          page.state.data = withSentences(board({}, { discarded: true }));
          return json({ ok: true, outcome: 'stored', persisted: true, withdrew: true, removed: 2 });
        }
        page.state.data = withSentences(
          board({}, { goal: 'Newer words from the other tab', revision: 3 }),
        );
        return json({
          ok: true,
          outcome: 'refused',
          persisted: false,
          revision: 3,
          withdrew: true,
        });
      },
    });
    await settle(page);
    await armed(page);
    await act(async () => {
      page.clock.advance(1_300);
    });
    await press(discard());
    await settle(page);
    expect(page.allPosts()).toHaveLength(1);
    expect(page.allPosts()[0]?.body).toEqual({
      harness: 'claude',
      sid: 's1',
      clear: true,
      expected_revision: 2,
    });
    expect(text('.next-cockpit-held-discard .next-cockpit-held-cue')).toBe(SENTENCES.refused);
    expect(text('#next-cockpit-cue-status')).toBe(SENTENCES.refused);
    expect(goalBox().value).toBe('Newer words from the other tab');
  });

  it('keeps what a reader with a stale tab was typing when the discard is refused', async () => {
    const page = mount({
      '/api/annotate': () => {
        page.state.data = withSentences(
          board({}, { goal: 'Newer words from the other tab', revision: 3 }),
        );
        return json({
          ok: true,
          outcome: 'refused',
          persisted: false,
          revision: 3,
          withdrew: true,
        });
      },
    });
    await settle(page);
    type(goalBox(), 'half-typed words');
    page.state.data = withSentences(page.state.data as object);
    await page.poll(page.state.data);
    await press(discard());
    await act(async () => {
      page.clock.advance(1_300);
    });
    await press(discard());
    await settle(page);
    expect(text('.next-cockpit-held-discard .next-cockpit-held-cue')).toBe(SENTENCES.refused);
    expect(goalBox().value).toBe('half-typed words');
  });

  it('withdraws the Intent log’s retained rows the moment the discard lands, before the board has refreshed', async () => {
    const page = mount({
      '/api/annotations': () =>
        json({
          annotations: [
            { harness: 'claude', sid: 's1', goal: 'Saved goal', revision: 2, revision_count: 1 },
          ],
          intent_revision: 'r1',
        }),
      '/api/annotate': () => json({ ok: true, outcome: 'stored', persisted: true, withdrew: true }),
    });
    await settle(page);
    // Visit the log so it holds the rows, then come back to the session and discard.
    await page.go('#n=intent');
    expect(document.body.textContent).toContain('Saved goal');
    await page.go('#n=session:alpha%2Fapp:claude:s1');
    await armed(page);
    await act(async () => {
      page.clock.advance(1_300);
    });
    page.state.routes['/api/annotations'] = () => 'hold';
    await press(discard());
    await settle(page);
    await page.go('#n=intent');
    expect(screen.queryByText('Saved goal', { exact: true })).toBeNull();
    expect(document.body.textContent).toContain('Loading saved goals.');
  });
});

/* The two presses of a discard are the reader's reading of what is stored and the reader's agreement to
   delete it. What they read is what the second press names, whatever a refresh brought between them. */
describe('Discard everything names the words the reader was shown when they armed it', () => {
  const NEWER = 'Newer words from the other tab';

  it('sends the revision shown at the first press when a refresh brings another tab’s words before the second', async () => {
    const page: ReturnType<typeof mount> = mount({
      '/api/annotate': (request) => {
        const body = request.body as Record<string, unknown>;
        if (body['expected_revision'] === 2) {
          page.state.data = withSentences(board({}, { goal: NEWER, revision: 3 }));
          return json({
            ok: true,
            outcome: 'refused',
            persisted: false,
            revision: 3,
            withdrew: true,
          });
        }
        page.state.data = withSentences(board({}, { discarded: true }));
        return json({ ok: true, outcome: 'stored', persisted: true, withdrew: true, removed: 2 });
      },
    });
    await settle(page);
    await armed(page);
    // Another tab saved revision 3; the poll draws it while the warning stands.
    await page.poll(withSentences(board({}, { goal: NEWER, revision: 3 })));
    await act(async () => {
      page.clock.advance(1_300);
    });
    await press(discard());
    await settle(page);
    expect(page.allPosts()).toHaveLength(1);
    expect(page.allPosts()[0]?.body).toEqual({
      harness: 'claude',
      sid: 's1',
      clear: true,
      expected_revision: 2,
    });
    expect(text('.next-cockpit-held-discard .next-cockpit-held-cue')).toBe(SENTENCES.refused);
    expect(goalBox().value).toBe(NEWER);
  });

  it('names the newer revision when the reader arms again after the refresh', async () => {
    const page = mount({
      '/api/annotate': () => json({ ok: true, outcome: 'stored', persisted: true, withdrew: true }),
    });
    await settle(page);
    await armed(page);
    fireEvent.keyDown(discard() as Element, { key: 'Escape' });
    await page.settle();
    await page.poll(withSentences(board({}, { goal: NEWER, revision: 3 })));
    await press(discard());
    await act(async () => {
      page.clock.advance(1_300);
    });
    await press(discard());
    await settle(page);
    expect(page.allPosts()[0]?.body).toMatchObject({ clear: true, expected_revision: 3 });
  });
});

/* A refused discard removes the Confirm control the reader was on, and the menu that held the other copy is
   closed, so focus has nowhere to stay. It goes to More, where the words are managed, and only when the
   reader has not already gone somewhere else. */
describe('after a discard that left the words standing', () => {
  const offer = () => discard();
  const REFUSED = () => json({ ok: true, outcome: 'refused', persisted: false, withdrew: true });
  const confirmAfterDwell = async (page: ReturnType<typeof mount>) => {
    await settle(page);
    await armed(page);
    await act(async () => {
      page.clock.advance(1_300);
    });
    await press(discard());
  };

  it('puts focus on Discard everything when the reader is still where the Confirm control was', async () => {
    const page = mount({ '/api/annotate': REFUSED });
    await confirmAfterDwell(page);
    await settle(page);
    expect(text('.next-cockpit-held-discard .next-cockpit-held-cue')).toBe(SENTENCES.refused);
    expect(offer()).not.toBeNull();
    expect(document.activeElement).toBe(offer());
  });

  it('puts focus on Discard everything when the reader had focused the Confirm control itself', async () => {
    const page = mount({ '/api/annotate': REFUSED });
    await settle(page);
    await armed(page);
    await act(async () => {
      page.clock.advance(1_300);
    });
    (discard() as HTMLElement).focus();
    await press(discard());
    await settle(page);
    expect(document.activeElement).toBe(offer());
  });

  it('leaves focus in the goal box when the reader moved there while the store held the request', async () => {
    const page = mount({ '/api/annotate': () => 'hold' });
    await confirmAfterDwell(page);
    goalBox().focus();
    expect(document.activeElement).toBe(goalBox());
    await page.release('/api/annotate', REFUSED());
    await settle(page);
    expect(text('.next-cockpit-held-discard .next-cockpit-held-cue')).toBe(SENTENCES.refused);
    expect(document.activeElement).toBe(goalBox());
  });

  it('asks for no focus on the page a refusal found the reader had left, so returning moves nothing', async () => {
    const page = mount({ '/api/annotate': () => 'hold' });
    await confirmAfterDwell(page);
    await page.go('#n=sessions');
    await page.release('/api/annotate', REFUSED());
    await settle(page);
    // The reader comes back long after, to a card nobody asked to move focus into.
    await page.advance(40_000);
    await page.go('#n=session:alpha%2Fapp:claude:s1');
    await page.settle();
    expect(offer()).not.toBeNull();
    expect(document.activeElement).toBe(document.body);
  });

  it('keeps focus where a discard that took the words has always put it', async () => {
    const page = mount({
      '/api/annotate': () => {
        page.state.data = withSentences(board({}, { discarded: true }));
        return json({ ok: true, outcome: 'stored', persisted: true, withdrew: true, removed: 2 });
      },
    });
    await confirmAfterDwell(page);
    await settle(page);
    expect(text('.next-cockpit-held-discard .next-cockpit-held-cue')).toBe(SENTENCES.stored);
    expect(document.activeElement).not.toBe(offer());
  });
});
