import { describe, expect, it } from 'vitest';
import { workEntries } from '../intent/work';
import { CONSISTENT, DEPARTURE, NOT_REACHED, UNVERIFIABLE } from './sentences';
import { criterion, readingCoverage } from './shape';

it.each([CONSISTENT, DEPARTURE, NOT_REACHED, UNVERIFIABLE])(
  'withholds unavailable Codex reader citations from %s and keeps Activity',
  (result) => {
    const entries = workEntries(
      { harness: 'codex', sid: 's', codex_held_prompt_fields: null },
      {
        facts: [
          { type: 'user_message', fact_id: 'reader', by: 'person:me', at: 150 },
          { type: 'agent_message', fact_id: 'agent', by: 'agent:codex', at: 160 },
        ].map((entry) => ({
          ...entry,
          evidence: { source: 'transcript', confidence: 'observed' },
          source_session: { harness: 'codex', sid: 's' },
          summary: 'Ship the queue',
        })),
      },
    );
    const reading = criterion(
      'goal',
      'Goal',
      'Ship the queue',
      { result, cites: ['reader', 'agent'] },
      entries,
      '',
      false,
      100,
      'last-turn',
    );
    expect(entries.map(({ id }) => id)).toEqual(['reader', 'agent']);
    expect(reading.citedIds).toEqual(['agent']);
  },
);

const OLD = {
  tail_truncated: false,
  tail_start: 100,
  unlisted: 0,
  unread_checks: 0,
  goal_source: 'typed',
};

describe('a stored reading keeps measured command counts in pairs', () => {
  it('keeps a reading stored before the command counts, with no counts added', () => {
    expect(readingCoverage(OLD)).toEqual(OLD);
  });

  it('keeps a reading that carries both counts', () => {
    const counted = { ...OLD, other_commands: 7, read_only_commands: 4 };
    expect(readingCoverage(counted)).toEqual(counted);
  });

  it('keeps a floor beside both counts and refuses one that is not true or has no counts', () => {
    const floor = { ...OLD, other_commands: 7, read_only_commands: 4, commands_floor: true };
    expect(readingCoverage(floor)).toEqual(floor);
    for (const bad of [
      { ...floor, commands_floor: false },
      { ...floor, commands_floor: 1 },
      { ...OLD, commands_floor: true },
      { ...OLD, other_commands: 7, commands_floor: true },
    ]) {
      expect(readingCoverage(bad), JSON.stringify(bad)).toBeNull();
    }
  });

  it('refuses a lone, malformed or impossible count rather than reading it as zero', () => {
    for (const patch of [
      { other_commands: 7 },
      { read_only_commands: 4 },
      { other_commands: '7', read_only_commands: 4 },
      { other_commands: -1, read_only_commands: 0 },
      { other_commands: 1.5, read_only_commands: 0 },
      { other_commands: null, read_only_commands: null },
      { other_commands: 3, read_only_commands: 4 },
    ]) {
      expect(readingCoverage({ ...OLD, ...patch }), JSON.stringify(patch)).toBeNull();
    }
  });
});

it('keeps the reading when the work result counts agree and rejects impossible shares', () => {
  const work = { ...OLD, work_commands: 3, work_results: 1 };
  const both = { ...work, other_commands: 2, read_only_commands: 0, commands_floor: true };
  for (const valid of [work, both, { ...work, commands_floor: true }]) {
    expect(readingCoverage(valid)).toEqual(valid);
  }
  for (const bad of [
    { ...OLD, work_commands: 3 },
    { ...OLD, work_results: 1 },
    { ...both, work_results: -1 },
    { ...both, work_results: true },
    { ...both, work_results: 4 },
    { ...work, work_commands: 2 ** 53 },
    { ...work, extra: 1 },
  ]) {
    expect(readingCoverage(bad)).toBeNull();
  }
});
