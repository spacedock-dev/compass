"""Closed next steps shared by the Paseo panel and the standard-library terminal client."""

from __future__ import annotations

from typing import Final, TypedDict


class Step(TypedDict):
    sentence: str
    control: str | None


# Keep the board's controls even where a client can only point to them on the board.
# `PANEL_CONTROLS` names the two the panel does in its own goal editor instead.
STEPS: Final[dict[str, Step]] = {
    "settleDirection": Step(
        sentence="Settle the direction on the Compass board, then check progress again.",
        control="direction",
    ),
    "directionUnavailable": Step(
        sentence="Check progress again to see whether the later direction still matters.",
        control="check-progress",
    ),
    "checkFirst": Step(
        sentence="Check progress to read the record against your goal.", control="check-progress"
    ),
    "checkAgain": Step(sentence="Check progress again.", control="check-progress"),
    "checkAgainNow": Step(
        sentence="Check progress again for a reading of the work and goal as they are now.",
        control="check-progress",
    ),
    "tryAgain": Step(sentence="Check progress again to try once more.", control="check-progress"),
    "checkSmaller": Step(
        sentence=(
            "Check progress again. Until you change the Prompt size limit, it reads less of "
            "the session."
        ),
        control="check-progress",
    ),
    "waitThenCheck": Step(
        sentence="Wait a few seconds, then check progress again.", control="check-progress"
    ),
    "retryRestart": Step(
        sentence="Check progress again in a moment. If it keeps happening, restart Compass.",
        control="check-progress",
    ),
    "moreWork": Step(
        sentence="Let the session do some more work, then check progress again.",
        control="check-progress",
    ),
    "finishTurn": Step(
        sentence="Check progress again once the session finishes a turn.", control="check-progress"
    ),
    "checkWhileWorking": Step(
        sentence="Check progress while the session is working, or after it ends.",
        control="check-progress",
    ),
    "resumeSession": Step(
        sentence=(
            "Nothing on this page changes it: these words were saved after the session "
            "ended. Resume the session and let it do some work, then check progress again."
        ),
        control=None,
    ),
    "checkAiOn": Step(
        sentence="Make sure AI use is on, then check progress again.", control="check-progress"
    ),
    "noWorkOnRecord": Step(
        sentence="Check progress again once Compass has recorded some work from this session.",
        control="check-progress",
    ),
    "readInFull": Step(
        sentence="Check progress again once Compass has read the record in full.",
        control="check-progress",
    ),
    "installCli": Step(
        sentence=(
            "Make sure the command that reads this session is installed on this machine, "
            "then check progress again."
        ),
        control="check-progress",
    ),
    "signIn": Step(
        sentence="Sign in to Claude Code on this machine, then check progress again.",
        control="check-progress",
    ),
    "waitLimit": Step(
        sentence="Wait until the Claude Code usage limit lifts, then check progress again.",
        control="check-progress",
    ),
    "updateClaude": Step(
        sentence="Update Claude Code, then check progress again.", control="check-progress"
    ),
    "modelUnavailable": Step(
        sentence=(
            "Make sure your Claude Code account can use the model Compass asked for, then "
            "check progress again."
        ),
        control="check-progress",
    ),
    "reconnect": Step(
        sentence="Reconnect to the network, then check progress again.", control="check-progress"
    ),
    "nameResult": Step(
        sentence=(
            "Check progress again, or edit your goal to name a recorded result, such as a "
            "created issue, a merged pull request or a file."
        ),
        control="goal-editor",
    ),
    "continueSession": Step(
        sentence="Ask the agent to continue in its session, then check progress again.",
        control="check-progress",
    ),
    "runCheck": Step(
        sentence=(
            "Run a check that shows your goal is done (a test, lint or build), then check "
            "progress again."
        ),
        control="check-progress",
    ),
    "runCheckLine": Step(
        sentence=(
            "Run a check that shows this line is done (a test, lint or build), then check "
            "progress again."
        ),
        control="check-progress",
    ),
    "recordCheck": Step(
        sentence=(
            "Run the check again where Compass can record its result, then check progress again."
        ),
        control="check-progress",
    ),
    "foregroundCheck": Step(
        sentence=(
            "Run the check in the foreground so its result is known, then check progress again."
        ),
        control="check-progress",
    ),
    "rerunCheck": Step(
        sentence="Run the check again so it covers the latest work, then check progress again.",
        control="check-progress",
    ),
    "fixCheck": Step(
        sentence="Fix the failing check and run it again, then check progress again.",
        control="check-progress",
    ),
    "askToShow": Step(
        sentence="Ask the agent to back up what it said with a check, then check progress again.",
        control="check-progress",
    ),
    "raisePrompt": Step(
        sentence=(
            "Raise the Prompt size limit in Settings so the check reads more of the record, "
            "then check progress again. A larger check uses more of your AI allowance."
        ),
        control="prompt-size",
    ),
    "lowerPrompt": Step(
        sentence=(
            "Lower the Prompt size limit in Settings so the session fits in one check, then "
            "check progress again."
        ),
        control="prompt-size",
    ),
    "addGoal": Step(
        sentence=(
            "Edit the goal to say what should be true when the work is done, then check "
            "progress again."
        ),
        control="goal-editor",
    ),
    "rewriteGoal": Step(
        sentence=(
            "Edit the goal to say what should be true when the work is done, then check "
            "progress again."
        ),
        control="goal-editor",
    ),
    "excerptGoal": Step(
        sentence=(
            "Edit the goal to say what done looks like, then check progress again. The saved "
            "goal is only an excerpt of the first prompt."
        ),
        control="goal-editor",
    ),
    "rewriteLine": Step(
        sentence=(
            "Reword the line to say what the work should show, not what the agent should "
            "tell you, then check progress again."
        ),
        control="goal-editor",
    ),
    "nameFolder": Step(
        sentence=(
            "Name a folder in your goal or lines if you want Compass to weigh where files went."
        ),
        control="goal-editor",
    ),
    "checkFolders": Step(
        sentence=(
            "Look at where the files went. If that is right, name those folders in your "
            "goal, then check progress again."
        ),
        control="goal-editor",
    ),
    "addLine": Step(
        sentence=(
            "On the Compass board, add a line that says what done looks like, then check progress "
            "again."
        ),
        control="add-line",
    ),
    "resumeAi": Step(sentence="Resume AI use on the Compass board.", control="resume-ai"),
    "steerBack": Step(
        sentence="Use Steer back, below, to send the agent a correction.", control=None
    ),
    "loadEntry": Step(
        sentence=(
            "Use Show more under the list of work to load the entry this finding cites, then "
            "look again."
        ),
        control=None,
    ),
    "adminSettings": Step(
        sentence=(
            "Nothing on this page changes it. Ask your administrator to change the Claude "
            "Code managed settings, then check progress again."
        ),
        control=None,
    ),
    "biggerWindow": Step(
        sentence=(
            "Nothing on this page changes it. Choose a Claude Code route with a larger "
            "context window, then check progress again."
        ),
        control=None,
    ),
    "noAction": Step(
        sentence=(
            "Nothing on this page changes it: this only limits how exactly written files are "
            "placed."
        ),
        control=None,
    ),
    "noEvents": Step(
        sentence=(
            "Nothing on this page changes it: this harness sends Compass no events, so no "
            "check can rest on one."
        ),
        control=None,
    ),
    "titlesOnly": Step(
        sentence=(
            "Nothing on this page changes it: Compass reads only the prompts and titles from "
            "this harness, not its work."
        ),
        control=None,
    ),
    "noChecks": Step(
        sentence="Nothing on this page changes it: this harness gives Compass no checks to read.",
        control=None,
    ),
    "noReader": Step(
        sentence=(
            "Nothing on this page changes it: a progress check needs the Claude Code or "
            "Codex CLI working on this machine."
        ),
        control=None,
    ),
    "reloadUpdate": Step(
        sentence="Reload the page. If it still shows this, update Compass.", control=None
    ),
    "noSavedGoalState": Step(
        sentence="Reload the page. If Compass still cannot tell, restart it.", control=None
    ),
}


# The panel has its own goal editor and composer. Other actions live on the board.
PANEL_WORDS: Final[dict[str, str]] = {
    # Typed goal words move the floor a later direction is measured from, so editing the goal
    # settles it, as the board's Keep does. Whether the message changed the goal is the
    # reader's call. Older panels need the board fallback even with a newer server.
    "settleDirection": (
        "You sent a later message. If it changes your goal, edit the goal to include it. If it "
        "doesn't, keep the goal on the Compass board. Then check progress again."
    ),
    # The panel saves no outcome lines, so done goes in the goal.
    "addLine": "Edit the goal to say what done looks like, then check progress again.",
    "raisePrompt": (
        "Raise the Prompt size limit in Settings on the board so the check reads more of the "
        "record, then check progress again. A larger check uses more of your AI allowance."
    ),
    "lowerPrompt": (
        "Lower the Prompt size limit in Settings on the board so the session fits in one check, "
        "then check progress again."
    ),
    "rewriteLine": (
        "On the Compass board, reword the line to say what the work should show, then check "
        "progress again."
    ),
    "nameFolder": "Name a folder in your goal if you want Compass to weigh where files went.",
    "loadEntry": (
        "Open the session on the Compass board and use Show more to load the entry this finding "
        "cites."
    ),
    "steerBack": "Use Put in composer to prepare a correction. Review it before you send it.",
    "reloadUpdate": "Reload the panel. If it still shows this, update Compass.",
    "noSavedGoalState": "Reload the panel. If Compass still cannot tell, restart it.",
}


PANEL_KEEP: Final = (
    "You sent a later message. If it changes your goal, edit the goal to include it. If it "
    "doesn't, keep the goal. Then check progress again."
)
PANEL_CONTROLS: Final[dict[str, str]] = {"settleDirection": "goal-editor", "addLine": "goal-editor"}

GOAL_MESSAGES_ONLY: Final = (
    "Compass\u2019s reader thought your goal looked done. It cited only the agent\u2019s messages, "
    "so Compass couldn\u2019t verify the result."
)

# Said once, after the card's step, where no check shows the work done and the harness gets a
# level, so a reader learns why the answer stays Can't tell. A level can also rest on a
# departure or a failed check (`levels.analysis_level`), so the note names evidence of the
# outcome, a passing test being one kind, never a test as the only way. Codex gets no level.
LEVEL_NOTE: Final = (
    "Compass needs recorded evidence of the outcome, such as a passing test, before it gives a "
    "level."
)
LEVEL_NOTE_STEPS: Final = ("runCheck", "runCheckLine", "addLine")


def panel_step(name: str, *, press: bool, paused: bool, levels: bool = False) -> Step:
    """NextStepLine omits the card's own press and never repeats it on a row."""
    if name == "askContinue":
        return Step(sentence="Ask the agent to continue in the Paseo composer.", control=None)
    step = STEPS[name]
    control = PANEL_CONTROLS.get(name, step["control"])
    if (
        (control == "check-progress" and (not press or name == "checkFirst"))
        or (control == "resume-ai" and not paused)
        or name == "rewriteLine"
    ):
        control = None
    sentence = PANEL_WORDS.get(name, step["sentence"]).replace("on this page", "in this panel")
    if levels and name in LEVEL_NOTE_STEPS:
        sentence = f"{sentence} {LEVEL_NOTE}"
    return Step(sentence=sentence, control=control)


ABSENCE: Final[dict[str, str]] = {
    "out-of-date": "checkAgainNow",
    "unreadable-reading": "reloadUpdate",
    "goal-unclear": "rewriteGoal",
    "too-early": "moreWork",
    "excerpt-goal": "excerptGoal",
    "no-lines": "addLine",
    "cut-short": "raisePrompt",
    "no-check-shown": "runCheck",
    "goal-state-unknown": "noSavedGoalState",
    "check-unreadable": "checkAgainNow",
    "no-goal": "addGoal",
    "not-checked": "checkFirst",
    "harness-limit": "noChecks",
    "no-reader": "noReader",
}
LEVEL: Final[dict[str, str]] = {
    "no-passing-check": "runCheck",
    "check-not-recorded": "recordCheck",
    "background-run": "foregroundCheck",
    "command-after-pass": "rerunCheck",
    "pass-older-than-read": "rerunCheck",
    "later-direction": "settleDirection",
    "entries-not-listed": "noAction",
    "intent-names-no-folder": "nameFolder",
    "scan-incomplete": "readInFull",
    "line-not-shown-by-a-check": "runCheckLine",
    "outcome-not-reached": "moreWork",
    "no-outcome-line": "addLine",
    "goal-unclear": "rewriteGoal",
    "reading-malformed": "checkAgain",
    "record-changed": "checkAgainNow",
    "failed-check": "fixCheck",
    "departure": "steerBack",
    "pass-then-write": "rerunCheck",
    "pass-then-command": "rerunCheck",
    "claim-contradicted": "askToShow",
    "claim-not-shown": "askToShow",
    "writes-outside-folders": "checkFolders",
    "most-writes-outside-folders": "checkFolders",
}
LINE: Final[dict[str, str]] = {
    "baseline-open": "settleDirection",
    "not-asked": "checkAgain",
    "lines-no-room": "raisePrompt",
    "malformed": "checkAgain",
    "uncited": "checkAgain",
    "no-work-shown": "runCheckLine",
    "board-quoting-itself": "checkAgain",
    "uncorroborated": "runCheckLine",
    "verdict-stated": "checkAgain",
    "check-does-not-show-it": "runCheckLine",
    "failed-check-unread": "raisePrompt",
    "changed-after-check": "rerunCheck",
    "check-read-incomplete": "raisePrompt",
    "checks-not-read": "raisePrompt",
    "tells-the-person": "rewriteLine",
    "failed-check-on-record": "fixCheck",
    "claim-uncited": "checkAgain",
    "claim-record-unread": "raisePrompt",
    "recorded-write": "loadEntry",
    "recorded-command": "loadEntry",
    "long-reconciliation-coverage": "raisePrompt",
    "route": "noChecks",
    "": "runCheckLine",
}
WITHHELD: Final[dict[str, str]] = {
    "context-limit": "lowerPrompt",
    "context-limit-sized": "checkSmaller",
    "context-admission": "lowerPrompt",
    "context-small-window": "biggerWindow",
    "context-config": "adminSettings",
    "context-no-room": "adminSettings",
    "context-dynamic": "adminSettings",
    "context-compaction": "adminSettings",
    "context-fallback": "adminSettings",
    "settings-refused": "adminSettings",
    "context-config-after-reserve": "adminSettings",
    "long-settings-refused": "adminSettings",
    "turn-stop": "checkWhileWorking",
    "idle-unknown": "checkWhileWorking",
    "after-stop": "finishTurn",
    "unobservable": "noEvents",
    "settling": "waitThenCheck",
    "stop-settling": "waitThenCheck",
    "revision-after-end": "resumeSession",
    "window-empty": "moreWork",
    "ledger-empty": "noWorkOnRecord",
    "record-unread": "retryRestart",
    "record-error": "retryRestart",
    "no-record-reader": "titlesOnly",
    "model-unavailable": "installCli",
    "claude-unavailable": "installCli",
    "model-failed": "tryAgain",
    "claude-failed": "tryAgain",
    "codex-failed": "tryAgain",
    "claude-timed-out": "tryAgain",
    "interrupted": "tryAgain",
    "job-unrecorded": "tryAgain",
    "unstopped": "tryAgain",
    "stopping": "tryAgain",
    "oversized": "tryAgain",
    "unstored": "tryAgain",
    "cancelled": "tryAgain",
    "cancelled-unsent": "tryAgain",
    "long-interrupted": "tryAgain",
    "long-incomplete": "tryAgain",
    "long-context-changed": "tryAgain",
    "long-intent-changed": "tryAgain",
    "long-fault": "tryAgain",
    "long-permission-changed": "checkAiOn",
    "claude-not-logged-in": "signIn",
    "claude-auth-rejected": "signIn",
    "claude-rate-limited": "waitLimit",
    "claude-model-unavailable": "modelUnavailable",
    "claude-network-error": "reconnect",
    "claude-option-refused": "updateClaude",
    "nothing-typed": "addGoal",
    "discarded": "addGoal",
}
WITHHELD_PAUSED: Final[dict[str, str]] = {
    "context-limit-sized": "resumeAi",
    "turn-stop": "resumeAi",
    "idle-unknown": "resumeAi",
    "after-stop": "resumeAi",
    "settling": "resumeAi",
    "stop-settling": "resumeAi",
    "window-empty": "resumeAi",
    "ledger-empty": "resumeAi",
    "record-unread": "resumeAi",
    "record-error": "resumeAi",
    "model-failed": "resumeAi",
    "claude-failed": "resumeAi",
    "codex-failed": "resumeAi",
    "claude-timed-out": "resumeAi",
    "interrupted": "resumeAi",
    "job-unrecorded": "resumeAi",
    "unstopped": "resumeAi",
    "stopping": "resumeAi",
    "oversized": "resumeAi",
    "unstored": "resumeAi",
    "cancelled": "resumeAi",
    "cancelled-unsent": "resumeAi",
    "long-interrupted": "resumeAi",
    "long-incomplete": "resumeAi",
    "long-context-changed": "resumeAi",
    "long-intent-changed": "resumeAi",
    "long-fault": "resumeAi",
    "long-permission-changed": "resumeAi",
    "": "resumeAi",
}


def withheld(token: str, *, paused: bool) -> str:
    if paused:
        return WITHHELD_PAUSED.get(token, WITHHELD.get(token, WITHHELD_PAUSED[""]))
    return WITHHELD.get(token, "tryAgain")


def failed(name: str, *, failed_check: bool) -> str:
    """`failedStep`: where the reading's answer is a failed check, fixing it comes before running
    one, so the generic run-a-check step names the failure instead."""
    return "fixCheck" if failed_check and name in ("runCheck", "runCheckLine") else name


def line(why: str, limit: str, *, failed_check: bool = False) -> str:
    return failed(LINE.get(why or limit, LINE[""]), failed_check=failed_check)


def reason(reasons: list[str], *, failed_check: bool = False) -> str:
    # A fix takes precedence over a description of what the record lacks.
    names = [LEVEL[token] for token in reasons if token in LEVEL]
    return failed(
        next(
            (name for name in names if name not in ("noAction", "nameFolder")),
            names[0] if names else ABSENCE["no-check-shown"],
        ),
        failed_check=failed_check,
    )
