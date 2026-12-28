import { describe, expect, it } from 'vitest';
import { instructionEchoes } from '../project/activity';
import { assignmentOf, intentDraft, promptCandidate } from './intent';

const asked = (title: string | null, text: string) => ({
  harness: 'claude',
  title,
  instruction: { label: 'asked', text },
});

describe('a title that drops the marks of the prompt it was drafted from', () => {
  it('hides a task that says the same words, and only that one', () => {
    const title = 'Builder: run pytest now';
    expect(assignmentOf(asked(title, '# Builder: run `pytest` now'))).toBe('');
    expect(instructionEchoes('# Builder: run `pytest` now', title)).toBe(true);
    for (const other of ['# Builder: run `mypy` now', '#Builder: run pytest now']) {
      expect(assignmentOf(asked(title, other))).toBe(other);
      expect(instructionEchoes(other, title)).toBe(false);
    }
  });

  it('hides a longer task whose title was cut inside its code marks', () => {
    expect(instructionEchoes('# Run `pytest -k one` now', 'Run pytest -k…')).toBe(true);
  });

  it('shows a task made only of marks when no title was published', () => {
    expect(assignmentOf(asked(null, '``'))).toBe('``');
  });

  it('offers the latest Codex prompt with its marks', () => {
    const marked = 'Rename `parse_v1` in the docs';
    const row = {
      harness: 'codex',
      title: 'Rename parse_v1 in the docs',
      title_prompt: marked,
      prompt_states_work: true,
      prompt_at: 10,
      codex_hold_version: 'v',
    };
    expect(promptCandidate(row, 'latest-prompt')?.text).toBe(marked);
    expect(intentDraft(row, { annotate: true, unreadable: '' })?.text).toBe(marked);
    const native = { ...row, codex_prompt_sources: null };
    const proof = { at: 9, displayed_at: 10, hold_version: 'v' };
    const held = { ...native, codex_held_prompt_fields: ['title'] };
    expect(promptCandidate(held, 'latest-prompt', { ...proof, text: marked })?.text).toBe(marked);
    expect(promptCandidate(held, 'latest-prompt', { ...proof, text: row.title })).toBeNull();
    expect(promptCandidate({ ...row, title_prompt: null }, 'latest-prompt')?.text).toBe(row.title);
  });
});
