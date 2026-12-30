/* The design record's glossary is checked row for row in glossary.test.ts.
   The shown labels preserve the released board while each view adopts the ruled wording. */
type Columns = readonly [
  plain: string,
  replaces: string,
  technical: string,
  distinctFrom: string,
  exceptions: string,
];

type Retirement = 'label' | 'phrase' | RegExp;

interface GlossaryRow<Shown extends string | null> {
  readonly plain: string;
  readonly replaces: string;
  readonly technical: string;
  readonly distinctFrom: string;
  readonly exceptions: string;
  readonly status: 'ruled' | 'open';
  readonly retirement?: Retirement | undefined;
  readonly allowed?: RegExp | undefined;
  /** The existing board label. Null means there is no stand-alone label to carry forward. */
  readonly shown: Shown;
}

function ruled<Shown extends string | null>(
  [plain, replaces, technical, distinctFrom, exceptions]: Columns,
  shown: Shown,
  retirement?: Retirement,
  allowed?: RegExp,
): GlossaryRow<Shown> {
  return {
    plain,
    replaces,
    technical,
    distinctFrom,
    exceptions,
    status: 'ruled',
    shown,
    retirement,
    allowed,
  };
}

function kept(columns: Columns, retirement?: Retirement, allowed?: RegExp): GlossaryRow<string> {
  return ruled(columns, columns[0], retirement, allowed);
}

const how = (subject: string, verb: 'work' | 'works' = 'works'): string =>
  ['How', subject, verb].join(' ');

/* Only these labels are needed by the shipped shell. Keeping them separately exported lets the
   production build omit the decision metadata used by the parity test and the style guide. */
export const SHOWN = {
  compass: 'Compass',
  primary: 'Primary',
  breadcrumb: 'Breadcrumb',
  sessions: 'Sessions',
  projects: 'Projects',
  plan: 'Work map',
  settings: 'Settings',
  help: 'Help',
  session: 'Session',
  projectTabs: 'Project views',
  now: 'Overview',
  course: 'Timeline',
  decisions: 'Decisions',
  console: 'Usage and alerts',
  sessionDataNotPublished: 'Session data not published.',
  waitingForBoard: 'Waiting for the first board.',
  readingSessions:
    'Compass is reading your sessions. The first time after a start can take a minute.',
  readingSessionsShort: 'Reading your sessions',
  waitingTitle: '● Needs you ·',
  titleNotPublished: 'Title not published',
  commandOnlyTitle: 'No name: the session opened with a command',
  workingSessions: 'Working sessions',
  workingCountOne: '{count} session working',
  workingCountMany: '{count} sessions working',
  nothingWorking: 'Nothing working right now',
  attention: 'Needs you',
  intent: 'Goal history',
  showTechnicalDetails: 'Show technical details',
  hideTechnicalDetails: 'Hide technical details',
  activityLog: 'Activity log',
} as const;

export const SESSION_ROW_WORDS = {
  working: 'Working',
  waitingOnYou: 'Waiting on you',
  quiet: 'Quiet',
  ended: 'Ended',
  stateNotKnown: 'State not known',
  idleWithoutStop: 'Idle, no finished turn seen',
  worthALook: 'Worth a look',
  slightlyOffCourse: 'Slightly off course',
  offCourse: 'Off course',
  wayOffCourse: 'Way off course',
  noGoalYet: 'No goal yet',
  savedGoalUnavailable: 'Saved goal unavailable',
  notCheckedYet: 'Not checked yet',
  tooEarlyToTell: 'Too early to tell',
  cantTell: "Can't tell",
  goalTooVague: 'Goal too vague to check',
  outOfDate: 'Out of date',
} as const;

export const SESSION_LIST_WORDS = {
  all: 'All sessions',
  allTab: 'All',
  status: 'Session status',
  filters: 'Filters',
  moreFilters: 'More filters for power users',
  progressCheck: 'Progress check',
  progressRecords: 'Progress records',
  departureRecorded: 'Departure recorded',
  rightNow: 'Right now',
  earlierSessions: 'Earlier sessions',
  nothingMatches: 'Nothing here matches.',
  showEverything: 'Show everything',
  showOlder: 'Show older sessions',
  atAGlance: 'At a glance',
  workingNow: 'Working now',
  openInNeedsYou: `Open in ${SHOWN.attention}`,
  showBelow: 'Show in the list below',
} as const;

export const GOAL_LABEL = 'Goal';
export const ALLOWANCE_LABEL = 'Your AI allowance';
export const EXPLANATIONS = {
  goals: how('goals', 'work'),
  filterCounts: how('filter counts', 'work'),
  sessionHistory: how('session history'),
  aiAllowance: how('the AI allowance'),
} as const;

export const ACTIVITY_LOG_FILTER_LABELS = {
  all: 'All',
  you: 'You',
  agent: 'Agent',
  commands: 'Commands',
  files: 'Files',
  cited: 'Cited',
} as const;

export const PLAN_WORDS = {
  askWithoutText: 'An open ask with no text',
  blocked: 'Blocked',
  cannotTellSessions: "Compass can't tell which sessions work on this",
  foundNoSession: 'Compass found no session for this',
  completed: 'Completed',
  done: 'Done',
  dropped: 'Dropped',
  inProgress: 'In progress',
  lane: 'Lane',
  noItemsFound: 'No items found',
  noTrackerAsks: 'No tracker asks.',
  notDecidedYet: 'Not decided yet',
  notMeasured: 'Not measured',
  planned: 'Planned',
  productDecisions: 'Product decisions',
  readTheGuide: 'Read the full guide',
  readingGitHub: 'Reading GitHub…',
  readingLinear: 'Reading Linear…',
  sessionsNotChecked: 'Sessions not checked yet',
  setUpPlanBoard: 'Set up the Work map',
  statusNotRecognised: 'Status not recognised',
  target: 'Target',
  trackerAsks: 'Tracker asks',
  trackerAsksNotMeasured: 'Tracker asks are not measured.',
  updated: 'Updated',
  waiting: 'Waiting',
} as const;

export const GLOSSARY = /* @__PURE__ */ (() =>
  ({
    // Shell and project tabs.
    compass: kept(
      [
        SHOWN.compass,
        'Keeps current label',
        'Application name',
        'A project or session title',
        'The prefix or suffix in a document title',
      ],
      undefined,
      /\bClaude Code\b/gi,
    ),
    primary: kept([
      SHOWN.primary,
      'Keeps current label',
      'Accessible name for the main navigation',
      'Project tabs',
      'Accessible navigation label',
    ]),
    breadcrumb: kept([
      SHOWN.breadcrumb,
      'Keeps current label',
      'Accessible name for the parent links',
      'Primary navigation',
      'Accessible navigation label',
    ]),
    sessions: kept([
      SHOWN.sessions,
      'Keeps current label',
      'Session list and filters',
      'A single Session page',
      'The sessions slug stays',
    ]),
    projects: kept([
      SHOWN.projects,
      'Keeps current label',
      'Projects list and grouping evidence',
      'A single Project page',
      'The projects slug stays',
    ]),
    settings: kept([
      SHOWN.settings,
      'Keeps current label',
      'Saved choices and their owners',
      "A session's own controls",
      'The settings slug stays',
    ]),
    session: kept([
      SHOWN.session,
      'Keeps current label',
      'Session identity',
      'A reported session title',
      'Crumb when the session cannot be found. The document title may use its ID',
    ]),
    projectTabs: kept([
      SHOWN.projectTabs,
      'Project cockpit views',
      'Accessible group name for the project tab strip',
      'Primary navigation',
      'Accessible tab list label',
    ]),
    now: kept([
      SHOWN.now,
      'Now',
      "The project's current evidence",
      'Session activity on the board',
      'Default project tab',
    ]),
    course: kept([
      SHOWN.course,
      'Course',
      'Observed direction changes',
      'A progress level',
      'The course tab slug stays',
    ]),
    decisions: kept([
      SHOWN.decisions,
      'Keeps current label',
      'Recorded project decisions',
      'Current state',
      'The decisions tab slug stays',
    ]),
    console: kept([
      SHOWN.console,
      'Console',
      'Project capacity and alerts',
      'Read-only terminal',
      'The console tab slug stays. The terminal moves to technical details',
    ]),
    sessionDataNotPublished: kept([
      SHOWN.sessionDataNotPublished,
      'Keeps current label',
      'The session collection is missing',
      'A measured zero',
      'Used after a board arrives without session data',
    ]),
    waitingForBoard: kept([
      SHOWN.waitingForBoard,
      'Keeps current label',
      'Initial board read',
      'A measured zero',
      'Used after the first read failed, until a board arrives',
    ]),
    readingSessions: kept([
      SHOWN.readingSessions,
      'The first payload has not arrived yet. / Waiting for the first board.',
      'Initial board read, still running',
      'A read that failed, or a measured zero',
      'Used in the views that wait for the first board, while nothing has failed. Help and Settings show only the header status',
    ]),
    readingSessionsShort: kept([
      SHOWN.readingSessionsShort,
      'Waiting for the first board.',
      'Initial board read, still running',
      'A read that failed, or a measured zero',
      'Header status, where only a short label fits',
    ]),
    waitingTitle: kept([
      SHOWN.waitingTitle,
      'Keeps current label',
      'Published request or block on the open session',
      'The Needs you navigation destination',
      'Browser tab title prefix',
    ]),
    titleNotPublished: kept([
      SHOWN.titleNotPublished,
      'Keeps current label',
      'Missing or identifier-only session title',
      'A session ID or a command-only opening',
      'Session heading, breadcrumb and browser tab title',
    ]),
    commandOnlyTitle: kept([
      SHOWN.commandOnlyTitle,
      'Keeps current label',
      'The opening prompt was a harness command',
      'A missing published title',
      'Session heading, breadcrumb and browser tab title',
    ]),
    workingSessions: kept([
      SHOWN.workingSessions,
      'Names the pill for assistive technology',
      'Displayed Working state',
      'The event-backed running count',
      'Header status',
    ]),
    workingCountOne: kept([
      SHOWN.workingCountOne,
      'Singular Working count',
      'One session displays Working',
      'Observed subagents',
      'Header pill',
    ]),
    workingCountMany: kept([
      SHOWN.workingCountMany,
      'Plural Working count',
      'More than one session displays Working',
      'Observed subagents',
      'Header pill',
    ]),

    // Recorded language decisions.
    goal: ruled(
      [
        GOAL_LABEL,
        'Intent, Intent and drift',
        'Saved intent, source, revision and lines read',
        "An agent's task or a provisional prompt",
        'The `intent` slug and technical names keep their spelling',
      ],
      GOAL_LABEL,
      /\bintent\b/i,
    ),
    doneLooksLike: ruled(
      [
        'What "done" looks like',
        'Expected outcome (optional)',
        'An outcome line and its evidence',
        'The goal itself or proof of completion',
        'Technical fields retain their names',
      ],
      'What “done” looks like',
      'phrase',
    ),
    intent: ruled(
      [
        SHOWN.intent,
        'Intent log',
        'Saved goal revisions and source',
        "A session's current progress",
        'The `#n=intent` fragment survives. Paseo lists earlier goals newest first, read-only',
      ],
      SHOWN.intent,
      'phrase',
    ),
    departsGoal: ruled(
      [
        'Departs from your goal',
        'New label',
        'A cited finding against the saved goal',
        'A level or a count of changed files',
        'Paseo shows the number of departures',
      ],
      null,
    ),
    noDepartureFound: ruled(
      [
        'No departure found in what Compass read',
        'New label',
        'No cited departure in the checked record',
        'On track or proof of completion',
        'Codex shows no level',
      ],
      null,
    ),
    putInComposer: ruled(
      [
        'Put in composer',
        'New label',
        'Adds the correction to the saved Paseo prompt on this device',
        'Sending a message',
        'Only the reader can send it',
      ],
      null,
    ),
    composerNote: ruled(
      [
        'In the composer below. Edit it if you like, then send. Nothing is sent until you do.',
        'New label',
        'Paseo accepted the correction in the composer',
        'A message in the conversation',
        'Shown in the panel',
      ],
      null,
    ),
    sent: ruled(
      [
        'Sent',
        'New label',
        "The next user message appeared in the agent's timeline",
        'Proof the draft went out unchanged',
        'Follow with "Give the agent a turn, then check progress again."',
      ],
      null,
    ),
    newEntriesSince: ruled(
      [
        'N new entries since',
        'New label',
        'Entries after the last check',
        'A change of level',
        'Show only a known positive count',
      ],
      null,
    ),
    whatIsSent: ruled(
      [
        'What is sent',
        'New label',
        'What a check sends and where it goes',
        'Permission to run a check',
        'Expands in the panel',
      ],
      null,
    ),
    runningFor: ruled(
      [
        'Running for',
        'New label',
        'Recorded running time for this session',
        'Time spent actively working',
        'Paseo session tile',
      ],
      null,
    ),
    filesChanged: ruled(
      [
        'Files changed',
        'New label',
        "Distinct workspace paths this session's tools reported writing",
        'Proof the agent changed them',
        'Paseo session tile',
      ],
      null,
    ),
    lastSavedCheck: ruled(
      [
        'Last saved check',
        'New label',
        'The most recent check Compass saved',
        'A check running now',
        'Paseo check card',
      ],
      null,
    ),
    checkTimeUnavailable: ruled(
      [
        'Check time unavailable',
        'New label',
        'Compass cannot tell when the check ran',
        'No check was saved',
        'Paseo check card',
      ],
      null,
    ),
    reloadGoal: ruled(
      [
        'Reload goal',
        'New label',
        'Read the latest saved goal after a conflicting edit',
        'Save over a newer goal',
        'Paseo goal editor',
      ],
      null,
    ),
    checkProgress: ruled(
      [
        'Check progress',
        'Analyze drift',
        'Drift, read scope and result',
        'Live monitor, tests and builds',
        'Existing CLI flags and skill actions',
      ],
      'Check progress',
      /\bdrift\b|^Analyze(?:\s*[·:]|$)/i,
    ),
    checkProgressAgain: ruled(
      [
        'Check progress again',
        'Analyze again, Check again',
        'Prior reading and its recency',
        'The first check or an Out of date state',
        'Same label for a current or stale prior reading',
      ],
      'Check progress again',
      /\b(?:Analyze again|Check again(?! to see\b))\b/i,
    ),
    progressCheck: ruled(
      [
        'Progress check',
        'Drift check',
        'The reading and evidence',
        'Tests and builds run by the agent',
        'Terminal flag `--drift`',
      ],
      'Drift level',
      'phrase',
    ),
    progressRecords: kept(
      [
        SESSION_LIST_WORDS.progressRecords,
        'Drift filter',
        'Recorded checks and departures',
        'Progress levels',
        'Sessions filters',
      ],
      'phrase',
    ),
    departureRecorded: kept(
      [
        SESSION_LIST_WORDS.departureRecorded,
        'Drift recorded',
        'A recorded departure from the goal',
        'A progress level or a generic risk',
        'The saved filter value remains `recorded`',
      ],
      'phrase',
    ),
    readingLooksWrong: ruled(
      [
        'This reading looks wrong',
        'Mark as inaccurate',
        'The marked reading and what the mark changed',
        'Editing the goal',
        'Undo is still offered',
      ],
      'This reading looks wrong',
      'phrase',
    ),
    updateGoalInstead: ruled(
      [
        'Update my goal instead',
        'Update intent instead',
        'The goal revision',
        'Marking the reading wrong',
        'Opens Goal in edit mode',
      ],
      'Update my goal instead',
      'phrase',
    ),
    dismiss: ruled(
      [
        'Dismiss',
        'No standalone attention-row control',
        'Server dismissal record',
        'Mark as read',
        'Survives Forget',
      ],
      null,
    ),
    markAsRead: ruled(
      [
        'Mark as read',
        'No standalone control',
        'Server dismissal record',
        'Dismiss',
        'Survives Forget',
      ],
      null,
    ),
    steerBack: kept([
      'Steer back',
      'Keeps current label',
      'Editable correction and its evidence',
      'Editing the goal',
      'Compass never sends the correction',
    ]),
    useYourPrompt: kept([
      'Use your prompt',
      'Keeps current label',
      'Saved prompts in this session',
      'Editing the goal directly',
      'Stays visible in read mode',
    ]),
    /* The label's `{name}` is the sending session's, so no one string is shown (#1354). */
    sentByAnotherSession: ruled(
      [
        'Goal · sent by session {name}',
        'No goal yet, on a session another session started',
        "A goal drafted or saved from a verified local peer's message, source `sent-prompt`",
        'Your first prompt, or any words the reader typed',
        'Reads "another session" once the row no longer names the sender',
      ],
      null,
    ),
    ambiguousPrompts: ruled(
      [
        'Compass could not tell some of your prompts apart',
        'No standalone control',
        'Prompts that share a recorded identity',
        'A prompt search that reached its limit',
        'Appears beside any available choices in Use your prompt',
      ],
      null,
    ),
    editGoal: ruled(
      [
        'Edit goal',
        'Direct editing in the goal field',
        'Goal draft and revision',
        'Adopting a saved prompt',
        'Beside Use your prompt',
      ],
      null,
    ),
    yourData: ruled(
      [
        'Your data',
        'No dedicated Settings section',
        'Data kept and settings reset by Forget',
        'AI use settings',
        'The Forget explanation opens here in Settings',
      ],
      null,
    ),
    whereOffCourse: ruled(
      [
        'Where it went off course',
        'Departure · Goal',
        'Departure, supporting evidence and citations',
        'A warning signal or a proposed correction',
        'Data token `departure` stays',
      ],
      'Departure · Goal',
      /\bDeparture\s*·\s*\S/i,
    ),
    helpers: ruled(
      [
        'Helpers',
        'Subagents',
        'Recorded subagent activity',
        'Declared child sessions',
        'Technical language may say subagents',
      ],
      'Subagents',
      /\bsubagents?\b/i,
    ),
    agent: ruled(
      [
        'Agent',
        'Harness',
        'Harness identity',
        'A particular session',
        'Technical language may say harness',
      ],
      'Harness',
      /\bharness(?:es)?\b/i,
    ),
    attention: ruled(
      [
        SHOWN.attention,
        'Attention',
        'Published request, gate and evidence',
        'Waiting on you, the state and section',
        '`attention` slug and `n` shortcut',
      ],
      SHOWN.attention,
      'label',
    ),
    working: kept([
      SESSION_ROW_WORDS.working,
      'WORKING',
      'The source-backed working state',
      'Right now membership',
      'Working now is the card label',
    ]),
    waitingOnYou: kept(
      [
        SESSION_ROW_WORDS.waitingOnYou,
        'Needs input, Needs you now',
        'The exact request or gate',
        'Needs you, the navigation destination',
        'Gate detail appears on the session page and in Needs you',
      ],
      'label',
    ),
    quiet: kept(
      [
        SESSION_ROW_WORDS.quiet,
        'Idle',
        'The observed turn-end state',
        'Ended or a scan-only absence',
        'Projects uses No recent activity',
      ],
      /^(?:(?:Session )?state:\s*)?(?:Idle|Paused)(?:\s*\(\d+\)|\s*[·:]|$)/i,
    ),
    ended: kept(
      [
        SESSION_ROW_WORDS.ended,
        'Finished, Finished cleanly',
        'End evidence and any observed outcome',
        'A turn end or proof of success',
        'Ready to wrap up requires a clean end',
      ],
      'label',
    ),
    worthALook: ruled(
      [
        SESSION_ROW_WORDS.worthALook,
        'At risk',
        'The underlying warning or end evidence',
        'A session state or progress level',
        'Shows as a flag on a state',
      ],
      'At risk',
      'label',
    ),
    backgroundQuiet: ruled(
      [
        'Background work with no recent activity',
        'Quiet delegated launch',
        'Unpaired delegated launches and how long nothing was recorded',
        'A process check or a failure',
        'Needs you, the session page and Sessions',
      ],
      null,
      /Quiet delegated launch/i,
    ),
    uncommittedChanges: ruled(
      [
        '{count} changes',
        '{count} changed entries',
        'Lines of `git status --porcelain`, one of which may be an untracked folder',
        'A count of changed files',
        'Needs you, the session page, Sessions and the terminal',
      ],
      null,
      /\bchanged entr(?:y|ies)\b/i,
    ),
    readyToWrapUp: ruled(
      [
        'Ready to wrap up',
        'Close the loop',
        'The observed end and outcome',
        'Worth a look',
        'Needs you badge excludes this section',
      ],
      'Close the loop',
      'label',
    ),
    onTrack: ruled(
      [
        'On track',
        'None or low',
        '`none_or_low`',
        "Proof of completion or Can't tell",
        'Session card and header, with meter and Help explaining it',
      ],
      'On track',
      /^(?:(?:Progress )?level:\s*)?(?:None or low|Low)(?:\s+so far|\s*[·:]|$)/i,
    ),
    slightlyOffCourse: ruled(
      [
        SESSION_ROW_WORDS.slightlyOffCourse,
        'Medium',
        '`medium`',
        'Off course or a live estimate on a row',
        'Row pill requires a stored departure',
      ],
      'Slightly off course',
      'label',
    ),
    offCourse: ruled(
      [
        SESSION_ROW_WORDS.offCourse,
        'High',
        '`high`',
        'A generic risk signal',
        'Row pill requires a stored departure',
      ],
      'Off course',
      'label',
    ),
    wayOffCourse: ruled(
      [
        SESSION_ROW_WORDS.wayOffCourse,
        'Extreme',
        '`extreme`',
        'A dirty end',
        'Row pill requires a stored departure',
      ],
      'Way off course',
      'label',
    ),
    noGoalYet: kept([
      SESSION_ROW_WORDS.noGoalYet,
      'Generic Not checked',
      'Goal availability',
      'Not checked yet',
      'Also a Progress check filter chip',
    ]),
    notCheckedYet: kept(
      [
        SESSION_ROW_WORDS.notCheckedYet,
        'Generic Not checked',
        'No check recorded',
        'No goal yet or Out of date',
        'Plain text',
      ],
      /\bNot checked(?! yet\b)(?:\s*[·:.]|$)/i,
    ),
    savedGoalUnavailable: kept([
      SESSION_ROW_WORDS.savedGoalUnavailable,
      'No goal yet over an unreadable store',
      'The annotation store or this session entry cannot be read',
      'No goal yet',
      'Plain text. Goal history says it too',
    ]),
    tooEarlyToTell: ruled(
      [
        SESSION_ROW_WORDS.tooEarlyToTell,
        'Not enough recorded yet',
        '`not_enough` and the evidence floor',
        "Can't tell",
        'Plain text',
      ],
      'Not enough recorded yet',
      'phrase',
    ),
    cantTell: ruled(
      [
        SESSION_ROW_WORDS.cantTell,
        'Goal-only reading with no level',
        'Missing proof that the goal was met',
        'On track',
        'Plain text',
      ],
      null,
    ),
    goalTooVague: ruled(
      [
        SESSION_ROW_WORDS.goalTooVague,
        'Goal too vague to analyze against',
        'Reading refusal and reason',
        'Too early to tell',
        'Plain text',
      ],
      'No level: the goal is too vague to analyze against.',
      'phrase',
    ),
    outOfDate: ruled(
      [
        SESSION_ROW_WORDS.outOfDate,
        'Stale or withdrawn reading',
        'Why the prior reading is stale or withdrawn',
        'Never checked',
        'Rerun still reads Check progress again',
      ],
      null,
    ),
    recordChanged: ruled(
      [
        'What this check read has changed since, so it shows no level. Check progress again.',
        'A stored level kept after its evidence was lost',
        '`record-changed` and the part of the record that no longer matches',
        'Out of date or Too early to tell',
        'Plain text in place of a level',
      ],
      null,
    ),
    nextStep: ruled(
      [
        'Next step',
        "The bare Can't tell reason",
        'The one plain action Compass chose for a reason it could not tell',
        'Steer back, which fixes the agent rather than the check',
        "One line under every Can't tell, Too early to tell and Goal too vague to check",
      ],
      null,
    ),
    leaning: ruled(
      [
        'Leaning',
        "A Can't tell that said nothing about which way the line tilted",
        "Nothing: no surface shows the reading's `lean` token",
        'Departs, Consistent and every progress level',
        "Always with low confidence, beside Can't tell on a goal or outcome line that cites an entry. The card says it only when every line is Can't tell and leans the same way",
      ],
      null,
    ),
    pauseAi: ruled(
      [
        'Pause all AI use',
        'Pause model calls',
        'Shared server pause state',
        'The Summaries switch or Live monitor',
        '`--pause-model-calls` and skill action `pause`',
      ],
      'Pause model calls',
      'phrase',
    ),
    resumeAi: ruled(
      [
        'Resume AI use',
        'Resume model calls',
        'Shared server pause state',
        'Starting a check, summary or monitor',
        'Existing terminal flags',
      ],
      'Resume model calls',
      'phrase',
    ),
    liveMonitor: kept(
      [
        'Live monitor',
        'Live monitor (kept)',
        'Live monitor · Haiku, scope and cadence',
        'A reader-requested check',
        "Session's technical layer. Settings points there",
      ],
      /\bLive monitor\s*·\s*Haiku\b/i,
    ),
    aiAllowance: ruled(
      [
        ALLOWANCE_LABEL,
        'Capacity',
        'Provider plan quota and measurement',
        'Daily progress-check cap or prompt size limit',
        'Allowance refers only to this plan quota',
      ],
      ALLOWANCE_LABEL,
      'label',
    ),
    progressCheckReadSize: ruled(
      [
        'How much a progress check reads',
        'Estimated prompt allowances',
        'Prompt size limits and exact bytes',
        'Your AI allowance',
        'Behind Customize. Slider labels name what they cap in KB',
      ],
      'Estimated prompt allowances',
      'phrase',
    ),
    lastCheckFailed: kept([
      'Why the last check failed',
      "Claude Code's error text",
      'Closed reason, stream, exit code, HTTP status, and the token count and limit Claude Code reported',
      'The plain sentence saying the check failed',
      "Evidence tab under Show technical details. Never quotes Claude Code's words",
    ]),
    ownResultNotShown: kept([
      'Whose own result the record does not show',
      'With no recorded result',
      "A `not-recorded` result: the record holds no result of this run's own, most often because a call's one exit status speaks for the last stage of a command line, or for every stage only where `&&` joins them all",
      'A failed or passed result',
      "Counts of checks and commands in What the check read, the check scan and a claim's reason",
    ]),
    earlierLevel: kept([
      'Earlier level',
      'A level hidden while its check is out of date',
      '`earlier_level`: the level and read time of a check that only later work made out of date',
      'The current level, or a level so far',
      'Under Out of date on the card, the session header and `--drift`. Never on a Sessions row',
    ]),
    usesAi: ruled(
      [
        'Uses AI',
        'Cost implied by Analyze',
        'The destination, what is sent and its limits',
        'Number of remaining checks',
        'Always beside Check progress',
      ],
      'Uses AI',
      /^Analyze$/i,
    ),
    dailyChecksLeft: ruled(
      [
        'N of 100 daily checks left',
        'Budget count',
        'Rolling cap and when capacity returns',
        'Plan quota',
        'Show at 10 or fewer checks left',
      ],
      null,
    ),
    howGoalsWork: ruled(
      [
        EXPLANATIONS.goals,
        'How Intent and drift works',
        'Goal sources, adoption and revisions',
        'A separate Help-only explainer',
        'Open in place from Goal. Help links there',
      ],
      EXPLANATIONS.goals,
      'phrase',
    ),
    howFilterCountsWork: ruled(
      [
        EXPLANATIONS.filterCounts,
        'How these counts work',
        'Filter option counts and board-wide counts',
        'The count of rows shown',
        'Opens beneath the filters',
      ],
      EXPLANATIONS.filterCounts,
      'phrase',
    ),
    howSessionHistoryWorks: ruled(
      [
        EXPLANATIONS.sessionHistory,
        'What recent means',
        'The published window and what recently observed means',
        'Whether a harness process is still open',
        'Opens above the earlier rows',
      ],
      EXPLANATIONS.sessionHistory,
      'label',
    ),
    howProgressChecksWork: ruled(
      [
        how('progress checks', 'work'),
        'Drift explainer',
        'What the reading can and cannot establish',
        'A verdict or account of completed work',
        'Keep the local explanation next to the reading',
      ],
      null,
      'phrase',
    ),
    howProjectGroupingWorks: ruled(
      [
        how('project grouping'),
        'Project grouping explanation',
        'Project evidence and folder identity',
        'Session state or agent type',
        'Explains Unnamed folder',
      ],
      null,
      'label',
    ),
    howAiAllowanceWorks: ruled(
      [
        EXPLANATIONS.aiAllowance,
        'Quota explainer',
        'Provider reading, pace and measurement limits',
        'How much a progress check reads',
        'Help and the plan quota card use the same subject',
      ],
      EXPLANATIONS.aiAllowance,
      'label',
    ),

    // Section and disclosure labels.
    help: ruled(
      [
        SHOWN.help,
        'New destination',
        'Links to the canonical explanations',
        'A second Goal explainer',
        'Last in the primary navigation',
      ],
      SHOWN.help,
    ),
    project: kept([
      'Project',
      'Keeps current label',
      'Project identity',
      'The Projects destination',
      'Project names come from the board',
    ]),
    workingNow: ruled(
      [
        SESSION_LIST_WORDS.workingNow,
        'Active now',
        'Count of sessions in the Working state',
        'Sessions in the Right now group',
        'Uses the same Working count as the header',
      ],
      'Active now',
      'label',
    ),
    nothingWorking: ruled(
      [
        SHOWN.nothingWorking,
        'Running count at zero',
        'Measured Working count of zero',
        'No published board',
        'Header only after the board is read',
      ],
      SHOWN.nothingWorking,
    ),
    whatCompassCantSee: ruled(
      [
        "What Compass can't see",
        'Also at risk, off the session count',
        'Board-level coverage limits',
        'A session count',
        'Stays visible on the first layer',
      ],
      'Also at risk, off the session count',
      /\bAlso at risk, off the session count\b/i,
    ),
    isItOnTrack: ruled(
      [
        'Is it on track?',
        'Drift',
        'Reading evidence and scope',
        'Whether work is complete',
        'Session progress card',
      ],
      'Is it on track?',
      'label',
    ),
    goalCheck: ruled(
      [
        'Goal check',
        'New label',
        '`auto-steer` and its setting, limits and record',
        "Check progress, which is Compass's own reading and never reaches the agent",
        'Session page card. The skill action and flag keep `auto-steer`',
      ],
      null,
    ),
    checkTheGoalNow: ruled(
      [
        'Check the goal now',
        'New label',
        'A press that waits for the next pause',
        'Check progress',
        'Goal check card. Reads Ask again after 12 hours without a pause',
      ],
      null,
    ),
    reportedDone: ruled(
      [
        'N of M reported done',
        'New label',
        "The agent's own list for one check",
        'A departure or a level, which Compass reads for itself',
        'Always above "This is what the agent said. Compass did not check it."',
      ],
      null,
    ),
    stillOpenLine: ruled(
      [
        'Still open',
        'New label',
        'A line the agent did not report as done',
        'Departs from your goal',
        "Beside Done, You changed this and The agent didn't say",
      ],
      null,
    ),
    rightNow: ruled(
      [
        'Right now',
        'Active now',
        'Published current work and coming-next signals',
        'Count of sessions in the Working state',
        'On Sessions the earlier group names its time window',
      ],
      'Active now',
      'label',
    ),
    whatsHappened: ruled(
      [
        "What's happened so far",
        'Session activity and summary areas',
        'Session history and sources',
        'A goal verdict',
        'Session page section',
      ],
      null,
    ),
    atAGlance: ruled(
      [
        SESSION_LIST_WORDS.atAGlance,
        'Session facts spread across the page',
        'Published session facts',
        'What the session intends to do',
        'Section title on the Session page',
      ],
      null,
    ),
    all: ruled(
      [
        'All',
        'Unfiltered Sessions list',
        'Published Sessions population',
        'Working sessions alone',
        'First Sessions tab',
      ],
      null,
    ),
    activeToday: ruled(
      [
        'Active today',
        'Active',
        'Evidence of recent project activity',
        "A session's Working state",
        'Projects group',
      ],
      'Active',
      'label',
    ),
    noRecentActivity: ruled(
      [
        'No recent activity',
        'Recently observed',
        'Published project activity history',
        'The Quiet session state',
        'Projects group',
      ],
      'Recently observed',
      'label',
    ),
    stateNotKnown: kept([
      SESSION_ROW_WORDS.stateNotKnown,
      'Blank tile slot',
      'An idle report with no recorded turn end, or no published state',
      'The Quiet session state',
      'Neutral grey tile with a dashed circle',
    ]),
    idleWithoutStop: kept([
      SESSION_ROW_WORDS.idleWithoutStop,
      'State not published',
      'An idle report without a recorded turn end',
      'The Quiet session state',
      'Text line beside the State not known tile',
    ]),
    stateNotPublished: kept([
      'State not published',
      'Keeps current label',
      'The missing state field',
      'The Quiet session state',
      'Text line beside the State not known tile',
    ]),
    waitingOnChild: kept([
      'Waiting on child',
      'Keeps current label',
      'The reported child and relationship',
      'Waiting on you',
      "Text line; the tile shows the session's own state",
    ]),
    readByScanning: kept([
      'Read by scanning: no turn end can be observed here',
      'Keeps current label',
      'Collector scope',
      'The Quiet session state',
      'Text only',
    ]),
    showTechnicalDetails: ruled(
      [
        SHOWN.showTechnicalDetails,
        'Separate technical controls',
        'Activity log, AI use, limits and raw evidence',
        "What Compass can't see",
        'Opens in place on the surfaces with technical evidence',
      ],
      SHOWN.showTechnicalDetails,
      /\b(?:revision\s+#?\d+|entry\s+(?:id|number|#\d+))\b|\[\d+(?:\.\d+)?\]|\b(?:[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}|(?=[a-f0-9]*[a-f])(?=[a-f0-9]*\d)[a-f0-9]{8,64})\b/i,
    ),
    hideTechnicalDetails: kept([
      SHOWN.hideTechnicalDetails,
      'Keeps the same subject as Show technical details',
      'Closes the inline disclosure',
      'Other collapsible sections',
      'Only while the layer is open',
    ]),
    activityLog: ruled(
      [
        SHOWN.activityLog,
        'Full activity',
        'Session record',
        'Session summary',
        'Names the technical tab and citation destination',
      ],
      null,
      'phrase',
    ),
    aiUse: ruled(
      [
        'AI use',
        'Separate model and quota controls',
        'Model and quota settings',
        'The AI allowance',
        'Names the Settings section',
      ],
      null,
    ),
    aiUseAndPrivacy: ruled(
      [
        'AI use and privacy',
        'Separate model controls and disclosures',
        'Model settings and what is sent',
        'The AI allowance',
        'Names the Session technical tab',
      ],
      null,
    ),
    pullRequestRead: ruled(
      [
        'Read pull request status',
        'Turn off the pull request read',
        'Account-wide GitHub and GitLab check reads',
        'An individual recorded pull request read',
        'The flag and route stay',
      ],
      null,
    ),
    settingsUsageConsent: ruled(
      [
        'Show my AI allowance',
        'No dedicated Settings section',
        'Browser-stored usage consent',
        'An account setting',
        'Labelled as kept in this browser',
      ],
      null,
    ),
    customize: ruled(
      [
        'Customize',
        'Always-visible prompt limits',
        'Prompt size controls',
        'Your AI allowance',
        'Opens How much a progress check reads',
      ],
      null,
    ),
    // Plan board.
    planAskWithoutText: kept([
      PLAN_WORDS.askWithoutText,
      'New label',
      'A log ask whose words the Plan settings keep off the board',
      'No open asks',
      'Open asks on Plan',
    ]),
    planBlocked: kept([
      PLAN_WORDS.blocked,
      'New label',
      'A lane with work that cannot continue',
      'A session waiting for a reply',
      'Plan lane and tracker group',
    ]),
    planCannotTellSessions: kept([
      PLAN_WORDS.cannotTellSessions,
      'New label',
      'Compass lacks evidence to check the lane, or a session it could not place may belong to it. The lane may still list known matches.',
      'Compass found no session for this',
      'Plan lane and Open asks on Plan',
    ]),
    planFoundNoSession: kept([
      PLAN_WORDS.foundNoSession,
      'New label',
      'Compass had enough folder or branch evidence to check for matches and found none.',
      "Compass can't tell which sessions work on this",
      'Plan lane',
    ]),
    planCompleted: kept([
      PLAN_WORDS.completed,
      'New label',
      'When the tracker recorded completion',
      'Target, a planned date',
      'Plan goal and lane dates',
    ]),
    planDone: kept([
      PLAN_WORDS.done,
      'New label',
      'A lane whose tracker row is done',
      'Ended, a session state',
      'Plan lane and tracker group; the only group the progress count counts as done',
    ]),
    planDropped: kept([
      PLAN_WORDS.dropped,
      'New label',
      'A lane set aside and left out of the progress count',
      'Done, a finished lane',
      'Plan lane and tracker group',
    ]),
    planInProgress: kept([
      PLAN_WORDS.inProgress,
      'New label',
      'A lane with work underway',
      'Working, a session state',
      'Plan lane and tracker group',
    ]),
    planLane: kept([
      PLAN_WORDS.lane,
      'New label',
      'A line of work serving a plan goal',
      'Working, a session state',
      'Lane stays in setup',
    ]),
    planNoLanesFound: kept([
      PLAN_WORDS.noItemsFound,
      'New label',
      'A complete tracker read with no issues to show',
      'Not measured',
      'Tracker source on Plan',
    ]),
    planNoTrackerAsks: kept([
      PLAN_WORDS.noTrackerAsks,
      'New label',
      'A complete ask read with no matching issues',
      'Tracker asks are not measured.',
      'Waiting on you on Plan',
    ]),
    planNotDecidedYet: kept([
      PLAN_WORDS.notDecidedYet,
      'New label',
      'A design note the decision log has not marked decided',
      'Product decisions',
      'Design section on Plan',
    ]),
    planNotMeasured: kept([
      PLAN_WORDS.notMeasured,
      'New label',
      'A lane with no usable state, or an incomplete tracker read',
      'Planned, a lane not started',
      'Plan lane group and tracker source state',
    ]),
    planPlanned: kept([
      PLAN_WORDS.planned,
      'New label',
      'A lane whose tracker row is not started',
      'Not measured',
      'Plan lane and tracker group',
    ]),
    planProductDecisions: kept([
      PLAN_WORDS.productDecisions,
      'New label',
      'Decisions from the plan design notes',
      'Decisions, the Project tab',
      'Design section on Plan',
    ]),
    planReadTheGuide: kept([
      PLAN_WORDS.readTheGuide,
      'New label',
      'The link from Plan setup to the public setup guide',
      'Set up the Work map, the setup heading',
      'Plan setup, before a settings file exists, and Plan when its settings are refused',
    ]),
    planReadingGitHub: kept([
      PLAN_WORDS.readingGitHub,
      'New label',
      'A GitHub read is queued or running',
      'A complete empty read',
      'Tracker source on Plan',
    ]),
    planReadingLinear: kept([
      PLAN_WORDS.readingLinear,
      'New label',
      'A Linear read is queued or running',
      'A complete empty read',
      'Tracker source on Plan',
    ]),
    planSessionsNotChecked: kept([
      PLAN_WORDS.sessionsNotChecked,
      'New label',
      'The board has not listed sessions yet, or the board does not list a matched session yet',
      'Compass found no session for this',
      'Plan lane',
    ]),
    planSetUpPlanBoard: kept([
      PLAN_WORDS.setUpPlanBoard,
      'New label',
      'The heading over the prompt that has a coding agent write the Plan settings',
      'Read the full guide, the link to the manual steps',
      'Plan setup, before a settings file exists',
    ]),
    planStatusNotRecognised: kept([
      PLAN_WORDS.statusNotRecognised,
      'New label',
      'A tracker status word the settings do not list, never echoed',
      'Not measured',
      'Plan lane group and tracker row',
    ]),
    planTarget: kept([
      PLAN_WORDS.target,
      'New label',
      'The tracker’s planned date for a goal',
      'Completed, a recorded outcome',
      'Plan goal dates',
    ]),
    planTrackerAsks: kept([
      PLAN_WORDS.trackerAsks,
      'New label',
      'Open issues with a declared label assigned to the signed-in account',
      'Log asks and sessions waiting for a reply',
      'Waiting on you on Plan',
    ]),
    planTrackerAsksNotMeasured: kept([
      PLAN_WORDS.trackerAsksNotMeasured,
      'New label',
      'An opted-in source lacks a complete ask read',
      'No tracker asks.',
      'Waiting on you on Plan',
    ]),
    planUpdated: kept([
      PLAN_WORDS.updated,
      'New label',
      'When the tracker last changed a goal',
      'Completed, a recorded outcome',
      'Plan goal dates',
    ]),
    planWaiting: kept([
      PLAN_WORDS.waiting,
      'New label',
      'An entry paused on something outside it',
      'Waiting on you on a Work map item or session',
      'Tracker table on Work map',
    ]),

    // Work map.
    workMap: kept(
      [
        SHOWN.plan,
        'Plan page',
        'Goals, steps and items from declared files and trackers',
        "A project's plan on its Project page",
        'The plan slug and --no-plan flag stay',
      ],
      'phrase',
    ),
    workMapGoal: kept([
      'goal',
      'Keeps current label',
      'The outcome the items work toward',
      'A session goal',
      'Work map',
    ]),
    workMapStep: kept([
      'step',
      'Keeps current label',
      'A named group of items within a goal',
      'Across all steps',
      'Work map',
    ]),
    workMapItem: kept([
      'item',
      'Lane on Work map',
      'A tracker issue or a line of work from files',
      'A session linked to it',
      'Lane stays in setup',
    ]),
    workMapAcrossAllSteps: kept([
      'Across all steps',
      'New group',
      'Items that serve the whole goal',
      'Items in a numbered step',
      'Counts once in the goal bar only',
    ]),
    workMapSummary: kept([
      'Work map summary',
      'Optional session summary',
      'The text Work map gives a new session about its item, when plan files turn it on',
      'A session summary, the stored account of what a session did',
      'Work map setup',
    ]),
  }) as const)();

/* Only literal retired labels are compiled from Replaces. Rows that describe
   an old layout or explain a migration have no retirement. Ambiguous labels
   match a state or level label without banning their ordinary use in prose. */
function retiredPatterns(row: GlossaryRow<string | null>): RegExp[] {
  const { retirement } = row;
  if (row.status !== 'ruled' || !retirement) return [];
  if (retirement instanceof RegExp) return [retirement];
  return row.replaces.split(', ').map((label) => {
    const words = label.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    if (retirement === 'phrase') return new RegExp(`(?<!\\w)${words}(?!\\w)`, 'i');
    return new RegExp(
      `^(?:(?:Session )?state:\\s*|(?:Progress )?level:\\s*)?${words}(?:\\s*\\(\\d+\\)|\\s+so far|\\s*[·:]|$)`,
      'i',
    );
  });
}

export const FIRST_LAYER_RETIREMENTS = /* @__PURE__ */ Object.values(GLOSSARY).flatMap(
  retiredPatterns,
);
export const FIRST_LAYER_EXCEPTIONS = /* @__PURE__ */ Object.values(GLOSSARY).flatMap((row) =>
  row.status === 'ruled' && row.allowed ? [row.allowed] : [],
);

export const PROGRESS_LEVEL_WORDS = new Map([
  ['none_or_low', GLOSSARY.onTrack.plain],
  ['medium', GLOSSARY.slightlyOffCourse.plain],
  ['high', GLOSSARY.offCourse.plain],
  ['extreme', GLOSSARY.wayOffCourse.plain],
]);
