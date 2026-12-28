"""Reading the board: its data, sessions, records, one project's context and the live stream."""

from __future__ import annotations

import contextlib
import json
from functools import partial
from typing import Any
from urllib.parse import ParseResult, parse_qs

import compass_runtime.plan.publish as plan_publish
from compass_runtime import (
    annotation_file,
    annotation_prompts,
    board_explanations,
    claude_checks,
    codex_holds,
    dismissals,
    entry_numbers,
    focused_context,
    http_server,
    message_events,
    paseo,
    reading_policy,
    reading_records,
    record_pages,
    row_progress,
    semantic_facts,
    session_outline,
    summary_jobs,
    summary_store,
    terminal_sessions,
    transcript_lookup,
)
from compass_runtime import observer as runtime_observer
from compass_runtime import project_context as runtime_project_context
from compass_runtime import snapshot as runtime_snapshot
from compass_runtime import stream as runtime_stream
from compass_runtime.collectors import codex


def _without_file_names(body: bytes) -> bytes:
    """The board without the names of uncommitted files, which stay on this computer."""
    if b'"checkout_files"' not in body:
        return body
    board = json.loads(body)
    board.pop("checkout_files", None)
    # ASCII-escaped, as `collect_json` writes it: a title can hold a lone surrogate.
    return json.dumps(board, separators=(",", ":")).encode()


class BoardRoutes(http_server.RouteBase):
    def _plan_get(self) -> None:
        if not self._loopback_read_ok():
            self.send_error(403)
            return
        application = self.server.application
        if not application.config.plan_enabled:
            application.state.plan_trackers.invalidate()
            self.send_error(404)
            return
        payload = plan_publish.payload(
            application.config,
            application.state,
            clock=application.clock,
            monotonic=application.monotonic,
        )
        self._send(json.dumps(payload).encode(), "application/json")

    def _project_context(self, url: ParseResult) -> None:
        """Read the observer and timestamped event sources for one project."""
        if not self._local_ok():
            self.send_error(403)
            return
        project = parse_qs(url.query).get("project", [""])[0]
        application = self.server.application
        if not project or len(project) > application.config.ask_project_cap_chars:
            self.send_error(400, "a bounded project label is required")
            return
        focus_raw = parse_qs(url.query).get("session", [""])[0]
        focus: tuple[str, str] | None = None
        if focus_raw:
            harness, separator, sid = focus_raw.partition(":")
            if (
                not separator
                or not harness
                or not sid
                or len(focus_raw) > application.config.ask_project_cap_chars
            ):
                self.send_error(400, "a bounded harness:session identity is required")
                return
            focus = (harness, sid)
        refresh = parse_qs(url.query).get("refresh", ["0"])[0] == "1"
        if refresh and focus is None:
            self.send_error(400, "observer refresh requires an exact focused session")
            return
        requested = (
            refresh
            and parse_qs(url.query).get("observer_model") == ["1"]
            and not self._is_document_navigation()
            and self._reader_resource_ok()
            and application.config.observer_model_enabled
            and not application.config.model_calls_disabled
        )
        try:
            with (
                (
                    reading_policy.goal_call(application.config)
                    if requested
                    else contextlib.nullcontext()
                ) as call,
                session_outline.watch(application.state, focus) as ticket,
            ):
                body = self._project_response(url, project, focus, refresh, ticket, call)
        except reading_policy.GoalStoppedError as exc:
            self._goal_stopped(exc.reason)
            return
        self._send(body, "application/json")

    def _project_response(
        self,
        url: ParseResult,
        project: str,
        focus: tuple[str, str] | None,
        refresh: bool,
        ticket: session_outline.Ticket | None,
        goal_call: reading_policy.GoalCall | None,
    ) -> bytes:
        application = self.server.application
        consent = False
        if goal_call is not None:
            goal_call.kind = "summary"
            permission = reading_policy.status(application.config, now=application.clock())
            if permission["reason"] == "store-unavailable":
                raise reading_policy.GoalStoppedError("store-unavailable")
            seen = parse_qs(url.query, keep_blank_values=True).get("pause_id", ["0"])
            if permission["off"] or seen != [permission.get("pause_id", "0")]:
                raise reading_policy.GoalStoppedError
            consent = permission["consent"]
        _revision, body = application.collect_json(show_all=False)
        collected = board_explanations.expand(json.loads(body))
        result = focused_context.assemble_project_drift(
            application,
            collected,
            project,
            focus,
            self.server.record_cursor_key,
            refresh=refresh,
            model_consent=consent,
            goal_call=goal_call,
        )
        if focus is not None:
            matching = [
                row
                for row in collected["sessions"]
                if (row.get("harness"), row.get("sid")) == focus
                and project
                in {
                    str(row.get("project_key") or row.get("project") or ""),
                    str(row.get("project") or ""),
                }
            ]
            outline, plan = (
                session_outline.for_session_with_plan(
                    application.config,
                    application.state,
                    *focus,
                    stopping=getattr(self.server, "stopping", None),
                    ended=bool(matching[0].get("ended_at")),
                    ticket=ticket,
                )
                if len(matching) == 1
                else (
                    session_outline.unmatched(
                        application.config, *runtime_project_context.masked_focus(focus)
                    ),
                    None,
                )
            )
            summary: dict[str, Any] = (
                summary_store.for_session(application.config, application.state, *focus)
                if len(matching) == 1
                else {
                    "state": "unavailable",
                    "exists": False,
                    "reason": "session_not_matched",
                    "job": None,
                }
            )
            summary["plan"] = plan if summary["state"] == "absent" else None
            summary["job"] = (
                summary_jobs.published(application, *focus) if len(matching) == 1 else None
            )
            result = {
                **result,
                "sources": {
                    **result.get("sources", {}),
                    "outline": outline,
                    "summary": summary,
                },
            }
            if parse_qs(url.query).get("prompts", ["0"])[0] == "1":
                result = focused_context._with_prompt_choices(  # noqa: SLF001
                    application, result, collected["sessions"], focus, project
                )
        # The page shows titles; a reader message whole is for a reading only.
        result = message_events.for_page(result)
        return json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode()

    def _session_record(self, url: ParseResult) -> None:
        """A reader-requested backward page, under the project context's guards."""
        if not self._local_ok():
            self.send_error(403)
            return
        query = parse_qs(url.query, keep_blank_values=True)
        application = self.server.application
        project = query.get("project", [""])[0]
        focus = query.get("session", [""])[0]
        harness, separator, sid = focus.partition(":")
        cap = application.config.ask_project_cap_chars
        if (
            not project
            or len(project) > cap
            or not separator
            or not harness
            or not sid
            or len(focus) > cap
        ):
            self.send_error(400, "a bounded project and harness:session identity are required")
            return
        try:
            limit = record_pages.page_limit(query.get("limit", [str(record_pages.PAGE_SIZE)])[0])
        except ValueError:
            self.send_error(400, "limit must be an integer")
            return
        _revision, body = application.collect_json(show_all=False)
        rows = board_explanations.expand(json.loads(body))["sessions"]
        matching = [
            row
            for row in rows
            if row.get("harness") == harness
            and row.get("sid") == sid
            and project
            in {
                str(row.get("project_key") or row.get("project") or ""),
                str(row.get("project") or ""),
            }
        ]
        if len(matching) != 1:
            harness, sid = runtime_project_context.masked_focus((harness, sid))
        result = focused_context._record_page(  # noqa: SLF001
            application,
            matching,
            harness,
            sid,
            cursor_key=self.server.record_cursor_key,
            limit=limit,
            before=query.get("before", [None])[0],
        )
        result = message_events.for_page(result)
        self._send(
            json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode(),
            "application/json",
        )

    def _sessions(self, _url: ParseResult) -> None:
        if not self._loopback_resource_ok() or self._is_document_navigation():
            self.send_error(403)
            return
        _, body = self.server.application.collect_json(show_all=False)
        answer = terminal_sessions.list_payload(board_explanations.expand(json.loads(body)))
        self._send(
            json.dumps(
                message_events.for_page(answer), ensure_ascii=False, separators=(",", ":")
            ).encode(),
            "application/json",
        )

    def _live_monitor_state(self, url: ParseResult) -> None:
        """Read one lease without collecting history or renewing any holder."""
        if not self._reader_resource_ok() or self._is_document_navigation():
            self.send_error(403)
            return
        query = parse_qs(url.query)
        harness, sid = query.get("harness", [""])[0], query.get("sid", [""])[0]
        if (
            harness != "claude"
            or not sid
            or len(f"{harness}:{sid}") > self.server.application.config.ask_project_cap_chars
        ):
            self.send_error(400)
            return
        leases = self.server.application.live_leases
        state = (
            leases.terminal_state(harness, sid)
            if leases is not None
            else {
                "on": False,
                "terminal": False,
                "notice_due": False,
                "disclosure": None,
                "last_end": None,
            }
        )
        self._send(json.dumps({"state": state}, separators=(",", ":")).encode(), "application/json")

    def _paseo(self, url: ParseResult) -> None:
        if self._is_document_navigation() or not self._reader_resource_ok():
            self._reject(403)
            return
        batch = url.path == "/api/paseo/checks"
        pairs = paseo.request(url.query, batch=batch)
        if not pairs:
            status, answer = 400, {"reason": "invalid-request"}
        elif batch:
            status, answer = 200, paseo.checks(self.server.application, pairs)
        else:
            status, answer = self._paseo_panel(pairs[0])
        body = {"contract_version": paseo.CONTRACT_VERSION, **answer}
        self._send(
            json.dumps(message_events.for_page(body), separators=(",", ":")).encode(),
            "application/json",
            status,
        )

    def _paseo_panel(self, pair: paseo.Pair) -> tuple[int, dict[str, Any]]:
        app = self.server.application
        _, body = app.collect_json(show_all=False, passive=True)
        board = board_explanations.expand(json.loads(body))
        found = paseo.matches(app, board, [pair])
        if pair not in found:
            return 404, {"reason": "not-found"}
        row = found[pair]
        if row is None:
            return 409, {"reason": "ambiguous"}
        # The focused pass resolves the short key several times. Fence all of
        # those reads, including the lease and the final record page, with the
        # collector's native file. Both harnesses append during a focused read.
        owner = row_progress.identity(row)

        def current() -> row_progress.Transcript | None:
            path = transcript_lookup.resolve_transcript(app.config, app.state, *owner)
            return row_progress.current_transcript(app.state, owner, path) if path else None

        proof = body.owners.get(owner[1]) if isinstance(body, codex.Board) else None

        seen = current()
        if owner[0] == "codex" and not paseo.codex_owner(app, seen, owner[1], proof):
            return 409, {"reason": "changed"}
        if owner[0] == "claude":
            paths = app.state.claude_transcript_owners
            if paths is not None and (
                (seen and (not row.get("resume_id") or paths.get(owner[1]) != seen.path))
                or (not seen and row.get("resume_id"))
            ):
                return 409, {"reason": "ambiguous"}

        def keep_badges() -> None:
            app.collect_json(show_all=False, passive=True)

        page: dict[str, Any] = {}
        context = focused_context.assemble_project_drift(
            app,
            board,
            str(row.get("project_key") or row.get("project") or ""),
            row_progress.identity(row),
            self.server.record_cursor_key,
            panel_page=page,
            # Badges can prove a newly discovered memo against these same bytes.
            # If an older published proof no longer holds, replace it passively.
            on_progress_change=keep_badges,
        )
        answer = paseo.panel(app, board, row, context, page, seen)
        after = current()
        if (owner[0] == "codex" and not paseo.codex_owner(app, after, owner[1], proof)) or (
            seen
            and (
                not after
                or (seen.device, seen.inode) != (after.device, after.inode)
                or after.size < seen.size
            )
        ):
            return 409, {"reason": "changed"}
        return (
            (409, {"reason": "ambiguous"})
            if after and (not seen or after.path != seen.path)
            else (200, answer)
        )

    def _session(self, url: ParseResult) -> None:
        if not self._loopback_resource_ok() or self._is_document_navigation():
            self.send_error(403)
            return
        query = parse_qs(url.query)
        harness = query.get("harness", [""])[0]
        sid = query.get("sid", [""])[0]
        if not harness or not sid:
            self.send_error(400, "harness and sid are required")
            return
        application = self.server.application
        collect = application.collect_json
        if harness == "codex":
            scan = codex.RolloutScan()
            annotation_file.refresh(application.config, application.state, codex_scan=scan)
            collect = partial(collect, codex_scan=scan)
        # Keep board history on the server; a terminal needs only its session's row.
        answer: dict[str, Any]
        for show_all in (False, True):
            _, body = collect(show_all=show_all)
            collection = board_explanations.expand(json.loads(body))
            rows = [
                row
                for row in collection["sessions"]
                if row.get("harness") == harness and terminal_sessions.names(row, sid)
            ]
            if not rows:
                continue
            if len(rows) != 1:
                status, answer = 409, {"reason": "ambiguous"}
                break
            row = rows[0]
            status = 200
            focused_goal = collection.get("annotate") is True and query.get("latest_prompt") == [
                "1"
            ]
            if focused_goal and harness == "codex":
                row = self._terminal_goal_row(row)
            answer = {
                "session": row,
                **{
                    key: collection[key]
                    for key in (
                        "generated",
                        "annotate",
                        "annotate_unreadable",
                        "annotate_cap",
                        "annotate_goal_cap",
                    )
                    if key in collection
                },
            }
            if focused_goal:
                latest = focused_context._latest_prompt_offer(self.server.application, row)  # noqa: SLF001
                if latest is not None:
                    answer["latest_prompt"] = latest
            break
        else:
            status, answer = 404, {"reason": "not-found"}
        self._send(
            json.dumps(
                message_events.for_page(answer), ensure_ascii=False, separators=(",", ":")
            ).encode(),
            "application/json",
            code=status,
        )

    def _terminal_goal_row(self, row: dict[str, Any]) -> dict[str, Any]:
        """An opening draft needs the same unique native source as its Save."""
        if (
            row.get("annotation_goal")
            or annotation_prompts.prompt_candidate(row, reading_records.SESSION_GOAL)[1] is not None
            or annotation_prompts.prompt_candidate(row, "first-prompt")[1] is None
        ):
            return row
        first = codex_holds.prompt_reference(row, "first-prompt")
        if first is None:
            return row
        sid = str(row["sid"])
        refs = [codex_holds.fact_reference(fact, sid) for fact in self._codex_native_facts(sid)]
        if refs.count(first) == 1:
            return row
        native = {
            field: None
            if codex_holds.prompt_reference(row, source) == first
            else codex_holds.prompt_reference(row, source)
            for source, field in codex_holds.SOURCE_FIELDS.items()
        }
        return {**row, codex_holds.NATIVE_FIELDS: native}

    def _summary_get(self, url: ParseResult) -> None:
        if not self._reader_resource_ok() or self._is_document_navigation():
            self.send_error(403)
            return
        query = parse_qs(url.query)
        identity = {key: query.get(key, [""])[0] for key in ("harness", "sid")}
        if not self._summary_identity(identity):
            self.send_error(400)
            return
        harness, sid = identity["harness"], identity["sid"]
        row = self._published_row(harness, sid)
        if row is None:
            self._summary_reply(404, {"reason": "session-unavailable-or-ambiguous"})
            return
        application = self.server.application
        summary = summary_store.for_session(application.config, application.state, harness, sid)
        summary["job"] = summary_jobs.published(application, harness, sid)
        answer = {
            "session": row,
            "summary": summary,
            "summaries": summary_jobs.board(application.config, now=application.clock()),
            "citation_labels": self._summary_labels(summary, harness, sid),
        }
        self._summary_reply(200, message_events.for_page(answer))

    def _summary_labels(self, summary: dict[str, Any], harness: str, sid: str) -> dict[str, str]:
        cites = set((summary.get("lede") or {}).get("cites", []))
        for block in summary.get("blocks", []):
            for phase in block.get("phases", []):
                for bullet in phase.get("bullets", []):
                    cites.update(bullet.get("cites", []))
        if not cites:
            return {}
        application = self.server.application
        config, state = application.config, application.state
        path = transcript_lookup.resolve_transcript(config, state, harness, sid)
        index = entry_numbers.message_index(config, state, path, harness, sid) if path else None
        if index is None:
            return {}
        labels = {fact: str(n) for fact in cites if (n := index.ordinal(fact)) is not None}
        if path and harness == "claude" and cites - labels.keys():
            reports, _scan = claude_checks.claude_tool_reports(
                config, path, sid, index_provider=lambda: index
            )
            for report in reports:
                fact = semantic_facts._semantic_fact_from_event(  # noqa: SLF001 - page identity
                    report, report["kind"], "tool_report", ""
                )
                if fact["fact_id"] in cites and type(report.get("ordinal")) is int:
                    label = str(report["ordinal"])
                    if type(report.get("ordinal_sub")) is int:
                        label += "." + str(report["ordinal_sub"])
                    labels[fact["fact_id"]] = label
        return labels

    def _data(self, url: ParseResult) -> None:
        query = parse_qs(url.query)
        show_all = query.get("all", ["0"])[0] == "1"
        # `usage=1` is the page's consent to the quota fetch riding along
        # on its poll: the page sends it only with the feature switched on
        # and the first-run disclosure already answered. The fetch is a
        # background side effect behind its own floor and in-flight gates;
        # this request is answered from whatever is already cached. A bare
        # request without the parameter never triggers network traffic.
        #
        # Never on a document navigation, and that is a security check rather
        # than a tidy-up. `_local_ok` deliberately forgives a cross-site
        # navigation because the initiating page cannot READ a cross-origin
        # document, so serving one exfiltrates nothing. A side effect is the
        # case that reasoning does not cover: an attacker page that gets the
        # browser to open `http://127.0.0.1:4553/api/data?usage=1` in a tab
        # reads nothing back and still makes Compass read a harness
        # credential out of the Keychain and send it to the vendor, with the
        # disclosure never shown. The page's own poll goes through `fetch`, so
        # it reports `Sec-Fetch-Dest: empty` and is unaffected, and a `curl`
        # caller sends no fetch metadata at all. The body is still served on
        # the navigation; only the side effect is refused.
        if query.get("usage", ["0"])[0] == "1" and not self._is_document_navigation():
            self.server.application.request_usage_fetch()
        revision, body = self.server.application.collect_json(show_all=show_all)
        if not self._direct_loopback():
            body = _without_file_names(body)
        # The cursor rides in a header rather than the body, so the
        # documented JSON contract and every curl caller stay untouched.
        self._send(
            body,
            "application/json",
            headers={"X-Compass-Revision": runtime_snapshot.format_revision(revision)},
        )

    def _observe(self, url: ParseResult) -> None:
        """Trigger the observer analyzer on demand and return the sidecar JSON.

        A thin trigger, not a polling endpoint: read the transcript + entity
        dir, derive goal + stage + block, write the sidecar, return the JSON.
        The operator triggers it by clicking "observe" on a session card.
        Strictly same-origin: the route answers only loopback requests.
        """
        # Unlike a read, this GET writes. An old browser's cross-site image carries neither
        # Origin nor fetch metadata; a same-origin fetch must identify itself here.
        if not self._loopback_read_ok() or not (
            self.headers.get("Origin")
            or (self.headers.get("Sec-Fetch-Site") or "").lower() == "same-origin"
        ):
            self.send_error(403)
            return
        query = parse_qs(url.query)
        harness = query.get("harness", [""])[0]
        sid = query.get("sid", [""])[0]
        if not harness or not sid:
            self.send_error(400, "harness and sid are required")
            return
        application = self.server.application
        config = application.config
        state = application.state
        transcript_path = transcript_lookup.resolve_transcript(config, state, harness, sid)
        if transcript_path is None:
            self.send_error(404, "session transcript not found")
            return
        # The same clock and window the collection runs on, so the observer's
        # freshness gate and a strip's agree about what is in flight.
        now = application.clock()
        result = runtime_observer.analyze(
            config,
            state,
            transcript_path,
            now=now,
            window_sec=config.window_hours * 3600,
        )
        if not runtime_observer.publish_sidecar(
            config, harness, sid, {**result, "observed_at": now}
        ):
            # Refused, not fallen back: the names reached the transcript resolver
            # so they are shaped ids, and there is no second place a sidecar goes.
            # A failed write reads the same here, so the message names the
            # outcome rather than one of its two causes.
            self.send_error(400, "the observation could not be recorded")
            return
        self._send(json.dumps(result).encode(), "application/json")

    def _overlays(self) -> None:
        """The live overlay ledger, for diagnosing a row the reducer produced.

        Strictly same-origin, unlike `/api/data`: nothing renders this, so
        `do_GET`'s navigation relaxation has no reason to reach it.

        503 rather than 404 with no coordinator, because under `--no-events` the
        route exists and the ledger does not, and a 404 would read as a build too
        old to have the route.

        Disputes ride along rather than getting a route of their own: they are
        read against the ledger that produced them, and two requests to compare
        them would be two instants.
        """
        if not self._local_ok():
            self.send_error(403)
            return
        observation = self.server.observation
        if observation is None:
            self.send_error(503, "no event coordinator on this server")
            return
        report = observation.ledger_report()
        state = self.server.application.state
        with state.dispute_lock:
            report["dispute_total"] = state.dispute_total
            # Copied, not referenced: an open episode's record is updated in
            # place under that lock, and serializing the live dict outside it
            # could publish a fresh `repeats` beside a stale `last_seen_at`.
            # Shallow is enough; the nested values are written once.
            report["disputes"] = [dict(record) for record in state.disputes]
        self._send(json.dumps(report).encode(), "application/json")

    def _stream(self) -> None:
        """The SSE revision stream.

        Strictly same-origin. `do_GET` relaxes its check for document
        navigations so a link to the dashboard works, and a long-lived data
        stream is not a document navigation, so re-checking here with the
        strict form is what keeps that relaxation off this route. A FRAME
        navigation is refused on top of that: it holds a socket the browser
        will not then give the real board. See `_is_frame_navigation`.
        """
        if not self._local_ok() or self._is_frame_navigation():
            self.send_error(403)
            return
        application = self.server.application
        state = application.state
        client = state.streams.register(limit=application.config.stream_max_clients)
        if client is None:
            # A refusal, not a queue: every stream costs a thread and a socket
            # for as long as it lives.
            self.send_error(503)
            return
        try:
            self._stream_forever(client)
        finally:
            state.streams.release(client)

    def _stream_forever(self, client: runtime_stream.StreamClient) -> None:
        application = self.server.application
        config = application.config
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        with contextlib.suppress(OSError):
            # A peer that stops reading must not pin this thread forever. The
            # unbounded default is the real risk here, not server_close.
            self.connection.settimeout(config.stream_write_timeout_sec)
        current = application.state.snapshot.current((config.window_hours, False))
        if current is not None and not self._emit(current[0]):
            return
        while True:
            revision = client.wait(timeout=config.stream_heartbeat_sec)
            # Checked after the wait, not in the loop condition: close() lands
            # while this thread is asleep, which is the whole point of it, and a
            # `while not client.closed` header reads to the type checker as a
            # value that cannot change inside the body.
            if client.closed:
                return
            if revision is None:
                if not self._write_raw(b": keepalive\n\n"):
                    return
                continue
            if not self._emit(revision):
                return

    def _emit(self, revision: runtime_snapshot.Revision) -> bool:
        rendered = runtime_snapshot.format_revision(revision)
        return self._write_raw(f"id: {rendered}\nevent: revision\ndata: {rendered}\n\n".encode())

    def _write_raw(self, payload: bytes) -> bool:
        """Write and flush, reporting whether the peer is still there.

        No lock is held here. A blocked write must never be able to stall a
        publisher or a collection.
        """
        try:
            self.wfile.write(payload)
            self.wfile.flush()
        except (OSError, ValueError):
            return False
        return True

    def _cleared(self) -> None:
        """The sessions marked handled: two identifiers and a timestamp each.

        Strictly same-origin, like `/api/overlays`: nothing navigates here, so
        `do_GET`'s navigation relaxation has no reason to reach it.

        A route of its own rather than a variant of `/api/data`. Publishing the
        cleared rows back into `sessions` behind a query flag would put them in
        front of every consumer that derives a total from that array — the tab
        title, the gate queue, calm's idle clip — and each would need to know
        which request it was answering. This answers a different question, so it
        is a different response.
        """
        if not self._local_ok():
            self.send_error(403)
            return
        application = self.server.application
        if not application.config.dismissals_enabled:
            self.send_error(503, "dismissals are disabled on this server")
            return
        entries = dismissals.active(application.config, application.state)
        self._send(
            json.dumps({"cleared": dismissals.rows(entries)}, separators=(",", ":")).encode(),
            "application/json",
        )
