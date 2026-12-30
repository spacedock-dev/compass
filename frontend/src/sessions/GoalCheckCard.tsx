import { useId, type ComponentProps, type Ref } from 'react';
import { RUN_DISABLED } from './goalCheck';
import { GLOSSARY } from '../language/glossary';
import { cn } from '../lib/utils';
import { Alert } from '../ui/alert';
import { Button } from '../ui/button';
import { Card } from '../ui/card';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '../ui/collapsible';
import { Label } from '../ui/label';
import { RadioGroup, RadioGroupItem } from '../ui/radio-group';
import { Switch } from '../ui/switch';

/* The goal check on a session's page, as the owner approved it on 2026-12-29
   ([ruling](../../../docs/design-calm-compass.md#goal-check-owner-ruling-2026-12-29)). It draws what it is
   given; SessionGoalCheck owns the requests. */

export type Setting = 'ask' | 'finish' | 'keep';

export interface SentCheck {
  /** Whether its words are showing, which outlives a board refresh. */
  readonly open?: boolean;
  /** The number the check itself also carries, so the two can be matched by eye. */
  readonly id: string;
  readonly sentAt: string;
  readonly text: string;
  readonly pressed: boolean;
  /** "received" only once Compass finds the check in the session's own record. "unsure" when the hook never
   *  said it handed the check over. */
  readonly state: 'sent' | 'received' | 'unsure';
  readonly notUseful?: boolean;
  /** The agent's own answer for each line, once it stopped; never something Compass checked. */
  readonly answers?: readonly {
    readonly line: string;
    readonly says: 'done' | 'open' | 'changed' | 'unsaid';
  }[];
}

export type Unreachable = 'no-hook' | 'no-events';
export type Quiet = 'running' | 'question' | 'helpers' | 'no-change' | 'little-work' | 'no-answer';

/** What the card is waiting on, if anything. One at a time, so there is one main action. */
export type Situation =
  | { readonly kind: 'asked'; readonly since: string }
  | { readonly kind: 'lapsed'; readonly since: string; readonly passed?: boolean }
  /** As common a way in as the button: shown whenever the agent has stopped, in the button's place. */
  | { readonly kind: 'stopped'; readonly message: string; readonly missed?: boolean }
  | { readonly kind: 'unreachable'; readonly why: Unreachable; readonly message: string }
  | { readonly kind: 'words-changed' }
  | { readonly kind: 'session-limit'; readonly limit: number }
  | { readonly kind: 'computer-limit'; readonly until: string }
  | { readonly kind: 'ai-paused' }
  /** Started with AI use off: resuming does nothing, so the line names the option instead. */
  | { readonly kind: 'run-disabled' };

/** A press that was not saved: which control it was, and the line to show under it. */
export interface Failure {
  readonly at: 'switch' | 'now' | 'setting' | { readonly check: string };
  readonly text: string;
}

/** The presses still being saved, each on the control that made it. */
export interface Saving {
  /** Where the switch was just put. */
  readonly on?: boolean | undefined;
  readonly setting?: Setting | undefined;
  readonly now?: 'check' | 'cancel' | 'approve' | undefined;
  /** The checks whose Not useful mark is on its way. */
  readonly marks?: readonly string[];
}

export interface GoalCheckProps {
  readonly saving?: Saving | undefined;
  readonly failure?: Failure | null;
  /** The session is over: the words and the checks sent stay, and there is nothing to press. */
  readonly ended?: boolean;
  readonly on: boolean;
  readonly setting: Setting;
  readonly checks: readonly SentCheck[];
  /** The saved goal and its lines, exactly as approved; both empty when nothing is saved. */
  readonly goal: string;
  readonly lines: readonly string[];
  /** The opening prompt, offered as a goal and never used until the person saves it. */
  readonly draft?: string;
  readonly situation?: Situation | undefined;
  /** Why the last pause got no automatic check, when the person can use that. */
  readonly quiet?: Quiet | undefined;
  /** The setting it was at before two "Not useful" marks turned it down. */
  readonly steppedFrom?: Setting | undefined;
  readonly onSwitch: (on: boolean) => void;
  readonly onSetting: (setting: Setting) => void;
  readonly onCheckNow: () => void;
  readonly onCancel: () => void;
  readonly onCopy: () => void;
  readonly onSaveGoal: () => void;
  readonly onNotUseful: (id: string, notUseful: boolean) => void;
  readonly onOpen?: (id: string, open: boolean) => void;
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
  open: GLOSSARY.stillOpenLine.plain,
  changed: 'You changed this',
  unsaid: "The agent didn't say",
};

const UNREACHABLE: Record<Unreachable, string> = {
  'no-hook':
    "This session can't receive checks yet. Start a new Claude Code session with an up-to-date Compass plugin.",
  'no-events':
    'Compass was started with --no-events, so no check can go in. Start Compass again without it.',
};

const QUIET: Record<Quiet, string> = {
  running: 'Not checked at the last pause: something was still running.',
  question: 'Not checked at the last pause: the agent asked you something.',
  helpers: 'Not checked at the last pause: a helper was still running.',
  'no-change': 'Not checked at the last pause: Compass saw no file change it recognised.',
  'no-answer': "Not checked at the last pause: Compass didn't answer in time.",
  'little-work': 'Not checked at the last pause: Compass saw too little new work.',
};

const MUTED = 'm-0 text-body text-muted-foreground';
const SAVING = { busyLabel: 'Saving…', reserve: 'Saving…' };

function NotSaved({ text }: { readonly text: string | null | undefined }) {
  return text ? (
    <p role="alert" className="m-0 text-body">
      {text}
    </p>
  ) : null;
}

function Answers({ answers }: { readonly answers: NonNullable<SentCheck['answers']> }) {
  const open = answers.some(({ says }) => says === 'open' || says === 'unsaid');
  const done = answers.filter(({ says }) => says === 'done').length;
  return (
    <div className="flex flex-col gap-2 rounded-card bg-muted p-4 text-body">
      <p className="m-0 font-semibold">
        {open
          ? `${String(done)} of ${String(answers.length)} reported done`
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
  ended,
  saving,
  failed,
  onNotUseful,
  onOpen,
}: {
  readonly ended: boolean;
  readonly saving: boolean;
  readonly failed: string | null;
  readonly check: SentCheck;
  readonly onOpen: GoalCheckProps['onOpen'];
  readonly onNotUseful: GoalCheckProps['onNotUseful'];
}) {
  const received =
    check.state === 'received'
      ? check.answers
        ? 'The agent answered.'
        : 'The agent has it.'
      : check.state === 'unsure'
        ? 'Compass could not tell whether this went in.'
        : ended
          ? 'Sent. Compass did not see it in the session.'
          : 'Sent. Compass has not seen it in the session yet.';
  return (
    <li className="flex flex-col gap-2">
      <Collapsible
        {...(check.open === undefined ? {} : { open: check.open })}
        onOpenChange={(next) => onOpen?.(check.id, next)}
      >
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
      {ended ? null : (
        <SavingButton
          busy={saving}
          emphasis="quiet"
          className="justify-items-start self-start px-0"
          aria-pressed={check.notUseful === true}
          aria-label={`Not useful: check ${check.id}`}
          onClick={() => onNotUseful(check.id, !check.notUseful)}
        >
          {check.notUseful ? 'Marked not useful' : 'Not useful'}
        </SavingButton>
      )}
      <NotSaved text={failed} />
    </li>
  );
}

/** A button that says it is saving, and keeps its width and the focus while it does. */
function SavingButton({
  busy,
  className,
  ...props
}: ComponentProps<typeof Button> & { busy: boolean }) {
  return (
    <Button
      type="button"
      {...props}
      // Placed by the whole button: the shared grid cell leaves the padding out and sets it off centre.
      className={cn('[&>[data-slot=button-busy]]:[grid-area:auto]', className)}
      aria-busy={busy || undefined}
      {...SAVING}
    />
  );
}

/** The same word for a control that has already moved to where it was put. */
function SavingLine({ busy }: { readonly busy: boolean }) {
  return (
    <span role="status" className={MUTED}>
      {busy ? SAVING.busyLabel : null}
    </span>
  );
}

/** The card's own line on a Compass started with AI use off, whether the check is on or off. */
function StartAgain() {
  return (
    <p role="status" className="m-0 text-body">
      {RUN_DISABLED}
    </p>
  );
}

function Now(props: GoalCheckProps) {
  const { situation, setting, onCheckNow, onCopy, onSwitch } = props;
  const saving = props.saving?.now;
  const again = (label: string) => (
    <SavingButton
      busy={saving === 'check'}
      emphasis="primary"
      className="self-start"
      onClick={onCheckNow}
    >
      {label}
    </SavingButton>
  );
  switch (situation?.kind) {
    case 'asked':
      return (
        <>
          <p role="status" className="m-0 text-body">
            <span className="block font-semibold">Waiting since {situation.since}</span>
            Compass will ask when the agent next pauses, even after a long run.
          </p>
          <SavingButton
            busy={saving === 'cancel'}
            emphasis="secondary"
            className="self-start"
            onClick={props.onCancel}
          >
            Cancel
          </SavingButton>
        </>
      );
    case 'lapsed':
      return (
        <>
          <p role="status" className="m-0 text-body">
            You asked at {situation.since}.{' '}
            {situation.passed
              ? 'The check did not go in, and Compass stopped waiting after 12 hours.'
              : "The agent didn't pause for 12 hours, so Compass stopped waiting."}
          </p>
          {again('Ask again')}
        </>
      );
    case 'stopped':
    case 'unreachable':
      return (
        <>
          <p role="status" className="m-0 text-body">
            {situation.kind === 'unreachable'
              ? `${UNREACHABLE[situation.why]} Or send the agent this message yourself.`
              : situation.missed
                ? 'Your check did not go in, and the agent has stopped. Send it this message to check the goal.'
                : 'The agent has stopped. Send it this message to check the goal.'}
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
          <SavingButton
            busy={saving === 'approve'}
            emphasis="primary"
            className="self-start"
            onClick={() => onSwitch(true)}
          >
            Approve these words
          </SavingButton>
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
            <SavingButton
              busy={saving === 'approve'}
              emphasis="primary"
              onClick={() => props.onSetting(setting)}
            >
              Continue
            </SavingButton>
            <SavingButton busy={saving === 'check'} emphasis="secondary" onClick={onCheckNow}>
              {GLOSSARY.checkTheGoalNow.plain}
            </SavingButton>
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
    case 'run-disabled':
      return <StartAgain />;
    default:
      return (
        <>
          {again(GLOSSARY.checkTheGoalNow.plain)}
          <p className={MUTED}>Compass will ask when the agent next pauses.</p>
        </>
      );
  }
}

export function GoalCheckCard({
  nowRef,
  ...props
}: GoalCheckProps & {
  /** The place of the one main action, for focus when a press replaces its button. */
  readonly nowRef?: Ref<HTMLDivElement>;
}) {
  const { on, setting, checks, goal, lines, draft, steppedFrom, failure, ended = false } = props;
  const id = useId();
  const ready = Boolean(goal) || lines.length > 0;
  const saving = props.saving ?? {};
  const switching = saving.on !== undefined;
  // Turned off, the controls go at once. Turned on, they wait until the words are approved.
  const acting = on && saving.on !== false && ready && !ended;
  const failedAt = (at: 'switch' | 'now' | 'setting') => {
    if (!failure || ended || typeof failure.at !== 'string') return null;
    // Checks turned off somewhere else take their controls away, and the line moves up to the switch.
    return (acting ? failure.at : 'switch') === at ? failure.text : null;
  };
  return (
    <Card
      variant="drift-panel"
      as="section"
      aria-labelledby={`${id}-title`}
      className="flex flex-col gap-4 px-4 pt-4 pb-4"
    >
      <div className="flex items-start justify-between gap-4">
        <div className="flex min-w-0 flex-col gap-1">
          <h2 id={`${id}-title`} className="m-0 text-head font-bold text-foreground">
            {GLOSSARY.goalCheck.plain}
          </h2>
          {ended ? null : (
            <p id={`${id}-about`} className={MUTED}>
              {ready
                ? 'Compass asks the agent to go through your goal, finish what it can and tell you what is still open.'
                : 'Save a goal first. Compass only asks about words you saved.'}
            </p>
          )}
        </div>
        {ended ? null : (
          <div className="relative shrink-0">
            {/* Out of the flow, so the text beside the switch does not wrap again when it comes and goes. */}
            <div className="absolute end-0 top-full pt-1">
              <SavingLine busy={switching} />
            </div>
            <Switch
              aria-labelledby={`${id}-title`}
              aria-describedby={`${id}-about`}
              aria-busy={switching || undefined}
              // Off can always be chosen, even while on is being saved. Nothing is taken after off.
              aria-disabled={saving.on === false || undefined}
              readOnly={saving.on === false}
              checked={saving.on ?? on}
              disabled={!ready && !on}
              onCheckedChange={props.onSwitch}
            />
          </div>
        )}
      </div>
      <NotSaved text={failedAt('switch')} />

      {ready ? (
        <div className="flex flex-col gap-2">
          {goal ? <p className="m-0 text-body font-semibold">{goal}</p> : null}
          {lines.length ? (
            <ol className="m-0 flex flex-col gap-1 pl-6 text-body">
              {lines.map((line) => (
                <li key={line}>{line}</li>
              ))}
            </ol>
          ) : null}
          {ended ? null : !on && props.situation?.kind === 'run-disabled' ? (
            // A refused press says the same words under the switch, so they are not said twice.
            failedAt('switch') === RUN_DISABLED ? null : (
              <StartAgain />
            )
          ) : (
            <p className={MUTED}>
              {on
                ? props.situation?.kind === 'words-changed'
                  ? 'These are the words saved now.'
                  : 'You approved these exact words. If they change, Compass waits for you.'
                : 'Turning this on approves these exact words. Compass may then send them to the agent, signed by Compass.'}
            </p>
          )}
        </div>
      ) : ended ? null : (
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

      {ended ? <p className="m-0 text-body">This session has ended.</p> : null}

      {acting ? (
        <>
          <div ref={nowRef} tabIndex={-1} className="flex flex-col gap-3">
            <Now {...props} />
            <NotSaved text={failedAt('now')} />
          </div>
          <div className="flex flex-col gap-2 border-0 border-t border-solid border-[var(--rule)] pt-4">
            <div className="flex items-baseline justify-between gap-2">
              <h3 id={`${id}-when`} className="m-0 text-body font-semibold">
                When Compass checks
              </h3>
              <SavingLine busy={saving.setting !== undefined} />
            </div>
            {steppedFrom ? (
              <Alert variant="notice">
                <div className="flex flex-col items-start gap-2">
                  <span>
                    You marked two checks in a row not useful, so Compass changed this to{' '}
                    {SETTINGS[setting].name}.
                  </span>
                  <SavingButton
                    busy={saving.setting === steppedFrom}
                    emphasis="secondary"
                    onClick={() => props.onSetting(steppedFrom)}
                  >
                    Go back to {SETTINGS[steppedFrom].name}
                  </SavingButton>
                </div>
              </Alert>
            ) : null}
            <RadioGroup
              aria-labelledby={`${id}-when`}
              aria-busy={saving.setting !== undefined || undefined}
              value={saving.setting ?? setting}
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
            <NotSaved text={failedAt('setting')} />
            {props.quiet && setting !== 'ask' ? (
              <p className={MUTED}>{QUIET[props.quiet]}</p>
            ) : null}
          </div>
        </>
      ) : null}

      {checks.length ? (
        <div className="flex flex-col gap-2 border-0 border-t border-solid border-[var(--rule)] pt-4">
          <h3 className="m-0 text-body font-semibold">Checks sent</h3>
          <ul className="m-0 flex list-none flex-col gap-4 p-0">
            {checks.map((check) => (
              <Check
                key={check.id}
                check={check}
                ended={ended}
                saving={saving.marks?.includes(check.id) ?? false}
                failed={
                  typeof failure?.at === 'object' && failure.at.check === check.id && !ended
                    ? failure.text
                    : null
                }
                onNotUseful={props.onNotUseful}
                onOpen={props.onOpen}
              />
            ))}
          </ul>
        </div>
      ) : null}
    </Card>
  );
}
