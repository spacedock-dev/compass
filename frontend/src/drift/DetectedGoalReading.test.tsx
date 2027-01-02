import { screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { goalBox, type } from '../intent/panel.testing';
import {
  ROUTE,
  driftBoard,
  textOf,
  byAction,
  json,
  mountDrift,
  press,
  readingPosts,
} from './testing';

/* Analyze drift over a session whose only goal is the one it set with /goal: the press adopts that goal
   by name, with its words and its time, so the model reads against what the reader sees. */
const GOAL = 'The findings file exists and every check in it passes';
const routes = { '/api/reading': () => json({ ok: true, job: { id: 'j1', steps: [] } }) };
const goalless = { store: { goal: '', lines: [], revision: 0 } };

describe('Analyze drift on a detected goal', () => {
  it('sends that goal, by source, words and time, when the reader has not edited it', async () => {
    const page = mountDrift({
      ...goalless,
      session: { session_goal: { text: GOAL, at: 500 } },
      routes,
    });
    await page.settle();
    await page.settle();
    expect(goalBox().value).toBe(GOAL);
    await press(byAction('reading-ask'));
    await page.settle();
    expect(readingPosts(page)).toHaveLength(1);
    expect(readingPosts(page)[0]?.body).toMatchObject({
      adopt: 'session-goal',
      expected_prompt: GOAL,
      expected_prompt_at: 500,
      expected_revision: 0,
      consent_token: ROUTE.consent_token,
    });
  });

  it('sends the excerpt, never the whole words, for a goal over the Goal limit', async () => {
    const excerpt = GOAL.slice(0, 30).trim();
    const page = mountDrift({
      ...goalless,
      session: { session_goal: { text: `${GOAL} ${GOAL}`, at: 500, offered: excerpt, cut: true } },
      routes,
    });
    await page.settle();
    await page.settle();
    await press(byAction('reading-ask'));
    await page.settle();
    expect(readingPosts(page)[0]?.body).toMatchObject({
      adopt: 'session-goal',
      expected_prompt: excerpt,
    });
  });

  it('is refused over an edit, so the model never reads words that are not on screen', async () => {
    const page = mountDrift({
      ...goalless,
      session: { session_goal: { text: GOAL, at: 500 } },
      routes,
    });
    await page.settle();
    await page.settle();
    type(goalBox(), `${GOAL}, and the report is linked`);
    await press(byAction('reading-ask'));
    await page.settle();
    expect(readingPosts(page)).toEqual([]);
  });
});

describe('a check that saves a found goal first', () => {
  async function saveWith(
    route: Record<string, unknown>,
    goal = GOAL,
    revision = 1,
    receipt = json({ ok: true, outcome: 'stored', persisted: true, revision, saved_revision: 1 }),
  ) {
    const page = mountDrift({
      ...goalless,
      routes: {
        ...routes,
        '/api/goal/find': () =>
          json({
            ok: true,
            produced: true,
            why: '',
            route: ROUTE,
            found: {
              goal: GOAL,
              found_at: 1000,
              cites: [{ fact_id: 'u1', ordinal: 1, at: 100, quotes: [GOAL] }],
            },
          }),
        '/api/annotate': () => 'hold',
      },
    });
    await page.settle();
    await press(screen.getByRole('button', { name: 'Find goal' }));
    await page.settle();
    await press(byAction('reading-ask'));
    expect(readingPosts(page)).toEqual([]);
    page.state.data = driftBoard({
      store: { goal, revision, lines: [] },
      payload: { reading_routes: { claude: route } },
    });
    await page.release('/api/annotate', receipt);
    await page.settle();
    return page;
  }

  it('waits for the reader to press again if another tab replaced the goal after the save', async () => {
    const latest = 'Ship the replacement goal';
    const page = await saveWith(ROUTE, latest, 2);
    expect(readingPosts(page)).toEqual([]);
    expect(screen.getByRole('region', { name: 'Goal' }).textContent).toContain(latest);
    expect(textOf('[aria-labelledby="next-session-drift-heading"]')).toContain(
      'Review the saved goal before pressing Check progress again.',
    );
    await press(byAction('reading-ask'));
    await page.settle();
    expect(readingPosts(page).map((p) => p.body)).toMatchObject([{ expected_revision: 2 }]);
  });

  it('asks the reader to review a matching goal when the save reply was lost', async () => {
    const page = await saveWith(ROUTE, GOAL, 1, new Response('not json'));
    expect(readingPosts(page)).toEqual([]);
    expect(screen.getByRole('region', { name: 'Goal' }).textContent).toContain(GOAL);
    expect(textOf('[aria-labelledby="next-session-drift-heading"]')).toContain(
      'Review the saved goal before pressing Check progress again.',
    );
  });

  it('checks the saved revision with the settings the reader saw before saving', async () => {
    const page = await saveWith({ ...ROUTE, notice_due: false });
    expect(readingPosts(page).map((p) => p.body)).toMatchObject([
      { expected_revision: 1, consent_token: ROUTE.consent_token },
    ]);
  });

  it('shows the reader why the route is unavailable after saving the goal', async () => {
    const note = 'No reader is available on this machine.';
    const page = await saveWith({ provider: '', note });
    expect(readingPosts(page)).toEqual([]);
    expect(screen.getByRole('region', { name: 'Goal' }).textContent).toContain(GOAL);
    const shown = textOf('[aria-labelledby="next-session-drift-heading"]');
    expect(shown).toContain(note);
    expect(shown).not.toContain('Update and restart Compass');
    expect(shown).not.toContain('Check settings changed');
  });

  it('keeps the goal and asks the reader to review settings changed during the save', async () => {
    const page = await saveWith({ ...ROUTE, consent_token: 'b'.repeat(64), ci_read: 'off' });
    expect(screen.getByRole('region', { name: 'Goal' }).textContent).toContain(GOAL);
    expect(readingPosts(page)).toEqual([]);
    expect(textOf('[aria-labelledby="next-session-drift-heading"]')).toContain(
      'Check settings changed. No check started.',
    );
    await press(byAction('reading-ask'));
    expect(readingPosts(page).map((p) => p.body)).toMatchObject([
      { expected_revision: 1, consent_token: 'b'.repeat(64) },
    ]);
  });
});
