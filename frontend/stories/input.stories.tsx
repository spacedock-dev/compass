import type { Meta, StoryObj } from '@storybook/react-vite';
import { expect, userEvent, within } from 'storybook/test';
import { Input } from '../src/ui/input';
import { auditState } from './story.audit';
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
  play: async ({ canvasElement, id, step }) => {
    const box = (name: string) => within(canvasElement).getByRole('textbox', { name });
    for (const name of ['Editable', 'Invalid']) {
      await step(name, async () => {
        await userEvent.type(box(name), 'Reader words');
        await expect(box(name)).toHaveValue('Reader words');
        if (name === 'Invalid') await expect(box(name)).toHaveAttribute('aria-invalid', 'true');
        await auditState(id);
      });
    }
    await step('Disabled', async () => {
      await expect(box('Disabled')).toBeDisabled();
      await auditState(id);
    });
  },
};
