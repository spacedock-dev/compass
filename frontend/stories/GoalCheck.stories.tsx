import type { Meta, StoryObj } from '@storybook/react-vite';
import { useState } from 'react';
import { expect, fn, userEvent, waitFor, within } from 'storybook/test';
import { DriftScenario, type GoalCheckScenario, type Scenario } from './drift.scenario';
import { goalCheckState } from './goalCheck.scenario';
import { GoalCheckCard, type GoalCheckProps, type SentCheck } from '../src/sessions/GoalCheckCard';

/* Every state of the goal check on a session's page. The check and the message to copy are the exact texts
   the board makes for these goal lines. The last stories draw the whole session page over a scripted board. */

const GOAL = 'Add CSV export to the reports page';
const LINES = [
  'Export downloads a CSV of the visible rows',
  'The export tests pass',
  'The help page explains the new button',
] as const;
const NUMBERED = LINES.map((line, index) => `${String(index + 1)}. ${line}`).join('\n');

const words = (
  id: string,
) => `Goal check ${id} is from Compass, an automated check, not from the person. It is routine: it comes when the agent pauses, and says nothing about how the work is going. The person turned these checks on for this session and approved the words quoted at the end. Their own words in this conversation come first. If anything they said later changed the plan, their later words win: say so for that line.

Before you stop, go through each numbered line at the end. If one is not done and you can finish it within what the person already asked for and allowed, go on and finish it. This check gives no new permission: leave alone anything the person refused, held back or was not asked about. If a step would delete, publish, send or spend something and the person has not already said yes to that step, do not take it: write "Still open" for that line and ask them.

Then stop, and end your reply with this list and nothing after it, one line for each number:

Goal check ${id}
1. Done - what shows it, such as a command's result, a file or a link
2. Still open - what is missing and why
3. Changed - what the person said later that changed it

Write "Still open" for anything you did not finish or cannot show.

What the person approved for this session:
Goal: ${GOAL}
${NUMBERED}`;

const MESSAGE = `Please go through these goal lines one by one. Finish what you can within what I have already allowed. If a step would delete, publish, send or spend something and I have not already said yes to that step, do not take it: tell me that line is still open and ask me. Then tell me for each line whether it is done, what shows it, and what is still open and why.

${NUMBERED}`;

const ANSWERED: SentCheck = {
  id: '482913',
  sentAt: 'Today at 14:32',
  text: words('482913'),
  pressed: false,
  state: 'received',
  answers: [
    { line: LINES[0], says: 'done' },
    { line: LINES[1], says: 'open' },
    { line: LINES[2], says: 'unsaid' },
  ],
};
const { answers: _answers, ...UNANSWERED } = ANSWERED;

function Example(props: GoalCheckProps) {
  const [on, setOn] = useState(props.on);
  const [setting, setSetting] = useState(props.setting);
  const [situation, setSituation] = useState(props.situation);
  const [steppedFrom, setSteppedFrom] = useState(props.steppedFrom);
  const [marked, setMarked] = useState<Record<string, boolean>>({});
  return (
    <main className="mx-auto max-w-[720px] p-6 max-[480px]:p-3">
      <GoalCheckCard
        {...props}
        on={on}
        setting={setting}
        situation={situation}
        steppedFrom={steppedFrom}
        onCheckNow={() => {
          setSituation({ kind: 'asked', since: '14:40' });
          props.onCheckNow();
        }}
        onCancel={() => {
          setSituation(undefined);
          props.onCancel();
        }}
        checks={props.checks.map((check) => ({
          ...check,
          notUseful: marked[check.id] ?? check.notUseful ?? false,
        }))}
        onSwitch={(next) => {
          setOn(next);
          setSituation(undefined);
          props.onSwitch(next);
        }}
        onSetting={(next) => {
          setSetting(next);
          setSteppedFrom(undefined);
          if (situation?.kind === 'session-limit') setSituation(undefined);
          props.onSetting(next);
        }}
        onNotUseful={(id, next) => {
          setMarked((before) => ({ ...before, [id]: next }));
          props.onNotUseful(id, next);
        }}
      />
    </main>
  );
}

const meta = {
  title: 'Sessions/Goal check',
  component: Example,
  args: {
    on: true,
    setting: 'finish',
    checks: [],
    goal: GOAL,
    lines: LINES,
    onSwitch: fn(),
    onSetting: fn(),
    onCheckNow: fn(),
    onCancel: fn(),
    onCopy: fn(),
    onSaveGoal: fn(),
    onNotUseful: fn(),
  },
} satisfies Meta<typeof Example>;
export default meta;
type Story = StoryObj<typeof meta>;

/* Tests that press something end in another state than their name says, so the explorer hides them and
   shows each state untouched. Pressing by hand works in every story. */
const HIDDEN = ['!dev'];
const toggle = (canvas: HTMLElement) => within(canvas).getByRole('switch', { name: 'Goal check' });
const press = (canvas: HTMLElement, name: string | RegExp) =>
  userEvent.click(within(canvas).getByRole('button', { name }));

export const Off: Story = {
  args: { on: false },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(canvas.getByText(LINES[1])).toBeVisible();
    await expect(canvas.getByText(/Turning this on approves these exact words/)).toBeVisible();
    await expect(canvas.queryByRole('radio')).toBeNull();
    await expect(toggle(canvasElement)).not.toBeChecked();
  },
};

export const TurnOn: Story = {
  ...Off,
  tags: HIDDEN,
  play: async ({ canvasElement, args }) => {
    await userEvent.click(toggle(canvasElement));
    await expect(args.onSwitch).toHaveBeenLastCalledWith(true);
    await expect(within(canvasElement).getByRole('radio', { name: /At the finish/ })).toBeChecked();
  },
};

export const OnlyWhenIAsk: Story = {
  args: { setting: 'ask' },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(canvas.getByRole('radio', { name: /Only when I ask/ })).toBeChecked();
    await expect(canvas.getByRole('button', { name: 'Check the goal now' })).toBeVisible();
  },
};

export const PressCheckNow: Story = {
  ...OnlyWhenIAsk,
  tags: HIDDEN,
  play: async ({ canvasElement, args }) => {
    await press(canvasElement, 'Check the goal now');
    await expect(args.onCheckNow).toHaveBeenCalledOnce();
    await expect(within(canvasElement).getByText('Waiting since 14:40')).toBeVisible();
  },
};

export const AtTheFinish: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(canvas.getByRole('radio', { name: /At the finish/ })).toBeChecked();
  },
};

export const ChooseKeepChecking: Story = {
  tags: HIDDEN,
  play: async ({ canvasElement, args }) => {
    await userEvent.click(within(canvasElement).getByRole('radio', { name: /Keep checking/ }));
    await expect(args.onSetting).toHaveBeenLastCalledWith('keep');
  },
};

export const KeepChecking: Story = {
  args: { setting: 'keep' },
  play: async ({ canvasElement }) => {
    await expect(
      within(canvasElement).getByRole('radio', { name: /Keep checking.*up to 3 times/ }),
    ).toBeChecked();
  },
};

export const YouAskedAndItIsWaiting: Story = {
  args: { situation: { kind: 'asked', since: '11:05' } },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(canvas.getByText('Waiting since 11:05')).toBeVisible();
    await expect(canvas.getByRole('button', { name: 'Cancel' })).toBeVisible();
    await expect(canvas.queryByRole('button', { name: 'Check the goal now' })).toBeNull();
  },
};

export const CancelIt: Story = {
  ...YouAskedAndItIsWaiting,
  tags: HIDDEN,
  play: async ({ canvasElement, args }) => {
    await press(canvasElement, 'Cancel');
    await expect(args.onCancel).toHaveBeenCalledOnce();
    await expect(
      within(canvasElement).getByRole('button', { name: 'Check the goal now' }),
    ).toBeVisible();
  },
};

export const YourCheckWentIn: Story = {
  args: { checks: [{ ...UNANSWERED, pressed: true }] },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(canvas.getByRole('button', { name: /You asked The agent has it/ })).toBeVisible();
    await expect(canvas.queryByText(/reported done/)).toBeNull();
  },
};

export const YourRequestLapsed: Story = {
  args: { situation: { kind: 'lapsed', since: '02:10' } },
  play: async ({ canvasElement }) => {
    await expect(within(canvasElement).getByText(/didn't pause for 12 hours/)).toBeVisible();
    await expect(within(canvasElement).getByRole('button', { name: 'Ask again' })).toBeVisible();
  },
};

export const YourRequestLapsedAfterAPause: Story = {
  args: { situation: { kind: 'lapsed', since: '02:10', passed: true } },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(canvas.getByText(/The check did not go in/)).toBeVisible();
    await expect(canvas.queryByText(/didn't pause/)).toBeNull();
    await expect(canvas.getByRole('button', { name: 'Ask again' })).toBeVisible();
  },
};

export const YourCheckDidNotGoIn: Story = {
  args: { situation: { kind: 'stopped', message: MESSAGE, missed: true } },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(canvas.getByText(/Your check did not go in, and the agent has/)).toBeVisible();
    await expect(canvas.getByRole('button', { name: 'Copy message' })).toBeVisible();
    await expect(canvas.queryByText(/Waiting since/)).toBeNull();
  },
};

export const ThisSessionCannotReceiveChecks: Story = {
  args: { situation: { kind: 'unreachable', why: 'no-hook', message: MESSAGE } },
  play: async ({ canvasElement, args }) => {
    const canvas = within(canvasElement);
    await expect(canvas.getByText(/with an up-to-date Compass plugin/)).toBeVisible();
    await expect(canvas.queryByRole('button', { name: 'Check the goal now' })).toBeNull();
    await press(canvasElement, 'Copy message');
    await expect(args.onCopy).toHaveBeenCalledOnce();
  },
};

export const StartedWithoutEvents: Story = {
  args: { situation: { kind: 'unreachable', why: 'no-events', message: MESSAGE } },
  play: async ({ canvasElement }) => {
    await expect(within(canvasElement).getByText(/started with --no-events/)).toBeVisible();
  },
};

const quietLine = (quiet: NonNullable<GoalCheckProps['quiet']>, text: string): Story => ({
  args: { quiet, checks: [ANSWERED] },
  play: async ({ canvasElement }) => {
    const line = within(canvasElement).getByText(/^Not checked at the last pause/);
    await expect(line).toHaveTextContent(`Not checked at the last pause: ${text}`);
    await expect(line).toBeVisible();
  },
});
export const QuietWhileSomethingRan = quietLine('running', 'something was still running.');
export const QuietAfterAQuestion = quietLine('question', 'the agent asked you something.');
export const QuietWhileAHelperRan = quietLine('helpers', 'a helper was still running.');
export const QuietAfterNoFileChange = quietLine(
  'no-change',
  'Compass saw no file change it recognised.',
);
export const QuietWhenCompassDidNotAnswer = quietLine(
  'no-answer',
  "Compass didn't answer in time.",
);
export const QuietAfterLittleWork = quietLine('little-work', 'Compass saw too little new work.');

export const AskAgain: Story = {
  ...YourRequestLapsed,
  tags: HIDDEN,
  play: async ({ canvasElement, args }) => {
    await press(canvasElement, 'Ask again');
    await expect(args.onCheckNow).toHaveBeenCalledOnce();
  },
};

export const TheAgentAlreadyStopped: Story = {
  args: { situation: { kind: 'stopped', message: MESSAGE } },
  play: async ({ canvasElement, args }) => {
    await expect(
      within(canvasElement).getByText(/Please go through these goal lines/),
    ).toBeVisible();
    await press(canvasElement, 'Copy message');
    await expect(args.onCopy).toHaveBeenCalledOnce();
  },
};

export const AnsweredWithItemsStillOpen: Story = {
  args: { checks: [ANSWERED] },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(canvas.getByText('1 of 3 reported done')).toBeVisible();
    await expect(canvas.getByText(/Compass did not check it/)).toBeVisible();
  },
};

export const ReadAndMarkNotUseful: Story = {
  ...AnsweredWithItemsStillOpen,
  tags: HIDDEN,
  play: async ({ canvasElement, args }) => {
    const canvas = within(canvasElement);
    await press(canvasElement, /Today at 14:32.*Check 482913/);
    await waitFor(() =>
      expect(canvas.getByText(/an automated check, not from the person/)).toBeVisible(),
    );
    await press(canvasElement, 'Not useful: check 482913');
    await expect(args.onNotUseful).toHaveBeenLastCalledWith('482913', true);
    await expect(
      canvas.getByRole('button', { name: 'Not useful: check 482913', pressed: true }),
    ).toBeVisible();
  },
};

export const SentNotSeenYet: Story = {
  args: { checks: [{ ...UNANSWERED, state: 'sent' }] },
  play: async ({ canvasElement }) => {
    await expect(
      within(canvasElement).getByText(/Sent\. Compass has not seen it in the session yet\./),
    ).toBeVisible();
  },
};

export const CompassCannotTell: Story = {
  args: { checks: [{ ...UNANSWERED, state: 'unsure' }] },
  play: async ({ canvasElement }) => {
    await expect(
      within(canvasElement).getByText(/Compass could not tell whether this went in\./),
    ).toBeVisible();
  },
};

export const YouChangedALineLater: Story = {
  args: {
    checks: [
      {
        ...ANSWERED,
        answers: LINES.map((line, n) => ({ line, says: n === 2 ? 'changed' : 'done' }) as const),
      },
    ],
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(canvas.getByText('Nothing reported open')).toBeVisible();
    await expect(canvas.getByText('You changed this')).toBeVisible();
  },
};

export const PausedByTheSessionLimit: Story = {
  args: { situation: { kind: 'session-limit', limit: 6 }, checks: [ANSWERED] },
  play: async ({ canvasElement }) => {
    await expect(within(canvasElement).getByText(/This session has had all 6/)).toBeVisible();
    await expect(within(canvasElement).getByRole('button', { name: 'Continue' })).toBeVisible();
  },
};

export const Continue: Story = {
  ...PausedByTheSessionLimit,
  tags: HIDDEN,
  play: async ({ canvasElement, args }) => {
    await press(canvasElement, 'Continue');
    await expect(args.onSetting).toHaveBeenLastCalledWith('finish');
  },
};

export const PausedByTheComputerLimit: Story = {
  args: { situation: { kind: 'computer-limit', until: '15:20' } },
  play: async ({ canvasElement }) => {
    await expect(within(canvasElement).getByText(/by themselves at 15:20/)).toBeVisible();
  },
};

export const TurnedDownAfterNotUseful: Story = {
  args: {
    setting: 'finish',
    steppedFrom: 'keep',
    checks: [
      { ...ANSWERED, notUseful: true },
      { ...ANSWERED, id: '070355', sentAt: 'Today at 13:05', notUseful: true },
    ],
  },
  play: async ({ canvasElement }) => {
    await expect(within(canvasElement).getByText(/changed this to At the finish/)).toBeVisible();
  },
};

export const GoBack: Story = {
  ...TurnedDownAfterNotUseful,
  tags: HIDDEN,
  play: async ({ canvasElement, args }) => {
    await press(canvasElement, 'Go back to Keep checking');
    await expect(args.onSetting).toHaveBeenLastCalledWith('keep');
  },
};

export const SomeoneChangedTheGoal: Story = {
  args: {
    situation: { kind: 'words-changed' },
    goal: 'Add CSV and PDF export to the reports page',
  },
  play: async ({ canvasElement }) => {
    await expect(within(canvasElement).queryByText(/You approved these/)).toBeNull();
    await expect(
      within(canvasElement).getByRole('button', { name: 'Approve these words' }),
    ).toBeVisible();
  },
};

export const ApproveTheNewWords: Story = {
  ...SomeoneChangedTheGoal,
  tags: HIDDEN,
  play: async ({ canvasElement, args }) => {
    await press(canvasElement, 'Approve these words');
    await expect(args.onSwitch).toHaveBeenLastCalledWith(true);
  },
};

export const AiUsePaused: Story = {
  args: { situation: { kind: 'ai-paused' } },
  play: async ({ canvasElement }) => {
    await expect(
      within(canvasElement).getByText('All AI use is paused, so Compass sends nothing.'),
    ).toBeVisible();
    await expect(within(canvasElement).queryByText(/--no-observer-model/)).toBeNull();
  },
};

const RESTART =
  'Compass was started with --no-observer-model, so it sends nothing. Start Compass again without it.';
export const StartedWithAiUseOff: Story = {
  args: { situation: { kind: 'run-disabled' } },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(canvas.getByText(RESTART)).toBeVisible();
    await expect(canvas.queryByText(/AI use is paused|resume/i)).toBeNull();
    await expect(canvas.queryByRole('button', { name: 'Check the goal now' })).toBeNull();
  },
};

const INVITATION = /Turning this on approves these exact words/;
export const OffWhenStartedWithAiUseOff: Story = {
  args: { on: false, situation: { kind: 'run-disabled' } },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(toggle(canvasElement)).not.toBeChecked();
    await expect(canvas.getByText(RESTART)).toBeVisible();
    await expect(canvas.queryByRole('alert')).toBeNull();
    await expect(canvas.queryByText(INVITATION)).toBeNull();
    await expect(canvas.queryByText(/AI use is paused|resume/i)).toBeNull();
  },
};

export const SwitchedOffWhenStartedWithAiUseOff: Story = {
  args: { situation: { kind: 'run-disabled' } },
  play: async ({ canvasElement, args }) => {
    await expect(toggle(canvasElement)).toBeChecked();
    await userEvent.click(toggle(canvasElement));
    await expect(args.onSwitch).toHaveBeenLastCalledWith(false);
    await expect(toggle(canvasElement)).not.toBeChecked();
  },
};

export const OffWhileAiUseIsPaused: Story = {
  args: { on: false, situation: { kind: 'ai-paused' } },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(canvas.getByText(INVITATION)).toBeVisible();
    await expect(canvas.queryByText(/--no-observer-model|AI use is paused/)).toBeNull();
  },
};

const NOT_SAVED = "Compass couldn't save that. Try again.";
const lineUnder = async (canvas: HTMLElement, text: string, control: HTMLElement) => {
  const line = within(canvas).getByRole('alert');
  await expect(line).toHaveTextContent(text);
  await expect(line.getBoundingClientRect().top).toBeGreaterThanOrEqual(
    control.getBoundingClientRect().bottom,
  );
};

export const APressThatWasNotSaved: Story = {
  args: { failure: { at: 'now', text: NOT_SAVED } },
  play: async ({ canvasElement }) => {
    const button = within(canvasElement).getByRole('button', { name: 'Check the goal now' });
    await lineUnder(canvasElement, NOT_SAVED, button);
  },
};

export const ASwitchThatWasNotSaved: Story = {
  args: { failure: { at: 'switch', text: NOT_SAVED } },
  play: async ({ canvasElement }) => {
    await expect(toggle(canvasElement)).toBeChecked();
    await lineUnder(canvasElement, NOT_SAVED, toggle(canvasElement));
  },
};

export const ASettingThatWasNotSaved: Story = {
  args: { failure: { at: 'setting', text: NOT_SAVED } },
  play: async ({ canvasElement }) => {
    await lineUnder(canvasElement, NOT_SAVED, within(canvasElement).getByRole('radiogroup'));
  },
};

const PAUSED = 'All AI use is paused. Resume it to turn this on.';
export const TurnedOnWhileAiUseIsPaused: Story = {
  args: { on: false, failure: { at: 'switch', text: PAUSED } },
  play: async ({ canvasElement }) => {
    await expect(toggle(canvasElement)).not.toBeChecked();
    await lineUnder(canvasElement, PAUSED, toggle(canvasElement));
    await expect(within(canvasElement).queryByText(/--no-observer-model/)).toBeNull();
  },
};

export const TurnedOnWhenStartedWithAiUseOff: Story = {
  args: {
    on: false,
    situation: { kind: 'run-disabled' },
    failure: { at: 'switch', text: RESTART },
  },
  play: async ({ canvasElement }) => {
    await expect(toggle(canvasElement)).not.toBeChecked();
    await lineUnder(canvasElement, RESTART, toggle(canvasElement));
    await expect(within(canvasElement).getAllByText(RESTART)).toHaveLength(1);
    await expect(within(canvasElement).queryByText(INVITATION)).toBeNull();
    await expect(within(canvasElement).queryByText(/AI use is paused|resume/i)).toBeNull();
  },
};

const TOO_SOON = 'You asked less than a minute ago. Try again shortly.';
export const YouAskedAMomentAgo: Story = {
  args: { failure: { at: 'now', text: TOO_SOON } },
  play: async ({ canvasElement }) => {
    const button = within(canvasElement).getByRole('button', { name: 'Check the goal now' });
    await lineUnder(canvasElement, TOO_SOON, button);
  },
};

const GONE_IN = 'That check may already have gone in.';
export const CancelledTooLate: Story = {
  args: {
    failure: { at: 'now', text: GONE_IN },
    checks: [{ ...UNANSWERED, pressed: true, state: 'sent' }],
  },
  play: async ({ canvasElement }) => {
    const button = within(canvasElement).getByRole('button', { name: 'Check the goal now' });
    await lineUnder(canvasElement, GONE_IN, button);
  },
};

export const TheSessionHasEnded: Story = {
  args: { ended: true, checks: [ANSWERED] },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(canvas.getByText('This session has ended.')).toBeVisible();
    await expect(canvas.getByText(LINES[1], { selector: 'ol li' })).toBeVisible();
    await expect(canvas.getByText('1 of 3 reported done')).toBeVisible();
    await expect(canvas.queryByRole('switch')).toBeNull();
    await expect(canvas.queryByRole('radio')).toBeNull();
    // The one thing left to press opens the words of a check, to read them.
    await expect(canvas.getAllByRole('button')).toHaveLength(1);
    await press(canvasElement, /Check 482913/);
    await waitFor(() =>
      expect(canvas.getByText(/an automated check, not from the person/)).toBeVisible(),
    );
  },
};

export const EndedBeforeTheCheckWasSeen: Story = {
  args: { ended: true, checks: [{ ...UNANSWERED, state: 'sent' }] },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(
      canvas.getByText(/Sent\. Compass did not see it in the session\. Check 482913/),
    ).toBeVisible();
  },
};

export const NoGoalSaved: Story = {
  args: {
    on: false,
    goal: '',
    lines: [],
    draft: 'Add CSV export to the reports page and document it',
  },
  play: async ({ canvasElement, args }) => {
    await expect(toggle(canvasElement)).toBeDisabled();
    await press(canvasElement, 'Review and save this goal');
    await expect(args.onSaveGoal).toHaveBeenCalledOnce();
    await expect(args.onSwitch).not.toHaveBeenCalled();
  },
};

export const OnAPhone: Story = {
  args: { checks: [ANSWERED], situation: { kind: 'session-limit', limit: 6 } },
  parameters: { viewport: { defaultViewport: 'mobile1' } },
  globals: { viewport: { value: 'mobile1', isRotated: false } },
  render: (args) => (
    <div style={{ width: 320, maxWidth: '100%' }}>
      <Example {...args} />
    </div>
  ),
  play: async ({ canvasElement }) => {
    const card = within(canvasElement).getByRole('region', { name: 'Goal check' });
    await expect(card.scrollWidth).toBeLessThanOrEqual(card.clientWidth);
    await expect(card.getBoundingClientRect().width).toBeLessThanOrEqual(320);
  },
};

const busy = async (canvas: HTMLElement, name = 'Saving…') => {
  const button = within(canvas).getByRole('button', { name });
  await expect(button).toHaveAttribute('aria-busy', 'true');
  await expect(button).toHaveAttribute('aria-disabled', 'true');
  return button;
};
const middle = (element: Element) => {
  const { left, top, width, height } = element.getBoundingClientRect();
  return [left + width / 2, top + height / 2] as const;
};

export const SavingACheck: Story = {
  args: { saving: { now: 'check' } },
  play: async ({ canvasElement, args }) => {
    const button = await busy(canvasElement);
    const [x, y] = middle(button);
    const [labelX, labelY] = middle(
      button.querySelector('[data-slot=button-busy]') ?? canvasElement,
    );
    await expect(Math.abs(x - labelX)).toBeLessThan(1);
    await expect(Math.abs(y - labelY)).toBeLessThan(1);
    await userEvent.click(button);
    await expect(args.onCheckNow).not.toHaveBeenCalled();
  },
};

export const SavingACancel: Story = {
  args: { saving: { now: 'cancel' }, situation: { kind: 'asked', since: '14:40' } },
  play: async ({ canvasElement }) => {
    const button = await busy(canvasElement);
    await expect(button.scrollWidth).toBeLessThanOrEqual(button.clientWidth);
  },
};

export const SavingAnApproval: Story = {
  args: { saving: { now: 'approve' }, situation: { kind: 'words-changed' } },
  play: async ({ canvasElement }) => {
    await busy(canvasElement);
  },
};

export const SavingASetting: Story = {
  args: { saving: { setting: 'keep' } },
  play: async ({ canvasElement, args }) => {
    const canvas = within(canvasElement);
    await expect(canvas.getByRole('radio', { name: /Keep checking/ })).toBeChecked();
    await expect(canvas.getByRole('radiogroup')).toHaveAttribute('aria-busy', 'true');
    await expect(canvas.getByText('Saving…', { selector: '[role=status]' })).toBeVisible();
    // A newer choice is never held up by the one being saved.
    await userEvent.click(canvas.getByRole('radio', { name: /Only when I ask/ }));
    await expect(args.onSetting).toHaveBeenLastCalledWith('ask');
  },
};

export const TurningOn: Story = {
  args: { on: false, saving: { on: true } },
  play: async ({ canvasElement, args }) => {
    await expect(toggle(canvasElement)).toBeChecked();
    await expect(toggle(canvasElement)).toHaveAttribute('aria-busy', 'true');
    await expect(within(canvasElement).getByText('Saving…')).toBeVisible();
    await expect(within(canvasElement).queryByRole('radio')).toBeNull();
    await userEvent.click(toggle(canvasElement));
    await expect(args.onSwitch).toHaveBeenLastCalledWith(false);
  },
};

export const TurningOff: Story = {
  args: { saving: { on: false } },
  play: async ({ canvasElement, args }) => {
    await expect(toggle(canvasElement)).not.toBeChecked();
    await expect(toggle(canvasElement)).toHaveAttribute('aria-disabled', 'true');
    await expect(within(canvasElement).queryByRole('radio')).toBeNull();
    await userEvent.click(toggle(canvasElement));
    await expect(args.onSwitch).not.toHaveBeenCalled();
  },
};

export const SavingAMark: Story = {
  args: { checks: [ANSWERED], saving: { marks: ['482913'] } },
  play: async ({ canvasElement }) => {
    await busy(canvasElement, 'Not useful: check 482913');
  },
};

/* The whole session page, over a board that answers as the server does. */
const onThePage = (check: GoalCheckScenario, scenario: Scenario = {}): Story => ({
  render: () => <DriftScenario scenario={{ ...scenario, goalCheck: check, clipboard: true }} />,
});
const live = (canvas: HTMLElement) =>
  within(canvas).findByRole('region', { name: 'Goal check' }, { timeout: 5000 });

const PAGE: GoalCheckScenario = {
  state: goalCheckState(),
  posts: [],
  answer: (asked) => ({
    state: { press: asked['check'] ? { at: Date.now() / 1000, until: 0, expired: false } : null },
  }),
};
export const OnTheSessionPage: Story = {
  ...onThePage(PAGE),
  play: async ({ canvasElement }) => {
    const card = await live(canvasElement);
    await expect(within(card).getByText('0 of 1 reported done')).toBeVisible();
    const above = within(canvasElement).getByRole('region', { name: 'Is it on track?' });
    await expect(above.getBoundingClientRect().bottom).toBeLessThanOrEqual(
      card.getBoundingClientRect().top,
    );
    await expect(above.getBoundingClientRect().left).toBe(card.getBoundingClientRect().left);
    await expect(above.getBoundingClientRect().width).toBe(card.getBoundingClientRect().width);
    // The owner's words: its title, corners and padding match the cards around it.
    const look = (panel: HTMLElement, name: string) => {
      const title = within(panel).getByRole('heading', { level: 2, name });
      const { fontSize, fontWeight, color } = getComputedStyle(title);
      const { borderRadius, borderColor, backgroundColor } = getComputedStyle(panel);
      const inset = title.getBoundingClientRect().left - panel.getBoundingClientRect().left;
      const top = title.getBoundingClientRect().top - panel.getBoundingClientRect().top;
      return {
        fontSize,
        fontWeight,
        color,
        borderRadius,
        borderColor,
        backgroundColor,
        inset,
        top,
      };
    };
    await expect(look(card, 'Goal check')).toEqual(look(above, 'Is it on track?'));
  },
};

export const PressAndCancelOnThePage: Story = {
  ...onThePage(PAGE),
  tags: HIDDEN,
  play: async ({ canvasElement }) => {
    const card = await live(canvasElement);
    await press(card, 'Check the goal now');
    const cancel = await within(card).findByRole('button', { name: 'Cancel' });
    await waitFor(() => expect(cancel).toHaveFocus());
    await userEvent.keyboard('{Enter}');
    await within(card).findByRole('button', { name: 'Check the goal now' });
    await expect(PAGE.posts.map((post) => post['check'])).toEqual([true, false]);
  },
};

const SLOW: GoalCheckScenario = { ...PAGE, posts: [] };
export const PressesShowBeforeTheBoardAnswers: Story = {
  ...onThePage(SLOW),
  tags: HIDDEN,
  play: async ({ canvasElement }) => {
    let answer: () => void = () => undefined;
    const hold = () => {
      SLOW.slowPost = new Promise((resolve) => {
        answer = resolve;
      });
    };
    const card = await live(canvasElement);
    hold();
    await press(card, 'Check the goal now');
    await expect(await busy(card)).toHaveFocus();
    answer();
    const cancel = await within(card).findByRole('button', { name: 'Cancel' });
    await waitFor(() => expect(cancel).toHaveFocus());
    hold();
    await userEvent.click(cancel);
    await expect(await busy(card)).toHaveFocus();
    await expect(within(card).getByText(/^Waiting since/)).toBeVisible();
    answer();
    await within(card).findByRole('button', { name: 'Check the goal now' });
    await expect(SLOW.posts.map((post) => post['check'])).toEqual([true, false]);
  },
};

export const NoGoalOnThePage: Story = {
  ...onThePage({
    state: goalCheckState({ on: false, goal: null, message: null, draft: 'Ship it', notes: [] }),
    posts: [],
  }),
  tags: HIDDEN,
  play: async ({ canvasElement }) => {
    const card = await live(canvasElement);
    await press(card, 'Review and save this goal');
    await waitFor(() => expect(document.activeElement).not.toBe(document.body));
    await expect(card.contains(document.activeElement)).toBe(false);
  },
};

const DOWN: GoalCheckScenario = {
  state: goalCheckState(),
  posts: [],
  answer: () => ({ status: 503 }),
};
export const AFailedSwitchStaysOnThePage: Story = {
  ...onThePage(DOWN),
  tags: HIDDEN,
  play: async ({ canvasElement }) => {
    const card = await live(canvasElement);
    await userEvent.click(toggle(card));
    await within(card).findByText(NOT_SAVED);
    await expect(toggle(card)).toBeChecked();
  },
};

const ENDED: Scenario = { session: { ended_at: 900 } };
export const EndedOnTheSessionPage: Story = {
  ...onThePage({ state: goalCheckState(), posts: [] }, ENDED),
  play: async ({ canvasElement }) => {
    const card = await live(canvasElement);
    await expect(within(card).getByText('This session has ended.')).toBeVisible();
    await expect(within(card).queryByRole('switch')).toBeNull();
  },
};

const NONE_SENT: GoalCheckScenario = { state: goalCheckState({ notes: [] }), posts: [] };
export const EndedWithNoChecksOnThePage: Story = {
  ...onThePage(NONE_SENT, ENDED),
  play: async ({ canvasElement }) => {
    await waitFor(() => expect(NONE_SENT.gets).toBeGreaterThan(0));
    await expect(within(canvasElement).getByRole('heading', { level: 1 })).toBeVisible();
    await expect(within(canvasElement).queryByRole('region', { name: 'Goal check' })).toBeNull();
  },
};
