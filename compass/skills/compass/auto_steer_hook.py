# ruff: noqa: INP001 - launched as a script from the plugin root
"""At a Claude Code Stop, hand the agent a goal check when this session's setting allows one.

At SessionEnd it only drops a check the person asked for that never went in.

Every session with the plugin runs this at the end of every turn, so the checks go from cheapest
to dearest: is there a permission file for this session, is this a pause that could take one, and
only then the board. Any failure prints nothing, and the agent stops as it would have.
"""

from __future__ import annotations

import json
import os
import re
import sys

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


def main() -> int:  # noqa: C901, PLR0911 - one exit per check, cheapest first
    try:
        raw = sys.stdin.buffer.read(MAX_PAYLOAD_BYTES + 1)
        event = json.loads(raw) if len(raw) <= MAX_PAYLOAD_BYTES else None
        if not isinstance(event, dict):
            return 0
        session_id = event.get("session_id")
        if not isinstance(session_id, str) or not SESSION.fullmatch(session_id):
            return 0
        if not os.path.lexists(_record_path(session_id)):
            return 0
        import event_hook  # noqa: PLC0415 - after the cheap check
        from compass_runtime import auto_steer_rule, auto_steer_store  # noqa: PLC0415
        from compass_runtime import terminal_client as client  # noqa: PLC0415

        store = auto_steer_store.Store(client.state_home(os.environ), session_id)
        if event.get("hook_event_name") == "SessionEnd":
            # Here and not on the board, which may be down: a resumed session starts with no press.
            store.cancel()
            return 0
        record = store.read()
        port = record.get("port")
        if record.get("on") is not True or type(port) is not int:
            return 0
        resting = auto_steer_rule.at_rest(event)
        by_itself = resting and record.get("setting") != auto_steer_rule.ASK
        # The person's own press goes in at any pause; the board decides whether it still stands.
        if not by_itself and not (record.get("press") and auto_steer_rule.pausing(event)):
            return 0
        token = event_hook.capability(port, "claude")
        if token is None:
            return 0

        def ask(step: str, timeout: float, **ids: str) -> dict[str, Any]:
            body = {"session_id": session_id, **ids}
            sent = {"X-Compass-Capability": token}
            path = "/api/auto-steer/" + step
            reply = client.post(port, path, body, timeout=timeout, headers=sent)
            return reply.data if reply.status == 200 and isinstance(reply.data, dict) else {}

        note_id = ask("offer", OFFER_SEC, agent="resting" if resting else "busy").get("id")
        if not isinstance(note_id, str) or not note_id:
            return 0
        note = ask("claim", CLAIM_SEC, id=note_id).get("note")
        if isinstance(note, str) and note:
            context = {"hookEventName": "Stop", "additionalContext": note}
            print(json.dumps({"hookSpecificOutput": context}), flush=True)
            ask("confirm", CONFIRM_SEC, id=note_id)
    except Exception:  # noqa: BLE001 - a note is never worth disturbing the session for
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
