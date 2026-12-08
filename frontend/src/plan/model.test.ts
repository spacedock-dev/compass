import { expect, it } from 'vitest';
import { contractPlan } from '../../test/workmap-fixtures';
import type { ReadyPlan } from '../api/plan';
import { itemSessionAbsence, sessionMatchesIncomplete, tally } from '../workmap/model';
import { planModel } from './model';

const goal: ReadyPlan['goals'][number] = {
  id: 'chart',
  title: 'Orbit chart',
  lanes: ['chart'],
  steps: [],
  doneWhen: null,
  date: null,
  proposal: null,
};
const item: ReadyPlan['lanes'][number] = {
  id: 'chart',
  title: 'Label the chart',
  doneWhen: null,
  state: 'running',
  date: null,
  sessions: [],
};

function itemsFrom(...lanes: ReadyPlan['lanes']) {
  return planModel({ ...contractPlan, goals: [goal], lanes }, null).goals.flatMap(
    (goal) => goal.items,
  );
}

it.each([
  ['an empty session list', []],
  ['no session list', null],
] as const)(
  'tells the reader the session check is incomplete for %s with no reason',
  (_description, sessions) => {
    const [open] = itemsFrom({ ...item, sessions });
    if (!open) throw new Error('Expected an open item.');
    expect(itemSessionAbsence(open)).toBe('Sessions not checked yet');
    expect(itemSessionAbsence(open, 'details')).toBe('Sessions not checked yet');
    expect(sessionMatchesIncomplete(open)).toBe(true);
  },
);

it.each(['done', 'dropped'] as const)(
  'shows the reader the session note for an unchecked %s item only in its details',
  (state) => {
    const finished = [
      ...itemsFrom({ ...item, state }),
      ...itemsFrom({ ...item, state, sessions: null }),
      ...itemsFrom({ ...item, state, sessionsReason: 'not-checked' }),
    ];
    expect(finished.map((item) => itemSessionAbsence(item))).toEqual([null, null, null]);
    expect(finished.map((item) => itemSessionAbsence(item, 'details'))).toEqual([
      'Sessions not checked yet',
      'Sessions not checked yet',
      'Sessions not checked yet',
    ]);
  },
);

it.each([
  ['done then blocked', ['done', 'blocked']],
  ['blocked then done', ['blocked', 'done']],
  ['done then blocked then done', ['done', 'blocked', 'done']],
] as const)(
  'tells the reader progress is not measured for conflicting states %s',
  (_description, states) => {
    expect(tally(itemsFrom(...states.map((state) => ({ ...item, state })))).label).toBe(
      'Item progress is not measured, 1 not measured',
    );
  },
);

it('counts one done item for the reader when duplicate rows agree', () => {
  const done = { ...item, state: 'done' } as const;
  expect(tally(itemsFrom(done, done)).label).toBe('1 of 1 done');
});
