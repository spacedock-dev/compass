import type { Row } from '../observed';
import { sessionAge } from './age';

export function SessionAge({
  session,
  generated,
}: {
  readonly session: Row;
  readonly generated: number | null;
}) {
  const age = sessionAge(session, generated);
  if (!age) return null;
  const { at, duration } = age;
  const title = `${age.fromStart ? 'Started' : 'From the first message in the record'}: ${new Date(at * 1000).toLocaleString()}`;
  return (
    <>
      {' '}
      · <span data-session-age title={title}>{`Started about ${duration} ago`}</span>
    </>
  );
}
