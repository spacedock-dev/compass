"""The two background model lanes a person starts: the Live monitor and the session summary."""

from __future__ import annotations

import contextlib
import json
from typing import TYPE_CHECKING, Any

from compass_runtime import annotations as annotation_store
from compass_runtime import (
    drift_evidence,
    focused_context,
    http_server,
    lane_permission,
    live_lease,
    live_monitor,
    reading_policy,
    summary_jobs,
    summary_store,
    terminal_sessions,
    typed_press,
)
from compass_runtime import observer as runtime_observer
from compass_runtime import records as runtime_records

if TYPE_CHECKING:
    from collections.abc import Callable


_LEASE_ACTIONS = frozenset({"start", "beat", "confirm", "stop"})
_TAB_ID_CAP = 128


def _lease_request(payload: Any, identity_cap: int) -> tuple[str, str, str, str, bool, str] | None:
    """A lease request's fields, or None when any is missing, mistyped or unbounded.

    The final fields are what the action carries (`visible` or `answer == "yes"`) and
    the validated holder kind. Only start uses kind; later actions preserve ownership.
    """
    if not isinstance(payload, dict):
        return None
    harness, sid, tab, action = (payload.get(k) for k in ("harness", "sid", "tab_id", "action"))
    if not (
        isinstance(harness, str)
        and isinstance(sid, str)
        and isinstance(tab, str)
        and isinstance(action, str)
        and harness
        and sid
        and tab
    ):
        return None
    if (
        action not in _LEASE_ACTIONS
        or len(tab) > _TAB_ID_CAP
        or len(f"{harness}:{sid}") > identity_cap
    ):
        return None
    if action == "confirm" and payload.get("answer") not in {"yes", "no"}:
        return None
    visible = payload.get("visible", True)
    kind = payload.get("holder_kind", "browser")
    if (
        (action in {"start", "beat"} and not isinstance(visible, bool))
        or not isinstance(kind, str)
        or kind not in {"browser", "terminal"}
    ):
        return None
    extra = bool(visible) if action in {"start", "beat"} else payload.get("answer") == "yes"
    return harness, sid, tab, action, extra, kind


def _lease_answer(
    leases: live_lease.Leases,
    harness: str,
    sid: str,
    tab: str,
    action: str,
    extra: bool,
    holder_kind: str = "browser",
    *,
    prepare: Callable[[], str] | None = None,
) -> dict[str, Any]:
    """The lease's answer to one request already read and bounded."""
    if action == "start":
        return leases.start(
            harness, sid, tab, visible=extra, holder_kind=holder_kind, prepare=prepare
        )
    if action == "beat":
        return leases.beat(harness, sid, tab, visible=extra)
    if action == "confirm":
        return leases.confirm(harness, sid, tab, yes=extra)
    return leases.stop(harness, sid, tab)


class ModelLaneRoutes(http_server.RouteBase):
    def _live_monitor(self) -> None:
        """Start, beat, answer and stop the Live monitor lease for one Claude Code session.

        Guarded as the reading presses are, by the navigation and loopback refusals, and answered
        before any session is read. `start` is the call that begins to spend, so it alone carries
        the `observer_model` assertion a press does. Every refusal that can be known without the
        model is the lease's own, and comes back as `ok: false` with a reason.
        """
        # [DEC-26](docs/design-reading-a-session.md#amended-2026-10-23-owner-the-live-level-comes-from-a-haiku-check)  # noqa: E501
        config = self.server.application.config
        if not self._resource_admitted():
            self._refuse_resource()
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= config.ask_body_cap_bytes:
            self._reject(413)
            return
        try:
            payload = json.loads(self._read_body(length) or b"{}")
        except (ValueError, json.JSONDecodeError, RecursionError):
            payload = None
        parsed = _lease_request(payload, config.ask_project_cap_chars)
        starting = parsed is not None and parsed[3] == "start"
        if parsed is None or (starting and payload.get("observer_model") != 1):
            self._reject(400)
            return
        if starting and not config.annotations_enabled:
            self._reject(503)
            return
        answer = self._monitor_answer(payload, parsed)
        if answer is not None:
            self._send(json.dumps(answer, separators=(",", ":")).encode(), "application/json")

    def _monitor_answer(
        self, payload: dict[str, Any], parsed: tuple[str, str, str, str, bool, str]
    ) -> dict[str, Any] | None:
        config = self.server.application.config
        starting = parsed[3] == "start"
        uuid = ""
        if starting and "typed_action" in payload:
            if payload["typed_action"] != "monitor on" or parsed[5] != "terminal":
                self._reject(400)
                return None
            uuid = self._typed_record(parsed[0], parsed[1], payload)
            if not uuid:
                return None
        accepted = False
        terminal: dict[str, Any] = {}
        try:
            answer = _lease_answer(
                focused_context._live_leases(self.server.application),  # noqa: SLF001
                *parsed,
                prepare=(lambda: self._prepare_terminal_monitor(parsed[0], parsed[1], terminal))
                if starting and parsed[5] == "terminal"
                else None,
            )
            accepted = answer.get("ok") is True
            if accepted and terminal:
                answer["terminal"] = terminal
                destination = answer["state"]["destination"]
                # Record only a start whose receipt can be printed. A failed write leaves it due.
                with contextlib.suppress(reading_policy.RefusedError):
                    lane_permission.note(
                        config,
                        kind="monitor",
                        provider=live_monitor.PROVIDER,
                        destination=destination,
                        content=reading_policy.WORDS_CONTENT_VERSION,
                        tool_output=destination,
                        now=self.server.application.clock(),
                    )
        finally:
            if uuid and not accepted:
                typed_press.release(config, uuid)
        return answer

    def _prepare_terminal_monitor(self, harness: str, sid: str, receipt: dict[str, Any]) -> str:
        application = self.server.application
        config, state = application.config, application.state
        application.state.snapshot.clear()
        row = focused_context._published_row_of(application, harness, sid)  # noqa: SLF001
        if row is None or row.get("ended_at"):
            return "unavailable"
        fresh = annotation_store.fresh(config, state)
        if fresh.entries is None:
            return "adoption-refused"
        entry = annotation_store.find(fresh.entries, harness, sid)
        receipt.update(
            page_url=terminal_sessions.session_url(
                self.server.server_port, str(row.get("project") or ""), harness, sid
            ),
            goal_status="existing" if annotation_store.has_typed_words(entry) else "missing",
        )
        draft = drift_evidence.intent_draft(
            {"annotate": True}, row, annotation_store.published(entry)
        )
        if not annotation_store.has_typed_words(entry) and draft:
            source = next(
                (
                    source
                    for source in (
                        "session-goal",
                        runtime_records.first_prompt_source(row),
                        "latest-prompt",
                    )
                    if annotation_store.prompt_candidate(row, source)
                    == (draft["text"], draft["at"])
                ),
                "",
            )
            saved: dict[str, int] = {}
            outcome = self._adopt_prompt(
                harness,
                sid,
                {
                    "adopt": source,
                    "expected_prompt": draft["text"],
                    "expected_prompt_at": draft["at"],
                },
                receipt=saved,
                empty_intent_only=True,
            )
            application.state.snapshot.clear()
            fresh = annotation_store.fresh(config, state)
            if fresh.entries is None:
                return "adoption-refused"
            entry = annotation_store.find(fresh.entries, harness, sid)
            if outcome == annotation_store.OUTCOME_STORED and saved:
                revision = (
                    next((r for r in entry["revisions"] if r["n"] == saved["saved_revision"]), None)
                    if entry
                    else None
                )
                if revision is not None:
                    receipt.update(
                        goal_status="adopted",
                        goal={
                            "text": revision["goal"],
                            "source": revision["goal_source"],
                            "at": revision["goal_source_at"],
                            "saved_revision": revision["n"],
                        },
                    )
                else:
                    receipt["goal_status"] = (
                        "existing" if annotation_store.has_typed_words(entry) else "missing"
                    )
            elif annotation_store.has_typed_words(entry):
                receipt["goal_status"] = "existing"
            else:
                return "adoption-refused"
        now = application.clock()
        board = live_monitor.board(config, now=now)
        receipt.update(
            notice_due=board["notice_due"],
            disclosure=live_monitor.disclosure(
                board["destination"], terminal=True, sid=str(row.get("resume_id") or sid)
            ),
        )
        return ""

    def _summary_payload(self) -> dict[str, Any] | None:
        if not self._resource_admitted():
            self._refuse_resource()
            return None
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= self.server.application.config.annotation_body_cap_bytes:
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

    def _summary_identity(self, payload: dict[str, Any]) -> bool:
        cap = self.server.application.config.summary_store_key_cap_chars
        return all(
            isinstance(payload.get(key), str) and 0 < len(payload[key]) <= cap
            for key in ("harness", "sid")
        )

    def _summary_reply(self, code: int, answer: dict[str, Any]) -> None:
        self._send(json.dumps(answer, separators=(",", ":")).encode(), "application/json", code)

    def _summary(self) -> None:
        payload = self._summary_payload()
        if payload is None:
            return
        if set(payload) == {"consent"} and payload["consent"] in ("off", "on"):
            self._summary_consent(payload["consent"] == "on")
            return
        if (
            set(payload)
            not in (
                {"harness", "sid", "action", "origin"},
                {"harness", "sid", "action", "origin", "typed_action"},
            )
            or not self._summary_identity(payload)
            or payload["action"] not in ("start", "update", "rerun")
            or payload["origin"] not in ("press", "open")
            or (payload["origin"] == "open" and payload["action"] != "start")
        ):
            self._reject(400)
            return
        if "typed_action" in payload:
            expected = {"start": "summary", "update": "summary update", "rerun": "summary again"}[
                payload["action"]
            ]
            if payload["origin"] != "press" or payload["typed_action"] != expected:
                self._reject(400)
                return
            uuid = self._typed_record(payload["harness"], payload["sid"], payload)
            if not uuid:
                return
            self._summary_started = False
            try:
                self._summary_start(payload)
            finally:
                if not self._summary_started:
                    typed_press.release(self.server.application.config, uuid)
        else:
            self._summary_start(payload)

    def _summary_consent(self, allowed: bool) -> None:
        application = self.server.application
        try:
            answer = summary_jobs.set_consent(application, allowed)
            reason = answer["reason"]
        except (OSError, ValueError):
            reason = "store-unavailable"
        status = summary_jobs.board(application.config, now=application.clock())
        if reason in {"store-unavailable", "model-calls-paused"}:
            self._summary_reply(
                403 if reason == "model-calls-paused" else 503,
                {
                    "ok": False,
                    "reason": reason,
                    "summaries": {**status, "consent": False, "reason": reason},
                },
            )
        else:
            self._summary_reply(200, {"ok": True, "summaries": status})

    def _summary_start(self, payload: dict[str, Any]) -> None:
        application = self.server.application
        config = application.config
        answer = lane_permission.summary_status(config, now=application.clock())
        if answer["reason"]:
            code = (
                429
                if answer["reason"] == "daily-cap"
                else 403
                if answer["reason"] in {"summaries-off", "model-calls-paused"}
                else 503
            )
            self._summary_reply(
                code,
                {
                    "ok": False,
                    "reason": answer["reason"],
                    "summaries": summary_jobs.board(config, now=application.clock()),
                },
            )
            return
        harness, sid = payload["harness"], payload["sid"]
        row = self._published_row(harness, sid)
        reason = (
            "session-unavailable"
            if row is None
            else "session-running"
            if payload["origin"] == "open" and not row.get("ended_at")
            else "store-unavailable"
            if summary_store.load(config).state != "ok"
            else "summary-exists"
            if payload["action"] == "start" and summary_store.get(config, harness, sid)
            else ""
        )
        if reason:
            self._summary_reply(
                409 if reason != "store-unavailable" else 503, {"ok": False, "reason": reason}
            )
            return
        running = summary_jobs.published(application, harness, sid)
        if running is not None and running["state"] in summary_jobs.ACTIVE:
            # Before the source read, which can take seconds on a long transcript: a second
            # press on a running job must not pay it only to be refused at admission.
            self._summary_reply(409, {"ok": False, "reason": "in-flight", "job": running})
            return
        path = runtime_observer.resolve_transcript(config, application.state, harness, sid)
        if not path:
            self._summary_reply(422, {"ok": False, "reason": "source-unavailable"})
            return
        code, response = summary_jobs.start_source(
            application, path, harness, sid, action=payload["action"], origin=payload["origin"]
        )
        self._summary_started = code == 202
        if code == 202 and response.get("notice"):
            response["disclosure"] = summary_jobs.disclosure(response["notice"]["destination"])
        self._summary_reply(code, response)

    def _summary_cancel(self) -> None:
        payload = self._summary_payload()
        if payload is None:
            return
        if (
            set(payload) not in ({"harness", "sid"}, {"harness", "sid", "expected_job"})
            or not self._summary_identity(payload)
            or (
                "expected_job" in payload
                and (
                    not isinstance(payload["expected_job"], str)
                    or not 0 < len(payload["expected_job"]) <= 128
                )
            )
        ):
            self._reject(400)
            return
        try:
            accepted = summary_jobs.cancel(
                self.server.application,
                payload["harness"],
                payload["sid"],
                expected_job=payload.get("expected_job"),
            )
        except (OSError, ValueError):
            self._summary_reply(503, {"ok": False, "reason": "store-unavailable"})
            return
        self._summary_reply(
            202 if accepted else 409,
            {"ok": True, "cancelling": True}
            if accepted
            else {"ok": False, "reason": "not-running"},
        )

    def _summary_delete(self) -> None:
        payload = self._summary_payload()
        if payload is None:
            return
        if set(payload) != {"harness", "sid"} or not self._summary_identity(payload):
            self._reject(400)
            return
        try:
            outcome = summary_jobs.delete(
                self.server.application, payload["harness"], payload["sid"]
            )
        except (OSError, ValueError):
            outcome = "unwritable"
        self._send(
            json.dumps({"outcome": outcome}, separators=(",", ":")).encode(), "application/json"
        )
