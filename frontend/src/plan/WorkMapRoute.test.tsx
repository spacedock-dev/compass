import { act, fireEvent, screen, within } from '@testing-library/react';
import { expect } from 'storybook/test';
import { it } from 'vitest';
import { arcadeBoard, arcadePlan } from '../../test/workmap-fixtures';
import { mountShell } from '../shell/testing';
import { FALLBACK_POLL_MS } from '../transport/live';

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
    name: 'Plan',
  });
  fireEvent.click(back);
  await page.settle();
  expectChoices();
  fireEvent.click(screen.getByRole('button', { name: 'Clear' }));
  expect(goal().queryByRole('region', { name: 'Step 1 · Project scaffold' })).toBeNull();
  expect(goal().getByRole('region', { name: 'Step 2 · App shell' })).toBeVisible();
});
