"""Permission to read a session: routes, consent, spend settings, grants, cancel and long jobs."""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import ParseResult, parse_qs

from compass_runtime import (
    annotation_records,
    ci_read,
    http_server,
    live_lease,
    live_monitor,
    reading_long_coordinator,
    reading_long_history,
    reading_long_markers,
    reading_long_preview,
    reading_long_recovery,
    reading_policy,
    reading_slot,
    summary_jobs,
    supervise,
)
from compass_runtime import reading_jobs as runtime_reading_jobs
from compass_runtime import reading_route as runtime_reading_route
from compass_runtime import snapshot as runtime_snapshot

# An Allow with no `words_destination` at all comes from a page older than the
# binding (regressions major 1, ui5): a tab left open across the upgrade. It
# names no destination, so it binds nothing and is refused. The 79bcedae page
# answers any 409 by drawing the consent card again with a line about tool
# output, so a reader pressed Allow forever. Rendered against this server, the
# one reply that page shows verbatim is a route with no provider, whose `note`
# it draws in the button's place and keeps until its next poll, so the refusal
# is a 400 carrying such a route, and its note says to reload.
PAGE_OUTDATED_REASON = "page-outdated"
PAGE_OUTDATED = (
    "Compass could not confirm what this check would send. No check started. "
    "Reload this page and review What is sent."
)


def _outdated_route(route: runtime_reading_route.Route) -> runtime_reading_route.Route:
    """The route an older page draws as "reload", in place of the one that runs."""
    disabled = route.copy()
    disabled.pop("consent_token", None)
    return {
        **disabled,
        "provider": "",
        "reason": PAGE_OUTDATED_REASON,
        "note": PAGE_OUTDATED,
        "disclosure": "",
        "disclosure_parts": [],
    }


class ReadingRoutes(http_server.RouteBase):
    def _reading_refusal(self, payload: dict[str, Any], *, off: bool = False) -> int | None:
        """The status this press must be refused with, or None to proceed.

        Its own function rather than a ladder inside the handler, because
        `http_readings.py` carries no complexity exemption in `pyproject.toml` and
        because every condition here is then unit-testable without a socket.

        Ordered cheapest-first and ALL of it before anything reaches the
        model. A gate that answers 503 after spending the reader's own
        capacity has not held, which is the property the route's tests assert
        by counting invocations rather than by reading status codes.

        Nine conditions against `/api/project-context`'s five. The two this
        adds beyond that route are the last two: a reading is the first thing
        in this product a reader spends capacity on by pressing a button, so
        the press is asserted rather than assumed, and nothing on render,
        poll, reconnect, resume, focus change or revision save carries it.
        """
        # Admission precedes availability reads: a remote peer learns neither body validity
        # nor whether a reading provider or its store is enabled.
        # Every route that calls this has already passed `_resource_admitted`, which asks both of
        # these, so no request reaches the 403 here.
        if self._is_document_navigation() or not self._reader_resource_ok():
            return 403
        config = self.server.application.config
        # Pause model calls also stops goal summaries, which need neither the
        # annotation store nor a qualified reading provider, so an off is
        # never refused for the absence of what Analyze needs.
        available = off or (
            config.annotations_enabled
            and not config.model_calls_disabled
            and annotation_records.any_reading_enabled()
        )
        # A table rather than a ladder, for the reason the POST routes below
        # are one: the conditions read as a list of what must be true, and a
        # ladder of early returns puts this function over ruff's return cap
        # without making any of them clearer. Every condition is a pure read,
        # so evaluating all of them costs nothing and the order is documentation.
        checks: tuple[tuple[bool, int], ...] = (
            # 503 rather than 404, for `_annotate`'s reason: under
            # `--no-annotations` the route exists and the store does not.
            # The button and this route read the same constants, so they agree
            # by construction and a local `curl` cannot outrun the check. Any
            # provider opens the route; which one may run is the route's
            # question, answered below from the harness.
            (not available, 503),
            (payload.get("observer_model") != 1, 400),
            (payload.get("press") is not True, 400),
        )
        for failed, status in checks:
            if failed:
                return status
        return None

    def _reading_long_plan(self, url: ParseResult) -> None:
        if self._is_document_navigation() or not self._reader_resource_ok():
            self._reject(403)
            return
        query = parse_qs(url.query, keep_blank_values=True)
        if (
            set(query) != {"harness", "sid"}
            or any(len(values) != 1 for values in query.values())
            or not reading_long_preview.identity(query["harness"][0], query["sid"][0])
        ):
            self._reject(400)
            return
        application = self.server.application
        if not application.config.annotations_enabled:
            self._reject(503)
            return
        preview = reading_long_preview.describe(application, query["harness"][0], query["sid"][0])
        self._send(json.dumps({"ok": True, "long_plan": preview}).encode(), "application/json")

    def _reading_long_history(self, url: ParseResult) -> None:
        if self._is_document_navigation() or not self._reader_resource_ok():
            self._reject(403)
            return
        query = parse_qs(url.query, keep_blank_values=True)
        if (
            set(query) != {"harness", "sid"}
            or any(len(values) != 1 for values in query.values())
            or not reading_long_preview.identity(query["harness"][0], query["sid"][0])
        ):
            self._reject(400)
            return
        application = self.server.application
        if not application.config.annotations_enabled:
            self._reject(503)
            return
        history = reading_long_history.read(
            application.config, query["harness"][0], query["sid"][0], now=application.clock()
        )
        self._send(json.dumps({"ok": True, "long_history": history}).encode(), "application/json")

    @staticmethod
    def _valid_long_discard(payload: Any) -> bool:
        return (
            isinstance(payload, dict)
            and set(payload) == {"harness", "sid", "job", "press", "observer_model"}
            and reading_long_preview.identity(payload["harness"], payload["sid"])
            and isinstance(payload["job"], str)
            and len(payload["job"]) == 32
            and all(char in "0123456789abcdef" for char in payload["job"])
            and payload["press"] is True
            and type(payload["observer_model"]) is int
            and payload["observer_model"] == 1
        )

    def _reading_long_discard(self) -> None:
        if not self._resource_admitted():
            self._refuse_resource()
            return
        application = self.server.application
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= application.config.annotation_body_cap_bytes:
            self._reject(413)
            return
        try:
            payload = json.loads(self._read_body(length) or b"{}")
        except (ValueError, RecursionError):
            payload = None
        if not self._valid_long_discard(payload):
            self._reject(400)
            return
        refused = self._reading_refusal(payload, off=True)
        if refused is not None:
            self._reject(refused)
            return
        status, discarded, reason = self._discard_long_marker(payload)
        self._send(
            json.dumps({"ok": discarded, "discarded": discarded, "reason": reason}).encode(),
            "application/json",
            status,
        )

    def _discard_long_marker(self, payload: dict[str, Any]) -> tuple[int, bool, str]:
        application = self.server.application
        probes = application.long_recovery_probes
        if not application.config.annotations_enabled or probes is None:
            return 503, False, "discard-unavailable"
        # Attribute the request before the mutation owner takes its own publication lock.
        # Its locked reread validates this immutable job/header again; never nest that lock.
        marker = reading_long_markers.load(application.config, payload["job"])
        association = marker["header"].get("publication") if marker is not None else None
        if (
            association is None
            or association["harness"] != payload["harness"]
            or association["sid"] != payload["sid"]
        ):
            return 409, False, "marker-unavailable"
        try:
            result = reading_long_recovery.discard_terminal(
                application.config,
                application.state,
                job_id=payload["job"],
                now=application.clock(),
                alive=probes[0],
                process_exists=probes[1],
                diagnostic_sink=application.diagnostic_sink,
            )
        except Exception:  # noqa: BLE001 - an unavailable probe/store never proves retirement
            return 503, False, "discard-unavailable"
        if result.retired:
            application.state.snapshot.clear()
            return 200, True, "" if result.receipt_released else "receipt-unresolved"
        retained = {
            "clock-invalid",
            "marker-unavailable",
            "marker-changed",
            "owner-current",
            "owner-unresolved",
            "accounting-unknown",
            "publication-unattributed",
            "discard-unproved",
            "retirement-unresolved",
        }
        if result.reason in retained:
            return 409, False, result.reason
        return 503, False, "discard-unavailable"

    def _reading(self) -> None:
        """Read one session against the words typed against it.

        No capability token. The precedent is the quota fetch rather than the
        event ingress: the harm is a side effect on the reader's own capacity
        rather than a forged claim about a session, and it is held by the
        same-origin and navigation refusals above. The accepted exposure -- a
        local process with no fetch metadata can spend one reading -- is in
        SECURITY.md rather than left to be discovered.

        An unknown session answers 200 with `produced: false` and never 404,
        for `_focus`'s ruling: a harness name is public and a session id is
        not, so a 404 here would be an existence oracle.
        """
        if not self._resource_admitted():
            self._refuse_resource()
            return
        application = self.server.application
        config = application.config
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
        self._reading_dispatch(payload)

    def _reading_dispatch(self, payload: dict[str, Any]) -> None:
        application = self.server.application
        refusal: int | None
        # `_reading` is the only route here and has asked this already, so no request is refused
        # by this second time.
        if not self._resource_admitted():
            self._refuse_resource()
            return
        if not reading_long_preview.valid_ingress(payload) or (
            "typed_action" in payload
            and (
                payload["typed_action"] not in ("drift", "drift again")
                # Typed actions authorize ordinary drift only, never the long-mode branch.
                or payload.get("mode") == "long"
            )
        ):
            refusal = 400
        else:
            refusal = self._reading_refusal(
                payload,
                off=payload.get("consent") in ("off", "on")
                or payload.get("ci_read") in ("off", "on"),
            )
        if refusal is not None:
            self._reject(refusal)
            return
        if payload.get("mode") == "long":
            preview = reading_long_preview.describe(application, payload["harness"], payload["sid"])
            # Adoption must finish before the preview is bound to saved intent.
            # Refuse here, before legacy Keep/adoption can mutate that intent.
            changed = "adopt" in payload or reading_long_preview.changed(payload, preview)
            if changed:
                self._send(
                    json.dumps({"ok": False, "produced": False, "reason": "plan-changed"}).encode(),
                    "application/json",
                    409,
                )
            else:
                self._long_press_row = reading_long_preview._published(  # noqa: SLF001 - cached metadata only
                    application, payload["harness"], payload["sid"]
                )[0]
                self._reading_press(payload["harness"], payload["sid"], payload)
            return
        if self._reading_setting(payload):
            return
        harness, sid = payload.get("harness"), payload.get("sid")
        if not isinstance(harness, str) or not isinstance(sid, str) or not harness or not sid:
            self._reject(400)
            return
        if "unasked_grant" in payload:
            self._unasked_grant(harness, payload)
            return
        if "typed_action" in payload:
            self._typed_press(harness, sid, payload)
        else:
            self._reading_press(harness, sid, payload)

    def _reading_setting(self, payload: dict[str, Any]) -> bool:
        """Answer the body variants that change a setting, not a reading. True when one did."""
        application = self.server.application
        if "ci_read" in payload:
            self._ci_read_setting(payload["ci_read"])
        elif payload.get("consent") == "off":
            self._pause_model_calls()
        elif payload.get("consent") == "on":
            with self.server.model_switch:
                answer = reading_policy.resume(application.config, now=application.clock())
            self._reading_permission_reply(answer, off=True)
        else:
            return False
        return True

    def _ci_read_setting(self, answer: Any) -> None:
        """The page's switch for the GitHub and GitLab read: `on` or `off`, nothing else.

        Guarded as the route is, so a lured navigation or a cross-site fetch cannot flip it. It
        writes one marker and reads nothing, and `--no-ci-read` holds it off whatever is sent.
        [DEC-30](docs/design-reading-a-session.md#dec-30-compass-may-read-a-pull-requests-ci-state-when-the-reader-presses-analyze)
        """
        config = self.server.application.config
        if answer not in ("on", "off"):
            self._reject(400)
            return
        if config.ci_read_enabled and not ci_read.set_setting(config, on=answer == "on"):
            self._reject(503)
            return
        self.server.application.state.snapshot.clear()
        self._send(
            json.dumps({"ok": True, "ci_read": ci_read.setting(config)}).encode(),
            "application/json",
        )

    def _pause_model_calls(self) -> None:
        application = self.server.application
        with reading_policy.pause_sweep(application.config):
            # Live and unasked checks have no permission epoch. Finish their
            # sweep before Resume can admit replacements on this dashboard.
            with self.server.model_switch:
                active_summaries = summary_jobs.active_jobs(application)
                answer, permission, calls = reading_policy.pause(
                    application.config, now=application.clock()
                )
                # A poll during enumeration must not reuse a pre-pause snapshot.
                application.state.snapshot.clear()
                launches: list[supervise.Launch] = list(calls)
                # And an unasked check already running (owner, 2026-10-20).
                if application.unasked_lane is not None:
                    launches.append(application.unasked_lane.stop())
                launches.extend(live_monitor.launches(application.config))
                # And a Live monitor check in flight; its reply cannot publish.
                # [DEC-26](docs/design-reading-a-session.md#amended-2026-10-23-owner-the-live-level-comes-from-a-haiku-check)  # noqa: E501
                if isinstance(application.live_leases, live_lease.Leases):
                    application.live_leases.stop_all("paused")
                else:
                    live_monitor.cancel_all(application.config, "model-calls-paused")
            launches.extend(reading_long_coordinator.stop_all(application, permission))
            launches.extend(runtime_reading_jobs.pause_all(application, permission))
            launches.extend(
                summary_jobs.stop_running(
                    application, "model-calls-paused", permission, active=active_summaries
                )
            )
            if pending := reading_policy.await_launches(launches):
                reading_policy.remember_pending(application.config, pending)
        reading_policy.await_goal_publications(calls)
        # Resume can land during a slow launch or save. A later read cannot repair a failed write.
        if answer["reason"] != "store-unavailable":
            answer = reading_policy.status(application.config, now=application.clock())
        self._reading_permission_reply(answer, off=True)

    def _unasked_grant(self, harness: str, payload: dict[str, Any]) -> None:
        """The Drift card's "Allow Codex to run unasked checks" toggle, and its revoke.

        A body variant of this route rather than a route of its own, so it is
        held by the same navigation, origin and press refusals. Only Codex takes
        a grant: the Claude Code producer runs unasked checks under the owner's
        acceptance with no grant of its own (owner, 2026-10-20). The grant binds
        to the destination the page showed, read from the lane's own route, and
        is refused while model calls are paused rather than lifting the pause.
        [DEC-18](docs/design-reading-a-session.md#amended-2026-10-20-unasked-checks-remain-reachable)
        """
        application = self.server.application
        allowed = payload["unasked_grant"]
        if not isinstance(allowed, bool):
            self._reject(400)
            return
        if application.unasked_lane is None:
            self._reject(503)
            return
        if not allowed:
            self._unasked_revoke()
            return
        route = runtime_reading_route.resolve(harness, config=application.config, unasked=True)
        reason = (
            route["reason"]
            if not route["provider"]
            else "no-grant-needed"
            if route["provider"] != runtime_reading_route.CODEX
            else "provider-changed"
            if payload.get("provider") != route["provider"]
            else "destination-changed"
            if payload.get("words_destination") != route["words_destination"]
            else "model-changed"
            if payload.get("model", route["model"]) != route["model"]
            else ""
        )
        if reason:
            # The page refreshes on this answer, and a memoized snapshot would
            # redraw the stale route it pressed against.
            application.state.snapshot.clear()
            self._send(
                self._reading_json({"ok": False, "produced": False, "reason": reason}),
                "application/json",
                409,
            )
            return
        answer = reading_policy.set_unasked_grant(
            application.config,
            True,
            now=application.clock(),
            provider=route["provider"],
            destination=route["words_destination"],
            destinations=runtime_reading_route.destinations(),
        )
        self._unasked_grant_reply(answer)

    def _unasked_revoke(self) -> None:
        """Delete the stored Codex grant whatever today's route is.

        The route and destination checks guard a grant only. A revoke that had to
        match today's route could not be made once Claude Code took the route,
        and the stored grant would take effect again the day Codex returned.
        """
        application = self.server.application
        codex = runtime_reading_route.CODEX
        destinations = runtime_reading_route.destinations()
        answer = reading_policy.set_unasked_grant(
            application.config,
            False,
            now=application.clock(),
            provider=codex,
            destination=destinations.get(codex, ""),
            destinations=destinations,
        )
        if answer["reason"] in {"", "daily-cap"} and application.unasked_lane is not None:
            application.unasked_lane.stop(codex)
        self._unasked_grant_reply(answer)

    def _unasked_grant_reply(self, answer: reading_policy.Status) -> None:
        application = self.server.application
        # The reader-requested cap is not the lane's bound, so a spent day still saves.
        accepted = answer["reason"] in {"", "daily-cap"}
        application.state.snapshot.clear()
        # Collect behind any in-flight pre-write board. The policy and revision
        # travel together from one immutable snapshot, exactly as /api/data serves
        # them; stamping the earlier `answer` with a later cursor would misorder a
        # concurrent grant. See docs/design-reader-state.md.
        revision, board = application.collect_json(show_all=False)
        self._send(
            self._reading_json(
                {
                    "ok": accepted,
                    "produced": False,
                    "reading": json.loads(board)["reading"],
                    "board_revision": runtime_snapshot.format_revision(revision),
                }
            ),
            "application/json",
            200 if accepted else 409 if answer["off"] else 503,
        )

    def _reading_cancel(self) -> None:
        """Cancel the named running analysis (DRC-4693).

        Guarded as the reading route is, by `_reading_refusal`, so a lured
        navigation, a cross-site fetch and a non-loopback peer are refused
        alike. The job id is required and must be the running job's, so a
        stale tab cannot cancel a newer press. No job, another job's id, a
        sealed job and an unknown session all answer one `409 not-running`
        body, so the route is not an existence oracle. It writes no consent
        and reserves nothing, and it never waits for the reap: the job's own
        thread does that.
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
        if refusal is not None:
            self._reject(refusal)
            return
        harness, sid, job_id = payload.get("harness"), payload.get("sid"), payload.get("job")
        if not all(isinstance(part, str) and part for part in (harness, sid, job_id)):
            self._reject(400)
            return
        key = f"{harness}:{sid}"
        running = reading_slot.published_jobs(config).get(key, {})
        cancel = (
            reading_long_coordinator.cancel
            if running.get("mode") == "long"
            else runtime_reading_jobs.cancel
        )
        accepted = cancel(self.server.application, key, str(job_id))
        self._send(
            json.dumps(
                {"ok": True, "cancelling": True}
                if accepted
                else {"ok": False, "reason": "not-running"},
                separators=(",", ":"),
            ).encode(),
            "application/json",
            202 if accepted else 409,
        )

    def _reading_permission(
        self, payload: dict[str, Any], route: runtime_reading_route.Route
    ) -> reading_policy.Status:
        """The stored answer this Analyze press rests on. Analyze never writes one.

        An `allow: true` from an older page or a local client is read as a plain
        press: writing an Allow would lift Pause model calls without Resume model
        calls and grant the unasked lane to the provider named. Only the explicit unasked
        toggle grants it (owner, 2026-10-20). While a pause is stored the answer
        carries `model-calls-paused`, so the press is refused before any charge.
        Every provider's destination is computed by the one
        `reading_route.destination` the board publishes from, so the reply's
        `providers` is the board's and the job's reservation checks the same value.
        """
        del payload
        application = self.server.application
        today = {
            **runtime_reading_route.destinations(),
            route["provider"]: route["words_destination"],
        }
        return reading_policy.status(
            application.config,
            now=application.clock(),
            provider=route["provider"],
            destinations=today,
            content=runtime_reading_route.press_content(route["harness"]),
        )

    def _reading_route(
        self, harness: str, payload: dict[str, Any]
    ) -> runtime_reading_route.Route | None:
        route, refusal = self._resolve_reading_route(harness, payload)
        if refusal is None:
            return route
        self._reading_route_refusal(route, *refusal)
        return None

    def _resolve_reading_route(
        self, harness: str, payload: dict[str, Any]
    ) -> tuple[runtime_reading_route.Route, tuple[int, str] | None]:
        """The one provider this press may reach, or None once refused.

        From the payload's harness alone, so the answer says nothing about
        whether the session exists. Every refusal comes before any consent
        write or reservation: "Allow and check" allowed the provider the page
        named, and when that is not the provider that would run, the answer
        was given about a different receiver and records nothing. The same
        holds for where tool output goes: an Allow whose disclosure named
        another destination, or none, records nothing either. And for where the
        words go (owner, 2026-10-02): an Allow binds to `words_destination`, so
        one whose disclosure named another, or none where one is named now, is
        refused before it could bind to a destination the reader never saw.
        The Claude model on every press must also match the selection the page
        drew; a stale or missing selection records no Allow and spends nothing.
        """
        route = runtime_reading_route.resolve(harness, config=self.server.application.config)
        allow = payload.get("allow") is True
        refusal = (
            (503, route["reason"])
            if not route["provider"]
            else (409, "provider-changed")
            if payload.get("provider") != route["provider"]
            else (400, PAGE_OUTDATED_REASON)
            if allow and "words_destination" not in payload
            else (409, "destination-changed")
            if allow
            and (
                payload.get("words_destination", "") != route["words_destination"]
                or (route["destination"] and payload.get("tool_output") != route["destination"])
            )
            else (409, "destination-changed")
            if route["provider"] == runtime_reading_route.CLAUDE
            and payload.get("model") != route["model"]
            else None
        )
        return route, refusal

    def _reading_route_refusal(
        self, route: runtime_reading_route.Route, code: int, reason: str
    ) -> None:
        self._send(self._route_refusal_body(route, reason), "application/json", code)

    def _route_refusal_body(self, route: runtime_reading_route.Route, reason: str) -> bytes:
        if reason == PAGE_OUTDATED_REASON:
            route = _outdated_route(route)
        return self._reading_json(
            {"ok": False, "produced": False, "reason": reason, "route": route}
        )

    def _reading_json(self, answer: dict[str, Any]) -> bytes:
        """One reading-route reply, with Keep's settlement token when this press carried one."""
        settled = self._keep_outcome
        return json.dumps(
            {**answer, "settled": settled} if settled is not None else answer,
            separators=(",", ":"),
        ).encode()

    def _reading_permission_reply(
        self,
        answer: reading_policy.Status,
        *,
        off: bool = False,
        route: runtime_reading_route.Route | None = None,
    ) -> None:
        body, code = self._permission_response(answer, off=off, route=route)
        self._send(body, "application/json", code)

    def _permission_response(
        self,
        answer: reading_policy.Status,
        *,
        off: bool = False,
        route: runtime_reading_route.Route | None = None,
    ) -> tuple[bytes, int]:
        self.server.application.state.snapshot.clear()
        reason = answer["reason"]
        code = (
            200
            if off and reason != "store-unavailable"
            else 429
            if reason == "daily-cap"
            else 503
            if reason in {"store-unavailable", "run-disabled"}
            else 403
        )
        reply: dict[str, Any] = {"ok": code == 200, "produced": False, "reading": answer}
        if route is not None:
            # The press's own route, resolved now, so a page drawn before the
            # destination moved shows the changed line over today's `To:`
            # rather than over the one it drew (regressions minor 2, ui5).
            reply["route"] = route
        return self._reading_json(reply), code
