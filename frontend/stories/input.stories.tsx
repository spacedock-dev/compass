import type { Meta, StoryObj } from '@storybook/react-vite';
import { expect, userEvent, within } from 'storybook/test';
import { Input } from '../src/ui/input';
const meta = { title: 'UI/Input', component: Input } satisfies Meta<typeof Input>;
export default meta;
type Story = StoryObj<typeof meta>;
export const States: Story = {
  render: () => (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <Input aria-label="Editable" />
      <Input aria-invalid aria-label="Invalid" />
      <Input disabled aria-label="Disabled" />
    </div>
  ),
  play: async ({ canvasElement, step }) => {
    const box = (name: string) => within(canvasElement).getByRole('textbox', { name });
    for (const name of ['Editable', 'Invalid']) {
      await step(name, async () => {
        await userEvent.type(box(name), 'Reader words');
        await expect(box(name)).toHaveValue('Reader words');
        if (name === 'Invalid') await expect(box(name)).toHaveAttribute('aria-invalid', 'true');
      });
    }
    await step('Disabled', async () => {
      await expect(box('Disabled')).toBeDisabled();
    });
  },
};
