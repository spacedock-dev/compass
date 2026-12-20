// @vitest-environment node
import { mkdtempSync, readFileSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { expect, it, vi } from 'vitest';
import { parseFocusedSummary, stampModel } from '../api/summary';
import { refusalNote } from './monitor';
import * as observed from '../observed';
import { policyReason } from './route';
import { GLOSSARY, SESSION_LIST_WORDS } from '../language/glossary';
import { PROGRESS_OPTIONS } from '../sessions/filters';
import * as sentences from './sentences';
import {
  REPLY_CUT,
  summaryStamp,
  unlinkedSentence,
  reasonSentence,
  FRESHNESS_UNKNOWN,
  GAP_LINES,
  SUMMARY_RELEVANCE,
  WITHHELD_LINES,
  WITHHELD_TITLES,
  summaryNotes,
  outOfDateLine,
  bulletWords,
  ledeWords,
} from '../sessions/summary';
import {
  BASELINE_OPEN,
  CLAUSE_UNRETAINED,
  LEAN_WORDS,
  PRESS_EVENTS,
  PRESS_LINES,
  UNVERIFIABLE,
} from './sentences';
import {
  ABSENCE_CASES,
  absenceStep,
  STEPS,
  STEP_OF_LEVEL,
  STEP_OF_LINE,
  STEP_OF_WITHHELD,
  withheldStepName,
  type NextControl,
  type StepName,
} from './nextStep';
import { terminalStep } from './terminalNextStep';
import type { DriftCase } from './terminalParity.corpus.test.helper';
import { pageView } from './terminalParity.view.test.helper';

// Inputs are the existing real-server recording; wording is read from the page's own owners.
// COMPASS_WRITE_WORDING_PARITY=1 emits a scratch candidate for review. Python reads the approved fixture.
const path = new URL('../../test/fixtures/terminal-wording.json', import.meta.url);
const recorded = (name: string) =>
  JSON.parse(
    readFileSync(
      new URL(`../../test/fixtures/client-contract/${name}.json`, import.meta.url),
      'utf8',
    ),
  ).response.body;

// The next step the terminal prints under what it shows, from the page's own owner (`nextStep.ts`). A line's
// token is the view's: the producer's `unreadable` reaches the view as `malformed`, a harness that records no
// checks as the limit `route`, and a line with no reason of its own as the empty token.
function terminalNextSteps() {
  const line: Record<string, StepName> = {};
  for (const [token, name] of Object.entries(STEP_OF_LINE)) {
    line[token === 'unreadable' ? 'malformed' : token] = name;
  }
  line['route'] = 'noChecks';
  line[''] = 'runCheckLine';
  const level = STEP_OF_LEVEL;
  const names = Object.keys(STEPS) as StepName[];
  const absence = Object.fromEntries(
    ABSENCE_CASES.map((kind) => [kind, names.find((name) => STEPS[name] === absenceStep(kind))]),
  );
  // The step of a check withheld while AI use is paused, where it differs from the unpaused one: the page's
  // Resume AI use, which the terminal words as the board's.
  const paused: Record<string, StepName> = {};
  for (const token of [...Object.keys(STEP_OF_WITHHELD), '']) {
    const name = withheldStepName(token, true);
    if (name !== withheldStepName(token)) paused[token] = name;
  }
  // Paseo can edit a goal and prepare a correction. Other actions point back to the board.
  const panelWords: Partial<Record<StepName, string>> = {
    settleDirection:
      "You sent a later message. If it changes your goal, edit the goal to include it. If it doesn't, keep the goal on the Compass board. Then check progress again.",
    addLine: 'Edit the goal to say what done looks like, then check progress again.',
    raisePrompt:
      'Raise the Prompt size limit in Settings on the board so the check reads more of the record, then check progress again. A larger check uses more of your AI allowance.',
    lowerPrompt:
      'Lower the Prompt size limit in Settings on the board so the session fits in one check, then check progress again.',
    rewriteLine:
      'On the Compass board, reword the line to say what the work should show, then check progress again.',
    nameFolder: 'Name a folder in your goal if you want Compass to weigh where files went.',
    loadEntry:
      'Open the session on the Compass board and use Show more to load the entry this finding cites.',
    steerBack: 'Use Put in composer to prepare a correction. Review it before you send it.',
    reloadUpdate: 'Reload the panel. If it still shows this, update Compass.',
    noSavedGoalState: 'Reload the panel. If Compass still cannot tell, restart it.',
  };
  // The panel's own goal editor settles a later direction and says what done looks like.
  const panelControls: Partial<Record<StepName, NextControl>> = {
    settleDirection: 'goal-editor',
    addLine: 'goal-editor',
  };
  return {
    board: STEPS,
    panel: Object.fromEntries(
      names.map((name) => [
        name,
        {
          sentence:
            panelWords[name] ?? STEPS[name].sentence.replace('on this page', 'in this panel'),
          control:
            name === 'rewriteLine' || name === 'checkFirst'
              ? null
              : (panelControls[name] ?? STEPS[name].control),
        },
      ]),
    ),
    // Said once, after the panel card's step where no check shows the work done, on a harness that gets a
    // level. Codex gets none.
    panelLevelNote: {
      sentence:
        'Compass needs recorded evidence of the outcome, such as a passing test, before it gives a level.',
      steps: ['runCheck', 'runCheckLine', 'addLine'],
    },
    absence,
    steps: Object.fromEntries([...names].sort().map((name) => [name, terminalStep(name)])),
    line,
    withheld: STEP_OF_WITHHELD,
    withheldPaused: paused,
    level,
    fallback: 'tryAgain',
  };
}

// The sample summary was recorded from the session described in sample-session/README.md.
// Cases change only coverage/freshness metadata, keeping its real blocks and words. The page
// parser and derivations write every expected sentence; no expected wording is authored here.
function summaryCases() {
  const sample = JSON.parse(
    readFileSync(new URL('../sample/session.fixture.json', import.meta.url), 'utf8'),
  );
  const base = sample.context.sources.summary;
  const sources = [
    'source_bytes',
    'source_time',
    'source_memory',
    'source_stalled',
    'source_changed',
    'oversized_line',
    'unreadable_record',
    'unreadable_subagent',
  ];
  const coverage = structuredClone(base);
  coverage.coverage.start_offset = 1;
  coverage.coverage.agent_replies = 'not_read';
  coverage.coverage.unread = sources.map((reason) => ({ reason }));
  coverage.blocks[0].span = {
    text_version: 1,
    first_offset: 1,
    first_total: 2,
    last_offset: 1,
    last_total: 2,
  };
  coverage.blocks[1].gap = true;
  coverage.blocks[1].reason = 'stopped';
  const fragmented = structuredClone(coverage);
  fragmented.blocks = [fragmented.blocks[0]];
  const notes = [base, coverage, fragmented].map((input) => {
    const summary = parseFocusedSummary({ sources: { summary: input } })?.summary;
    if (!summary) throw new Error('recorded summary could not be read');
    return {
      input: {
        coverage: input.coverage,
        blocks: input.blocks.map((block: { span?: unknown; gap?: unknown; reason?: unknown }) => ({
          span: block.span,
          gap: block.gap,
          reason: block.reason,
        })),
      },
      expected: summaryNotes(summary, ''),
    };
  });
  const freshness = [
    { kind: 'unchanged', action: 'update', new_entries: 0, affected_blocks: [] },
    { kind: 'appended', action: 'update', new_entries: 2, affected_blocks: [] },
    { kind: 'appended', action: 'update', new_entries: 1, affected_blocks: [] },
    { kind: 'appended', action: 'update', new_entries: 0, affected_blocks: [] },
  ].map((report) => {
    const input = { ...base, out_of_date: report };
    const summary = parseFocusedSummary({ sources: { summary: input } })?.summary;
    if (!summary) throw new Error('recorded summary could not be read');
    return {
      input: { made_at: input.made_at, out_of_date: input.out_of_date },
      expected: outOfDateLine(summary, { grant: null, harness: 'claude', largest: null })?.sentence,
    };
  });
  const bullets = base.blocks
    .flatMap((block: { phases: { bullets: { kind: string; text: unknown }[] }[] }) =>
      block.phases.flatMap((phase) => phase.bullets),
    )
    .filter((bullet: { text: unknown }) => typeof bullet.text === 'string')
    .map((input: { kind: string; text: string }) => ({
      input,
      expected: bulletWords(input.kind, input.text),
    }));
  const stamps = ['complete', 'running', 'stopping'].map((state) => {
    const input = { ...base, job: { ...base.job, state } };
    const summary = parseFocusedSummary({ sources: { summary: input } })?.summary;
    if (!summary) throw new Error('recorded summary could not be read');
    return {
      input: { model_stamp: input.model_stamp, made_at: input.made_at, job: input.job },
      expected: summaryStamp(summary, state !== 'complete', stampModel(input.model_stamp)),
    };
  });
  return {
    stamps,
    replyCut: REPLY_CUT,
    unlinked: [1, 3].map((count) => ({ count, expected: unlinkedSentence(count) })),
    ledeReasons: Object.fromEntries(
      ['stopped', 'bytes', 'ceiling', 'refused'].map((reason) => [
        reason,
        reasonSentence(reason, { grant: null, harness: 'claude', largest: null }),
      ]),
    ),
    jobReasons: Object.fromEntries(
      ['permission-unconfirmed', 'settings-refused'].map((reason) => [
        reason,
        reasonSentence(reason, { grant: null, harness: 'claude', largest: null }),
      ]),
    ),
    notes,
    freshness,
    bullets,
    lede: { input: base.lede.text, expected: ledeWords(base.lede.text) },
  };
}

function localPageReasons() {
  const actions = readFileSync(new URL('./actions.ts', import.meta.url), 'utf8');
  const route = readFileSync(new URL('./route.ts', import.meta.url), 'utf8');
  const adoption = actions
    .split("if (answer?.['adoption_refused'])")[1]
    ?.match(/note\.message\s*=\s*'([^']+)'/);
  const beforeFinally =
    actions.split("if (answer?.['adoption_refused'])")[1]?.split('} catch')[0] ?? '';
  const messages = [...beforeFinally.matchAll(/note\.message\s*=\s*'([^']+)'/g)];
  const prompt = route
    .split('if (candidate && candidate.at === null)')[1]
    ?.match(/return '([^']+)'/);
  if (!adoption || !prompt || !messages.length)
    throw new Error('page reply wording moved; rebind its owner');
  return {
    ADOPTION_REFUSED: adoption[1],
    NOTHING_PRODUCED: messages.at(-1)?.[1],
    PROMPT_TIME_UNPUBLISHED: prompt[1],
  };
}

it('a person reads the page wording and derived reading in their terminal', () => {
  const clock = vi.spyOn(observed, 'clock').mockReturnValue('03:04');
  try {
    const payload = recorded('data-focused-drift');
    const context = recorded('context-focused-drift');
    const session = payload.sessions[0];
    const mediumPayload = recorded('data-focused-drift-medium');
    const mediumContext = recorded('context-focused-drift-medium');
    const actual = {
      mediumView: pageView({
        session: mediumPayload.sessions[0],
        payload: mediumPayload,
        context: mediumContext,
      } as DriftCase),
      provenance: 'scripts/regen_client_fixtures.py: drift_view_scenario',
      view: pageView({ session, payload, context } as DriftCase),
      drift: {
        press: PRESS_LINES,
        pressEvents: PRESS_EVENTS,
        heading: SESSION_LIST_WORDS.progressCheck,
        outOfDate: GLOSSARY.outOfDate.plain,
        earlierLevel: GLOSSARY.earlierLevel.plain,
        controls: [GLOSSARY.checkProgress.shown, GLOSSARY.checkProgressAgain.shown],
        levels: {
          none_or_low: GLOSSARY.onTrack.plain,
          ...Object.fromEntries(
            PROGRESS_OPTIONS.slice(0, 3).map(({ value, label }) => [value, label]),
          ),
          not_enough: GLOSSARY.tooEarlyToTell.plain,
        },
        why: { 'baseline-open': BASELINE_OPEN },
        lean: LEAN_WORDS,
        nextSteps: terminalNextSteps(),
        clause: CLAUSE_UNRETAINED,
        unverifiable: UNVERIFIABLE,
        reasons: {
          ...localPageReasons(),
          MODEL_UNREAD: sentences.MODEL_UNREAD,
          MODEL_OFF: sentences.MODEL_OFF,
          ROUTE_UNREAD: sentences.ROUTE_UNREAD,
          READINGS_OFF: policyReason({ off: true, reason: 'model-calls-paused' }),
          STORE_BUSY: sentences.STORE_BUSY_PRESS,
          STORE_UNUSABLE: sentences.STORE_UNREADABLE_PRESS,
          POLICY_UNREADABLE: policyReason({ reason: 'store-unavailable' }),
          RECORD_CHANGED: sentences.BLOCKER_LINES['record-changed'],
          LATER_DIRECTION_HELD: sentences.BLOCKER_LINES['later-direction'],
        },
      },
      monitor: { 'settings-refused': refusalNote('settings-refused') },
      summary: {
        withheld: WITHHELD_LINES,
        gaps: GAP_LINES,
        titles: WITHHELD_TITLES,
        unknown: FRESHNESS_UNKNOWN,
        relevance: SUMMARY_RELEVANCE,
        ...summaryCases(),
      },
      // The Sessions goal cell's label over saved outcome lines and no goal, which `--sessions` repeats.
      goalCell: { doneLooksLike: GLOSSARY.doneLooksLike.plain },
    };
    if (process.env['COMPASS_WRITE_WORDING_PARITY'] === '1') {
      const candidate = join(
        mkdtempSync(join(tmpdir(), 'compass-terminal-wording-')),
        'terminal-wording.json',
      );
      writeFileSync(candidate, `${JSON.stringify(actual, null, 2)}\n`);
      console.info(`Wording candidate: ${candidate}`);
      return;
    }
    const expected = JSON.parse(readFileSync(path, 'utf8'));
    expect(JSON.parse(JSON.stringify(actual))).toEqual(expected);
  } finally {
    clock.mockRestore();
  }
});
