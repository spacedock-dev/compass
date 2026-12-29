import { useEffect, useRef, useState, useSyncExternalStore } from 'react';
import { compatSessKey } from '../api/identity';
import type { GoalCheckRequest, GoalCheckSetting } from '../api/types';
import { disclosureKey, useControls } from '../controls';
import { goalKey } from '../intent/derive';
import type { Row } from '../observed';
import { useShell } from '../shell/context';
import { GoalCheckCard } from './GoalCheckCard';
import {
  checksOf,
  goalCheckShown,
  lowers,
  parseGoalCheck,
  situationOf,
  type GoalCheckState,
} from './goalCheck';

/* Wires the goal check card to `/api/auto-steer`. The server holds the choice, the approved words, the waiting
   press and the checks sent; this keeps none of it past the page. A card the page cannot read is not drawn.
   docs/design-reader-state.md#the-inventory owns what survives a refresh. */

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
  // Counts presses, so a read that began before one cannot draw over its answer.
  const presses = useRef(0);
  const sending = useRef(false);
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

  const send = async (asked: GoalCheckRequest) => {
    if (sending.current) return;
    sending.current = true;
    presses.current += 1;
    const answer = await client.postGoalCheck({ harness: 'claude', sid }, asked);
    sending.current = false;
    presses.current += 1;
    if (answer.kind !== 'ok') return;
    const next = parseGoalCheck(answer.body.state);
    if (next) {
      refocus.current = true;
      setState(next);
    }
    if (answer.body.ok) setHeld(null);
  };

  const opened = useOpenChecks(
    project,
    compatSessKey(session),
    (state?.notes ?? []).map((note) => note.id),
  );
  if (!state) return null;
  const { goal } = state;
  const words = goal ? { words: goal.words } : {};
  const choose = (setting: GoalCheckSetting) => {
    if (lowers(state.setting, setting)) void send({ on: true, setting });
    else if (state.wordsChanged) setHeld(setting);
    else void send({ on: true, setting, ...words });
  };
  const copy = async () => {
    const said = `goal-check-copy:${sid}#${String(controls.press())}`;
    try {
      const clipboard = controls.clipboard();
      if (!clipboard) throw new Error('clipboard unavailable');
      await clipboard.writeText(state.message);
      controls.announce(said, 'Copied the message');
    } catch {
      controls.announce(said, 'The message could not be copied');
    }
  };
  return (
    <GoalCheckCard
      nowRef={now}
      on={state.on}
      setting={(state.wordsChanged ? held : null) ?? state.setting}
      checks={checksOf(state).map((check) => ({ ...check, open: opened.has(check.id) }))}
      goal={goal?.text ?? ''}
      lines={goal?.lines ?? []}
      draft={state.draft}
      situation={situationOf(state)}
      steppedFrom={state.steppedFrom ?? undefined}
      onSwitch={(on) =>
        void send(
          on
            ? { on: true, ...(state.wordsChanged && held ? { setting: held } : {}), ...words }
            : { on: false },
        )
      }
      onSetting={choose}
      onCheckNow={() => void send({ check: true })}
      onCancel={() => void send({ check: false })}
      onCopy={() => void copy()}
      onSaveGoal={() => {
        // A drafted goal is read before it is kept, so focus lands on the heading above it, as a goal link does.
        const heading = `intent:${compatSessKey(session)}`;
        if (state.draft || !controls.focusLane.focus(goalKey(session)))
          controls.focusLane.focus(heading);
      }}
      onNotUseful={(note, notUseful) => void send({ note, not_useful: notUseful })}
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
