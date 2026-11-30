import { act, fireEvent } from '@testing-library/react';
import { expect, it } from 'vitest';
import { POLICY, ROUTE } from '../drift/testing';
import { json, mountIntent } from './testing';
import { board, control, goalBox, stored } from './panel.testing';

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
