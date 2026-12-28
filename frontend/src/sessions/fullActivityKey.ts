import type { Controls } from '../controls/kit';
import { compatSessKey } from '../api/identity';
import { disclosureKey } from '../controls/disclosureStore';
import { afterPanelSettles } from '../drift/panelSettle';
import type { Row } from '../observed';

/* The open state of a session's Activity log, keyed like every other session disclosure so a refresh, a
   remount or a citation that opens it all write the one entry (docs/design-reader-state.md#the-inventory). */
export const ACTIVITY_LOG = 'activity-log';
export const TECHNICAL_EVIDENCE = 'evidence';

export function fullActivityKey(project: string, session: Row): string {
  return disclosureKey({ project, scope: compatSessKey(session), name: 'full-activity' });
}

/* Entry jumps select and open the Activity log before asking it to focus a row. */
export function showActivityLog(controls: Controls, project: string, session: Row): void {
  const key = fullActivityKey(project, session);
  controls.technicalTabs.remember(key, ACTIVITY_LOG);
  controls.disclosures.set(key, true);
}

/* A press that leaves the reader in the log: once the panel has settled, focus is on its tab and its top
   is at the top of the window. A saved filter could hide what they were sent to read, so it is dropped. */
export function goToActivityLog(controls: Controls, project: string, session: Row): void {
  const key = fullActivityKey(project, session);
  controls.activityLogFilters.forget(key);
  showActivityLog(controls, project, session);
  requestAnimationFrame(() =>
    afterPanelSettles(() => {
      if (!controls.disclosures.isOpen(key)) return;
      const box = document.querySelector('[data-next-session-full-activity]');
      // Scroll before focus: the page holds a focused control where it was (`useHoldStill`), so focusing
      // first sends the scroll back.
      box?.scrollIntoView({ block: 'start', behavior: 'instant' });
      box?.querySelector<HTMLElement>('[role="tab"][aria-selected="true"]')?.focus({
        preventScroll: true,
      });
    }),
  );
}

export function showEvidence(
  { disclosures, technicalTabs }: Controls,
  project: string,
  session: Row,
  onOpen: () => void,
): void {
  const key = fullActivityKey(project, session);
  technicalTabs.remember(key, TECHNICAL_EVIDENCE);
  disclosures.set(key, true);
  requestAnimationFrame(() =>
    afterPanelSettles(() => {
      if (disclosures.isOpen(key) && technicalTabs.read(key) === TECHNICAL_EVIDENCE) onOpen();
    }),
  );
}
