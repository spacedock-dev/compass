# ruff: noqa: INP001 - launched as a script from the plugin root
"""At a Claude Code Stop, hand the agent a goal check when this session's setting allows one.

At SessionEnd it only drops a check the person asked for that never went in.

Every session with the plugin runs this at the end of every turn, so the checks go from cheapest
to dearest: is there a permission file for this session, is this a pause that could take one, and
only then the board. Any failure prints nothing, and the agent stops as it would have. A session
with a permission file also gets one small file saying when it paused and why no check went in.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import sys
import time

TYPE_CHECKING = False  # `typing` costs an import at every stop
if TYPE_CHECKING:
    from typing import Any

MAX_PAYLOAD_BYTES = 1 << 20
FOLDER = "auto-steer"  # `auto_steer_store.FOLDER`, before any runtime module is imported
SESSION = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
# Deciding reads the session's history: about a second on a warm board. Claiming is one small file
# under a lock, so a slow answer means something is wrong, and no quick answer means no note.
OFFER_SEC = 2.5
CLAIM_SEC = 1.0
CONFIRM_SEC = 0.5


def _record_path(session_id: str) -> str:
    home = os.environ.get("COMPASS_HOME")
    if not home or not home.strip():
        home = os.path.join(os.path.expanduser("~"), ".compass")
    return os.path.join(home, FOLDER, session_id + ".json")


def _check(event: dict[str, Any], record: dict[str, Any], session_id: str) -> str:
    """Hand the agent a check when one may go in now. Returns why none did, or ""."""
    import event_hook  # noqa: PLC0415 - after the cheap check
    from compass_runtime import auto_steer_rule  # noqa: PLC0415
    from compass_runtime import terminal_client as client  # noqa: PLC0415

    if not auto_steer_rule.pausing(event):
        return "continued"
    busy = auto_steer_rule.unrest(event)
    # The person's own press goes in at any pause; the board decides whether it still stands.
    if not record.get("press"):
        if busy:
            return busy
        if record.get("setting") == auto_steer_rule.ASK:
            return "ask-only"
    port: Any = record.get("port")
    token = event_hook.capability(port, "claude") if type(port) is int else None
    if token is None:
        return "no-board"

    def ask(step: str, timeout: float, **ids: str) -> dict[str, Any]:
        body = {"session_id": session_id, **ids}
        sent = {"X-Compass-Capability": token}
        path = "/api/auto-steer/" + step
        reply = client.post(port, path, body, timeout=timeout, headers=sent)
        return reply.data if reply.status == 200 and isinstance(reply.data, dict) else {}

    answer = ask("offer", OFFER_SEC, agent="busy" if busy else "resting")
    note_id = answer.get("id")
    if isinstance(note_id, str) and note_id:
        answer = ask("claim", CLAIM_SEC, id=note_id)
        note = answer.get("note")
        if isinstance(note, str) and note:
            context = {"hookEventName": "Stop", "additionalContext": note}
            print(json.dumps({"hookSpecificOutput": context}), flush=True)
            with contextlib.suppress(client.DashboardUnreachable):
                ask("confirm", CONFIRM_SEC, id=note_id)
            return ""
    reason = answer.get("reason")
    # The board knows only that the agent was busy, and this hook knows with what.
    return busy if reason == "busy" else str(reason or "no-answer")


def main() -> int:  # noqa: PLR0911 - one exit per check, cheapest first
    try:
        at = time.time()
        raw = sys.stdin.buffer.read(MAX_PAYLOAD_BYTES + 1)
        event = json.loads(raw) if len(raw) <= MAX_PAYLOAD_BYTES else None
        if not isinstance(event, dict):
            return 0
        session_id = event.get("session_id")
        if not isinstance(session_id, str) or not SESSION.fullmatch(session_id):
            return 0
        if not os.path.lexists(_record_path(session_id)):
            return 0
        from compass_runtime import auto_steer_store  # noqa: PLC0415 - after the cheap check
        from compass_runtime import terminal_client as client  # noqa: PLC0415

        store = auto_steer_store.Store(client.state_home(os.environ), session_id)
        if event.get("hook_event_name") == "SessionEnd":
            # Here and not on the board, which may be down: a resumed session starts with no press.
            store.cancel()
            return 0
        record = store.read()
        main_agent = event.get("hook_event_name") == "Stop" and not event.get("agent_id")
        if record.get("on") is not True or not main_agent:
            return 0
        why = "no-answer"
        # Before the board is asked: a hook that is killed or cut short still leaves its mark.
        store.mark_pause(at, auto_steer_store.ASKING)
        try:
            why = _check(event, record, session_id)
        finally:
            # The board says from this why nothing went in, and that this session has the hook.
            store.mark_pause(at, why)
    except Exception:  # noqa: BLE001 - a note is never worth disturbing the session for
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
