import { AUTHORED_REASONS, type SessionReason } from '../attention/reasons';
import { GLOSSARY, SESSION_ROW_WORDS } from '../language/glossary';
import type { Row } from '../observed';
import { useShell } from '../shell/context';
import { Button } from '../ui/button';
import { Card } from '../ui/card';
import { Icon } from '../ui/icons';
import { showActivityLog } from './fullActivityKey';

/* Why "Needs you" lists this session, on the session's own page: the row's reason, its facts and one next
   step. The reasons come from the list's own selector, so the card leaves when the listing does. */
export function ReasonCard({
  reasons,
  project,
  session,
}: {
  readonly reasons: readonly SessionReason[];
  readonly project: string;
  readonly session: Row;
}) {
  const { controls } = useShell();
  if (!reasons.length) return null;
  const openLog = () => {
    showActivityLog(controls, project, session);
    document
      .querySelector('[data-next-session-full-activity]')
      ?.scrollIntoView({ block: 'start', behavior: 'instant' });
  };
  return (
    <Card
      as="section"
      variant="drift-panel"
      className="next-session-reasons grid gap-3 p-4"
      aria-labelledby="session-reasons"
    >
      <h2
        id="session-reasons"
        className="m-0 flex items-center gap-2 text-value font-semibold text-[var(--worth-a-look)]"
      >
        <Icon name="worth-a-look" />
        {SESSION_ROW_WORDS.worthALook}
      </h2>
      {reasons.map((reason, index) => (
        <div key={reason.kind} className="grid gap-1" data-next-session-reason={reason.kind}>
          <p className={`m-0 font-semibold${index ? '' : ' text-[var(--worth-a-look)]'}`}>
            {reason.label}
          </p>
          {reason.detail ? (
            <p
              className="m-0 text-body [overflow-wrap:anywhere]"
              data-authored={AUTHORED_REASONS.has(reason.kind) || undefined}
            >
              {reason.detail}
            </p>
          ) : null}
          <p className="m-0 text-body text-muted-foreground">{reason.step}</p>
          {reason.log ? (
            <Button
              type="button"
              emphasis="quiet"
              className="justify-self-start px-0"
              onClick={openLog}
            >
              {`Open ${GLOSSARY.activityLog.plain}`}
            </Button>
          ) : null}
        </div>
      ))}
    </Card>
  );
}
