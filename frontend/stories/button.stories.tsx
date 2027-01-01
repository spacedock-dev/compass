import type { Meta, StoryObj } from '@storybook/react-vite';
import { expect, userEvent, within } from 'storybook/test';
import { useState } from 'react';
import { Button } from '../src/ui/button';
import { contrastOf, rgbOf } from './a11y.audit';
import { settledRect } from './settled-layout';
import { auditState } from './story.audit';
const meta = { title: 'UI/Button', component: Button } satisfies Meta<typeof Button>;
export default meta;
type Story = StoryObj<typeof meta>;

const emphasis = {
  primary: ['rgb(47, 125, 91)', 'rgb(47, 125, 91)', 'rgb(255, 255, 255)'],
  secondary: ['rgb(255, 255, 255)', 'rgb(123, 135, 148)', 'rgb(31, 41, 51)'],
  quiet: ['rgba(0, 0, 0, 0)', 'rgba(0, 0, 0, 0)', 'rgb(47, 125, 91)'],
  danger: ['rgb(255, 255, 255)', 'rgb(154, 52, 18)', 'rgb(154, 52, 18)'],
  'danger-solid': ['rgb(154, 52, 18)', 'rgb(154, 52, 18)', 'rgb(255, 255, 255)'],
} as const;

/* The canvas `.btn` (owner, 2026-11-24): the 12 px control radius, a 600-weight 15 px label, 18 px either side and
   8 px between a glyph and its words, in every weight. */
export const CanvasButtonShape: Story = {
  render: () => (
    <>
      <Button emphasis="primary">Check progress</Button>
      <Button emphasis="secondary">Edit goal</Button>
      <Button>Undo changes</Button>
      <Button variant="primary">Save</Button>
    </>
  ),
  play: async ({ canvasElement }) => {
    for (const button of within(canvasElement).getAllByRole('button')) {
      const style = getComputedStyle(button);
      await expect(style.borderTopLeftRadius).toBe('12px');
      await expect(style.fontWeight).toBe('600');
      await expect(style.fontSize).toBe('15px');
      await expect(style.paddingInlineStart).toBe('18px');
      await expect(style.columnGap).toBe('8px');
      await expect(button.getBoundingClientRect().height).toBeGreaterThanOrEqual(44);
    }
  },
};

const weights = [
  ['primary', 'Check progress'],
  ['secondary', 'Edit goal'],
  ['quiet', 'Not now'],
  ['danger', 'Remove item'],
  ['danger-solid', 'Delete item'],
] as const;

export const EmphasisWeights: Story = {
  render: () => (
    <>
      {['var(--panel)', 'var(--bg)'].map((surface) => (
        <div
          key={surface}
          data-surface
          style={{ background: surface, padding: 8, display: 'flex', flexWrap: 'wrap', gap: 8 }}
        >
          {weights.map(([kind, label]) => (
            <div
              key={kind}
              style={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-start' }}
            >
              <span>{kind}</span>
              <Button emphasis={kind}>{label}</Button>
            </div>
          ))}
        </div>
      ))}
    </>
  ),
  play: async ({ canvasElement, step }) => {
    for (const [kind, label] of weights) {
      await step(kind, async () => {
        const [backgroundColor, borderColor, color] = emphasis[kind];
        const buttons = within(canvasElement).getAllByRole('button', { name: label });
        await expect(buttons).toHaveLength(2);
        for (const caption of within(canvasElement).getAllByText(kind))
          await expect(caption).toBeVisible();
        for (const button of buttons) {
          await expect(button).toHaveStyle({ backgroundColor, borderColor, color });
          const { height, width } = button.getBoundingClientRect();
          await expect(height).toBeGreaterThanOrEqual(44);
          await expect(width).toBeGreaterThanOrEqual(44);
          const style = getComputedStyle(button);
          const surface = getComputedStyle(
            button.closest('[data-surface]') as HTMLElement,
          ).backgroundColor;
          const fill = kind === 'quiet' ? surface : style.backgroundColor;
          await expect(contrastOf(rgbOf(style.color), rgbOf(fill))).toBeGreaterThanOrEqual(4.5);
          if (kind === 'secondary' || kind === 'danger') {
            await expect(style.borderTopWidth).toBe('1px');
            await expect(style.borderTopStyle).toBe('solid');
            await expect(
              contrastOf(rgbOf(style.borderTopColor), rgbOf(surface)),
            ).toBeGreaterThanOrEqual(3);
          }
        }
      });
    }
  },
};

const modifiers = [
  ['Save draft', { color: 'rgb(82, 96, 109)' }],
  ['Allow', { paddingBlockStart: '6px', paddingBlockEnd: '6px' }],
  ['Strong border', { borderWidth: '2px' }],
  ['Accent border', { borderColor: 'rgb(47, 125, 91)' }],
] as const;

export const DefaultModifiers: Story = {
  render: () => (
    <>
      <Button tone="muted">Save draft</Button>
      <Button size="consent">Allow</Button>
      <Button strongBorder>Strong border</Button>
      <Button accentBorder>Accent border</Button>
    </>
  ),
  play: async ({ canvasElement, step }) => {
    for (const [name, style] of modifiers) {
      await step(name, async () => {
        const button = within(canvasElement).getByRole('button', { name });
        await expect(button).toBeVisible();
        await expect(button).toHaveStyle(style);
      });
    }
  },
};

export const UnavailableEmphasis: Story = {
  render: () => (
    <>
      <Button emphasis="primary" disabled>
        Check progress
      </Button>
      <Button emphasis="quiet" aria-disabled>
        Clear filters
      </Button>
      <Button variant="retry" aria-disabled>
        Try again
      </Button>
    </>
  ),
  play: async ({ canvasElement, id, step }) => {
    const canvas = within(canvasElement);
    /* Calm, not hatched (owner, 2026-11-24): the muted fill, a solid outline and muted ink, still a button. */
    const expectCalm = async (button: HTMLElement) => {
      const style = getComputedStyle(button);
      await expect(style.backgroundImage).toBe('none');
      await expect(style.borderTopStyle).toBe('solid');
      await expect(style.borderTopColor).toBe('rgb(123, 135, 148)');
      await expect(style.backgroundColor).toBe('rgb(238, 241, 244)');
      await expect(style.color).toBe('rgb(92, 105, 118)');
      await expect(contrastOf(rgbOf(style.color), rgbOf(style.backgroundColor))).toBeGreaterThan(
        4.5,
      );
      await expect(
        contrastOf(rgbOf(style.borderTopColor), rgbOf(style.backgroundColor)),
      ).toBeGreaterThan(3);
    };
    await step('Check progress', async () => {
      const button = canvas.getByRole('button', { name: 'Check progress' });
      await expect(button).toBeDisabled();
      await expectCalm(button);
      await auditState(id);
    });
    await step('Clear filters', async () => {
      const button = canvas.getByRole('button', { name: 'Clear filters' });
      await expect(button).toHaveAttribute('aria-disabled', 'true');
      await expectCalm(button);
      button.focus();
      await expect(button).toHaveFocus();
      await auditState(id);
    });
    await step('Try again', async () => {
      await expect(canvas.getByRole('button', { name: 'Try again' })).toBeVisible();
      await auditState(id);
    });
  },
};

function SessionActionsExample() {
  const [steering, setSteering] = useState(false);
  return (
    <section aria-label="Session actions">
      <p>
        <Button emphasis="primary">Check progress again</Button> Uses AI
      </p>
      <p>
        <Button
          emphasis="secondary"
          aria-expanded={steering}
          onClick={() => setSteering(!steering)}
        >
          Steer back
        </Button>{' '}
        <Button emphasis="quiet">Update my goal instead</Button>{' '}
        <Button emphasis="quiet">This reading looks wrong</Button>
      </p>
      {steering && <Button emphasis="secondary">Copy message</Button>}
    </section>
  );
}

export const SessionActions: Story = {
  render: () => <SessionActionsExample />,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await userEvent.click(canvas.getByRole('button', { name: 'Steer back' }));
    await expect(canvas.getByText('Uses AI')).toBeVisible();
    const filled = canvas
      .getAllByRole('button')
      .filter((button) => getComputedStyle(button).backgroundColor === 'rgb(47, 125, 91)');
    await expect(filled).toEqual([canvas.getByRole('button', { name: 'Check progress again' })]);
    await expect(canvas.getByRole('button', { name: 'Copy message' })).toBeVisible();
  },
};
const filled = { backgroundColor: 'rgb(47, 125, 91)', color: 'rgb(255, 255, 255)' };
const variants = [
  ['default', 'Button default'],
  ['retry', 'Button retry'],
  ['answer', 'Button answer'],
  ['primary', 'Check progress'],
  ['quiet', 'Button quiet'],
  ['bare', 'Button bare'],
  ['window', 'Button window'],
  ['menu', 'Button menu'],
  ['context-add', 'Button context-add'],
  ['native', 'Button native'],
  ['filter-chip', 'Project: compass'],
  ['copy', 'Button copy'],
  ['terminal', 'Button terminal'],
] as const;

export const Variants: Story = {
  render: () => (
    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
      {variants.map(([variant, label]) => (
        <Button
          key={variant}
          variant={variant}
          aria-label={variant === 'filter-chip' ? 'Remove Project: compass' : undefined}
        >
          {label}
        </Button>
      ))}
    </div>
  ),
  play: async ({ canvasElement, id, step }) => {
    for (const [variant, label] of variants) {
      await step(variant, async () => {
        const name = variant === 'filter-chip' ? 'Remove Project: compass' : label;
        const node = within(canvasElement).getByRole('button', { name });
        await expect(node).toBeVisible();
        await expect(node).toHaveTextContent(label);
        if (variant === 'primary') await expect(node).toHaveStyle(filled);
        await expect(node.getBoundingClientRect().height).toBeGreaterThanOrEqual(44);
        await userEvent.hover(node);
        node.focus();
        await expect(node).toHaveFocus();
        await auditState(id);
      });
    }
  },
};
export const Disabled: Story = {
  args: { disabled: true, children: 'Unavailable action' },
  play: async ({ canvasElement }) => {
    await expect(
      within(canvasElement).getByRole('button', { name: 'Unavailable action' }),
    ).toBeDisabled();
  },
};
export const Long: Story = {
  args: { children: 'Save the long intent that explains every expected outcome to the reader' },
  play: async ({ canvasElement }) => {
    await expect(within(canvasElement).getByRole('button')).toBeVisible();
  },
};
export const Pending: Story = {
  render: () => <PendingExample />,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const button = canvas.getByRole('button', { name: 'Save' });
    const { width } = await settledRect(button);
    await userEvent.click(button);
    await expect(button).toHaveAccessibleName('Saving…');
    await expect(button).toHaveAttribute('aria-busy', 'true');
    await expect(button).toHaveAttribute('aria-disabled', 'true');
    await expect(button).toHaveStyle({
      backgroundColor: 'rgb(47, 125, 91)',
      color: 'rgb(255, 255, 255)',
    });
    await expect(button).toHaveFocus();
    await expect((await settledRect(button)).width).toBe(width);
    await userEvent.keyboard('{Enter} ');
    await userEvent.click(button);
    await expect(canvas.getByRole('status')).toHaveTextContent('1 request');
  },
};
function PendingExample() {
  const [requests, setRequests] = useState(0);
  return (
    <>
      <Button
        variant="primary"
        reserve="Saving the intent…"
        busyLabel="Saving…"
        aria-busy={requests > 0}
        onClick={() => setRequests(requests + 1)}
      >
        Save
      </Button>
      <output role="status">{requests} request</output>
    </>
  );
}
const copyStates = ['copied', 'failed'] as const;

export const CopyStates: Story = {
  render: () => (
    <>
      {copyStates.map((state) => (
        <Button key={state} variant="copy" data-copy-state={state}>
          {state}
        </Button>
      ))}
    </>
  ),
  play: async ({ canvasElement, step }) => {
    for (const state of copyStates) {
      await step(state, async () => {
        await expect(within(canvasElement).getByRole('button', { name: state })).toBeVisible();
      });
    }
  },
};

const raiseStates = ['sending', 'sent', 'declined', 'failed', 'throttled', 'stale'] as const;

/* Every state a raise button can be in, and the two filled and unfilled weights of it. Kept under
   `Raise` so the first-layer exemption of these labels still applies. */
export const Raise: Story = {
  render: () => (
    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
      <Button variant="raise">Button raise</Button>
      <Button variant="raise-primary">Button raise-primary</Button>
      {raiseStates.map((state) => (
        <Button
          key={state}
          variant="raise"
          data-raise-state={state}
          aria-busy={state === 'sending'}
        >
          RAISE {state}
        </Button>
      ))}
      <Button variant="raise-primary" data-raise-state="declined">
        Primary RAISE declined
      </Button>
    </div>
  ),
  play: async ({ canvasElement, id, step }) => {
    const canvas = within(canvasElement);
    for (const name of ['Button raise', 'Button raise-primary']) {
      await step(name, async () => {
        const node = canvas.getByRole('button', { name });
        await expect(node).toBeVisible();
        if (name === 'Button raise-primary') await expect(node).toHaveStyle(filled);
        await expect(node.getBoundingClientRect().height).toBeGreaterThanOrEqual(44);
        await userEvent.hover(node);
        node.focus();
        await expect(node).toHaveFocus();
        await auditState(id);
      });
    }
    for (const state of raiseStates) {
      await step(state, async () => {
        await expect(canvas.getByRole('button', { name: `RAISE ${state}` })).toBeVisible();
        await auditState(id);
      });
    }
    await step('declined, filled', async () => {
      await expect(canvas.getByRole('button', { name: 'Primary RAISE declined' })).toHaveStyle({
        backgroundColor: 'rgb(238, 241, 244)',
        color: 'rgb(82, 96, 109)',
      });
      await auditState(id);
    });
  },
};
