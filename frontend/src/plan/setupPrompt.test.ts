import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { PLAN_GUIDE_URL, PLAN_SETUP_PROMPT } from './setupPrompt';

/* The Plan setup screen shows the prompt the guide gives, and the guide stays the prose a person
   reads. This holds the two together: the fence under "Let your agent set it up" is the constant. */
const GUIDE = 'docs/how-to/05-plan-board.md';

function guidePrompt(): string {
  const body = readFileSync(GUIDE, 'utf8').replace(/\r\n/g, '\n');
  const section = body.split('\n## Let your agent set it up\n')[1]?.split('\n## ')[0] ?? '';
  const fence = /```text\n([\s\S]*?)\n```/.exec(section);
  if (!fence?.[1]) throw new Error(`${GUIDE} has no text fence under "Let your agent set it up".`);
  return fence[1];
}

describe('the Plan setup prompt', () => {
  it('is the prompt the guide gives, word for word', () => {
    expect(PLAN_SETUP_PROMPT).toBe(guidePrompt());
  });

  it('opens with the request the guide opens with', () => {
    expect(PLAN_SETUP_PROMPT).toContain('Open Work map and check Sources');
    expect(PLAN_SETUP_PROMPT).toContain('Ask me to open Work map on the dashboard');
    expect(PLAN_SETUP_PROMPT.split('\n')[0]).toBe('Please set up Work map in Compass for me.');
  });

  it('links to the public guide', () => {
    expect(PLAN_GUIDE_URL).toBe(
      'https://github.com/spacedock-dev/compass/blob/main/docs/how-to/05-plan-board.md',
    );
  });
});
