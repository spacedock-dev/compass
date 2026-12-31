/* The sentences the Drift section owns, one home each. The page owns every sentence of a reading's rows:
   the producer's `why` is a closed token and its prose never reaches the page through a field. Ported from
   the legacy cockpit verbatim, and held to it by `shape.differential.test.ts`, which walks the producer's
   token set against this table. */

/* Where to look when the settings check every Claude Code lane shares refuses a call (`settings-refused`): the
   sources that check reads are the managed ones and the config folder, never the reader's own settings.json
   ([SECURITY.md](../../../SECURITY.md#claude-code-reading-calls)). Find goal, a summary and the Live monitor end
   their refusal with it. It names the common causes and names the guide that lists the rest, because the
   check refuses on more than a sentence can list. */
export const CLAUDE_SETTINGS_LOOK =
  'Check the Claude Code settings your organization manages (for example apiKeyHelper, a login gateway, or telemetry that logs prompts or replies) and the folder CLAUDE_CONFIG_DIR names. Claude Code also refuses readings while its managed-mcp.json file exists. The guide "When Claude Code settings stop a check" lists every cause.';

export const DEPARTURE = 'departure';
export const CONSISTENT = 'consistent with the evidence read';
export const UNVERIFIABLE = 'not verifiable from available evidence';
/* `reading_wording.RESULT_UNSUPPORTED`: the claims question's own fourth result, never a departure, and only ever
   on the claims row. */
export const UNSUPPORTED = 'not shown by the record';
export const NOT_REACHED = 'not reached at this stop';
/* `reading_wording.RESULT_GOAL_UNCLEAR`: the model read the goal, and the outcome lines if any, before the session
   and found no end state to read the work against. The goal row's alone, and it stands in place of a level:
   `levels.REASON_GOAL_UNCLEAR` is the reason the level carries. */
export const GOAL_UNCLEAR_RESULT = 'goal too vague to analyze against';
export const RESULTS: readonly string[] = [
  DEPARTURE,
  CONSISTENT,
  UNVERIFIABLE,
  UNSUPPORTED,
  NOT_REACHED,
  GOAL_UNCLEAR_RESULT,
];
/* The warning under the Goal field, in Compass's voice (owner, 2026-10-22). Its one home: the level's
   blocker line below says it too, so the sentence cannot drift between the two. */
export const GOAL_UNCLEAR =
  'This goal is too vague to analyze against. Rewrite it with what should be true when the work is done, then try again.';
/* The Drift card's own answer over a refused goal, where a level would stand. */
export const GOAL_UNCLEAR_VERDICT = 'No level: the goal is too vague to analyze against.';
export const CLAIMS = 'claims';

/* The published shape, spelt once on each side: a producer and a renderer disagreeing about a key name
   without either noticing is the measured failure. */
export const CRITERION_KEYS: readonly string[] = [
  'result',
  'cites',
  'detail',
  'clause',
  'why',
  'lean',
];

/* Which way a Can't tell row leans, when the model said so beside its own `unverifiable`: the producer's
   `reading_records.LEAN_TOKENS`. Never a verdict: no level, pill, footer, Steer back or earlier departure reads it, and
   the words always say low confidence and never the progress words
   ([owner ruling, 2026-12-01](../../../docs/design-reading-a-session.md#owner-ruling-2026-12-01-a-tentative-lean-beside-cant-tell)). */
export const LEAN_TOKENS: readonly string[] = ['departure', 'consistent'];
export const LEAN_WORDS: Readonly<Record<string, string>> = {
  departure: 'Leaning: away from your goal · low confidence',
  consistent: 'Leaning: in line with your goal · low confidence',
};

export const ASSISTANT_ONLY =
  'Nothing cited here demonstrates that the requested output exists; each entry describes or asks for the work rather than showing it.';
export const UNCITED = 'Nothing resolvable was cited, so there is no entry to read this against.';

/* A reading cites what its press read, which can reach past the entries the board holds. A finished press
   reads older pages for it (`resolve`), within a page cap; where that stops short, the row says so and the
   reader's Show more, under the list, is what may resolve it. "May": the entry could also be newer than the
   last poll, or not a message the record pages return. */
export function unloadedCites(count: number): string {
  return count === 1
    ? 'This reading cites an entry that is not listed. Show more, under the list, may load it.'
    : `This reading cites ${String(count)} entries that are not listed. Show more, under the list, may load them.`;
}
/* What a press of a cited number or Load the cited entries found it could not list, once every page it may
   read has been read. Only a read that reached the record's start may say the record does not list it; one
   that stopped short (the page cap, a failed page) says Show more may still load it, as `unloadedCites` does. */
export function missingCites(count: number, reason: 'start' | 'stopped' | 'unshown'): string {
  if (reason === 'unshown')
    return 'The entries this finding cites are loaded, but none is marked in the list: they fall outside what this reading read, or its stated limit sets them aside.';
  if (reason === 'stopped')
    return count === 1
      ? 'An entry this finding cites could not be loaded: the read stopped before the start of the record. Show more, under the list, may load it.'
      : `${String(count)} entries this finding cites could not be loaded: the read stopped before the start of the record. Show more, under the list, may load them.`;
  return count === 1
    ? 'An entry this finding cites could not be loaded: the record read for this session does not list it.'
    : `${String(count)} entries this finding cites could not be loaded: the record read for this session does not list them.`;
}
export const BASELINE_OPEN =
  'You have given a later direction that is still unsettled, so this reads against a baseline that may not be the one you want.';
export const CLAUSE_UNRETAINED = 'the words of the revision this reading read are not retained';
export const UNKNOWN_KEY =
  'This board cannot read the reading it was given: it carries a field this build does not know. Nothing from it is shown, because a reading half-read is not a reading.';
export const SAVE_STEP = 'Save a goal above to check progress.';
export const NO_WORDS = `Nothing has been typed for this session, so there is nothing to read it against. ${SAVE_STEP}`;
export const MODEL_UNREAD =
  'Reading availability has not been read, so no reading can be offered. Compass asks again with the next update.';
export const JOB_TITLE = 'Checking progress';
/* The title over a run that keeps the last result in view, dimmed, until the new one lands. */
export const JOB_TITLE_AGAIN = 'Reading again';
export const JOB_NOTE = 'You can keep working. The result will appear here.';
export const JOB_NOTE_SO_FAR = 'Reads only the work so far. The result will appear here.';
export const CANCEL_FAILED =
  'Could not confirm the cancel. The analysis may still be running; refresh to check.';
export const MODEL_OFF =
  'Model calls are off for this run. Restart without --no-observer-model or its alias --no-harness-usage to allow a reading.';
/* The same refusal on the first layer, where CLI flags stay in technical details. */
export const MODEL_OFF_PLAIN =
  'Model calls are off for this run. Restart Compass with model calls enabled.';
export const UNAUTHORIZED =
  'Progress checks are unavailable in this build because the required accuracy check has not been recorded. It waits on a later release; nothing on this page lifts it.';
export const ANNOTATIONS_OFF =
  'Annotations are off for this run. Start without --no-annotations to type a goal and an expected output here.';
export const ROUTE_UNREAD =
  'Who would read this session is not published, so no analysis is offered. Compass asks again with the next update.';
export const PROVIDER_CHANGED =
  'The reader for this session changed since this page was drawn, so nothing was sent; read who reads it now and press again.';
export const DESTINATION_CHANGED =
  'Where this session would be sent changed since this page was drawn, so nothing was sent; read where it goes now and press again.';

/* Which kind of absence each refusal is. Never on a paragraph that is not an absence: the class also
   carries rules, offers and results, and tagging them all would make the attribute a structurally present
   default that measures nothing about the session. */
export const REFUSAL_ABSENCE: ReadonlyMap<string, string> = new Map([
  [ROUTE_UNREAD, 'not-observed'],
  [NO_WORDS, 'waiting-on-you'],
  [MODEL_UNREAD, 'not-observed'],
  [MODEL_OFF, 'run-config'],
  [MODEL_OFF_PLAIN, 'run-config'],
  [UNAUTHORIZED, 'run-config'],
  [ANNOTATIONS_OFF, 'run-config'],
]);

export const DERIVED_ONLY =
  "Rests only on Compass's own summary of this session, which is not evidence about it.";
export const OWN_WORDS_ONLY =
  'Rests only on what you asked for, which is the request rather than the work.';
export const MALFORMED = 'The reading did not return a usable result for this constraint.';
export const NOT_ASKED =
  'This constraint was not put to the reading when it was made, so no verdict on it was asked for.';
export const VERDICT_STATED =
  "The reading's explanation stated whether the work landed, which is a verdict the evidence read does not license, so its result was withdrawn.";
/* Not "The check it cited": `reading_rules._evidence_rules` empties the published cites whenever it withdraws a
   verdict, so the page cannot tell a check that does not show the line from a write, or nothing, that was
   cited instead. Owner, 2026-10-14. */
export const CHECK_DOES_NOT_SHOW_IT =
  'What it cited does not show this: a departure needs its latest run failing, and a consistent its latest run passing with no change after it, both after the words you saved.';
export const CHANGED_AFTER_CHECK =
  'The check it cited passed, and a later command may have changed files, so it does not show this.';
export const CHECK_READ_INCOMPLETE =
  'The check passed, but part of the work record was not read, so it does not show this.';
export const CHECKS_NOT_READ =
  'No check this session recorded had room in the reading, so your expected output was not put to it.';
export const TELLS_THE_PERSON =
  'This line is about what the agent told you, and the analysis rested it on no message the agent wrote, so it reads as not verifiable.';
export const FAILED_CHECK_ON_RECORD =
  'A check this session ran failed after the words you saved, and this rests on no check that passed, so it reads as not verifiable.';
export const FAILED_CHECK_UNREAD =
  'A check that failed was not read, because the reading had no room for it, so nothing here says the output is consistent.';
export const CLAIM_RECORD_UNREAD =
  "Not all of this session's checks were read, so the analysis cannot say the record does not show what the agent said.";
/* The stored token of an outcome line the producer settled from a recorded write (`reading_wording.WHY_RECORDED_WRITE`).
   Unlike every other token it is on a verdict that stands, so this sentence is only ever the reason a page that
   does not hold the write it cites gives for withdrawing it. */
export const RECORDED_WRITE = 'recorded-write';
export const RECORDED_WRITE_UNHELD =
  'Compass settled this from a file write it recorded, and this page does not hold that entry, so it reads as not verifiable.';
/* The same for a "don't push" line departed on a passing push the code matched (`reading_wording.WHY_RECORDED_COMMAND`):
   the command is the evidence, and a page that does not hold that entry gives this as the reason it withdrew it. */
export const RECORDED_COMMAND = 'recorded-command';
export const RECORDED_COMMAND_UNHELD =
  'Compass settled this from a push it recorded, and this page does not hold that entry, so it reads as not verifiable.';
export const CLAIM_UNCITED =
  "The analysis did not cite the agent's message and, for a contradiction or a match, the entry it compared it with, so it reads as not verifiable.";

/* Why a stored row is `not verifiable`, token to sentence (`reading_wording.WHY_TOKENS`). Consulted only where the
   page's own derivation left a `not verifiable` row without a reason: the live rules stay authoritative, and
   a stored reason never overrides a result derived from evidence the page holds. */
export const LONG_RECONCILIATION_COVERAGE =
  'Some agent messages could not fit the final comparison. This line cannot be judged from that partial comparison.';
/* Saved long diagnostics use the same outcome wording as the server's withheld result. */
export const LONG_INTERRUPTED =
  'Compass stopped before this progress check outcome was saved. No new result is shown. Any recorded calls remain counted, and a fresh press is the only retry.';
export const LONG_INTERRUPTED_OLDER =
  'Earlier reading, saved before the interrupted progress check.';
export const LONG_INCOMPLETE =
  'The long progress check could not cover the saved work well enough to produce a new result. Any recorded calls remain counted, and a fresh press is the only retry.';
export const LONG_WITHHELD = {
  'long-incomplete': LONG_INCOMPLETE,
  'long-interrupted': LONG_INTERRUPTED,
} as const;
export const LONG_LATEST_OLDER = 'Earlier reading, saved before the latest long analysis.';
export const LONG_STAGE = {
  source: 'Long analysis: collecting source.',
  evidence: 'Long analysis: reading evidence.',
  reconciliation: 'Long analysis: final comparison.',
  publication: 'Long analysis: saving outcome.',
} as const;
export const LONG_OUTCOME = {
  pending: 'Long analysis has no saved outcome yet.',
  completed: 'Long analysis saved a result. Its findings apply only to the work it could assess.',
  partial: 'Long analysis saved a partial result. Some saved work could not be assessed.',
  withheld: 'Long analysis did not produce a new result.',
  cancelled: 'The long analysis was cancelled. No new result is shown.',
  interrupted: LONG_INTERRUPTED,
} as const;

/* The closed copy of a failed Claude Code call, under Show technical details. Composed from closed
   labels and numbers only: Compass keeps none of the CLI's words, which can repeat what was sent.
   The estimate can sit under the limit when the server refused anyway, so it claims no "over", and
   the status may come from a gateway rather than the model provider.
   [The ruling](../../../docs/design-reading-a-session.md#owner-ruling-2026-12-01-the-next-press-reads-less)
   [The smaller size lasts](../../../docs/design-reading-a-session.md#owner-ruling-2026-12-02-the-smaller-size-lasts) */
const thousands = (value: number): string => value.toLocaleString('en-US');
export const CHECK_FAILURE = {
  reported: (tokens: number, limit: number) =>
    `Claude Code estimated this check at about ${thousands(tokens)} tokens; its limit is ${thousands(limit)}.`,
  status: (status: number) =>
    `Claude Code reported HTTP status ${String(status)} from the server it called.`,
  exit: (code: number, source: 'stdout' | 'stderr' | 'none') =>
    source === 'none'
      ? `Claude Code exited with code ${String(code)}. Nothing it printed matched a message Compass recognises, so there are no other details.`
      : `Claude Code exited with code ${String(code)}. Compass read these details from its ${source === 'stdout' ? 'standard output' : 'standard error'}.`,
  recognised: 'Recognised message:',
  noWords: "Compass keeps none of Claude Code's own words, because they can repeat what was sent.",
  learnedSizing: (sized: number, limit: number, when: string) =>
    `This check read at most ${thousands(sized)} bytes of the session because Claude Code reported a limit of ${thousands(limit)} tokens on ${when}. Change the Prompt size limit to try a different size.`,
  sized: (sized: number, configured: number, limit: number) =>
    `This check read at most ${thousands(sized)} bytes of the session. The Prompt size limit at the time was ${thousands(configured)} bytes, and an earlier check went over Claude Code's limit of ${thousands(limit)} tokens.`,
  activeSizing: (sized: number, configured: number, limit: number) =>
    `When you use Check progress with Claude Code, its prompt will be at most ${thousands(sized)} bytes until you change the Prompt size limit. The current limit is ${thousands(configured)} bytes, and an earlier check went over Claude Code's limit of ${thousands(limit)} tokens.`,
} as const;

export const STORED_WHY: Readonly<Record<string, string>> = {
  'not-asked': NOT_ASKED,
  'lines-no-room': "Not asked: your goal and lines did not fit in this reading's prompt.",
  unreadable: MALFORMED,
  uncited: UNCITED,
  'no-work-shown': ASSISTANT_ONLY,
  'board-quoting-itself': DERIVED_ONLY,
  uncorroborated: OWN_WORDS_ONLY,
  'verdict-stated': VERDICT_STATED,
  'check-does-not-show-it': CHECK_DOES_NOT_SHOW_IT,
  'failed-check-unread': FAILED_CHECK_UNREAD,
  'changed-after-check': CHANGED_AFTER_CHECK,
  'check-read-incomplete': CHECK_READ_INCOMPLETE,
  'checks-not-read': CHECKS_NOT_READ,
  'tells-the-person': TELLS_THE_PERSON,
  'failed-check-on-record': FAILED_CHECK_ON_RECORD,
  'claim-uncited': CLAIM_UNCITED,
  'claim-record-unread': CLAIM_RECORD_UNREAD,
  [RECORDED_WRITE]: RECORDED_WRITE_UNHELD,
  [RECORDED_COMMAND]: RECORDED_COMMAND_UNHELD,
  'long-reconciliation-coverage': LONG_RECONCILIATION_COVERAGE,
};

/* The harness's own "goal met" verdict, and Compass's test of it (`reading.GOAL_VERDICT_*`). The verdict is
   always the harness's claim and the sentences here are Compass's: the producer's `check` and `why` are
   closed tokens, and its prose never reaches the page through them. A claim never moves a level and is never
   a passing check, and the sentences say so where a reader might take it for either
   ([DEC-26](../../../docs/design-reading-a-session.md#amended-2026-10-22-a-goal-met-verdict-is-a-claim)). */
export const GOAL_VERDICT_KEYS: readonly string[] = ['at', 'check', 'why', 'cites'];
/* A dispute that rests on a file taken away names the file and the moment, both or neither. */
export const GOAL_VERDICT_REMOVAL_KEYS: readonly string[] = ['path', 'changed_at'];
export const GOAL_VERDICT_REMOVAL_WHYS: readonly string[] = ['deleted-after', 'moved-after'];
/* The text the reason quotes was found in a recorded check's output: the count of distinct quoted spans
   found comes alone, with its own token (never in a payload as the text, only as how many). */
export const GOAL_VERDICT_QUOTED_KEYS: readonly string[] = ['quoted'];
export const GOAL_VERDICT_QUOTED_WHY = 'quoted-in-check';
export const GOAL_VERDICT_QUOTED_MAX = 8;
export const GOAL_VERDICT_CHECKS: readonly string[] = ['agrees', 'disputed', 'unconfirmed'];
export const GOAL_VERDICT_WHY: Readonly<Record<string, string>> = {
  'written-before': 'the file its reason names is recorded as written before the verdict',
  'passed-before': 'a check of the kind its reason names is recorded as passing before the verdict',
  'pr-created-before':
    'the pull request its reason names is recorded as created before the verdict',
  'ci-passed':
    'the pull request its reason names had every check that counts pass on this session’s commit',
  'ci-passed-config-changed': 'CI passed, and the session changed its CI configuration',
  'written-after': 'the file its reason names was written again after the verdict',
  'deleted-after': 'a file its reason or the goal names was deleted after the verdict',
  'moved-after': 'a file its reason or the goal names was moved away after the verdict',
  'check-failed': 'a check of the kind its reason names has a failing latest run',
  'quoted-in-check': 'the quoted text is in the output of a check Compass recorded',
  'not-found': 'the record Compass read does not show what its reason names',
  'nothing-checkable': 'its reason names no file or check Compass can look for',
};
/* The same answers for a claim that gives no reason (every Codex verdict), which the reading tests against what
   the goal names instead; "its reason" would describe words the harness never wrote. */
export const GOAL_VERDICT_WHY_GOAL: Readonly<Record<string, string>> = {
  'written-before': 'the file the goal names is recorded as written before the verdict',
  'passed-before': 'a check of the kind the goal names is recorded as passing before the verdict',
  'pr-created-before': 'the pull request the goal names is recorded as created before the verdict',
  'ci-passed':
    'the pull request the goal names had every check that counts pass on this session’s commit',
  'ci-passed-config-changed': 'CI passed, and the session changed its CI configuration',
  'written-after': 'the file the goal names was written again after the verdict',
  'deleted-after': 'a file the goal names was deleted after the verdict',
  'moved-after': 'a file the goal names was moved away after the verdict',
  'check-failed': 'a check of the kind the goal names has a failing latest run',
  'quoted-in-check': 'the quoted text is in the output of a check Compass recorded',
  'not-found': 'the record Compass read does not show what the goal names',
  'nothing-checkable':
    'the claim gives no reason, and the goal names no file or check Compass can look for',
};
/* The pull request's CI checks a press read from GitHub (`ci_read`), as the stored record holds them. The
   tokens are the producer's closed sets, and the sentences are Compass's: nothing the CLI said reaches the
   page through them
   ([DEC-30](../../../docs/design-reading-a-session.md#dec-30-compass-may-read-a-pull-requests-ci-state-when-the-reader-presses-analyze)). */
export const CI_BUCKETS: readonly string[] = ['pass', 'fail', 'pending', 'skipping', 'cancel'];
export const CI_SOURCES: readonly string[] = ['goal', 'record'];
export const CI_READ_ERRORS: Readonly<Record<string, string>> = {
  'gh-missing': 'the gh command was not found on this machine',
  'gh-signed-out': 'gh is not signed in, so run gh auth login to let Compass read them',
  'pull-request-not-found': 'GitHub does not show that pull request to your gh login',
  'rate-limited': 'GitHub is rate limiting your gh login',
  timeout: 'GitHub did not answer in time',
  'unreadable-output': 'gh answered in a shape Compass does not read',
  'gh-failed': 'gh failed',
  'glab-missing': 'the glab command was not found on this machine',
  'glab-signed-out': 'glab is not signed in, so run glab auth login to let Compass read them',
  'glab-failed': 'glab failed',
  'glab-config-unusable':
    'glab’s config file could not be used; it was refused, unreadable, or GLAB_CONFIG_DIR points elsewhere',
  'host-not-configured': 'glab’s own configuration does not name that GitLab host',
  'no-session-folder':
    'no folder is known for this session, so the pull request’s commit could not be matched to it',
  'no-session-commit':
    'the commit this session is on could not be read (git is off or the folder is not a repository), so the pull request’s commit could not be matched to it',
};
/* The three tokens both providers share, worded for GitLab. */
const CI_READ_ERRORS_GITLAB: Readonly<Record<string, string>> = {
  'pull-request-not-found': 'GitLab does not show that merge request to your glab login',
  'rate-limited': 'GitLab is rate limiting your glab login',
  timeout: 'GitLab did not answer in time',
  'unreadable-output': 'glab answered in a shape Compass does not read',
  'no-session-folder':
    'no folder is known for this session, so the merge request’s pipeline commit could not be matched to it',
  'no-session-commit':
    'the commit this session is on could not be read (git is off or the folder is not a repository), so the merge request’s pipeline commit could not be matched to it',
};
export type CiProvider = 'GitHub' | 'GitLab';
/* Which provider a stored repository names. A GitLab one is stored as `host/group/project`, and no GitHub
   owner holds a dot (`ci_read.host_of`). */
export const ciProvider = (repository: string): CiProvider =>
  repository.split('/')[0]?.includes('.') ? 'GitLab' : 'GitHub';
/* The provider the verdict's own words name when no CI read is stored: a GitLab merge request URL, or an
   `MR`/merge request wording with no `PR`/pull request beside it. Anything else says GitHub's word.
   `MR` is read in capitals only, as the producer reads it (`_REMOTE_CLAUSE`), because "Mr Smith" and "Mrs Smith"
   are people. GitLab's own `!N` number is read in any case, since no other tracker writes it. */
export const requestProviderOf = (text: string): CiProvider => {
  if (/\/-\/merge_requests\/\d/.test(text)) return 'GitLab';
  const merge =
    /\bMRs?\b/.test(text) || /\bmrs?\s*!\d/i.test(text) || /\bmerge\s+requests?\b/i.test(text);
  const pull = /\b(?:PRs?|pull\s+requests?)\b|\/pull\/\d/i.test(text);
  return merge && !pull ? 'GitLab' : 'GitHub';
};
export const ciReadReason = (token: string, provider: CiProvider): string =>
  (provider === 'GitLab' ? CI_READ_ERRORS_GITLAB[token] : undefined) ??
  CI_READ_ERRORS[token] ??
  token;
/* The merge request GitLab numbers with a bang, and a pull request GitHub numbers with a hash. */
export const ciRequestName = (repository: string, number: number): string =>
  `${repository}${ciProvider(repository) === 'GitLab' ? '!' : '#'}${String(number)}`;
export const ciReadLabel = (provider: CiProvider): string =>
  provider === 'GitLab' ? 'Merge request checks' : 'Pull request checks';
/* The entry a stored CI check is, as the producer's fact words it (`ci_read.facts`), so a citation of one
   resolves on this page as it did when the reading was made. */
export const CI_ENTRY_SOURCE = 'GitHub pull request check, read by Compass · recorded';
export const CI_ENTRY_SOURCE_GITLAB =
  'GitLab merge request pipeline job, read by Compass · recorded';
export const CI_ENTRY_WORDS: Readonly<Record<string, string>> = {
  pass: 'passed on the pull request',
  fail: 'failed on the pull request',
  pending: 'still running on the pull request',
  skipping: 'skipped on the pull request',
  cancel: 'cancelled on the pull request',
};
export const CI_ENTRY_WORDS_GITLAB: Readonly<Record<string, string>> = {
  pass: 'passed on the merge request',
  fail: 'failed on the merge request',
  pending: 'still running on the merge request',
  skipping: 'skipped on the merge request',
  cancel: 'cancelled on the merge request',
};
export const CI_ENTRY_RESULT: Readonly<Record<string, string>> = {
  pass: 'passed',
  fail: 'failed',
  pending: 'pending',
  skipping: 'skipped',
  cancel: 'cancelled',
};
export const CI_ENTRY_KIND = 'GitHub check';
export const ciEntryKind = (by: string): string => (by === 'gitlab' ? 'GitLab job' : CI_ENTRY_KIND);
export const CI_BUCKET_WORDS: Readonly<Record<string, string>> = {
  pass: 'passed',
  fail: 'failed',
  pending: 'still running',
  skipping: 'skipped',
  cancel: 'cancelled',
};
export const ciReadFailed = (reason: string, provider: CiProvider = 'GitHub'): string =>
  `${provider === 'GitLab' ? 'Merge request' : 'Pull request'} checks were not read from ${provider}: ${reason}.`;
export const ciReadFrom = (
  at: string,
  pr: string,
  counts: string,
  provider: CiProvider = 'GitHub',
): string => `Read from ${provider} at ${at}: ${pr}, ${counts}.`;
export const CI_NO_CHECKS = 'no checks reported';
export const CI_SETTLES = 'Every check that counts passed on this session’s commit.';
export const CI_FAILING = 'A failing check on this session’s commit counts against the work.';
/* A pull request merged by a commit the session folder's history holds (`ci_read`'s `merged_in`): its head is
   not the folder's commit, but what it ran is in the session's branch. */
export const CI_MERGED_IN =
  'The pull request was merged into this session’s branch, so its checks count.';
export const CI_SETTLES_MERGED = 'Every check that counts passed on the merged pull request.';
export const CI_FAILING_MERGED =
  'A failing check on the merged pull request counts against the work.';
export const CI_RUNNING = 'Checks are still running, so they settle nothing.';
export const CI_NONE_DONE = 'No check has completed, so they settle nothing.';
export const CI_CANCELLED = 'A cancelled check keeps them from settling anything.';
export const CI_HEAD_MOVED =
  'The pull request head is not this session’s commit, so they settle nothing.';
export const CI_HEAD_MOVED_GITLAB =
  'The merge request head is not this session’s commit, so they settle nothing.';
export const CI_HEAD_UNKNOWN =
  'Compass could not read this session’s commit, so they settle nothing.';
export const CI_CAUTION = 'This session changed the CI configuration.';
export const CI_REQUIRED_ONLY = 'Only the checks GitHub requires are counted.';
/* How many checks that rule left out, so a failing one that is not required is not silently hidden. */
export const ciNotCounted = (count: number): string =>
  `${String(count)} non-required ${count === 1 ? 'check' : 'checks'} not counted.`;
/* The pull request preference beside the notice. `flag-off` is the run's own `--no-ci-read`, which the page cannot lift. */
export const CI_SWITCH_ON =
  'Pull request checks are read from GitHub or GitLab with your gh or glab login when you press Check progress.';
export const CI_SWITCH_OFF = 'Pull request checks are not read from GitHub or GitLab.';
export const CI_SWITCH_FLAG =
  'Pull request checks are not read from GitHub or GitLab for this run (--no-ci-read).';
export const CI_SWITCH_FAILED = 'Could not save that. Try again.';

/* "the pull request its reason names, example-org/example-repo#7, is recorded as created before the verdict":
   the pull request fact the test confirmed, named from the entry it cites. */
export const goalVerdictPullRequest = (
  name: string,
  byGoal = false,
  provider: CiProvider = 'GitHub',
): string =>
  `the ${provider === 'GitLab' ? 'merge' : 'pull'} request ${byGoal ? 'the goal' : 'its reason'} names, ${name}, is recorded as created before the verdict`;
/* "the quoted text is in the output of check #12": where the text its reason quotes was found, named by the
   numbers the card gives the checks. It says where the text is and nothing about whether the check passed. */
export const goalVerdictQuoted = (numbers: readonly string[]): string =>
  `the quoted text is in the output of ${numbers.length === 1 ? 'check' : 'checks'} ${numbers
    .map((n) => `#${n}`)
    .join(numbers.length === 2 ? ' and ' : ', ')}`;
/* "docs/e2e/notes.md was deleted at 22:59, after the verdict": the file and the moment the record shows. */
export const goalVerdictRemoval = (why: string, path: string, at: string): string =>
  `${path} was ${why === 'moved-after' ? 'moved away' : 'deleted'} at ${at}, after the verdict`;
/* The two verdict reasons that name the request, worded for a reader on GitLab, where it is a merge request.
   Read where the stored CI read is from GitLab (`ciProvider`); a reading with no CI read takes it from the verdict's own URL or wording (`requestProviderOf`). */
const GOAL_VERDICT_WHY_GITLAB: Readonly<Record<string, string>> = {
  'pr-created-before':
    'the merge request its reason names is recorded as created before the verdict',
  'ci-passed':
    'the merge request its reason names had every check that counts pass on this session’s commit',
};
const GOAL_VERDICT_WHY_GOAL_GITLAB: Readonly<Record<string, string>> = {
  'pr-created-before': 'the merge request the goal names is recorded as created before the verdict',
  'ci-passed':
    'the merge request the goal names had every check that counts pass on this session’s commit',
};
export const goalVerdictWhy = (why: string, byGoal: boolean, provider: CiProvider): string =>
  (provider === 'GitLab'
    ? (byGoal ? GOAL_VERDICT_WHY_GOAL_GITLAB : GOAL_VERDICT_WHY_GITLAB)[why]
    : undefined) ??
  (byGoal ? GOAL_VERDICT_WHY_GOAL : GOAL_VERDICT_WHY)[why] ??
  '';
export const GOAL_VERDICT_LABEL = 'The harness’s claim:';
/* Both claims name the product, not the payload's harness label ("Claude"). Claude Code and Codex report a
   goal met; only Claude Code gives one up this way, and the Intent card's note says "Claude Code" too. */
const VERDICT_PRODUCT: Readonly<Record<string, string>> = { claude: 'Claude Code', codex: 'Codex' };
export const goalVerdictClaim = (at: string, harness = 'claude'): string =>
  `${VERDICT_PRODUCT[harness] ?? 'The harness'} marked this goal met at ${at}.`;
export const goalGaveUpClaim = (at: string): string => `Claude Code gave up on this goal at ${at}.`;
/* A give-up is the harness's say-so about a goal it ended: Compass does not check it and it moves no level. */
export const GOAL_GAVE_UP_LINE = 'Compass has not checked it, and it does not change the level.';
export const GOAL_VERDICT_LINES: Readonly<Record<string, (why: string) => string>> = {
  'claim-only': () =>
    'Compass has not analyzed this session, so nothing has checked it and no level is implied.',
  unchecked: () =>
    'Compass’s reading does not cover this verdict, so nothing has checked it. Analyze again to check it.',
  agrees: (why) =>
    `Compass agrees: ${why}. This does not change the level and is not a passing check.`,
  disputed: (why) => `Compass disputes it: ${why}. Compass’s own reading stands.`,
  unconfirmed: (why) => `Compass could not confirm it: ${why}. This does not change the level.`,
};

/* Said once, on the reading that no longer finds a departure the one before it did, with that reading's time:
   a departure that clears names itself, since nothing else on the card says the earlier one ended. When the
   reader pasted corrections between the two readings it says they named it, in the singular for the one.
   `alongside` is set when the verdict also says another departure of that reading is still listed, so neither
   sentence reads as being about every departure that reading found. */
export const clearedLine = (
  count: number,
  at: string,
  corrections = 0,
  alongside = false,
): string => {
  const subject =
    count === 1
      ? alongside
        ? 'One departure'
        : 'The departure'
      : alongside
        ? `${String(count)} departures`
        : `The ${String(count)} departures`;
  const verb = count === 1 ? 'no longer holds' : 'no longer hold';
  if (corrections === 0) return `${subject} from the ${at} reading ${verb}.`;
  const who = corrections === 1 ? 'your correction' : 'your corrections';
  return `${subject} ${who} named, from the ${at} reading, ${verb}.`;
};
/* An earlier departure the next reading did not answer on the record is not said to be gone: the card lists it,
   and the verdict says so in place of `clearedLine`. With no single time to name, the readings are named
   together. Beside a `clearedLine` it is the other one (`alongside`). The reading after it either rested the
   line on the agent's own message, or `unanswered` it: it could not tell, or had not reached the line, and so
   shows neither that the departure ended nor that it stands. Owner, 2026-11-01. */
export const priorListedLine = (
  count: number,
  at: string,
  alongside = false,
  unanswered = false,
): string => {
  const subject =
    count === 1
      ? alongside
        ? 'Another departure'
        : 'The departure'
      : alongside
        ? `${String(count)} other departures`
        : `The ${String(count)} departures`;
  const verb = count === 1 ? 'is' : 'are';
  const from = at ? `the ${at} reading` : 'earlier readings';
  const plural = count !== 1;
  const after = (unanswered ? !plural : Boolean(at)) ? 'it' : 'them';
  const tail = unanswered
    ? `shows neither that ${plural ? 'they ended nor that they stand' : 'it ended nor that it stands'}`
    : 'rests on what the agent said';
  return `${subject} from ${from} ${verb} still listed below: the reading after ${after} ${tail}.`;
};
export const PRIOR_DEPARTURE_LABEL = 'Earlier departure';
export type PriorAnswer = 'said' | 'cant-tell' | 'not-reached';
export const priorDepartureLine = (
  earlier: string,
  later: string,
  where: string,
  key = '',
  answer: PriorAnswer = 'said',
): string => {
  const line = key === 'goal' ? 'the goal' : 'this line';
  const lead = `From the ${earlier} reading.`;
  if (answer === 'said')
    return `${lead} The ${later} reading rests ${line} on what the agent said at ${where}, which is not a check.`;
  const how = answer === 'cant-tell' ? `can't tell about ${line}` : `had not reached ${line}`;
  return `${lead} The ${later} reading ${how}, so it shows neither that this departure ended nor that it stands.`;
};
export const CLAIM_LEAD = 'What the agent claimed';
export const RESULT_CANT_TELL = "Can't tell";
export const RESULT_NOTHING_SHOWS = "Can't tell: nothing recorded shows this yet";
export const RESULT_NOTHING_SHOWS_REASON =
  'Nothing recorded shows this yet: no write, check or message it read speaks to it.';
export const RESULT_CLAIM_TAIL = "The record read is the board's recent tail.";
export const RESULT_DEPARTS = 'Departs from your intent';
export const RESULT_NOTHING_FOUND =
  'Nothing found against what it read. This is not a check that the work was done.';
/* The mark is a local flag on this one analysis. Each state says what the press does and what changed, beside
   the control, because both effects (the level and Steer back) are drawn far above it. */
export const RESULT_NOT_ACCURATE = 'This reading looks wrong';
export const RESULT_NOT_ACCURATE_HINT =
  'Sets this check aside and turns off Steer back for it. Nothing is sent or re-run.';
export const RESULT_MARKED =
  'Marked inaccurate. This check is set aside and no longer offers Steer back.';
export const RESULT_UNMARK = 'Undo';
export const RESULT_MARK_UNSAVED = 'Your mark was not saved. Try again.';

/* What it read: the model, the intent it read against, how much of the session it read, and what it never
   reads. Headings and short items rather than one paragraph of caveats. */
export const READ_SUMMARY = 'What the check read';
export const READ_MODEL = 'Model';
export const READ_INTENT = 'Your intent';
export const READ_SESSION = 'The session';
export const READ_NOT_READ = 'Not read';
export const READ_NEVER =
  'Files, diffs, test results, git or gh output, connected tools, or your screen. The model only sees what is on this page.';
export const READ_SCOPE: Readonly<Record<string, string>> = {
  final: 'Everything up to the session’s end.',
  'mid-flight': 'The work so far. The session was still running.',
  'last-turn': 'Everything up to the last finished turn.',
  withdrawn: 'The session end this analysis relied on is no longer reported.',
};
/* `reading_wording.SCOPE_TEXT_MID_FLIGHT_IDLE`, the stored sentence of a press on an idle Claude Code or Codex session whose
   last turn has no recorded finish (owner, 2026-10-20). Recognised by its words, because its scope token is
   the running session's, and drawn as the reading's own line with the local time of the last entry it read. */
export const SCOPE_TEXT_IDLE =
  'The session was idle and its last turn was not recorded as finished, so this covers the work up to the last recorded entry. It is not a reading of how the turn or the session ended.';
export const readIdle = (at: string): string =>
  at
    ? `Read up to the last recorded entry at ${at}; the last turn was not recorded as finished.`
    : 'Read up to the last recorded entry; the last turn was not recorded as finished.';
/* The scope arrives in the stored reading, so a name the table does not list (or one inherited from
   Object.prototype, such as "constructor") falls back to the producer's own words rather than reading the
   prototype. */
export function readScopeLine(scope: string, fallback: string): string {
  return Object.hasOwn(READ_SCOPE, scope) ? (READ_SCOPE[scope] as string) : fallback;
}
export const READING_FINISHED = 'The progress check finished. Its result is in Is it on track?';

export const STEER_BY_HAND = 'Raised to you and nowhere else.';
export const STEER_BY_HAND_WHY =
  'Compass never sends a departure to the agent on its own, so steering is by hand; the steer box in Console states the same rule about notes you write there.';
export const DEPARTURE_DEFINITION =
  'A departure is a place the record does not match the words you chose.';
export const READING_DEFINITION =
  'A reading is one model pass over the record, made only when you press for it.';
export const REVISION_DEFINITION = 'Each save is kept on its own.';

export const OFFER =
  'A reading is a model’s account of the evidence on this page: the observed record in this session’s activity, except entries marked as Compass’s answer, and the goal and output you saved, and nothing else. It does not read a diff, a file, a test or a deliverable, replies from git, gh or connected tools, or what you saw on your screen.';
/* The mark on what the agent ran and said after the reader typed a Compass command in the session. */
export const COMPASS_ANSWER = 'Compass’s answer, not read';
export const SCOPE =
  'What it reads is the evidence on this page: the observed record in this session’s activity, except entries marked as Compass’s answer, and the goal and output you saved, and nothing else. It does not read a diff, a file, a test or a deliverable, replies from git, gh or connected tools, or your screen.';

export const PRESS_LINES: Readonly<Record<string, string>> = {
  'idle-unknown': '{control} opens while this session runs.',
  unobservable: 'This harness sends no events, so {control} opens only while it runs.',
  'turn-stop': '{control} opens while a turn runs or once the session ends.',
  settling: 'Ready in a few seconds.',
  'stop-settling': 'Ready in a few seconds.',
  'revision-after-end': 'Your goal was saved after this session ended.',
  'no-record-reader': 'Compass reads only prompts and titles here, so {control} stays off.',
};
export const PRESS_EVENTS = '{control} opens while this session runs or once it ends.';
/* A refusal repeated as the card's next step, in first-layer words: the glossary retires "harness" there. */
export const firstLayerRefusal = (sentence: string): string =>
  sentence.replace(/^This harness sends no events, /, 'This agent sends no events, ');
export const WHY_OFF = 'Why the progress check is off';

export const FLIP_HOLD_MS = 10_000;
export const FLIP_SAY_EVERY_MS = 60_000;
export const FLIP_OPEN_RUNNING = 'Check progress is open again: the session is running.';
export const FLIP_OPEN_LAST_TURN = "Check progress is open: the session's last turn finished.";
export const FLIP_OPEN_ENDED = 'Check progress is open: the session ended.';
/* "Went quiet", not "stopped": a close also follows a turn left on an open tool call or an interruption,
   which did not stop. */
export const FLIP_CLOSED = 'Check progress closed: the session went quiet.';
export const FLIP_CLOSED_REVISION =
  'Check progress closed because the goal was saved after the session ended.';

export const WORK_HARNESSES: readonly string[] = ['claude', 'codex', 'pi', 'omp'];
export const WORK_READ_FROM =
  'Compass reads work results from Claude Code, Codex, Pi and OMP only.';
/* The sentence Codex's record earns: the checks its rollouts list, from codex-cli 0.149, a subagent's read from
   its own rollout and labelled by its source
   ([the amendment](../../../docs/design-reading-a-session.md#amended-2026-10-30-owner-dec-23-applied-to-codex)).
   It claims the subagents only as far as the scan read them: included where some were read and none was left
   unread, the number not read where any was, and nothing in a session that had none. */
export function codexRecord(read: number, unread: number): string {
  const lead = 'records the checks a session ran and the files it patched, from codex-cli 0.149 on';
  const subagents = unread
    ? `, and they are listed here, except those of ${String(unread)} ${unread === 1 ? 'subagent that was' : 'subagents that were'} not read.`
    : read
      ? ', its subagents’ included and labelled as theirs, and they are listed here.'
      : ', and they are listed here.';
  return `${lead}${subagents} A result is the command’s exit code; Compass inspects no file, test or deliverable.`;
}
export const CODEX_COMMANDS_UNREAD =
  'This Codex version records no exit status, so its commands are not read and no check is counted.';
export const WORK_AS_REPORTED = 'Results are as the tool reported; not inspected.';

/* The copy route's cap (`copied_corrections.CORRECTION_CAP_CHARS`): the lines' own 6,560 and room for eight
   explanations of 277 each, since the owner's ruling of 2026-10-20 that a departure carries its explanation
   ([the amendment](../../../docs/design-reading-a-session.md#amended-2026-10-20-owner-the-correction-carries-the-explanation)),
   and room for seven quotes of the agent's own words of 132 each since the owner's second ruling that day
   ([local time and quoted words](../../../docs/design-reading-a-session.md#amended-2026-10-20-owner-local-time-and-quoted-words)):
   6,560 + 8 × 277 + 7 × 132. The lines' budget was re-measured when their cap rose to 800 (owner, 2026-11-12);
   `correction.LINES_CAP_CHARS` has the measurement. */
export const CORRECTION_CAP = 9700;
/* The label the server writes before a departure's explanation (`correction.EXPLANATION_LABEL`). */
export const CORRECTION_WHY_LABEL = 'Why Compass reads this as drift: ';
export const STEER_HARNESSES: readonly string[] = ['claude', 'codex'];
/* Over the correction, since it steers from the stored reading, which can be older than the session's latest
   work: the time that reading was read, on the reader's clock (owner, 2026-10-20). */
export const steerFrom = (at: string): string =>
  `Built from your saved goal and the reading at ${at}`;
/* Under the Steer back heading, in the design's words. */
export const STEER_PURPOSE =
  'Compass writes a correction for you to paste into the session. It never sends the correction itself.';
/* Beside departures Steer back will not carry, so the button is never simply missing (owner, 2026-10-20). The
   rules are unchanged: a reading marked inaccurate, or one of an earlier version of the intent, sets no
   correction. With a failed check still offering one, the line says the departures are left out of it. */
export const STEER_OFF_MARKED = 'Steer back is off because you marked this check inaccurate.';
export const STEER_OFF_OLDER =
  'Steer back is off because this progress check read an earlier version of your goal.';
export const STEER_LEAVES_MARKED =
  'Steer back leaves these departures out because you marked this check inaccurate.';
export const STEER_LEAVES_OLDER =
  'Steer back leaves these departures out because this analysis read an earlier version of your intent.';
export const CORRECTION_HINT =
  'Compass never sends this for you. You stay in control of what the agent hears.';
export const CORRECTION_NOTHING = 'Nothing recorded now gives a correction to steer back from.';
export const CORRECTION_FAILED = 'Could not compose a correction. Press Steer back again to retry.';
export const CORRECTION_OLDER =
  'This was composed from an older record. Recompose replaces your edit with a correction from the record as it stands.';
export const CORRECTION_EDIT_REFUSED = 'This edit is unavailable here. Your text is kept.';
export const CORRECTION_COMPOSITION_REFUSED = `This composition would exceed ${CORRECTION_CAP.toLocaleString('en-US')} characters and was not kept.`;
export const CORRECTION_UNDO_UNAVAILABLE =
  'The previous text was restored. Undo is unavailable for this refused edit.';
export const CORRECTION_PAINT_PAUSED =
  'Updates are paused while you edit this correction. Leave the box to show new work.';

/* The owner's 2026-10-14 ruling: the Claude route runs under an acceptance, not a passed qualification. The
   README's limits say it in these words, and `test_documentation` holds the two together. */
export const CLAUDE_READER_LIMIT =
  "The Claude reader's accuracy check has not passed, and its latest correction is unmeasured, so read a level as an account of the evidence, not a measurement.";

export const LIVE_LEVEL_NAMES: Readonly<Record<string, string>> = {
  none_or_low: 'None or low',
  medium: 'Medium',
  high: 'High',
  extreme: 'Extreme',
  not_enough: 'Not enough recorded yet',
};
export const LEVEL_SCALE: readonly string[] = ['none_or_low', 'medium', 'high', 'extreme'];
export const LIVE_SOURCE_LINE =
  'Live estimate: reads test and build results and file paths, not what your goal says.';
export const LIVE_LINE = `${LIVE_SOURCE_LINE} Files written by shell commands, such as a build, are not seen.`;
export const analysisSourceLine = (time: string): string =>
  `From the progress check at ${time}: each line of your goal against the tests, builds and messages it cited.`;
/* What the switch does, in the monitor notice's words: a model call, how often, to whom, and what it falls back
   to. The server's own "What is sent" sentence, naming the destination, stands beside it while the monitor
   is on. */
export const LIVE_HINT = 'Checks progress about once a minute while you watch';
export const LIVE_MONITOR_DETAILS =
  'Asks Haiku, through your Claude Code, where the latest turns are heading. Until a check returns, the level comes from checks and file paths. The level shows here and in the header.';
/* The monitor level's source line: what a Haiku check read, and what it does not say. The estimate's own line
   above stays the line for the level computed from checks and paths. */
export const LIVE_MONITOR_LINE =
  'A Haiku check of the latest turns, about once a minute while you view the session. It reads your goal and the turns it was sent, and says where they are heading, not whether the work met the goal.';
export const LIVE_SAVE = 'Save your intent to see a live estimate.';
export const UNCHECKED = 'Not checked yet';
export const NUDGE = 'This is a quick estimate. Analyze to see what drifted and how to steer back.';
export const HARNESS_LIMIT = "Compass can't read work or the agent's replies from this harness.";

export const REASON_LINES: Readonly<Record<string, (n: string) => string>> = {
  'failed-check': (n) => (n ? `A check failed at ${n}.` : 'A check failed.'),
  departure: (n) =>
    n ? `Departure evidence: ${n}.` : 'The model assessed a departure from your intent.',
  'pass-then-command': () => 'A check passed, then a command ran after it.',
  'pass-then-write': () => 'A check passed, then files were written after it.',
  'claim-contradicted': (n) =>
    n
      ? `The record contradicts what the agent said at ${n}.`
      : 'The record contradicts what the agent said.',
  'claim-not-shown': (n) =>
    n
      ? `The record read does not show what the agent said at ${n}.`
      : 'The record read does not show what the agent said.',
  'writes-outside-folders': () => 'Some files were written outside the folders your intent names.',
  'most-writes-outside-folders': () =>
    'Most files were written outside the folders your intent names.',
};
/* The reasons `levels.REASONS` can publish that carry no sentence of their own: the level is drawn without
   one. Every reason has exactly one home, a line, a blocker or this list, and
   `api/vocabulary.test.ts` holds the three to the producer's list. */
export const SILENT_REASONS: readonly string[] = ['draft-unsaved', 'floor-met', 'no-reading'];
/* The same blocker for a reading of the goal alone, where no outcome line was saved. */
export const GOAL_NOT_SHOWN = 'Your goal is not shown by any check.';
/* The step depends on the checks in the record, so leave it to the card. The evidence floor stands
   (owner decision, 2026-10-23,
   a level still needs a passing check or, since 2026-10-24, a recorded pull request or skill the line cites). */
export const GOAL_ONLY_NO_LEVEL =
  'Compass found no departure from your goal, but it could not verify a recorded result.';
export const BLOCKER_LINES: Readonly<Record<string, string>> = {
  'no-passing-check': 'No check has passed yet.',
  'check-not-recorded': 'A check ran and its result was not recorded.',
  'background-run': 'A check ran in the background, so its result is not known.',
  'command-after-pass': 'A command that can change files ran after the last pass.',
  'pass-older-than-read': 'The last pass is older than the work it would show.',
  'later-direction': 'A later direction of yours is unsettled.',
  'entries-not-listed': 'Some written files were counted and not listed.',
  'intent-names-no-folder': 'Your intent names no folder, so where files went is not weighed.',
  'scan-incomplete': 'The record was not read in full.',
  'line-not-shown-by-a-check': 'A line of your intent is not shown by any check.',
  'outcome-not-reached': 'Work against your intent was not reached at this stop.',
  /* Retired as a reason a new reading carries, kept for the payloads a reading stored before it still
     publishes: they keep the sentence they were stored with. */
  'no-outcome-line': 'No expected outcome line was saved.',
  'goal-unclear': GOAL_UNCLEAR,
  'reading-malformed': 'Part of the stored analysis could not be read.',
  /* What a stored check read no longer matches what Compass can read now (`reading_evidence`): its history was
     lost, its transcript shrank, its project changed, or it was saved before checks kept that record. */
  'record-changed':
    'What this check read has changed since, so it shows no level. Check progress again.',
};

/* The attribute that says which kind of absence a refusal is, only for the sentences that are one. */
export const absenceAttr = (text: string): Record<string, string> => {
  const kind = REFUSAL_ABSENCE.get(text);
  return kind ? { 'data-absence': kind } : {};
};

export const MODEL_PAUSE_EXPLANATION =
  'Pause stops Compass from sending session text to Claude Code or Codex until you resume. It cannot undo charges for text already sent.';
export function pendingPause(value: unknown): string {
  const subject =
    value === 'search'
      ? 'goal search'
      : value === 'check'
        ? 'progress check'
        : value === 'summary'
          ? 'summary'
          : value === 'sweep'
            ? 'model call'
            : '';
  return subject
    ? `AI use is paused. Compass cannot yet confirm that a ${subject} has stopped. Wait for the warning on the board to clear before you resume. If the warning stays, leave AI use paused. On the computer running Compass, check whether the command is still running. If you can't tell, ask the person who runs Compass to check before you resume.`
    : '';
}

export const READINGS_OFF = 'AI use is paused. Nothing is sent until you resume.';
export const CHECK_PAGE_OUTDATED =
  'Compass could not confirm what this check would send. No check started. Reload this page and review What is sent.';
export const CHECK_BOARD_OUTDATED =
  'Compass could not confirm what this check would send. No check started. Update and restart Compass on the computer running the board.';
export const SEND_SETTINGS_CHANGED =
  'Check settings changed. No check started. Review What is sent, then press Check progress again.';
export const PAGE_OUTDATED = 'Reload this page before resuming model calls. Nothing was sent.';
/* The store of what the reader typed could not take a press: another writer held it past the wait, or its
   file could not be used (unreadable, or its lock refused this user). Nothing was started or spent, so neither
   sentence carries the "not retried" hedge a lost answer needs. The second says "use" and points nowhere:
   the card's notice (`annotate_unreadable`) exists only for an unreadable file, not for a refused lock. */
export const STORE_BUSY_PRESS =
  'Another tab or dashboard is saving to the store of what you typed, so nothing was started or spent. Try again in a moment.';
export const STORE_UNREADABLE_PRESS =
  'Compass could not use the file that holds what you typed, so nothing was started or spent.';
export const NOTICE_SENT = 'This request sends:';
export const NOTICE_WORDS = "The session's words, without the agent's messages.";
export const NOTICE_WORDS_AND_MESSAGES = "The session's words and the agent's messages.";
export const noticeProvider = (label: string): string => `Provider: ${label}`;
export const noticeDestination = (destination: string): string =>
  `Words go to: ${destination || 'destination not published'}`;
export const noticeToolOutput = (destination: string): string =>
  `Tool output goes to: ${destination}`;

export const LONG_CLEANUP_UNRESOLVED =
  'Compass could not confirm that the analysis process ended. It may still be running. No new result was saved. Recorded calls remain counted.';
