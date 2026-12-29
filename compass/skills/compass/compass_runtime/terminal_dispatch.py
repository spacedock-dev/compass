"""Which argument lists the terminal client owns, and the operation each one runs.

`entry.main` asks `handles` before `cli` is imported, and `cli.build_parser` registers each option
from the tables here.
"""

from __future__ import annotations

import os
import sys
from typing import NamedTuple

from compass_runtime import terminal_auto_steer, terminal_client, terminal_footer


class Operation(NamedTuple):
    """An option the terminal client owns. `cli.build_parser` registers each one from this table."""

    flag: str
    help: str
    # Values the flag may take after it. Empty means a switch; otherwise the value is optional.
    choices: tuple[str, ...] = ()


class Option(NamedTuple):
    """A client operation's option that takes a value, registered beside the flags."""

    flag: str
    metavar: str
    help: str


OPERATIONS = (
    Operation("--set-group", "set a local display group; an empty label clears it"),
    Operation("--summary", "read stored cited phases; start only when none exist"),
    Operation("--summaries", "turn summaries off machine-wide", ("off",)),
    Operation(
        "--goal",
        "read the goal a reading would use; text saves it, --clear empties it, "
        "--adopt saves its source",
    ),
    Operation("--pause-model-calls", "Pause all AI use in Compass. Use Resume AI use on the board"),
    Operation(
        "--monitor",
        "hold the Live monitor for this Claude Code session; --off stops this terminal holder",
    ),
    Operation(
        "--auto-steer",
        "let Compass ask this Claude Code session to go through its saved goal: "
        "ask (only when you ask), finish (at the finish, the default) or keep (keep checking); "
        "now asks for one check, and cancel drops it while it waits; "
        "--off stops them",
        terminal_auto_steer.CHOICES,
    ),
    Operation(
        "--project",
        "read a Claude Code or explicitly named Codex session's project brief "
        "without starting Compass",
    ),
    Operation("--version", "print the Compass version and exit"),
    Operation(
        "--footer",
        "print one status line segment (other sessions waiting, the tightest quota window) "
        "from the JSON on stdin and the dashboard's line file, and exit 0; "
        "it reaches no dashboard, so it stands alone or with --session",
    ),
    Operation(
        "--forward-usage",
        "send Claude's five-hour and seven-day quota from the status line JSON on stdin to a "
        "running dashboard, and nothing else from it; prints nothing, starts nothing, exits 0",
    ),
    Operation(
        "--sessions",
        "list the sessions running now and those that ended lately; with `waiting`, only "
        "the ones waiting on you",
        ("waiting",),
    ),
    Operation(
        "--drift",
        "print a session's progress check against your goal, with --session or "
        "CLAUDE_CODE_SESSION_ID; a stored reading costs nothing, and with none, or with "
        "`again`, it asks the model for one and waits",
        ("again",),
    ),
)
OPTIONS = (
    Option(
        "--session",
        "HARNESS:SESSION_ID",
        "the session --footer, --goal, --project, --summary or --drift reports for, "
        "--monitor holds or --auto-steer checks; "
        "such as claude:SESSION_ID; "
        "default: the status line's session_id (--footer only), then CLAUDE_CODE_SESSION_ID",
    ),
)


SWITCHES = (
    Operation("--update", "update an appendable summary, only with --summary"),
    Operation("--again", "summarize from the start, only with --summary"),
    Operation(
        "--off",
        "stop this terminal holder or this session's goal checks, "
        "only with --monitor or --auto-steer",
    ),
    Operation("--clear", "save an empty goal, only with --goal"),
    Operation("--adopt", "adopt the harness goal or drafted prompt, only with --goal"),
)


def claim(argv: list[str]) -> tuple[Operation, str | None] | None:
    """The operation `argv` is, and the value it carries, when `argv` is exactly one operation.

    A lone flag, or a flag with one of its own choices in either spelling. `--footer` is claimed
    here only when alone; `parse_footer_args` owns it with its `--session`. Anything else,
    `--version` beside another option included, is not claimed and goes to the CLI so argparse
    keeps judging combinations and usage errors exactly as it did.
    """
    for operation in OPERATIONS:
        if argv == [operation.flag] and operation.flag != "--summaries":
            return operation, None
        for choice in operation.choices:
            if argv in ([operation.flag, choice], [f"{operation.flag}={choice}"]):
                return operation, choice
    return None


def handles(argv: list[str]) -> bool:
    startup = [arg for arg in argv if arg != "--no-update-check"]
    return (
        terminal_client.parse_group_args(startup) is not None
        or terminal_client.parse_summary_args(startup) is not None
        or terminal_client.parse_goal_args(startup) is not None
        or terminal_client.parse_monitor_args(startup)[0]
        or terminal_auto_steer.parse(startup)[0]
        or terminal_footer.parse_footer_args(argv)[0]
        or terminal_client.parse_drift_args(startup)[0]
        or terminal_client.parse_project_args(argv)[0]
        or claim(argv) is not None
    )


def run(argv: list[str]) -> int:  # noqa: C901, PLR0911 - one dispatch per short operation
    no_update_check = "--no-update-check" in argv
    argv = [arg for arg in argv if arg != "--no-update-check"]
    group = terminal_client.parse_group_args(argv)
    if group is not None:
        return terminal_client.run_group(*group, no_update_check=no_update_check)
    summary = terminal_client.parse_summary_args(argv)
    if summary is not None:
        return terminal_client.run_summary(summary, no_update_check=no_update_check)
    if argv in (["--summaries", "off"], ["--summaries=off"]):
        return terminal_client.run_summaries_off()
    goal = terminal_client.parse_goal_args(argv)
    if goal is not None:
        return terminal_client.run_goal(goal, no_update_check=no_update_check)
    monitor, off, named = terminal_client.parse_monitor_args(argv)
    if monitor:
        return terminal_client.run_monitor(off=off, session=named, no_update_check=no_update_check)
    steer, off, named, choice = terminal_auto_steer.parse(argv)
    if steer:
        return terminal_auto_steer.run(
            off=off, session=named, choice=choice, no_update_check=no_update_check
        )
    if terminal_footer.parse_footer_args(argv)[0]:
        return terminal_footer.run_footer(argv, os.environ, sys.stdin, sys.stdout)
    if argv == ["--forward-usage"]:
        return terminal_footer.run_forward_usage(sys.stdin)
    drift, again, session = terminal_client.parse_drift_args(argv)
    if drift:
        return terminal_client.run_drift(
            again=again, session=session, no_update_check=no_update_check
        )
    project, session = terminal_client.parse_project_args(argv)
    if project:
        return terminal_client.run_project(session=session)
    claimed = claim(argv)
    if claimed is not None and claimed[0].flag == "--sessions":
        return terminal_client.run_sessions(claimed[1] or True)
    operation = (
        terminal_client.run_pause_model_calls
        if claimed is not None and claimed[0].flag == "--pause-model-calls"
        else terminal_client.print_version
    )
    return operation()
