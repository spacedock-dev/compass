import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { DriftScenario, type GoalCheckScenario, type Scenario } from '../../stories/drift.scenario';
import { goalCheckState } from '../../stories/goalCheck.scenario';
import type { GoalCheckRequest } from '../api/types';
import { lostLine, parseGoalCheck, queued, refusalLine, savingOf, situationOf } from './goalCheck';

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

  it('asks, waits and cancels under Only when I ask, keeping focus on the action', async () => {
    const at = Date.now() / 1000;
    const check = script({ setting: 'ask' }, (asked) => ({
      state: { press: asked['check'] ? { at, until: at + 1, expired: false } : null },
    }));
    const { region } = await open(check);
    const now = region.getByRole('button', { name: 'Check the goal now' });
    now.focus();
    await press(now);
    expect(check.posts.map((post) => post['check'])).toEqual([true]);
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

describe('a check that did not go in', () => {
  const at = Date.now() / 1000 - 600;
  const missed = { at, until: at + 43_200, expired: false, passed: true };

  it('gives the message to copy in place of the press, and drops the press once copied', async () => {
    const check = script({ stopped: true, press: missed }, () => ({ state: { press: null } }));
    const { region } = await open(check, { clipboard: true });
    expect(region.getByText(/^Your check did not go in/)).toBeVisible();
    expect(region.queryByText(/^Waiting since/)).toBeNull();
    await press(region.getByRole('button', { name: 'Copy message' }));
    await waitFor(() => expect(check.posts.map((post) => post['check'])).toEqual([false]));
  });

  it('leaves everything alone when copied with no press waiting', async () => {
    const check = script({ stopped: true });
    const { region } = await open(check, { clipboard: true });
    await press(region.getByRole('button', { name: 'Copy message' }));
    await act(async () => new Promise((resolve) => setTimeout(resolve, 20)));
    expect(check.posts).toEqual([]);
  });

  it.each([
    ['no-hook', /can't receive checks yet.*up-to-date Compass plugin/],
    ['no-events', /started with --no-events/],
  ])('says why none can go in at all: %s', async (unreachable, words) => {
    const { region } = await open(script({ unreachable, press: missed }));
    expect(region.getByText(words)).toBeVisible();
    expect(region.getByRole('button', { name: 'Copy message' })).toBeVisible();
    expect(region.queryByRole('button', { name: 'Check the goal now' })).toBeNull();
  });

  it.each([
    [false, /didn't pause for 12 hours/],
    [true, /The check did not go in/],
  ])('blames the 12 hours on the agent only when it never paused: %s', async (passed, words) => {
    const { region } = await open(script({ press: { ...missed, expired: true, passed } }));
    expect(region.getByText(words)).toBeVisible();
    expect(region.queryAllByText(/didn't pause/)).toHaveLength(passed ? 0 : 1);
  });
});

describe('a press made while another is being saved', () => {
  type Waiting = { readonly asked: GoalCheckRequest };
  const on = (setting: 'ask' | 'finish' | 'keep'): Waiting => ({ asked: { on: true, setting } });
  const off: Waiting = { asked: { on: false } };
  const now: Waiting = { asked: { check: true } };
  const cancel: Waiting = { asked: { check: false } };
  const mark = (note: string): Waiting => ({ asked: { note, not_useful: true } });
  const saving = { on: true, setting: 'keep' } as const;

  it('keeps the newest choice, every mark, and nothing past an off', () => {
    expect(queued([on('ask')], on('finish'), saving)).toEqual([on('finish')]);
    expect(queued([on('ask')], now, saving)).toEqual([on('ask'), now]);
    expect(queued([now], cancel, saving)).toEqual([cancel]);
    expect(queued([mark('a')], mark('b'), saving)).toEqual([mark('a'), mark('b')]);
    expect(queued([mark('a')], mark('a'), saving)).toEqual([mark('a')]);
    expect(queued([on('ask'), now, mark('a')], off, saving)).toEqual([mark('a'), off]);
    expect(queued([off], on('keep'), saving)).toEqual([off]);
    expect(queued([], now, off.asked)).toEqual([]);
    expect(queued([off], mark('a'), saving)).toEqual([off, mark('a')]);
  });

  it('goes in once the first is answered, and off always does', async () => {
    const check = script({}, (asked) => ({ state: { on: asked['on'] !== false } }));
    const { region } = await open(check);
    await act(async () => {
      fireEvent.click(region.getByRole('radio', { name: /Keep checking/ }));
      fireEvent.click(region.getByRole('radio', { name: /Only when I ask/ }));
      fireEvent.click(region.getByRole('switch'));
    });
    await waitFor(() => expect(checked(region.getByRole('switch'))).toBe('false'));
    expect(check.posts.map((post) => [post['on'], post['setting']])).toEqual([
      [true, 'keep'],
      [false, undefined],
    ]);
  });
});

describe('while the board has not answered yet', () => {
  /** A board that holds each answer until the test lets it go. */
  const slow = (over: Record<string, unknown>, answer: GoalCheckScenario['answer']) => {
    const check = script(over, answer);
    let release: () => void = () => undefined;
    const hold = () => {
      check.slowPost = new Promise((resolve) => {
        release = resolve;
      });
    };
    hold();
    // Whatever goes next is held as well, so each answer is let go on its own.
    const settle = () =>
      act(async () => {
        const now = release;
        hold();
        now();
        await new Promise((resolve) => setTimeout(resolve, 20));
      });
    return { check, settle };
  };
  const radio = (region: ReturnType<typeof within>, name: RegExp) =>
    region.getByRole('radio', { name });
  const busy = (element: HTMLElement) => element.getAttribute('aria-busy') === 'true';

  it('moves the switch off at once, and puts it back when that is not saved', async () => {
    const { check, settle } = slow({}, () => ({ reason: 'not-saved' }));
    const { region } = await open(check);
    const toggle = region.getByRole('switch');
    await press(toggle);
    expect([checked(toggle), busy(toggle)]).toEqual(['false', true]);
    expect(region.queryAllByRole('radio')).toEqual([]);
    await press(toggle);
    await settle();
    expect(check.posts).toHaveLength(1);
    expect([checked(toggle), busy(toggle)]).toEqual(['true', false]);
    expect(region.getAllByRole('radio')).toHaveLength(3);
    expect(region.getByRole('alert')).toBeVisible();
  });

  it('moves the switch on at once, and lets off through behind it', async () => {
    const { check, settle } = slow({ on: false }, (asked) => ({
      state: { on: asked['on'] === true },
    }));
    const { region } = await open(check);
    const toggle = region.getByRole('switch');
    await press(toggle);
    expect([checked(toggle), busy(toggle)]).toEqual(['true', true]);
    // Nothing else is offered until the words are approved.
    expect(region.queryAllByRole('radio')).toEqual([]);
    await press(toggle);
    expect(checked(toggle)).toBe('false');
    await settle();
    expect([checked(toggle), busy(toggle)]).toEqual(['false', true]);
    await settle();
    expect([checked(toggle), busy(toggle)]).toEqual(['false', false]);
    expect(check.posts.map((post) => post['on'])).toEqual([true, false]);
  });

  it('shows the newest setting throughout, and goes back to what is saved', async () => {
    const { check, settle } = slow({}, (asked) =>
      asked['setting'] === 'keep' ? { state: { setting: 'keep' } } : { reason: 'not-saved' },
    );
    const { region } = await open(check);
    await press(radio(region, /Keep checking/));
    expect(checked(radio(region, /Keep checking/))).toBe('true');
    expect(busy(region.getByRole('radiogroup'))).toBe(true);
    await press(radio(region, /Only when I ask/));
    expect(checked(radio(region, /Only when I ask/))).toBe('true');
    await settle();
    expect(checked(radio(region, /Only when I ask/))).toBe('true');
    await settle();
    expect(checked(radio(region, /Keep checking/))).toBe('true');
    expect(busy(region.getByRole('radiogroup'))).toBe(false);
    expect(region.getByRole('alert')).toBeVisible();
  });

  it('says a choice back to the setting in force was not saved beside the settings', async () => {
    const { check, settle } = slow({}, (asked) =>
      asked['setting'] === 'keep' ? { state: { setting: 'keep' } } : { reason: 'not-saved' },
    );
    const { region } = await open(check);
    await press(radio(region, /Keep checking/));
    await press(radio(region, /At the finish/));
    await settle();
    await settle();
    expect(region.getByRole('radiogroup').nextElementSibling).toBe(region.getByRole('alert'));
  });

  it('marks a queued press as saving, and sends it once', async () => {
    const { check, settle } = slow({}, (asked) =>
      'check' in asked ? { reason: 'press-too-soon' } : {},
    );
    const { region } = await open(check);
    await press(radio(region, /Keep checking/));
    const now = region.getByRole('button', { name: 'Check the goal now' });
    await press(now);
    expect([busy(now), now.getAttribute('aria-disabled')]).toEqual([true, 'true']);
    await press(now);
    await settle();
    expect(busy(now)).toBe(true);
    await settle();
    expect(busy(now)).toBe(false);
    expect(check.posts.map((post) => post['check'])).toEqual([undefined, true]);
  });

  it.each<[string, string, Record<string, unknown>]>([
    ['Approve these words', 'Saving…', { words_changed: true }],
    ['Continue', 'Saving…', { limit: 'session-limit' }],
    ['Not useful: check 482913', 'Not useful: check 482913', {}],
  ])('marks %s as saving, and leaves the setting alone', async (name, held, over) => {
    const { check, settle } = slow(over, () => ({ reason: 'not-saved' }));
    const { region } = await open(check);
    const button = region.getByRole('button', { name });
    await press(button);
    expect(region.getByRole('button', { name: held })).toBe(button);
    expect([busy(button), button.getAttribute('aria-disabled')]).toEqual([true, 'true']);
    expect(busy(region.getByRole('radiogroup'))).toBe(false);
    expect(checked(radio(region, /At the finish/))).toBe('true');
    await settle();
    expect(busy(button)).toBe(false);
    expect(region.getByRole('alert')).toBeVisible();
  });

  it('takes a lower setting for a setting, even while the words wait for approval', () => {
    const state = parseGoalCheck(goalCheckState({ words_changed: true }));
    if (!state) throw new Error('unreadable');
    expect(savingOf([{ on: true, setting: 'ask' }], state)).toEqual({ setting: 'ask', marks: [] });
  });

  it('takes the setting in force for the newest choice when another is being saved', () => {
    const state = parseGoalCheck(goalCheckState({ limit: 'session-limit' }));
    if (!state) throw new Error('unreadable');
    const choice = (setting: 'finish' | 'keep') => ({ on: true, setting, words: 'w' }) as const;
    expect(savingOf([choice('keep'), choice('finish')], state).setting).toBe('finish');
  });
});

describe('why the last pause got no check', () => {
  const QUIET = /^Not checked at the last pause/;

  it('is one line, and not said when checks come only when asked for', async () => {
    const { region } = await open(script({ quiet: 'question' }));
    expect(region.getAllByText(QUIET).map((line) => line.textContent)).toEqual([
      'Not checked at the last pause: the agent asked you something.',
    ]);
  });

  it.each([{ quiet: '' }, { quiet: 'too-soon' }, { quiet: 'running', setting: 'ask' }])(
    'says nothing for %j',
    async (over) => {
      const { region } = await open(script(over));
      expect(region.queryByText(QUIET)).toBeNull();
    },
  );
});

describe('a press that is not saved', () => {
  const NOT_SAVED = "Compass couldn't save that. Try again.";
  const said = (region: ReturnType<typeof within>) => region.queryByRole('alert')?.textContent;

  it('leaves the switch where the board has it, and clears the line on the next press', async () => {
    let down = true;
    const check = script({}, (asked) =>
      down ? { status: 503 } : { state: { on: asked['on'] === true } },
    );
    const { region } = await open(check);
    await press(region.getByRole('switch'));
    expect(await region.findByText(NOT_SAVED)).toBeVisible();
    expect(checked(region.getByRole('switch'))).toBe('true');
    down = false;
    await press(region.getByRole('switch'));
    await waitFor(() => expect(checked(region.getByRole('switch'))).toBe('false'));
    expect(said(region)).toBeUndefined();
  });

  it('shows what was saved when only the answer was lost', async () => {
    const check = script({}, () => ({ status: 503, state: { on: false } }));
    const { region } = await open(check);
    await press(region.getByRole('switch'));
    await waitFor(() => expect(checked(region.getByRole('switch'))).toBe('false'));
    expect(said(region)).toBeUndefined();
  });

  it('puts a setting back, a held one included', async () => {
    const check = script({}, () => ({ reason: 'not-saved' }));
    const { region, refresh } = await open(check);
    await press(region.getByRole('radio', { name: /Keep checking/ }));
    expect(said(region)).toBe(NOT_SAVED);
    expect(checked(region.getByRole('radio', { name: /At the finish/ }))).toBe('true');
    check.state = goalCheckState({ words_changed: true });
    await refresh();
    await region.findByRole('button', { name: 'Approve these words' });
    await press(region.getByRole('radio', { name: /Keep checking/ }));
    expect(checked(region.getByRole('radio', { name: /Keep checking/ }))).toBe('true');
    await press(region.getByRole('button', { name: 'Approve these words' }));
    expect(said(region)).toBe(NOT_SAVED);
    expect(checked(region.getByRole('radio', { name: /At the finish/ }))).toBe('true');
  });

  it('says why a second press or a late cancel did nothing', async () => {
    const at = Date.now() / 1000;
    let reason = 'press-too-soon';
    const check = script({}, () => ({ reason, state: { press: null } }));
    const { region, refresh } = await open(check);
    await press(region.getByRole('button', { name: 'Check the goal now' }));
    expect(said(region)).toBe('You asked less than a minute ago. Try again shortly.');
    reason = 'not-waiting';
    check.state = goalCheckState({ press: { at, until: at + 1, expired: false } });
    await refresh();
    await press(await region.findByRole('button', { name: 'Cancel' }));
    expect(said(region)).toBe('That check may already have gone in.');
  });

  it('drops the "less than a minute ago" line once a minute has passed', async () => {
    const { region } = await open(script({}, () => ({ reason: 'press-too-soon' })));
    vi.useFakeTimers();
    try {
      await press(region.getByRole('button', { name: 'Check the goal now' }));
      await act(async () => vi.advanceTimersByTimeAsync(59_000));
      expect(said(region)).toBe('You asked less than a minute ago. Try again shortly.');
      await act(async () => vi.advanceTimersByTimeAsync(2_000));
      expect(said(region)).toBeUndefined();
    } finally {
      vi.useRealTimers();
    }
  });

  it('still says so when checks were turned off somewhere else', async () => {
    const check = script({}, () => ({ reason: 'off', state: { on: false } }));
    const { region } = await open(check);
    await press(region.getByRole('button', { name: 'Check the goal now' }));
    expect(checked(region.getByRole('switch'))).toBe('false');
    expect(said(region)).toBe(NOT_SAVED);
  });

  it('puts the line on the check it was about', async () => {
    const check = script({}, () => ({ status: 503 }));
    const { region } = await open(check);
    await press(region.getByRole('button', { name: 'Not useful: check 482913' }));
    const line = await region.findByRole('alert');
    expect(line.closest('li')?.textContent).toContain('482913');
    expect(line.textContent).toBe(NOT_SAVED);
  });

  it('says AI use is paused only when that is why it stayed off', async () => {
    const PAUSED = 'All AI use is paused. Resume it to turn this on.';
    const check = script({ on: false, paused: true }, () => ({ reason: 'paused' }));
    const { region } = await open(check);
    await press(region.getByRole('switch'));
    expect(said(region)).toBe(PAUSED);
    expect(checked(region.getByRole('switch'))).toBe('false');
    const off = parseGoalCheck(goalCheckState({ on: false, paused: true }));
    const on = parseGoalCheck(goalCheckState({ paused: true }));
    const turnOn = { on: true, words: 'w' } as const;
    expect(refusalLine(turnOn, { ok: false, reason: 'not-saved' }, off)).toBe(NOT_SAVED);
    expect(refusalLine({ check: true }, { ok: false, reason: 'paused' }, off)).toBe(NOT_SAVED);
    expect(refusalLine(turnOn, { ok: false, reason: 'paused' }, on)).toBeNull();
  });

  it('says to start Compass again, never to resume, when it was started with AI use off', async () => {
    const RESTART =
      'Compass was started with --no-observer-model, so it sends nothing. Start Compass again without it.';
    const off = { paused: true, paused_by: 'run-disabled' };
    const check = script({ on: false, ...off }, () => ({ reason: 'run-disabled' }));
    const { region } = await open(check);
    // Before any press, in place of the invitation to turn it on.
    expect(region.getByText(RESTART)).toBeVisible();
    expect(region.queryByText(/Turning this on/)).toBeNull();
    await press(region.getByRole('switch'));
    expect(said(region)).toBe(RESTART);
    expect(region.getAllByText(RESTART)).toHaveLength(1);
    expect(checked(region.getByRole('switch'))).toBe('false');
    expect(region.queryByText(/resume|All AI use is paused/i)).toBeNull();
    const on = parseGoalCheck(goalCheckState(off));
    const refused = { ok: false, reason: 'run-disabled' };
    expect(refusalLine({ on: true, words: 'w' }, refused, on)).toBeNull();
    expect(refusalLine({ check: true }, refused, on)).toBeNull();
  });

  it('says only a restart helps on a card that is on, whoever else paused it', async () => {
    const { region } = await open(script({ paused: true, paused_by: 'run-disabled' }));
    expect(
      region.getByText(
        'Compass was started with --no-observer-model, so it sends nothing. Start Compass again without it.',
      ),
    ).toBeVisible();
    expect(region.queryByText(/All AI use is paused/)).toBeNull();
    expect(region.queryByRole('button', { name: 'Check the goal now' })).toBeNull();
  });

  it('can still be switched off when it was started with AI use off, and then says so', async () => {
    const off = { paused: true, paused_by: 'run-disabled' };
    const check = script(off, (asked) => ({ state: { ...off, on: asked['on'] === true } }));
    const { region } = await open(check);
    await press(region.getByRole('switch'));
    expect(checked(region.getByRole('switch'))).toBe('false');
    expect(region.getByText(/Start Compass again without it/)).toBeVisible();
    expect(region.queryByText(/Turning this on/)).toBeNull();
  });

  it('adds no line when the card itself now says why', async () => {
    const check = script({}, () => ({ reason: 'paused', state: { paused: true } }));
    const { region } = await open(check);
    await press(region.getByRole('button', { name: 'Check the goal now' }));
    expect(region.getByText(/All AI use is paused/)).toBeVisible();
    expect(said(region)).toBeUndefined();
  });

  it.each<[string, GoalCheckRequest, Record<string, unknown>, boolean]>([
    ['off', { on: false }, { on: true }, false],
    ['approval', { on: true, words: 'w' }, { words_changed: true }, false],
    ['Continue', { on: true, setting: 'finish', words: 'w' }, { limit: 'session-limit' }, false],
    ['a setting', { on: true, setting: 'keep', words: 'w' }, {}, false],
    ['a setting that landed', { on: true, setting: 'finish', words: 'w' }, {}, true],
    ['a press', { check: true }, {}, false],
    ['a cancel that landed', { check: false }, {}, true],
    ['a mark', { note: '482913', not_useful: true }, {}, false],
  ])('knows whether %s was saved when no answer came', (_, asked, over, saved) => {
    const state = parseGoalCheck(goalCheckState(over));
    expect(lostLine(asked, state)).toBe(saved ? null : NOT_SAVED);
    expect(lostLine(asked, null)).toBe(NOT_SAVED);
  });
});

describe('after the session has ended', () => {
  const ended: Scenario = { session: { ended_at: 900 } };

  it('keeps the goal and the checks sent, with nothing to change', async () => {
    const { region } = await open(script(), ended);
    expect(region.getByText('This session has ended.')).toBeVisible();
    expect(region.getByText('Ship the queue')).toBeVisible();
    expect(region.getByText('0 of 1 reported done')).toBeVisible();
    expect(region.queryByRole('switch')).toBeNull();
    expect(region.getAllByRole('button')).toHaveLength(1);
  });

  it('no longer says a check may still be seen', async () => {
    const [note] = goalCheckState()['notes'] as Record<string, unknown>[];
    const unseen = { notes: [{ ...note, state: 'sent', reply: null, agent_says: null }] };
    const { region } = await open(script(unseen), ended);
    expect(region.getByText(/^Sent\. Compass did not see it in the session\. Check/)).toBeVisible();
    expect(region.queryByText(/yet/)).toBeNull();
  });

  it('is gone when no check was ever sent', async () => {
    const check = script({ notes: [] });
    render(<DriftScenario scenario={{ ...ended, goalCheck: check }} />);
    await waitFor(() => expect(check.gets).toBeGreaterThan(0));
    await act(async () => new Promise((resolve) => setTimeout(resolve, 20)));
    expect(screen.queryByRole('region', { name: 'Goal check' })).toBeNull();
  });
});

describe('where the card is drawn', () => {
  it.each<[string, Scenario]>([
    ['another agent', { harness: 'codex' }],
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
    unreachable: 'no-hook',
    press: { at, until: at, expired: false, passed: false },
    stopped: true,
    machine_full_until: at,
    limit: 'session-limit',
  };
  it('names what stops the most first', () => {
    expect(kind({ ...everything, paused_by: 'run-disabled' })).toBe('run-disabled');
    expect(kind({ ...everything, paused_by: 'paused' })).toBe('ai-paused');
    expect(kind(everything)).toBe('ai-paused');
    expect(kind({ ...everything, paused: false })).toBe('words-changed');
    const approved = { ...everything, paused: false, words_changed: false };
    expect(kind(approved)).toBe('unreachable');
    const saved = { ...approved, unreachable: '' };
    expect(kind(saved)).toBe('stopped');
    expect(kind({ ...saved, stopped: false })).toBe('asked');
    const lapsed = { ...saved, press: { at, until: at, expired: true } };
    expect(kind({ ...lapsed, stopped: false })).toBe('computer-limit');
    expect(kind({ ...lapsed, stopped: false, machine_full_until: null })).toBe('lapsed');
    expect(kind({ limit: 'session-limit' })).toBe('session-limit');
    expect(kind({ limit: 'goal-used' })).toBeUndefined();
  });

  it('never says the agent answered when it said nothing', async () => {
    const [note] = goalCheckState()['notes'] as Record<string, unknown>[];
    const silent = { ...note, reply: '', agent_says: [{ text: 'a', says: 'unsaid' }] };
    const { region } = await open(script({ notes: [silent] }));
    expect(region.getByRole('button', { name: /The agent has it/ })).toBeVisible();
    expect(region.queryByText(/answered/)).toBeNull();
  });

  it('claims a check was sent only on the word of the hook that sent it', () => {
    const [note] = goalCheckState()['notes'] as Record<string, unknown>[];
    const state = (word?: string) =>
      parseGoalCheck(goalCheckState({ notes: [{ ...note, state: word }] }))?.notes[0]?.state;
    expect([state('sent'), state('unsure'), state('new'), state()]).toEqual([
      'sent',
      'unsure',
      'unsure',
      'unsure',
    ]);
  });

  it('drops a reason it has no words for', () => {
    const state = parseGoalCheck(goalCheckState({ quiet: 'too-soon', unreachable: 'asleep' }));
    expect([state?.quiet, state?.unreachable]).toEqual([null, null]);
  });

  it('never reads an unknown answer as done', () => {
    const [note] = goalCheckState()['notes'] as Record<string, unknown>[];
    const state = parseGoalCheck(
      goalCheckState({ notes: [{ ...note, agent_says: [{ text: 'a', says: 'finished' }] }] }),
    );
    expect(state?.notes[0]?.says).toEqual([{ line: 'a', says: 'unsaid' }]);
  });
});
