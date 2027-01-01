import type { Meta, StoryObj } from '@storybook/react-vite';
import { expect, within } from 'storybook/test';
import { Separator } from '../src/ui/separator';
const meta = { title: 'UI/Separator', component: Separator } satisfies Meta<typeof Separator>;
export default meta;
type Story = StoryObj<typeof meta>;
export const Orientations: Story = {
  render: () => (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <div data-case="horizontal">
        <Separator />
      </div>
      <div data-case="vertical" style={{ display: 'flex', height: 100 }}>
        <Separator orientation="vertical" />
      </div>
      <div data-case="decorative">
        <Separator role="presentation" aria-hidden />
      </div>
    </div>
  ),
  play: async ({ canvasElement, step }) => {
    const inCase = (name: string) =>
      within(canvasElement.querySelector(`[data-case="${name}"]`) as HTMLElement);
    await step('horizontal', async () => {
      const node = inCase('horizontal').getByRole('separator');
      await expect(node).toHaveAttribute('aria-orientation', 'horizontal');
      await expect(node.getBoundingClientRect().height).toBeGreaterThan(0);
    });
    await step('vertical', async () => {
      const node = inCase('vertical').getByRole('separator');
      await expect(node).toHaveAttribute('aria-orientation', 'vertical');
      await expect(node.getBoundingClientRect().height).toBe(100);
    });
    await step('decorative', async () => {
      await expect(inCase('decorative').queryByRole('separator')).toBeNull();
    });
  },
};
