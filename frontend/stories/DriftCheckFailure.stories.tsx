import type { Meta, StoryObj } from '@storybook/react-vite';
import { expect, within } from 'storybook/test';
import {
  CANCELLED_DIAGNOSTIC,
  CANCELLED_SENTENCE,
  CONTEXT_LIMIT_DIAGNOSTIC,
  CONTEXT_LIMIT_SIZED_SENTENCE,
  HTTP_STATUS_DIAGNOSTIC,
  LEARNED_SIZING_DIAGNOSTIC,
  REFUSED_SIZED_DIAGNOSTIC,
  SIZED_DIAGNOSTIC,
  UNRECOGNISED_DIAGNOSTIC,
} from '../test/readingDiagnostic';
import { DriftScenario, readingScenario } from './drift.scenario';
import { openSessionTechnicalTab } from './sessionTechnical';

/* The closed copy of a failed Claude Code call, under Show technical details, and the plain
   sentence saying checks read less until the Prompt size limit changes. No word of Claude Code's
   output is ever shown. */
const meta = { title: 'Drift/Why the last check failed', component: DriftScenario } satisfies Meta<
  typeof DriftScenario
>;
export default meta;
type Story = StoryObj<typeof meta>;

const NO_WORDS =
  "Compass keeps none of Claude Code's own words, because they can repeat what was sent.";
const ACTIVE_SIZING =
  "When you use Check progress with Claude Code, its prompt will be at most 279,069 bytes until you change the Prompt size limit. The current limit is 524,288 bytes, and an earlier check went over Claude Code's limit of 200,000 tokens.";

export const ContextLimitWithReportedSize: Story = {
  args: {
    scenario: {
      reading: readingScenario([]),
      session: {
        annotation_reading_diagnostic: CONTEXT_LIMIT_DIAGNOSTIC,
        annotation_reading_withheld: CONTEXT_LIMIT_SIZED_SENTENCE,
        annotation_reading_withheld_at: 1100,
      },
    },
  },
  play: async ({ canvasElement }) => {
    const progress = within(
      await within(canvasElement).findByRole('region', { name: 'Is it on track?' }),
    );
    await expect(
      await progress.findByText(CONTEXT_LIMIT_SIZED_SENTENCE, { exact: false }),
    ).toBeVisible();
    await expect(
      progress.getByText(
        /Until you change the Prompt size limit, checks will read less of the session\.$/,
      ),
    ).toBeVisible();
    const evidence = await openSessionTechnicalTab('Evidence', canvasElement);
    await expect(await evidence.findByText('Why the last check failed')).toBeVisible();
    await expect(
      evidence.getByText(
        'Claude Code estimated this check at about 215,000 tokens; its limit is 200,000.',
      ),
    ).toBeVisible();
    await expect(evidence.getByText('context-limit')).toBeVisible();
    await expect(
      evidence.getByText(
        'Claude Code exited with code 1. Compass read these details from its standard output.',
      ),
    ).toBeVisible();
    await expect(evidence.getByText(NO_WORDS)).toBeVisible();
  },
};

export const HttpStatusFailure: Story = {
  args: {
    scenario: {
      reading: readingScenario([]),
      session: { annotation_reading_diagnostic: HTTP_STATUS_DIAGNOSTIC },
    },
  },
  play: async ({ canvasElement }) => {
    const evidence = await openSessionTechnicalTab('Evidence', canvasElement);
    await expect(
      await evidence.findByText('Claude Code reported HTTP status 529 from the server it called.'),
    ).toBeVisible();
    await expect(evidence.queryByText(/Recognised message/)).toBeNull();
    await expect(evidence.getByText(NO_WORDS)).toBeVisible();
  },
};

export const FailureWithNoClosedDetails: Story = {
  args: {
    scenario: {
      reading: readingScenario([]),
      session: { annotation_reading_diagnostic: UNRECOGNISED_DIAGNOSTIC },
    },
  },
  play: async ({ canvasElement }) => {
    const evidence = await openSessionTechnicalTab('Evidence', canvasElement);
    await expect(await evidence.findByText('Why the last check failed')).toBeVisible();
    await expect(
      evidence.getByText(
        'Claude Code exited with code 1. Nothing it printed matched a message Compass recognises, so there are no other details.',
      ),
    ).toBeVisible();
    await expect(evidence.queryByText(/HTTP status/)).toBeNull();
  },
};

/* A reader can still see the budget the last check used after changing the setting. */
export const NextCheckReadLess: Story = {
  args: {
    scenario: {
      reading: readingScenario([]),
      session: { annotation_reading_diagnostic: SIZED_DIAGNOSTIC },
    },
  },
  play: async ({ canvasElement }) => {
    const evidence = await openSessionTechnicalTab('Evidence', canvasElement);
    await expect(
      await evidence.findByText(
        "This check read at most 279,069 bytes of the session. The Prompt size limit at the time was 524,288 bytes, and an earlier check went over Claude Code's limit of 200,000 tokens.",
      ),
    ).toBeVisible();
    await expect(evidence.queryByText(/When you use Check progress/)).toBeNull();
    await expect(evidence.queryByText('Why the last check failed')).toBeNull();
  },
};

export const AReaderSeesWhyThisCheckReadLess: Story = {
  args: {
    scenario: {
      reading: readingScenario([]),
      session: {
        annotation_reading_diagnostic: LEARNED_SIZING_DIAGNOSTIC,
        annotation_prompt_sizing: SIZED_DIAGNOSTIC.sizing,
      },
    },
  },
  play: async ({ canvasElement }) => {
    const evidence = await openSessionTechnicalTab('Evidence', canvasElement);
    await expect(
      evidence.getByText(
        'This check read at most 19,674 bytes of the session because Claude Code reported a limit of 151,000 tokens on 2023-11-14 22:15:00 UTC. Change the Prompt size limit to try a different size.',
      ),
    ).toBeVisible();
    await expect(evidence.getByText(ACTIVE_SIZING)).toBeVisible();
  },
};

/* A sized press refused before any call read nothing, so nothing claims it read at most N bytes. */
export const RefusedSizedPress: Story = {
  name: 'A reader sees the smaller budget after a refused check',
  args: {
    scenario: {
      reading: readingScenario([]),
      session: {
        annotation_reading_diagnostic: {
          ...REFUSED_SIZED_DIAGNOSTIC,
          cli_failure: { message: 'PRIVATE CLI OUTPUT' },
        },
        annotation_prompt_sizing: SIZED_DIAGNOSTIC.sizing,
        annotation_reading_count: 1,
      },
    },
  },
  play: async ({ canvasElement }) => {
    const evidence = await openSessionTechnicalTab('Evidence', canvasElement);
    await expect(await evidence.findByText('1 drift check requested')).toBeVisible();
    await expect(evidence.getByText(ACTIVE_SIZING)).toBeVisible();
    await expect(evidence.queryByText(/This check read/)).toBeNull();
    await expect(evidence.queryByText('Why the last check failed')).toBeNull();
    await expect(evidence.queryByText('PRIVATE CLI OUTPUT')).toBeNull();
  },
};

/* A reader who cancels sees the smaller budget when the CLI finished reporting an overflow. */
export const CancelledPress: Story = {
  args: {
    scenario: {
      reading: readingScenario([]),
      session: {
        annotation_reading_diagnostic: CANCELLED_DIAGNOSTIC,
        annotation_prompt_sizing: SIZED_DIAGNOSTIC.sizing,
        annotation_reading_withheld: CANCELLED_SENTENCE,
        annotation_reading_withheld_at: 1100,
        annotation_reading_count: 1,
      },
    },
  },
  play: async ({ canvasElement }) => {
    const progress = within(
      await within(canvasElement).findByRole('region', { name: 'Is it on track?' }),
    );
    await expect(await progress.findByText(CANCELLED_SENTENCE, { exact: false })).toBeVisible();
    const evidence = await openSessionTechnicalTab('Evidence', canvasElement);
    await expect(await evidence.findByText('1 drift check requested')).toBeVisible();
    await expect(evidence.getByText(ACTIVE_SIZING)).toBeVisible();
    await expect(evidence.queryByText('Why the last check failed')).toBeNull();
    await expect(evidence.queryByText(/Claude Code exited with code/)).toBeNull();
  },
};

export const AFailedCheckSpentAnAttempt: Story = {
  args: {
    scenario: {
      session: {
        annotation_reading_withheld:
          'The progress check failed: Claude Code returned an error. No new reading was saved. Press Check progress to try again. This check counted against your daily limit.',
        annotation_reading_withheld_at: 1100,
        annotation_reading_withheld_reason: 'claude-failed',
      },
    },
  },
  play: async ({ canvasElement }) => {
    const progress = await within(canvasElement).findByRole('region', { name: 'Is it on track?' });
    await expect(
      await within(progress).findByText(
        /Claude Code returned an error.*No new reading was saved.*This check counted against your daily limit/,
      ),
    ).toBeVisible();
  },
};
