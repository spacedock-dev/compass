import type { Meta, StoryObj } from '@storybook/react-vite';
import { expect, fn, userEvent, waitFor, within } from 'storybook/test';
import { EXPLANATIONS, GLOSSARY, SESSION_ROW_WORDS } from '../src/language/glossary';
import { HeaderExample } from './Header.stories';
import { atPageWidth } from './PageFit';

const meta = {
  title: 'Help',
  component: HeaderExample,
  args: { fragment: '#n=help' },
  parameters: { layout: 'fullscreen' },
} satisfies Meta<typeof HeaderExample>;
export default meta;
type Story = StoryObj<typeof meta>;

export const Guide: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(canvas.getByRole('heading', { level: 1 })).toHaveTextContent('How Compass works');
    const nav = within(canvas.getByRole('navigation', { name: 'Primary' }));
    await expect(nav.getAllByRole('link').at(-1)).toBe(
      nav.getByRole('link', { name: 'Help', current: 'page' }),
    );
    const legend = within(canvas.getByRole('list', { name: 'Session icons' }));
    const words = SESSION_ROW_WORDS;
    const rows = legend.getAllByRole('listitem');
    await expect(rows.map((row) => row.querySelector('strong')?.textContent)).toEqual([
      words.working,
      words.waitingOnYou,
      words.quiet,
      words.ended,
      words.stateNotKnown,
      words.worthALook,
    ]);
    await expect(rows[2]?.querySelector('[data-icon="quiet"]')).toBeVisible();
    await expect(rows[2]).toHaveTextContent(
      'The agent finished its turn and is waiting for your next message.',
    );
    await expect(rows[3]).toHaveTextContent('The session reported that it ended.');
    await expect(rows[4]?.querySelector('[data-icon="state-not-known"]')).toBeVisible();
    // The neutral tile: quiet ink on the page ground, as on a Sessions row.
    await expect(rows[4]?.querySelector('.help-icon')).toHaveStyle({
      backgroundColor: 'rgb(244, 246, 248)',
      color: 'rgb(82, 96, 109)',
    });
    await expect(rows[4]).toHaveTextContent(
      'The agent reports it is idle, but Compass saw no finished turn, so it cannot say whether it is quiet or stopped.',
    );
    const progress = within(canvas.getByRole('region', { name: 'Goals and progress checks' }));
    await expect(
      progress.getByText(/On Sessions, a saved check can show Slightly off course or Off course/),
    ).toHaveTextContent('while its evidence still matches. Use Filters to find those rows.');
    for (const word of [
      GLOSSARY.onTrack.plain,
      words.slightlyOffCourse,
      words.offCourse,
      words.wayOffCourse,
    ])
      await expect(progress.getByText(word, { exact: true })).toBeVisible();
    await expect(
      progress.getByText('No departure found in what Compass read', { exact: true }),
    ).toBeVisible();
    for (const [word, explanation] of [
      [
        words.noGoalYet,
        'Open the session and add a goal there to give Compass something to read against.',
      ],
      [words.notCheckedYet, 'Check progress to ask Compass to read the record against the goal.'],
      [words.tooEarlyToTell, 'The session has recorded too little for a reading.'],
      [
        words.cantTell,
        'What Compass read found no departure and gives too little evidence to say the goal was met.',
      ],
      [words.goalTooVague, 'Say what should be true when the work is done.'],
      [words.outOfDate, 'The earlier reading no longer describes the evidence Compass can use.'],
    ]) {
      const term = progress.getByText(word ?? '', { exact: true });
      await expect(term).toBeVisible();
      await expect(term.parentElement?.querySelector('svg')).toBeNull();
      await expect(term.nextElementSibling?.textContent).toBe(explanation);
    }
    for (const question of [
      'What gets sent to an AI, and where?',
      'Which agents can Compass see?',
      'Why are some sessions in an Unnamed folder?',
      EXPLANATIONS.aiAllowance,
    ])
      await userEvent.click(canvas.getByRole('button', { name: question }));
    // Links inside the page stay in the page; the guide and reference links each sit in a card's
    // "More on" list (CardLinksOnMain asserts those).
    for (const link of canvas.getAllByRole('link'))
      if (!link.closest('[aria-label^="More on"]'))
        await expect(link.getAttribute('href')).toMatch(/^#n=/);
  },
};

export const SupportedAgents: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await userEvent.click(canvas.getByRole('button', { name: 'Which agents can Compass see?' }));
    await waitFor(() =>
      expect(
        canvas.getByText(
          'Antigravity CLI, Claude Code, Codex, GitHub Copilot CLI, Cursor CLI, Factory Droid, Gemini CLI, Goose, OpenCode, Pi.',
          { exact: true },
        ),
      ).toBeVisible(),
    );
    await expect(
      within(canvas.getByRole('region', { name: 'Common questions' })).getByRole('link', {
        name: /^Needs you$/,
      }),
    ).toBeVisible();
  },
};

const PLAN_ANSWER =
  'Work map shows your goals, the items that serve each one, and what is waiting on you.';

export const PlanQuestion: Story = {
  args: { plan: { state: 'refused', reason: 'malformed settings' } },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await waitFor(() =>
      expect(
        within(canvas.getByRole('navigation', { name: 'Primary' })).getByRole('link', {
          name: 'Work map',
        }),
      ).toBeVisible(),
    );
    await userEvent.click(canvas.getByRole('button', { name: 'What is the Work map?' }));
    const answer = await waitFor(() => {
      const found = canvas.getByText(PLAN_ANSWER, { exact: false });
      expect(found).toBeVisible();
      return found;
    });
    await expect(answer).toHaveTextContent(
      `${PLAN_ANSWER} Open Work map to see it or to set it up.`,
    );
    await expect(within(answer).getByRole('link', { name: 'Work map' })).toHaveAttribute(
      'href',
      '#n=plan',
    );
    await expect(answer).not.toHaveTextContent('not available');
  },
};

export const PlanQuestionWithoutPlan: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await userEvent.click(canvas.getByRole('button', { name: 'What is the Work map?' }));
    const answer = await waitFor(() => {
      const found = canvas.getByText(PLAN_ANSWER, { exact: false });
      expect(found).toBeVisible();
      return found;
    });
    await expect(answer).toHaveTextContent(
      `${PLAN_ANSWER} Work map is not available on this board right now.`,
    );
    await expect(within(answer).queryByRole('link')).toBeNull();
  },
};

export const GoalExplainer: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const explanation = /Give the goal and, if useful/;
    await expect(canvas.queryByText(explanation)).toBeNull();
    await userEvent.click(canvas.getByRole('link', { name: EXPLANATIONS.goals }));
    await expect(await canvas.findByText(explanation)).toBeVisible();
    await expect(canvas.getAllByText(explanation)).toHaveLength(1);
    const crumb = within(canvas.getByRole('navigation', { name: 'Breadcrumb' }));
    await expect(crumb.getByRole('link', { name: 'Help' })).toHaveAttribute('href', '#n=help');
    await userEvent.click(crumb.getByRole('link', { name: 'Help' }));
    await expect(await canvas.findByRole('heading', { name: 'How Compass works' })).toBeVisible();
  },
};

const DOCS = 'https://github.com/spacedock-dev/compass/blob';
const CARD_LINKS = [
  [
    'What the icons mean',
    'More on icons',
    [
      ['What each state means', 'compass/skills/compass/reference/dashboard.md#session-states'],
      [
        'Every word on the board',
        'compass/skills/compass/reference/dashboard.md#words-on-the-board',
      ],
    ],
  ],
  [
    'Goals and progress checks',
    'More on goals',
    [
      [
        'How goals and progress checks work',
        'compass/skills/compass/reference/intent-and-drift.md#goals-and-progress-checks',
      ],
      ['Set up progress checks', 'docs/how-to/12-check-progress.md'],
    ],
  ],
  [
    'Common questions',
    'More on common questions',
    [
      ['Set up Work map', 'docs/how-to/17-work-map.md'],
      ['Fix a problem', 'docs/how-to/26-troubleshooting.md'],
    ],
  ],
] as const;

async function expectCardLinks(canvasElement: HTMLElement, ref: string) {
  const canvas = within(canvasElement);
  for (const [card, list, links] of CARD_LINKS) {
    const region = canvas.getByRole('region', { name: card });
    const row = await within(region).findByRole('list', { name: list });
    await waitFor(() => {
      expect(
        within(row)
          .getAllByRole('link')
          .map((link) => link.textContent),
      ).toEqual(links.map(([text]) => text));
      for (const [text, path] of links)
        expect(within(row).getByRole('link', { name: text })).toHaveAttribute(
          'href',
          `${DOCS}/${ref}/${path}`,
        );
    });
    for (const link of within(row).getAllByRole('link')) {
      await expect(link).toHaveAttribute('target', '_blank');
      await expect(link).toHaveAttribute('rel', 'noopener noreferrer');
      await expect(link.getAttribute('href')).not.toContain('SKILL.md');
    }
  }
}

export const CardLinksOnMain: Story = {
  play: async ({ canvasElement }) => {
    await expectCardLinks(canvasElement, 'main');
  },
};

export const CardLinksPinnedToVersion: Story = {
  args: { version: '3.6.0' },
  play: async ({ canvasElement }) => {
    await expectCardLinks(canvasElement, 'v3.6.0');
  },
};

export const CardLinksAskTheServerOnce: Story = {
  args: { version: '3.6.0', onHealth: fn() },
  play: async ({ canvasElement, args }) => {
    await expectCardLinks(canvasElement, 'v3.6.0');
    await expect(args.onHealth).toHaveBeenCalledTimes(1);
  },
};

export const CardLinksIgnoreAnUnreleasedVersion: Story = {
  args: { version: 'not-a-release' },
  play: async ({ canvasElement }) => {
    await expectCardLinks(canvasElement, 'main');
  },
};

function fit(width: number): Story {
  return {
    play: async ({ canvasElement }) => {
      await atPageWidth(width, async () => {
        await expect(within(canvasElement).getByRole('heading', { level: 1 })).toBeVisible();
      });
    },
  };
}

export const Fits390 = fit(390);
export const Fits375 = fit(375);
export const Fits320 = fit(320);

export const ReadingWidth: Story = {
  play: async ({ canvasElement }) => {
    await atPageWidth(1280, async () => {
      const heading = within(canvasElement).getByRole('heading', { name: 'How Compass works' });
      const page = heading.closest('[data-next-view-body="help"]');
      await expect(page?.getBoundingClientRect().width).toBe(920);
    });
  },
};
