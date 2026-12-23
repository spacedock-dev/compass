"""Find goal: one model call over a person's own prompts, and its single-flight guard."""

from __future__ import annotations

import contextlib
import functools
import json
import os
import threading
from typing import TYPE_CHECKING, Any

from compass_runtime import annotations as annotation_store
from compass_runtime import (
    codex_holds,
    entry_numbers,
    focused_context,
    goal_find,
    guarded_model,
    http_server,
    lane_permission,
    reading_policy,
    supervise,
)
from compass_runtime import observer as runtime_observer
from compass_runtime import reading as runtime_reading
from compass_runtime import reading_route as runtime_reading_route

if TYPE_CHECKING:
    from collections.abc import Mapping


# The Find goal presses running now, by state directory and session: one call per session at a
# time, so a second press while one runs is refused rather than charged again.
_GOAL_FINDING: set[tuple[str, str, str]] = set()
_GOAL_FINDING_LOCK = threading.Lock()


class GoalFindRoutes(http_server.RouteBase):
    def _goal_find(self) -> None:
        """Find a goal in the reader's own prompts. One press, one call, nothing stored.

        Guarded as the reading route is, by `_reading_refusal`: a lured navigation, a cross-site
        fetch and a body without the press are refused before anything is read. Every refusal
        that can be known without the model comes before the prompts are collected, so a pause,
        a spent day and a harness with no prompts to read send nothing and charge nothing; the
        charge is the model seam's (`reading_policy.GuardedModel`), the same one Analyze pays at.
        An unknown session answers as a session with no prompts does, for `_focus`'s reason.
        """
        if not self._resource_admitted():
            self._refuse_resource()
            return
        config = self.server.application.config
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= config.annotation_body_cap_bytes:
            self._reject(413)
            return
        try:
            payload = json.loads(self._read_body(length) or b"{}")
        except (ValueError, json.JSONDecodeError, RecursionError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        refusal = self._reading_refusal(payload)
        harness, sid = payload.get("harness"), payload.get("sid")
        if refusal is not None or not (
            isinstance(harness, str) and isinstance(sid, str) and harness and sid
        ):
            self._reject(refusal or 400)
            return
        try:
            # Keep the duplicate-press mark until the reply wins against Pause,
            # and release both before a slow socket can hold up another press.
            with contextlib.ExitStack() as marks, reading_policy.goal_call(config) as call:
                body, code = self._goal_find_reply(harness, sid, payload, call, marks)
        except reading_policy.GoalStoppedError as exc:
            self.server.application.state.snapshot.clear()
            self._goal_stopped(exc.reason)
            return
        self._send(body, "application/json", code)

    def _goal_find_reply(
        self,
        harness: str,
        sid: str,
        payload: dict[str, Any],
        call: reading_policy.GoalCall,
        marks: contextlib.ExitStack,
    ) -> tuple[bytes, int]:
        if harness not in annotation_store.ADOPTION_HARNESSES:
            return self._goal_found(None, goal_find.WHY_NO_PROMPTS)
        route, refusal = self._resolve_reading_route(harness, payload)
        if refusal is not None:
            return self._route_refusal_body(route, refusal[1]), refusal[0]
        permission = self._reading_permission(payload, route)
        if permission["reason"]:
            return self._permission_response(permission, route=route)
        if payload.get("pause_id", "0") != permission.get("pause_id", "0"):
            raise reading_policy.GoalStoppedError
        key = (os.path.realpath(self.server.application.config.state_dir), harness, sid)
        with _GOAL_FINDING_LOCK:
            if key in _GOAL_FINDING:
                return json.dumps(
                    {"ok": False, "produced": False, "reason": "in-flight"}
                ).encode(), 409
            _GOAL_FINDING.add(key)

        def release() -> None:
            with _GOAL_FINDING_LOCK:
                _GOAL_FINDING.discard(key)

        marks.callback(release)
        return self._goal_find_session(harness, sid, route, call)

    def _goal_stopped(self, reason: str) -> None:
        self._send(
            json.dumps({"ok": False, "produced": False, "reason": reason}).encode(),
            "application/json",
            503 if reason == "store-unavailable" else 409,
        )

    def _goal_find_session(
        self,
        harness: str,
        sid: str,
        route: runtime_reading_route.Route,
        call: reading_policy.GoalCall,
    ) -> tuple[bytes, int]:
        application = self.server.application
        config = application.config
        row = self._published_row(harness, sid)
        prompts = self._goal_find_prompts(row, harness, sid) if row is not None else []
        if not prompts:
            return self._goal_found(None, goal_find.WHY_NO_PROMPTS, route=route)
        try:
            notice = lane_permission.note(
                config,
                kind="goal",
                provider=route["provider"],
                destination=route["words_destination"],
                content=reading_policy.WORDS_CONTENT_VERSION,
                tool_output="",
                now=application.clock(),
                cancelled=call.stopped.is_set,
            )
        except reading_policy.RefusedError as exc:
            return self._permission_response(exc.answer, route=route)
        try:
            adapter = (
                runtime_reading.ClaudeReadingModel
                if route["provider"] == runtime_reading_route.CLAUDE
                else runtime_reading.CodexReadingModel
            )
            model = guarded_model.GuardedModel(
                config,
                adapter(
                    config,
                    runner=runtime_observer.CheckedRunner.for_launch(supervise.run, call),
                    on_spawn=call.on_spawn,
                ),
                application.clock,
                provider=route["provider"],
                content=reading_policy.WORDS_CONTENT_VERSION,
                cancelled=call.stopped.is_set,
                # Only this event is safe under the spend transaction. Other
                # GuardedModel cancellation hooks read the permission store.
                reserve_with=functools.partial(
                    reading_policy.reserve,
                    provider=route["provider"],
                    destination=route["words_destination"],
                    content=reading_policy.WORDS_CONTENT_VERSION,
                    cancelled=call.stopped.is_set,
                ),
                destination=route["words_destination"],
                resolve_destination=lambda: runtime_reading_route.destination(route["provider"]),
            )
            result = goal_find.find(prompts, model, goal_cap=config.annotation_goal_cap_chars)
        except reading_policy.RefusedError as exc:
            # Another tab filled the day, or the pause landed, after this press was admitted.
            if notice is not None:
                call.on_publish.append(functools.partial(lane_permission.retract, config, notice))
            return self._permission_response(exc.answer, route=route)
        # The charge changes what the board publishes, so the memoised board is not served.
        application.state.snapshot.clear()
        if not result.called:
            # Nothing was sent, so the notice is withdrawn and the next press shows it.
            if notice is not None:
                call.on_publish.append(functools.partial(lane_permission.retract, config, notice))
            return self._goal_found(None, result.why, route=route, ok=False, status=503)
        found = (
            {**result.found, "found_at": application.clock()} if result.found is not None else None
        )
        if found is not None and harness == "codex":
            found = self._guard_found_goal(sid, found)
        return self._goal_found(
            found,
            result.why,
            route=route,
            notice=notice,
            ok=result.why != goal_find.WHY_MODEL_FAILED,
            status=502 if result.why == goal_find.WHY_MODEL_FAILED else 200,
        )

    def _guard_found_goal(self, sid: str, found: dict[str, Any]) -> dict[str, Any] | None:
        sources = [codex_holds.native_reference(cite) for cite in found["cites"]]
        native = [codex_holds.fact_reference(fact, sid) for fact in self._codex_native_facts(sid)]
        windows = codex_holds.for_session(self.server.application.config, sid)
        if any(
            codex_holds.held(windows, source) or native.count(source) != 1 for source in sources
        ):
            return None
        references = [source for source in sources if source is not None]
        return {
            **found,
            "receipt": self._found_goal_receipt(sid, found["goal"], references),
            "hold_version": codex_holds.version(windows),
        }

    def _goal_find_prompts(
        self, row: dict[str, Any], harness: str, sid: str
    ) -> list[goal_find.Prompt]:
        """The reader's own prompts for one session, numbered as Full activity numbers them."""
        application = self.server.application
        facts = focused_context._prompt_facts(application, row, self._session_facts(row))  # noqa: SLF001
        path = runtime_observer.resolve_transcript(
            application.config, application.state, harness, sid
        )
        index = (
            entry_numbers.message_index(application.config, application.state, path, harness, sid)
            if path
            else None
        )
        return goal_find.prompts_from_facts(
            facts, ordinal=lambda fact_id: index.ordinal(fact_id) if index else None
        )

    def _goal_found(
        self,
        found: Mapping[str, Any] | None,
        why: str,
        *,
        route: runtime_reading_route.Route | None = None,
        notice: reading_policy.Notice | None = None,
        ok: bool = True,
        status: int = 200,
    ) -> tuple[bytes, int]:
        reply: dict[str, Any] = {
            "ok": ok,
            "produced": found is not None,
            "found": dict(found) if found is not None else None,
            "why": why,
        }
        if route is not None:
            reply["route"] = {
                key: route[key] for key in ("provider", "label", "vendor", "model", "harness")
            }
        if notice is not None:
            reply["notice"] = notice
        return json.dumps(reply, separators=(",", ":")).encode(), status
