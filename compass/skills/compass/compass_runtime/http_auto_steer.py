"""The routes that switch Compass's notes for one session, and hand the Stop hook its note."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs

from compass_runtime import auto_steer, events, focused_context, http_server, typed_press

if TYPE_CHECKING:
    from urllib.parse import ParseResult

TYPED_ACTION = "auto-steer on"
MAX_ID_CHARS = 64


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
        self.server.application.state.snapshot.clear()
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
        state = auto_steer.published(self.server.application, row, port=self.server.server_port)
        self._auto_steer_answer(200, {"state": state})

    def _auto_steer(self) -> None:
        """Turn notes on or off for one session, from its page or a terminal."""
        if not self._resource_admitted():
            self._refuse_resource()
            return
        payload = self._auto_steer_body()
        if payload is None:
            return
        harness, sid, on = payload.get("harness"), payload.get("sid"), payload.get("on")
        if (
            not isinstance(harness, str)
            or not isinstance(sid, str)
            or not 0 < len(sid) <= 36
            or not isinstance(on, bool)
            or payload.get("typed_action", TYPED_ACTION) != TYPED_ACTION
            or not isinstance(payload.get("words", ""), str)
        ):
            self._reject(400)
            return
        if harness != auto_steer.HARNESS:
            self._auto_steer_answer(200, {"ok": False, "reason": "claude-only"})
            return
        row = self._auto_steer_row(harness, sid)
        if row is None:
            self._auto_steer_answer(200, {"ok": False, "reason": "unavailable"})
            return
        uuid = ""
        if on and "typed_action" in payload:
            uuid = self._typed_record(harness, str(row["sid"]), payload)
            if not uuid:
                return
        # A label for the page, not proof: a local caller can claim to be any of the three.
        origin = "typed" if uuid else "terminal" if payload.get("from") == "terminal" else "page"
        application, refused = self.server.application, "not-saved"
        try:
            if uuid and auto_steer.headless_prompt(application, str(row["sid"])):
                refused = "headless"
            else:
                refused = auto_steer.switch(
                    application,
                    row,
                    on=on,
                    port=self.server.server_port,
                    words=payload.get("words", ""),
                    origin=origin,
                )
        finally:
            if uuid and refused:
                typed_press.release(application.config, uuid)
        state = auto_steer.published(application, row, port=self.server.server_port)
        self._auto_steer_answer(200, {"ok": not refused, "reason": refused, "state": state})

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
        if (ids := self._auto_steer_hook_ids("session_id")) is not None:
            note_id, reason = auto_steer.offer(self.server.application, ids[0])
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
