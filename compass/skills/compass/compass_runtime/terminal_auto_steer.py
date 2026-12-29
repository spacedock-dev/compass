"""`--auto-steer`: allow Compass's notes in one Claude Code session, or stop them."""

from __future__ import annotations

import os
import sys
import time
from typing import TYPE_CHECKING, Any

from compass_runtime import auto_steer_store
from compass_runtime import terminal_client as client
from compass_runtime.terminal_sessions import printable

if TYPE_CHECKING:
    from collections.abc import Mapping

FLAG = "--auto-steer"
CLAUDE_ONLY = "Compass can send notes only into Claude Code sessions. Nothing was changed."
REFUSALS = {
    "claude-only": CLAUDE_ONLY,
    "unavailable": "Compass could not find this live Claude Code session. Nothing was changed.",
    "ended": "This session has ended, so notes stay off.",
    "paused": "AI use is paused, so notes stay off. Resume AI use on the board first.",
    "not-saved": "Compass could not save this. Notes are not on.",
    "words-changed": "The saved goal changed just now. Run this again to see and approve it.",
    "session-limit": "Compass has sent this session all the notes it may, so notes stay off.",
    "headless": (
        "Compass takes this only from a command you type in an open session, not from claude -p. "
        "Notes stay off. You can also run --auto-steer from your own terminal."
    ),
    "typed-command-required": (
        "Only you can turn notes on. Type /compass:compass auto-steer on in this session, "
        "or run --auto-steer from your own terminal."
    ),
    "typed-command-unconfirmed": (
        "Compass could not confirm that you typed this command, so notes stay off. Try again."
    ),
}


def parse(argv: list[str]) -> tuple[bool, bool, str | None]:
    """`(claimed, off, session)`, taking the options `--monitor` takes."""
    if "--monitor" in argv or argv.count(FLAG) != 1:
        return False, False, None
    return client.parse_monitor_args(["--monitor" if arg == FLAG else arg for arg in argv])


def _approves(goal: Mapping[str, Any]) -> bool:
    """Show the exact words before anything is allowed, and take only a typed yes."""
    print("Compass may quote these words, and no others, to the agent in this session:")
    print("\n".join(_goal_lines(goal)))
    print("Turn notes on for these words? [y/N] ", end="", flush=True)
    return sys.stdin.isatty() and sys.stdin.readline().strip().lower() in ("y", "yes")


def _off(home: str, sid: str) -> int:
    for store in auto_steer_store.named(home, sid.lower()):
        if not store.switch(on=False, now=time.time()):
            print("Compass could not save this. Notes may still be on.", file=sys.stderr)
            return 1
    print("Notes are off for this session. Compass will not write into it.")
    return 0


def _goal_lines(goal: Mapping[str, Any]) -> list[str]:
    lines = [f"Goal: {printable(goal['text'])}"] if goal.get("text") else []
    return lines + [f"{n}. {printable(text)}" for n, text in enumerate(goal["lines"], 1)]


def _report(answer: Mapping[str, Any]) -> int:
    state = answer.get("state") or {}
    url = printable(state.get("page_url"))
    if answer.get("ok") is True:
        used, limit = len(state["notes"]), state["limit"]
        print("Notes are on for this session, and only this one. You approved these exact words:")
        print("\n".join(_goal_lines(state["goal"])))
        print("When Compass sees a need as the agent finishes, it sends the agent back once, to")
        print("finish what it can and say what is still open. Then it lets the agent stop.")
        print(
            "If these words change, by anyone's edit, notes pause until you approve the new ones."
        )
        print("If you tell the agent something later that changes the plan, your later words win.")
        if state["goal_used"]:
            print("Compass has already asked about this goal, so it stays quiet until you approve")
            print("a new one.")
        if not state["need_check_built"]:
            print("This version cannot tell yet when a note is needed, so it sends none.")
        print(
            f"Once for each goal, 10 minutes apart, {limit} for this session. Sent so far: {used}."
        )
        print(f"See every note, or change the goal: {url}")
        print("Turn it off: /compass:compass auto-steer off")
        return 0
    reason = str(answer.get("reason") or "")
    if reason == "goal-needed":
        print("Notes need a goal you have saved, so they stay off.", file=sys.stderr)
        if state.get("draft"):
            print(f"Is this your goal? {printable(state['draft'])}", file=sys.stderr)
        print(f"Save it here, then turn notes on again: {url}", file=sys.stderr)
        return 1
    print(REFUSALS.get(reason, REFUSALS["not-saved"]), file=sys.stderr)
    return 1


@client.report_blocked_connection
def run(  # noqa: PLR0911 - one exit per refusal
    *,
    off: bool,
    session: str | None,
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
    if off:
        return _off(home, named.sid)
    # Any run from inside Claude Code must follow the person's own typed command, one naming
    # another session included: `--session` would otherwise be the agent's way round the check.
    inside = bool(env.get("CLAUDECODE") or env.get(client.CLAUDE_SESSION_ENV))
    if not inside and not sys.stdout.isatty():
        # As `--goal` does before it saves: a script's or an agent's shell has no terminal.
        print("Turning notes on needs your own terminal. Notes stay off.", file=sys.stderr)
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
        goal = state.get("goal")
        if goal and not inside and not _approves(goal):
            print("Notes stay off.")
            return 1
        words = (goal or {}).get("words", "")
        body: dict[str, Any] = {"harness": "claude", "sid": sid, "on": True, "words": words}
        body |= {"typed_action": "auto-steer on"} if inside else {"from": "terminal"}
        reply = client.post(
            found.port, "/api/auto-steer", body, wait_when_busy=True, timeout=wait, cap=cap
        )
    except client.DashboardUnreachable:
        print("Compass did not confirm this. Run it again to check.", file=sys.stderr)
        return 1
    return _report(reply.data if isinstance(reply.data, dict) else {})
