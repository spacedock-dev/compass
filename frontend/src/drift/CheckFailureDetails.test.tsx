import { describe, expect, it } from 'vitest';
import { openSessionTechnicalTab } from '../../test/sessionTechnical';
import {
  CANCELLED_DIAGNOSTIC,
  CANCELLED_SENTENCE,
  CONTEXT_LIMIT_DIAGNOSTIC,
  CONTEXT_LIMIT_SIZED_SENTENCE,
  HTTP_STATUS_DIAGNOSTIC,
  REFUSED_SIZED_DIAGNOSTIC,
  SIZED_DIAGNOSTIC,
  UNRECOGNISED_DIAGNOSTIC,
} from '../../test/readingDiagnostic';
import { mountDrift, textOf } from './testing';

async function details(session: Record<string, unknown>): Promise<string> {
  const page = mountDrift({ session });
  await page.settle();
  await openSessionTechnicalTab('Evidence');
  return textOf('[data-next-check-failure]');
}

const NO_WORDS =
  "Compass keeps none of Claude Code's own words, because they can repeat what was sent.";

describe('why the last check failed, under Show technical details', () => {
  it('names the reported size and limit and the next check reading less', async () => {
    const page = mountDrift({
      session: {
        annotation_reading_diagnostic: CONTEXT_LIMIT_DIAGNOSTIC,
        annotation_reading_withheld: CONTEXT_LIMIT_SIZED_SENTENCE,
        annotation_reading_withheld_at: 1100,
      },
    });
    await page.settle();
    expect(textOf('.next-cockpit-reading-outcome')).toContain(CONTEXT_LIMIT_SIZED_SENTENCE);
    await openSessionTechnicalTab('Evidence');
    const text = textOf('[data-next-check-failure]');
    expect(text).toContain('Why the last check failed');
    expect(text).toContain(
      'Claude Code estimated this check at about 215,000 tokens; its limit is 200,000.',
    );
    expect(text).toContain('Recognised message: context-limit');
    expect(text).toContain(
      'Claude Code exited with code 1. Compass read these details from its standard output.',
    );
    expect(text).toContain(NO_WORDS);
  });

  it('names an HTTP status without any provider words', async () => {
    const text = await details({ annotation_reading_diagnostic: HTTP_STATUS_DIAGNOSTIC });
    expect(text).toContain('Claude Code reported HTTP status 529 from the server it called.');
    expect(text).not.toContain('Recognised message');
    expect(text).not.toContain('tokens');
  });

  it('says so when nothing was recognised rather than showing nothing', async () => {
    const text = await details({ annotation_reading_diagnostic: UNRECOGNISED_DIAGNOSTIC });
    expect(text).toContain(
      'Claude Code exited with code 1. Nothing it printed matched a message Compass recognises, so there are no other details.',
    );
    expect(text).toContain(NO_WORDS);
  });

  it('says a sized press read less, why, and that the size lasts until the setting changes', async () => {
    const text = await details({ annotation_reading_diagnostic: SIZED_DIAGNOSTIC });
    expect(text).toBe(
      "This check read at most 279,069 bytes of the session, less than your Prompt size limit of 524,288 bytes, because an earlier check went over Claude Code's limit of 200,000 tokens. Checks read this much until you change the Prompt size limit.",
    );
  });

  it('claims no read for a sized press that never reached the model', async () => {
    const page = mountDrift({
      session: {
        annotation_reading_diagnostic: REFUSED_SIZED_DIAGNOSTIC,
        annotation_reading_count: 1,
      },
    });
    await page.settle();
    await openSessionTechnicalTab('Evidence');
    expect(document.body.textContent).toContain('1 drift check requested');
    expect(document.querySelector('[data-next-check-failure]')).toBeNull();
    expect(document.body.textContent).not.toContain('read at most');
  });

  it('shows no failure details for a press a Cancel ended', async () => {
    const page = mountDrift({
      session: {
        annotation_reading_diagnostic: CANCELLED_DIAGNOSTIC,
        annotation_reading_withheld: CANCELLED_SENTENCE,
        annotation_reading_withheld_at: 1100,
        annotation_reading_count: 1,
      },
    });
    await page.settle();
    expect(textOf('.next-cockpit-reading-outcome')).toContain(CANCELLED_SENTENCE);
    await openSessionTechnicalTab('Evidence');
    expect(document.body.textContent).toContain('1 drift check requested');
    expect(document.querySelector('[data-next-check-failure]')).toBeNull();
    expect(document.body.textContent).not.toContain('Why the last check failed');
  });

  it('draws nothing for a record with neither, or one carrying words', async () => {
    const page = mountDrift({
      session: {
        annotation_reading_diagnostic: {
          ...CONTEXT_LIMIT_DIAGNOSTIC,
          cli_failure: { ...CONTEXT_LIMIT_DIAGNOSTIC.cli_failure, message: 'PRIVATE' },
        },
      },
    });
    await page.settle();
    await openSessionTechnicalTab('Evidence');
    expect(document.querySelector('[data-next-check-failure]')).toBeNull();
    expect(document.body.textContent).not.toContain('PRIVATE');
  });
});
