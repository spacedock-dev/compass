import type { Meta, StoryObj } from '@storybook/react-vite';
import { expect, userEvent, within } from 'storybook/test';
import { Textarea } from '../src/ui/textarea';
import { auditState } from './story.audit';
const meta = { title: 'UI/Textarea', component: Textarea } satisfies Meta<typeof Textarea>;
export default meta;
type Story = StoryObj<typeof meta>;
const appearances = ['intent', 'memo', 'draft', 'correction'] as const;
const states = ['Editable', 'Invalid', 'Disabled'] as const;

/* One story per state, with all four appearances in it. */
function inState(state: (typeof states)[number]): Story {
  return {
    render: () => (
      <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
        {appearances.map((appearance) => (
          <Textarea
            key={appearance}
            appearance={appearance}
            aria-invalid={state === 'Invalid' ? true : undefined}
            disabled={state === 'Disabled'}
            aria-label={`${appearance}${state}`}
          />
        ))}
      </div>
    ),
    play: async ({ canvasElement, id, step }) => {
      for (const appearance of appearances) {
        await step(appearance, async () => {
          const node = within(canvasElement).getByRole('textbox', {
            name: `${appearance}${state}`,
          });
          if (state === 'Disabled') await expect(node).toBeDisabled();
          else {
            await userEvent.type(node, 'Reader words');
            await expect(node).toHaveValue('Reader words');
          }
          if (state === 'Invalid') await expect(node).toHaveAttribute('aria-invalid', 'true');
          await auditState(id);
        });
      }
    },
  };
}

export const Editable = inState('Editable');
export const Invalid = inState('Invalid');
export const Disabled = inState('Disabled');
