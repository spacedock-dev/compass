import { act, fireEvent } from '@testing-library/react';
import { expect, it } from 'vitest';
import { POLICY, ROUTE } from '../drift/testing';
import { json, mountIntent } from './testing';
import { board, control, goalBox, stored } from './panel.testing';

it.each([false, true])(
  'keeps an eligible Find result or allows a new Find after withdrawal (held: %s)',
  async (withdrawn) => {
    const first = 'Build the delivery service.';
    const goal = 'Rename the workers before opening the queue.';
    const replacement = 'Keep the existing retry policy.';
    const route = { ...ROUTE, harness: 'codex' };
    const data = (version: string, windows: number[][]) => ({
      ...board({
        harness: 'codex',
        first_prompt: first,
        codex_hold_version: version,
        codex_hold_windows: windows,
        codex_held_prompt_fields: [],
      }),
      reading: POLICY,
      reading_routes: { codex: route },
    });
    let finds = 0;
    const page = mountIntent({
      hash: '#n=session:alpha%2Fapp:codex:s1',
      data: data('before', []),
      routes: {
        '/api/goal/find': () => {
          const again = ++finds === 2;
          const text = again ? replacement : goal;
          return json({
            ok: true,
            produced: true,
            route,
            found: {
              goal: text,
              found_at: 200 + finds,
              receipt: again ? 'second-result' : 'first-result',
              hold_version: again ? 'after' : 'before',
              cites: [
                { fact_id: again ? 'f3' : 'f2', ordinal: 2, at: again ? 120 : 110, quotes: [text] },
              ],
            },
          });
        },
        '/api/annotate': () => stored(1),
      },
    });
    const press = async (action: string) => {
      const button = control(action);
      if (!button) throw new Error(`Missing control ${action}`);
      await act(async () => fireEvent.click(button));
      await page.settle();
    };
    const detected = () => document.querySelector('[data-next-goal-detected]');
    await page.settle();
    await press('goal-find');
    expect(goalBox().value).toBe(goal);
    expect(detected()?.textContent).toBe('Goal detected');
    await page.poll(data('after', [withdrawn ? [105, 115] : [130, 140]]));
    await page.settle();
    expect(goalBox().value).toBe(withdrawn ? first : goal);
    if (withdrawn) {
      expect(detected()).toBeNull();
      await press('goal-find');
      expect(goalBox().value).toBe(replacement);
    }
    expect(detected()?.textContent).toBe('Goal detected');
    await press('held-save');
    expect(page.allPosts().find((post) => post.path === '/api/annotate')?.body).toMatchObject({
      goal: withdrawn ? replacement : goal,
      found_goal: { receipt: withdrawn ? 'second-result' : 'first-result' },
    });
  },
);

it('withdraws an unedited found goal when its hold store becomes unreadable', async () => {
  const text = 'Rename the workers before opening the queue.';
  const route = { ...ROUTE, harness: 'codex' };
  const data = (fields: unknown) => ({
    ...board({
      harness: 'codex',
      first_prompt: text,
      first_prompt_at: 100,
      codex_held_prompt_fields: fields,
    }),
    reading: POLICY,
    reading_routes: { codex: route },
  });
  const page = mountIntent({
    hash: '#n=session:alpha%2Fapp:codex:s1',
    data: data([]),
    routes: {
      '/api/goal/find': () =>
        json({
          ok: true,
          produced: true,
          why: '',
          route,
          found: {
            goal: text,
            found_at: 200,
            receipt: 'signed-result',
            cites: [{ fact_id: 'f1', ordinal: 1, at: 100, quotes: [text] }],
          },
        }),
      '/api/annotate': () => stored(1),
    },
  });
  await page.settle();
  const press = async (s: string) => {
    await act(async () => {
      const button = control(s);
      if (button) fireEvent.click(button);
    });
    await page.settle();
    await page.settle();
  };
  await press('goal-find');
  expect(document.querySelector('[data-next-goal-detected]')).not.toBeNull();
  await page.poll(data(null));
  await page.settle();
  expect(document.querySelector('[data-next-goal-detected]')).toBeNull();
  expect(goalBox().value).toBe('');
  await press('held-save');
  expect(page.allPosts().find((p) => p.path === '/api/annotate')).toBeUndefined();
});
