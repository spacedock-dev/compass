import { AUTHORED_REASONS, type SessionReason } from '../attention/reasons';
import { useDrift } from '../drift/context';
import { workList } from '../drift/workList';
import { GLOSSARY, SESSION_ROW_WORDS } from '../language/glossary';
import type { Row } from '../observed';
import { useShell } from '../shell/context';
import { Button } from '../ui/button';
import { Card } from '../ui/card';
import { Icon } from '../ui/icons';
import { goToActivityLog } from './fullActivityKey';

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
  const { model } = useDrift();
  if (!reasons.length) return null;
  // The rows the Activity log would draw now, so the card never sends the reader to a log without them.
  const rows = reasons.some((reason) => reason.log)
    ? workList({
        session: model.session,
        payload: model.payload,
        source: model.source,
        annotation: model.annotation,
        draft: model.draft,
        cited: model.cited,
        generated: model.generated,
      }).rows
    : [];
  const holds = {
    entry: rows.length > 0,
    failure: rows.some(({ head }) => 'check' in head && head.check?.result === 'failed'),
  };
  const openLog = () => goToActivityLog(controls, project, session);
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
      {reasons.map((reason, index) => {
        const log = reason.log && holds[reason.log.needs] ? reason.log : null;
        return (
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
            <p className="m-0 text-body text-muted-foreground">{log?.step ?? reason.step}</p>
            {log ? (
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
        );
      })}
    </Card>
  );
}
