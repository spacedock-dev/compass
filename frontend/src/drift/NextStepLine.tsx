import { compatSessKey } from '../api/identity';
import { disclosureKey } from '../controls/disclosureStore';
import { GLOSSARY } from '../language/glossary';
import { ActionButton } from '../intent/ActionButton';
import { addLine, openGoalEditor } from '../intent/edit';
import { isSampleSession } from '../intent/liveMonitor';
import { RouteAnchor } from '../sessions/RouteAnchor';
import { readingOn } from './actions';
import { useDrift } from './context';
import { STEPS, type NextControl, type NextStep } from './nextStep';
import { checkProgressShown, readingsOff } from './route';

/* "Next step": the one plain action Compass chose for a reason it could not tell, with the control that does
   it. Focusing the chooser, opening the goal editor and a line, and focusing the card's press are actions
   on state the page already keeps: nothing here is held across a refresh, so it has no row in
   [the reader-state record](../../../docs/design-reader-state.md). The press is focused, never pressed: a
   check spends one of the reader's checks, so Compass does not start one on a link.
   [The Can't tell next-step ruling](../../../docs/design-reading-a-session.md#amended-2026-12-01-owner-every-cant-tell-says-one-plain-next-step) */

const QUIET = 'm-0 text-label';

export function NextStepLine({
  step: suggested,
  inRow = false,
}: {
  readonly step: NextStep;
  /** Under one line of a result: the press is the card's own, directly below the lines, so it is not repeated
      on each of them. */
  readonly inRow?: boolean;
}) {
  const { ctx, model } = useDrift();
  const { key } = model;
  const step =
    (suggested === STEPS.runCheck || suggested === STEPS.runCheckLine) &&
    !model.entries.some((entry) => entry.subject === 'check' || entry.subject === 'ci')
      ? STEPS.nameResult
      : suggested;
  const sample = isSampleSession(model.session);
  const press = checkProgressShown(model);
  const focus = (...keys: readonly string[]) => {
    for (const name of keys) if (ctx.shell.controls.focusLane.focus(name)) return;
  };
  const control = ((): NextControl | null => {
    const wanted = step.control;
    if (!wanted || !model.annotate) return null;
    // Settings leaves the page and Resume AI use is a permission: neither is offered over a view-only sample.
    if (sample && (wanted === 'prompt-size' || wanted === 'resume-ai')) return null;
    if (wanted === 'check-progress' && !press.shown) return null;
    // Not checked yet has the card's own press directly under it; a second one beside it would be a repeat.
    if (step === STEPS.checkFirst) return null;
    if (inRow && wanted === 'check-progress') return null;
    if (wanted === 'resume-ai' && !readingsOff(model.payload)) return null;
    return wanted;
  })();
  return (
    <div className="grid gap-1" data-next-step-line data-next-step-control={control ?? 'none'}>
      <p className={QUIET}>
        <span className="font-semibold">{GLOSSARY.nextStep.plain}</span> · {step.sentence}
      </p>
      {control === 'direction' ? (
        <ActionButton
          weight="quiet"
          label="Go to the question"
          action="next-step-direction"
          onPress={() => focus(`direction-pick:${key}`, `direction-add:${key}`)}
        />
      ) : control === 'goal-editor' ? (
        <ActionButton
          weight="quiet"
          label={GLOSSARY.editGoal.plain}
          action="next-step-goal"
          onPress={() => openGoalEditor(ctx.intent, model.session)}
        />
      ) : control === 'add-line' ? (
        <ActionButton
          weight="quiet"
          label="Add a line"
          action="next-step-line"
          onPress={() => {
            // With no lines the "done" list is a closed disclosure that draws no box, so the line's focus
            // request had nowhere to land: open the editor and the list first (seen in Chromium, not jsdom).
            ctx.shell.controls.disclosures.set(
              disclosureKey({
                project: model.project,
                scope: compatSessKey(model.session),
                name: 'outcome-lines',
              }),
              true,
            );
            openGoalEditor(ctx.intent, model.session);
            addLine(ctx.intent, model.input);
          }}
        />
      ) : control === 'check-progress' ? (
        <ActionButton
          weight="quiet"
          label={`Go to ${GLOSSARY.checkProgress.plain}`}
          action="next-step-check"
          onPress={() =>
            focus(
              `reading-again-card:${key}`,
              `reading-card:${key}`,
              `reading-again:${key}`,
              `reading:${key}`,
            )
          }
        />
      ) : control === 'prompt-size' ? (
        <RouteAnchor
          route={{ view: 'settings', project: null, session: null }}
          className="justify-self-start text-label"
        >
          Open Settings
        </RouteAnchor>
      ) : control === 'resume-ai' ? (
        <ActionButton
          weight="quiet"
          label={GLOSSARY.resumeAi.plain}
          busyLabel="Resuming…"
          pendingKey={`reading-on:${key}`}
          action="reading-on"
          onPress={() => {
            void readingOn(ctx, model.identity);
          }}
        />
      ) : null}
    </div>
  );
}
