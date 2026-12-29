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
];

const words = (goal: string, lines: readonly string[]) =>
  `This note is from Compass, an automated check, not from the person. The person turned these notes on for this session. Their own words in this conversation come first.

Compass has not judged the work. Before finishing, please tell the person, for each numbered line below, whether it is done and what shows it, such as a command's result, a file or a link. If a line is not done, or you can't tell, say that plainly. This is a request for a report, not for more work.

What the person saved for this session:
Goal: ${goal}
${lines.map((line, index) => `${String(index + 1)}. ${line}`).join('\n')}`;

const NOTES: readonly SentNote[] = [
  {
    id: '2',
    sentAt: 'Today at 14:32',
    goal: 'Add CSV export to the reports page',
    text: words('Add CSV export to the reports page', LINES),
  },
  {
    id: '1',
    sentAt: 'Today at 11:05',
    goal: 'Plan the CSV export',
    text: words('Plan the CSV export', ['The plan names the columns to export']),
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
    lines: LINES,
    onChange: fn(),
    onSaveGoal: fn(),
    onReviewMessage: fn(),
  },
} satisfies Meta<typeof Prototype>;
export default meta;
type Story = StoryObj<typeof meta>;

const toggle = (canvas: HTMLElement) =>
  within(canvas).getByRole('switch', { name: 'Ask the agent about your goal' });

export const Off: Story = {
  play: async ({ canvasElement, args }) => {
    const control = toggle(canvasElement);
    await expect(control).toHaveAccessibleDescription(
      'Off. Compass does not write into this session.',
    );
    await userEvent.click(control);
    await expect(args.onChange).toHaveBeenLastCalledWith(true);
    await expect(control).toHaveAccessibleDescription(
      'On. Compass asks once for each goal, when the agent looks about to finish.',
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
    await userEvent.click(canvas.getByRole('button', { name: /Today at 14:32/ }));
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

export const YouWroteSomethingNew: Story = {
  args: { on: true, waiting: 'later-message' },
  play: async ({ canvasElement, args }) => {
    await expect(toggle(canvasElement)).toHaveAccessibleDescription(/stays quiet until you say/);
    await userEvent.click(
      within(canvasElement).getByRole('button', { name: 'Review your later message' }),
    );
    await expect(args.onReviewMessage).toHaveBeenCalledOnce();
  },
};

export const AiUsePaused: Story = {
  args: { on: true, waiting: 'paused' },
  play: async ({ canvasElement }) => {
    await expect(toggle(canvasElement)).toHaveAccessibleDescription(/all AI use is paused/);
  },
};

export const AllNotesSent: Story = {
  args: {
    on: true,
    notes: [
      ...NOTES,
      {
        id: '0',
        sentAt: 'Today at 09:48',
        goal: 'Find where reports are built',
        text: words('Find where reports are built', ['The files involved are listed']),
      },
    ],
  },
  play: async ({ canvasElement }) => {
    await expect(toggle(canvasElement)).toHaveAccessibleDescription(/has sent all 3 notes/);
  },
};
