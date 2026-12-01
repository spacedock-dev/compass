import { act, fireEvent, screen } from '@testing-library/react';
import { expect, it } from 'vitest';
import { POLICY, ROUTE } from '../drift/testing';
import { json, mountIntent } from './testing';
import { board, control, goalBox, lineBoxes, stored } from './panel.testing';

it.each([
  {
    name: 'a versioned answer from an unversioned row when refresh fails',
    rowVersion: undefined,
    answerVersion: 'same',
    displays: false,
  },
  {
    name: 'a same-version refresh',
    rowVersion: 'same',
    answerVersion: 'same',
    displays: true,
  },
  {
    name: 'both row and answer omitting the version',
    rowVersion: undefined,
    answerVersion: undefined,
    displays: true,
  },
])('handles Find with $name', async ({ rowVersion, answerVersion, displays }) => {
  const goal = 'Keep the queue intact.';
  const route = { ...ROUTE, harness: 'codex' };
  const data = {
    ...board({
      harness: 'codex',
      first_prompt: '',
      ...(rowVersion === undefined
        ? {}
        : { codex_hold_version: rowVersion, codex_held_prompt_fields: [] }),
    }),
    reading: POLICY,
    reading_routes: { codex: route },
  };
  const page = mountIntent({
    hash: '#n=session:alpha%2Fapp:codex:s1',
    data,
    routes: { '/api/goal/find': () => 'hold' },
  });
  await page.settle();
  const find = control('goal-find');
  if (!find) throw new Error('Missing Find goal control');
  await act(async () => fireEvent.click(find));
  if (rowVersion) await page.poll(data);
  if (!displays) page.state.data = null;
  await page.release(
    '/api/goal/find',
    json({
      ok: true,
      produced: true,
      route,
      found: {
        goal,
        found_at: 200,
        receipt: 'signed-result',
        ...(answerVersion === undefined ? {} : { hold_version: answerVersion }),
        cites: [{ fact_id: 'f1', at: 100, ordinal: 1, quotes: [goal] }],
      },
    }),
  );
  await page.settle();
  await page.settle();
  expect(!!document.querySelector('[data-next-goal-detected]')).toBe(displays);
  expect(goalBox().value).toBe(displays ? goal : '');
  if (!displays) {
    expect(control('goal-find')).toBeTruthy();
    expect(document.querySelector('[data-next-find-goal-note]')?.textContent).toBe(
      'Compass could not look for a goal just now. Nothing was changed.',
    );
  }
});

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

it('requires a fresh Find after hold classification returns at the same version', async () => {
  const goal = 'Keep each parcel until delivery.';
  const route = { ...ROUTE, harness: 'codex' };
  const data = (fields: string[] | null) => ({
    ...board({
      harness: 'codex',
      first_prompt: '',
      codex_held_prompt_fields: fields,
      codex_hold_version: fields === null ? null : 'same',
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
          route,
          found: {
            goal,
            receipt: 'signed-result',
            hold_version: 'same',
            cites: [{ fact_id: 'witness', at: 110, ordinal: 2, quotes: [goal] }],
            found_at: 120,
          },
        }),
      '/api/annotate': () => stored(1),
    },
  });
  await page.settle();
  const find = async () => {
    const button = control('goal-find');
    if (!button) throw new Error('Missing Find goal control');
    await act(async () => fireEvent.click(button));
    await page.settle();
  };
  await find();
  expect(goalBox().value).toBe(goal);
  await page.poll(data(null));
  expect(goalBox().value).toBe('');
  await page.poll(data([]));
  expect(goalBox().value).toBe('');
  expect(document.querySelector('[data-next-goal-detected]')).toBeNull();
  expect(page.allPosts().filter(({ path }) => path === '/api/annotate')).toEqual([]);
  await find();
  expect(goalBox().value).toBe(goal);
});

it.each(['untouched', 'edited', 'replaced'])(
  'recovers from a stale Find receipt when the Find result is %s',
  async (change) => {
    const goal = 'Keep each parcel until delivery.';
    const route = { ...ROUTE, harness: 'codex' };
    let finds = 0;
    let saves = 0;
    const page = mountIntent({
      hash: '#n=session:alpha%2Fapp:codex:s1',
      data: {
        ...board({
          harness: 'codex',
          first_prompt: '',
          codex_held_prompt_fields: [],
          codex_hold_version: 'same',
        }),
        reading: POLICY,
        reading_routes: { codex: route },
      },
      routes: {
        '/api/goal/find': () =>
          json({
            ok: true,
            produced: true,
            route,
            found: {
              goal,
              receipt: ++finds === 1 ? 'previous-process' : 'current-process',
              hold_version: 'same',
              cites: [{ fact_id: 'witness', at: 110, ordinal: 2, quotes: [goal] }],
              found_at: 120,
            },
          }),
        '/api/annotate': () => (++saves === 1 ? 'hold' : stored(1)),
      },
    });
    await page.settle();
    const press = async (name: string) => {
      const button = control(name);
      if (!button) throw new Error(`Missing ${name} control`);
      await act(async () => {
        fireEvent.click(button);
      });
      await page.settle();
    };

    await press('goal-find');
    expect(document.querySelector('[data-next-goal-detected]')).not.toBeNull();
    await press('held-save');
    const box = lineBoxes()[0];
    if (!box) throw new Error('Missing draft line');
    fireEvent.input(box, { target: { value: 'Keep my in-flight checklist edit' } });
    if (change === 'edited') {
      fireEvent.input(goalBox(), { target: { value: 'Keep each parcel until signed for.' } });
    } else if (change === 'replaced') {
      fireEvent.input(goalBox(), { target: { value: '' } });
      await press('goal-find');
      expect(document.querySelector('[data-next-goal-detected]')).not.toBeNull();
    }
    await page.release(
      '/api/annotate',
      json({
        ok: true,
        persisted: false,
        outcome: 'refused',
        reason: { code: 'stale_found_goal' },
      }),
    );
    await page.settle();
    expect(
      screen.getByText('That Find result expired before it could be saved.', { selector: 'small' }),
    ).toBeVisible();
    expect(lineBoxes()[0]?.value).toBe('Keep my in-flight checklist edit');
    if (change === 'replaced') {
      expect(document.querySelector('[data-next-goal-detected]')).not.toBeNull();
      expect(goalBox().value).toBe(goal);
    } else {
      expect(document.querySelector('[data-next-goal-detected]')).toBeNull();
      expect(control('goal-find')).toBeTruthy();
    }
    if (change === 'edited') {
      expect(goalBox().value).toBe('Keep each parcel until signed for.');
    } else {
      if (change === 'untouched') await press('goal-find');
      expect(document.querySelector('[data-next-goal-detected]')).not.toBeNull();
      await press('held-save');
      expect(
        page
          .allPosts()
          .filter(({ path }) => path === '/api/annotate')
          .at(-1)?.body,
      ).toMatchObject({ goal, found_goal: { receipt: 'current-process' } });
    }
  },
);
