<a id="analyze-a-session"></a>

# Check progress

Press **Check progress** (Analyze drift) in the session header.
Before you press it, **What is sent** in the **Is it on track?** card shows what would go to the
reader and where. The first check runs on your press and shows a notice about the same.

## Before you start

- Set `SKILL` to your Compass skill directory, as [Several installed copies](26-troubleshooting.md#several-installed-copies) shows.
- A running dashboard, open in your browser, and a session on its board.
- Claude Code or Codex installed **and signed in**. Either reads the session, and whichever one does draws from your AI allowance.
  Signed out, the check spends nothing and says so: "Claude Code said it is not logged in", then "Next step: Sign in to Claude Code on this machine, then check progress again."
- **Security.** A check sends session text to your model provider; **What is sent** shows what and where before you press. [SECURITY.md](../../SECURITY.md#long-analysis) has the long-analysis limits and data handling.

With no saved goal, the check adopts the goal drafted from your first
permitted Claude Code or Codex prompt, or from your latest prompt where no first prompt with a time
is published. Type in the open field on the **Goal** card, or open **Use your prompt** and choose
from up to five of your own prompts in this session. Your choice fills the field.
Press **Save goal** to save the words.
To change a saved goal, press **Edit goal**. A line above the box says where the words came from
("Drafted from your first prompt", then "Your edit of your first prompt" once you change them),
and words you type over them say "You typed this". **Find goal** on the **Goal** card shows while no goal is saved and the session set no `/goal`. On your
press it sends the prompts you typed in that session to the same reader Check progress would use, counts
against the same daily limit, and does nothing while model calls are paused. If your own words
state a clear end state it fills the box, marked **Goal detected**, with the prompts it quotes
linked to their entries in **Activity log**, under **Show technical details**. The quoted words are
listed beneath. If Compass finds no clear goal, it says so and leaves the box as it was. Nothing
is saved until you press **Save goal**. An unavailable prompt time means you must type a goal
instead. The notice is remembered
across tabs and restarts and shown again if the destination or content tier changes. Where Compass
cannot name the destination (always on Windows and for a Codex base URL), a move between unnamed
destinations cannot be detected.
When a session that ran with `/goal` ends on Claude Code's own "goal met" verdict, or a Codex session's agent marks its goal complete, the **Is it on track?** card says so as the harness's claim, with the time and, for Claude Code, the reason it gave. After a progress check, Compass compares that claim against the files it wrote and the checks it ran, and says whether the record agrees, disputes it or cannot confirm it. A file the claim names that a later command deleted or moved away is a dispute, and the card names the file and the time. When the reason puts text in quotes that a check Compass recorded printed, the card names that check by its number, and still says it could not confirm the claim: output that holds a phrase is not a pass. Compass looks only at the last lines of a check that ran alone in its call, never at an `echo` or a file you read, and a quoted name of a remote CI job is left to the pull request's own checks. The claim never changes the progress level and never counts as a passing check.
When Claude Code gives up on a `/goal` it judged unreachable, the goal is over, and the **Is it on track?** card says so as the harness's claim with the time and the reason it gave. Compass has not checked that claim, and it changes no level. Above the Goal field, the Goal card says what became of an earlier `/goal` (replaced, met or given up, with the time) and, when you cleared it, "Your /goal was cleared" with the time. It never repeats the earlier goal's words, and it stays quiet while Compass is offering your newer `/goal`.

Use **Pause all AI use** in **Settings** or under **Show technical details**, **AI use and privacy** on a session page. Both apply to every session; **Resume AI use** resumes. Settings keeps the **Summaries** switch below it. While paused, Summaries is disabled and resumes with its saved preference; [options.md](../../compass/skills/compass/reference/options.md#options) says what shows beside it. Both work with `--no-annotations`. A Claude Code session is read by Claude
Code when `claude` is on the dashboard's PATH, and by Codex when it is not. Pi and Antigravity
sessions are read by Codex, or by Claude Code on a machine without Codex; the other six harnesses
have no reader ([matrix](../../COMPATIBILITY.md#harness-matrix)). The check draws from the reader's
AI allowance. Once the result is available, look in the footer of **Is it on track?** for **What is
sent**. If neither CLI is installed, the button's place says why. After the pause lands, Compass sends no session text to Claude Code or Codex and uses none of your tokens. An off saved before an upgrade stays paused. On **What's happened so far**, **Turn off summaries**
stops session summaries alone. On the same card, **Delete summary** takes two presses,
says what it removes before the second, and reports the deletion with its time; it removes one
session's saved summary, but it lasts until that finished session is opened again: opening it makes
a new summary and sends its text once more, unless summaries are turned off or model calls are paused.
For a native Claude Code session that needs several prompts, open **Check settings** under **Show technical details**, then **Long check for very long sessions**.
Review the route, saved goal and limits, then press **Start long analysis**. Opening the preview
reads no transcript bodies, fetches no CI checks and reserves no calls. Its source size and
prompt limit are estimates. Starting rechecks them. **Check progress** remains a separate
one-call action. Each reserved call in a long analysis counts against the same daily limit.
The plan allows at most 16 evidence calls and one final reconciliation call, but progress and
accounting report what actually ran, not that maximum.

If Start first saves a drafted goal, that press runs no analysis. Refresh the long preview,
review the saved intent and reading window, then press **Start long analysis** again.

Cancel requests a stop for that job; Pause all AI use stops further calls and stays paused until you resume.
Neither a reload nor a failure starts another analysis. If an attempt is withheld, fails or is
cancelled, the previous reading stays visible with the latest outcome beside it. A partial
reading may replace it with supported local departures and Can't tell for the rest; it is not
an all-clear for the session. Refresh the preview before another explicit Start. The
[long-analysis limits and data handling](../../SECURITY.md#long-analysis) describe what may be sent
more than once and what remains unknown.

Under **Show technical details**, open **Check settings** and **Unfinished long checks** to inspect
this session's recovery metadata, even while AI use is paused. **Refresh recovery records** reads it
again. Neither action starts recovery or resumes analysis. A recorded state does not prove whether
its process is alive.
**Check and discard superseded record** asks the server to verify eligibility again. It removes
only an eligible recovery marker, never stops a model or refunds calls. An unconfirmed response
stays uncertain and does not retry. **Analysis cleanup unconfirmed** means the long job remains
blocked, with the previous reading visible; it is not a completed analysis or permission to
start another one.

**Check progress** allows 100 attempts in a rolling twenty-four hours and says when more checks
become available. The session header shows "N of 100 daily checks left" only when 10 or fewer
remain. For a Codex goal summary, open **Show technical details** on the project page, select the
session and press **Summarize this session**. The first summary shows its own one-time notice.
It needs no startup flag.

A Claude Code reading includes its checks by default where Compass can name the destination: the
command, result, last 180 characters of output, written paths, every other command as its masked line
and exit status (with its output only when the reading runs on Claude Code itself), the repository and
number of a pull request the session created and the names of skills it used. The notice names tool output too.
`--observer-model`, `--allow-tool-output` and `COMPASS_ALLOW_TOOL_OUTPUT=1`: Accepted for
compatibility; has no effect. Pause all AI use or
`--no-observer-model` stops these calls.

On a Claude Code session, open **Show technical details**, then **AI use and privacy**, to
find the **Live monitor** switch. With its switch on, a Claude Code session page asks
Haiku through your Claude Code about once a minute while the page is open and its tab is visible, and it
stops when you turn it off, leave, hide the tab for good, or the session ends. After 20 minutes it asks
whether you still want it, and turns itself off if nobody answers within 10. It uses `claude-haiku-5-5`
unless you start the dashboard with `--claude-monitor-model` and another explicit Haiku ID. Turning it on
again after a reload is yours to do: nothing about it is remembered. Its limits are its own, apart from
the 100 attempts for **Check progress**.

`spacedock-compass --monitor --session claude:ID` turns the same monitor on from another terminal,
with no page open. Use the full id from the session's `Resume:` line in `--sessions`. It needs no
typed command and adds no turn to the watched session. Stop it with
`spacedock-compass --monitor --off --session claude:ID`, or paste the stop command printed after a
start. It checks only after new work and asks no 20-minute question.
[The terminal guide](../../HOW_TO_USE_TERMINAL.md#keep-the-live-monitor-on-without-a-browser-claude-code)
has the procedure; [MANUAL.md](../../MANUAL.md) lists what else ends it.

In **Settings**, go to **Your data** and choose **Forget everything** to see what `--forget` deletes
and keeps. **Copy** copies the commands to stop the dashboard and run the cleanup yourself.

`--forget` also stores model calls as paused and session summaries as off, without resetting
either rolling spend budget. Readings and goal summaries wait for **Resume AI use**, and
session summaries also wait for **Turn summaries on**. It deletes the local history store, the session-end store and the stored
session summaries, and exits. It belongs with `--status` and `--stop` rather
than in [Turn a feature off](25-turn-off.md), because what it does is not undone by running the next command without it:

```bash
python3 "<skill-dir>/launch.py" "<skill-dir>/server.py" --forget
```

It removes the history file whether or not the store was enabled, so turning the feature off and then
asking for the file to go does what it says. The discard-record sweep follows the same rule for the
same reason: `--no-annotations` is a switch for one run, not a statement about the file. The
session-end store goes with it, because both are the machine's memory of what it observed, and a
session whose end was recorded then reads as quiet again. Nothing over the loopback port can delete
history; this is the only way. It deletes nothing you typed: the goal and the expected outcome lines you wrote against a
session, any reading made against them, and that session's summary, go when you discard that
session's words on its session page. It takes two things out of that store, on the annotations it
can match to a session: the record of a discard, which holds when the act happened and no text, and
the progress check history, which holds the time and outcome of each recent check and no text. Both
are the machine's memory of something it did rather than anything you wrote. It also deletes `compass-copied-corrections.json`, the digests of corrections you copied
from Compass, which hold no text either. It deletes the item states saved for the Work map summary and the saved tracker status
records. Codex hold windows are kept so earlier messages stay
ineligible for adoption. Received launcher parent declarations go too, but the group labels
you typed stay. The declarations' stable lock file remains.

Stop every dashboard sharing the Compass folder first.
`--forget` refuses while an instance answers on the selected port, naming the history, end,
summary and annotation stores it preserved. A running server keeps history in memory and would
write deleted records back on its next observation.

It also refuses while any dashboard state file in the folder, on another port or in another
environment, lacks proof its writer is gone. [MANUAL.md](../../MANUAL.md#history-and-annotations) has the proof
required, the folder lock, the startup refusal and how to clear a stale state file.
