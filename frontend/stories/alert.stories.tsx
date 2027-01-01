import type { Meta, StoryObj } from '@storybook/react-vite';
import { expect, within } from 'storybook/test';
import { Alert } from '../src/ui/alert';
import { auditContrast, rgbOf } from './a11y.audit';
const meta = { title: 'UI/Alert', component: Alert } satisfies Meta<typeof Alert>;
export default meta;
type Story = StoryObj<typeof meta>;

const tinted = [
  ['notice', 'New to Compass? See a sample session.', [230, 242, 236]],
  ['warning', 'Waiting on you. The session needs a reply.', [254, 243, 226]],
  ['danger', 'Could not load the session.', [247, 239, 236]],
] as const;

export const TintedWithoutAStripe: Story = {
  render: () => (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      {tinted.map(([variant, message]) => (
        <Alert key={variant} variant={variant}>
          {message}
        </Alert>
      ))}
    </div>
  ),
  play: async ({ canvasElement, step }) => {
    const alerts = within(canvasElement).getAllByRole('status');
    const reading = auditContrast(canvasElement).measured;
    for (const [index, [variant, message, tint]] of tinted.entries()) {
      await step(variant, async () => {
        const alert = alerts[index] as HTMLElement;
        await expect(alert).toHaveTextContent(message);
        await expect(alert).toHaveStyle({ borderWidth: '1px' });
        await expect(rgbOf(getComputedStyle(alert).backgroundColor)).toEqual([...tint]);
        const entry = reading.find((each) => each.text === message);
        await expect(entry?.ratio).toBeGreaterThanOrEqual(4.5);
      });
    }
  },
};
const plain = [
  'session-health',
  'observer-status',
  'answer-failure',
  'intent-note',
  'shell-notice',
  'terminal-absence',
  'timeline-stale',
  'drift-nudge',
] as const;

export const PlainVariants: Story = {
  render: () => (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      {plain.map((variant) => (
        <Alert key={variant} variant={variant}>
          Alert {variant}
        </Alert>
      ))}
    </div>
  ),
  play: async ({ canvasElement, step }) => {
    const alerts = within(canvasElement).getAllByRole('status');
    await expect(alerts).toHaveLength(plain.length);
    for (const [index, variant] of plain.entries()) {
      await step(variant, async () => {
        await expect(alerts[index]).toHaveTextContent(`Alert ${variant}`);
      });
    }
  },
};
export const ReadingCap: Story = {
  args: { variant: 'reading-cap', children: 'Alert reading-cap' },
  play: async ({ canvasElement, args }) => {
    const canvas = within(canvasElement);
    const alert = canvas.getByRole('status');
    await expect(alert).toHaveTextContent(args.children as string);
    await expect(getComputedStyle(alert).position).toBe('sticky');
  },
};
export const Silent: Story = {
  args: { announce: false, children: 'Quiet notice' },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(canvas.queryByRole('status')).toBeNull();
    await expect(canvas.getByText('Quiet notice')).toBeVisible();
  },
};
