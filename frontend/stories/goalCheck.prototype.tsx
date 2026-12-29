import { useId } from 'react';
import { Alert } from '../src/ui/alert';
import { Button } from '../src/ui/button';
import { Card } from '../src/ui/card';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '../src/ui/collapsible';
import { Label } from '../src/ui/label';
import { RadioGroup, RadioGroupItem } from '../src/ui/radio-group';
import { Switch } from '../src/ui/switch';

/* A prototype for the owner to approve. It lives beside its story, and nothing on the page imports it,
   until the wording and the shape are settled. */

export type Setting = 'ask' | 'finish' | 'keep';

export interface SentCheck {
  /** The number the check itself also carries, so the two can be matched by eye. */
  readonly id: string;
  readonly sentAt: string;
  readonly goal: string;
  readonly text: string;
  readonly pressed: boolean;
  /** "received" only once Compass finds the check in the session's own record. */
  readonly state: 'sent' | 'received';
  readonly notUseful?: boolean;
  /** The agent's own answer for each line, once it stopped; never something Compass checked. */
  readonly answers?: readonly {
    readonly line: string;
    readonly says: 'done' | 'open' | 'changed' | 'unsaid';
  }[];
}

/** What the card is waiting on, if anything. One at a time, so there is one main action. */
export type Situation =
  | { readonly kind: 'asked'; readonly since: string }
  | { readonly kind: 'lapsed'; readonly since: string }
  /** As common a way in as the button: shown whenever the agent has stopped, in the button's place. */
  | { readonly kind: 'stopped'; readonly message: string }
  | { readonly kind: 'words-changed' }
  | { readonly kind: 'session-limit'; readonly limit: number }
  | { readonly kind: 'computer-limit'; readonly until: string }
  | { readonly kind: 'ai-paused' };

export interface GoalCheckProps {
  readonly on: boolean;
  readonly setting: Setting;
  readonly checks: readonly SentCheck[];
  /** The saved goal and its lines, exactly as approved; no lines when nothing is saved. */
  readonly goal: string;
  readonly lines: readonly string[];
  /** The opening prompt, offered as a goal and never used until the person saves it. */
  readonly draft?: string;
  readonly situation?: Situation | undefined;
  /** The setting it was at before two "Not useful" marks turned it down. */
  readonly steppedFrom?: Setting | undefined;
  readonly onSwitch: (on: boolean) => void;
  readonly onSetting: (setting: Setting) => void;
  readonly onCheckNow: () => void;
  readonly onCancel: () => void;
  readonly onCopy: () => void;
  readonly onSaveGoal: () => void;
  readonly onNotUseful: (id: string, notUseful: boolean) => void;
}

const SETTINGS: Record<Setting, { readonly name: string; readonly about: string }> = {
  ask: { name: 'Only when I ask', about: 'Compass sends nothing by itself.' },
  finish: {
    name: 'At the finish',
    about: 'Once for each goal, when the agent pauses after a stretch of work.',
  },
  keep: {
    name: 'Keep checking',
    about: 'Again after more work, up to 3 times for each goal.',
  },
};

const SAYS = {
  done: 'Done',
  open: 'Still open',
  changed: 'You changed this',
  unsaid: "The agent didn't say",
};

const MUTED = 'm-0 text-body text-muted-foreground';

function Answers({ answers }: { readonly answers: NonNullable<SentCheck['answers']> }) {
  const open = answers.filter(({ says }) => says === 'open' || says === 'unsaid').length;
  return (
    <div className="flex flex-col gap-2 rounded-card bg-muted p-4 text-body">
      <p className="m-0 font-semibold">
        {open
          ? `${String(open)} of ${String(answers.length)} not reported done`
          : 'Nothing reported open'}
      </p>
      <ul className="m-0 flex list-none flex-col gap-2 p-0">
        {answers.map((answer) => (
          <li key={answer.line} className="flex flex-wrap items-baseline justify-between gap-x-4">
            <span className="min-w-0">{answer.line}</span>
            <span className="font-semibold">{SAYS[answer.says]}</span>
          </li>
        ))}
      </ul>
      <p className={MUTED}>This is what the agent said. Compass did not check it.</p>
    </div>
  );
}

function Check({
  check,
  onNotUseful,
}: {
  readonly check: SentCheck;
  readonly onNotUseful: GoalCheckProps['onNotUseful'];
}) {
  const received =
    check.state === 'received'
      ? check.answers
        ? 'The agent answered.'
        : 'The agent has it.'
      : 'Sent. Compass has not seen it in the session yet.';
  return (
    <li className="flex flex-col gap-2">
      <Collapsible>
        <CollapsibleTrigger className="flex min-h-[44px] w-full items-center justify-between gap-2 border-0 bg-transparent p-0 text-start text-body text-foreground font-[family-name:var(--sans)]">
          <span className="min-w-0">
            {check.sentAt} · {check.pressed ? 'You asked' : 'Automatic'}
            <span className="block text-muted-foreground">
              {received} Check {check.id}
            </span>
          </span>
        </CollapsibleTrigger>
        <CollapsibleContent>
          <p className="m-0 whitespace-pre-wrap rounded-card bg-muted p-4 text-body [overflow-wrap:anywhere]">
            {check.text}
          </p>
        </CollapsibleContent>
      </Collapsible>
      {check.answers ? <Answers answers={check.answers} /> : null}
      <Button
        type="button"
        emphasis="quiet"
        className="self-start px-0"
        aria-pressed={check.notUseful === true}
        aria-label={`Not useful: check ${check.id}`}
        onClick={() => onNotUseful(check.id, !check.notUseful)}
      >
        {check.notUseful ? 'Marked not useful' : 'Not useful'}
      </Button>
    </li>
  );
}

function Now(props: GoalCheckProps) {
  const { situation, setting, onCheckNow, onCopy, onSwitch } = props;
  const again = (label: string) => (
    <Button type="button" emphasis="primary" className="self-start" onClick={onCheckNow}>
      {label}
    </Button>
  );
  switch (situation?.kind) {
    case 'asked':
      return (
        <>
          <p role="status" className="m-0 text-body">
            <span className="block font-semibold">Waiting since {situation.since}</span>
            Compass will ask when the agent next pauses, even after a long run.
          </p>
          <Button
            type="button"
            emphasis="secondary"
            className="self-start"
            onClick={props.onCancel}
          >
            Cancel
          </Button>
        </>
      );
    case 'lapsed':
      return (
        <>
          <p role="status" className="m-0 text-body">
            You asked at {situation.since}. The agent didn&apos;t pause for 12 hours, so Compass
            stopped waiting.
          </p>
          {again('Ask again')}
        </>
      );
    case 'stopped':
      return (
        <>
          <p role="status" className="m-0 text-body">
            The agent has stopped. Send it this message to check the goal.
          </p>
          <p className="m-0 whitespace-pre-wrap rounded-card bg-muted p-4 text-body">
            {situation.message}
          </p>
          <Button type="button" emphasis="primary" className="self-start" onClick={onCopy}>
            Copy message
          </Button>
          <p className={MUTED}>The answer will be in the session, not here.</p>
        </>
      );
    case 'words-changed':
      return (
        <>
          <p role="status" className="m-0 text-body">
            The saved goal changed after you approved it. Compass sends nothing until you approve
            the words above.
          </p>
          <Button
            type="button"
            emphasis="primary"
            className="self-start"
            onClick={() => onSwitch(true)}
          >
            Approve these words
          </Button>
        </>
      );
    case 'session-limit':
      return (
        <>
          <p role="status" className="m-0 text-body">
            Automatic checks are paused. This session has had all {situation.limit}. Continuing
            approves the words above and allows {situation.limit} more.
          </p>
          <div className="flex flex-wrap gap-2">
            <Button type="button" emphasis="primary" onClick={() => props.onSetting(setting)}>
              Continue
            </Button>
            <Button type="button" emphasis="secondary" onClick={onCheckNow}>
              Check the goal now
            </Button>
          </div>
        </>
      );
    case 'computer-limit':
      return (
        <p role="status" className="m-0 text-body">
          Checks are paused. This computer has had its 12 for the hour. They start again by
          themselves at {situation.until}.
        </p>
      );
    case 'ai-paused':
      return (
        <p role="status" className="m-0 text-body">
          All AI use is paused, so Compass sends nothing.
        </p>
      );
    default:
      return (
        <>
          {again('Check the goal now')}
          <p className={MUTED}>Compass will ask when the agent next pauses.</p>
        </>
      );
  }
}

export function GoalCheck(props: GoalCheckProps) {
  const { on, setting, checks, goal, lines, draft, steppedFrom } = props;
  const id = useId();
  const ready = lines.length > 0;
  return (
    <Card as="section" aria-labelledby={`${id}-title`} className="flex flex-col gap-4">
      <div className="flex items-start justify-between gap-4">
        <div className="flex min-w-0 flex-col gap-1">
          <h2 id={`${id}-title`} className="m-0 text-value font-semibold">
            Goal check
          </h2>
          <p id={`${id}-about`} className={MUTED}>
            {ready
              ? 'Compass asks the agent to go through your goal, finish what it can and tell you what is still open.'
              : 'Save a goal first. Compass only asks about words you saved.'}
          </p>
        </div>
        <Switch
          aria-labelledby={`${id}-title`}
          aria-describedby={`${id}-about`}
          checked={on}
          disabled={!ready && !on}
          onCheckedChange={props.onSwitch}
        />
      </div>

      {ready ? (
        <div className="flex flex-col gap-2">
          <p className="m-0 text-body font-semibold">{goal}</p>
          <ol className="m-0 flex flex-col gap-1 pl-6 text-body">
            {lines.map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ol>
          <p className={MUTED}>
            {on
              ? props.situation?.kind === 'words-changed'
                ? 'These are the words saved now.'
                : 'You approved these exact words. If they change, Compass waits for you.'
              : 'Turning this on approves these exact words. Compass may then send them to the agent, signed by Compass.'}
          </p>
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
            <Button type="button" emphasis="primary" onClick={props.onSaveGoal}>
              {draft ? 'Review and save this goal' : 'Write a goal'}
            </Button>
          </div>
        </Alert>
      )}

      {on && ready ? (
        <>
          <div className="flex flex-col gap-3">
            <Now {...props} />
          </div>
          <div className="flex flex-col gap-2 border-0 border-t border-solid border-[var(--rule)] pt-4">
            <h3 id={`${id}-when`} className="m-0 text-body font-semibold">
              When Compass checks
            </h3>
            {steppedFrom ? (
              <Alert variant="notice">
                <div className="flex flex-col items-start gap-2">
                  <span>
                    You marked two checks in a row not useful, so Compass changed this to{' '}
                    {SETTINGS[setting].name}.
                  </span>
                  <Button
                    type="button"
                    emphasis="secondary"
                    onClick={() => props.onSetting(steppedFrom)}
                  >
                    Go back to {SETTINGS[steppedFrom].name}
                  </Button>
                </div>
              </Alert>
            ) : null}
            <RadioGroup
              aria-labelledby={`${id}-when`}
              value={setting}
              onValueChange={(value) => props.onSetting(value as Setting)}
            >
              {(Object.keys(SETTINGS) as Setting[]).map((value) => (
                <Label
                  key={value}
                  className="flex min-h-[44px] cursor-pointer items-start gap-3 py-2 text-body"
                >
                  <RadioGroupItem value={value} className="mt-1" />
                  <span>
                    {SETTINGS[value].name}
                    <span className="block font-normal text-muted-foreground">
                      {SETTINGS[value].about}
                    </span>
                  </span>
                </Label>
              ))}
            </RadioGroup>
          </div>
        </>
      ) : null}

      {checks.length ? (
        <div className="flex flex-col gap-2 border-0 border-t border-solid border-[var(--rule)] pt-4">
          <h3 className="m-0 text-body font-semibold">Checks sent</h3>
          <ul className="m-0 flex list-none flex-col gap-4 p-0">
            {checks.map((check) => (
              <Check key={check.id} check={check} onNotUseful={props.onNotUseful} />
            ))}
          </ul>
        </div>
      ) : null}
    </Card>
  );
}
