import { allowanceText, capacityPreview } from '../api/promptCapacity';
import type { Row } from '../observed';

const tokenCount = new Intl.NumberFormat('en-US');

function learnedLimitText(value: unknown): string | null {
  if (!value || typeof value !== 'object') return null;
  const { limit_tokens: limit, learned_at: at } = value as Record<string, unknown>;
  if (
    typeof limit !== 'number' ||
    !Number.isInteger(limit) ||
    limit < 1 ||
    limit > 999_999_999 ||
    typeof at !== 'number' ||
    !Number.isInteger(at) ||
    at < 1 ||
    at > 253_402_300_799
  )
    return null;
  const when = new Date(at * 1000).toISOString().slice(0, 19).replace('T', ' ');
  return `Learned context limit: ${tokenCount.format(limit)} tokens (reported by Claude Code on ${when} UTC).`;
}

/** The current route preview describes the next press, never a stored assessment. */
export function ReadingAllowance({ route }: { readonly route: Row | null }) {
  const preview = capacityPreview(route?.['capacity']);
  const learned = preview ? learnedLimitText(route?.['learned_context']) : null;
  return (
    <div data-next-reading-allowance className="next-cockpit-reading-why">
      <p className="m-0">
        <strong>Next Analyze prompt: </strong>
        {allowanceText(preview)}
      </p>
      {preview?.reason === 'estimated' ? (
        <>
          <p className="m-0">
            These estimates do not confirm model availability or that a prompt will fit. An
            assembled prompt above this allowance is refused before a model call; it is not
            automatically shortened.
          </p>
          {preview.window_source === 'unknown' ? (
            <p className="m-0">Conservative estimate; this route’s context window is unknown.</p>
          ) : null}
        </>
      ) : null}
      {learned ? <p className="m-0">{learned}</p> : null}
    </div>
  );
}
