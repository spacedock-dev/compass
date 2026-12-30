"""One press for a reading: check it, keep its words, compose the prompt and start the job."""

from __future__ import annotations

import json
import re
import time
from typing import Any

from compass_runtime import (
    analyze_capacity,
    analyze_diagnostics,
    annotation_file,
    annotation_prompts,
    annotation_records,
    annotation_words,
    board_explanations,
    ci_read,
    claude_checks,
    codex_reading,
    focused_context,
    frozen_facts,
    guarded_model,
    http_readings,
    http_server,
    lane_permission,
    live_monitor,
    message_events,
    model_runners,
    press_checks,
    reading_evidence,
    reading_ledger,
    reading_long_admission,
    reading_long_coordinator,
    reading_policy,
    reading_records,
    reading_rules,
    reading_slot,
    reading_wording,
    settings,
    supervise,
    transcript_lookup,
    transcript_words,
    typed_press,
)
from compass_runtime import annotations as annotation_store
from compass_runtime import project_context as runtime_project_context
from compass_runtime import reading as runtime_reading
from compass_runtime import reading_jobs as runtime_reading_jobs
from compass_runtime import reading_route as runtime_reading_route
from compass_runtime.redaction import rows as redaction_rows


def _latest_revision(entry: annotation_records.Annotation | None) -> int:
    """The number of an entry's latest revision, or 0 where it holds none."""
    return entry["revisions"][-1]["n"] if entry and entry["revisions"] else 0


_press_content = runtime_reading_route.press_content
_scan_of = press_checks.scan_of
_command_counts_of = press_checks.command_counts_of
_helper_counts_of = press_checks.helper_counts_of


class PressRoutes(http_server.RouteBase):
    def _typed_press(self, harness: str, sid: str, payload: dict[str, Any]) -> None:
        """A press marked as from inside a session, sent on only when the typed command backs it.

        The typed record is held before the press, so a concurrent press on it is refused, and
        given back unless a reading started: a refusal on the way (the daily cap, a pause, consent,
        a changed revision, one already running) must not use up the person's command.
        """
        uuid = self._typed_record(harness, sid, payload)
        if not uuid:
            return
        self._press_started = False
        try:
            self._reading_press(harness, sid, payload)
        finally:
            if not self._press_started:
                typed_press.release(self.server.application.config, uuid)

    def _typed_record(self, harness: str, sid: str, payload: dict[str, Any]) -> str:
        """The typed record's id when a press marked as from inside a session follows it, else "".

        Read from the transcript at press time, before Keep, adoption or any charge, so a refused
        press changes nothing. Answered when it does not. The owner's later ruling of 2026-11-06 in
        docs/design-reading-a-session.md, and `typed_press`, say why.
        """
        action = payload["typed_action"]
        if action not in typed_press.ACCEPTS:
            self._reject(400)
            return ""
        application = self.server.application
        transcript = (
            transcript_lookup.resolve_transcript(
                application.config, application.state, harness, sid
            )
            if harness in ("claude", "codex")
            else None
        )
        reason, uuid = typed_press.admit(application.config, transcript, action, harness)
        if not reason:
            return uuid
        self._send(
            json.dumps({"ok": False, "produced": False, "reason": reason}).encode(),
            "application/json",
            409,
        )
        return ""

    def _reading_press(self, harness: str, sid: str, payload: dict[str, Any]) -> None:
        """An admitted press on one session: Keep's settlement, route, permission, job."""
        self._reading_adoption_receipt = {}
        if "settle_through" in payload:
            if not self._keep(harness, sid, payload):
                return
        elif not self._press_revision_current(harness, sid, payload):
            return
        route = self._reading_route(harness, payload)
        if route is None:
            return
        if payload.get("mode") != "long" and not self._send_settings_match(payload, route):
            return
        permission = self._reading_permission(payload, route)
        if permission["reason"]:
            self._reading_permission_reply(permission, route=route)
            return
        self._reading_adoption(harness, sid, payload, route)

    def _send_settings_match(
        self, payload: dict[str, Any], route: runtime_reading_route.Route
    ) -> bool:
        token = payload.get("consent_token")
        if not isinstance(token, str) or not re.fullmatch(r"[0-9a-f]{64}", token):
            self._reading_route_refusal(route, 400, http_readings.PAGE_OUTDATED_REASON)
        elif token != route.get("consent_token"):
            self.server.application.state.snapshot.clear()
            self._reading_route_refusal(route, 409, "send-settings-changed")
        else:
            return True
        return False

    def _press_revision_current(self, harness: str, sid: str, payload: dict[str, Any]) -> bool:
        """Whether a plain press names the revision stored now, or names none (DRC-4732).

        Checked first, before the route, any Allow write, the adoption and the
        job: the analysis composes from the stored entry, so a page drawn
        against an older revision would have the model read words its reader
        never saw. Keep checks its own revision in the store write it makes.
        A press that names none is an older page's, and is read as it was.
        """
        if "expected_revision" not in payload:
            return True
        expected = payload["expected_revision"]
        if isinstance(expected, bool) or not isinstance(expected, int):
            self._reject(400)
            return False
        application = self.server.application
        # From disk under the store's lock, not this process's copy, which
        # misses a save another dashboard made since its last collection
        # (wire review F3).
        read = annotation_file.fresh(
            application.config, application.state, application.diagnostic_sink
        )
        if read.entries is None:
            self._store_unreadable(read.refusal)
            return False
        if expected == _latest_revision(annotation_file.find(read.entries, harness, sid)):
            self._press_revision = expected
            return True
        self._revision_changed()
        return False

    def _store_unreadable(self, reason: str) -> None:
        """503 for a press the annotation store could not be read for, saying why.

        Never the 200 "no annotated session by that name" a busy lock used to
        get: the session may have words that another dashboard's write is
        holding for now (`annotation_locks.FRESH_BUSY`), or the store cannot be read
        (`annotation_locks.FRESH_UNAVAILABLE`). Nothing was started or spent.
        """
        self._send(
            self._reading_json({"ok": False, "produced": False, "reason": reason}),
            "application/json",
            503,
        )

    def _revision_changed(self) -> None:
        self._send(
            self._reading_json({"ok": False, "produced": False, "reason": "revision-changed"}),
            "application/json",
            409,
        )

    def _composes_what_was_pressed(
        self, entry: annotation_records.Annotation, *, adopted: bool
    ) -> bool:
        """Whether the entry about to reach the model is the one this press was checked against.

        Read again at the job, because a save can land between the check and
        here. A plain press names its revision. A Keep names the revision it
        settled, so its own settlement must still sit on the latest revision.
        An adoption is held by `_adoption_matches` instead, since it minted
        the revision itself.
        """
        latest = _latest_revision(entry)
        if self._keep_at is not None:
            settled = entry.get("settled")
            return settled is not None and (settled["at"], settled["revision"]) == (
                self._keep_at,
                latest,
            )
        return adopted or self._press_revision is None or self._press_revision == latest

    def _keep(self, harness: str, sid: str, payload: dict[str, Any]) -> bool:
        """ "Keep my intent and analyze": settle first, and answer 422 if that is refused.

        Before the route, the permission and the job, so a press that then
        cannot start an analysis -- another provider, the budget, one already
        in flight -- has still settled, as the owner ruled for DRC-4682. Over
        an unsaved draft the adoption rides in the same store write
        (`annotations.adopt`), and the adoption later in this press is then
        only checked, never repeated. Every reply after this carries the
        store's token as `settled`.
        """
        application = self.server.application
        through = payload.get("settle_through")
        expected = payload.get("expected_revision")
        # The settlement's own stamp, so the job can tell this press's
        # settlement from one written after it (`_composes_what_was_pressed`).
        now = application.clock()
        self._keep_at = now
        outcome = (
            self._adopt_prompt(
                harness,
                sid,
                payload,
                settle_through=through,
                now=now,
                receipt=self._reading_adoption_receipt,
            )
            if "adopt" in payload
            else annotation_store.settle(
                application.config,
                application.state,
                harness,
                sid,
                through=through,
                reviewed=payload.get("reviewed"),
                now=now,
                expected_revision=expected,
                diagnostic_sink=application.diagnostic_sink,
            )
            if payload.get("reviewed")
            and isinstance(expected, int)
            and not isinstance(expected, bool)
            else annotation_words.OUTCOME_REFUSED
        )
        self._keep_outcome = outcome
        if outcome in {annotation_words.OUTCOME_STORED, annotation_words.OUTCOME_UNCHANGED}:
            # Keep survives even a later refusal, which may never start a job to refresh the board.
            application.state.snapshot.clear()
            return True
        self._send(
            self._reading_json({"ok": False, "produced": False, "adoption_refused": True}),
            "application/json",
            422,
        )
        return False

    def _reading_adoption(
        self,
        harness: str,
        sid: str,
        payload: dict[str, Any],
        route: runtime_reading_route.Route,
    ) -> None:
        if "adopt" in payload and self._keep_outcome is None:
            outcome = self._adopt_prompt(
                harness, sid, payload, receipt=self._reading_adoption_receipt
            )
            if outcome not in {annotation_words.OUTCOME_STORED, annotation_words.OUTCOME_UNCHANGED}:
                self._send(
                    json.dumps({"ok": False, "produced": False, "adoption_refused": True}).encode(),
                    "application/json",
                    422,
                )
                return
        if payload.get("mode") == "long":
            self._send_long_reading(payload)
        else:
            self._send_reading(
                harness, sid, route, adoption=payload if "adopt" in payload else None
            )

    def _send_long_reading(self, payload: dict[str, Any]) -> None:
        application = self.server.application
        row = self._long_press_row
        if row is None:
            self._send(
                self._reading_json(
                    {"ok": True, "produced": False, "reason": "no annotated session by that name"}
                ),
                "application/json",
            )
            return

        def rejected(started: reading_long_admission.Started, reason: str) -> None:
            reading_long_coordinator.finish_withheld(application, started, reason)

        admitted = reading_long_admission.admit(application, row, payload, on_rejected=rejected)
        if admitted.started is None:
            key = f"{payload['harness']}:{payload['sid']}"
            running = reading_slot.published_jobs(application.config).get(key)
            self._send(
                self._reading_json(
                    {
                        "ok": False,
                        "produced": False,
                        "reason": "in-flight" if running else admitted.reason,
                        **({"job": running} if running else {}),
                    }
                ),
                "application/json",
                409,
            )
            return
        started = admitted.started
        job, route = started.context.active.job, started.context.route
        try:
            notice = lane_permission.note(
                application.config,
                kind="reading",
                provider=route.provider,
                destination=route.destination,
                content=route.content,
                tool_output=route.tool_destination,
                now=application.clock(),
            )
        except reading_policy.RefusedError as error:
            reading_long_coordinator.finish_withheld(application, started, error.answer["reason"])
            self._reading_permission_reply(error.answer)
            return
        job.notice = notice
        published = reading_slot.published_jobs(application.config)[f"{job.harness}:{job.sid}"]
        try:
            reading_long_coordinator.launch(application, started)
        except RuntimeError:
            if notice is not None:
                lane_permission.retract(application.config, notice)
            self._send(
                self._reading_json({"ok": False, "produced": False, "reason": "no-thread"}),
                "application/json",
                503,
            )
            return
        self._press_started = True
        self._send(
            self._reading_json(
                {"ok": True, "job": published, **({"notice": notice} if notice else {})}
            ),
            "application/json",
            202,
        )

    def _send_reading(
        self,
        harness: str,
        sid: str,
        route: runtime_reading_route.Route,
        *,
        adoption: dict[str, Any] | None = None,
    ) -> None:
        """Produce, store and answer. Split for the complexity cap alone."""
        application = self.server.application
        config = application.config
        state = application.state
        _revision, body = application.collect_json(show_all=False)
        rows = [
            row
            for row in board_explanations.expand(json.loads(body))["sessions"]
            if row.get("harness") == harness and row.get("sid") == sid
        ]
        # From disk under the store's lock, the entry the job is handed: the
        # cache can miss this press's own adoption, when a collection that read
        # the store before it assigned its copy after (the a11y lens's Keep over
        # a draft), and a save another dashboard made since the check.
        read = annotation_file.fresh(config, state, application.diagnostic_sink)
        if read.entries is None:
            self._store_unreadable(read.refusal)
            return
        entry = annotation_file.find(read.entries, harness, sid)
        if (
            not rows
            or entry is None
            or rows[0].get("annotation_goal_unreadable")
            or (
                annotation_file.claude_prefix(harness, sid)
                and rows[0].get("resume_id")
                and rows[0]["resume_id"] != entry.get("claude_id")
            )
        ):
            self._send(
                self._reading_json(
                    {"ok": True, "produced": False, "reason": "no annotated session by that name"}
                ),
                "application/json",
            )
            return
        if not self._composes_what_was_pressed(entry, adopted=adoption is not None):
            self._revision_changed()
            return
        if adoption is not None and not self._adoption_matches(entry, adoption):
            self._send(
                self._reading_json({"ok": False, "produced": False, "adoption_refused": True}),
                "application/json",
                422,
            )
            return
        if self._press_withheld(rows[0], entry):
            return
        key = f"{harness}:{sid}"
        # A press outranks a Live monitor tick holding this session's slot: the tick is
        # cancelled and waited for, its spend is not refunded, and the press takes the slot.
        # This is after Analyze's own route, consent and cap checks, so a refused press never
        # costs a tick.
        # [DEC-26](docs/design-reading-a-session.md#amended-2026-10-23-owner-the-live-level-comes-from-a-haiku-check)  # noqa: E501
        job = live_monitor.start_with_priority(
            config,
            key,
            lambda: runtime_reading_jobs.start_job(
                config,
                key,
                provider=route["provider"],
                label=route["label"],
                now=application.clock(),
            ),
        )
        if job is None:
            # One in flight per session, and no retry: a second press starts
            # nothing and is handed the running job to show. A slot the unasked
            # lane holds has no job, and none is invented for it.
            running = reading_slot.published_jobs(config).get(key)
            self._send(
                self._reading_json(
                    {
                        "ok": False,
                        "produced": False,
                        "reason": "in-flight",
                        **({"job": running} if running else {}),
                    }
                ),
                "application/json",
                409,
            )
            return
        self._launch_reading(job, route, rows[0], entry)

    def _launch_reading(
        self,
        job: reading_slot.Job,
        route: runtime_reading_route.Route,
        row: dict[str, Any],
        entry: annotation_records.Annotation,
    ) -> None:
        application = self.server.application
        config = application.config
        key = f"{job.harness}:{job.sid}"
        try:
            notice = lane_permission.note(
                config,
                kind="reading",
                provider=route["provider"],
                destination=route["words_destination"],
                content=_press_content(job.harness),
                tool_output=route["destination"],
                now=application.clock(),
            )
        except reading_policy.RefusedError as exc:
            reading_slot.end_job(config, key)
            self._reading_permission_reply(exc.answer, route=route)
            return
        job.notice = notice
        # Taken before the thread starts, which may finish before this reply.
        started = reading_slot.published_jobs(config)[key]
        try:
            runtime_reading_jobs.launch(
                application, job, lambda hooks: self._compose_reading(row, entry, route, hooks)
            )
        except RuntimeError:
            # No thread to run it on; `launch` has already freed the slot, so
            # the next press can start one. Nothing was spent. A Keep press
            # has settled by now, so its reply says so rather than a bare 503.
            # Nothing was sent either, so the notice is withdrawn and the next
            # press shows it.
            if notice is not None:
                lane_permission.retract(config, notice)
            if self._keep_outcome is None:
                self._reject(503)
            else:
                self._send(
                    self._reading_json({"ok": False, "produced": False, "reason": "no-thread"}),
                    "application/json",
                    503,
                )
            return
        self._press_started = True
        self._send(
            self._reading_json(
                {"ok": True, "job": started, **({"notice": notice} if notice else {})}
            ),
            "application/json",
            202,
        )

    def _press_withheld(self, row: dict[str, Any], entry: annotation_records.Annotation) -> bool:
        """Answer a press the board already says cannot read, before any job, and say so.

        The same `reading_ledger.press_eligibility` the collection publishes as
        `reading_eligibility` and the job's own `eligibility` call reads, so the
        page, this check and the job cannot disagree (DRC-4758 slice A2). 200
        and not 202: nothing started, nothing was spent, and no attempt is
        counted. Recorded nowhere, because the published eligibility already
        says it on every collection. A recorded Allow stands, as it did when
        the job withheld this later.
        """
        application = self.server.application
        answer = reading_ledger.press_eligibility(
            row,
            entry["revisions"],
            now=application.clock(),
            settle_sec=application.config.reading_settle_sec,
            has_reading=bool(entry.get("assessment")),
        )
        reason = answer["reason"]
        if reason is None:
            return False
        self._send(
            self._reading_json(
                {
                    "ok": False,
                    "produced": False,
                    "reason": "withheld",
                    "withheld": reason,
                    "sentence": answer["sentence"],
                    "until": answer["until"],
                }
            ),
            "application/json",
        )
        return True

    def _adoption_matches(
        self, entry: annotation_records.Annotation, payload: dict[str, Any]
    ) -> bool:
        latest = entry["revisions"][-1] if entry["revisions"] else None
        saved = (self._reading_adoption_receipt or {}).get("saved_revision")
        return bool(
            latest
            and (saved is None or saved == latest["n"])
            and latest.get("goal_source") == payload.get("adopt")
            and (
                latest.get("goal_source_at") == payload.get("expected_prompt_at")
                or (saved == latest["n"] and latest.get("goal_source_digest"))
            )
            and latest["goal"]
            == redaction_rows.safe_text(
                payload.get("expected_prompt"),
                self.server.application.config.annotation_goal_cap_chars,
            )
        )

    def _compose_reading(
        self,
        row: dict[str, Any],
        entry: annotation_records.Annotation,
        route: runtime_reading_route.Route,
        hooks: runtime_reading_jobs.Hooks,
    ) -> tuple[reading_records.Assessment | None, str, bool]:
        """The model lane, with the observed record it reads.

        The route resolved before consent is the route that runs: one model,
        built here from it, and no second provider if that one is missing at
        launch or fails. A fresh press is the only retry.
        """
        # One check tally for the press: its listing and its output tails read the same build.
        with claude_checks.shared_tallies():
            application = self.server.application
            # Read at each press, so a change on the Settings screen applies to the next one.
            limits = settings.load(application.config)
            # After a context limit Claude Code reported, presses read less: no retry ran, so the
            # reader's next press is the smaller one (owner, 2026-12-01), and so is every press
            # after it until the reader changes the Prompt size limit (owner, 2026-12-02). Only on
            # the Claude route, whose CLI reported the figures.
            # docs/design-reading-a-session.md#owner-ruling-2026-12-02-the-smaller-size-lasts
            hooks.prompt_setting = analyze_diagnostics.PressSetting(
                limits.analyze_prompt_bytes, str(route.get("provider") or "")
            )
            budget, hooks.sizing = analyze_diagnostics.next_prompt_bytes(
                entry.get("prompt_sizing"), *hooks.prompt_setting
            )
            hooks.admission = analyze_capacity.Admission(
                route["provider"],
                route["model"],
                model_runners.CLAUDE_READING_SYSTEM_PROMPT
                if route["provider"] == runtime_reading_route.CLAUDE
                else "",
                requested_maximum=limits.analyze_prompt_bytes,
                config=application.config,
                destination=route["words_destination"],
            )
            budget, hooks.sizing = hooks.admission.size(budget, hooks.sizing)
            transcript = (
                runtime_project_context.focused_transcript(
                    application.config, application.state, row
                )
                or ""
            )
            if not transcript and row.get("harness") in {"claude", "pi", "omp"}:
                return None, reading_wording.WITHHELD_RECORD_UNREAD, False
            press_stamp = transcript_words.transcript_stamp(transcript)
            # The window of the revision being read, not the previous reading's: a first press has
            # no stored one, and an edited Goal has moved it.
            revisions = entry["revisions"]
            reach = (
                message_events.PressWindow(
                    reading_records.window_start(revisions[-1]),
                    press_stamp,
                    limits.analyze_record_events,
                    limits.analyze_listed_checks,
                    limits.analyze_scan_megabytes * 1024 * 1024,
                )
                if revisions and press_stamp is not None
                else None
            )
            context = focused_context._session_context(application, row, reach)  # noqa: SLF001
            # What the press read back and the project cap kept, where it read back; else the
            # tail's.
            reached = (context.get("sources") or {}).get("message_reach")
            facts = focused_context._facts_of(context)  # noqa: SLF001
            read_ci: list[dict[str, Any] | None] = []

            recovered: list[dict[str, Any]] = []

            def goal_sources() -> list[dict[str, Any]]:
                recovered[:] = focused_context._adopted_goal_sources(  # noqa: SLF001
                    application, row, transcript, revisions[-1]
                )
                return recovered

            def ci() -> dict[str, Any] | None:
                # The live switch can veto this read, never add one the press did not cover.
                if route.get("ci_read") != ci_read.SETTING_ON:
                    return None
                read_ci.append(
                    focused_context._read_ci(application, row, entry, transcript, facts, hooks)  # noqa: SLF001
                )
                return read_ci[-1]

            row = annotation_store.with_settlement(row, entry)
            settled_through = row["annotation_settled_through"]
            outcome = codex_reading.produce(
                application.config,
                row,
                entry["revisions"],
                facts,
                helper_lines=press_checks.local_helpers(
                    application.config,
                    application.state,
                    row,
                    facts,
                    reading_records.outcome_lines(revisions[-1]) if revisions else (),
                    path=transcript,
                    scan_bytes=limits.analyze_scan_megabytes * 1024 * 1024,
                ),
                # Handed over unread: `produce` runs it only once it has decided to read, so a press
                # it withholds launches no `gh` or `glab`.
                ci=ci,
                settled_through=settled_through,
                open_call_lookup=(
                    (lambda: claude_checks.claude_open_call_at(application.config, transcript))
                    if row.get("harness") == "claude" and transcript
                    else None
                ),
                record_coverage_lookup=lambda: (
                    dict(reached)
                    if reached
                    else transcript_words.transcript_tail_coverage(
                        application.config,
                        transcript,
                        expected_stamp=press_stamp,
                    )
                    if press_stamp is not None
                    else {}
                ),
                command_counts_lookup=lambda: _command_counts_of(
                    context, str(row.get("harness")), str(row.get("sid"))
                ),
                helper_counts_lookup=lambda: _helper_counts_of(
                    context, str(row.get("harness")), str(row.get("sid"))
                ),
                goal_source_lookup=goal_sources,
                person_source_lookup=(
                    (
                        lambda wanted: (
                            transcript_words.transcript_window_words(
                                application.config,
                                transcript,
                                str(row.get("harness")),
                                str(row.get("sid")),
                                wanted,
                                expected_stamp=press_stamp,
                            )
                            if press_stamp is not None
                            else []
                        )
                    )
                    if row.get("harness") in {"claude", "codex"}
                    else None
                ),
                message_source_lookup=(
                    lambda wanted, cap: transcript_words.transcript_message_words(
                        application.config,
                        transcript,
                        str(row.get("harness")),
                        str(row.get("sid")),
                        wanted,
                        max_bytes=cap,
                        expected_stamp=press_stamp,
                    )
                ),
                # The newest recorded final reply, read whole from the source version stamped
                # above, before the context read: a file that moved since is refused there.
                # Only this press carries it; the unasked lane never builds this call.
                final_source_lookup=(
                    (
                        lambda wanted: transcript_words.transcript_newest_final_words(
                            application.config,
                            transcript,
                            str(row.get("harness")),
                            str(row.get("sid")),
                            wanted,
                            expected_stamp=press_stamp,
                        )
                    )
                    if press_stamp is not None
                    and row.get("harness") in message_events.AGENT_MESSAGE_HARNESSES
                    else None
                ),
                # A record never read withholds in its own sentence, not as an
                # empty one (DRC-4689).
                record_withheld=runtime_reading.record_withheld(
                    context, str(row.get("harness")), str(row.get("sid"))
                ),
                # The one caller that reads the outcome lines: the reader pressed
                # for this reading (item 12 of the ruling
                # `reading_records.MAX_OUTCOME_LINES` cites keeps them from
                # every other).
                read_lines=True,
                # And the one that sends what the agent said: the unasked lane
                # keeps the default and sends none of it (review, 2026-10-03).
                read_agent_words=True,
                # And the one that may read a turn stop, on the harnesses the
                # ruling `reading_wording.TURN_STOP_HARNESSES` cites names; the unasked
                # lane keeps the closed default.
                admit_turn_stop=str(row.get("harness")) in reading_wording.TURN_STOP_HARNESSES,
                # The job's phases, each told where it really begins (DRC-4686).
                on_phase=hooks.phase,
                max_prompt_bytes=budget,
                on_diagnostic=hooks.capture,
                **self._reading_arguments(
                    row,
                    entry,
                    route,
                    hooks,
                    limits.analyze_scan_megabytes * 1024 * 1024,
                    transcript,
                ),
            )
            assessment = outcome[0]
            if assessment is not None:
                # A stamped scan can see a message it cannot include. Keep
                # that boundary separate from the facts the reading used.
                snapshot = (reached or {}).get("snapshot_through")
                stop = (
                    reading_ledger.observed_stop(row)
                    if assessment.get("scope") == reading_wording.SCOPE_LAST_TURN
                    else None
                )
                if (
                    snapshot
                    and snapshot <= assessment["read_at"]
                    and (not stop or snapshot <= stop[0])
                    and snapshot > (assessment.get("evidence_through") or 0)
                ):
                    assessment["snapshot_through"] = snapshot
                # With the CI checks the press read, as `produce` read them.
                harness, sid = str(row.get("harness")), str(row.get("sid"))
                read = list(facts)
                for record in read_ci:
                    read.extend(ci_read.facts(record, harness, sid))
                hooks.on_a_check = reading_rules.lines_on_a_check(assessment, read)
                # What this check read, from the facts and the history update it read them with,
                # so its level stands only while that still holds (`reading_evidence`).
                semantic = context.get("semantic")
                history = semantic.get("history") if isinstance(semantic, dict) else None
                hooks.evidence = reading_evidence.capture(
                    row,
                    facts,
                    assessment,
                    floor=annotation_prompts.direction_floor(entry, row),
                    transcript_bytes=press_stamp[2] if press_stamp is not None else None,
                    mark=history.get("mark") if isinstance(history, dict) else None,
                )
                hooks.check_level = reading_evidence.check_level(
                    row,
                    revisions[-1],
                    assessment,
                    hooks.evidence,
                    read,
                    _scan_of(context, harness, sid),
                    recovered,
                    settled_through=settled_through,
                )
            return outcome

    def _reading_arguments(
        self,
        row: dict[str, Any],
        entry: annotation_records.Annotation,
        route: runtime_reading_route.Route,
        hooks: runtime_reading_jobs.Hooks,
        scan_bytes: int | None = None,
        bound_path: str | None = None,
    ) -> dict[str, Any]:
        """Everything `produce` takes beyond the record, from the route that ran."""
        application = self.server.application
        harness, sid = str(row.get("harness")), str(row.get("sid"))
        tool_output = None
        where = route["destination"]
        if harness in runtime_reading_route.TOOL_OUTPUT_HARNESSES and not where:
            # Nothing to grant: the reading runs on the reader's words and its
            # cutoff says the checks were not sent and why (owner, Q5).
            # The shell's removals are read here too: they test the harness's own verdict against
            # the record and go to no model, so a missing grant does not blind that test.
            press = press_checks.press_checks(
                application.config,
                application.state,
                harness,
                sid,
                frozen_facts.goal_texts_of(row),
                scan_bytes,
                bound_path=bound_path,
            )
            tool_output = reading_records.ToolOutput(
                destination="",
                label=route["label"],
                removals=press.removals,
                masked_values=press.masked_values,
                masked_values_partial=press.masked_values_partial,
                quotable=press.quotable,
            )
        elif harness in runtime_reading_route.TOOL_OUTPUT_HARNESSES:
            press = press_checks.press_checks(
                application.config,
                application.state,
                harness,
                sid,
                frozen_facts.goal_texts_of(row),
                scan_bytes,
                bound_path=bound_path,
            )
            tails = runtime_reading_route.tails_for(
                route["provider"], harness, press.tails, press.tier3_calls
            )
            tool_output = reading_records.ToolOutput(
                destination=where,
                label=route["label"],
                tails=tails,
                changed_after=press.changed_after,
                read_incomplete=press.read_incomplete,
                passes_and_writes=press.passes_and_writes,
                removals=press.removals,
                masked_values=press.masked_values,
                masked_values_partial=press.masked_values_partial,
                quotable=press.quotable,
            )
        return {
            "tool_output": tool_output,
            "now": application.clock(),
            # A discard record has no revisions, which is also what a session
            # nobody typed against has. `produce` is handed revisions and
            # cannot tell them apart, so the caller that holds the entry says
            # which (DRC-4565).
            "discarded": annotation_records.is_discarded(entry),
            # A stamp: what read it and when, from the route that ran. It once
            # carried a policy sentence, rendered where the design says a
            # stamp names the model and the moment. The policy belongs in the
            # route's disclosure above the button, seen BEFORE pressing.
            "stamp_text": (
                f"{route['model']} · read at "
                f"{time.strftime('%H:%M', time.localtime(application.clock()))}"
            ),
            "model": guarded_model.GuardedModel(
                application.config,
                runtime_reading.ClaudeReadingModel(
                    application.config,
                    runner=model_runners.CheckedRunner.for_launch(supervise.run, hooks.launch),
                    on_spawn=hooks.spawned,
                    analyze=True,
                )
                if route["provider"] == runtime_reading_route.CLAUDE
                else runtime_reading.CodexReadingModel(
                    application.config,
                    runner=model_runners.CheckedRunner.for_launch(supervise.run, hooks.launch),
                    on_spawn=hooks.spawned,
                ),
                application.clock,
                provider=route["provider"],
                destination=route["words_destination"],
                # The resolver the route came from, asked again at the
                # reservation, so the job checks today's value as the board does.
                resolve_destination=lambda: runtime_reading_route.destination(route["provider"]),
                on_reserved=hooks.reserved,
                before_reserve=hooks.before_reserve,
                cancelled=hooks.cancelled,
                content=_press_content(route["harness"]),
                admit_prompt=hooks.admission,
            ),
        }
