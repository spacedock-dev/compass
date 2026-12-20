import { createControls, type Announce, type ControlsDeps } from '../controls/kit';
import { selectSession } from '../store/selectors';
import { startWorkstream } from '../workstream';
import { choiceOpenIn, createDisplayGate } from '../controls/displayGate';
import { createRouter, type Router } from '../router/router';
import {
  createBrowserRuntime,
  createPageEnvironment,
  type BrowserRuntimeOptions,
} from '../transport/browser';
import type { Environment } from '../transport/ports';
import { createAnnouncer, type Announcer } from './announcer';
import type { Shell, ShellHost } from './context';

export interface ShellOptions
  extends Pick<BrowserRuntimeOptions, 'fetch' | 'provider' | 'events' | 'search' | 'doc'> {
  readonly env?: Environment;
  readonly router?: Router;
  /** A second shell (the sample session's) speaks through the page's own live regions. */
  readonly announcer?: Announcer;
  readonly host?: Partial<ShellHost>;
  readonly clipboard?: ControlsDeps['clipboard'];
  readonly reducedMotion?: () => boolean;
}

function prefersReducedMotion(): boolean {
  return (
    typeof window.matchMedia === 'function' &&
    window.matchMedia('(prefers-reduced-motion: reduce)').matches
  );
}

/* A control announces through one function; the legacy page kept the copy and raise sentences in
   their own regions, written plainly because each press is its own act, and everything else in the
   guarded cue region. The control's key names its kind, and a press number makes it unique. */
function routeAnnouncement(announcer: ReturnType<typeof createAnnouncer>): Announce {
  return (key, text) => {
    if (key.startsWith('copy:')) announcer.say('copy', text);
    else if (key.startsWith('raise:')) announcer.say('raise', text);
    else announcer.announce(key, text);
  };
}

/* The one place the page's owners are built. The order is the dependency order: the announcer and the
   display gate exist before the runtime that calls them, and the gate is attached to the runtime's
   store afterwards, which is why `paint` reaches it through a closure rather than by reference. */
export function createShell(options: ShellOptions = {}): Shell {
  const env = options.env ?? createPageEnvironment();
  const reducedMotion = options.reducedMotion ?? prefersReducedMotion;
  const announcer = options.announcer ?? createAnnouncer();
  const display = createDisplayGate({
    clock: env.clock,
    reducedMotion,
    isChoiceOpen: () => choiceOpenIn(() => document.getElementById('app')),
  });
  const runtime = createBrowserRuntime({
    env,
    paint: (info) => display.paint(info),
    announce: (key, sentence) => announcer.announce(`pending:${key}`, sentence),
    forget: (key) => announcer.forget(`pending:${key}`),
    ...(options.fetch ? { fetch: options.fetch } : {}),
    ...(options.provider ? { provider: options.provider } : {}),
    ...(options.events ? { events: options.events } : {}),
    ...(options.search !== undefined ? { search: options.search } : {}),
    ...(options.doc !== undefined ? { doc: options.doc } : {}),
  });
  display.attach(runtime.store);
  // Observed from the first payload, so the workstream and the delegation figure can reach back to it.
  startWorkstream(runtime);
  const controls = createControls({
    clock: env.clock,
    announce: routeAnnouncement(announcer),
    memo: runtime.storage.memo,
    reducedMotion,
    noteToggle: () => display.noteToggle(),
    // An absent capability is the feature being off for this run, and no raise control draws.
    ...(runtime.bootstrap.focusCapability
      ? { focus: (identity: Parameters<typeof runtime.focus>[0]) => runtime.focus(identity) }
      : {}),
    ...(options.clipboard ? { clipboard: options.clipboard } : {}),
  });
  // A dismissal can lapse while Needs you is unmounted. Only a later accepted
  // board can retire Undo, even if a pre-save poll finished during the spinner.
  const receipts = controls.dismissalReceipts;
  // A background poll can be accepted while its paint is held. Retry only once
  // the reader has seen a board newer than the lost reply, even across views.
  display.subscribe(() => {
    const shown = display.getSnapshot().acceptedCount;
    for (const [id, action] of receipts.get()) {
      if (!action.retryKey || action.at >= shown) continue;
      announcer.retractCue(action.retryKey);
      const remaining = new Map(receipts.get());
      remaining.delete(id);
      receipts.set(remaining);
    }
  });
  let accepted = runtime.store.getSnapshot().acceptedCount;
  runtime.store.subscribe(() => {
    const snapshot = runtime.store.getSnapshot();
    if (snapshot.acceptedCount === accepted) return;
    accepted = snapshot.acceptedCount;
    for (const [id, action] of receipts.get()) {
      if (!action.canUndo) continue;
      const activity = selectSession(snapshot, action.identity)?.last_activity;
      if (typeof activity === 'number' && activity > (action.lastActivityAt ?? 0)) {
        const remaining = new Map(receipts.get());
        remaining.delete(id);
        receipts.set(remaining);
      }
    }
  });
  return {
    runtime,
    router: options.router ?? createRouter(),
    announcer,
    display,
    controls,
    clock: env.clock,
    env,
    host: {
      reload: options.host?.reload ?? (() => window.location.reload()),
      streamSupported: options.host?.streamSupported ?? env.streamSupported,
    },
  };
}
