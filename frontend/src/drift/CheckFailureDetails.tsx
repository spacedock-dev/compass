import { cliFailure, modelInvoked, promptSizing } from '../api/readingDiagnostic';
import { GLOSSARY } from '../language/glossary';
import { useDrift } from './context';
import { CHECK_FAILURE } from './sentences';

/* The last progress check's closed failure copy and its sizing, beside the check's outcome in the
   Evidence tab. Absent when the stored record has neither; a failure with nothing recognised says so
   rather than showing an empty section. The sizing is said only of a press that reached the model:
   one refused or stopped before any call read nothing. */
export function CheckFailureDetails() {
  const { model } = useDrift();
  const diagnostic = model.session['annotation_reading_diagnostic'];
  const failure = cliFailure(diagnostic);
  const sizing = modelInvoked(diagnostic) ? promptSizing(diagnostic) : null;
  if (!failure && !sizing) return null;
  return (
    <section className="flex flex-col gap-1" data-next-check-failure="">
      {sizing ? (
        <p className="next-cockpit-reading-why" data-next-check-sizing="">
          {CHECK_FAILURE.sized(
            sizing.sized_prompt_bytes,
            sizing.configured_prompt_bytes,
            sizing.reported_limit,
          )}
        </p>
      ) : null}
      {failure ? (
        <>
          <h3 className="m-0 text-body font-semibold">{GLOSSARY.lastCheckFailed.plain}</h3>
          {failure.reported_tokens !== null && failure.reported_limit !== null ? (
            <p className="next-cockpit-reading-why">
              {CHECK_FAILURE.reported(failure.reported_tokens, failure.reported_limit)}
            </p>
          ) : null}
          {failure.api_status !== null ? (
            <p className="next-cockpit-reading-why">{CHECK_FAILURE.status(failure.api_status)}</p>
          ) : null}
          {failure.reason !== 'unknown' ? (
            <p className="next-cockpit-reading-why">
              {CHECK_FAILURE.recognised} <code>{failure.reason}</code>
            </p>
          ) : null}
          <p className="next-cockpit-reading-why">
            {CHECK_FAILURE.exit(failure.returncode, failure.source)}
          </p>
          <p className="next-cockpit-reading-job-note">{CHECK_FAILURE.noWords}</p>
        </>
      ) : null}
    </section>
  );
}
