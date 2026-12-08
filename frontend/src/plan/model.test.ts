import { expect, it } from 'vitest';
import { contractPlan } from '../../test/workmap-fixtures';
import type { ReadyPlan } from '../api/plan';
import { itemSessionAbsence, tally } from '../workmap/model';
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

it.each(['running', 'done', 'dropped'] as const)(
  'tells the reader sessions are not checked for an empty list with no reason on a %s item',
  (state) => {
    expect(itemsFrom({ ...item, state }).map((item) => itemSessionAbsence(item))).toEqual([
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
