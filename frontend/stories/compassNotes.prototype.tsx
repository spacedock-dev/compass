import { useId } from 'react';
import { Alert } from '../src/ui/alert';
import { Button } from '../src/ui/button';
import { Card } from '../src/ui/card';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '../src/ui/collapsible';
import { Switch } from '../src/ui/switch';

/* A prototype for the owner to approve. It lives beside its story, and nothing on the page imports it,
   until the wording and the shape are settled. */

export interface SentNote {
  readonly id: string;
  readonly sentAt: string;
  readonly goal: string;
  readonly text: string;
}

export interface CompassNotesProps {
  readonly on: boolean;
  readonly limit: number;
  readonly notes: readonly SentNote[];
  /** The saved goal's lines; empty when nothing is saved. */
  readonly lines: readonly string[];
  /** The opening prompt, offered as a goal and never used until the person saves it. */
  readonly draft?: string;
  /** Why Compass would stay quiet although notes are on. */
  readonly waiting?: 'later-message' | 'paused';
  readonly onChange: (next: boolean) => void;
  readonly onSaveGoal: () => void;
  readonly onReviewMessage: () => void;
}

function status({ on, limit, notes, lines, waiting }: CompassNotesProps): string {
  if (!lines.length) return 'Save a goal first. Compass only asks about words you saved.';
  if (!on) return 'Off. Compass does not write into this session.';
  if (waiting === 'paused') return 'On, but all AI use is paused, so Compass stays quiet.';
  if (waiting === 'later-message')
    return 'On, but you wrote to the agent after saving this goal. Compass stays quiet until you say whether the goal changed.';
  if (notes.length >= limit) return `On, but Compass has sent all ${String(limit)} notes.`;
  return 'On. Compass asks once for each goal, when the agent looks about to finish.';
}

export function CompassNotes(props: CompassNotesProps) {
  const { on, limit, notes, lines, draft, waiting, onChange, onSaveGoal, onReviewMessage } = props;
  const id = useId();
  const ready = lines.length > 0;
  return (
    <Card as="section" aria-labelledby={`${id}-title`} className="flex flex-col gap-4">
      <div className="flex items-start justify-between gap-4">
        <div className="flex min-w-0 flex-col gap-1">
          <h2 id={`${id}-title`} className="m-0 text-value font-semibold">
            Ask the agent about your goal
          </h2>
          <p id={`${id}-status`} role="status" className="m-0 text-body text-muted-foreground">
            {status(props)}
          </p>
        </div>
        <Switch
          aria-labelledby={`${id}-title`}
          aria-describedby={`${id}-status`}
          checked={on}
          disabled={!ready && !on}
          onCheckedChange={onChange}
        />
      </div>

      {waiting === 'later-message' && on ? (
        <Button type="button" className="self-start" onClick={onReviewMessage}>
          Review your later message
        </Button>
      ) : null}

      {ready ? (
        <div className="flex flex-col gap-2">
          <p className="m-0 text-body">
            Compass sends the agent a short note with these lines from your goal. It asks which are
            done and what shows it. The note says it comes from Compass, not from you.
          </p>
          <ol className="m-0 flex flex-col gap-1 pl-6 text-body">
            {lines.map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ol>
        </div>
      ) : (
        <Alert variant="notice">
          <div className="flex flex-col items-start gap-3">
            {draft ? (
              <>
                <span>Is this still your goal?</span>
                <q>{draft}</q>
              </>
            ) : (
              <span>Compass found no goal for this session.</span>
            )}
            <Button type="button" onClick={onSaveGoal}>
              {draft ? 'Review and save this goal' : 'Write a goal'}
            </Button>
          </div>
        </Alert>
      )}

      <div className="flex flex-col gap-2 border-0 border-t border-solid border-[var(--rule)] pt-4">
        <h3 className="m-0 text-body font-semibold">
          Notes sent: {notes.length} of {limit}
        </h3>
        {notes.length === 0 ? (
          <p className="m-0 text-body text-muted-foreground">
            None yet. Every note Compass sends will be listed here, word for word.
          </p>
        ) : (
          <ul className="m-0 flex list-none flex-col gap-2 p-0">
            {notes.map((note) => (
              <li key={note.id}>
                <Collapsible>
                  <CollapsibleTrigger className="flex min-h-[44px] w-full items-center justify-between gap-2 border-0 bg-transparent p-0 text-start text-body text-foreground font-[family-name:var(--sans)]">
                    <span className="min-w-0">
                      {note.sentAt} · {note.goal}
                    </span>
                  </CollapsibleTrigger>
                  <CollapsibleContent>
                    <p className="m-0 whitespace-pre-wrap rounded-card bg-muted p-4 text-body">
                      {note.text}
                    </p>
                  </CollapsibleContent>
                </Collapsible>
              </li>
            ))}
          </ul>
        )}
      </div>
    </Card>
  );
}
