import { describe, expect, it } from 'vitest';
import collected from '../../test/fixtures/collected-directions.json';
import { conflictCandidates, laterDirections, personAuthored, workEntries } from './work';

/* The owner's ruling of 2026-12-14: the reader's answer to the agent's own question is their words and no
   later direction (docs/design-reading-a-session.md#amended-2026-12-14-owner-an-answer-to-the-agents-question-is-not-a-later-direction).
   The two facts are what the collector published (`test_mid_turn_directions`), placed after a saved goal. */
const SESSION = { harness: 'claude', sid: 's1' };
const GOAL = { goal: 'Ship the queue', goal_saved_at: 900, at: 900, settled_through: null };
const placed = (id: string, at: number, published: typeof collected.answer) => ({
  ...published,
  fact_id: id,
  at,
  source_session: SESSION,
});
const MID_TURN = placed('u2', 1000, collected.mid_turn);
const ANSWER = placed('u3', 1100, collected.answer);
const entries = (...facts: ReturnType<typeof placed>[]) => workEntries(SESSION, { facts });

describe("the reader's answer to the agent's question", () => {
  it('is marked as an answer from its source, and a message typed mid-turn is not', () => {
    const [typed, answer] = entries(MID_TURN, ANSWER);
    expect(answer?.answer).toBe(true);
    expect(typed?.answer).toBeUndefined();
  });

  it("is still the reader's own words", () => {
    const [answer] = entries(ANSWER);
    expect(personAuthored(answer)).toBe(true);
  });

  it('is no later direction, while the message typed before it still is', () => {
    const all = entries(MID_TURN, ANSWER);
    expect(laterDirections(GOAL, all, SESSION, null).map((entry) => entry.id)).toEqual(['u2']);
    expect(conflictCandidates(GOAL, all, SESSION, null).map((entry) => entry.id)).toEqual(['u2']);
  });

  it('leaves nothing to settle when it is the only thing the reader said', () => {
    expect(laterDirections(GOAL, entries(ANSWER), SESSION, null)).toEqual([]);
  });
});
