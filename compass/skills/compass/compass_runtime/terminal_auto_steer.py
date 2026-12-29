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
        print("Notes are on for this session, and only this one.")
        print("When the agent looks about to finish, Compass asks it to say, for each line below,")
        print("whether it is done and what shows it.")
        print("\n".join(_goal_lines(state["goal"])))
        print(f"At most once for each saved goal and {limit} times in all. Sent so far: {used}.")
        print("If you write to the agent after saving the goal, notes wait until you settle it.")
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
def run(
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
    body: dict[str, Any] = {"harness": "claude", "sid": named.sid.lower(), "on": True}
    if inside:
        body["typed_action"] = "auto-steer on"
    try:
        reply = client.post(
            found.port,
            "/api/auto-steer",
            body,
            timeout=client.DRIFT_REQUEST_TIMEOUT_SEC,
            cap=client.DATA_CAP_BYTES,
            wait_when_busy=True,
        )
    except client.DashboardUnreachable:
        print("Compass did not confirm this. Run it again to check.", file=sys.stderr)
        return 1
    answer = reply.data if isinstance(reply.data, dict) else {}
    return _report(answer)
