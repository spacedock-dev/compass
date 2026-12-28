import { expect, it, vi } from 'vitest';
import { testControls } from '../controls/testControls';
import { fullActivityKey, goToActivityLog, showActivityLog } from './fullActivityKey';

it('a citation opens Activity log from a previously selected Evidence tab', () => {
  const { controls } = testControls();
  const session = { harness: 'claude', sid: 's1' };
  const key = fullActivityKey('demo', session);
  controls.technicalTabs.remember(key, 'evidence');

  showActivityLog(controls, 'demo', session);

  expect(controls.technicalTabs.read(key)).toBe('activity-log');
  expect(controls.disclosures.isOpen(key)).toBe(true);
});

it('a reader sent to the log is not held to a filter that could hide what they came for', () => {
  vi.stubGlobal('requestAnimationFrame', () => 0);
  const { controls } = testControls();
  const session = { harness: 'claude', sid: 's1' };
  const key = fullActivityKey('demo', session);
  controls.activityLogFilters.remember(key, 'you');

  goToActivityLog(controls, 'demo', session);

  expect(controls.activityLogFilters.read(key)).toBeUndefined();
  expect(controls.disclosures.isOpen(key)).toBe(true);
  vi.unstubAllGlobals();
});
