import { act, fireEvent, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { POLICY, ROUTE } from '../drift/testing';
import { clock } from '../observed';
import { trimToRule } from './annotation';
import { json, mountIntent } from './testing';
import {
  editGoal,
  board,
  control,
  goalBox,
  inert,
  mountSession,
  stored,
  text,
  type,
} from './panel.testing';

/* A later direction is quoted, with its time, where the reader chooses what to do with it, and each choice
   acts on its first press. Add as a line and Make it the goal start from the rule in the message rather than
   the whole message, say so, and are saved by the card's one Save goal. */

const asked = () =>
  document.querySelector<HTMLElement>('[data-next-cockpit-direction-question]') as HTMLElement;
const settle = async (page: { settle: () => Promise<void> }) => {
  await page.settle();
  await page.settle();
};
const press = async (button: Element | null) => {
  await act(async () => {
    fireEvent.click(button as Element);
  });
};

const fact = (id: string, at: number, summary: string) => ({
  fact_id: id,
  type: 'user_message',
  by: 'person:me',
  summary,
  at,
  source_session: { harness: 'claude', sid: 's1' },
});
const record =
  (...facts: unknown[]) =>
  () =>
    json({ semantic: { facts } });

const SAVED = { goal: 'Ship the worker', revision: 1 };
const SAVED_AT = { annotation_goal_saved_at: 500, annotation_at: 500 };
const WHOLE = 'Keep the flag off by default. Then run the targeted tests, and push.';
const RULE = 'Keep the flag off by default.';
const HINT = 'Write the rule, not the moment.';

function mount(extra: Record<string, unknown> = {}) {
  return mountSession({
    store: SAVED,
    session: SAVED_AT,
    routes: {
      '/api/project-context': record(fact('f1', 600, 'Keep the flag off by default.')),
      '/api/direction': (request: unknown) => {
        const body = (request as { body?: { fact_ids?: string[] } })?.body;
        void body;
        return json({
          ok: true,
          text: WHOLE,
          clipped: false,
          results: [{ ok: true, text: WHOLE, clipped: false }],
          goal_choice: { fact_id: 'f1', text: WHOLE, at: 600, cut: false },
        });
      },
      '/api/annotate': () => stored(2),
      ...extra,
    },
  });
}

describe('a later direction is quoted where it is settled', () => {
  it('quotes the whole message under its time before any press, beside the three choices', async () => {
    const page = mount();
    await settle(page);
    expect(text('[data-next-cockpit-direction-question]')).toContain(
      `You sent this message later, at ${clock(600)}.`,
    );
    expect(text('[data-next-cockpit-direction-whole]')).toContain(WHOLE);
    expect(
      [
        ...document.querySelectorAll(
          '[data-next-cockpit-direction-question] button[data-next-cockpit-action]',
        ),
      ].map((b) => b.textContent),
    ).toEqual(['Add as a line', 'Make it the goal', 'Leave it']);
  });

  it('dates a message that repeats the saved goal without claiming it adds something', async () => {
    const page = mount({
      '/api/project-context': record(fact('f1', 600, SAVED.goal)),
      '/api/direction': () =>
        json({ ok: true, results: [{ ok: true, text: SAVED.goal, clipped: false }] }),
    });
    await settle(page);
    expect(
      within(asked()).getByText(`You sent this message later, at ${clock(600)}.`),
    ).toBeInTheDocument();
    expect(text('[data-next-cockpit-direction-whole]')).toContain(SAVED.goal);
    expect(text('[data-next-cockpit-direction-question]')).not.toContain('does not mention');
  });

  it('settles on the first press of Leave it, with the words already on screen', async () => {
    const page = mount({ '/api/annotate': () => stored(1, { outcome: 'unchanged' }) });
    await settle(page);
    await press(control('direction-keep'));
    await settle(page);
    expect(page.allPosts().map((p) => p.path)).toEqual(['/api/direction', '/api/annotate']);
    expect(page.allPosts()[1]?.body).toMatchObject({ settle_through: 600, expected_revision: 1 });
  });
});

describe('Leave it names the revision on screen', () => {
  it('sends the revision a save minted, not the one the page loaded with', async () => {
    const sent: unknown[] = [];
    const page = mount({
      '/api/annotate': (request: unknown) => {
        const body = (request as { body?: Record<string, unknown> })?.body ?? {};
        if ('settle_through' in body) {
          sent.push(body['expected_revision']);
          return body['expected_revision'] === 2
            ? stored(2, { outcome: 'unchanged' })
            : json({ ok: true, outcome: 'conflict', persisted: false });
        }
        return stored(2);
      },
    });
    await settle(page);
    editGoal();
    type(goalBox(), 'v2');
    await press(control('held-save'));
    await settle(page);
    await page.poll(board(SAVED_AT, { goal: 'v2', revision: 2 }));
    await settle(page);
    await press(control('direction-keep'));
    await settle(page);
    expect(sent).toEqual([2]);
  });

  it('keeps the quote whole after a refusal, and the next press settles', async () => {
    let calls = 0;
    const page = mount({
      '/api/annotate': () => {
        calls += 1;
        return calls === 1
          ? json({ ok: true, outcome: 'conflict', persisted: false })
          : stored(1, { outcome: 'unchanged' });
      },
    });
    await settle(page);
    await press(control('direction-keep'));
    await settle(page);
    expect(text('[data-next-cockpit-direction-whole]')).toContain(WHOLE);
    await press(control('direction-keep'));
    await settle(page);
    expect(page.posts('/api/annotate')).toBe(2);
    expect(page.posts('/api/direction')).toBe(1);
  });
});

describe('Save goal beside the unanswered lines question', () => {
  it('stays inert after Make it the goal then Add as a line, with one goal button', async () => {
    const page = mountSession({
      store: { goal: 'Ship the worker', lines: ['A standing line'], revision: 2 },
      session: SAVED_AT,
      routes: {
        '/api/project-context': record(fact('f1', 600, 'Keep the flag off by default.')),
        '/api/direction': () =>
          json({
            ok: true,
            text: WHOLE,
            clipped: false,
            results: [{ ok: true, text: WHOLE, clipped: false }],
            goal_choice: { fact_id: 'f1', text: WHOLE, at: 600, cut: false },
          }),
        '/api/annotate': () => stored(3),
      },
    });
    await settle(page);
    await press(control('direction-goal'));
    await settle(page);
    await press(control('direction-add'));
    await settle(page);
    expect(inert(control('held-save'))).toBe(true);
    const goals = [...document.querySelectorAll('button')].filter(
      (b) => b.textContent === 'Make it the goal',
    );
    expect(goals).toHaveLength(1);
  });
});

describe('Add as a line', () => {
  it('opens the rule with its hint on the first press and is saved by the one Save goal', async () => {
    const page = mount();
    await settle(page);
    await press(control('direction-add'));
    await settle(page);
    const line = document.querySelector('[data-next-cockpit-direction-key]') as HTMLTextAreaElement;
    expect(line.value).toBe(RULE);
    expect(text('[data-next-cockpit-direction-line]')).toContain(HINT);
    expect(text('[data-next-cockpit-direction-line] label')).toBe(
      `from your ${clock(600)} message · not saved`,
    );
    const saves = [...document.querySelectorAll('button')].filter((b) =>
      /^save\b/i.test(b.textContent ?? ''),
    );
    expect(saves.map((b) => b.textContent)).toEqual(['Save goal']);
    expect(inert(control('held-save'))).toBe(false);
    await press(control('held-save'));
    await settle(page);
    expect(page.allPosts().at(-1)?.body).toMatchObject({
      add_direction: 'f1',
      text: RULE,
      expected_revision: 1,
    });
    expect(document.querySelector('[data-next-cockpit-direction-key]')).toBeNull();
  });
});

const codexDirectionRow = {
  ...SAVED_AT,
  harness: 'codex',
  codex_hold_version: 'before',
  codex_held_prompt_fields: [],
};

const REVIEW_DIGEST = 'a'.repeat(64);

function codexDirection() {
  return mountSession({
    hash: '#n=session:alpha%2Fapp:codex:s1',
    store: SAVED,
    session: codexDirectionRow,
    routes: {
      '/api/project-context': () =>
        json({
          codex_hold_versions: { s1: 'before' },
          semantic: {
            facts: [{ ...fact('f1', 600, WHOLE), source_session: { harness: 'codex', sid: 's1' } }],
          },
        }),
      '/api/direction': () =>
        json({
          ok: true,
          text: WHOLE,
          hold_version: 'before',
          goal_choice: {
            fact_id: 'f1',
            text: WHOLE,
            at: 600,
            cut: false,
            review_digest: REVIEW_DIGEST,
          },
          results: [{ ok: true, text: WHOLE, clipped: false }],
        }),
      '/api/annotate': () => stored(2),
    },
  });
}

async function reclassifyDirection(page: ReturnType<typeof codexDirection>) {
  page.state.routes['/api/project-context'] = () =>
    json({
      codex_hold_versions: { s1: 'after' },
      semantic: {
        facts: [
          {
            ...fact('f1', 600, WHOLE),
            source_session: { harness: 'codex', sid: 's1' },
            codex_held: true,
          },
        ],
      },
    });
  await page.poll({
    ...board(
      { ...codexDirectionRow, codex_hold_version: 'after', codex_held_prompt_fields: ['title'] },
      SAVED,
    ),
    generated: 1001,
  });
  await settle(page);
}

it.each([false, true])(
  'keeps a generated Codex goal bound until an actual edit (%s)',
  async (edited) => {
    const page = codexDirection();
    await settle(page);
    await press(control('direction-goal'));
    await settle(page);
    expect(goalBox().value).toBe(RULE);
    expect(text('[data-next-cockpit-goal-source]')).toBe(
      'Drafted from the prompt you chose · not saved',
    );
    if (edited) type(goalBox(), RULE + ' Use my wording.');
    await reclassifyDirection(page);
    if (edited) expect(goalBox().value).toBe(RULE + ' Use my wording.');
    else {
      expect(goalBox()).toBeNull();
      expect(text('[data-next-cockpit-goal-source]')).toMatch(/^You wrote this · saved/);
    }
    const save = control('held-save');
    if (save) await press(save);
    const post = page.allPosts().find(({ path }) => path === '/api/annotate');
    if (edited) {
      expect(post?.body).toMatchObject({ goal: RULE + ' Use my wording.' });
      expect(post?.body).not.toHaveProperty('direction_source');
    } else {
      expect(post).toBeUndefined();
    }
  },
);

it('sends the reviewed source with an untouched Codex direction excerpt', async () => {
  const page = codexDirection();
  await settle(page);
  await press(control('direction-goal'));
  await settle(page);
  await press(control('held-save'));
  expect(page.allPosts().find(({ path }) => path === '/api/annotate')?.body).toMatchObject({
    goal: RULE,
    direction_source: { fact_id: 'f1', at: 600, review_digest: REVIEW_DIGEST },
  });
});

it('withdraws the pending outcome excerpt when its Codex source becomes held', async () => {
  const page = codexDirection();
  await settle(page);
  await press(control('direction-add'));
  await settle(page);
  expect(
    (document.querySelector('[data-next-cockpit-direction-area] textarea') as HTMLTextAreaElement)
      ?.value ??
      (document.querySelector('textarea[data-next-focus^="direction:"]') as HTMLTextAreaElement)
        ?.value,
  ).toBe(RULE);
  await reclassifyDirection(page);
  const save = control('held-save');
  if (save) await press(save);
  expect(page.posts('/api/annotate')).toBe(0);
});

describe('Make it the goal', () => {
  it.each([
    ['codex', false],
    ['claude', false],
    ['codex', true],
    ['claude', true],
  ] as const)('lets Find handle a %s direction draft after typing: %s', async (harness, typed) => {
    const route = { ...ROUTE, harness };
    const found = 'Ship the queue worker with the flag off.';
    const edit = 'Keep the flag off until the first delivery.';
    const page = mountIntent({
      hash: `#n=session:alpha%2Fapp:${harness}:s1`,
      data: {
        ...board({
          harness,
          ...(harness === 'codex' ? codexDirectionRow : {}),
        }),
        reading: POLICY,
        reading_routes: { [harness]: route },
      },
      routes: {
        '/api/project-context': () =>
          json({
            codex_hold_versions: { s1: 'before' },
            semantic: {
              facts: [{ ...fact('f1', 600, WHOLE), source_session: { harness, sid: 's1' } }],
            },
          }),
        '/api/direction': () =>
          json({
            ok: true,
            text: WHOLE,
            hold_version: 'before',
            goal_choice: { fact_id: 'f1', at: 600, text: WHOLE, cut: false },
            results: [{ ok: true, text: WHOLE, clipped: false }],
          }),
        '/api/goal/find': () => 'hold',
      },
    });
    await settle(page);
    await press(control('direction-goal'));
    await settle(page);
    expect(goalBox().value).toBe(RULE);
    await press(control('goal-find'));
    expect(page.posts('/api/goal/find')).toBe(1);
    if (typed) type(goalBox(), edit);
    await page.release(
      '/api/goal/find',
      json({
        ok: true,
        produced: true,
        route,
        found: {
          goal: found,
          receipt: 'signed-result',
          hold_version: 'before',
          cites: [{ fact_id: 'f1', at: 600, ordinal: 2, quotes: [RULE] }],
          found_at: 700,
        },
      }),
    );
    await settle(page);
    expect(goalBox().value).toBe(typed ? edit : found);
    expect(!!document.querySelector('[data-next-goal-detected]')).toBe(!typed);
    if (typed) {
      expect(text('[data-next-find-goal-note]')).toBe(
        'A goal was found, but you had started typing one, so the box was left as it is.',
      );
    }
  });

  it.each([undefined, 'same'])(
    'uses a Codex direction only with a matching hold version (%s)',
    async (version) => {
      const page = mountSession({
        hash: '#n=session:alpha%2Fapp:codex:s1',
        store: SAVED,
        session: {
          ...SAVED_AT,
          harness: 'codex',
          codex_held_prompt_fields: [],
          codex_hold_version: 'same',
        },
        routes: {
          '/api/project-context': () =>
            json({
              codex_hold_versions: { s1: 'same' },
              semantic: {
                facts: [
                  { ...fact('f1', 600, RULE), source_session: { harness: 'codex', sid: 's1' } },
                ],
              },
            }),
          '/api/direction': () =>
            json({
              ok: true,
              hold_version: version,
              results: [{ ok: true, text: WHOLE, clipped: false }],
              goal_choice: { fact_id: 'f1', text: WHOLE, at: 600, cut: false },
            }),
        },
      });
      await settle(page);
      expect(control('direction-goal')).toBeTruthy();
      await press(control('direction-goal'));
      await settle(page);
      if (version) expect(goalBox().value).toBe(RULE);
      else expect(goalBox()?.value).not.toBe(RULE);
    },
  );

  it('fills the goal with the rule and its hint on the first press, saved by the one Save goal', async () => {
    const page = mount();
    await settle(page);
    await press(control('direction-goal'));
    await settle(page);
    expect(goalBox().value).toBe(RULE);
    expect(text('[data-next-cockpit-held-field="goal"]')).toContain(HINT);
    const saves = [...document.querySelectorAll('button')].filter((b) =>
      /^save\b/i.test(b.textContent ?? ''),
    );
    expect(saves.map((b) => b.textContent)).toEqual(['Save goal']);
  });
});

describe('the rule in a direction', () => {
  it('is its first sentence, and a message with no sentence break is its own rule', () => {
    expect(trimToRule(WHOLE)).toBe(RULE);
    expect(trimToRule('Do it the careful way, with a flag')).toBe(
      'Do it the careful way, with a flag',
    );
    expect(trimToRule('\n\nFirst line without a stop\nSecond line. Third.')).toBe(
      'First line without a stop',
    );
    expect(trimToRule('Ship v1.2 first. Then more.')).toBe('Ship v1.2 first.');
    expect(trimToRule('')).toBe('');
  });

  it('does not stop at a list marker, an abbreviation or a one-word opener', () => {
    expect(trimToRule('1. Fix auth and add tests')).toBe('Fix auth and add tests');
    expect(trimToRule('- Keep the flag off')).toBe('Keep the flag off');
    expect(trimToRule('Use e.g. a lock file for caching. Then more.')).toBe(
      'Use e.g. a lock file for caching.',
    );
    expect(trimToRule('Yes. Do it, and keep the flag off')).toBe(
      'Yes. Do it, and keep the flag off',
    );
    expect(trimToRule('Actually, stop. Do it differently')).toBe(
      'Actually, stop. Do it differently',
    );
  });
});

describe('keeping the standing outcome lines', () => {
  it('asks with two buttons beside the question after a direction becomes the goal', async () => {
    const page = mountSession({
      store: { ...SAVED, lines: ['A standing line'], revision: 2 },
      session: SAVED_AT,
      routes: {
        '/api/project-context': record(fact('f1', 600, 'Keep the flag off by default.')),
        '/api/direction': () =>
          json({
            ok: true,
            results: [{ ok: true, text: WHOLE, clipped: false }],
            goal_choice: { fact_id: 'f1', text: WHOLE, at: 600, cut: false },
          }),
      },
    });
    await settle(page);
    await press(control('direction-goal'));
    await settle(page);
    const asked = document.querySelector('[data-next-direction-lines-question]') as HTMLElement;
    expect(asked.textContent).toContain('Keep your standing outcome lines with this goal?');
    const buttons = [...asked.querySelectorAll('button')];
    expect(buttons.map((b) => b.textContent)).toEqual([
      'Keep outcome lines',
      'Clear outcome lines',
    ]);
    for (const button of buttons) expect(button.getAttribute('data-variant')).not.toBe('ghost');
  });
});
