import { afterEach, beforeEach, expect } from 'vitest';
import { commands } from 'vitest/browser';
import { boardCopyViolations } from '../test/firstLayer';
import { settled } from '../stories/a11y.audit';
import { auditState } from '../stories/story.audit';

declare module 'vitest/browser' {
  interface BrowserCommands {
    storyForcedColors(forcedColors: 'active' | 'none' | null): Promise<void>;
    storyGuard(): Promise<string>;
    storyResult(): Promise<string[]>;
    storyScreenshot(selector: string): Promise<string>;
  }
}
beforeEach(async () => {
  const css = await commands.storyGuard();
  if (!document.getElementById('story-fonts')) {
    const style = document.createElement('style');
    style.id = 'story-fonts';
    style.textContent = css;
    document.head.append(style);
  }
});
afterEach(async () => {
  expect(
    await commands.storyResult(),
    'Every story renders offline without console or page errors',
  ).toEqual([]);
});

/* Every story is audited in the state it ends in; `stories/story.audit.ts` says for what. */
afterEach(async ({ task }) => {
  const id = 'storyId' in task.meta ? task.meta.storyId : undefined;
  expect(id, 'Storybook must identify the story for its audit').toEqual(expect.any(String));
  if (typeof id === 'string') await auditState(id);
});

afterEach(async () => {
  await settled();
  const surfaces = document.querySelectorAll(
    '[data-next-view-body="sessions"], [data-next-session-detail], [data-next-view-body="help"], [data-next-view-body="projects"], [data-next-view-body="project"], [data-next-view-body="plan"], [data-sample-invite]',
  );
  for (const surface of surfaces) expect(boardCopyViolations(surface)).toEqual([]);
});
