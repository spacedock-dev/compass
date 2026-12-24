"""The person's goal and words for a session: annotations, directions and corrections."""

from __future__ import annotations

import functools
import hashlib
import hmac
import json
import os
import re
from typing import TYPE_CHECKING, Any

from compass_runtime import (
    annotation_discard,
    annotation_file,
    annotation_prompts,
    annotation_records,
    annotation_view,
    annotation_words,
    board_explanations,
    codex_goal_sources,
    codex_holds,
    copied_corrections,
    correction,
    departures,
    dismissals,
    focused_context,
    focused_reading,
    goal_find,
    harness_prompts,
    http_server,
    message_events,
    paseo,
    press_checks,
    reading_goal_proof,
    reading_ledger,
    reading_long_coordinator,
    reading_records,
    records,
    summary_jobs,
    transcript_lookup,
    transcript_words,
)
from compass_runtime import annotations as annotation_store
from compass_runtime import config as runtime_config
from compass_runtime import reading_route as runtime_reading_route
from compass_runtime.collectors import codex

if TYPE_CHECKING:
    from collections.abc import Mapping

    from compass_runtime.aggregate import Application


def _annotation_body_refused(payload: dict[str, Any]) -> bool:
    """Whether an annotate body carries a field of the wrong shape, which answers 400.

    The text fields are strings or absent: `rows.safe_text` does
    `str(value or "")`, so a dict would publish its repr. The outcome lines are
    a list of strings and nothing else, because a line sent as an object would
    be a client naming its own source, which only the server may do
    (`annotations._sourced`). `origins` names the stored position each posted
    line came from, so two lines sharing text keep their own entries; the
    store checks the text, so a position can keep a source and never claim one.
    """
    goal, output = payload.get("goal"), payload.get("output")
    lines, expected = payload.get("lines"), payload.get("expected_revision")
    origins, replace = payload.get("origins"), payload.get("replace")
    # `add_direction` names the fact and `text` is the reader's review of it;
    # the server, not the body, makes the line an entry line.
    texts = (
        goal,
        output,
        payload.get("expected_resume_id"),
        payload.get("add_direction"),
        payload.get("text"),
    )
    # Not accurate is a bool naming the reading it marks by its time
    # (`annotations.mark_not_accurate` checks it against the reading it holds).
    marked, read_at = payload.get("not_accurate"), payload.get("read_at")
    return (
        (
            "group" in payload
            and (
                annotation_records.group_text(payload["group"]) is None
                or any(
                    key in payload
                    for key in ("clear", "adopt", "add_direction", "not_accurate", "settle_through")
                )
            )
        )
        or any(value is not None and not isinstance(value, str) for value in texts)
        or (
            "not_accurate" in payload
            and (
                not isinstance(marked, bool)
                or isinstance(read_at, bool)
                or not isinstance(read_at, (int, float))
            )
        )
        or (
            replace is not None
            and (isinstance(replace, bool) or not isinstance(replace, int) or replace < 0)
        )
        # Read from now is a switch the reader pressed, so it is a bool or absent.
        or not isinstance(payload.get("read_from_now", False), bool)
        or (
            lines is not None
            and (not isinstance(lines, list) or not all(isinstance(line, str) for line in lines))
        )
        or (expected is not None and (isinstance(expected, bool) or not isinstance(expected, int)))
        or (
            origins is not None
            and (
                not isinstance(origins, list)
                or not isinstance(lines, list)
                or len(origins) != len(lines)
                or not all(
                    item is None
                    or (isinstance(item, int) and not isinstance(item, bool) and item >= 0)
                    for item in origins
                )
            )
        )
    )


def _withdraw_raises(application: Application, outcome: str, harness: str, sid: str) -> bool:
    """Take the cleared words out of the departure store as well.

    A withdrawal is one act over two stores. A departure quotes the cleared
    clause and carries a model's paragraph about it, and `/api/annotations`
    serves both for sessions that have left the board, so clearing the
    annotation alone left the words readable there: measured, a goal cleared and
    replaced served the old clause verbatim. `departures.withdraw` blanks them
    and keeps the row, because the row is what bounds the lane's spend.

    Only after a clear that landed. A refused or unwritable clear left the words
    in the annotation store, and taking the raises out beneath them would leave
    the two stores disagreeing about whether the withdrawal happened.

    Returns whether the quotations are where the reply is about to say they
    are. `persisted` and `outcome` stay about the annotation store, which is
    what the reader typed into, so this is a second answer and not a
    correction to the first: the entry is gone whatever this says. It used to
    be discarded, and the board then printed "nothing raised against those
    words quotes them any more" over rows it was redrawing with those words in
    them -- `departures.withdraw` answers False on a store it could not write,
    and `unasked.published` goes on serving every row it did not blank.
    """
    if outcome != annotation_words.OUTCOME_STORED:
        # Nothing was owed, so nothing is out of step. The caller's other
        # tokens already say the clear did not land.
        return True
    return departures.withdraw(
        application.config, harness, sid, diagnostic_sink=application.diagnostic_sink
    )


# One sentence per refusal a direction lookup gives, for pages that predate its token.
_DIRECTION_WHY = {
    "out_of_reach": "Compass's search stopped before reaching that direction "
    "in the session's record. Nothing was opened.",
    "changed": "The session wrote to its record while Compass was reading it. "
    "Nothing was opened. Press again.",
    "not_found": "Compass could not find that later direction "
    "in the session's current record. Nothing was opened.",
}
_request_sources = focused_reading.request_sources


class IntentRoutes(http_server.RouteBase):
    def _annotations(self) -> None:
        """Every session the reader has typed words against, including departed ones.

        Strictly same-origin, like `/api/cleared`: nothing navigates here.

        A route of its own for `_cleared`'s reason, and for one more. The Intent
        log is a top-level view, so it has no project key to hand
        `/api/project-context`, which is the fact that settled a question the
        plan left open between those two shapes. Folding the rows into
        `/api/data` would also put up to 256 sessions of the reader's own prose
        on a body polled every few seconds; here the words leave the server when
        someone opens the log.

        The store's rows and only the store's. Session history keeps a copy of
        the goal and each outcome line for fourteen days, and reading the log out of that
        instead would resurrect words a reader withdrew: `annotation_discard.clear`
        removes the entry because clearing the field is withdrawing the request,
        while a history observation already appended is never retro-deleted.
        """
        if not self._local_ok():
            self.send_error(403)
            return
        application = self.server.application
        if not application.config.annotations_enabled:
            self.send_error(503, "annotations are disabled on this server")
            return
        # The visible list omits exactly the notes that can return after a collision.
        stored = annotation_file.refresh(application.config, application.state)
        if any(e["harness"] == "codex" for e in stored):
            application.collect_json(show_all=True, passive=True)
        entries = annotation_file.active(application.config, application.state)
        # Read once for the whole response, and served here rather than on the
        # polled payload for the reason this route exists at all: the payload
        # only carries sessions still on the board, and the rows this route is
        # for have left it. Reading both in one pass also keeps a row and its
        # raises consistent with each other.
        raised = departures.load(application.config)
        now = application.clock()
        rows = [
            {
                "harness": entry["harness"],
                "sid": entry["sid"],
                **annotation_view.published(
                    entry,
                    binding_why=(
                        annotation_records.BINDING_BY_PREFIX
                        if "claude_id" not in entry
                        and len(entry["sid"]) <= annotation_words.DISPLAY_ID_FLOOR
                        else annotation_words.BINDING_EXACT
                    ),
                ),
                # What was raised against these words, and — where nothing was
                # — which of the four reasons. `departures` owns both, so the
                # log cannot word a spent cap differently from the session page.
                #
                # `has_words` per entry and never a hard-coded True, even
                # though this route iterates annotations: an entry whose latest
                # revision is two empty strings is exactly what the board's
                # `clear` plus the save after it leaves behind, and a constant
                # here would look right and keep the defect on the one surface
                # that outlives the session (DRC-4560).
                "departures": departures.published(raised, entry["harness"], entry["sid"]),
                "departure_why": departures.why(
                    application.config,
                    raised,
                    entry["harness"],
                    entry["sid"],
                    has_words=annotation_view.has_typed_goal(entry),
                    discarded=annotation_records.is_discarded(entry),
                    now=now,
                ),
            }
            for entry in entries
        ]
        self._send(
            json.dumps(
                {
                    "annotations": rows,
                    "intent_revision": application.intent_revision(entries, raised, now=now),
                },
                separators=(",", ":"),
            ).encode(),
            "application/json",
        )

    def _invalid_paseo_keep(self, payload: dict[str, Any]) -> bool:
        if "paseo_keep" not in payload and not (
            "settle_through" in payload
            and self.headers.get(runtime_config.PASEO_CLIENT_HEADER)
            == runtime_config.PASEO_CLIENT_VALUE
        ):
            return False
        return (
            set(payload) != {"harness", "sid", "expected_revision", "settle_through", "paseo_keep"}
            or payload.get("harness") not in ("claude", "codex")
            or type(payload.get("expected_revision")) is not int
            or reading_records.valid_prompt_time(payload.get("settle_through")) is None
            or not isinstance(payload.get("paseo_keep"), str)
            or not re.fullmatch("[0-9a-f]{64}", payload["paseo_keep"])
        )

    def _annotate(self) -> None:
        """Record what the reader typed this session should achieve, or clear it.

        Guarded like `/api/dismiss`: `_local_ok()` has already run, the declared
        length is checked before any read, and a malformed body degrades to
        `{}`, which names no session and does nothing.

        The two text fields are type-checked BEFORE redaction, which is
        `/api/ask`'s discipline rather than `/api/dismiss`'s. `rows.safe_text`
        does `str(value or "")`, so a dict reaching it publishes its Python repr
        — including anything inside it — where a string would have been
        redacted. That is a 400 rather than a silent stringification, because
        the reader needs to know their words were not saved.

        `persisted` is answered honestly, for `_dismiss`'s reason: an unwritable
        home still holds the annotation for this run, and the page says so
        rather than implying it will survive a restart. `outcome` beside it is
        the store's own token (`annotation_words.OUTCOMES`), because `persisted` is
        one bit and the page has four sentences: a refusal and a failed write
        were both `false`, a minted revision and a repeat of the last one were
        both `true`. `persisted` keeps its meaning -- true whenever the words
        are on disk, which an unchanged save's are -- so nothing that reads it
        changes truth value (decisions.md, DRC-4543).

        Each HTTP 200 reply carries `reason`: a closed object for `line_too_long`,
        `too_many_lines`, `unmatchable_session`, `unreadable_revision` or `stale_found_goal`,
        and null on every other
        arm. Line diagnostics come from the store. An identity that cannot
        match a published row uses HTTP 200 with `outcome: refused`, rather
        than the malformed-body 400, so clients receive this structured
        explanation. Word saves share dismissals' matchability rule, applied
        to the store's normalized key; native Claude UUIDs must first resolve
        to the row's published sid. Discards and metadata updates can still
        reach entries stored under native Claude UUIDs by earlier builds.
        For every harness, Compass refuses saves and clears if the session
        id has 64 characters or more, contains a redaction marker or changes
        under masking, control removal or trimming.
        """
        application = self.server.application
        config = application.config
        if not config.annotations_enabled:
            # 503, not 404: under `--no-annotations` the route exists and the
            # store does not, and a 404 would read as a build too old to have it.
            self._reject(503)
            return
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
        harness, sid = payload.get("harness"), payload.get("sid")
        # The identity is untrusted too, and it reaches `rows.safe_text` by
        # the same path the text does. An earlier version checked only the two
        # text fields, which let a dict harness land a store entry keyed on its
        # Python repr.
        if (
            self._invalid_paseo_keep(payload)
            or _annotation_body_refused(payload)
            or not isinstance(harness, str)
            or not isinstance(sid, str)
        ):
            self._reject(400)
            return
        state = application.state
        receipt: dict[str, int] = {}
        reason: dict[str, str | int] = {}
        outcome, withdrew, summary = self._annotation_outcome(
            harness, sid, payload, receipt=receipt, reason=reason
        )
        # Dropped rather than waited out, for `_dismiss`'s reason: the next GET
        # would otherwise serve the pre-save payload for up to `collect_memo_sec`.
        state.snapshot.clear()
        current = annotation_view.published(
            None
            if reason.get("code") == "unmatchable_session"
            else annotation_file.find(annotation_file.active(config, state), harness, sid)
        )
        answer = {
            "ok": True,
            "persisted": outcome
            in (annotation_words.OUTCOME_STORED, annotation_words.OUTCOME_UNCHANGED),
            "outcome": outcome,
            "reason": reason or None,
            "revision": current["revision"],
            # The save's own result under the write lock, not a later writer's revision.
            "saved_revision": receipt.get("saved_revision"),
            "revision_count": current["revision_count"],
            # When the discard this session carries a record of happened, or
            # None. Read back through `published` like the two above it, so
            # one clear arm cannot report a record the store did not make:
            # discarding a session that never had an entry answered exactly
            # like discarding two revisions of words (DRC-4565).
            "discarded": current["discarded_at"],
            # The second store's answer, and never folded into `outcome`: the
            # six `OUTCOMES` tokens are the annotation store's closed vocabulary and the
            # page's save path reads them too. True on every arm that owes no
            # withdrawal, so a reader of the wire sees one field with one
            # meaning rather than a key that appears only sometimes.
            "withdrew": withdrew,
            # The third store's answer, for the same reason: `deleted`, `absent` or a refusal
            # token when a discard took the session's summary, and `untouched` on every arm
            # that owes it nothing.
            "summary": summary,
            # How many revisions a discard took, counted under the store's lock, so a figure of
            # zero is a discard that found nothing and null is an arm that is not a discard.
            "removed": receipt.get("removed_revisions"),
        }
        if "group" in payload:
            answer["saved_group"] = (
                (annotation_records.group_text(payload["group"]) or None)
                if answer["persisted"]
                else None
            )
        self._send(json.dumps(answer, separators=(",", ":")).encode(), "application/json")

    def _annotation_refusal(self, harness: str, sid: str) -> str:
        refusal = annotation_records.session_id_refusal(harness, sid)
        if harness == "codex":
            application = self.server.application
            if not refusal:
                stored = annotation_file.refresh(application.config, application.state)
                if annotation_file.find(stored, harness, sid) is not None:
                    application.collect_json(show_all=True, passive=True)
            if sid.strip() in application.state.codex_collisions:
                return annotation_words.CODEX_ID_COLLISION
        return refusal

    def _annotation_outcome(
        self,
        harness: str,
        sid: str,
        payload: dict[str, Any],
        *,
        receipt: dict[str, int] | None = None,
        reason: dict[str, str | int],
    ) -> tuple[str, bool, str]:
        application = self.server.application
        config = application.config
        state = application.state
        settle_through = payload.get("settle_through")
        withdrew = True
        summary = "untouched"
        changes_words = "add_direction" in payload or (
            "not_accurate" not in payload and ("adopt" in payload or settle_through is None)
        )
        key = annotation_records._key(harness, sid)  # noqa: SLF001 - store identity
        if refusal := self._annotation_refusal(key[0] or harness, sid):
            reason.update(code="unmatchable_session", message=refusal)
            return annotation_words.OUTCOME_REFUSED, withdrew, summary
        if payload.get("clear") is not True and changes_words and not dismissals.is_matchable(*key):
            return annotation_discard.unmatchable_key(key, reason), withdrew, summary
        if payload.get("clear") is True:
            # What went is what the store counted under its lock. The cached copy this route
            # used to read first can trail a save from another tab, and a discard decided on it
            # left the summary standing under words that were gone (DRC-4939).
            counted = receipt if receipt is not None else {}
            outcome = annotation_discard.clear(
                config,
                state,
                harness,
                sid,
                reason=reason,
                diagnostic_sink=application.diagnostic_sink,
                receipt=counted,
                expected_resume_id=payload.get("expected_resume_id") or "",
                # Checked when sent, as Keep's is: a discard from a page drawn
                # before another tab's or dashboard's save is refused rather
                # than taking words its reader never saw.
                expected_revision=payload.get("expected_revision"),
            )
            withdrew = _withdraw_raises(application, outcome, harness, sid)
            # Only words that were really discarded take the summary with them. A clear over
            # nothing typed, or over a session already discarded, deleted nothing, and the
            # summary does not depend on saved intent.
            if outcome == annotation_words.OUTCOME_STORED and counted.get("removed_revisions"):
                reading_long_coordinator.stop(
                    application, f"{harness}:{sid}", reason="intent-changed"
                )
                try:
                    summary = summary_jobs.discard(application, harness, sid)
                except (OSError, ValueError):
                    summary = "unwritable"
        elif "add_direction" in payload:
            outcome = self._add_direction(harness, sid, payload)
        elif "not_accurate" in payload:
            # A fourth arm on this route, for the settle arm's reason: the
            # subject is the same session's annotation and the reply shape is
            # the same. Only the token is stored, and nothing else is read.
            outcome = annotation_store.mark_not_accurate(
                config,
                state,
                harness,
                sid,
                read_at=payload.get("read_at"),
                on=payload.get("not_accurate"),
                reason=reason,
                diagnostic_sink=application.diagnostic_sink,
            )
        elif "adopt" in payload:
            # With `settle_through` beside it this is Keep where no analysis
            # can start (no reader, or model calls paused): the draft is adopted and
            # the directions settled in one write, and nothing is read.
            outcome = self._adopt_prompt(
                harness,
                sid,
                payload,
                standalone=True,
                reason=reason,
                settle_through=settle_through,
                receipt=receipt,
                empty_intent_only=payload.get("empty_intent_only") is True,
            )
        elif settle_through is not None:
            outcome = self._settle_annotation(harness, sid, payload, reason)
        else:
            outcome = self._save_annotation_words(harness, sid, payload, receipt, reason)
        return outcome, withdrew, summary

    def _settle_annotation(
        self, harness: str, sid: str, payload: dict[str, Any], reason: dict[str, str | int]
    ) -> str:
        application = self.server.application
        guard = None
        reviewed = payload.get("reviewed")
        if "paseo_keep" in payload:
            # Rebuild the open set before taking the writer lock. Recheck its sources
            # under the lock in case the press had to wait behind another writer.
            _, panel = self._paseo_panel((harness, sid))
            target = panel.get("keep_goal")
            if not target or target["request"] != payload:
                return annotation_words.OUTCOME_REFUSED
            reviewed = [[item["fact_id"], item["at"]] for item in target["messages"]]
            guard = functools.partial(paseo.keep_current, application, target=target)
        return annotation_store.settle(
            application.config,
            application.state,
            harness,
            sid,
            through=payload["settle_through"],
            reviewed=reviewed or [],
            now=application.clock(),
            expected_revision=payload.get("expected_revision"),
            still_current=guard,
            reason=reason,
            diagnostic_sink=application.diagnostic_sink,
        )

    def _save_annotation_words(
        self,
        harness: str,
        sid: str,
        payload: dict[str, Any],
        receipt: dict[str, int] | None,
        reason: dict[str, str | int] | None,
    ) -> str:
        application = self.server.application
        config, state = application.config, application.state
        goal, output = payload.get("goal"), payload.get("output")
        # One clock read for both, so the window start is "at or before"
        # the very save it is stored beside.
        now = application.clock()
        native_sources = None
        direction_source = None
        direction_digest = None
        if "found_goal" in payload:
            native_sources = self._found_goal_sources(
                harness, sid, goal, payload["found_goal"], reason
            )
            if native_sources is None:
                return annotation_words.OUTCOME_REFUSED
        if "direction_source" in payload:
            source = records.as_dict(payload["direction_source"])
            direction_source = codex_holds.native_reference(source)
            direction_digest = source.get("review_digest")
            if (
                harness != "codex"
                or native_sources is not None
                or direction_source is None
                or not isinstance(goal, str)
                or not goal.strip()
                or ("review_digest" in source and not self._source_digest(direction_digest))
            ):
                return annotation_words.OUTCOME_REFUSED
        native_lookup = None
        if direction_source is not None and isinstance(goal, str):
            native_lookup = functools.partial(
                self._direction_excerpt_facts, sid, direction_source, direction_digest, goal
            )
        elif native_sources is not None:
            native_lookup = functools.partial(self._codex_native_facts, sid)
        return annotation_store.annotate(
            config,
            state,
            harness,
            sid,
            expected_resume_id=payload.get("expected_resume_id") or "",
            goal=goal,
            group=payload.get("group"),
            output=output,
            lines=payload.get("lines"),
            expected_revision=payload.get("expected_revision"),
            origins=payload.get("origins"),
            now=now,
            window_start=self._typed_window_start(harness, sid, now)
            if any(k in payload for k in ("goal", "output", "lines"))
            else None,
            read_from_now=payload.get("read_from_now") is True,
            receipt=receipt,
            found_sources=native_sources,
            direction_source=direction_source,
            native_source_lookup=native_lookup,
            reason=reason,
            diagnostic_sink=application.diagnostic_sink,
        )

    def _typed_window_start(self, harness: str, sid: str, saved_at: float) -> float | None:
        """Where typed words saved now start reading work, or None for the save time.

        Read from the session's record as the reading route reads it. A save
        is never refused for it: a record that cannot be read opens the window
        at the save, which is what a build without window starts did. Found in
        the all-sessions collection, because a reader can save from that view
        and the default one leaves an aged session out.
        """
        try:
            row = self._published_row(harness, sid)
            if row is None:
                return None
            facts = self._session_facts(row)
        except Exception:  # noqa: BLE001 (an unreadable record costs the window, never the save)
            return None
        return reading_records.typed_window_start(
            codex_holds.eligible_facts(facts), harness, sid, saved_at
        )

    def _found_goal_receipt(
        self, sid: str, goal: str, sources: list[codex_holds.NativeReference]
    ) -> str:
        body = json.dumps(["found", sid, goal, sources], separators=(",", ":"), sort_keys=True)
        return hmac.new(self.server.correction_copy_key, body.encode(), "sha256").hexdigest()

    def _found_goal_sources(
        self,
        harness: str,
        sid: str,
        goal: Any,
        value: Any,
        reason: dict[str, str | int] | None,
    ) -> list[codex_holds.NativeReference] | None:
        if harness != "codex" or not isinstance(goal, str):
            return None
        raw = records.as_dict(value)
        receipt, cited = raw.get("receipt"), raw.get("sources")
        if (
            not isinstance(receipt, str)
            or re.fullmatch(r"[0-9a-f]{64}", receipt) is None
            or not isinstance(cited, list)
            or not 0 < len(cited) <= goal_find.MAX_PROMPTS
        ):
            return None
        sources = [source for item in cited if (source := codex_holds.native_reference(item))]
        if len(sources) != len(cited):
            return None
        if not hmac.compare_digest(receipt, self._found_goal_receipt(sid, goal, sources)):
            if reason is not None:
                reason["code"] = "stale_found_goal"
            return None
        return sources

    def _codex_native_facts(
        self, sid: str, *, review: codex_holds.NativeReference | None = None
    ) -> list[dict[str, Any]]:
        application = self.server.application
        path = transcript_lookup.resolve_transcript(
            application.config, application.state, "codex", sid
        )
        if path is None:
            return []
        return codex_goal_sources.prompt_facts(
            application.config, application.state, path, sid, review=review
        )

    @staticmethod
    def _source_digest(value: Any) -> bool:
        return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None

    @staticmethod
    def _direction_review_digest(text: str) -> str:
        # The browser already sees these bounded, redacted words. The native
        # record's digest stays private.
        return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()

    def _direction_excerpt_facts(
        self, sid: str, ref: codex_holds.NativeReference, digest: str | None, goal: str
    ) -> list[dict[str, Any]]:
        facts = self._codex_native_facts(sid, review=ref)
        if len(facts) != 1 or (words := facts[0].pop("direction_review_words", None)) is None:
            return []
        config = self.server.application.config
        if digest is not None:
            reviewed, _, _ = annotation_prompts.direction_review(
                words.text, config.annotation_line_cap_chars, cut=words.cut
            )
            return facts if self._direction_review_digest(reviewed) == digest else []
        # An open tab from before the digest can still save a current excerpt.
        choice = annotation_prompts.prompt_choice(
            ref["fact_id"], ref["at"], words.text, config.annotation_goal_cap_chars
        )
        if choice is None:
            return []
        text = harness_prompts.strip_paste_wrapper(choice["text"])
        text = re.sub(r"^\s*(?:[0-9]+[.)]|[-*•])\s+", "", text).strip()
        return facts if text.startswith(goal.strip()) else []

    def _adopt_prompt(  # noqa: PLR0913 - independent write guards and receipts
        self,
        harness: str,
        sid: str,
        payload: dict[str, Any],
        *,
        standalone: bool = False,
        reason: dict[str, str | int] | None = None,
        settle_through: Any = None,
        now: float | None = None,
        receipt: dict[str, int] | None = None,
        empty_intent_only: bool = False,
    ) -> str:
        application = self.server.application
        expected = payload.get("expected_revision")
        if settle_through is not None and not payload.get("reviewed"):
            return annotation_words.OUTCOME_REFUSED
        # Keep names its revision as Looks right does (`annotations.adopt`).
        guarded = standalone or settle_through is not None
        if guarded and (isinstance(expected, bool) or not isinstance(expected, int)):
            return annotation_words.OUTCOME_REFUSED
        # Read the source again rather than accepting client-authored provenance.
        application.state.snapshot.clear()
        for show_all in (False, True):
            _, body = application.collect_json(show_all=show_all)
            rows = [
                row
                for row in board_explanations.expand(json.loads(body))["sessions"]
                if row.get("harness") == harness and row.get("sid") == sid
            ]
            if rows:
                break
        if len(rows) != 1:
            if reason is not None and annotation_file.claude_prefix(harness, sid):
                reason.update(
                    code="unmatchable_session", message=annotation_words.CLAUDE_ID_UNPROVEN
                )
            return annotation_words.OUTCOME_REFUSED
        source = str(payload.get("adopt") or "")
        return annotation_store.adopt(
            application.config,
            application.state,
            rows[0],
            rollout=body.owners.get(sid)
            if harness == "codex" and isinstance(body, codex.Board)
            else None,
            source=source,
            reason=reason,
            expected_resume_id=payload.get("expected_resume_id"),
            expected_text=payload.get("expected_prompt"),
            expected_at=payload.get("expected_prompt_at"),
            now=application.clock() if now is None else now,
            expected_revision=expected if guarded else None,
            settle_through=settle_through,
            reviewed=payload.get("reviewed"),
            receipt=receipt,
            read_from_now=payload.get("read_from_now") is True,
            empty_intent_only=empty_intent_only,
            # Analyze and Keep (even without analysis) must not resurrect a discarded draft.
            # The explicit board adoption may deliberately replace a discard.
            reject_discarded=not standalone or settle_through is not None,
            native_source_lookup=(lambda: self._codex_native_facts(sid))
            if harness == "codex"
            else None,
            latest_source_lookup=(
                lambda: focused_context._latest_codex_source(application, rows[0])  # noqa: SLF001
            )
            if harness == "codex" and source == "latest-prompt"
            else None,
            whole_first_prompt=lambda: paseo.first_prompt_choice(application, rows[0]),
            expected_fact=payload.get("prompt_fact")
            if source == records.first_prompt_source(rows[0])
            else None,
            chosen=(
                self._chosen_prompt(rows[0], payload.get("prompt_fact"))
                if source == reading_records.PROMPT_CHOSEN
                else None
            ),
        )

    def _chosen_prompt(
        self, row: dict[str, Any], fact_id: Any
    ) -> annotation_prompts.PromptChoice | None:
        """The server's own choice for the fact id the page sent, or None (Q7).

        Resolve one of the five menu prompts or an explicitly selected later
        direction from this session's own record. The final adoption checks
        the offered words, source time and revision again before writing.
        """
        if not isinstance(fact_id, str) or not fact_id:
            return None
        choices = annotation_prompts.prompt_choices(
            row,
            focused_context._prompt_facts(self.server.application, row, self._session_facts(row)),  # noqa: SLF001
            self.server.application.config.annotation_goal_cap_chars,
        )
        choice = next((choice for choice in choices if choice["fact_id"] == fact_id), None)
        if choice is not None:
            return choice
        found = self._later_direction(row, fact_id)
        if found is None:
            return None
        at, words, cut, _version = found
        return annotation_prompts.prompt_choice(
            fact_id, at, words, self.server.application.config.annotation_goal_cap_chars, cut=cut
        )

    def _session_row(self, harness: str, sid: str) -> dict[str, Any] | None:
        """This session's published row, or None. See `_published_row`."""
        return self._published_row(harness, sid)

    def _published_row(self, harness: str, sid: str) -> dict[str, Any] | None:
        """This session's row as the board publishes it, or None.

        The default variant first, which is warm within `collect_memo_sec`, and
        the all-sessions one only when the default lacks the row: a reader can
        act from that view, and the default one leaves an aged session out. No
        clear, so the staleness floor is exactly a GET's (owner, 2026-10-02:
        the clear made every save a full all-sessions collection, about 900 ms
        of it). A row that old is what the page drew from, and what a save
        reads off it does not age: a direction's text and a window start's
        facts are read from the transcript again whatever the row's age, and
        the row supplies only identity, paths and the prompt fields
        `direction_floor` reads. The adoption arm keeps its own clear.
        """
        return focused_context._published_row_of(self.server.application, harness, sid)  # noqa: SLF001

    def _later_direction(
        self,
        row: dict[str, Any],
        fact_id: str,
        adopt_source: str | None = None,
        refusal: dict[str, str] | None = None,
        lookup: transcript_words.DirectionLookup | None = None,
        listed_facts: list[dict[str, Any]] | None = None,
    ) -> tuple[float, str, bool, str | None] | None:
        """A direction's time, whole raw text, whether it was cut and its hold version.

        Every check is the server's own: the fact must be a person's message
        in THIS session's published record, later than the words it would join
        (`annotation_prompts.direction_floor`), with its whole text read again from
        the bounded source (`transcript_words.direction_text`). A direction
        outside that bound is refused rather than stood in for by its summary
        (`annotation_prompts.direction_floor` cites the ruling).
        """
        application = self.server.application
        harness, sid = str(row.get("harness")), str(row.get("sid"))
        entry = annotation_file.find(
            annotation_file.active(application.config, application.state), harness, sid
        )
        floor = annotation_prompts.direction_floor(entry, row, adopt_source)
        if floor is None:
            return None
        lookup = lookup or transcript_words.direction_lookup(
            application.config, application.state, harness, sid, fact_id
        )
        if refusal is not None and lookup.reason:
            refusal["reason"] = lookup.reason
        if not lookup.words.text.strip():
            # A known earlier request is not out of reach, even when this read
            # misses it. Successful native reads already prove identity, author
            # and time; recomposing the project for each Keep source exceeded
            # the control deadline on the real long-session scratch board.
            listed = next(
                (
                    f
                    for f in (
                        listed_facts if listed_facts is not None else self._session_facts(row)
                    )
                    if f.get("fact_id") == fact_id
                ),
                None,
            )
            listed_at = reading_records.valid_prompt_time(listed.get("at")) if listed else None
            if (
                refusal is not None
                and listed is not None
                and (listed_at is None or listed_at <= floor)
            ):
                refusal["reason"] = "not_found"
            return None
        fact = lookup.fact
        if not isinstance(fact, dict):
            return None
        marked = copied_corrections.mark({"semantic": {"facts": [fact]}}, [row])
        fact = marked["semantic"]["facts"][0]
        if (
            fact.get("type") != "user_message"
            or fact.get("source_session") != {"harness": harness, "sid": sid}
            or fact.get(reading_records.COPIED_FLAG) is True
            or fact.get("at") != lookup.at
        ):
            return None
        at = reading_records.valid_prompt_time(fact.get("at"))
        if at is None or at <= floor:
            return None
        windows = codex_holds.for_session(application.config, sid) if harness == "codex" else None
        withheld = harness == "codex" and codex_holds.held(
            windows, codex_holds.fact_reference(fact, sid)
        )
        return (
            None
            if withheld
            else (at, lookup.words.text, lookup.words.cut, codex_holds.version(windows))
        )

    def _add_direction(self, harness: str, sid: str, payload: dict[str, Any]) -> str:
        """The `add_direction` arm: a verified later direction saved as an outcome line.

        On `/api/annotate` rather than a route of its own, for the settle
        arm's reason: the same session's annotation and the same reply. The
        fact is re-validated exactly as `POST /api/direction` opened it.
        """
        application = self.server.application
        row = self._session_row(harness, sid)
        adopt = payload.get("adopt")
        fact_id = str(payload.get("add_direction") or "")
        found = (
            self._later_direction(row, fact_id, adopt if isinstance(adopt, str) else None)
            if row is not None and fact_id
            else None
        )
        if row is None or found is None:
            return annotation_words.OUTCOME_REFUSED
        now = application.clock()
        return annotation_store.add_direction(
            application.config,
            application.state,
            row,
            source_id=fact_id,
            text=payload.get("text"),
            entry_at=found[0],
            expected_revision=payload.get("expected_revision"),
            now=now,
            replace=payload.get("replace"),
            adopt=adopt,
            expected_prompt=payload.get("expected_prompt"),
            expected_prompt_at=payload.get("expected_prompt_at"),
            window_start=self._typed_window_start(harness, sid, now),
            diagnostic_sink=application.diagnostic_sink,
            native_source_lookup=(lambda: self._codex_native_facts(sid))
            if harness == "codex"
            else None,
            latest_source_lookup=(lambda: focused_context._latest_codex_source(application, row))  # noqa: SLF001
            if harness == "codex" and adopt == "latest-prompt"
            else None,
            source_facts=_request_sources(application, row, self._session_facts(row)),
        )

    def _direction(self) -> None:
        """Open later directions' whole text for review (DRC-4682).

        Reads and writes nothing but the reply: the page opens the direction
        as a pending outcome line, and only the `add_direction` arm of
        `/api/annotate` saves one. Guarded as the reading route is, by the
        navigation and loopback-resource refusals, because this reply carries
        more of a prompt than any published field: the whole message, redacted
        and bounded, where the record holds its first sentence. Every
        direction it will not open answers one 200 body, never a 404, for
        `_focus`'s ruling.
        """
        application = self.server.application
        config = application.config
        if not config.annotations_enabled:
            self._reject(503)
            return
        if not self._resource_admitted():
            self._refuse_resource()
            return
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
        harness, sid = payload.get("harness"), payload.get("sid")
        if not all(isinstance(part, str) and part for part in (harness, sid)):
            self._reject(400)
            return
        batch = "fact_ids" in payload
        ids = payload.get("fact_ids") if batch else [payload.get("fact_id")]
        if (
            not isinstance(ids, list)
            or not ids
            or (batch and ("fact_id" in payload or len(ids) > 64))
            or not all(
                isinstance(part, str) and part and (not batch or len(part) <= 256) for part in ids
            )
        ):
            self._reject(400)
            return
        row = self._session_row(str(harness), str(sid))
        lookups = (
            transcript_words.direction_lookups(
                config, application.state, str(harness), str(sid), ids
            )
            if batch and row is not None
            else [None] * len(ids)
        )
        listed_facts = (
            self._session_facts(row)
            if batch
            and row is not None
            and any(lookup and not lookup.words.text.strip() for lookup in lookups)
            else None
        )
        answers = [
            self._direction_answer(row, str(harness), fact_id, lookup, listed_facts)
            for fact_id, lookup in zip(ids, lookups, strict=True)
        ]
        answer = {"results": answers} if batch else answers[0]
        self._send(json.dumps(answer, separators=(",", ":")).encode(), "application/json")

    def _direction_answer(
        self,
        row: dict[str, Any] | None,
        harness: str,
        fact_id: str,
        lookup: transcript_words.DirectionLookup | None,
        listed_facts: list[dict[str, Any]] | None,
    ) -> dict[str, Any]:
        config = self.server.application.config
        refusal = {"reason": "not_found"}
        found = (
            self._later_direction(
                row, fact_id, refusal=refusal, lookup=lookup, listed_facts=listed_facts
            )
            if row is not None
            else None
        )
        if found is None:
            answer: dict[str, Any] = {
                "ok": False,
                "reason": refusal["reason"],
                "why": _DIRECTION_WHY.get(refusal["reason"], _DIRECTION_WHY["not_found"]),
            }
        else:
            text, clipped, fits = annotation_prompts.direction_review(
                found[1], config.annotation_line_cap_chars, cut=found[2]
            )
            choice = (
                annotation_prompts.prompt_choice(
                    fact_id, found[0], found[1], config.annotation_goal_cap_chars, cut=found[2]
                )
                if harness in annotation_prompts.ADOPTION_HARNESSES
                and not harness_prompts.harness_control(found[1])
                else None
            )
            answer = {
                "ok": True,
                "fact_id": fact_id,
                "text": text,
                "clipped": clipped,
                "fits": fits,
                **({"hold_version": found[3]} if found[3] is not None else {}),
                "goal_choice": {**choice, "review_digest": self._direction_review_digest(text)}
                if choice and harness == "codex" and lookup is None
                else choice,
            }
        return answer

    def _correction(self) -> None:
        """Compose Steer back's correction for one session (DRC-4681).

        Stores nothing of its own. It reads: the reply is what
        `correction.compose` builds from the session's published row, its
        observed record and the later-direction floor, never from anything the
        page sends beyond which session. The collection `_session_row` runs may
        rewrite the semantic history store, as `/api/direction`'s does.
        Guarded as `POST /api/direction` is, because the reply carries the
        reader's whole goal and lines. Every session it will not compose for
        answers one 200 body, for `_focus`'s ruling.
        """
        application = self.server.application
        config = application.config
        if not config.annotations_enabled:
            self._reject(503)
            return
        if not self._resource_admitted():
            self._refuse_resource()
            return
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
        harness, sid = payload.get("harness"), payload.get("sid")
        if not all(isinstance(part, str) and part for part in (harness, sid)):
            self._reject(400)
            return
        clock = correction.request_clock(payload)
        if clock is None:
            self._reject(400)
            return
        row = self._session_row(str(harness), str(sid)) if harness in correction.HARNESSES else None
        # An unknown session and another harness answer what a session with nothing to steer
        # from does, so a refusal says nothing about which sessions exist.
        answer: dict[str, Any] = {"ok": False, "reason": correction.REASON_NOTHING}
        if row is not None:
            entry = annotation_file.find(
                annotation_file.active(config, application.state), str(harness), str(sid)
            )
            route = runtime_reading_route.resolve(str(harness), config=config)
            context = focused_context._session_context(self.server.application, row)  # noqa: SLF001
            latest = entry["revisions"][-1] if entry and entry["revisions"] else None
            request_sources = (
                _request_sources(application, row, focused_context._facts_of(context), entry)  # noqa: SLF001
                if latest and latest["n"] == row.get("annotation_revision")
                else []
            )
            answer = correction.compose(
                row,
                focused_context._facts_of(context),  # noqa: SLF001
                helper_lines=focused_context._replay_helpers(application, row, context),  # noqa: SLF001
                clock=clock,
                person_at=press_checks.scan_of(context, str(harness), str(sid)).get("last_user_at"),
                floor=annotation_prompts.direction_floor(entry, row),
                bound_goal_fact=self._bound_goal_fact(
                    row,
                    latest,
                    focused_context._facts_of(context),  # noqa: SLF001
                ),
                line_requests=reading_ledger.line_request_floors(
                    latest, request_sources, str(harness), str(sid)
                )
                if latest
                else {},
                # The agent's messages carry a line verdict where no check can be sent
                # (owner ruling, 2026-10-03), as the previous page's `nextReadingOutputLimit` says.
                lines_judged=bool(
                    route["provider"]
                    and (route["destination"] or harness in message_events.AGENT_MESSAGE_HARNESSES)
                ),
            )
            self._attach_copy_receipt(answer, str(harness), str(sid))
        self._send(json.dumps(answer, separators=(",", ":")).encode(), "application/json")

    def _attach_copy_receipt(self, answer: dict[str, Any], harness: str, sid: str) -> None:
        if harness == "codex" and answer.get("ok") is True:
            answer["copy_receipt"] = self._codex_copy_receipt(sid)

    def _codex_copy_receipt(self, sid: str) -> str:
        return hmac.new(
            self.server.correction_copy_key, f"copy:{sid}".encode(), "sha256"
        ).hexdigest()

    def _correction_copied(self) -> None:
        """Register Copy message for a published session.

        Claude Code includes the clipboard text. Codex registers the press
        before writing to the clipboard and only needs the session identity.
        The resource guard protects the reader's next message. A Codex receipt
        authorizes reporting registration for that composed correction.
        """
        # The copy is the press, so it is timed on arrival: a board collection and
        # a lock wait come after, and a paste inside them would be dated before it.
        now = self.server.application.clock()
        application = self.server.application
        config = application.config
        if not config.annotations_enabled:
            self._reject(503)
            return
        if not self._resource_admitted():
            self._refuse_resource()
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= copied_corrections.COPY_BODY_CAP_BYTES:
            self._reject(413)
            return
        try:
            payload = json.loads(self._read_body(length) or b"{}")
        except (ValueError, json.JSONDecodeError, RecursionError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        harness, sid, text = payload.get("harness"), payload.get("sid"), payload.get("text")
        if not all(isinstance(part, str) and part for part in (harness, sid)) or (
            harness != "codex"
            and (
                not isinstance(text, str)
                or len(text) > copied_corrections.CORRECTION_CAP_CHARS
                or not copied_corrections.normalise(text)
            )
        ):
            self._reject(400)
            return
        if harness == "codex":
            self._register_codex_copy(str(sid), payload.get("receipt"), now)
            return
        outcome = (
            self._register_copy(str(harness), str(sid), str(text), now)
            if harness in copied_corrections.HARNESSES
            else copied_corrections.OUTCOME_REFUSED
        )
        unwritable = outcome == copied_corrections.OUTCOME_UNWRITABLE
        answer: dict[str, bool] = {
            "ok": not unwritable,
            "registered": outcome == copied_corrections.OUTCOME_STORED,
        }
        # Only a copy the store already holds says so. A refusal and a dropped copy keep the
        # bare answer, so an older client and a refused press read the same as before.
        if outcome == copied_corrections.OUTCOME_HELD:
            answer["unchanged"] = True
        self._send(
            json.dumps(answer, separators=(",", ":")).encode(),
            "application/json",
            503 if unwritable else 200,
        )

    def _register_codex_copy(self, sid: str, receipt: Any, now: float) -> None:
        if (
            not isinstance(receipt, str)
            or len(receipt) != 64
            or not receipt.isascii()
            or not sid.isascii()
            or not hmac.compare_digest(receipt, self._codex_copy_receipt(sid))
        ):
            self._send(b'{"ok":false}', "application/json")
            return
        application = self.server.application
        path = transcript_lookup.resolve_transcript(
            application.config, application.state, "codex", sid
        )
        if self._session_row("codex", sid) is None or not path or not os.path.isfile(path):
            self._send(b'{"ok":false}', "application/json")
            return
        outcome = copied_corrections.register_codex(application.config, sid, now=now)
        if outcome == copied_corrections.OUTCOME_STORED:
            application.state.snapshot.clear()
            self._send(b'{"ok":true,"registered":true}', "application/json")
        else:
            self._send(b'{"ok":false}', "application/json", 503)

    def _register_copy(self, harness: str, sid: str, text: str, now: float) -> str:
        """Register a copy for a session the board publishes; returns the store's outcome."""
        application = self.server.application
        # Where the transcript ends is read before the lookup's collection too, for the
        # clock's reason: only a message past it can match.
        position = copied_corrections.transcript_position(
            application.config, application.state, harness, sid
        )
        if not self._session_row(harness, sid):
            return copied_corrections.OUTCOME_REFUSED
        outcome = copied_corrections.register(
            application.config,
            harness,
            sid,
            text,
            now=now,
            position=position,
            diagnostic_sink=application.diagnostic_sink,
        )
        # The lookup's own collection is memoised, and a paste written while it ran is in it
        # unrecognised, so a board read next would show that paste as the reader's words.
        if outcome == copied_corrections.OUTCOME_STORED:
            application.state.snapshot.clear()
        return outcome

    def _bound_goal_fact(
        self,
        row: dict[str, Any],
        revision: Mapping[str, Any] | None,
        observed: list[Any],
    ) -> str | None:
        if row.get("harness") != "codex" or not revision or not revision.get("goal_source_digest"):
            return None
        if revision.get("n") != row.get("annotation_revision"):
            return ""
        sid = str(row["sid"])
        marked = copied_corrections.mark(
            {"semantic": {"facts": self._codex_native_facts(sid)}}, [row]
        )
        facts = codex_holds.mark_facts(self.server.application.config, marked["semantic"]["facts"])
        selected = reading_goal_proof.adopted_prompt(
            revision, facts, "codex", sid, observed=observed
        )
        return selected[0] if selected else ""

    def _session_facts(self, row: dict[str, Any]) -> list[Any]:
        """The observed record for one session, without refreshing anything."""
        return focused_context._facts_of(  # noqa: SLF001
            focused_context._session_context(self.server.application, row)  # noqa: SLF001
        )
