import { useEffect } from 'react';
import { planListed } from '../api/plan';
import { installChoiceRelease } from '../controls/displayGate';
import { startNotifications } from '../notify';
import { SHOWN } from '../language/glossary';
import { useBoardRuntime } from '../transport/hooks';
import { FALLBACK_POLL_MS, UNCOORDINATED_POLL_MS } from '../transport/live';
import { Breadcrumb } from './Breadcrumb';
import { useDisplayed, useRoute, useShell } from './context';
import { Header } from './Header';
import { shortcutTarget, SKIP_ROLE_SELECTOR } from './keyboard';
import { UpdateNotice } from './UpdateNotice';
import { Notices } from './Notices';
import { findSession } from './derive';
import { selectObserved } from '../observed/select';
import { showFavicon } from './favicon';
import { documentTitle } from './title';
import { RoutedView } from './views';

/* The document's own keys, on the window rather than the document: a popover's Escape handler is a
   document listener, and one on the window runs after it, so "close this" comes before "leave this
   view" without either knowing about the other. */
function useShellKeyboard(): void {
  const { router, display } = useShell();
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      const target = event.target instanceof Element ? event.target : null;
      const editable = target instanceof HTMLElement && target.isContentEditable;
      const move = shortcutTarget(
        {
          key: event.key,
          tagName: target?.tagName ?? 'BODY',
          isContentEditable: editable,
          role: target?.closest(SKIP_ROLE_SELECTOR)?.getAttribute('role') ?? null,
          metaKey: event.metaKey,
          ctrlKey: event.ctrlKey,
          altKey: event.altKey,
          defaultPrevented: event.defaultPrevented,
        },
        router.getRoute(),
        { plan: planListed(display.getSnapshot().plan) },
      );
      if (!move) return;
      event.preventDefault();
      router.navigate(move);
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [router, display]);
}

export function Page() {
  const { runtime, display, clock, host, controls } = useShell();
  useBoardRuntime(runtime);
  useShellKeyboard();
  useEffect(() => {
    startNotifications(runtime);
  }, [runtime]);
  /* A Select popup closing is the reader's own moment: the newest deferred poll shows once. */
  useEffect(() => installChoiceRelease(document, display), [display]);

  const requested = useRoute();
  const snapshot = useDisplayed((current) => current);
  /* Only the server's answer that there is no plan sends a Plan bookmark to Sessions. Until the first
     read answers, Plan draws nothing rather than flashing Sessions. */
  const route =
    requested.view === 'plan' && snapshot.plan.state === 'none'
      ? { ...requested, view: 'sessions' as const }
      : requested;
  const model = useDisplayed(selectObserved);
  /* Resolved as the page resolves it, so a released id-only link (no harness) still finds its one session. */
  const shown =
    route.view === 'session'
      ? findSession(snapshot.data, route.project, route.harness, route.session)
      : null;
  const waiting =
    shown !== null &&
    model.sessions.some(
      (row) =>
        row.harness === String(shown.harness ?? '') &&
        row.sid === String(shown.sid ?? '') &&
        row.project === String(shown.project ?? '') &&
        (row.isNeeds || row.askKnown),
    );
  const title = `${waiting ? `${SHOWN.waitingTitle} ` : ''}${documentTitle(route, snapshot.data)}`;
  useEffect(() => {
    document.title = title;
    showFavicon(document, waiting);
  }, [title, waiting]);

  const retryMs = host.streamSupported ? FALLBACK_POLL_MS : UNCOORDINATED_POLL_MS;
  const scope =
    route.view === 'project'
      ? { project: route.project, scope: route.focus ?? null }
      : route.view === 'session'
        ? { project: route.project, scope: `${route.harness ?? ''}:${route.session}` }
        : { project: null, scope: null };

  return (
    <main id="app">
      <Header route={route} />
      <Breadcrumb route={route} />
      <UpdateNotice
        update={snapshot.data?.update_check}
        storage={runtime.storage}
        focusLane={controls.focusLane}
      />
      <Notices
        snapshot={snapshot}
        now={clock.now()}
        retryMs={retryMs}
        onRetry={() => void runtime.refresh({ manual: true })}
        onReload={host.reload}
        disclosureScope={scope}
      />
      <RoutedView route={route} />
    </main>
  );
}
