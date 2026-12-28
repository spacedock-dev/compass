import { nextNumber } from '../api/bootstrap';
import { durationSince, type Row } from '../observed';

/* When the age line is drawn: the stamp it counts from, and how long ago that was. */
export function sessionAge(session: Row, generated: number | null) {
  const started = nextNumber(session['started_at']);
  const first = nextNumber(session['first_prompt_at']);
  const at = started !== null && started > 0 ? started : first;
  const duration = durationSince(generated, at);
  return duration === null || at === null
    ? null
    : { at, duration, fromStart: started !== null && started > 0 };
}
