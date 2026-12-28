import { describe, expect, it } from 'vitest';
import { recordedEntryNoun } from './entry_departure';

describe('the recorded change counts are read as the board says them', () => {
  it('rewrites count lines and checkout fields, and no authored text', () => {
    const title = 'Please explain 3 changed entries literally';
    expect(
      recordedEntryNoun({
        title,
        text: `${title}GIT STATE1 changed entriesPROJECT`,
        sessions: [{ gitText: '3 changed entries', instruction: title }],
      }),
    ).toEqual({
      title,
      text: `${title}GIT STATE1 changePROJECT`,
      sessions: [{ gitText: '3 changes', instruction: title }],
    });
  });
});
