import type { Meta, StoryObj } from '@storybook/react-vite';
import { expect, within } from 'storybook/test';
import {
  CONTEXT_LIMIT_DIAGNOSTIC,
  CONTEXT_LIMIT_SIZED_SENTENCE,
  HTTP_STATUS_DIAGNOSTIC,
  SIZED_DIAGNOSTIC,
  UNRECOGNISED_DIAGNOSTIC,
} from '../test/readingDiagnostic';
import { DriftScenario, readingScenario } from './drift.scenario';
import { openSessionTechnicalTab } from './sessionTechnical';

/* The closed copy of a failed Claude Code call, under Show technical details, and the plain
   sentence that promises a smaller next check. No word of Claude Code's output is ever shown. */
const meta = { title: 'Drift/Why the last check failed', component: DriftScenario } satisfies Meta<
  typeof DriftScenario
>;
export default meta;
type Story = StoryObj<typeof meta>;

const NO_WORDS =
  "Compass keeps none of Claude Code's own words, because they can repeat what was sent.";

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
      progress.getByText(/The next check will read less of the session\.$/),
    ).toBeVisible();
    const evidence = await openSessionTechnicalTab('Evidence', canvasElement);
    await expect(await evidence.findByText('Why the last check failed')).toBeVisible();
    await expect(
      evidence.getByText(
        'Claude Code said this check was about 215,000 tokens, over its limit of 200,000.',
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
      await evidence.findByText('Claude Code reported HTTP status 529 from the model provider.'),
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
        "This check read at most 279,069 bytes of the session, less than your Prompt size limit of 524,288 bytes, because the check before it went over Claude Code's limit of 200,000 tokens.",
      ),
    ).toBeVisible();
    await expect(evidence.queryByText('Why the last check failed')).toBeNull();
  },
};
