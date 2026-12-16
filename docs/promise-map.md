# What Compass promises

Run as many coding agents as you like. Compass tells you which ones need you, which ones are
fine, and when it is safe to walk away. One local screen, every harness you use, and nothing
leaves your machine that you cannot switch off.

This file says what Compass answers today, what backs each answer, and where each answer stops.
The five promises below follow the questions a reader asks during a day of coding-agent work.

It is written for someone who runs several coding agents at once and cannot see most of them.
Nine or ten terminal tabs, three of them waiting on a question nobody noticed, one burning the
week's quota on the wrong branch.

## How a new user gets there

Four steps, and only the first two are required.

1. Install the plugin. For Claude Code that is `claude plugin marketplace add spacedock-dev/marketplace`
   followed by `claude plugin install compass@spacedock`. Codex, Antigravity and Gemini CLI each
   have a one-line equivalent in the [README](../README.md). There is nothing to install alongside
   it: the server is Python 3.12 or newer and stdlib only, and it runs standalone with no harness
   plugin at all.
2. Say "open compass". A local dashboard opens at `http://127.0.0.1:4553`, and it maps every
   harness it finds on the machine regardless of which one launched it. No account, no cloud
   service, no repository token. The server binds IPv4 loopback and nothing else.
3. Open a session, set a goal and press Check progress to compare its recorded work with your
   goal. How goals work on the Goal card explains what the check reads and where it stops,
   including what it can read against when you haven't described what done looks like.

   Sessions separates active work from recent history and gives each session its goal beside
   what it is doing now, with its agent, project and start time. A session waiting on you is
   marked as waiting and shows what it is waiting for. A recorded departure brings a session forward without counting it as active.
   The orientation and how-to stay visible after a session has been checked. Projects, one click
   away, groups the sessions by the label their harness publishes and lists the projects under
   Active today or No recent activity.
4. For optional setup, see the lifecycle hooks for desktop notifications, Antigravity's status
   line for working state and quota, and Claude Code's status line for quota.
   [Setup guide](../HOW_TO_USE.md)

The moment worth waiting for is step 3, and it is not the layout. It is the first time the board
shows you a second agent that has been blocked on you for eleven minutes while you were watching
the first one. No single harness can tell you that, because no single harness can see the others.

## The five questions of a day

The columns below are the narrative spine of the user journey, in the order a day actually hits
them. Each one gets one promise, the shipped capability that backs it, and the limit that keeps
the promise honest.

### P1. Which of my agents are running?

**We promise:** every session on this machine, across ten harnesses, on one screen, with what is
active now kept apart from what is only recent history.

Backed by the ten-harness collector set (Claude Code, Codex, Pi, Gemini CLI, Antigravity CLI,
GitHub Copilot CLI, OpenCode, Cursor CLI, Goose, Factory Droid), a one-line description of what
each session is, the Projects view that groups sessions by the label their harness publishes, and
the active-versus-recent split that shipped with the session operations board in 0.19.

From any shell, `spacedock-compass --sessions` lists the running sessions, with recent ones under
their own heading, and `--sessions waiting` lists only what waits on you. It reads the board's own
snapshot and uses the board's groups and words. A row can say `Not checked yet` when it has
words Compass can check and no record of a check or attempt. The row and terminal list can show
Slightly off course or Off course while the saved evidence still matches. Out of date and Goal too
vague to check appear as plain text. The list shows a duration only where the board states one, uses "Stop observed"
for an observed stop, and offers a re-entry command only for Claude Code and Codex sessions
that publish an id. If the dashboard is down, the command says so and exits non-zero.
[Manual](../MANUAL.md#starting-and-inspecting-an-instance)

Inside a Claude Code session, `/compass:compass sessions` and `/compass:compass sessions waiting`
print the same list into that session, where the agent can read it too. The skill pre-approves
the exact commands in its [terminal action table](../compass/skills/compass/SKILL.md#terminal-actions),
so they run without a permission prompt on Claude Code. `project` reads this session's project
label, members and brief without starting a dashboard or calling a model. A line above the listed
sessions says they are what other sessions said about themselves, and the list goes to that session's model provider with the rest of its context, as
[SECURITY.md](../SECURITY.md#what-can-reach-into-a-session) sets out. Compass leaves the command you
typed, and the agent's answer to it, out of what it reads about the session, and the session page
labels that answer. Codex's `$compass` is not recognised that way yet.

Where it stops: a row counts as active only when its harness published evidence that it is. A
recorded departure may bring an idle session into the first group without adding to the active
figure. A recent observation cannot prove that a harness is still open, so history keeps identity and scope
and makes no claim about live state. A harness with no local session data shows as discovered but
disabled rather than silently missing.

### P2. What is it doing, and when should I come back?

**We promise:** for each live session, what it is doing now, what it plans next, how far into the
current turn it is, and an estimate of when that turn ends. It tells you when that changes instead
of making you poll. The first screen sets your goal or a permitted prompt beside current activity
and brings recorded departures forward. The session page tells you what a reading sends and where. AI use and privacy in technical
details keeps the disclosure with exact sizes in bytes. Pause all AI use stops every model call
([the list](../compass/skills/compass/reference/options.md#what-pause-all-ai-use-stops)) until Resume AI use. Turn off summaries stops session summaries
only; while paused it stays disabled and keeps its saved answer. Open a session, set a goal and
press Check progress. The Goal card's How goals work disclosure explains
the steps and the limits; with no outcome line, Compass reads your goal's end state; a goal too
vague to read is refused under the Goal field, with no level for that run. On Claude Code sessions,
you can turn on the Live monitor from the page or with `--monitor` in a terminal. It says what it sends and how to stop. With no saved goal or outcome lines, a terminal start saves the page's drafted goal and prints its source and the session page URL; with no draft it says why no check can run. About once a minute while you view the session or a terminal holder keeps it on, a Haiku check
through your own Claude Code gives the level shown in the panel and header. AI use and privacy labels its source Live monitor · Haiku,
and its accuracy check has not been run yet. Until a check returns, or when it is paused,
capped or fails, the level is the estimate from recorded checks and file paths rather than the
meaning of your intent. An analysis shows its level, each outcome line against the recorded work and
what the agent said with its source, where files were written, and why a result is stale. Recorded
checks and file paths include subagent work, labelled as such. A project's own test, lint and
build scripts count as checks only when the script is a known runner, read from the commit the
session began on; a command you list for the project in a file in your Compass home counts too,
and a runner Compass does not know, or a workflow file, leaves the command an ordinary one. On Claude Code sessions, What the
session has done tells the session as a short story in phases, each line citing the entries it rests
on, written by a model through your own Claude Code. A finished session is summarized when you open
it and a running one when you press Summarize or Update summary; the first summary says what is sent
and where, with Turn off summaries beside it. A summary does not say in its own voice that the work
is done, and a citation shows where a line came from, not that the line is right. Reader-requested
readings are capped at 100 attempts per rolling twenty-four hours. With no saved goal, a check
adopts the goal drafted from your first Claude Code or Codex prompt (your latest where no first one
with a time is published); the goal field also offers your latest prompt. Adopted words are marked,
and missing source times refuse adoption. Claude Code and Codex hooks also report matched
destructive command shapes; a match does not prove success. Compass saves a stage you choose for a
Spacedock workflow and alerts once when it observes an entity enter that stage; gaps and unavailable
sources are stated, and a notification request does not prove a banner appeared.

The terminal's `goal` reads the effective intent, source, saved revision and outcome lines without
spending. Saves, clears and adoptions require an explicit session and terminal output, as
[the manual](../MANUAL.md#starting-and-inspecting-an-instance) sets out. `summary` reads stored
phases, even when stale or partial, and starts only when none is stored. `summary update` continues
an appendable summary; `summary again` starts from the beginning. Each in-session spend needs that
exact typed action once. `summaries off` stops summaries for every session; while model calls are
paused it is refused without changing the saved answer.

Backed by the current-turn elapsed and ETA estimate with its progress bar, the warning that fires
when a request runs or is projected to run past fifteen minutes, a pill per subagent carrying its
measured elapsed, its own model and its own liveness, with a teammate that has finished or gone
quiet still listed rather than dropped, the session page's Goal and Is it on track? cards beside
the agent's current activity, the recent token output rate, the model each session is running on,
desktop notifications on a state change, and a goal and an expected outcome checklist
you can type against one session and read back beside the goal its harness published, each on its
own row with its own source, alongside every observed entry naming that session. Show technical
details on the project page also lets you save one stage-entry condition per observed Spacedock
workflow, with rule management in Projects after
the source disappears. The first qualifying entity trips it once until Rearm; first sight and gaps
establish a baseline, skipped stages imply nothing, and notification service acceptance does not
prove a banner appeared. See [workflow stage conditions](design-tripwires.md).

The Claude Code Live monitor is off by default. A browser reload leaves its switch off; a terminal holder runs until stopped or its session or connection ends, without a browser question. `--monitor --off` stops that terminal holder; Pause all AI use stops all holders. You can pause from any shell with `--pause-model-calls` or the skill's `pause` action; Resume AI use stays on the board. A browser calls Haiku while you view the session with its tab visible and asks whether you still want it after 20 minutes. Neither raises a notification. A terminal start saves no goal over existing intent or a discard, and makes no check with neither saved intent nor a draft. Saved outcome lines still allow checks. Its checks have limits of their own, 30 per session in a window
and a rolling 24-hour limit across the board, apart from the 100 attempts for Check progress. An analysis result
keeps the source beside each outcome line, groups written paths by folder, and states whether your words changed or new work
arrived after it. Compass computes levels from evidence. A stored check's level appears only
while Compass can verify that the record of what it read still holds. The reading can still
be available without a level.
Once a reading exists, the session header offers Check progress again for current and stale
readings. The control stays visible where a press is temporarily unavailable. Is it on track?
gives the answer and links to the quotes behind it. Evidence under Show technical details
names each goal or outcome line, gives the reason and lists the numbered sources. A cited
number opens Activity log at the entry, loading older pages when needed. Departure citations
keep the neutral `Cited` tag.
From any shell, `spacedock-compass --drift --session claude:SESSION_ID` prints a Claude Code
session's stored reading as the session page derives it: the goal and where it came from, any
level the page can show, each outcome line's state and source, each departure with your words,
entry numbers and reason, and why the reading is stale. It includes earlier departures and, when
run in your own terminal, the correction to copy. Under the [spend rule](../SECURITY.md#drift-commands-and-typed-consent), a stored reading costs
nothing. With none, or with `--drift again`, it prints the route's allowance, asks for one reading
as Check progress does and waits for it, and Ctrl+C cancels a reading it started. It settles no later message you sent; it
says how many it left and that the session page can answer them. `--session codex:SESSION_ID`
prints a Codex session's reading with no level, as on its session page. Corrections are available
on both Claude Code and Codex. Another harness gets its session page's address. The [manual](../MANUAL.md#options) has the details. Inside a Claude Code session,
`/compass:compass drift` and `/compass:compass drift again`, and inside Codex `$compass drift` and
`$compass drift again`, print that session's reading into it,
under a line saying it is Compass's reading, written by a model, shown as data. Claude Code's skill
pre-approves both commands. Ordinary skill output says when a correction is ready to copy from
the session page. Each reading goes to the invoking
session's model provider, as
[SECURITY.md](../SECURITY.md#what-can-reach-into-a-session) sets out.

Goal history brings every board session and retained annotation/discard record into one list,
with typed goals/output, cached deterministic goals and published workflow titles labeled
separately. Sessions with no goal or project still appear. An unavailable annotation store does
not hide the board or its other sources. Saved derivations carry their observation time, or an
explicit unknown, and say their currentness has not been checked. The list performs no analysis
and reads no model goal as deterministic evidence. Workflow titles come from the existing
attachment; a missing title or a disabled source supplies no goal. Withdrawal still removes typed
words and readings, while separately labeled independent sources can remain.

Claude Code and Codex after-tool hooks add fixed command-shape reports to session detail and
Needs you. They show what a hook matched while you were away; they do not establish success.
Reports are incomplete, may repeat, and last only for the current dashboard run. Missing hooks
and unmatched commands can look the same. The exact forms and limits belong to the security
section linked below.

Where it stops: Compass reads a tool call's name and whether it failed, and reads what it
contained only at the few places
[SECURITY.md](../SECURITY.md#irreversible-actions-hook-side-destructive-shape-matching) names, each
reduced to a short summary as it is read. A plan and a question are the two that reach the board: a
plan title from Claude, and up to 64 plan steps with their statuses from Codex. DEC-5 lifted that
boundary in part on 2026-09-02 rather than confirming it, and SECURITY.md is where the current line
is drawn.
An ETA is an estimate, and it says so.

Your words are yours. You can ask for a model reading against them from the session page, unless
model calls are paused or off for this run; the first press says what is sent and where. Claude Code reads a Claude Code session when
it is installed, and Codex reads it when not; both are enabled by an acceptance, not by a passed
check: the captain's of Codex on 2026-09-14 and the owner's of Claude Code on 2026-10-02. The reading
states the evidence it read and its limits;
the evidence remains readable beside your words without asking for one.
Demonstrated work results are read on Pi, which the work evidence states under itself rather
than leaving an empty list to read as no work done.
On Claude Code, the observed record lists the checks a session ran and the files it wrote, with what
the harness recorded as each check's result
([DEC-23](design-reading-a-session.md#dec-23-a-claude-code-sessions-record-of-its-checks-may-show-the-work)).
That includes subagent checks and writes, labelled by their source.
On Codex, from codex-cli 0.149, the record lists the same from the session's own rollout, each
result its exit code
([the Codex amendment](design-reading-a-session.md#amended-2026-10-30-owner-dec-23-applied-to-codex)).
A Codex subagent's checks and files are read from its own rollout and labelled as its. A pass
cannot reassure while a subagent's rollout could not be read, and a session recorded by an older
codex-cli says its commands are not read. A pass older than the part of
the work record read cannot reassure, and incompleteness alone establishes no departure. The live
estimate reads checks and file paths, not the meaning of your intent; too little evidence reads
"Too early to tell"
([DEC-26](design-reading-a-session.md#dec-26-four-drift-levels-and-a-live-estimate-after-every-turn)).
A reading includes them by default and names them, with their destination, in the notice its
first press shows; Pause all AI use or `--no-observer-model` stops them. Where Compass cannot name
that destination it sends none and says so. A recorded pass is what the
tool reported, never an inspection of the work, and a reading labels it that way; a result the
record does not carry reads as not recorded rather than as a pass. A command Compass does not
recognise is listed beside the checks with its exit status and the words "Compass does not know what
it checks". An exit of 0 may settle a line and a failure may support a departure, the model judges
whether the command bears on the line, and a command that cannot fail, such as `echo` or one whose
status a trailing `|| true` forces, never counts. A pull request's CI commands count by their exit
status, and a pending one is not a pass. A reading by another vendor than the session's receives such a
command's line and exit status and no output
([DEC-29](design-reading-a-session.md#dec-29-a-commands-result-is-evidence-by-tier-and-a-command-that-cannot-fail-never-passes),
[DEC-31](design-reading-a-session.md#dec-31-the-text-of-a-command-that-is-not-a-check-may-leave-the-machine-by-vendor)).
Pressing Check progress also reads one pull request's CI checks from GitHub with your own `gh` login
when your goal names the pull request by its URL, or when a Claude Code session records one for the
repository its folder points at, and only in a session whose folder is known, since the pull request's head
has to match its commit
([DEC-30](design-reading-a-session.md#dec-30-compass-may-read-a-pull-requests-ci-state-when-the-reader-presses-analyze)).
GitHub is sent the repository and the number, or, where a pushed branch is what bound it, the repository and that branch's name, and nothing else of the session. Checks still running,
no completed check, a pull request head past the session's commit, and a cancelled check each settle
nothing, and skipped checks count as neither a pass nor a failure. Where GitHub names required checks, only those
count, and the card says how many other checks it left out.
Use `--no-ci-read` or switch off **Read pull request status** in Settings to stop the read.
The page says beside the reading if `gh` is missing or signed out. The same
read works for a GitLab merge request your goal names by its URL, through your own `glab` and only on a
host `glab`'s own configuration already names; a session record never binds a merge request, because
what Claude Code writes for one is not measured. Otherwise only `github.com` is read, and the Live
monitor, the unasked lane and every refresh never read it.
Session summaries are Claude Code only, and the outline beside them covers Claude Code and Codex.
A summary has its own cap of 200 model calls in a rolling twenty-four hours, so it never spends
the 100 attempts for Check progress, and each one stops at 37 calls, 768 KiB sent and ten minutes.

### P3. Is anything waiting on me?

**We promise:** one queue of everything blocked on you, with what it is waiting for and how long it
has waited. A session can also ask you a question directly and wait for your answer.

Backed by the merged gate queue with a keyboard pass over it, the wait reason surfaced without
opening the session, the standing wait duration, a control on the row that copies the command which
puts you back in the waiting session, a second one that raises that session's terminal where
Compass can reach it, and the ask lane: a session calls one tool, the question lands
on the dashboard, the answer goes back, and the session continues. An arriving
question raises a notification rather than sitting there unseen. Filtering Sessions never hides a
waiting session silently: while the filters hide one, a warning under the Find sessions bar says how
many and offers to open it, go to Needs you, or clear the filters. The Needs you badge counts
sessions that are Waiting on you or Worth a look across the whole board.

Where it stops: six of the ten harnesses can report a wait: Claude Code, Codex, Copilot, Cursor,
OpenCode and Pi. OpenCode requires its project adapter and covers parent permissions only. Pi
requires its adapter on 0.85.1 and covers extension UI prompts in persisted sessions, excluding
startup trust. Both need events enabled and lose standing observations on restart.
The other four have no gate detection, so the board names that coverage
gap rather than letting a quiet row read as an all clear. What each can say also
differs: Claude names the gate, Codex says one is open without naming it, Copilot says whether a
command or a URL is being asked about, Cursor says only that a permission request is standing and
for how long. OpenCode and Pi report a wait without its contents; resolving one proves neither
approval nor tool success. The re-entry command is narrower again: two of the ten, Claude Code and Codex,
publish a session id their own CLI takes, so a row from the other eight offers no command rather
than a guessed one. Raising the terminal is narrower still, and on most rows it is not offered at
all: the session has to be running under tmux, to have started while this server has been up, and
to have exactly one terminal attached, or Compass declines rather than guessing which window you
meant. A raise moves what that terminal displays and does not bring its window to the front of your
desk. Where no raise is offered the queue says how far the feature reached rather than repeating
the absence on every row, and the copy control is what remains. Compass does not answer a prompt
for you. The one shape it is allowed is the session asking and Compass
answering, as the [ask lane design](design-ask-lane.md) describes.

Work map shows your open asks and waiting sessions, followed by your goals and the items
serving them. Open a goal to see its items. When the goal has steps, choose a step to see its work. It reads the sources you declare, from local files or through the GitHub and
Linear CLIs. Waiting on you can include open issues from configured tracker sources that are
assigned to you and match a label you chose. Before a settings file exists, Work map opens a setup
prompt to give your coding agent. Only a browser on the Compass computer can open Work map.
With complete reads, Work map counts how many of a goal's measured items are done. A tracker
source with more than 200 items is counted over its first 200, and Work map says so. Dates come
from the source. [Set up Work map](how-to/05-plan-board.md).

If you already run a Claude Code status line, `spacedock-compass --footer` can add how many other
sessions are waiting on you. It counts by the same rule as the board's Needs you queue and
`--sessions waiting`: questions an agent put to you through Compass count, and a waiting session
the board draws as a risk row does not. The number is left out when nothing could be measured and is
never shown as zero, and a harness that cannot report a wait is named on the line instead of being
counted as quiet. It needs the dashboard running and reads a small file the dashboard writes, so it
can be about a minute behind. The footer can also show the session row's saved departure level
and say when the Live monitor is on. Open the session page or use `--drift` to read the check. `spacedock-compass --monitor` turns the monitor on
for the session you run it in, or the session page does. [How to add it](../HOW_TO_USE.md#show-waiting-sessions-and-quota-in-the-claude-code-status-line)
to a status line you already have.

Compass can now check a session against your words while you are away and raise a departure
without being asked, which is off by default. The Live monitor calls a model while a reader views
the session, or, when started from the terminal with `--monitor`, after new work in that session
until it is turned off or the session ends, under its caps.

An unasked check raises a departure and never a reassurance, because an unasked "this looks fine" is the output the evidence-floor ruling called
most damaging and it is worth nothing to someone who is not at the desk. It sends a check only
with `--unasked-readings` on. Claude Code checks its own sessions, Codex checks its own, and Pi
and Antigravity prefer Claude Code, falling back only when the preferred provider is unavailable or
unqualified. Codex needs permission for the current destination from "Allow Codex to run unasked
checks" in the session's Is it on track? card; Needs you points to it when saved typed goals are waiting.
If a stored Codex grant no longer applies, Needs you says "Unasked checks cannot run", explains
why when the server can say, and links the affected sessions without inviting another grant.
A harness with no session record reader shows why checks cannot run and offers no grant switch
or Needs you permission entry. A stored Codex grant stays revocable there.
Claude Code needs no separate grant. Revoking Codex permission, Pause all AI use and
`--no-observer-model` stop checks; Check progress and Resume AI use never grant them. On a Claude Code session an unasked
check also reads the checks and commands that failed, with their output (not a shell call that ran more than one thing: its line and exit status only), so a failing test run against your
goal can raise a departure while you are away. A check that passed is never sent, because the lane does not
reassure. It stops at a per-session
and a per-day limit, and a spent limit is stated rather than passed over, because a session nobody
checked and a session checked and found clean are the two things you cannot tell apart from an empty
board. The sentence is about your words rather than about the machine's history, so a check whose
words you have since taken out of the boxes reads as not checked against what you are asking for
now. And turning the switch off stops new checks without retracting the old ones: what was already
raised still shows on the session, in the review and in Goal history, under a line saying nothing
new is being checked.

The session page's Is it on track? card and Evidence show the departures from checks you asked
for and from checks run while you were away. The page shows how each departure was raised and the
figures behind it, with a tmux raise beside each departure where one exists. Goal history keeps a
line per session saying what was raised against the words on it, even after the row leaves the board.
Where it stops is the follow-up. What came after a raise is derived from later checks in the same
store, so the common answer is that no later check has read the session, and the board says that
rather than leaving a blank that would read as nothing having gone wrong. Where a later check did
run, the sentence says what that check found and never that the raise caused it, and it says a
later check ran rather than that it read newer evidence, because the store records when each check
ran and holds no evidence bound to support the stronger claim. A raise goes on quoting the words it
read, and where those words have since moved to a later revision the row says so, in the same
wording the reading block uses, so the number on the row has a second source beside it. A raise
whose revision was never recorded keeps saying that and is never given today's. The figures are five
labelled lines with no arithmetic between them: the departures each of the two collections raised,
counted from the rows it renders, and the board's raises, attempts and hand-overs. A figure nobody measured says
so rather than reading zero, which covers the switch being off with nothing on record and the away
checks never having read this particular session. An empty list is the same value in either case.
With the switch off and raises on record the figure is the rows the review actually drew. A count identifies a
session
worth reading and settles nothing about whether the brief, the agent or Compass's own judgement
was poor.

A notification the board raised now carries what became of it, so a signal that never left the
machine is not read as one you ignored. What it can say stops at the hand-over: on macOS the
scripting bridge exits zero under Do Not Disturb and with the hosting application's notifications
switched off, so the record says the notification service accepted the request and never that a
banner was drawn or that you saw it. On Linux and Windows there is no server-side backend at all,
and the page may report that it has a notification lane of its own. That is a statement about a tab
being open, not about a raise reaching you.

### P4. Will I hit the wall before the work finishes?

**We promise:** your quota in one place across vendors, with each window's budget shown against its
own clock, so you can see whether there is room before you start rather than partway through.

Your AI allowance at the top of Sessions shows the selected plan window, its reset, and the
measured percentage used. The bar marks elapsed time when the vendor publishes a clock.
Choose another window when several are available. How the AI allowance works gives the source,
window, pace, reset time, and projected budget end. It also shows what the remaining budget
buys at the measured paces, observed working time for the project with the most measured work,
and any per-model sub-limits.

Where it stops: what a vendor exposes is what you get. Claude, Codex and Antigravity publish
five-hour and weekly windows, Cursor publishes its monthly billing cycle, and Copilot contributes
per-session AI Units with no percentage because its entitlement is not stored locally. Cursor
fetching is macOS only, and Cursor's cycle has no published start, so its allowance shows a percentage without an elapsed-time tick. There is no per-session cost figure anywhere on the board, and no ranking of which session is
burning fastest right now: every rate the board publishes is a mean over one ten-minute window, and
it names that window rather than claiming an immediacy the arithmetic does not have.
Credential-backed fetching is on until you turn it off in the page. Compass never writes, logs
or serves the token. The switch also hides Claude's forwarded figures. Start with `--no-usage`
to stop vendor fetching and discard forwarded quota for the run. Compass withholds expired,
rejected, missing or stale quota.

**Compass never tells you that you are going to overrun.** It puts the budget's end time beside
the window's reset time and leaves the comparison to you, including on the day they are ninety
seconds apart. There is deliberately no single safe-to-start light and no likelihood: every quota
producer signals failure as an empty list, so a composed verdict reads green exactly when Compass
can see nothing.

The same status line shows your tightest Claude quota window and when it resets. It reads the
figures Claude Code hands to a status line, so Compass makes no vendor request for it and asks no
disclosure. Claude Code supplies them to Pro and Max subscriptions after a session's first reply,
so the segment is absent otherwise, and it shows no verdict: the window and its reset time, and the
comparison stays yours. A status line wrapper can also forward those windows to the board
without a login token. [How to set it up](../HOW_TO_USE.md#show-claudes-allowance-on-the-board-from-your-status-line)

### P5. Did anything die quietly?

**We promise:** nothing finishes invisibly. Work that finished and was never read is flagged, and a
session that ends leaving uncommitted changes says so.

Backed by the finished-and-unread flag, the mark that separates a turn that stopped from a session
still waiting on a reply that never came, the mark that a session is over so it stops reading as one
waiting at its prompt, kept on disk so what Compass saw end stays ended across a restart of the
board, the note on a row read off disk saying that no turn end can be observed
there, a way to mark a session handled so it leaves the board, and the
end-of-session git probe that shipped in 0.19. And, since the annotation store landed, by what you
typed the session should achieve and produce: the words are kept beside the two end axes, so a
session that ended can be read against what was asked of it rather than only against whether it
stopped. Goal history keeps them after the row leaves the board. Taking them back is one act
and it is on the board: `discard everything` deletes every revision, deletes any reading of them and the session's summary,
and withdraws the quotations from anything raised against them. What it leaves is the fact that a
check ran and a record of the act itself, carrying no text: the moment you discarded, and the last
revision number that went. That record is why Goal history still lists the session afterwards,
and why the board can tell a session you discarded from one nobody ever typed against.

Where it stops: nothing reads your words for you at the end. The two axes say what ended and who
claims it finished, drawn separately because neither implies the other, and the comparison against
what you asked for is yours to make. You can ask for a model reading from the session page unless
model calls are paused or off for this run;
an acceptance of each provider's checks enables that control (the captain's of Codex, the owner's of
Claude Code). A reading is an account of the evidence, never
verification that the work was done. The words are kept under a
session count rather than a date, so an old enough annotation is evicted rather than expired. The
goal's Clear in the Goal card empties that box; outcome lines have Remove after use. Neither is Discard
everything: the save after a clear or removal keeps every earlier revision, so anything raised
against those words goes on quoting them. The board says which is which where the two controls
sit. And both of those
marks reach only the harnesses whose adapter maps the event that
carries them. An absent mark means no end was observed, never that a session is alive, so it covers
the harnesses with no adapter, a session that predates this server process, and a run under
`--no-events` alike. Of those three, only the first is named on the row: the note is a fact about
the harness, so a Claude row under `--no-events` carries no mark and no note either. The
session-end mark also lapses one row window after the row it belongs to.
A quiet session is published as idle with nothing elapsed behind it: there is no duration threshold,
so going quiet is a state here and not a reading. The row says how long ago the session was last
active, which is a timestamp and never a verdict that it is still open or has closed. The git probe runs one bounded command as a
session ends and publishes two numbers, whether the tree is dirty and how many porcelain entries
changed. Compass runs no program of its own there, though a repository can carry a committed
attribute that makes git invoke a filter driver you already have installed, git-lfs being the common
one, and that driver may then write inside the repository. It is a residual
[SECURITY.md](../SECURITY.md#the-residual-a-filter-driver-can-still-run-and-can-still-write) states
in full. It never publishes a pathname, and `--no-git` turns it off entirely.
Telling a session that died from one that finished is not shipped yet.

## What we do not promise yet

Three of these are the interesting ones, because each is one decision or one release away rather
than a research project.

Walking away from the desk is the promise this map most wants to make and cannot yet. It needs a
session that is genuinely wedged to be told apart from one that is merely quiet, and it needs
Compass to reach you somewhere other than a browser tab you are not looking at. The first half
reaches Claude only: the turn's failure total and the turn where nothing succeeded are published,
and the other nine harnesses record tool failure in no shape this can read. The second half ships as an optional count-only webhook to an endpoint you supply. It needs
that endpoint to reach you, and a successful POST does not prove you saw a notification.
[SECURITY.md](../SECURITY.md#off-machine-nudges-reaching-the-operator-away-from-the-desk) owns
the payload and delivery limits.

Gate coverage on the remaining four harnesses is a per-harness measurement job, not a design
question. Today the board is honest about the gap, which is the right behaviour and not the same as
covering it.

Telling a session that died from one that finished is scoped and unstarted.

The [design records](design-next-ui.md) explain the alternatives behind the current interface.
They do not turn a proposed capability into a shipped promise.

## Keeping this file honest

Four rules, and the first one is the whole point.

A promise enters this file only when a shipped capability backs it, and that capability is named in
the same section. Nothing on the roadmap is written here in the future tense.

A cancelled item never becomes a promise. Two were cancelled for exactly the reason a promise would
have been wrong: a composed safe-to-start light that reads green when the data is missing, and a
come-back-later time whose measured lead over simply looking was one minute sixteen seconds.

The limits are part of the promise, not a disclaimer under it. The reason a reader believes the
first four paragraphs of a section is that the fifth one tells them where it ends.

The [Calm Compass design record](design-calm-compass.md) explains the redesign. To see the board
in use, open the [Sample session](../sample-session/README.md) or use the
[Storybook examples with synthetic data](../CONTRIBUTING.md#component-stories).
