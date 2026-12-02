import type { Meta, StoryObj } from '@storybook/react-vite';
import { expect, within } from 'storybook/test';
import {
  CANCELLED_DIAGNOSTIC,
  CANCELLED_SENTENCE,
  CONTEXT_LIMIT_DIAGNOSTIC,
  CONTEXT_LIMIT_SIZED_SENTENCE,
  HTTP_STATUS_DIAGNOSTIC,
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

/* The smaller size lasts: every check after the overflow reads it, until the setting changes. */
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
        "This check read at most 279,069 bytes of the session, less than your Prompt size limit of 524,288 bytes, because an earlier check went over Claude Code's limit of 200,000 tokens. Checks read this much until you change the Prompt size limit.",
      ),
    ).toBeVisible();
    await expect(evidence.queryByText('Why the last check failed')).toBeNull();
  },
};

/* A sized press refused before any call read nothing, so nothing claims it read at most N bytes. */
export const RefusedSizedPress: Story = {
  args: {
    scenario: {
      reading: readingScenario([]),
      session: {
        annotation_reading_diagnostic: REFUSED_SIZED_DIAGNOSTIC,
        annotation_reading_count: 1,
      },
    },
  },
  play: async ({ canvasElement }) => {
    const evidence = await openSessionTechnicalTab('Evidence', canvasElement);
    await expect(await evidence.findByText('1 drift check requested')).toBeVisible();
    await expect(evidence.queryByText(/read at most/)).toBeNull();
    await expect(evidence.queryByText('Why the last check failed')).toBeNull();
  },
};

/* A Cancel ended the press: Compass keeps no failure copy for it, so no details are shown. */
export const CancelledPress: Story = {
  args: {
    scenario: {
      reading: readingScenario([]),
      session: {
        annotation_reading_diagnostic: CANCELLED_DIAGNOSTIC,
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
    await expect(evidence.queryByText('Why the last check failed')).toBeNull();
    await expect(evidence.queryByText(/Claude Code exited with code/)).toBeNull();
  },
};
