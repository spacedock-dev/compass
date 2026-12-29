# ruff: noqa: INP001 - launched as a script from the plugin root
"""At a Claude Code Stop, hand the agent Compass's note when this session allows one.

Every session with the plugin runs this at the end of every turn, so the checks go from cheapest
to dearest: is there a permission file for this session, is the agent at rest, and only then the
board. Any failure prints nothing, and the agent stops as it would have.
"""

from __future__ import annotations

import json
import os
import re
import sys

MAX_PAYLOAD_BYTES = 1 << 20
FOLDER = "auto-steer"  # `auto_steer_store.FOLDER`, before any runtime module is imported
SESSION = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
ANSWER_SEC = 4.0


def _record_path(session_id: str) -> str:
    home = os.environ.get("COMPASS_HOME")
    if not home or not home.strip():
        home = os.path.join(os.path.expanduser("~"), ".compass")
    return os.path.join(home, FOLDER, session_id + ".json")


def main() -> int:  # noqa: PLR0911 - one exit per check, cheapest first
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

        record = auto_steer_store.Store(client.state_home(os.environ), session_id).read()
        port = record.get("port")
        if record.get("on") is not True or type(port) is not int:
            return 0
        if not auto_steer_rule.at_rest(event):
            return 0
        token = event_hook.capability(port, "claude")
        if token is None:
            return 0
        reply = client.post(
            port,
            "/api/auto-steer/note",
            {"session_id": session_id},
            timeout=ANSWER_SEC,
            headers={"X-Compass-Capability": token},
        )
        note = reply.data.get("note") if reply.status == 200 else None
        if isinstance(note, str) and note:
            context = {"hookEventName": "Stop", "additionalContext": note}
            print(json.dumps({"hookSpecificOutput": context}))
    except Exception:  # noqa: BLE001 - a note is never worth disturbing the session for
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
