"""Small board writes: settings, lanes, dismissals, notices and usage receipts."""

from __future__ import annotations

import json
import time
from typing import TYPE_CHECKING, Any, ClassVar

from compass_runtime import (
    analyze_capacity,
    context_windows,
    dismissals,
    http_server,
    notifications,
    quota,
    settings,
    tripwires,
)
from compass_runtime import config as runtime_config
from compass_runtime import observer as runtime_observer
from compass_runtime import reading_route as runtime_reading_route

if TYPE_CHECKING:
    from compass_runtime.config import RuntimeConfig


# A settings body is a few keys and integers; anything near this is not one.
SETTINGS_BODY_CAP_BYTES = 1024
# The body `--forward-usage` sends is two windows of two numbers, under 200 bytes. A body this
# large is not one, and refusing it on the declared length means nothing bigger is ever read.
CLAUDE_USAGE_BODY_CAP_BYTES = 2048


def published_settings(config: RuntimeConfig) -> dict[str, Any]:
    """Stored preferences and separate route estimates, identical on GET and POST."""
    value, updates_off, readable = settings.preferences(config)
    model = config.claude_reading_model
    learned = context_windows.lookup(
        config,
        context_windows.route_key("claude", model, runtime_reading_route.destination("claude")),
    )
    if learned is not None and not learned.applies(value.analyze_prompt_bytes):
        learned = None
    return {
        "store_readable": readable,
        **settings.published(value),
        "update_check": {
            "disabled": updates_off,
            "default_enabled": runtime_config.UPDATE_CHECK_DEFAULT_ENABLED,
            "cli_disabled": config.update_check_disabled,
        },
        "capacities": {
            "claude": analyze_capacity.preview(
                "claude", model, runtime_observer.CLAUDE_READING_SYSTEM_PROMPT, learned=learned
            ),
            "codex": analyze_capacity.preview("codex", runtime_observer.OBSERVER_MODEL, ""),
        },
    }


class SettingsRoutes(http_server.RouteBase):
    def _settings_get(self) -> None:
        """The reader's settings, with each one's default and bounds (`settings.published`)."""
        if not self._local_ok():
            self.send_error(403)
            return
        config = self.server.application.config
        published = published_settings(config)
        self._send(json.dumps(published, separators=(",", ":")).encode(), "application/json")

    def _usage_receipt(self) -> None:
        """A harness's own quota, forwarded here by its status-line command.

        Guarded exactly like `/api/notify`: `_local_ok()` has already run, the
        declared length is checked before any read, a malformed or non-object
        body degrades to `{}`, and the shaping code publishes derived scalars
        only. Nothing here touches the network or the disk.
        """
        application = self.server.application
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= application.config.usage_receipt_cap_bytes:
            self._reject(413)
            return
        try:
            payload = json.loads(self._read_body(length) or b"{}")
        except (ValueError, json.JSONDecodeError, RecursionError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        response = quota.receive_statusline(
            application.state,
            payload,
            now=application.clock(),
            config=application.config,
        )
        self._send(json.dumps(response, separators=(",", ":")).encode(), "application/json")

    def _claude_usage_receipt(self) -> None:
        """Claude Code's two quota windows, forwarded by `--forward-usage` from a status line.

        Loopback only, unlike `/api/usage`: the status line that runs the forwarder is always a
        process on this machine, so a board exposed with `--host` has no producer for this route
        on the network and a LAN peer could only use it to forge the tile. A forwarding header is
        refused for the same reason, by `_loopback_resource_ok`.

        Its own route rather than `/api/usage`, which stores Antigravity's receipt and stamps any
        unusable body as an arrival: a Claude body there would erase Antigravity's reading, and a
        new client against an older dashboard now meets a 404 instead. The declared length is
        checked before any read; a malformed or non-object body degrades to `{}`, which stores
        nothing; and every admitted body is answered with success, because a status line must
        never see a Compass error.
        """
        if self._is_document_navigation() or not self._loopback_resource_ok():
            self._refuse_resource()
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= CLAUDE_USAGE_BODY_CAP_BYTES:
            self._reject(413)
            return
        try:
            payload = json.loads(self._read_body(length) or b"{}")
        except (ValueError, json.JSONDecodeError, RecursionError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        application = self.server.application
        response = quota.receive_claude_statusline(
            application.state,
            payload,
            now=application.clock(),
            config=application.config,
        )
        self._send(json.dumps(response, separators=(",", ":")).encode(), "application/json")

    def _dismiss(self) -> None:
        """Mark one session handled, or put one back.

        Guarded exactly like `/api/usage`: `_local_ok()` has already run, the
        declared length is checked before any read, and a malformed or non-object
        body degrades to `{}` — which names no session and therefore does nothing.

        No capability token, and that is deliberate rather than an omission. This
        is an action the page takes on the reader's behalf, and `/api/shutdown` —
        a strictly larger power over the same server — is gated by `_local_ok()`
        alone. The body carries no timestamp, so the worst a forged request can do
        is hide a row until that session's next write.

        `persisted` is answered honestly: an unwritable home still hides the row
        for this run, and the page says so rather than implying the mark will
        survive a restart.
        """
        application = self.server.application
        config = application.config
        if not config.dismissals_enabled:
            # 503, not 404, for the reason `/api/overlays` answers 503 with no
            # coordinator: under `--no-dismiss` the route exists and the store
            # does not, and a 404 would read as a build too old to have it.
            self._reject(503)
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= config.dismissal_body_cap_bytes:
            self._reject(413)
            return
        try:
            payload = json.loads(self._read_body(length) or b"{}")
        except (ValueError, json.JSONDecodeError, RecursionError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        state = application.state
        harness, sid = payload.get("harness"), payload.get("sid")
        if payload.get("clear") is False:
            persisted = dismissals.restore(
                config, state, harness, sid, diagnostic_sink=application.diagnostic_sink
            )
        else:
            persisted = dismissals.dismiss(
                config,
                state,
                harness,
                sid,
                now=application.clock(),
                diagnostic_sink=application.diagnostic_sink,
            )
        # The published bodies are dropped rather than waited out. Without this
        # the next GET would serve the pre-dismissal payload for up to
        # `collect_memo_sec`, and a row that stays put for two seconds after the
        # click reads as a control that did not work.
        state.snapshot.clear()
        answer = {
            "ok": True,
            "persisted": persisted,
        }
        self._send(json.dumps(answer, separators=(",", ":")).encode(), "application/json")

    # The five spellings a session's identity takes across this API. `/api/lane`
    # refuses a body carrying any of them, so this is a closed list on purpose:
    # it is the thing a reviewer checks against the rest of the surface rather
    # than a filter to keep widening.
    SESSION_IDENTITY_KEYS: ClassVar[frozenset[str]] = frozenset(
        {"harness", "sid", "session", "session_id", "resume_id"}
    )

    def _settings_post(self) -> None:
        """Change some of the reader's settings: `{"values": {key: int, bool or null}}`.

        A same-origin page only, as `/api/summary` is: a setting decides how much of a session the
        next press sends to a model, so a cross-site form must not move it. Every value is checked
        before any is written (`settings.save`), and the answer is the whole published state, so
        the screen redraws from what the store now holds rather than from what it sent.
        """
        if not self._resource_admitted():
            self._refuse_resource()
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= SETTINGS_BODY_CAP_BYTES:
            self._reject(413)
            return
        try:
            payload = json.loads(self._read_body(length) or b"null")
        except (ValueError, json.JSONDecodeError, RecursionError):
            payload = None
        values = payload.get("values") if isinstance(payload, dict) else None
        if not isinstance(values, dict):
            self._reject(400, "the body names no values")
            return
        application = self.server.application
        config = application.config
        try:
            settings.save(config, values)
        except settings.InvalidSettingError:
            # The key is not echoed: it is the caller's text, and the reason reaches the status
            # line.
            self._reject(400, "a value names no setting, or is outside its bounds")
            return
        except OSError:
            self._reject(503, "the settings store could not be written")
            return
        if "analyze_prompt_bytes" in values:
            application.snapshot.clear()
        self._send(
            json.dumps(published_settings(config), separators=(",", ":")).encode(),
            "application/json",
        )

    def _lane(self) -> None:
        """Record that a dashboard tab has a working notification lane in it.

        [DEC-19](docs/design-reading-a-session.md#dec-19-the-page-may-report-a-lane-never-a-delivery):
        the page may report that a lane EXISTS and may never report a delivery.
        So the body carries two scalars about the tab and nothing about a
        session, the record is one float for the whole board, and the reply says
        only whether a lane was recorded.

        **A body naming a session is refused rather than sanitized.** Dropping
        the field and answering 200 tells a client its per-raise claim was
        accepted, and the next client to be written against this route would
        keep sending one. The named keys are the five identity spellings the
        rest of this API uses; an unknown key is ignored, because a page that
        adds a field must not start failing against an older server.

        Only a WORKING lane is a report. A tab reporting that it has no lane
        records nothing and clears nothing: several tabs can be open, and one
        without permission says nothing about another that has it. What the
        absence of any report means is the second sentence of
        [DEC-19](docs/design-reading-a-session.md#dec-19-the-page-may-report-a-lane-never-a-delivery),
        which `deliveries` owns.

        No capability token, for `/api/dismiss`'s reason: `_local_ok()` has run,
        and the largest thing a forged request can do here is claim a tab is
        open, which makes one sentence on a review surface read as weaker
        evidence than it is.
        """
        application = self.server.application
        config = application.config
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= config.lane_body_cap_bytes:
            self._reject(413)
            return
        try:
            payload = json.loads(self._read_body(length) or b"null")
        except (ValueError, json.JSONDecodeError, RecursionError):
            payload = None
        if not isinstance(payload, dict):
            # 400 rather than a degrade to `{}`, unlike `/api/dismiss`. There a
            # body naming nothing does nothing; here it would be read as a tab
            # reporting no lane, which this route must not invent.
            self._reject(400)
            return
        if any(key in payload for key in self.SESSION_IDENTITY_KEYS):
            self._reject(400, "the lane report names a session, and it may not")
            return
        reported = payload.get("supported") is True and payload.get("permission") == "granted"
        if reported:
            state = application.state
            with state.lane_lock:
                state.lane_reported_at = application.clock()
            # The published bodies carry the lane sentence, so they are dropped
            # for `/api/dismiss`'s reason: without this the next GET serves the
            # pre-report payload for up to `collect_memo_sec`.
            state.snapshot.clear()
        answer = {"ok": True, "reported": reported}
        self._send(json.dumps(answer, separators=(",", ":")).encode(), "application/json")

    def _tripwire(self) -> None:
        application = self.server.application
        if not application.config.tripwires_enabled:
            self._reject(503)
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= 1024:
            self._reject(413)
            return
        try:
            request = json.loads(self._read_body(length) or b"null")
        except (ValueError, RecursionError):
            request = None
        # Save/Rearm start from current files, even if the preceding GET was memoized.
        with application.state.collect_memo_lock:
            application.collect(show_all=False)
            answer = tripwires.mutate(
                application.config, application.state, request, application.clock()
            )
            application.snapshot.clear()
        self._send(json.dumps(answer).encode(), "application/json", code=answer["status"])

    def _notify(self) -> None:
        """Claude Code's Notification hook: {"session_id": ..., "message": ..., ...}."""
        application = self.server.application
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        # Checked before the read, so an oversized declared length costs nothing
        # and no path here ever reads an unbounded body.
        if not 0 <= length <= application.config.notification_body_cap_bytes:
            self._reject(413)
            return
        try:
            payload = json.loads(self._read_body(length) or b"{}")
        except (ValueError, json.JSONDecodeError, RecursionError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        response = notifications.handle_payload(
            application.config,
            application.state,
            payload,
            now=time.time(),
            popup_notifier=application.popup_notifier,
        )
        # Compact separators: the notify response is a fixed wire format, and the
        # hook and race tests assert the exact bytes. json.dumps' default spaces
        # would break them.
        self._send(json.dumps(response, separators=(",", ":")).encode(), "application/json")
