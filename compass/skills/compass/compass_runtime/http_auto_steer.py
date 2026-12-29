"""The routes that set one session's goal checks, and hand the Stop hook its note."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs

from compass_runtime import (
    auto_steer,
    auto_steer_rule,
    events,
    focused_context,
    http_server,
    typed_press,
)

if TYPE_CHECKING:
    from urllib.parse import ParseResult

# What each command a person types in the session may ask for: `on` alone takes the default.
TYPED = {
    "auto-steer on": None,
    "auto-steer now": "now",
    **{f"auto-steer {setting}": setting for setting in auto_steer_rule.SETTINGS},
}
MAX_ID_CHARS = 64


def _request_ok(payload: dict[str, Any]) -> bool:
    """Exactly one thing asked for: a switch, a press or its cancel, or a mark on one check."""
    if "note" in payload:
        return isinstance(payload["note"], str) and isinstance(payload.get("not_useful"), bool)
    wanted = payload.get("setting")
    if "check" in payload:
        if "on" in payload or not isinstance(payload["check"], bool):
            return False
        wanted = "now" if payload["check"] else None
    elif not isinstance(payload.get("on"), bool):
        return False
    typed = payload.get("typed_action", "auto-steer on")
    if not isinstance(typed, str) or typed not in TYPED:
        return False
    return (
        wanted in (None, "now", *auto_steer_rule.SETTINGS)
        and (wanted != "now" or payload.get("check") is True)
        # The typed command names what it allows, so it cannot be spent on more.
        and ("typed_action" not in payload or TYPED[typed] == wanted)
        and isinstance(payload.get("words", ""), str)
    )


class AutoSteerRoutes(http_server.RouteBase):
    def _auto_steer_answer(self, code: int, answer: dict[str, Any]) -> None:
        self._send(json.dumps(answer, separators=(",", ":")).encode(), "application/json", code)

    def _auto_steer_body(self) -> dict[str, Any] | None:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= self.server.application.config.ask_body_cap_bytes:
            self._reject(413)
            return None
        try:
            payload = json.loads(self._read_body(length) or b"{}")
        except (ValueError, RecursionError):
            payload = None
        if not isinstance(payload, dict):
            self._reject(400)
            return None
        return payload

    def _auto_steer_row(self, harness: str, sid: str) -> dict[str, Any] | None:
        """The session's own row. A full id must be the row's, since eight characters can repeat."""
        row = focused_context._published_row_of(  # noqa: SLF001
            self.server.application, harness, sid[:8]
        )
        if row is None or (len(sid) != 8 and row.get("resume_id") != sid):
            return None
        return row

    def _auto_steer_state(self, url: ParseResult) -> None:
        if not self._reader_resource_ok() or self._is_document_navigation():
            self.send_error(403)
            return
        query = parse_qs(url.query)
        harness, sid = query.get("harness", [""])[0], query.get("sid", [""])[0]
        if harness != auto_steer.HARNESS or not 0 < len(sid) <= 36:
            self.send_error(400)
            return
        row = self._auto_steer_row(harness, sid)
        if row is None:
            self.send_error(404)
            return
        self._auto_steer_answer(200, {"state": self._auto_steer_published(row)})

    def _auto_steer_published(self, row: dict[str, Any]) -> dict[str, Any]:
        return auto_steer.published(
            self.server.application,
            row,
            port=self.server.server_port,
            # Without lifecycle events no hook gets a token, so no check can be handed over.
            events=self.server.observation is not None,
        )

    def _auto_steer(self) -> None:
        """Choose a setting, press for a check or mark one, from the page or a terminal."""
        if not self._resource_admitted():
            self._refuse_resource()
            return
        payload = self._auto_steer_body()
        if payload is None:
            return
        harness, sid = payload.get("harness"), payload.get("sid")
        if (
            not isinstance(harness, str)
            or not isinstance(sid, str)
            or not 0 < len(sid) <= 36
            or not _request_ok(payload)
        ):
            self._reject(400)
            return
        if harness != auto_steer.HARNESS:
            self._auto_steer_answer(200, {"ok": False, "reason": "claude-only"})
            return
        # A press must see a session that stopped a moment ago. The page's own read follows every
        # board refresh, so it takes the rows that refresh just collected.
        self.server.application.state.snapshot.clear()
        row = self._auto_steer_row(harness, sid)
        if row is None:
            self._auto_steer_answer(200, {"ok": False, "reason": "unavailable"})
            return
        application = self.server.application
        if "note" in payload:
            refused: str | None = auto_steer.not_useful(
                application, row, payload["note"], marked=payload["not_useful"]
            )
        elif payload.get("check") is False:
            refused = auto_steer.cancel(application, row)
        else:
            refused = self._auto_steer_change(row, payload)
        if refused is None:
            return
        state = self._auto_steer_published(row)
        self._auto_steer_answer(200, {"ok": not refused, "reason": refused, "state": state})

    def _auto_steer_change(self, row: dict[str, Any], payload: dict[str, Any]) -> str | None:
        """Why the setting or the press was refused, "" when saved; None once already answered."""
        application, sid = self.server.application, str(row["sid"])
        record = auto_steer.saved_record(application, row)
        setting: str | None = None
        if payload.get("on"):
            setting = payload.get("setting") or auto_steer.default(record)
        uuid = ""
        # Off and down never wait for a typed command: turning Compass down is always allowed.
        asks = payload.get("check") or (setting and not auto_steer.lowers(record, setting))
        if asks and "typed_action" in payload:
            uuid = self._typed_record(auto_steer.HARNESS, sid, payload)
            if not uuid:
                return None
        # A label for the page, not proof: a local caller can claim to be any of the three.
        origin = "typed" if uuid else "terminal" if payload.get("from") == "terminal" else "page"
        refused = "not-saved"
        try:
            if uuid and auto_steer.headless_prompt(application, sid):
                refused = "headless"
            elif payload.get("check"):
                refused = auto_steer.press(
                    application,
                    row,
                    port=self.server.server_port,
                    events=self.server.observation is not None,
                )
            else:
                refused = auto_steer.switch(
                    application,
                    row,
                    setting=setting,
                    port=self.server.server_port,
                    words=payload.get("words", ""),
                    origin=origin,
                )
        finally:
            if uuid and refused:
                typed_press.release(application.config, uuid)
        return refused

    def _auto_steer_authorized(self) -> bool:
        coordinator = self.server.observation
        return coordinator is not None and coordinator.authorized(
            auto_steer.HARNESS, self.headers.get("X-Compass-Capability")
        )

    def _auto_steer_hook_ids(self, *names: str) -> list[str] | None:
        """The named strings from the Stop hook's own request, or None once refused.

        The capability comes first: a session id is not public, and an accepted request can use up
        one of the session's notes."""
        if not self._auto_steer_authorized():
            self._reject(403)
            return None
        payload = self._auto_steer_body()
        if payload is None:
            return None
        values = [payload.get(name) for name in names]
        if not all(isinstance(value, str) and len(value) <= MAX_ID_CHARS for value in values):
            self._reject(400)
            return None
        return [str(value) for value in values]

    def _auto_steer_offer(self) -> None:
        if (ids := self._auto_steer_hook_ids("session_id", "agent")) is not None:
            note_id, reason = auto_steer.offer(
                self.server.application, ids[0], resting=ids[1] == "resting"
            )
            self._auto_steer_answer(200, {"id": note_id, "reason": reason})

    def _auto_steer_claim(self) -> None:
        if (ids := self._auto_steer_hook_ids("session_id", "id")) is not None:
            text, reason = auto_steer.claim(self.server.application, *ids)
            self._auto_steer_answer(200, {"note": text, "reason": reason})

    def _auto_steer_confirm(self) -> None:
        if (ids := self._auto_steer_hook_ids("session_id", "id")) is not None:
            confirmed = auto_steer.confirm(self.server.application, *ids)
            if confirmed and self.server.observation is not None:
                # Claude Code goes on with the turn when a Stop hook hands it text, and nothing
                # else says so: without this the board calls the session stopped until the reply.
                self.server.observation.submit(
                    auto_steer.HARNESS,
                    {
                        "v": events.ENVELOPE_VERSION,
                        "event": "turn_started",
                        "session_id": ids[0],
                        "timestamp": self.server.application.clock(),
                    },
                )
            self._auto_steer_answer(200, {"ok": confirmed})
