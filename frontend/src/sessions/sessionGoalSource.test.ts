import { describe, expect, it } from 'vitest';
import { revisionLine } from '../intent/annotation';
import { baselineAt } from '../intent/work';
import { readingShape } from '../drift/shape';
import { annotationOf } from '../intent/annotation';
import { intentLogView } from '../intent/logModel';
import { projectGoal } from '../project/goal';
import { goalCell, sessionsContext } from './rows';
import { firstPromptSource, PROMPT_SENT, PROMPT_SOURCES, SESSION_GOAL } from './intent';
import { goalSourceLine } from '../intent/derive';
import { EXCERPT_READ_WHOLE } from '../intent/sentences';
import { createHeld } from '../intent/held';
import { createAnnouncer } from '../shell/announcer';
import { createFakeClock } from '../transport/testing';

/* A goal the session states itself with `/goal` is adopted words keyed on the moment the command ran,
   like a prompt the reader picked: the places that branch on the closed list must treat it as that. */

describe('the session-goal source', () => {
  it('is one of the closed goal sources', () => {
    expect(PROMPT_SOURCES).toContain(SESSION_GOAL);
    expect(new Set(PROMPT_SOURCES).size).toBe(PROMPT_SOURCES.length);
  });

  it('baselines a saved goal at the moment the command ran, not at the save', () => {
    const annotation = {
      goal: 'the parser handles every token',
      goal_source: SESSION_GOAL,
      goal_source_at: 100,
      goal_saved_at: 400,
      at: 400,
    };
    expect(baselineAt(annotation, null, null)).toBe(100);
  });

  it('says a saved session goal was saved, as a saved prompt is, and not typed', () => {
    const annotation = { revision: 1, revision_count: 1, at: 1000, goal_source: SESSION_GOAL };
    expect(revisionLine(annotation, 1010)).toMatch(/^saved /);
    expect(revisionLine({ ...annotation, goal_source: 'typed' }, 1010)).toMatch(/^typed /);
  });

  /* Every place that names where a goal came from says "/goal" for a session goal, never "your prompt":
     the session page already said "From /goal" while the list said "FROM YOUR PROMPT" (owner feedback,
     2026-10-23). */
  describe('names its source as /goal everywhere', () => {
    const cell = (source: string) =>
      goalCell(
        {
          harness: 'claude',
          sid: 's',
          annotation_goal: 'the parser handles every token',
          annotation_goal_source: source,
        } as never,
        sessionsContext({ annotate: true } as never),
      ).label;

    it('in the Sessions list row', () => {
      expect(cell(SESSION_GOAL)).toBe('Goal · from /goal');
      expect(cell('first-prompt')).toBe('Goal · from your prompt');
      expect(cell('typed')).toBe('Goal · your words');
    });

    it('in the project goal tag', () => {
      const tag = (source: string) =>
        projectGoal(
          { sessions: [], goalKnown: false, goalText: '', goalSrcText: '' } as never,
          { goal: 'words', goal_source: source } as never,
          null,
          null,
        ).typed[0]?.tag;
      expect(tag(SESSION_GOAL)).toBe('Your saved words · from /goal');
      expect(tag('latest-prompt')).toBe('Your saved words · from your prompt');
    });

    it('in the intent log and the reading heading', () => {
      const log = intentLogView({
        payload: { annotate: true },
        board: [],
        rows: [{ harness: 'claude', sid: 's', at: 10, goal: 'words', goal_source: SESSION_GOAL }],
        load: 'read',
      } as never);
      expect(JSON.stringify(log)).toContain('You wrote this with /goal');
      expect(JSON.stringify(log)).not.toContain('Taken from your first prompt');
      const raw = {
        revision_read: 2,
        scope: 'last-turn',
        read_at: 400,
        goal_source: SESSION_GOAL,
        goal_source_at: 100,
        criteria: {
          goal: { result: 'consistent with the evidence read', cites: [], detail: '', clause: 'x' },
        },
      };
      const annotation = annotationOf({
        harness: 'claude',
        sid: 's',
        annotation_goal: 'x',
        annotation_revision: 2,
        annotation_assessment: raw,
      } as never);
      const shape = readingShape(raw, annotation, [] as never, '', false, () => 'typed');
      expect(shape.readClauses.map(([label]) => label)).toContain('GOAL FROM /GOAL');
      expect(shape.criteria[0]?.label).toBe('GOAL FROM /GOAL');
    });
  });
});

/* A session another local Claude Code session started drafts its goal from that message, and every place that
   names the goal's source names the sender, never "your prompt" (#1354). */
describe('the sent-prompt source', () => {
  const ASKED = 'Burn down issue 3 in this checkout and open a pull request';
  const sent = {
    harness: 'claude',
    sid: 's',
    first_prompt: ASKED,
    first_prompt_at: 100,
    first_prompt_control: false,
    first_prompt_sender: 'board-47',
  };
  const context = sessionsContext({ annotate: true } as never);

  it('is one of the closed goal sources, picked only where the row names a sender', () => {
    expect(PROMPT_SOURCES).toContain(PROMPT_SENT);
    expect(firstPromptSource(sent as never)).toBe(PROMPT_SENT);
    expect(firstPromptSource({ ...sent, first_prompt_sender: null } as never)).toBe('first-prompt');
    expect(firstPromptSource({ ...sent, first_prompt_sender: '  ' } as never)).toBe('first-prompt');
  });

  it('drafts under its own source in the Sessions list row', () => {
    const cell = goalCell(sent as never, context);
    expect(cell.label).toBe('Goal · sent by session board-47');
    expect(cell.text).toBe(ASKED);
    expect(goalCell({ ...sent, first_prompt_sender: null } as never, context).label).toBe(
      'Goal · your first prompt',
    );
  });

  it('keeps the sender once saved, and says another session once the row no longer does', () => {
    const saved = { ...sent, annotation_goal: ASKED, annotation_goal_source: PROMPT_SENT };
    expect(goalCell(saved as never, context).label).toBe('Goal · sent by session board-47');
    expect(goalCell({ ...saved, first_prompt_sender: null } as never, context).label).toBe(
      'Goal · sent by another session',
    );
  });

  it('names the message in the goal source line, drafted and saved', () => {
    const line = (session: Record<string, unknown>) => {
      const held = createHeld({ clock: createFakeClock(), announcer: createAnnouncer() });
      return goalSourceLine({
        held,
        payload: { annotate: true },
        session: session as never,
        annotation: annotationOf(session as never),
        contexts: new Map(),
      });
    };
    expect(line(sent)).toBe('Drafted from the message session board-47 sent · not saved');
    const saved = line({ ...sent, annotation_goal: ASKED, annotation_goal_source: PROMPT_SENT });
    expect(saved).toBe('From the message session board-47 sent · saved');
    expect(saved).not.toContain('your');
  });

  it('in the project goal tag, the intent log and the reading heading', () => {
    expect(
      projectGoal(
        { sessions: [], goalKnown: false, goalText: '', goalSrcText: '' } as never,
        { goal: ASKED, goal_source: PROMPT_SENT } as never,
        null,
        null,
      ).typed[0]?.tag,
    ).toBe('Your saved words · sent by another session');
    const log = intentLogView({
      payload: { annotate: true },
      board: [],
      rows: [{ harness: 'claude', sid: 's', at: 10, goal: ASKED, goal_source: PROMPT_SENT }],
      load: 'read',
    } as never);
    expect(JSON.stringify(log)).toContain('Taken from a message another session sent');
    const raw = {
      revision_read: 2,
      scope: 'last-turn',
      read_at: 400,
      goal_source: PROMPT_SENT,
      goal_source_at: 100,
      criteria: {
        goal: { result: 'consistent with the evidence read', cites: [], detail: '', clause: 'x' },
      },
    };
    const annotation = annotationOf({
      harness: 'claude',
      sid: 's',
      annotation_goal: 'x',
      annotation_revision: 2,
      annotation_assessment: raw,
    } as never);
    const shape = readingShape(raw, annotation, [] as never, '', false, () => 'typed');
    expect(shape.criteria[0]?.label).toBe('GOAL SENT BY ANOTHER SESSION');
  });
});

/* The board drafts from the row's first-message preview, its first line under 140 characters. A message the
   preview leaves words out of says it is an excerpt, so a reader does not adopt half a goal unawares (#1474).
   A server that does not publish the flag leaves the line as it was. */
describe('a first-message draft the preview clips', () => {
  const row = {
    harness: 'claude',
    sid: 's',
    first_prompt: 'Fix the build.',
    first_prompt_at: 100,
    first_prompt_control: false,
    first_prompt_sender: null,
  };
  const line = (session: Record<string, unknown>) =>
    goalSourceLine({
      held: createHeld({ clock: createFakeClock(), announcer: createAnnouncer() }),
      payload: { annotate: true },
      session: session as never,
      annotation: annotationOf(session as never),
      contexts: new Map(),
    });

  it('says the draft is an excerpt when the row says words were left out', () => {
    expect(line({ ...row, first_prompt_cut: true })).toBe(
      `Drafted from your first prompt · not saved${EXCERPT_READ_WHOLE}`,
    );
  });

  it('says nothing more for a whole message or a row from an older server', () => {
    expect(line({ ...row, first_prompt_cut: false })).toBe(
      'Drafted from your first prompt · not saved',
    );
    expect(line(row)).toBe('Drafted from your first prompt · not saved');
  });
});
