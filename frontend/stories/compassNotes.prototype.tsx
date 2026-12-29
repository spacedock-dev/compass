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
  /** The first part of the note's ID, which the note itself also carries. */
  readonly shortId: string;
  readonly goal: string;
  readonly text: string;
  /** "received" only once Compass finds the note in the session's own record. */
  readonly state: 'sent' | 'received';
  /** The agent's own answer for each line, once it stopped; never something Compass checked. */
  readonly answers?: readonly {
    readonly line: string;
    readonly says: 'done' | 'open' | 'changed' | 'unsaid';
  }[];
}

export type TurnedOffBy = 'goal-used' | 'too-soon' | 'session-limit' | 'machine-limit';

export interface CompassNotesProps {
  readonly on: boolean;
  readonly limit: number;
  readonly notes: readonly SentNote[];
  /** The saved goal and its lines, exactly as approved; no lines when nothing is saved. */
  readonly goal: string;
  readonly lines: readonly string[];
  /** The opening prompt, offered as a goal and never used until the person saves it. */
  readonly draft?: string;
  /** Why Compass would stay quiet although notes are on. */
  readonly waiting?: 'paused' | 'words-changed';
  /** The latest check that ended in silence: when, and whether Compass could tell. */
  readonly quiet?: { readonly at: string; readonly couldTell: boolean };
  /** The limit that turned notes off. */
  readonly turnedOffBy?: TurnedOffBy;
  readonly onChange: (next: boolean) => void;
  readonly onSaveGoal: () => void;
}

const OFF: Record<TurnedOffBy, string> = {
  'goal-used': 'Off. Compass has already asked about this goal, and it asks once for each goal.',
  'too-soon': 'Off. The agent stopped again within 10 minutes of the last note.',
  'session-limit': 'Off. Compass has sent all 3 notes this session can get.',
  'machine-limit': 'Off. Compass has sent 6 notes on this computer in the last hour.',
};

const SAYS = {
  done: 'Done',
  open: 'Still open',
  changed: 'You changed this',
  unsaid: "The agent didn't say",
};

function status({ on, lines, waiting, turnedOffBy }: CompassNotesProps): string {
  if (!lines.length) return 'Save a goal first. Compass only asks about words you saved.';
  if (!on && turnedOffBy) return OFF[turnedOffBy];
  if (!on) return 'Off. Compass does not write into this session.';
  if (waiting === 'paused') return 'On, but all AI use is paused, so Compass stays quiet.';
  if (waiting === 'words-changed')
    return 'Waiting for you. The saved goal changed after you approved it, so Compass stays quiet.';
  return 'On. Compass speaks only if it sees a need when the agent looks about to finish.';
}

function Answers({ answers }: { readonly answers: NonNullable<SentNote['answers']> }) {
  const open = answers.filter(
    (answer) => answer.says === 'open' || answer.says === 'unsaid',
  ).length;
  return (
    <div className="flex flex-col gap-2 rounded-card bg-muted p-4 text-body">
      <p className="m-0 font-semibold">
        {open
          ? `${String(open)} of ${String(answers.length)} not reported done`
          : 'Nothing reported open'}
      </p>
      <p className="m-0 text-muted-foreground">
        This is what the agent said. Compass did not check it.
      </p>
      <ul className="m-0 flex list-none flex-col gap-1 p-0">
        {answers.map((answer) => (
          <li key={answer.line} className="flex items-baseline justify-between gap-4">
            <span className="min-w-0">{answer.line}</span>
            <span className="shrink-0 font-semibold">{SAYS[answer.says]}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

export function CompassNotes(props: CompassNotesProps) {
  const { on, limit, notes, goal, lines, draft, waiting, onChange, onSaveGoal, quiet } = props;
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

      {ready ? (
        <div className="flex flex-col gap-2">
          <p className="m-0 text-body">
            {on && waiting === 'words-changed'
              ? 'These are the words saved now. Compass sends nothing until you approve them.'
              : on
                ? 'You approved these exact words. If anyone changes them, notes pause until you approve the new ones.'
                : 'Turning this on approves these exact words. Compass sends them to the agent and asks what is still open. The note says it comes from Compass, not from you.'}
          </p>
          <p className="m-0 text-body font-semibold">{goal}</p>
          <ol className="m-0 flex flex-col gap-1 pl-6 text-body">
            {lines.map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ol>
          {on && waiting === 'words-changed' ? (
            <Button type="button" className="self-start" onClick={() => onChange(true)}>
              Approve these words
            </Button>
          ) : null}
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
        <p className="m-0 text-body text-muted-foreground">
          At most one for each goal, 10 minutes apart, and {limit} for this session.
        </p>
        {quiet ? (
          <p className="m-0 text-body text-muted-foreground">
            {quiet.couldTell
              ? `Compass checked ${quiet.at} and saw no need to speak.`
              : `Compass checked ${quiet.at}, couldn't tell if a note was needed, and stayed quiet.`}
          </p>
        ) : null}
        {notes.length === 0 ? (
          <p className="m-0 text-body text-muted-foreground">
            None yet. Every note Compass sends will be listed here, word for word.
          </p>
        ) : (
          <ul className="m-0 flex list-none flex-col gap-4 p-0">
            {notes.map((note) => (
              <li key={note.id} className="flex flex-col gap-2">
                <Collapsible>
                  <CollapsibleTrigger className="flex min-h-[44px] w-full items-center justify-between gap-2 border-0 bg-transparent p-0 text-start text-body text-foreground font-[family-name:var(--sans)]">
                    <span className="min-w-0">
                      {note.sentAt} · {note.goal}
                      <span className="block text-muted-foreground">
                        {note.state === 'received'
                          ? 'Received by the session.'
                          : 'Sent. Compass has not seen it in the session yet.'}{' '}
                        Note {note.shortId}
                      </span>
                    </span>
                  </CollapsibleTrigger>
                  <CollapsibleContent>
                    <p className="m-0 whitespace-pre-wrap rounded-card bg-muted p-4 text-body">
                      {note.text}
                    </p>
                  </CollapsibleContent>
                </Collapsible>
                {note.answers ? <Answers answers={note.answers} /> : null}
              </li>
            ))}
          </ul>
        )}
      </div>
    </Card>
  );
}
