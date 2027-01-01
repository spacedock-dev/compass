import type { Meta, StoryObj } from '@storybook/react-vite';
import { expect, within } from 'storybook/test';
import { Badge } from '../src/ui/badge';
const meta = { title: 'UI/Badge', component: Badge } satisfies Meta<typeof Badge>;
export default meta;
type Story = StoryObj<typeof meta>;
const small = [
  { label: 'Waiting on you', variant: 'status' },
  { label: 'Off course', variant: 'progress', tone: 'high' },
  { label: '3', variant: 'count-chip' },
] as const;

export const SmallBadges: Story = {
  render: () => (
    <div style={{ display: 'flex', gap: 8 }}>
      <Badge>Waiting on you</Badge>
      <Badge variant="progress" tone="high">
        Off course
      </Badge>
      <Badge variant="count-chip">3</Badge>
    </div>
  ),
  play: async ({ canvasElement, step }) => {
    for (const { label, variant } of small) {
      await step(variant, async () => {
        const badge = within(canvasElement).getByText(label);
        await expect(badge).toBeVisible();
        await expect(badge).toHaveAttribute('data-variant', variant);
        const css = getComputedStyle(badge);
        await expect(css.fontSize).toBe('13px');
        await expect(css.fontFamily).toContain('Inter');
        await expect(css.textTransform).toBe('none');
      });
    }
  },
};

const tags = ['drift-pill', 'notify-blocked', 'terminal-tag'] as const;

export const TagBadges: Story = {
  render: () => (
    <div style={{ display: 'flex', gap: 8 }}>
      {tags.map((variant) => (
        <Badge key={variant} variant={variant}>
          Badge {variant}
        </Badge>
      ))}
    </div>
  ),
  play: async ({ canvasElement, step }) => {
    for (const variant of tags) {
      await step(variant, async () => {
        await expect(within(canvasElement).getByText(`Badge ${variant}`)).toBeVisible();
      });
    }
  },
};

/* Kept under `CourseTag`, which the first-layer exemption of these two labels names. */
export const CourseTag: Story = {
  render: () => (
    <div style={{ display: 'flex', gap: 8 }}>
      <Badge variant="course-tag">Badge course-tag</Badge>
      <Badge variant="work-flag">Badge work-flag</Badge>
    </div>
  ),
  play: async ({ canvasElement, step }) => {
    for (const variant of ['course-tag', 'work-flag']) {
      await step(variant, async () => {
        await expect(within(canvasElement).getByText(`Badge ${variant}`)).toBeVisible();
      });
    }
  },
};
