import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { DriftScenario, type GoalCheckScenario, type Scenario } from '../../stories/drift.scenario';
import { goalCheckState } from '../../stories/goalCheck.scenario';
import { parseGoalCheck, situationOf } from './goalCheck';

beforeEach(() => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  Object.defineProperty(Element.prototype, 'scrollIntoView', {
    value: vi.fn(),
    configurable: true,
  });
});

const script = (
  over: Record<string, unknown> = {},
  answer?: GoalCheckScenario['answer'],
): GoalCheckScenario => ({
  state: goalCheckState(over),
  posts: [],
  ...(answer ? { answer } : {}),
});
const card = () => screen.findByRole('region', { name: 'Goal check' });
const open = async (goalCheck: GoalCheckScenario, scenario: Scenario = {}) => {
  const board: { refresh?: () => Promise<void> } = {};
  render(<DriftScenario scenario={{ ...scenario, goalCheck, board }} />);
  return { region: within(await card()), refresh: () => act(async () => board.refresh?.()) };
};
const checked = (element: HTMLElement) => element.getAttribute('aria-checked');
const press = async (element: HTMLElement) => {
  await act(async () => {
    fireEvent.click(element);
  });
};

describe('what the card asks the board for', () => {
  it('approves the words on screen, and no others, when it is turned on', async () => {
    const check = script({ on: false });
    const { region } = await open(check);
    await press(region.getByRole('switch', { name: 'Goal check' }));
    expect(check.posts).toEqual([{ harness: 'claude', sid: 's1', on: true, words: 'digest-1' }]);
  });

  it('never approves changed words by a change of setting', async () => {
    const check = script({ words_changed: true, setting: 'finish' });
    const { region } = await open(check);
    await press(region.getByRole('radio', { name: /Keep checking/ }));
    expect(check.posts).toEqual([]);
    expect(checked(region.getByRole('radio', { name: /Keep checking/ }))).toBe('true');
    await press(region.getByRole('button', { name: 'Approve these words' }));
    expect(check.posts).toEqual([
      { harness: 'claude', sid: 's1', on: true, setting: 'keep', words: 'digest-1' },
    ]);
  });

  it('turns down at once, without approving anything', async () => {
    const check = script({ words_changed: true });
    const { region } = await open(check);
    await press(region.getByRole('radio', { name: /Only when I ask/ }));
    expect(check.posts).toEqual([{ harness: 'claude', sid: 's1', on: true, setting: 'ask' }]);
  });

  it('asks, waits and cancels, and keeps focus on the action', async () => {
    const at = Date.now() / 1000;
    const check = script({}, (asked) => ({
      state: { press: asked['check'] ? { at, until: at + 1, expired: false } : null },
    }));
    const { region } = await open(check);
    const now = region.getByRole('button', { name: 'Check the goal now' });
    now.focus();
    await press(now);
    const cancel = await region.findByRole('button', { name: 'Cancel' });
    expect(region.getByText(/^Waiting since/)).toBeVisible();
    await waitFor(() => expect(document.activeElement).toBe(cancel));
    await press(cancel);
    await region.findByRole('button', { name: 'Check the goal now' });
    expect(check.posts.map((post) => post['check'])).toEqual([true, false]);
  });

  it('marks the one check it names', async () => {
    const check = script();
    const { region } = await open(check);
    await press(region.getByRole('button', { name: 'Not useful: check 482913' }));
    expect(check.posts).toEqual([
      { harness: 'claude', sid: 's1', note: '482913', not_useful: true },
    ]);
  });
});

describe('what a board refresh does to it', () => {
  it('reads again, and leaves an open check open', async () => {
    const check = script();
    const { region, refresh } = await open(check);
    await press(region.getByRole('button', { name: /Check 482913/ }));
    expect(region.getByText('The words Compass sent')).toBeVisible();
    const reads = check.gets ?? 0;
    check.state = goalCheckState({ on: false });
    await refresh();
    await waitFor(() => expect(checked(region.getByRole('switch'))).toBe('false'));
    expect(check.gets).toBeGreaterThan(reads);
    expect(region.getByText('The words Compass sent')).toBeVisible();
  });
});

describe('a read that began before a press', () => {
  it('never draws over the answer to the press', async () => {
    const check = script({ on: false }, (asked) => ({ state: { on: asked['on'] === true } }));
    const { region, refresh } = await open(check);
    let release: () => void = () => undefined;
    const slow = new Promise<void>((resolve) => {
      release = resolve;
    });
    check.slowRead = slow;
    await refresh();
    delete check.slowRead;
    await press(region.getByRole('switch'));
    expect(checked(region.getByRole('switch'))).toBe('true');
    await act(async () => {
      release();
      await slow;
    });
    await act(async () => new Promise((resolve) => setTimeout(resolve, 20)));
    expect(checked(region.getByRole('switch'))).toBe('true');
  });
});

describe('where the card is drawn', () => {
  it.each<[string, Scenario]>([
    ['another agent', { harness: 'codex' }],
    ['a session that has ended', { session: { ended_at: 900 } }],
    ['a board that saves no goals', { payload: { annotate: false } }],
  ])('is not drawn for %s, and nothing is asked', async (_, scenario) => {
    const check = script();
    render(<DriftScenario scenario={{ ...scenario, goalCheck: check }} />);
    await screen.findByRole('heading', { level: 1 });
    expect(screen.queryByRole('region', { name: 'Goal check' })).toBeNull();
    expect(check.gets ?? 0).toBe(0);
  });

  it('is not drawn from a state it cannot read', () => {
    expect(parseGoalCheck(undefined)).toBeNull();
    expect(parseGoalCheck(goalCheckState({ setting: 'always' }))).toBeNull();
  });
});

describe('which one thing it is waiting on', () => {
  const at = 1000;
  const kind = (over: Record<string, unknown>) => {
    const state = parseGoalCheck(goalCheckState(over));
    return state && situationOf(state)?.kind;
  };
  const everything = {
    paused: true,
    words_changed: true,
    press: { at, until: at, expired: false },
    stopped: true,
    machine_full_until: at,
    limit: 'session-limit',
  };
  it('names what stops the most first', () => {
    expect(kind(everything)).toBe('ai-paused');
    expect(kind({ ...everything, paused: false })).toBe('words-changed');
    const saved = { ...everything, paused: false, words_changed: false };
    expect(kind(saved)).toBe('asked');
    const lapsed = { ...saved, press: { at, until: at, expired: true } };
    expect(kind(lapsed)).toBe('stopped');
    expect(kind({ ...lapsed, stopped: false })).toBe('computer-limit');
    expect(kind({ ...lapsed, stopped: false, machine_full_until: null })).toBe('lapsed');
    expect(kind({ limit: 'session-limit' })).toBe('session-limit');
    expect(kind({ limit: 'goal-used' })).toBeUndefined();
  });

  it('never reads an unknown answer as done', () => {
    const [note] = goalCheckState()['notes'] as Record<string, unknown>[];
    const state = parseGoalCheck(
      goalCheckState({ notes: [{ ...note, agent_says: [{ text: 'a', says: 'finished' }] }] }),
    );
    expect(state?.notes[0]?.says).toEqual([{ line: 'a', says: 'unsaid' }]);
  });
});
