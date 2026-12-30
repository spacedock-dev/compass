"""`--auto-steer`: set one Claude Code session's goal checks, ask for one, or turn them off."""

from __future__ import annotations

import os
import sys
import time
from typing import TYPE_CHECKING, Any

from compass_runtime import auto_steer_rule, auto_steer_store
from compass_runtime import terminal_client as client
from compass_runtime.terminal_sessions import printable

if TYPE_CHECKING:
    from collections.abc import Mapping

FLAG = "--auto-steer"
CLAUDE_ONLY = "Compass can check the goal only in Claude Code sessions. Nothing was changed."
NOW = "now"
CANCEL = "cancel"
CHOICES = (*auto_steer_rule.ORDER, NOW, CANCEL)
REFUSALS = {
    "claude-only": CLAUDE_ONLY,
    "unavailable": "Compass could not find this live Claude Code session. Nothing was changed.",
    "ended": "This session has ended. Nothing was changed.",
    "no-hook": (
        "This session can't receive checks yet. Start a new Claude Code session with an up-to-date "
        "Compass plugin."
    ),
    "no-events": (
        "Compass was started with --no-events, so no check can go in. Start Compass again "
        "without it."
    ),
    "paused": "AI use is paused, so Compass sends nothing. Resume AI use on the board first.",
    "run-disabled": (
        "Compass was started with --no-observer-model, so it sends nothing. Start Compass again "
        "without it."
    ),
    "not-saved": "Compass could not save this. Run it again to check.",
    "words-changed": "The saved goal changed. Turn goal checks on again to see and approve it.",
    "off": "Goal checks are off for this session. Turn them on first with --auto-steer.",
    "press-too-soon": "You asked for a check less than a minute ago. Try again shortly.",
    "headless": (
        "Compass takes this only from a command you type in an open session, not from claude -p. "
        "Nothing was changed. You can also run --auto-steer from your own terminal."
    ),
    "typed-command-required": (
        "Only you can do this. Type the /compass:compass auto-steer command in this session, "
        "or run --auto-steer from your own terminal."
    ),
    "typed-command-unconfirmed": (
        "Compass could not confirm that you typed this command, so nothing was changed. Try again."
    ),
}


def parse(argv: list[str]) -> tuple[bool, bool, str | None, str | None]:
    """`(claimed, off, session, choice)`, taking the options `--monitor` takes."""
    rest, choice = list(argv), None
    for index, arg in enumerate(rest):
        if arg == FLAG and rest[index + 1 : index + 2] and rest[index + 1] in CHOICES:
            choice = rest.pop(index + 1)
            break
        if arg.startswith(FLAG + "=") and arg[len(FLAG) + 1 :] in CHOICES:
            choice, rest[index] = arg[len(FLAG) + 1 :], FLAG
            break
    if "--monitor" in rest or rest.count(FLAG) != 1:
        return False, False, None, None
    found = client.parse_monitor_args(["--monitor" if arg == FLAG else arg for arg in rest])
    if found[1] and choice:
        return False, False, None, None
    return (*found, choice)


def _approves(goal: Mapping[str, Any], name: str) -> bool:
    """Show the exact words before anything is allowed, and take only a typed yes."""
    print("Compass may quote these words, and no others, to the agent in this session:")
    print("\n".join(_goal_lines(goal)))
    print(f'Approve these words and set goal checks to "{name}"? [y/N] ', end="", flush=True)
    return sys.stdin.isatty() and sys.stdin.readline().strip().lower() in ("y", "yes")


def _unknown(home: str, sid: str) -> bool:
    """Say so when the session a person named has no record: a mistyped one must not look done."""
    if any(os.path.lexists(store.path) for store in auto_steer_store.named(home, sid.lower())):
        return False
    print(
        "Compass has no goal checks saved for that session, so nothing was changed. "
        "Check the session ID.",
        file=sys.stderr,
    )
    return True


def _off(home: str, sid: str) -> int:
    for store in auto_steer_store.named(home, sid.lower()):
        if not store.switch(on=False, now=time.time()):
            print("Compass could not save this. Goal checks may still be on.", file=sys.stderr)
            return 1
    print("Goal checks are off for this session. Compass will not write into it.")
    return 0


def _cancel(home: str, sid: str) -> int:
    dropped = [store.cancel() for store in auto_steer_store.named(home, sid.lower())]
    if None in dropped:
        print("Compass could not save this. The check may still be waiting.", file=sys.stderr)
        return 1
    if any(dropped):
        print("Cancelled. Compass will not ask for that check. Your setting has not changed.")
    else:
        print("No check is waiting. If you asked for one, it may already have gone in.")
    return 0


def _clock(at: float) -> str:
    return time.strftime("%H:%M", time.localtime(at))


def _goal_lines(goal: Mapping[str, Any]) -> list[str]:
    lines = [f"Goal: {printable(goal['text'])}"] if goal.get("text") else []
    return lines + [f"{n}. {printable(text)}" for n, text in enumerate(goal["lines"], 1)]


# What each setting does, after its own name.
_WHEN = {
    auto_steer_rule.ASK: "Compass checks only when you press for it.",
    auto_steer_rule.FINISH: (
        "The first time the agent pauses after a stretch of work, Compass asks it to go through "
        "your goal, finish what it can and say what is still open. Once for each goal."
    ),
    auto_steer_rule.KEEP: (
        "Compass asks the agent to go through your goal when it pauses after a stretch of work, "
        "and again after more work. Up to three times for each goal."
    ),
}


def _report(answer: Mapping[str, Any]) -> int:
    state = answer.get("state") or {}
    url = printable(state.get("page_url"))
    if answer.get("ok") is True:
        setting = state["setting"]
        print(f'Goal checks for this session: "{auto_steer_rule.SETTINGS[setting]}".')
        print(_WHEN[setting])
        print("These are the words you approved. If anyone changes them, checks wait for you:")
        print("\n".join(_goal_lines(state["goal"] or {"lines": ["No goal is saved now."]})))
        print("Anything you tell the agent later wins over these words.")
        if state["unreachable"]:
            print(REFUSALS[state["unreachable"]])
        if state["limit"] == "goal-used":
            print("This goal has had its automatic checks. You can still ask for one.")
        if state["machine_full_until"]:
            print(_machine_full(state))
        print(f"See every check, or change the goal: {url}")
        print("Check now: --auto-steer now. Turn it off: --auto-steer --off")
        return 0
    reason = str(answer.get("reason") or "")
    if reason == "goal-needed":
        print("Goal checks need a goal you have saved, so they stay off.", file=sys.stderr)
        if state.get("draft"):
            print(f"Is this your goal? {printable(state['draft'])}", file=sys.stderr)
        print(f"Save it here, then turn goal checks on again: {url}", file=sys.stderr)
        return 1
    if reason == "machine-limit":
        print(_machine_full(state), file=sys.stderr)
        return 1
    print(REFUSALS.get(reason, REFUSALS["not-saved"]), file=sys.stderr)
    return 1


def _machine_full(state: Mapping[str, Any]) -> str:
    until = state.get("machine_full_until")
    when = f" There is room again at {_clock(until)}." if until else ""
    return f"This computer has had its {auto_steer_rule.MACHINE_CHECKS} checks for the hour.{when}"


def _report_press(answer: Mapping[str, Any]) -> int:
    state = answer.get("state") or {}
    if answer.get("ok") is True:
        print(f"Waiting since {_clock(state['press']['at'])}.")
        print("Compass will ask when the agent next pauses, even after a long run.")
        print("Cancel it: --auto-steer cancel")
        return 0
    reason = answer.get("reason")
    if reason in ("stopped", "no-hook", "no-events"):
        if reason == "stopped":
            print("The agent has stopped. Send it this message to check the goal:")
        else:
            print(REFUSALS[reason])
            print("Or send the agent this message yourself:")
        print("\n" + "\n".join(printable(line) for line in state["message"].splitlines()))
        return 0
    return _report(answer)


def _default(state: Mapping[str, Any]) -> str:
    return str(state["setting"]) if state["on"] else auto_steer_rule.FINISH


def _lowers(state: Mapping[str, Any], setting: str) -> bool:
    order = auto_steer_rule.ORDER
    return bool(state["on"]) and order.index(setting) < order.index(state["setting"])


@client.report_blocked_connection
def run(  # noqa: C901, PLR0911 - one exit per refusal
    *,
    off: bool,
    session: str | None,
    choice: str | None = None,
    environ: Mapping[str, str] | None = None,
    no_update_check: bool = False,
    server_options: client.ServerOptions | None = None,
) -> int:
    env = os.environ if environ is None else environ
    named = client.resolve_session(session, env, None, action="auto-steer")
    if isinstance(named, client.Unresolved):
        # Codex and the rest set their own marker, and the answer there is about the harness.
        other = any(env.get(name) for name in client.OTHER_SESSION_ENV)
        print(CLAUDE_ONLY if other else named.message, file=sys.stderr)
        return 1
    if named.harness != "claude":
        print(CLAUDE_ONLY, file=sys.stderr)
        return 1
    home = client.state_home(env)
    if (off or choice == CANCEL) and session is not None and _unknown(home, named.sid):
        return 1
    if off:
        return _off(home, named.sid)
    if choice == CANCEL:
        return _cancel(home, named.sid)
    # Any run from inside Claude Code must follow the person's own typed command, one naming
    # another session included: `--session` would otherwise be the agent's way round the check.
    inside = bool(env.get("CLAUDECODE") or env.get(client.CLAUDE_SESSION_ENV))
    if not inside and not sys.stdout.isatty():
        # As `--goal` does before it saves: a script's or an agent's shell has no terminal.
        print("This needs your own terminal. Nothing was changed.", file=sys.stderr)
        return 1
    found = client.ensure_dashboard(
        home,
        port=None,
        spend=True,
        own_version=client.release_version(),
        in_session=inside,
        no_update_check=no_update_check,
        **client.server_start_kwargs(server_options),
    )
    if isinstance(found, client.Refusal):
        print(found.message, file=sys.stderr)
        return found.code
    sid = named.sid.lower()
    wait, cap = client.DRIFT_REQUEST_TIMEOUT_SEC, client.DATA_CAP_BYTES
    try:
        # The words read here are the only ones this command can approve.
        seen = client.request(
            "GET", found.port, f"/api/auto-steer?harness=claude&sid={sid}", timeout=wait, cap=cap
        )
        state = seen.data.get("state") if isinstance(seen.data, dict) else None
        if not isinstance(state, dict):
            print(REFUSALS["unavailable"], file=sys.stderr)
            return 1
        body: dict[str, Any] = {"harness": "claude", "sid": sid}
        if choice == NOW:
            body["check"] = True
        else:
            goal, name = state.get("goal"), choice or _default(state)
            if (
                goal
                and not inside
                and not _lowers(state, name)
                and not _approves(goal, auto_steer_rule.SETTINGS[name])
            ):
                print("Nothing was changed.")
                return 1
            body |= {"on": True, "words": (goal or {}).get("words", "")}
            body |= {"setting": choice} if choice else {}
        body |= {"typed_action": f"auto-steer {choice or 'on'}"} if inside else {"from": "terminal"}
        reply = client.post(
            found.port, "/api/auto-steer", body, wait_when_busy=True, timeout=wait, cap=cap
        )
    except client.DashboardUnreachable:
        print("Compass did not confirm this. Run it again to check.", file=sys.stderr)
        return 1
    show = _report_press if choice == NOW else _report
    return show(reply.data if isinstance(reply.data, dict) else {})
