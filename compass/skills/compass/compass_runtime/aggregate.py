"""Per-harness failure boundary, collection, and the application."""

from __future__ import annotations

import contextlib
import hashlib
import json
import time
from functools import cache
from typing import TYPE_CHECKING, Any

from . import (
    annotation_file,
    annotation_records,
    annotation_words,
    board_explanations,
    board_rows,
    ci_read,
    codex_holds,
    copied_corrections,
    declared_sessions,
    deliveries,
    departures,
    dismissals,
    harness_registry,
    helper_states,
    notifications,
    quota,
    reach,
    reading_route,
    reading_slot,
    row_progress,
    session_outline,
    sessions,
    settings,
    store_coverage,
    summary_jobs,
    summary_store,
    terminal_sessions,
    tripwires,
    unasked,
    update_check,
)
from . import ends as runtime_ends
from . import events as runtime_events
from . import io as runtime_io
from . import snapshot as runtime_snapshot
from .collectors import codex, qwen
from .web import page as frontend_page

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from . import collection_lanes
    from .config import RuntimeConfig
    from .events import Overlay
    from .git_status import GitStatus
    from .sessions import Session
    from .state import RuntimeState
    from .unasked import Lane as UnaskedLane


type Collection = dict[str, Any]

# Harnesses whose waits arrive only from an adapter the user installs by hand. It
# omits the prompt's own words, and its absence leaves the block state unread.
_OPT_IN_ADAPTERS = frozenset({"pi", "omp", "opencode", "qwen"})


def _name_files(named: list[dict[str, Any]], session: Session, git: GitStatus | None) -> None:
    """Beside the rows and never on one: model prompts are built from rows."""
    if git is not None and git.files and session["dirty"] is True:
        key = {"harness": session["harness"], "sid": session["sid"]}
        named.append({**key, "names": list(git.files)})


class Application:
    """One dashboard process's collection surface.

    Everything ambient is injected, so two applications can run in one
    interpreter without sharing configuration, caches, notifications or a clock.
    """

    def __init__(  # noqa: PLR0913 — served bytes bind identity before capability injection
        self,
        config: RuntimeConfig,
        state: RuntimeState,
        harnesses: tuple[harness_registry.HarnessSpec, ...],
        *,
        native_notifier: Callable[[str], str],
        popup_notifier: Callable[[str, str], str | None],
        diagnostic_sink: Callable[[str], None],
        clock: Callable[[], float] = time.time,
        monotonic: Callable[[], float] = time.monotonic,
        overlays: collection_lanes.OverlaySource | None = None,
        frontend_page_bytes: bytes | None = None,
    ) -> None:
        self.config = config
        self.frontend_build = (
            ("react-dev-" if config.frontend_dev is not None else "react-")
            + hashlib.sha256(frontend_page_bytes).hexdigest()[:16]
            if frontend_page_bytes is not None
            else frontend_page.build_id()
        )
        self.state = state
        self.harnesses = harnesses
        self.native_notifier = native_notifier
        self.popup_notifier = popup_notifier
        self.diagnostic_sink = diagnostic_sink
        self.clock = clock
        self.monotonic = monotonic
        # None until the coordinator is attached, and None forever under
        # --no-events. A collection with no overlay source is exactly the
        # scan-only behaviour that shipped before events existed, which is what
        # makes the rollback switch a one-line assembly change.
        self.overlays = overlays
        # Attached after construction, exactly as `overlays` above is, and for
        # the same reason: the assembly point owns which services exist. None
        # means no lane, which is the behaviour that shipped before history did.
        self.history_lane: collection_lanes.HistoryLane | None = None
        # Serving startup supplies the independent owner/process probes. Their absence
        # permits history reads but never proves that a job may be discarded.
        self.long_recovery_probes: (
            tuple[Callable[[int], bool | None], Callable[[int], bool | None]] | None
        ) = None
        # Attached only on the serving path and only with the switch on, for
        # `history_lane`'s reason and a larger one: `--diagnose` runs a
        # collection and must not start a `codex` subprocess while reporting
        # what the stores hold.
        self.unasked_lane: UnaskedLane | None = None
        # Attached by the serving path alone, so `--diagnose`, a save and every test collect
        # without writing a file into the reader's home. Written from `collect_json`, the one
        # place the page-default snapshot is made.
        self.footer_lines: collection_lanes.FooterLane | None = None
        self._footer_prefixes = row_progress.ClaudePrefixes(config)
        self.warm_row_progress: Callable[[Collection], object] | None = None
        # Created on the first Live monitor start, so a board nobody monitors holds no table and
        # runs no thread. Never persisted: a restart starts with no lease.
        self.live_leases: Any = None
        # Set when the server closes, so a request that arrives after builds no ticker.
        self.live_leases_closed = False

    def harness_label(self, key: str) -> str:
        """The registry's display label for a harness key, or "" for anything else.

        "" and not the key, unlike the page's session-row fallback: a row's
        harness comes from a collector and is a registry key by construction,
        while an ask's is written by the agent that registered it and `unknown` is
        the shipped default for every client but Claude Code. Echoing the key back
        would title the common case "unknown is asking you".

        Resolved from `self.harnesses`, the same source the payload's `harnesses`
        array is built from, so a popup title and the board cannot disagree about
        what a harness is called.
        """
        return next((spec.label for spec in self.harnesses if spec.key == key), "")

    def _usage_for(
        self,
        spec: harness_registry.HarnessSpec,
        now: float,
        window_hours: float,
    ) -> list[dict[str, Any]]:
        """One harness's quota entries, or none if reading them failed.

        Its own method so the failure boundary is stated once and reads as a
        boundary: a broken quota read is a diagnostic and never a harness error,
        because the session rows for that harness have already collected and one
        unreadable tile must not repaint the whole strip red.
        """
        if spec.usage is None:
            return []
        try:
            return list(spec.usage(self.config, self.state, now, window_hours))
        except Exception as e:  # noqa: BLE001 — same boundary as the collector above
            runtime_io.diag(
                f"[{runtime_io.value(spec.key)}] usage error: {type(e).__name__}: "
                f"{runtime_io.value(e)}",
                self.diagnostic_sink,
            )
            return []

    def _collect_harnesses(
        self, now: float, window_hours: float, show_all: bool, codex_scan: codex.RolloutScan
    ) -> tuple[list[Session], list[dict[str, Any]], list[dict[str, Any]], bool, bool, bool]:
        config, state = self.config, self.state
        out_sessions: list[Session] = []
        harnesses: list[dict[str, Any]] = []
        usage: list[dict[str, Any]] = []
        usage_supported = False
        usage_fetch_active = False
        codex_complete = False
        for spec in self.harnesses:
            with store_coverage.collecting(spec.key) as report:
                try:
                    found = bool(spec.discover(config, state))
                except OSError:
                    store_coverage.mark_unread()
                    found = False
                harness = harness_registry._harness_row(spec, found=found)  # noqa: SLF001
                harnesses.append(harness)
                if not found:
                    continue
                try:
                    args = (config, state, now, window_hours, show_all)
                    rows = (
                        codex.collect(*args, shared=codex_scan)
                        if spec.collect is codex.collect
                        else spec.collect(*args)
                    )
                    out_sessions.extend(rows)
                    harness["error"] = report.error
                    if spec.key == "codex":
                        codex_complete = show_all and not report.unread and not report.error
                    if report.next_step is not None:
                        harness["next_step"] = report.next_step
                except Exception as e:  # noqa: BLE001 — one broken harness must not take down the rest
                    store_coverage.mark_unread()
                    harness["error"] = f"{type(e).__name__}: {e}"
                    runtime_io.diag(
                        f"[{runtime_io.value(spec.key)}] collector error: "
                        f"{runtime_io.value(harness['error'])}",
                        self.diagnostic_sink,
                    )
            if spec.usage is None:
                continue
            usage_supported = True
            usage_fetch_active = usage_fetch_active or spec.usage_is_fetch
            usage.extend(self._usage_for(spec, now, window_hours))
        return out_sessions, harnesses, usage, usage_supported, usage_fetch_active, codex_complete

    def _codex_collisions(
        self,
        rows: list[Session],
        *,
        show_all: bool,
        complete: bool,
        generation: int,
        scan: codex.RolloutScan,
    ) -> frozenset[str]:
        # A narrow window, failed scan or empty board cannot disprove an older spelling.
        ids = {r["sid"] for r in rows if r["harness"] == "codex" and isinstance(r["sid"], str)}
        conflicts = annotation_file.codex_conflicts(ids)
        state = self.state
        with state.annotation_lock:
            prior = state.codex_collisions
            witnesses = scan.witnesses()
            annotation_file.remember_codex_paths(state, witnesses, prior | conflicts)
            if complete and generation == state.codex_scan_generation:
                verified = {
                    raw.strip() for raw in witnesses.values() if raw in ids and raw is not None
                }
                unresolved = {
                    key
                    for key, spellings in state.codex_conflict_paths.items()
                    if any(
                        path in witnesses and witnesses[path] is None
                        for paths in spellings.values()
                        for path in paths
                    )
                }
                retired = (prior & verified) - conflicts - state.codex_unverified - unresolved
                for key in retired:
                    state.codex_conflict_paths.pop(key, None)
                prior = prior - retired
            conflicts |= prior
            if conflicts != state.codex_collisions:
                state.codex_collisions = conflicts
                self.snapshot.drop_variant((self.config.window_hours, not show_all))
        return conflicts

    def collect(
        self,
        *,
        show_all: bool,
        notify: bool = True,
        passive: bool = False,
        codex_scan: codex.RolloutScan | None = None,
    ) -> Collection:
        config, state, window_hours, now = (
            self.config,
            self.state,
            self.config.window_hours,
            self.clock(),
        )
        cleared_marks = dismissals.refresh(config, state)
        # Before the store is read, and never after: a job writes its outcome
        # and only then leaves the registry, so sampled in that same order a
        # collection shows either the job or its outcome, never neither.
        # Sampled after, a job that ended mid-collection was published gone
        # beside the previous outcome and count (the S6 walk, W1).
        reading_jobs = reading_slot.published_jobs(config)
        # Alongside the dismissal refresh and for its reason: two dashboards can
        # bind on one machine and the file is the record, so a save made in the
        # other is picked up here rather than at the next restart.
        # No history lane is `--diagnose` (`cli.build_application`'s one signal for
        # it), which reads the store and must not make a lock file beside it.
        codex_scan = codex_scan or codex.RolloutScan(generation=state.codex_scan_generation)
        annotation_entries = annotation_file.refresh(
            config, state, create_lock=self.history_lane is not None, codex_scan=codex_scan
        )
        # Sampled before the harness loop for the reason Claude's collector used
        # to sample it before its transcript scan: a SessionEnd that commits
        # while this collection is in flight must invalidate the popup, and a
        # generation read at decision time would only be compared against itself.
        generations = notifications.hook_generations(state)
        (
            out_sessions,
            harnesses,
            usage,
            usage_supported,
            usage_fetch_active,
            codex_complete,
        ) = self._collect_harnesses(now, window_hours, show_all, codex_scan)

        # After every producer has reported and before anything is published, so
        # one collection records at most one reading per window and the page sees
        # the same annotation whichever vendor filled the cache. In-memory only:
        # every value it keeps is one this payload already carries.
        quota.observe_windows(config, state, usage)

        out_sessions = board_rows._redact_published_text(sessions.dedupe_sessions(out_sessions))  # noqa: SLF001
        collisions = self._codex_collisions(
            out_sessions,
            show_all=show_all,
            complete=codex_complete,
            generation=codex_scan.generation,
            scan=codex_scan,
        )
        # A refused first save can leave a write target in the identity check
        # even when there is no store. Only a stored note can be withheld.
        codex_notes = frozenset(e["sid"] for e in annotation_entries if e["harness"] == "codex")
        codex_notes |= {sid for harness, sid in state.annotations_held if harness == "codex"}
        # A busy store can leave refresh using cached notes. This board's
        # own rollout still needs a declaration before it can carry one.
        roots = codex_scan.unverified_roots()
        unverified = (state.codex_unverified | roots) & codex_notes
        undeclared = state.codex_undeclared
        if not codex_scan.incomplete:
            undeclared |= roots
        annotation_entries = annotation_file.without_codex_collisions(
            annotation_entries, collisions | unverified
        )
        harness_registry._hide_unmeasured_rates(out_sessions, self.harnesses)  # noqa: SLF001
        self._mark_unreachable_by_events(out_sessions)
        # Between dedupe and the sort, deliberately. Dedupe keys on
        # (harness, sid), which no overlay changes, and the sort ranks on `state`,
        # which an overlay does change: patching after the sort would leave a row
        # ranked by the state it no longer claims. The summary below is counted
        # from the patched rows for the same reason.
        history_fields = self._apply_overlays(out_sessions, now=now)
        stored_summaries = summary_store.load(config)
        summaries_by_key = {(entry.harness, entry.sid): entry for entry in stored_summaries.entries}
        for row in out_sessions:
            stored = summaries_by_key.get((str(row["harness"]), str(row["sid"])))
            row.update(
                summary_store.published(
                    stored,
                    available=stored_summaries.state == "ok",
                    checked=summary_store.last_checked(state, stored),
                )
            )
            row["summary"]["job"] = summary_jobs.published(
                self, str(row["harness"]), str(row["sid"])
            )
        # After dedupe, which keys on (harness, sid) and would otherwise decide
        # between two rows one of which carries the annotation. And AFTER the
        # overlays, which is the half that was wrong: identity is not patchable
        # so the ordering is safe either way, but the retraction inside this
        # pass compares a stored reading's end against `ended_at`, and nothing
        # in the runtime writes that field except `_apply_overlays`. Attaching
        # first meant every row read None and every `final` reading was
        # retracted, on every collection, with a sentence saying the end was no
        # longer published about an end published seconds later.
        board_rows._attach_annotations(  # noqa: SLF001
            out_sessions,
            annotation_entries,
            now=now if config.annotations_enabled else None,
            settle_sec=config.reading_settle_sec,
            held=state.annotations_held if config.annotations_enabled else frozenset(),
            codex_collisions=collisions,
            # Another locked check may have displaced a note since the filter.
            codex_unverified=unverified | (state.codex_unverified & codex_notes),
            codex_undeclared=undeclared | state.codex_undeclared,
            damaged=state.annotations_damaged,
            unproven=state.annotations_unproven if config.annotations_enabled else frozenset(),
            claude_owners=state.claude_transcript_owners if config.annotations_enabled else None,
            configured_prompt_bytes=settings.load(config).analyze_prompt_bytes
            if any(entry.get("prompt_sizing") for entry in annotation_entries)
            else None,
        )
        # After the overlays, which is load-bearing: a wait only an event knows
        # about is a wait, and reading the collector's state is what left the
        # overlay lane silent on every harness.
        #
        # Before the subtraction only by convention. `maybe_popup` consults the
        # dismissal store itself and returns before its own bookkeeping, so a
        # dismissed row records nothing under either ordering and nothing
        # observable changes if these two lines swap — measured, not assumed.
        # The order is kept because it is the one that stays correct if the gate
        # ever stops consulting the store.
        # Recorded from the patched rows, so what the store keeps is what the
        # board published rather than what a collector guessed, which is the
        # whole of the provenance rule. Before the subtraction deliberately: a
        # dismissal hides an alert, and an observation that happened still
        # happened — subtracting first would punch gaps in the history of any
        # session the reader ever cleared.
        self._notify_waits(out_sessions, generations, notify=notify)
        in_quiet = notifications.is_quiet_hours(config, now=now)
        stage_conditions = tripwires.collect(
            config,
            state,
            tripwires.sources_from_sessions(out_sessions),
            now,
            self.native_notifier(config.platform_name),
            self.popup_notifier,
            notify=notify and not in_quiet,
        )
        out_sessions, cleared = board_rows._subtract_dismissed(out_sessions, cleared_marks)  # noqa: SLF001
        self._settle_checkouts(out_sessions, history_fields, passive=passive)
        if notify and not in_quiet:
            reach.maybe_reach_nudge(config, state, out_sessions, now=now)
        declarations: dict[tuple[str, str], dict[str, str]] = getattr(
            self.overlays, "parent_declarations", dict
        )()
        declared_sessions.attach(out_sessions, declarations, config=config, now=now)
        board_rows._attach_cached_goals(config, out_sessions)  # noqa: SLF001
        sessions.assign_display_ids(config, out_sessions)
        out_sessions.sort(key=board_rows.row_order)
        active_sessions = [x for x in out_sessions if x["active"]]
        total_tasks = sum(x["total"] for x in out_sessions)
        total_done = sum(x["done"] for x in out_sessions)
        collection: Collection = {
            "tripwires": stage_conditions,
            "generated": now,
            "update_check": update_check.published(config),
            "ci_read": ci_read.setting(config),
            "window_hours": window_hours,
            # The trailing window every `rate_per_min` below is averaged over.
            # Published so a consumer can name the window it is ranking on
            # instead of hardcoding a figure that would go on reading "10 min"
            # the day this configuration changed it.
            "rate_window_sec": config.rate_window_sec,
            "show_all": show_all,
            "spacedock_enabled": config.spacedock_enabled,
            # How many rows this payload dropped because the reader marked them
            # handled. A count and not a flag on the rows: the tab title, the
            # gate queue and calm's idle clip all derive from `sessions`, and a
            # per-row flag is a thing each of them would have to remember.
            "cleared": cleared,
            # Which layer owns needs-input popups. Empty means the page should
            # raise its own; a backend name means the server already did.
            "native_notify": self.native_notifier(config.platform_name),
            "in_quiet_hours": in_quiet,
            "harnesses": harnesses,
            # The summary grant's own block. Not under `summary`, which already names the
            # board's counts, and not behind `annotate`, because the summary store does not
            # depend on the annotation store: docs/design-session-summary.md#job-and-grant-contract.
            "summaries": summary_jobs.board(config, now=now),
            "summary": {
                "needs_input": sum(1 for x in active_sessions if x["state"] == "needs_input"),
                "working": sum(1 for x in active_sessions if x["state"] == "working"),
                "rate_per_min": sum(
                    x["rate_per_min"] for x in active_sessions if x["rate_per_min"] is not None
                ),
                "active_sessions": len(active_sessions),
                "open_tasks": sum(x["open"] for x in out_sessions),
                "progress_pct": round(total_done * 100 / total_tasks) if total_tasks else 0,
                "total_tasks": total_tasks,
                "total_done": total_done,
            },
            "sessions": out_sessions,
            **self._attach_command_reports(out_sessions),
        }
        if config.dismissals_enabled:
            # The capability flag, keyed the way `usage_fetch` is: present exactly
            # when the store is live, so `--no-dismiss` leaves the page with no
            # control to offer rather than one that answers 503.
            collection["dismiss"] = True
        # Folded in rather than branched on here: `collect` sits on ruff's
        # complexity and statement caps, and an inline `if` puts it over both.
        # `annotate` is keyed the way `dismiss` is, and the page needs it because
        # `--no-annotations` promises no field at all rather than a field whose
        # every save answers 503.
        collection.update(
            {
                # The bound rides with the flag rather than being repeated
                # in the bundle: the counter beside each field says how
                # much room is left, and a page guessing that number tells
                # the reader their words fit when the store will clip them.
                **(
                    {
                        "annotate": True,
                        "annotate_cap": config.annotation_line_cap_chars,
                        "annotate_goal_cap": config.annotation_goal_cap_chars,
                        "reading_check": annotation_records.published_check(),
                        # Who reads each harness's sessions, and the words to
                        # show BEFORE the press, one route per harness on the
                        # board (DRC-4650). Not one board-wide disclosure: a
                        # Claude Code row and a Codex row may have different
                        # receivers, and a sentence naming the wrong one under
                        # a button that sends a reader's words is the failure
                        # the disclosure exists to prevent.
                        **board_rows._reading_permissions(config, out_sessions, now),  # noqa: SLF001
                        # The reader's running analyses, board-wide rather than
                        # per row so a job is never a session field or history
                        # (DRC-4686). A reload reads the job from here.
                        "reading_jobs": reading_jobs,
                        # The discard control's sentences, published for
                        # `reading_routes`' reason and one more: the
                        # success sentence claims something about the
                        # departure store, which the page never reads, so
                        # the page must not compose it (DRC-4561).
                        "annotate_discard": annotation_words.DISCARD_SENTENCES,
                        # The store's own sentence while it cannot be read, so
                        # no session reads as one nobody typed against.
                        "annotate_unreadable": annotation_file.store_notice(state),
                    }
                    if config.annotations_enabled
                    else {
                        "annotate": False,
                        "reading_check": annotation_records.ABSTENTION_CHECK_NOT_RUN,
                    }
                ),
                **self._ask_cards(now),
                # Called from inside the update rather than beside it because
                # `collect` sits on ruff's statement cap. It reads the store
                # once and both attaches the per-row sentences and returns the
                # board-wide counts.
                **self._delivery_fields(out_sessions),
                **self._copied_fields(out_sessions),
                **self._unasked_fields(out_sessions, annotation_entries, now=now, passive=passive),
                **history_fields,
                # Which page this process serves, so a tab left open across an
                # upgrade says to reload (regressions major 1, ui5).
                "build": self.frontend_build,
            }
        )
        if usage_supported:
            # Present even when empty: the page distinguishes "no quota data
            # yet" (key with no entries) from "nothing here publishes quota"
            # (no key), and only the former draws the band.
            collection["usage"] = sorted(usage, key=lambda u: str(u.get("harness", "")))
        if usage_fetch_active:
            # The fetcher's capability flag: present exactly when a discovered
            # harness's quota comes from the network fetcher. The page's
            # first-run disclosure banner keys on it, so it must never rise for
            # a disk-read provider or with the fetch disabled.
            collection["usage_fetch"] = True
        return collection

    def _delivery_fields(self, rows: list[Session]) -> dict[str, Any]:
        """Attach what became of each session's raises, and count the board's.

        One read of the store for both halves. Called after `_notify_waits`,
        which is what writes this collection's own outcomes: reading first
        would publish a board one raise behind its own notification on the very
        poll that raised it.

        Every row gets the keys, raised or not, for `_attach_annotations`'
        reason: a missing key renders as `undefined`, and an absence has to
        arrive as an absence carrying its own wording. `deliveries.published`
        owns every sentence so three surfaces cannot word it three ways.

        Bound on `(harness, sid)` with the same prefix rule
        `_attach_annotations` uses, and for the harder half of its reason. The
        gate and hook lanes record under the key the collector publishes, so
        those match exactly. The ASK lane records under the session id the
        caller sent, which for Claude is the whole UUID against a row carrying
        the eight-character transcript prefix: matching exactly orphaned every
        ask-lane outcome from the row it was raised about, so a question the
        reader had been alerted to showed no raise at all. A prefix can collide,
        and `deliveries.published` says so on the row rather than claiming it
        away.

        The counts come from the whole store rather than from these rows,
        because a raise whose session has since aged out of the window still
        happened. Two numbers and never one ratio: they answer different
        questions, and neither is a figure about what a person saw.
        """
        entries = deliveries.load(self.config)
        lane_reported_at = self.state.lane_reported_at
        for row in rows:
            harness, sid = str(row.get("harness") or ""), str(row.get("sid") or "")
            by_prefix = board_rows._identity_is_a_prefix(row)  # noqa: SLF001
            row.update(
                deliveries.published(
                    entries,
                    harness,
                    sid,
                    lane_reported_at=lane_reported_at,
                    by_prefix=by_prefix,
                )
            )
            # The same sentences again, narrowed to the lane that raises a
            # departure, because the flat keys above carry the LATEST raise of
            # ANY lane and four lanes write this store. A surface printing an
            # outcome BESIDE a departure reads this one; the session page's
            # NOTIFICATIONS block, which is about the notifications and not
            # about a departure, keeps the flat keys. One nested carrier rather
            # than seven more flat names, and it never enters session history,
            # so `history.PROMPT_TEXT_ALLOWLIST`'s reason for the flat
            # annotation fields does not reach it.
            row["delivery_departure"] = deliveries.published(
                entries,
                harness,
                sid,
                lane_reported_at=lane_reported_at,
                by_prefix=by_prefix,
                lane=unasked.LANE,
            )
        return {
            "delivery_counts": deliveries.counts(entries),
            # Board-wide, at the top of the payload, because that is what it is:
            # one report for the whole dashboard and never per session. The page
            # reads THIS key to decide whether its own lane has been reported
            # yet, so publishing it only on the rows left the page unable to
            # tell a server that has its report from one that has not, and it
            # posted a fresh report on every payload.
            "browser_lane": lane_reported_at > 0,
            "browser_lane_at": lane_reported_at or None,
        }

    def intent_revision(
        self,
        entries: tuple[annotation_records.Annotation, ...],
        raised: tuple[departures.Check, ...],
        *,
        now: float,
    ) -> str:
        """Identify the captured log inputs, including sessions off the board.

        This is an equality token, not the collection counter: unrelated
        activity must not refetch the reader's words. Both routes pass the
        inputs they already captured, so a concurrent save cannot label old
        rows with a new token. The day-cap boundary is the one time-dependent
        input to the log; the clock itself would invalidate it every render.
        """
        _mine, today = departures.counts(raised, "", "", since=now - departures.DAY_SEC)
        source = {
            "started": self.state.server_started,
            # Forgetting private check history alone leaves every visible log row unchanged.
            "annotations": [
                {k: v for k, v in entry.items() if k != "check_attempts"}
                if "check_attempts" in entry
                else entry
                for entry in entries
            ],
            "departures": raised,
            "session_cap": self.config.unasked_session_cap,
            "daily_cap": self.config.unasked_daily_cap,
            "day_exhausted": today >= self.config.unasked_daily_cap,
        }
        return hashlib.sha256(
            json.dumps(source, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()

    def _copied_fields(self, rows: list[Session]) -> dict[str, Any]:
        """Attach each row's messages recognised as a copied correction (DRC-4678).

        Adds no payload key: it is called from inside the update for the reason
        `_delivery_fields` is, `collect`'s statement cap.
        """
        copied_corrections.attach(self.config, self.state, rows)
        codex_holds.attach(self.config, rows)
        return {}

    def _unasked_fields(
        self,
        rows: list[Session],
        entries: tuple[annotation_records.Annotation, ...],
        *,
        now: float,
        passive: bool = False,
    ) -> dict[str, Any]:
        """Attach what the unasked lane raised, and start at most one reading.

        Every row gets the keys whether the lane is attached or not, for
        `_delivery_fields`' reason: a missing key renders as `undefined`, and an
        absence has to arrive as an absence carrying its own wording. With the
        lane off the sentence says nothing was checked, which is the honest
        answer and is deliberately not the same sentence as nothing departed.

        `consider` runs here, after the raises and the dismissal subtraction, so
        a session the reader has already marked handled is not read against
        their words behind their back. It does dictionary work and hands any
        reading to a worker.
        """
        # A collection can discover a new owner after it read the store.
        withheld = {
            (row.get("harness"), row.get("sid"))
            for row in rows
            if row.get("annotation_goal_unreadable")
        }
        entries = tuple(e for e in entries if (e["harness"], e["sid"]) not in withheld)
        stored = departures.load(self.config)
        for row in rows:
            row.update(unasked.published(self.config, stored, row, entries=entries, now=now))
        if not passive and self.unasked_lane is not None:
            self.unasked_lane.consider(
                self.state, [declared_sessions.model_row(row) for row in rows], entries, now=now
            )
        # The capability flag, keyed the way `dismiss` and `annotate` are:
        # present exactly when the lane is live, so a page with the switch off
        # draws nothing rather than a panel that never fills.
        return {
            **({"unasked": True} if self.unasked_lane is not None else {}),
            # Who an unasked check of each harness would reach, which is not the
            # Analyze route on a harness with no producer of its own (owner,
            # 2026-10-20). The page shows the Codex toggle from this, never from
            # `reading_routes`, so it asks only where the lane would send.
            **(
                {
                    "unasked_routes": {
                        harness: {**route, "disclosure_parts": reading_route.unasked_parts(route)}
                        for harness, route in reading_route.resolve_all(
                            (str(row.get("harness") or "") for row in rows),
                            config=self.config,
                            unasked=True,
                        ).items()
                    }
                }
                if self.unasked_lane is not None
                else {}
            ),
            "unasked_off_reason": "run-disabled"
            if self.config.model_calls_disabled
            else "not-requested",
            **(
                {"intent_revision": self.intent_revision(entries, stored, now=now)}
                if self.config.annotations_enabled
                else {}
            ),
        }

    def _history_fields(self, out_sessions: list[Session], *, now: float) -> dict[str, Any]:
        """Record this collection's transitions, and the payload keys they earn.

        Both halves here because the recording has to see the rows before the
        dismissal subtraction while the keys are added at payload assembly, and
        splitting them would put the ordering constraint in two places.
        """
        if self.history_lane is None:
            # One shape for both ways of not recording. The key is present
            # exactly when the store is on and a lane is attached, which is the
            # keying `dismiss` already uses: absent means the page draws
            # nothing, rather than an empty series a consumer has to tell apart
            # from a board on which nothing has happened yet. No lane is
            # `--diagnose`, and off is `--no-history`.
            return {}
        fields: dict[str, Any] = {}
        observed = self.history_lane.record(out_sessions, now=now)
        if self.config.history_enabled:
            # The observations this run has on record, oldest first. A payload
            # field rather than a row field: it is a series about sessions, not
            # a property of one, and adding it to the row would put it in every
            # consumer's declared field set for the sake of two panels.
            fields["history"] = observed
        notice = self.history_lane.notice()
        if notice is not None:
            # Which reset this run opened with, so the header can name it. A
            # corruption reset may be the user's disk; a version reset is ours,
            # and one message for both hides the difference.
            fields["history_reset"] = notice
        return fields

    def _ask_cards(self, now: float) -> dict[str, Any]:
        """The ask capability flag and its cards, or nothing at all.

        Keyed the way `dismiss` is, and for the same reason: absent means the
        page draws no control, so `--no-ask` leaves a reader with nothing to
        click rather than a button whose click answers 503.

        `pending` sweeps as it reads, and it returns only unresolved asks, so an
        answered card can never reappear on the board between the click and the
        poller collecting it. The sweep is no longer the only one: `register`
        sweeps too, because a collection is not guaranteed to happen and a
        registration is. What the coordinator does guarantee is that an
        outstanding ask forces collections while it lasts, which is what renders
        the card here with no browser tab open.
        """
        config, state = self.config, self.state
        if not config.ask_enabled:
            return {}
        return {
            "ask": True,
            "asks": [
                {
                    "id": ask.id,
                    "harness": ask.harness,
                    "session_id": ask.session_id,
                    "project": ask.project,
                    "question": ask.question,
                    "options": list(ask.options),
                    "question_sent_chars": ask.question_sent_chars,
                    "dropped_options": ask.dropped_options,
                    "age_sec": round(now - ask.created),
                }
                for ask in state.asks.pending(
                    now=now,
                    deadline=config.ask_deadline_sec,
                    retention=config.ask_retention_sec,
                )
            ],
        }

    def _notify_waits(
        self,
        out_sessions: list[Session],
        generations: dict[str, int],
        *,
        notify: bool = True,
    ) -> None:
        """Raise the native popup for every row that has just started waiting.

        Here rather than in a collector, and that is the amendment DRC-4192
        made to [R-5](docs/design-runtime-architecture.md#r-5). The one-layer rule —
        the server notifies where `native_notifier` names a backend, the browser
        where it does not — rested on the server firing for whatever the browser
        stood down for. It fired for Claude alone, because `maybe_popup` had one
        caller and it was Claude's collector, so on macOS a Codex row at a real
        gate alerted nobody at all. This is also the only place that sees a row's
        FINAL state: `_apply_overlays` runs after every collector has returned,
        so a wait reported by a hook POST and nothing else was silent even on
        Claude.

        The label comes from `self.harnesses`, the same source the payload's
        `harnesses` array is built from, so a popup and the board cannot disagree
        about what a harness is called. `harness_label` answers "" for anything
        the registry does not carry, and a row's harness is a registry key by
        construction; the key is echoed rather than a blank subject shipped, as
        the page's own session-row fallback does.

        Inactive rows are skipped, which is what `show_all` collections rest on:
        `--all` widens what is drawn, never what alerts.
        """
        if not notify:
            return
        for session in out_sessions:
            if not session.get("active"):
                continue
            harness, sid = str(session["harness"]), str(session["sid"])
            state = str(session.get("state") or "")
            notifications.maybe_popup(
                self.config,
                self.state,
                notifications.PopupSubject(
                    harness=harness,
                    label=self.harness_label(harness) or harness,
                    prefix=sid,
                    # The whole-subtree reading, the same field the dismissal
                    # subtraction below compares, so the popup gate and the row
                    # cannot lapse at different moments.
                    activity=float(session.get("last_activity") or 0.0),
                ),
                state,
                board_rows._wait_popup_body(session) if state == "needs_input" else None,  # noqa: SLF001
                expect_generation=generations.get(sid, 0),
                popup_notifier=self.popup_notifier,
            )

    def _mark_unreachable_by_events(self, out_sessions: list[Session]) -> None:
        """Disclose the rows no event can ever reach, before any overlay lands.

        Five of the fourteen harnesses are absent from `events.IDENTITY_NORMALIZERS`,
        so `events.parse` refuses their envelopes outright and their rows are read
        off disk and nothing else. That table by name and not "the event
        vocabulary", which is `EVENTS_BY_HARNESS` and holds three: six is right
        for the table this tests and wrong for the other one.

        Their idle rows therefore cannot say whether a turn ended, and without
        this an unmarked row would mean either "did not finish" or "cannot be seen
        from here" — the same collapse the retired `stale` gloss was admitting to.
        Both halves are [N-9](docs/design-needs-input.md#n-9) (DRC-4035): its
        **Marking on the stop itself** rejection is where the gloss was measured
        out, and its **Letting a collector infer completion** rejection is what
        this method implements — a guessed completion renders identically to a
        measured one, so the six disclose `scan-only` instead. The document and
        not the commits behind it, because the reason that decision exists is that a commit
        message and a comment held the measurement and neither is where a reader
        looks.

        Where the disclosure lands is `docs/design-scan-only-rows.md`. From
        39eb6fd (2026-08-21) to DRC-4473 it reached no pixel, which made both
        halves above true of the payload and false of the screen; the page now
        prints it on the row and on the session page.

        A property of the harness, not of this process, so it is stated whether or
        not a coordinator is attached. Written before `_apply_overlays` on
        purpose: an adapter harness's own overlay owns this field, and the two
        must not be able to disagree about one row.

        A Qwen Code row starts here too. Its hooks are ones the reader adds by hand, and its
        file records no turn end, so the statement is true of it until one of them arrives.
        """
        for session in out_sessions:
            harness = str(session["harness"])
            if harness == "qwen" or harness not in runtime_events.IDENTITY_NORMALIZERS:
                session["acquisition"] = runtime_events.ACQUISITION_SCAN

    def _settle_checkouts(
        self, out_sessions: list[Session], fields: dict[str, Any], *, passive: bool
    ) -> None:
        """Keep the file names of published rows alone, then ask for their next readings.

        On any collection but a passive one, a hook event's included. `reread_git` decides which
        readings are due.
        """
        work_left = fields.pop("work_left", {})
        published = {(row["harness"], row["sid"]) for row in out_sessions}
        named = [
            entry
            for entry in fields.pop("checkout_files", ())
            if (entry["harness"], entry["sid"]) in published
        ]
        if named:
            fields["checkout_files"] = named
        if passive or self.overlays is None:
            return
        for session in out_sessions:
            harness, sid = str(session["harness"]), str(session["sid"])
            if session["git_reading"] is not None:
                self.overlays.reread_git(harness, sid)
            elif (
                session["ended_at"]
                and (left := work_left.get((harness, sid)))
                and (folder := sessions.collected_folder(session))
            ):
                self.overlays.read_restored_end(harness, sid, session["ended_at"], left, folder)

    def _attach_command_reports(self, out_sessions: list[Session]) -> dict[str, Any]:
        enabled = self.config.irreversible_enabled and self.overlays is not None
        reports = self.overlays.command_reports() if enabled and self.overlays is not None else []
        for session in out_sessions:
            if enabled and session["harness"] in {"claude", "codex"}:
                session["command_reports"] = [
                    report
                    for report in reports
                    if (report["harness"], report["sid"]) == (session["harness"], session["sid"])
                ]
        return {
            "ends_observable": self.overlays is not None,
            "irreversible_enabled": enabled,
            **({"command_reports": reports} if enabled else {}),
        }

    def _apply_overlays(self, out_sessions: list[Session], *, now: float) -> dict[str, Any]:
        """Patch collected rows from the live overlay ledger, if one is attached.

        The row list is walked, not the ledger: an overlay can only ever reach a
        session a collector produced, so there is no path here by which one
        creates or removes a row. `note_rows` then reports the full key set back,
        which is what lets an unmatched overlay wait or expire rather than
        silently doing nothing forever.

        This is also the pass at which the row set becomes final — states
        patched, nothing yet subtracted — which is the only point the history may
        be recorded from. It returns the payload keys that recording earns rather
        than storing them on the instance, so `collect` gains no statement (it
        sits on ruff's statement cap) and no state to get stale.
        """
        # An optional in-process adapter is a capability, not evidence that this
        # session installed it. Only this run's reduced event patch earns a read.
        for session in out_sessions:
            if session["harness"] in _OPT_IN_ADAPTERS:
                session["source_gaps"] = [*session["source_gaps"], "block state"]
        source = self.overlays
        if source is None:
            # No ledger to patch from, but the history still records: `overlays`
            # is None forever under --no-events, and a store that went quiet on
            # that flag would be an off switch with a second, undocumented name.
            #
            # The session-end store is deliberately NOT read here, and that is
            # the opposite call from the history store's for a reason that is
            # written down: the coordinator is that store's only writer, so
            # under --no-events it is left alone in both directions and the
            # flag is documented as its off switch (decisions.md, DRC-4547).
            return self._history_fields(out_sessions, now=now)
        # Once per collection, like the delivery record, and after the branch
        # above so --no-events never opens the file.
        stored = runtime_ends.load(self.config)
        stored_ends = runtime_ends.restored(stored)
        named: list[dict[str, Any]] = []
        for session in out_sessions:
            harness, sid = str(session["harness"]), str(session["sid"])
            overlays = source.overlays_for(harness, sid)
            finished_at = source.finished_at(harness, sid)
            ended_at = source.ended_at(harness, sid) or self._restored_end(
                board_rows._work_activity(session),  # noqa: SLF001
                stored_ends.get((harness, sid), 0.0),
            )
            overlays, clears_wait = self._question_evidence(session, overlays, ended=bool(ended_at))
            git = source.git_for(harness, sid)
            # Written straight onto the row rather than reduced through the
            # patch: a target is not a display claim that an overlay could
            # dispute, and it must not become one — `PATCHABLE` is the set an
            # untrusted event may write, and the focus contract forbids echoing
            # a target through any of it.
            session["focusable"] = source.focusable(harness, sid)
            helper_states.settle_lease(self.state, session)
            if overlays or finished_at or ended_at or git is not None:
                patch = runtime_events.reduce_overlays(
                    overlays,
                    now=now,
                    own_activity=clears_wait,
                    # The whole-tree reading, subagents included, which is
                    # what retires a stop no `turn_started` ever follows. A
                    # parked parent with a running child is working, so idle
                    # cannot key on `own_activity` the way a wait does.
                    session_activity=board_rows._work_activity(session),  # noqa: SLF001
                    activity_grace_sec=self.config.overlay_wait_activity_grace_sec,
                    # Reduced rather than written straight onto the row, so the
                    # mark passes the same activity guard the idle overlay does
                    # even though it outlives the ledger that overlay lives in.
                    finished_at=finished_at,
                    # Reduced rather than written onto the row for the same
                    # reason, and it is a distinct argument rather than a reading
                    # of the one above because a turn stopping and a session id
                    # ending are different facts about a row (DRC-4036).
                    ended_at=ended_at,
                    work_in_flight_until=float(session.get("work_in_flight_until") or 0.0)
                    if harness == "claude"
                    else 0.0,
                    # Reduced rather than written onto the row for the reason the
                    # mark above is: a reading taken at a session end must still
                    # lose to any overlay saying the session is alive again.
                    git=None if git is None else (git.dirty, git.changed),
                    git_reading=None if git is None else git.published(),
                )
                if harness in _OPT_IN_ADAPTERS and patch.get("state") == "needs_input":
                    since = patch.get("blocked_since")
                    if isinstance(since, (int, float)):
                        # These adapters intentionally omit native prompt text.
                        # Sessions renders detail, not its separate wait clock.
                        duration = sessions.fmt_duration(max(0, now - since))
                        patch["state_detail"] = f"Waiting for input · {duration}"
                self._note_dispute(session, patch, overlays, now=now)
                runtime_events.apply_patch(session, board_rows._keep_wait_detail(session, patch))  # noqa: SLF001
                _name_files(named, session, git)
                board_rows._settle_stopped_session(session)  # noqa: SLF001
                if (
                    harness in _OPT_IN_ADAPTERS
                    and patch.get("acquisition") == runtime_events.ACQUISITION_EVENT
                ):
                    session["source_gaps"] = [
                        gap for gap in session["source_gaps"] if gap != "block state"
                    ]
            else:
                # No ledger for this row means nothing can be disagreeing with it.
                self._clear_dispute(harness, sid)
        collected = {(str(s["harness"]), str(s["sid"])) for s in out_sessions}
        source.note_rows(collected)
        # A session that vanishes mid-dispute reaches neither branch above, so
        # its episode would be held open forever, pinning a record the ring has
        # already evicted.
        with self.state.dispute_lock:
            for key in [k for k in self.state.dispute_episodes if k not in collected]:
                del self.state.dispute_episodes[key]
        history = self._history_fields(out_sessions, now=now)
        # Both are taken out again by `_settle_checkouts`.
        return {**history, "checkout_files": named, "work_left": runtime_ends.work_left(stored)}

    def _question_evidence(
        self, session: Session, overlays: list[Overlay], *, ended: bool
    ) -> tuple[list[Overlay], float]:
        """A row's overlays that still stand, and the time of the activity that clears a wait."""
        if session["harness"] not in {"omp", "qwen"}:
            return overlays, float(session.get("own_activity") or 0.0)
        # OMP can finish a parallel tool while a prompt is open, and Qwen runs a command beside
        # one. Only a later reader prompt can retire a missed dismissal.
        prompt_at = float(session.get("prompt_at") or 0.0)
        if session["harness"] == "omp":
            return overlays, prompt_at
        source, sid = self.overlays, str(session["sid"])
        heard = None if source is None else source.heard("qwen", sid)
        if heard is not None or ended:
            session["acquisition"] = None
            session["source_gaps"] = [gap for gap in session["source_gaps"] if gap != "block state"]
        # A prompt whose own hook arrived has already cleared what came before it. Its time says
        # nothing about a question asked after the clock was set back.
        told = 0.0 if heard is None else heard.prompted_at
        if told and prompt_at <= told + self.config.overlay_wait_activity_grace_sec:
            prompt_at = 0.0
        for overlay in overlays:
            if overlay.kind == runtime_events.OVERLAY_NEEDS_INPUT and qwen.question_abandoned(
                self.config, self.state, sid, overlay.arrival_seq, overlay.at
            ):
                if source is not None:
                    source.close_question("qwen", sid, overlay.arrival_seq)
                overlays = [other for other in overlays if other is not overlay]
        return overlays, prompt_at

    def _restored_end(self, activity: float, stored: float) -> float:
        """A session end an earlier run of this board observed, or 0.0.

        DRC-4547: the coordinator's memory of an end dies with its process, so a
        cold row reads the end back from the store the coordinator wrote through
        to. 0.0 keeps the coordinator's own meaning, NOT OBSERVED, and the value
        then rides `events.reduce_overlays` exactly as a live end does, so a live
        working or needs-input overlay still beats it.

        Guarded on the row's activity where a live end is not, and the
        difference is the point (decisions.md, DRC-4547). A live end is retired
        by `_lift_ended` the moment the id is seen in use again; an id
        `--resume`d while the board was down produced no event this process saw,
        so a write well after the end is the only tell. The grace is the
        reducer's own, because it absorbs the same ordering: a real end lands a
        few seconds after the last write (5.581 s in the a1 arm of
        docs/captures/claude/session-end-2.1.261-macos.jsonl).

        The tell is the row's activity as `_work_activity` reads it, which is
        wider than the parent transcript: on Claude it is the newest of the task
        file, the parent transcript's newest conversation record (DRC-4770), the
        subagent transcripts, the agent files and the child sessions
        (`collectors/claude.py`). So the exposure stated in
        SECURITY.md rather than solved covers all of them: a harness that writes
        any of those more than the grace after `SessionEnd` loses the restored
        end, and the row then reads as it does today, which is honest rather
        than wrong.
        """
        if not stored:
            return 0.0
        if activity > stored + self.config.overlay_wait_activity_grace_sec:
            return 0.0
        return stored

    def _omitted_end_probe(self) -> Callable[[str, str, float, float], bool]:
        source = self.overlays
        if source is None:
            return lambda *_: False

        @cache
        def stored_ends() -> dict[tuple[str, str], float]:
            return runtime_ends.restored(runtime_ends.load(self.config))

        def end_observed(harness: str, sid: str, now: float, activity: float) -> bool:
            ended_at = source.ended_at(harness, sid) or self._restored_end(
                activity, stored_ends().get((harness, sid), 0.0)
            )
            if not ended_at:
                return False
            # The omission has no row with its own activity stamp to settle a live wait.
            # Keep that wait capable of superseding a previous end.
            return bool(
                runtime_events.reduce_overlays(
                    source.overlays_for(harness, sid),
                    now=now,
                    ended_at=ended_at,
                    session_activity=activity,
                    activity_grace_sec=self.config.overlay_wait_activity_grace_sec,
                ).get("ended_at")
            )

        return end_observed

    def _note_dispute(
        self,
        session: Session,
        patch: Mapping[str, Any],
        overlays: list[Overlay],
        *,
        now: float,
    ) -> None:
        """Record an overlay overruling a collector that had found a wait.

        Only that direction. A collector Idle row an overlay promotes to Working
        is the ordinary path and says nothing, so counting it would bury the case
        this exists to find. See
        [N-6](docs/design-needs-input.md#n-6).

        One record per episode, not per collection. A disagreement stands until
        something changes it, and collections run at the memo floor, so recording
        each one made `dispute_total` count polls and let a single 90-second
        episode fill the ring on its own. An episode keeps its shape while the
        two states and the newest arrival sequence hold; anything else is a new
        fault and gets its own record.

        Records rather than decides: the patch is applied either way. Which side
        is right is not knowable here, and DRC-4095 and DRC-4097 are the same
        disagreement resolved the other way round.
        """
        key = (str(session["harness"]), str(session["sid"]))
        patched = patch.get("state")
        if session.get("state") != "needs_input" or patched not in {"working", "idle"}:
            self._clear_dispute(*key)
            return
        # Subagent overlays are excluded from the shape deliberately. They patch
        # no state, so a child starting or stopping changes the disagreement not
        # at all, but each is remembered under its own slot with a fresh
        # sequence. Counting them split one standing wait into a record per child
        # transition, on fan-outs, which DRC-4121 established are the sessions
        # most likely to be holding a prompt in the first place.
        shape = (
            "needs_input",
            str(patched),
            max(
                (o.arrival_seq for o in overlays if o.kind != runtime_events.OVERLAY_SUBAGENT),
                default=-1,
            ),
        )
        # Read before the lock, not inside it: `drop_counters` takes the
        # coordinator's lock, and nesting one under the other would make an
        # ordering load-bearing that nothing else in the file relies on.
        counters = self.overlays.drop_counters() if self.overlays else {}
        with self.state.dispute_lock:
            open_episode = self.state.dispute_episodes.get(key)
            if open_episode is not None and open_episode[0] == shape:
                record = open_episode[1]
                record["last_seen_at"] = now
                record["repeats"] = int(record["repeats"]) + 1
                return
            record = {
                "at": now,
                "last_seen_at": now,
                "repeats": 0,
                "harness": key[0],
                "sid": key[1],
                "collector_state": "needs_input",
                "overlay_state": patched,
                "own_activity": float(session.get("own_activity") or 0.0),
                "last_activity": float(session.get("last_activity") or 0.0),
                # The guard's own constant, so a record stays readable against a
                # build whose constant has since moved.
                "activity_grace_sec": self.config.overlay_wait_activity_grace_sec,
                "overlays": runtime_events.overlay_rows(overlays, now=now),
                # Reading 3 against reading 4 in
                # [N-5](docs/design-needs-input.md#n-5),
                # an envelope dropped versus never posted, is a counter comparison. The live
                # counters are
                # cumulative, so a record read tomorrow can only bracket itself
                # against its neighbours if it carries its own copy.
                "drop_counters": counters,
            }
            self.state.dispute_total += 1
            self.state.disputes.append(record)
            self.state.dispute_episodes[key] = (shape, record)

    def _clear_dispute(self, harness: str, sid: str) -> None:
        """Close a session's open episode, so the next one is a new record."""
        with self.state.dispute_lock:
            self.state.dispute_episodes.pop((harness, sid), None)

    def request_usage_fetch(self) -> bool:
        """Maybe start a background quota fetch; the gates live in `quota`.

        Called only from `/api/data` handling for requests that carry the
        page's consent — never from `collect`, which `--diagnose` also runs
        and which must stay free of network side effects.
        """
        return quota.request_fetch(
            self.config,
            self.state,
            clock=self.clock,
            diagnostic_sink=self.diagnostic_sink,
        )

    @property
    def snapshot(self) -> runtime_snapshot.Snapshot:
        """The runtime's published responses. Owned by state, not by this object."""
        return self.state.snapshot

    def collect_json(
        self, *, show_all: bool, passive: bool = False, codex_scan: codex.RolloutScan | None = None
    ) -> tuple[runtime_snapshot.Revision, bytes]:
        """The published response for one variant, collecting only if stale.

        Two locks, deliberately. `collect_memo_lock` is still held across
        collection, so ThreadingHTTPServer callers share one filesystem and
        SQLite scan rather than stampeding a cold entry. The snapshot's own lock
        is taken only to read or write the published tuple, so a slow reader can
        never block a collection and a collection can never block a reader.

        The freshness floor is `collect_memo_sec`, unchanged from the memo this
        replaced, so the worst-case staleness a `curl` or headless caller sees is
        exactly what it was before.
        """
        key: runtime_snapshot.SnapshotKey = (self.config.window_hours, show_all)
        published = self._fresh_snapshot(key)
        if published is not None:
            return published
        with self.state.collect_memo_lock:
            # Re-check under the lock: another thread may have collected while
            # this one waited, which is the whole point of holding it.
            published = self._fresh_snapshot(key)
            if published is not None:
                return published
            # Read before collecting: a clear while this collection runs means a
            # write it may have missed, so its body is not kept (DRC-4760).
            generation = self.snapshot.generation()
            stamp = row_progress.annotation_stamp(self.config) if self.state.row_progress else None
            with (
                codex.capture_owners() as owners,
                # Also for the folder of an end an earlier run stored, which this one must read.
                sessions.capture_folders(
                    enabled=self.config.plan_enabled or self.overlays is not None
                ) as captured,
                sessions.capture_edits(enabled=self.config.plan_enabled) as edited,
                store_coverage.capture(
                    enabled=self.config.plan_enabled,
                    end_observed=self._omitted_end_probe()
                    if self.config.plan_enabled and not show_all
                    else None,
                ) as coverage,
            ):
                # Keep the permission local to the request that wins the lock. A panel
                # may share the bytes, but must never launch the board's background work.
                if codex_scan is not None:
                    collection = self.collect(
                        show_all=show_all,
                        notify=not passive,
                        passive=passive,
                        codex_scan=codex_scan,
                    )
                elif passive:
                    collection = self.collect(show_all=show_all, notify=False, passive=True)
                else:
                    collection = self.collect(show_all=show_all)
            validate = row_progress.publish(collection, self.config, self.state, self.clock, stamp)
            # A footer check can find a collision the collector missed. Use its decision
            # before encoding the response and keep the generation fence for concurrent clears.
            withheld = self._write_footer_lines(
                collection, show_all=show_all, validate_progress=validate
            )
            snapshot_check = validate.prepare_snapshot(withheld) if validate else None
            # Whitespace alone can push a long history over the terminal's board limit.
            body = json.dumps(
                board_explanations.compact(collection, board_rows._BOARD_EXPLANATIONS),  # noqa: SLF001
                separators=(",", ":"),
            ).encode()
            if owners:
                board = codex.Board(body)
                board.owners = owners
                body = board
            built_at, built_monotonic = self.clock(), self.monotonic()
            waiting: runtime_snapshot.SessionWaits = ()
            if self.config.plan_enabled:
                labels = {row["key"]: row["label"] for row in collection.get("harnesses", ())}
                waiting = tuple(
                    (harness, sid, labels.get(harness) or harness)
                    for harness, sid in terminal_sessions.waiting_session_keys(collection)
                )
            revision, kept = self.snapshot.publish(
                key,
                body,
                now=built_at,
                monotonic_now=built_monotonic,
                generation=generation,
                validate=snapshot_check,
                waiting=waiting,
                coverage=runtime_snapshot.PlanCoverage(
                    collector_failed=self.config.plan_enabled
                    and (
                        coverage.incomplete
                        or any(harness.get("error") for harness in collection.get("harnesses", ()))
                    ),
                    aged_out_unended=coverage.aged_out_unended,
                    unread_stores=tuple(sorted(coverage.unread_stores)),
                ),
                folders=tuple(
                    (
                        row["harness"],
                        row["sid"],
                        captured[id(row)][1] if id(row) in captured else "",
                        row.get("ended_at") is not None,
                    )
                    for row in (collection.get("sessions", ()) if self.config.plan_enabled else ())
                    if id(row) in captured or row.get("ended_at") is None
                ),
                edits=tuple(
                    (row["harness"], row["sid"], edited[id(row)][1])
                    for row in (collection.get("sessions", ()) if self.config.plan_enabled else ())
                    if id(row) in edited and row.get("ended_at") is None
                ),
                prompts=tuple(
                    (
                        row["harness"],
                        row["sid"],
                        row.get("first_prompt") or "",
                        row.get("last_prompt") or "",
                    )
                    for row in (collection.get("sessions", ()) if self.config.plan_enabled else ())
                    if isinstance(row.get("first_prompt") or "", str)
                    and isinstance(row.get("last_prompt") or "", str)
                ),
            )
            # Only a freshly minted revision that was kept is worth announcing. A
            # warm reuse returns above without reaching this line, so a connected
            # client is never woken for a state it already has; and a body that
            # crossed a clear is never served again, so a tab woken for it would
            # fetch the next collection instead (owner, 2026-10-02: two of one
            # save's four GETs). The next kept collection announces.
            if kept and not passive:
                self.state.streams.publish(revision)
                session_outline.observe_ends(
                    self.config, self.state, collection.get("sessions", ())
                )
                if self.warm_row_progress is not None:
                    self.warm_row_progress(collection)
            return revision, body

    def _write_footer_lines(
        self,
        collection: Collection,
        *,
        show_all: bool,
        validate_progress: row_progress.Validation | None,
    ) -> frozenset[str]:
        """Get the footer's withheld levels while updating its files on the default variant.

        `show_all` carries old rows, which would count waits the board does not show.
        """
        writer = self.footer_lines
        if writer is None:
            return frozenset()
        with contextlib.suppress(Exception):
            if show_all:
                return writer.withheld_progress()
            return writer.update(
                collection,
                self.clock(),
                validate_progress=validate_progress.proofs_hold if validate_progress else None,
                validate_stores=validate_progress.stores_hold if validate_progress else None,
                validate_prefixes=(
                    lambda: self._footer_prefixes.unambiguous(validate_progress.claude_paths)
                )
                if validate_progress
                else None,
                on_progress_change=self.snapshot.clear,
            )
        return frozenset()

    def _fresh_snapshot(
        self, key: runtime_snapshot.SnapshotKey
    ) -> tuple[runtime_snapshot.Revision, bytes] | None:
        """The published entry for `key` if it is inside the floor, else None."""
        return self.snapshot.fresh(
            key,
            now=self.clock(),
            max_age=self.config.collect_memo_sec,
            monotonic_now=self.monotonic(),
        )
