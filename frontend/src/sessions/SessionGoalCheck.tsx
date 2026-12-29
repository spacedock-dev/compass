import { useEffect, useRef, useState, useSyncExternalStore } from 'react';
import { compatSessKey } from '../api/identity';
import type { GoalCheckRequest, GoalCheckSetting } from '../api/types';
import { disclosureKey, useControls } from '../controls';
import { goalKey } from '../intent/derive';
import type { Row } from '../observed';
import { endedAt } from '../observed/values';
import { useShell } from '../shell/context';
import { GoalCheckCard, type Failure } from './GoalCheckCard';
import {
  checksOf,
  goalCheckShown,
  lostLine,
  lowers,
  parseGoalCheck,
  queued,
  refusalLine,
  savingOf,
  situationOf,
  TOO_SOON,
  type GoalCheckState,
} from './goalCheck';

/* Wires the goal check card to `/api/auto-steer`. The server holds the choice, the approved words, the waiting
   press and the checks sent; this keeps none of it past the page. A card the page cannot read is not drawn.
   docs/design-reader-state.md#the-inventory owns what survives a refresh. */

interface Press {
  readonly at: Failure['at'];
  readonly asked: GoalCheckRequest;
}

export interface SessionGoalCheckProps {
  readonly session: Row;
  readonly payload: Row;
  readonly project: string;
}

export function SessionGoalCheck(props: SessionGoalCheckProps) {
  if (!goalCheckShown(props.session, props.payload)) return null;
  // Keyed so that one session's words and choice are never drawn, or approved, on another's page.
  return <LiveGoalCheck key={compatSessKey(props.session)} {...props} />;
}

function LiveGoalCheck({ session, payload, project }: SessionGoalCheckProps) {
  const { client } = useShell().runtime;
  const controls = useControls();
  const sid = String(session['resume_id'] || session['sid']);
  const [state, setState] = useState<GoalCheckState | null>(null);
  /* A raised setting chosen while the words wait for approval. Sending it would approve words the reader has
     not approved, so it is held here and goes with Approve these words. */
  const [held, setHeld] = useState<GoalCheckSetting | null>(null);
  // The line under the press that did not save. The next press clears it.
  const [failure, setFailure] = useState<Failure | null>(null);
  // Counts presses, so a read that began before one cannot draw over its answer.
  const presses = useRef(0);
  // The press being saved, and the ones made meanwhile, which go in turn once it is answered.
  const saving = useRef<GoalCheckRequest | null>(null);
  const waiting = useRef<readonly Press[]>([]);
  // The same presses, for the card: an answer can take seconds, and a press must show at once.
  const [unsaved, setUnsaved] = useState<readonly GoalCheckRequest[]>([]);
  const showUnsaved = () =>
    setUnsaved([
      ...(saving.current ? [saving.current] : []),
      ...waiting.current.map(({ asked }) => asked),
    ]);
  // The button just pressed is often replaced, by Cancel say, and focus must not fall to the page.
  const now = useRef<HTMLDivElement>(null);
  const refocus = useRef(false);

  const generated = payload['generated'];
  const revision = session['annotation_revision'];
  // biome-ignore lint/correctness/useExhaustiveDependencies: the board's stamp and the goal's revision are the refetch triggers, not values the body reads.
  useEffect(() => {
    const abort = new AbortController();
    const before = presses.current;
    void client.getGoalCheck({ harness: 'claude', sid }, abort.signal).then((answer) => {
      if (abort.signal.aborted || presses.current !== before) return;
      if (answer.kind === 'ok') setState(parseGoalCheck(answer.body.state));
      else if (answer.kind === 'http-error' && answer.status === 404) setState(null);
    });
    return () => abort.abort();
  }, [client, sid, generated, revision]);

  // biome-ignore lint/correctness/useExhaustiveDependencies: a new state is what replaces the button.
  useEffect(() => {
    if (!refocus.current) return;
    refocus.current = false;
    if (document.activeElement !== document.body) return;
    (now.current?.querySelector('button') ?? now.current)?.focus();
  }, [state]);

  // A minute on, "less than a minute ago" is no longer true.
  useEffect(() => {
    if (failure?.text !== TOO_SOON) return;
    const timer = setTimeout(() => setFailure(null), 60_000);
    return () => clearTimeout(timer);
  }, [failure]);

  const send = async (at: Failure['at'], asked: GoalCheckRequest) => {
    if (saving.current) {
      waiting.current = queued(waiting.current, { at, asked }, saving.current);
      showUnsaved();
      return;
    }
    let next: Press | undefined = { at, asked };
    while (next) {
      saving.current = next.asked;
      showUnsaved();
      await save(next);
      [next, ...waiting.current] = waiting.current;
    }
  };

  const save = async ({ at, asked }: Press) => {
    presses.current += 1;
    setFailure(null);
    const session = { harness: 'claude', sid };
    const answer = await client.postGoalCheck(session, asked);
    // With no answer the press may still have been saved, so the card draws what the board holds now.
    const found = answer.kind === 'ok' ? answer : await client.getGoalCheck(session);
    const next = found.kind === 'ok' ? parseGoalCheck(found.body.state) : null;
    presses.current += 1;
    // With the new state, so the card never shows what it held before the press in between.
    saving.current = null;
    showUnsaved();
    if (next) {
      refocus.current = true;
      setState(next);
    }
    const text =
      answer.kind === 'ok' ? refusalLine(asked, answer.body, next) : lostLine(asked, next);
    if (text) setFailure({ at, text });
    // Saved or not, the choice goes back to what the board holds.
    if ('on' in asked) setHeld(null);
  };

  const opened = useOpenChecks(
    project,
    compatSessKey(session),
    (state?.notes ?? []).map((note) => note.id),
  );
  const ended = endedAt(session) !== null;
  // An ended session keeps the record of what was sent, and nothing else is left to do.
  if (!state || (ended && !state.notes.length)) return null;
  const { goal } = state;
  const words = goal ? { words: goal.words } : {};
  const shown = savingOf(unsaved, state);
  const choose = (setting: GoalCheckSetting) => {
    // The words go along unless they wait for approval: a press still being saved may have turned it lower.
    if (lowers(state.setting, setting))
      void send('setting', { on: true, setting, ...(state.wordsChanged ? {} : words) });
    else if (state.wordsChanged) setHeld(setting);
    // Continue names the setting already in force; every other choice is made in the list.
    else
      void send(setting === state.setting && !shown.setting ? 'now' : 'setting', {
        on: true,
        setting,
        ...words,
      });
  };
  const copy = async () => {
    const said = `goal-check-copy:${sid}#${String(controls.press())}`;
    try {
      const clipboard = controls.clipboard();
      if (!clipboard) throw new Error('clipboard unavailable');
      await clipboard.writeText(state.message);
      controls.announce(said, 'Copied the message');
      // The message takes the place of the check that did not go in, so the agent is not asked twice.
      if (state.stopped && state.press) void send('now', { check: false });
    } catch {
      controls.announce(said, 'The message could not be copied');
    }
  };
  return (
    <GoalCheckCard
      nowRef={now}
      ended={ended}
      failure={failure}
      saving={shown}
      on={state.on}
      setting={(state.wordsChanged ? held : null) ?? state.setting}
      checks={checksOf(state).map((check) => ({ ...check, open: opened.has(check.id) }))}
      goal={goal?.text ?? ''}
      lines={goal?.lines ?? []}
      draft={state.draft}
      situation={situationOf(state)}
      quiet={state.quiet ?? undefined}
      steppedFrom={state.steppedFrom ?? undefined}
      onSwitch={(on) =>
        void send(
          // With checks already on, this is Approve these words.
          on && state.on ? 'now' : 'switch',
          on
            ? { on: true, ...(state.wordsChanged && held ? { setting: held } : {}), ...words }
            : { on: false },
        )
      }
      onSetting={choose}
      onCheckNow={() => void send('now', { check: true })}
      onCancel={() => void send('now', { check: false })}
      onCopy={() => void copy()}
      onSaveGoal={() => {
        // A drafted goal is read before it is kept, so focus lands on the heading above it, as a goal link does.
        const heading = `intent:${compatSessKey(session)}`;
        if (state.draft || !controls.focusLane.focus(goalKey(session)))
          controls.focusLane.focus(heading);
      }}
      onNotUseful={(note, notUseful) => void send({ check: note }, { note, not_useful: notUseful })}
      onOpen={opened.set}
    />
  );
}

/** Which sent checks are open, in the page's one disclosure store, so a refresh leaves them as they are. */
function useOpenChecks(project: string, scope: string, ids: readonly string[]) {
  const { disclosures, noteToggle } = useControls();
  const key = (id: string) => disclosureKey({ project, scope, name: `goal-check:${id}` });
  const open = useSyncExternalStore(disclosures.subscribe, () =>
    ids.filter((id) => disclosures.isOpen(key(id))).join(' '),
  ).split(' ');
  return {
    has: (id: string) => open.includes(id),
    set: (id: string, next: boolean) => {
      noteToggle();
      disclosures.set(key(id), next);
    },
  };
}
