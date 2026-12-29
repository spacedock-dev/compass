import type { Meta, StoryObj } from '@storybook/react-vite';
import { useState } from 'react';
import { expect, fn, userEvent, waitFor, within } from 'storybook/test';
import { CompassNotes, type CompassNotesProps, type SentNote } from './compassNotes.prototype';

/* A prototype for sign-off: the switch that lets Compass speak into one session, and every note it sent.
   Not on the live page. The note below is the exact text the board sends for these goal lines. */

const LINES = [
  'Export downloads a CSV of the visible rows',
  'The export tests pass',
  'The help page explains the new button',
] as const;

const words = (shortId: string, goal: string, lines: readonly string[]) =>
  `Note ${shortId} is from Compass, an automated check, not from the person. The person turned these notes on for this session and approved the words quoted at the end. Their own words in this conversation come first. If anything they said later changed the plan, their later words win: say so for that line.

Compass has not judged the work. First, check each numbered line at the end against what has been done. Next, if one is not done and you can finish it within what the person already asked for and allowed, go on and finish it. This note gives no new permission: leave alone anything the person refused, held back or was not asked about. Then stop, and end your reply with this list and nothing after it, one line for each number:

Goal check ${shortId}
1. Done - what shows it, such as a command's result, a file or a link
2. Still open - what is missing and why
3. Changed - what the person said later that changed it

Write "Still open" for anything you did not finish or cannot show.

What the person approved for this session:
Goal: ${goal}
${lines.map((line, index) => `${String(index + 1)}. ${line}`).join('\n')}`;

const GOAL = 'Add CSV export to the reports page';
const PLAN = 'The plan names the columns to export';
const NOTES: readonly SentNote[] = [
  {
    id: '2',
    shortId: '482913',
    sentAt: 'Today at 14:32',
    goal: GOAL,
    text: words('482913', GOAL, LINES),
    state: 'received',
    answers: [
      { line: LINES[0], says: 'done' },
      { line: LINES[1], says: 'open' },
      { line: LINES[2], says: 'unsaid' },
    ],
  },
  {
    id: '1',
    shortId: '070355',
    sentAt: 'Today at 11:05',
    goal: 'Plan the CSV export',
    text: words('070355', 'Plan the CSV export', [PLAN]),
    state: 'received',
    answers: [{ line: PLAN, says: 'done' }],
  },
];

function Prototype(props: CompassNotesProps) {
  const [on, setOn] = useState(props.on);
  return (
    <main className="mx-auto max-w-[720px] p-6">
      <CompassNotes
        {...props}
        on={on}
        onChange={(next) => {
          setOn(next);
          props.onChange(next);
        }}
      />
    </main>
  );
}

const meta = {
  title: 'Prototypes/Notes from Compass',
  component: Prototype,
  args: {
    on: false,
    limit: 3,
    notes: [],
    goal: GOAL,
    lines: LINES,
    onChange: fn(),
    onSaveGoal: fn(),
  },
} satisfies Meta<typeof Prototype>;
export default meta;
type Story = StoryObj<typeof meta>;

const toggle = (canvas: HTMLElement) =>
  within(canvas).getByRole('switch', { name: 'Ask the agent about your goal' });

export const Off: Story = {
  play: async ({ canvasElement, args }) => {
    const control = toggle(canvasElement);
    await expect(
      within(canvasElement).getByText(/Turning this on approves these exact words/),
    ).toBeVisible();
    await expect(within(canvasElement).getByText(LINES[1])).toBeVisible();
    await expect(control).toHaveAccessibleDescription(
      'Off. Compass does not write into this session.',
    );
    await userEvent.click(control);
    await expect(args.onChange).toHaveBeenLastCalledWith(true);
    await expect(control).toHaveAccessibleDescription(
      'On. Compass speaks only if it sees a need when the agent looks about to finish.',
    );
    await userEvent.keyboard(' ');
    await expect(args.onChange).toHaveBeenLastCalledWith(false);
  },
};

export const OnNothingSent: Story = {
  args: { on: true },
  play: async ({ canvasElement }) => {
    await expect(within(canvasElement).getByText(/^None yet\./)).toBeVisible();
  },
};

export const TwoNotesSent: Story = {
  args: { on: true, notes: NOTES },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(canvas.getByRole('heading', { name: 'Notes sent: 2 of 3' })).toBeVisible();
    await expect(canvas.getByText('2 of 3 not reported done')).toBeVisible();
    await expect(canvas.getByText("The agent didn't say")).toBeVisible();
    await expect(canvas.getAllByText(/Compass did not check it/)[0]).toBeVisible();
    await userEvent.click(canvas.getByRole('button', { name: /Today at 14:32.*Note 482913/ }));
    await waitFor(() =>
      expect(canvas.getByText(/an automated check, not from the person/)).toBeVisible(),
    );
  },
};

export const NoGoalSaved: Story = {
  args: { lines: [], draft: 'Add CSV export to the reports page and document it' },
  play: async ({ canvasElement, args }) => {
    await expect(toggle(canvasElement)).toBeDisabled();
    await userEvent.click(
      within(canvasElement).getByRole('button', { name: 'Review and save this goal' }),
    );
    await expect(args.onSaveGoal).toHaveBeenCalledOnce();
    await expect(args.onChange).not.toHaveBeenCalled();
  },
};

export const YouChangedALineLater: Story = {
  args: {
    on: true,
    notes: [
      {
        ...NOTES[0],
        answers: [
          { line: LINES[0], says: 'done' },
          { line: LINES[1], says: 'done' },
          { line: LINES[2], says: 'changed' },
        ],
      } as SentNote,
    ],
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(canvas.getByText('Nothing reported open')).toBeVisible();
    await expect(canvas.getByText('You changed this')).toBeVisible();
  },
};

export const CheckedAndSawNoNeed: Story = {
  args: { on: true, quiet: { at: 'today at 14:32', couldTell: true } },
  play: async ({ canvasElement }) => {
    await expect(
      within(canvasElement).getByText('Compass checked today at 14:32 and saw no need to speak.'),
    ).toBeVisible();
  },
};

export const CheckedAndCouldNotTell: Story = {
  args: { on: true, quiet: { at: 'today at 14:32', couldTell: false } },
  play: async ({ canvasElement }) => {
    await expect(within(canvasElement).getByText(/and stayed quiet/)).toBeVisible();
  },
};

export const AiUsePaused: Story = {
  args: { on: true, waiting: 'paused' },
  play: async ({ canvasElement }) => {
    await expect(toggle(canvasElement)).toHaveAccessibleDescription(/all AI use is paused/);
  },
};

export const SentNotYetReceived: Story = {
  args: {
    on: true,
    notes: NOTES.slice(0, 1).map(({ answers: _, ...note }) => ({ ...note, state: 'sent' })),
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(canvas.getByText(/Compass has not seen it in the session yet/)).toBeVisible();
    await expect(canvas.queryByText(/not reported done/)).toBeNull();
  },
};

export const SomeoneChangedTheGoal: Story = {
  args: {
    on: true,
    waiting: 'words-changed',
    goal: 'Add CSV and PDF export to the reports page',
  },
  play: async ({ canvasElement, args }) => {
    await expect(toggle(canvasElement)).toHaveAccessibleDescription(/changed after you approved/);
    await userEvent.click(
      within(canvasElement).getByRole('button', { name: 'Approve these words' }),
    );
    await expect(args.onChange).toHaveBeenLastCalledWith(true);
  },
};

export const TurnedOffByALimit: Story = {
  args: { turnedOffBy: 'machine-limit', notes: NOTES.slice(0, 1) },
  play: async ({ canvasElement }) => {
    await expect(toggle(canvasElement)).not.toBeChecked();
    await expect(toggle(canvasElement)).toHaveAccessibleDescription(/6 notes on this computer/);
  },
};

export const AlreadyAskedAboutThisGoal: Story = {
  args: { on: true, waiting: 'goal-used', notes: NOTES },
  play: async ({ canvasElement }) => {
    await expect(toggle(canvasElement)).toBeChecked();
    await expect(toggle(canvasElement)).toHaveAccessibleDescription(
      /already asked about this goal/,
    );
  },
};
