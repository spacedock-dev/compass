import { act, fireEvent, screen, within } from '@testing-library/react';
import { expect } from 'storybook/test';
import { it } from 'vitest';
import { linearPlan, planBoard } from '../../test/plan-fixtures';
import { arcadeBoard, arcadePlan } from '../../test/workmap-fixtures';
import { mountShell } from '../shell/testing';
import { FALLBACK_POLL_MS } from '../transport/live';

it.each([
  ['done', 'blocked'],
  ['blocked', 'done'],
] as const)(
  'shows the reader one unmeasured item when its rows say %s then %s',
  async (first, second) => {
    const [goal] = arcadePlan.goals;
    const [item] = arcadePlan.lanes;
    if (!goal || !item) throw new Error('Expected an arcade goal and item.');
    const plan = {
      ...arcadePlan,
      goals: [{ ...goal, lanes: [item.id], steps: [] }],
      lanes: [
        { ...item, state: first },
        { ...item, state: second },
      ],
    };
    const page = mountShell({
      hash: '#n=plan',
      data: arcadeBoard,
      getResponses: { '/api/plan': plan },
    });
    await page.settle();
    const all = within(screen.getByRole('region', { name: 'All work' }));
    expect(
      all.getByRole('img', {
        name: 'All work: Item progress is not measured, 1 not measured',
      }),
    ).toBeVisible();
    const card = within(screen.getByRole('article', { name: goal.title }));
    fireEvent.click(card.getByRole('button', { name: /Arcade foundation/, expanded: false }));
    const row = within(card.getByRole('listitem'));
    expect(row.getByText('Not measured')).toBeVisible();
    expect(row.queryByText('Done')).toBeNull();
    expect(row.queryByText('Blocked')).toBeNull();
  },
);

it('keeps the goal, step, filters, Find and view through a refresh and a visit to a session', async () => {
  const getResponses: Record<string, unknown> = { '/api/plan': arcadePlan };
  const page = mountShell({ hash: '#n=plan', data: arcadeBoard, getResponses });
  await page.settle();

  const goal = () => within(screen.getByRole('article', { name: 'Arcade foundation' }));
  fireEvent.click(goal().getByRole('button', { name: /Arcade foundation/, expanded: false }));
  fireEvent.click(goal().getByRole('button', { name: /App shell/ }));
  fireEvent.click(screen.getByRole('button', { name: /^In progress/ }));
  fireEvent.click(screen.getByRole('button', { name: 'Has a session' }));
  fireEvent.change(screen.getByRole('searchbox', { name: 'Find' }), { target: { value: '#7' } });

  getResponses['/api/plan'] = {
    ...arcadePlan,
    lanes: arcadePlan.lanes.map((item) =>
      item.id === 'arcade:7' ? { ...item, title: 'Finish the shared game frame' } : item,
    ),
  };
  await act(async () => page.clock.advance(FALLBACK_POLL_MS));

  function expectChoices() {
    expect(goal().getByText('Finish the shared game frame', { exact: true })).toBeVisible();
    expect(goal().getByRole('button', { name: /App shell/, pressed: true })).toBeVisible();
    expect(screen.getByRole('button', { name: /^In progress/, pressed: true })).toBeVisible();
    expect(screen.getByRole('button', { name: 'Has a session', pressed: true })).toBeVisible();
    expect(screen.getByRole('searchbox', { name: 'Find' })).toHaveValue('#7');
    expect(screen.getByRole('button', { name: 'By goal', pressed: true })).toBeVisible();
  }
  expectChoices();
  fireEvent.click(
    goal().getByRole('link', { name: 'Open session Build the shared game frame, Working' }),
  );
  await page.settle();
  expect(screen.queryByRole('heading', { name: 'Work map' })).toBeNull();
  const back = within(screen.getByRole('navigation', { name: 'Primary' })).getByRole('link', {
    name: 'Work map',
  });
  fireEvent.click(back);
  await page.settle();
  expectChoices();
  fireEvent.click(screen.getByRole('button', { name: 'Clear' }));
  expect(goal().queryByRole('region', { name: 'Step 1 · Project scaffold' })).toBeNull();
  expect(goal().getByRole('region', { name: 'Step 2 · App shell' })).toBeVisible();
});

it.each(['removed', 'reordered'])(
  'keeps the second same-ID goal open with its chosen step when its sibling is %s',
  async (change) => {
    const [first] = arcadePlan.goals;
    if (!first) throw new Error('Expected the arcade foundation fixture.');
    const east = { ...first, title: 'East dome' };
    const west = { ...first, title: 'West dome' };
    const getResponses: Record<string, unknown> = {
      '/api/plan': { ...arcadePlan, goals: [east, west] },
    };
    const page = mountShell({ hash: '#n=plan', data: arcadeBoard, getResponses });
    await page.settle();
    const eastCard = () => within(screen.getByRole('article', { name: 'East dome' }));
    fireEvent.click(eastCard().getByRole('button', { name: /East dome/, expanded: true }));
    const goal = () => within(screen.getByRole('article', { name: 'West dome' }));
    const chart = 'Open session Build the shared game frame, Working';
    fireEvent.click(goal().getByRole('button', { name: /West dome/, expanded: false }));
    fireEvent.click(goal().getByRole('button', { name: /App shell/ }));
    getResponses['/api/plan'] = {
      ...arcadePlan,
      goals: change === 'removed' ? [west] : [west, east],
    };
    await act(async () => page.clock.advance(FALLBACK_POLL_MS));
    const verify = () => {
      expect(goal().getByRole('button', { name: /West dome/, expanded: true })).toBeVisible();
      expect(goal().getByRole('button', { name: /App shell/, pressed: true })).toBeVisible();
      expect(goal().getByRole('link', { name: chart })).toBeVisible();
      expect(goal().queryByRole('region', { name: 'Step 1 · Project scaffold' })).toBeNull();
      if (change === 'reordered')
        expect(
          eastCard().getByRole('button', { name: /East dome/, expanded: false }),
        ).toBeVisible();
    };
    verify();
    fireEvent.click(goal().getByRole('link', { name: chart }));
    await page.settle();
    expect(screen.queryByRole('heading', { name: 'Work map' })).toBeNull();
    await page.go('#n=plan');
    verify();
  },
);

it('opens the first in-progress goal when goals arrive on a refresh', async () => {
  const getResponses: Record<string, unknown> = {
    '/api/plan': { ...arcadePlan, goals: [], lanes: [] },
  };
  const page = mountShell({ hash: '#n=plan', data: arcadeBoard, getResponses });
  await page.settle();
  expect(screen.queryByRole('article')).toBeNull();
  const [item] = arcadePlan.lanes;
  const [first] = arcadePlan.goals;
  if (!item || !first) throw new Error('Expected an arcade goal and item.');
  const drawing = { ...item, state: 'running', title: 'Draw the sketch' };
  const drawingGoal = { ...first, lanes: [drawing.id], steps: [] };
  getResponses['/api/plan'] = { ...arcadePlan, goals: [drawingGoal], lanes: [drawing] };
  await act(async () => page.clock.advance(FALLBACK_POLL_MS));
  const goal = within(screen.getByRole('article', { name: drawingGoal.title }));
  expect(goal.getByRole('button', { name: /Arcade foundation/, expanded: true })).toBeVisible();
  expect(goal.getByText('Draw the sketch')).toBeVisible();
});

it.each([
  ['Due', '2026-12-08', 'goal'],
  ['Target', '2026-11-06', 'goal'],
  ['Completed', '2026-11-05T16:00:00Z', 'item'],
  ['Updated', '2026-11-05T12:00:00Z', 'item'],
  ['Changed', '2026-11-24', 'tracker'],
  ['Proposed, not merged', null, 'goal'],
] as const)('shows %s with timestamp %s on the %s row', async (label, at, where) => {
  const [goal] = arcadePlan.goals;
  const [item] = arcadePlan.lanes;
  if (!goal || !item) throw new Error('Expected an arcade goal and item.');
  const date = at === null ? null : { label, at };
  const plan = {
    ...arcadePlan,
    goals: [
      {
        ...goal,
        lanes: [item.id],
        steps: [],
        date: where === 'goal' ? date : null,
        proposal: at === null ? label : null,
      },
    ],
    lanes: [{ ...item, state: 'running', additionalDates: where === 'item' && date ? [date] : [] }],
    tracker:
      where === 'tracker'
        ? [{ title: 'Paint the sign', group: 'done', source: 'Plan files', date }]
        : [],
    sources:
      where === 'tracker'
        ? [
            {
              kind: 'tracker',
              label: 'Plan files',
              state: 'ok',
              reason: null,
              position: null,
              fileLabel: null,
            },
          ]
        : [],
  };
  const page = mountShell({
    hash: '#n=plan',
    data: arcadeBoard,
    getResponses: { '/api/plan': plan },
  });
  await page.settle();
  const card = within(screen.getByRole('article', { name: goal.title }));
  const row =
    where === 'tracker'
      ? within(screen.getByRole('region', { name: 'Tracker' }))
      : where === 'item'
        ? within(card.getByRole('listitem'))
        : card;
  const value = row.getByText(new RegExp(`^${label}`));
  expect(value).toBeVisible();
  if (at) expect(value).toHaveAttribute('datetime', at);
});

it('keeps the reader’s panel and returns focus to the session link after a visit', async () => {
  const getResponses: Record<string, unknown> = { '/api/plan': arcadePlan };
  const page = mountShell({ hash: '#n=plan', data: arcadeBoard, getResponses });
  await page.settle();
  const frame = 'Build the shared game frame';
  fireEvent.click(screen.getByRole('button', { name: 'By status' }));
  fireEvent.click(screen.getByRole('button', { name: `Details for ${frame}` }));
  const close = within(screen.getByRole('complementary', { name: frame })).getByRole('button', {
    name: 'Close details',
  });
  close.focus();
  const title = 'Finish the shared game frame';
  getResponses['/api/plan'] = {
    ...arcadePlan,
    lanes: arcadePlan.lanes.map((item) => (item.id === 'arcade:7' ? { ...item, title } : item)),
  };
  await act(async () => page.clock.advance(FALLBACK_POLL_MS));
  const panel = () => within(screen.getByRole('complementary', { name: title }));
  const session = () => panel().getByRole('link', { name: `Open session ${frame}, Working` });
  expect(panel().getByRole('heading', { name: title })).toBeVisible();
  expect(close).toHaveFocus();
  fireEvent.click(session());
  await page.settle();
  expect(screen.getByRole('heading', { level: 1, name: frame })).toBeVisible();
  fireEvent.keyDown(window, { key: 'Escape' });
  await page.settle();
  expect(session()).toHaveFocus();
  const nav = within(screen.getByRole('navigation', { name: 'Primary' }));
  fireEvent.click(nav.getByRole('link', { name: 'Settings' }));
  await page.settle();
  fireEvent.click(nav.getByRole('link', { name: 'Work map' }));
  await page.settle();
  expect(panel().getByRole('heading', { name: title })).toHaveFocus();
  expect(screen.getByRole('button', { name: 'By status', pressed: true })).toBeVisible();
  fireEvent.keyDown(session(), { key: 'Escape' });
  expect(screen.queryByRole('complementary')).toBeNull();
  expect(screen.getByRole('button', { name: `Details for ${title}` })).toHaveFocus();

  fireEvent.click(screen.getByRole('button', { name: `Details for ${title}` }));
  expect(panel().getByRole('heading', { name: title })).toBeVisible();
  page.unmount();
  const reloaded = mountShell({ hash: '#n=plan', data: arcadeBoard, getResponses });
  await reloaded.settle();
  expect(screen.getByRole('heading', { name: 'Work map' })).toBeVisible();
  expect(screen.queryByRole('complementary')).toBeNull();
});

it('tells the reader when the open item leaves the Work map', async () => {
  const getResponses: Record<string, unknown> = { '/api/plan': arcadePlan };
  const page = mountShell({ hash: '#n=plan', data: arcadeBoard, getResponses });
  await page.settle();
  fireEvent.click(screen.getByRole('button', { name: 'By status' }));
  fireEvent.click(screen.getByRole('button', { name: 'Details for Build the shared game frame' }));
  getResponses['/api/plan'] = { ...arcadePlan, goals: arcadePlan.goals.slice(1) };
  await act(async () => page.clock.advance(FALLBACK_POLL_MS));
  expect(screen.getByText('This item is no longer on the Work map.')).toBeVisible();
  expect(screen.queryByRole('complementary')).toBeNull();
  getResponses['/api/plan'] = arcadePlan;
  await act(async () => page.clock.advance(FALLBACK_POLL_MS));
  expect(
    screen.getByRole('button', { name: 'Details for Build the shared game frame' }),
  ).toBeVisible();
  expect(screen.queryByRole('complementary')).toBeNull();
});

it('focuses the current item again when the reader opens it from a second goal', async () => {
  const page = mountShell({
    hash: '#n=plan',
    data: planBoard,
    getResponses: { '/api/plan': linearPlan },
  });
  await page.settle();
  const title = 'Map the old apple trees';
  const opener = (goal: string) => {
    const card = within(screen.getByRole('article', { name: goal }));
    const closed = card.queryByRole('button', { expanded: false });
    if (closed) fireEvent.click(closed);
    return card.getByRole('button', { name: `Details for ${title}` });
  };
  const first = opener('Survey the orchard');
  const second = opener('Finish the north plot');
  fireEvent.click(first);
  const heading = within(screen.getByRole('complementary', { name: title })).getByRole('heading', {
    name: title,
  });
  expect(heading).toHaveFocus();
  second.focus();
  fireEvent.click(second);
  expect(
    within(screen.getByRole('complementary', { name: title })).getByText('Finish the north plot'),
  ).toBeVisible();
  expect(heading).toHaveFocus();
  second.focus();
  fireEvent.click(second);
  expect(heading).toHaveFocus();
  fireEvent.keyDown(heading, { key: 'Escape' });
  expect(second).toHaveFocus();
});

it.each(['already handled', 'composing'])(
  'keeps the panel when the reader uses Escape and it is %s',
  async (kind) => {
    const page = mountShell({
      hash: '#n=plan',
      data: arcadeBoard,
      getResponses: { '/api/plan': arcadePlan },
    });
    await page.settle();
    fireEvent.click(screen.getByRole('button', { name: 'By status' }));
    const title = 'Build the shared game frame';
    const opener = screen.getByRole('button', { name: `Details for ${title}` });
    fireEvent.click(opener);
    const heading = within(screen.getByRole('complementary', { name: title })).getByRole(
      'heading',
      { name: title },
    );
    const handled = new KeyboardEvent('keydown', {
      key: 'Escape',
      bubbles: true,
      cancelable: true,
      isComposing: kind === 'composing',
    });
    if (kind === 'already handled') handled.preventDefault();
    const target = kind === 'composing' ? screen.getByRole('searchbox', { name: 'Find' }) : heading;
    fireEvent(target, handled);
    expect(heading).toBeVisible();
    fireEvent.keyDown(heading, { key: 'Escape' });
    expect(screen.queryByRole('complementary')).toBeNull();
    expect(opener).toHaveFocus();
  },
);
