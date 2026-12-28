"""One focused session's context as the server assembles it: drift, lease, prompts and CI."""

from __future__ import annotations

import copy
import hashlib
import json
import threading
from typing import TYPE_CHECKING, Any, cast

from compass_runtime import (
    annotation_file,
    annotation_prompts,
    annotation_records,
    board_explanations,
    ci_read,
    claude_checks,
    codex_goal_sources,
    codex_holds,
    compass_turns,
    copied_corrections,
    drift_view,
    focused_reading,
    git_status,
    live_estimate,
    live_lease,
    message_events,
    press_checks,
    reading_policy,
    reading_records,
    reading_wording,
    record_pages,
    row_progress,
    transcript_lookup,
    transcript_words,
)
from compass_runtime import io as runtime_io
from compass_runtime import project_context as runtime_project_context
from compass_runtime import reading_jobs as runtime_reading_jobs
from compass_runtime import records as runtime_records
from compass_runtime import state as runtime_state

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping


def _session_context(
    application: Any,
    row: dict[str, Any],
    reach: message_events.PressWindow | None = None,
) -> dict[str, Any]:
    """One session's project context, without refreshing anything.

    `reach` is an Analyze press's own request to read the session's messages back to its window
    start; every other caller leaves it unset and reads the 400,000-byte tail as before.
    """
    context = runtime_project_context.collect(
        application.config,
        application.state,
        [row],
        str(row.get("project_key") or row.get("project") or ""),
        now=application.clock(),
        refresh=False,
        focus=(str(row.get("harness")), str(row.get("sid"))),
        model_consent=False,
        message_reach=reach,
    )
    marked = compass_turns.mark(application.config, application.state, context, [row])
    marked = copied_corrections.mark(marked, [row])
    return codex_holds.mark(application.config, marked)


_with_message_ordinals = focused_reading.with_message_ordinals


_LEASES_LOCK = threading.Lock()


def _lease_row(application: Any, harness: str, sid: str) -> dict[str, Any] | None:
    """The row for a lease, or a marker where the board lists the session twice.

    Which of two rows is the session is not known, so the ticker skips the check and keeps the lease
    rather than ending it as though the session had gone.
    """
    for show_all in (False, True):
        _, body = application.collect_json(show_all=show_all)
        rows = [
            row
            for row in board_explanations.expand(json.loads(body))["sessions"]
            if row.get("harness") == harness and row.get("sid") == sid
        ]
        if rows:
            return (
                rows[0] if len(rows) == 1 else {"harness": harness, "sid": sid, "ambiguous": True}
            )
    return None


def _published_row_of(application: Any, harness: str, sid: str) -> dict[str, Any] | None:
    """This session's row as the board publishes it, which is after `_apply_overlays`.

    The default variant first, which is warm within `collect_memo_sec`, and the all-sessions one
    only when the default lacks the row.
    """
    for show_all in (False, True):
        _, body = application.collect_json(show_all=show_all)
        rows = [
            row
            for row in board_explanations.expand(json.loads(body))["sessions"]
            if row.get("harness") == harness and row.get("sid") == sid
        ]
        if rows:
            return rows[0] if len(rows) == 1 else None
    return None


def _lease_inputs(
    application: Any, harness: str, sid: str, row: Mapping[str, Any]
) -> live_lease.Inputs | None:
    """What one Live monitor check reads for a session: transcript, record, goal, estimate."""
    config = application.config
    if not config.annotations_enabled:
        return None
    transcript = transcript_lookup.resolve_transcript(config, application.state, harness, sid)
    if not transcript:
        return None
    entry = annotation_file.find(annotation_file.active(config, application.state), harness, sid)
    saved = live_estimate.saved_intent(row)
    facts = _facts_of(_session_context(application, dict(row)))
    floor = annotation_prompts.direction_floor(entry, row)
    estimate = live_estimate.for_session(
        config,
        row,
        transcript,
        facts,
        floor=floor,
        now=application.clock(),
        remotes=application.state.ci_remotes,
    )
    words = " ".join(part for part in (saved.goal, *saved.lines) if part.strip())
    return live_lease.Inputs(transcript, facts, words if saved.saved else "", estimate)


def _held_leases(application: Any, keys: frozenset[str]) -> None:
    """Tell the transcript owner map which Claude ids a lease holds, so their history stays."""
    application.state.claude_lease_sids = frozenset(
        sid for harness, _, sid in (key.partition(":") for key in keys) if harness == "claude"
    )


def _live_leases(application: Any) -> live_lease.Leases:
    """The application's lease table, made on first use."""
    with _LEASES_LOCK:
        if not isinstance(application.live_leases, live_lease.Leases):
            application.live_leases = live_lease.Leases(
                application.config,
                clock=application.clock,
                row_for=lambda harness, sid: _lease_row(application, harness, sid),
                inputs_for=lambda harness, sid, row: _lease_inputs(application, harness, sid, row),
                diagnostic_sink=application.diagnostic_sink,
                # A table made after the server closed runs no ticker.
                start_thread=not application.live_leases_closed,
                on_held=lambda keys: _held_leases(application, keys),
            )
        leases: live_lease.Leases = application.live_leases
        return leases


def _with_lease(
    application: Any, context: dict[str, Any], rows: list[dict[str, Any]], focus: tuple[str, str]
) -> dict[str, Any]:
    """The focused session's Live monitor lease, on `sources.work` and on no row.

    Read with the row's own `ended_at`, which is after the overlay pass, so a session that has
    ended ends its lease here as it does on the ticker's next pass.
    """
    harness, sid = focus
    if harness != live_lease.HARNESS:
        return context
    row = next((r for r in rows if (r.get("harness"), r.get("sid")) == focus), None)
    if row is None:
        return context
    published = _live_leases(application).state(harness, sid, ended=bool(row.get("ended_at")))
    return _attach_lease(context, published)


def _attach_lease(context: dict[str, Any], published: Mapping[str, Any]) -> dict[str, Any]:
    raw_sources = context.get("sources")
    sources: dict[str, Any] = raw_sources if isinstance(raw_sources, dict) else {}
    raw_work = sources.get("work")
    work: dict[str, Any] = dict(raw_work) if isinstance(raw_work, dict) else {}
    work["live_monitor"] = published
    return {**context, "sources": {**sources, "work": work}}


def _remember_progress(
    application: Any,
    row: dict[str, Any],
    memo: row_progress.Memo | None,
    on_progress_change: Callable[[], None] | None,
) -> None:
    changed = row_progress.remember(
        application.config, application.state, row_progress.identity(row), memo
    )
    if on_progress_change is None:
        if changed or (memo and memo.token != row.get("stored_progress")):
            application.snapshot.progress_changed()
    elif changed:
        on_progress_change()


def _drift_context(context: dict[str, Any], row: dict[str, Any]) -> dict[str, Any]:
    """Keep the focused scan and other inputs shared by derivation and the cache key."""
    raw_sources = context.get("sources")
    sources = raw_sources if isinstance(raw_sources, dict) else {}
    raw_work = sources.get("work")
    work = raw_work if isinstance(raw_work, dict) else {}
    raw_semantic = context.get("semantic")
    semantic = raw_semantic if isinstance(raw_semantic, dict) else {}
    work_inputs = {
        key: work.get(key) for key in ("omitted", "line_requests", "analysis_levels", "live_levels")
    }
    scan = drift_view.work_row(context, "tool_reports", row)
    work_inputs["tool_reports"] = [scan] if scan is not None else []
    monitor = work.get("live_monitor")
    work_inputs["live_monitor"] = (
        {"on": monitor.get("on"), "level": monitor.get("level")}
        if isinstance(monitor, dict)
        else None
    )
    return {
        "semantic": {"facts": semantic.get("facts")},
        "sources": {"work": work_inputs},
    }


def _cites_helper(row: dict[str, Any], context: dict[str, Any]) -> bool:
    assessment = runtime_records.as_dict(row.get("annotation_assessment"))
    if assessment.get("revision_read") != row.get("annotation_revision"):
        return False
    ids = {
        f["fact_id"]
        for f in _facts_of(context)
        if isinstance(f, dict)
        and f.get("subject") == "helper"
        and isinstance(f.get("fact_id"), str)
    }
    return bool(ids) and any(
        reading_records.is_outcome_line(key)
        and isinstance(line, dict)
        and line.get("result") == reading_wording.RESULT_CONSISTENT
        and isinstance(line.get("cites"), (list, tuple))
        and any(isinstance(c, str) and c in ids for c in line["cites"])
        for key, line in runtime_records.as_dict(assessment.get("criteria")).items()
    )


def _replay_helpers(
    application: Any, row: dict[str, Any], context: dict[str, Any], path: str | None = None
) -> dict[str, str]:
    if not _cites_helper(row, context):
        return {}
    lines = tuple(
        str(row.get(f"annotation_line_{i}") or "")
        for i in range(1, reading_records.MAX_OUTCOME_LINES + 1)
    )
    return press_checks.local_helpers(
        application.config, application.state, row, _facts_of(context), lines, path=path
    )


def _helper_sources(
    application: Any, focus: tuple[str, str]
) -> tuple[row_progress.Transcript, ...]:
    config, state = application.config, application.state
    harness, sid = focus
    path = transcript_lookup.resolve_transcript(config, state, harness, sid)
    if not path:
        return ()
    children = (
        transcript_lookup.codex_child_rollouts(config, state, path)
        if harness == "codex"
        else claude_checks._subagent_transcripts(path)  # noqa: SLF001 - stamp exactly the streams the join reads
    )
    stamps = []
    for source in (path, *children):
        stamp = row_progress.transcript(source)
        if stamp is None:
            return ()
        stamps.append(stamp)
    return tuple(stamps)


def _with_drift_view(  # noqa: C901, PLR0913 - the panel needs the exact record page used for numbering
    application: Any,
    context: dict[str, Any],
    payload: dict[str, Any],
    focus: tuple[str, str],
    project: str,
    cursor_key: bytes,
    transcript_at_start: row_progress.Transcript | None = None,
    *,
    panel_page: dict[str, Any] | None = None,
    on_progress_change: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """The focused session's Drift card answer and the source of the Sessions progress memo.

    The page's own derivation (`drift_view`), held to the page by a parity check, so a terminal
    prints what the card shows and not what the server's published fields alone would say: a level
    the page withholds, a departure it demotes, an earlier departure it keeps in view. The
    reading route's `_session_context` still receives no level
    ([DEC-26](docs/design-reading-a-session.md#dec-26-four-drift-levels-and-a-live-estimate-after-every-turn)).

    Called after `_with_lease`, because the view reads the lease, the levels and the line requests,
    and after the copied and Compass-turn marks and the ordinals, because it counts and numbers the
    facts as marked. Unlike `_with_levels` it has no harness gate: Codex gets its line states,
    departures and earlier departures, and no level, which is what the page shows for the same
    reading. It can never cost the page its context: a view it cannot derive is explicitly
    unavailable.
    """

    def attach(view: dict[str, Any]) -> dict[str, Any]:
        raw_sources = context.get("sources")
        sources = raw_sources if isinstance(raw_sources, dict) else {}
        raw_work = sources.get("work")
        work = dict(raw_work) if isinstance(raw_work, dict) else {}
        work["drift_views"] = [copy.deepcopy(view)]
        return {**context, "sources": {**sources, "work": work}}

    harness, sid = focus
    unavailable = {"harness": harness, "sid": sid, "state": "unavailable"}
    matching = [
        row
        for row in payload.get("sessions", [])
        if row.get("harness") == harness
        and row.get("sid") == sid
        and project
        in {str(row.get("project_key") or row.get("project") or ""), str(row.get("project") or "")}
    ]
    if len(matching) != 1:
        shown_harness, shown_sid = runtime_project_context.masked_focus(focus)
        return attach(
            {
                **unavailable,
                "harness": shown_harness,
                "sid": shown_sid,
                "reason": "identity-not-unique",
            }
        )
    row = matching[0]
    record: list[dict[str, Any]] | None = None
    try:
        page = _record_page(
            application,
            matching,
            harness,
            sid,
            cursor_key=cursor_key,
            limit=record_pages.PAGE_SIZE,
            before=None,
        )
        record = page["entries"] if page.get("state") == "ok" else None
        if panel_page is not None and record is not None:
            panel_page.update(page)
    except Exception as exc:  # noqa: BLE001 - the page without its record still shows the context
        runtime_io.diag(
            f"Compass: the session record could not be read for the drift view "
            f"({exc.__class__.__name__}).",
            application.diagnostic_sink,
        )
    try:
        # Pass the exact derivation inputs as well as digesting them. Collector age/turn clocks
        # must not rebuild an unchanged reading, and a new dependency must enter this projection.
        session, inputs = row_progress.derive_inputs(row, payload)
        keyed_context = _drift_context(context, row)
        # Assignments can change while every published fact stays the same.
        assessment = row.get("annotation_assessment")
        sources = _helper_sources(application, focus) if _cites_helper(row, context) else ()
        digest = hashlib.sha256(
            json.dumps([session, inputs, keyed_context, record, sources], sort_keys=True).encode()
        ).hexdigest()
        state = application.state
        with state.drift_view_lock:
            view = state.drift_view_cache.get(digest)
        if view is None:
            helpers = _replay_helpers(application, row, context, sources[0].path) if sources else {}
            if sources and sources != _helper_sources(application, focus):
                helpers = {}
            view = drift_view.derive(
                json.loads(json.dumps(session)), inputs, keyed_context, record, helper_lines=helpers
            )
            with state.drift_view_lock:
                runtime_state.bounded_put(
                    state.drift_view_cache,
                    digest,
                    view,
                    limit=min(128, application.config.max_cache_entries),
                )
        if isinstance(assessment, dict) and any(
            isinstance(f, dict) and f.get("subject") == "helper" for f in _facts_of(context)
        ):
            view = {**view, "read_at": assessment.get("read_at")}
        memo = None
        if transcript_at_start is not None:
            memo = row_progress.make_memo(
                row,
                row_progress.key(row, session, inputs),
                transcript_at_start,
                row_progress.token(view) if record is not None else None,
                application.clock(),
                on_track=record is not None and row_progress.stored_on_track(view),
            )
    except Exception as exc:  # noqa: BLE001 - an unavailable view costs no context
        memo = None
        view = {**unavailable, "reason": "derivation-failed"}
        runtime_io.diag(
            f"Compass: the drift view could not be derived ({exc.__class__.__name__}).",
            application.diagnostic_sink,
        )

    try:
        _remember_progress(application, row, memo, on_progress_change)
    except Exception as exc:  # noqa: BLE001 - a board update cannot undo the page's answer
        runtime_io.diag(
            f"Compass: row progress could not be updated ({exc.__class__.__name__}).",
            application.diagnostic_sink,
        )
    return attach(view)


def _with_levels(
    application: Any,
    context: dict[str, Any],
    rows: list[dict[str, Any]],
    focus: tuple[str, str],
    project: str,
    *,
    with_live: bool = True,
) -> dict[str, Any]:
    """The focused session's project context with its two drift levels (DRC-4696, DRC-4695).

    On this route alone, the page's: `_session_context` is what the reading
    route and the unasked lane read, and neither is given a level (item 5 of
    [DEC-26](docs/design-reading-a-session.md#dec-26-four-drift-levels-and-a-live-estimate-after-every-turn)).
    With annotations off there are no saved words to estimate against, and no
    reading either.
    """
    config = application.config
    harness, sid = focus
    # The project too, as `project_context` selects it: under another project the
    # context holds none of the session's facts, so its later directions read none.
    matching = [
        r
        for r in rows
        if r.get("harness") == harness
        and r.get("sid") == sid
        and project
        in {str(r.get("project_key") or r.get("project") or ""), str(r.get("project") or "")}
    ]
    if (
        harness not in live_estimate.HARNESSES
        or not config.annotations_enabled
        or len(matching) != 1
    ):
        return context
    row = matching[0]
    entry = annotation_file.find(annotation_file.active(config, application.state), harness, sid)
    floor = annotation_prompts.direction_floor(entry, row)
    raw_sources = context.get("sources")
    sources: dict[str, Any] = raw_sources if isinstance(raw_sources, dict) else {}
    raw_work = sources.get("work")
    work: dict[str, Any] = dict(raw_work) if isinstance(raw_work, dict) else {}
    work.update(focused_reading.stored_work(application, context, row, entry))
    transcript = (
        transcript_lookup.resolve_transcript(config, application.state, harness, sid)
        if with_live
        else None
    )
    if transcript:
        live = live_estimate.for_session(
            config,
            row,
            transcript,
            _facts_of(context),
            floor=floor,
            now=application.clock(),
            remotes=application.state.ci_remotes,
        )
        work["live_levels"] = [live]
    return {**context, "sources": {**sources, "work": work}}


def assemble_project_drift(  # noqa: PLR0913 - the background pass batches progress changes
    application: Any,
    collected: dict[str, Any],
    project: str,
    focus: tuple[str, str] | None,
    cursor_key: bytes,
    *,
    refresh: bool = False,
    model_consent: bool = False,
    goal_call: reading_policy.GoalCall | None = None,
    with_lease: bool = True,
    panel_page: dict[str, Any] | None = None,
    on_progress_change: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Assemble the page context, including its focused reading view when requested.

    Marks and ordinals precede levels and lease state. The view then merges the newest record
    page. The reading route's `_session_context` still receives no levels.
    """
    rows = collected["sessions"]
    transcript_at_start = None
    if focus is not None and collected.get("annotate") and not collected.get("annotate_unreadable"):
        matching = [row for row in rows if row_progress.identity(row) == focus]
        if len(matching) == 1 and row_progress.eligible(matching[0]):
            path = transcript_lookup.resolve_transcript(
                application.config, application.state, *focus
            )
            transcript_at_start = row_progress.transcript(path) if path else None
    result = runtime_project_context.collect(
        application.config,
        application.state,
        rows,
        project,
        now=application.clock(),
        refresh=refresh,
        focus=focus,
        model_consent=model_consent,
        goal_call=goal_call,
        # A pending summary previews history and saves it only with the accepted family.
        update_history=with_lease and panel_page is None and goal_call is None,
    )
    result = copied_corrections.mark(result, rows)
    result = codex_holds.mark(application.config, result, publish_versions=True)
    if focus is not None:
        result = compass_turns.mark(
            application.config,
            application.state,
            result,
            [row for row in rows if (row.get("harness"), row.get("sid")) == focus],
        )
        result = _with_message_ordinals(application, result, focus)
        result = _with_levels(application, result, rows, focus, project, with_live=with_lease)
        if with_lease:
            result = _with_lease(application, result, rows, focus)
        result = _with_drift_view(
            application,
            result,
            collected,
            focus,
            project,
            cursor_key,
            transcript_at_start,
            panel_page=panel_page,
            on_progress_change=on_progress_change,
        )
    return result


class FooterMonitorSource:
    """The footer's serving-only bridge to existing monitor leases."""

    def __init__(self, application: Any) -> None:
        self.application = application

    def state(self, row: Mapping[str, Any]) -> Mapping[str, Any]:
        leases = self.application.live_leases
        if leases is None:
            return {"on": False}
        published: Mapping[str, Any] = leases.state(
            str(row["harness"]), str(row["sid"]), ended=bool(row.get("ended_at"))
        )
        return published


def _read_ci(
    application: Any,
    row: dict[str, Any],
    entry: annotation_records.Annotation,
    transcript: str,
    facts: list[Any],
    hooks: runtime_reading_jobs.Hooks,
) -> dict[str, Any] | None:
    """`_bind_and_read_ci`, which can never cost the reader their reading.

    The checks are an extra read beside the one the reader pressed for, and a reading's capacity
    is spent after this returns, so an unexpected failure here is no reason to lose the press.
    """
    try:
        return _bind_and_read_ci(application, row, entry, transcript, facts, hooks)
    except Exception as exc:  # noqa: BLE001 - the read is best effort; the reading goes ahead without it
        runtime_io.diag(
            f"Compass: the pull request check read failed ({exc.__class__.__name__}).",
            application.diagnostic_sink,
        )
        return None


def _bind_and_read_ci(
    application: Any,
    row: dict[str, Any],
    entry: annotation_records.Annotation,
    transcript: str,
    facts: list[Any],
    hooks: runtime_reading_jobs.Hooks,
) -> dict[str, Any] | None:
    """The bound pull request's CI checks, read from GitHub or GitLab on this press, or None.

    Runs only inside an admitted Analyze job, so the pause, the cap and `--no-observer-model`
    have already refused the press before this launches anything, and `ci_read.setting` is
    the off switch beside them. Nothing here is reached from the Live monitor, the live
    estimate, a summary, the unasked lane or `--diagnose`.
    [DEC-30](docs/design-reading-a-session.md#dec-30-compass-may-read-a-pull-requests-ci-state-when-the-reader-presses-analyze)
    """
    config = application.config
    harness = str(row.get("harness"))
    if config.model_calls_disabled or ci_read.setting(config) != ci_read.SETTING_ON:
        return None
    folder = (
        runtime_project_context.session_folder(config, application.state, harness, transcript)
        if transcript
        else ""
    )
    identity = ci_read.probe_session(config, folder)
    links, pushes = (
        ci_read.scan_records(config, transcript) if harness == "claude" and transcript else ((), ())
    )
    goal = row.get("session_goal")
    revisions = entry["revisions"]
    binding = ci_read.bind(
        [
            str(goal.get("text") or "") if isinstance(goal, dict) else "",
            str(revisions[-1]["goal"]) if revisions else "",
        ],
        links,
        pushes,
        (identity.host, identity.repository) if identity else ("", ""),
    )
    # Last, so a Cancel that landed while the folder and the records were read launches nothing.
    if binding is None or hooks.cancelled():
        return None
    if not folder:
        # No recorded folder means no commit to match the pull request's head to, so nothing a
        # launch could read would settle anything. Said, rather than left to look like no read.
        return ci_read.refused(
            binding,
            ci_read.ERROR_NO_FOLDER,
            session_head="",
            caution=False,
            now=application.clock(),
        )
    if identity is None:
        # A folder whose commit cannot be read never matches the pull request's head, so a launch
        # could settle nothing either. Said, rather than left to look like a read that found no
        # pass.
        return ci_read.refused(
            binding,
            ci_read.ERROR_NO_COMMIT,
            session_head="",
            caution=False,
            now=application.clock(),
        )
    written = (
        str(fact.get("summary") or "")
        for fact in facts
        if isinstance(fact, dict)
        and fact.get("type") == reading_records.TOOL_REPORT_TYPE
        and fact.get("subject") == reading_records.WRITE_SUBJECT
    )
    return ci_read.read(
        binding,
        session_head=identity.head,
        caution=ci_read.changed_ci_configuration(written),
        now=application.clock(),
        floor=ci_read.FLOOR,
        on_spawn=hooks.ci_spawned,
        # A merged pull request counts when its merge commit is in the folder's own history: a
        # stack merged into the session's branch has a head no folder will ever be on again.
        contains=lambda commit: git_status.is_ancestor(
            folder, commit, identity.head, timeout_sec=config.git_probe_timeout_sec
        ),
    )


def _prompt_facts(
    application: Any,
    row: Mapping[str, Any],
    facts: list[Any],
    coverage: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Verify this session's person words from the native source when the menu opens."""
    harness, sid = str(row.get("harness") or ""), str(row.get("sid") or "")
    wanted = {"harness": harness, "sid": sid}
    path = transcript_lookup.resolve_transcript(application.config, application.state, harness, sid)
    if not path:
        source = []
    elif harness == "codex":
        source = codex_goal_sources.prompt_facts(
            application.config, application.state, path, sid, coverage
        )
    else:
        source = transcript_words.transcript_user_facts(
            application.config,
            application.state,
            path,
            harness,
            sid,
            goal_choices=True,
            coverage=coverage,
        )
    copied_ids = {
        fact.get("fact_id")
        for fact in facts
        if isinstance(fact, dict)
        and fact.get(reading_records.COPIED_FLAG) is True
        and fact.get("source_session") == wanted
    }
    ambiguous = coverage.pop("ambiguous_facts", []) if coverage is not None else []
    marked = copied_corrections.mark({"semantic": {"facts": [*source, *ambiguous]}}, [row])
    sources, versions = codex_holds.classify_facts(
        application.config,
        marked["semantic"]["facts"],
        focused_sid=sid if coverage is not None and harness == "codex" else None,
    )
    if coverage is not None and sid in versions:
        coverage["hold_version"] = versions[sid]

    def eligible(items: list[Any]) -> list[dict[str, Any]]:
        return [
            fact
            for fact in items
            if fact.get("source_session") == wanted
            and fact.get("fact_id") not in copied_ids
            and fact.get(codex_holds.HELD_FLAG) is not True
            and reading_records.author_of(fact) == reading_records.AUTHOR_PERSON
        ]

    if coverage is not None and annotation_prompts.prompt_choices(
        row,
        eligible(sources[len(source) :]),
        application.config.annotation_goal_cap_chars,
    ):
        coverage["ambiguous"] = True
    return eligible(sources[: len(source)])


def _with_prompt_choices(
    application: Any,
    context: dict[str, Any],
    rows: list[dict[str, Any]],
    focus: tuple[str, str],
    project: str,
) -> dict[str, Any]:
    """The focused session's own prompts a reader may adopt, as `prompt_choices` (Q7).

    Before `for_page`, which drops each message's whole words: the choices
    are built from them here, clipped to the goal's cap, and the words
    themselves still never reach the page. `[]` when annotations are off, on a
    harness no prompt is adopted from, or when the row is not in this project.
    """
    harness, sid = focus
    matching = [
        r
        for r in rows
        if r.get("harness") == harness
        and r.get("sid") == sid
        and project
        in {str(r.get("project_key") or r.get("project") or ""), str(r.get("project") or "")}
    ]
    coverage: dict[str, Any] = {"state": "unavailable", "bound": None}
    choices = (
        annotation_prompts.prompt_choices(
            matching[0],
            _prompt_facts(application, matching[0], _facts_of(context), coverage),
            application.config.annotation_goal_cap_chars,
        )
        if application.config.annotations_enabled and len(matching) == 1
        else []
    )
    latest = (
        _latest_prompt_offer(application, matching[0])
        if application.config.annotations_enabled and len(matching) == 1
        else None
    )
    return {
        **context,
        "prompt_choices": sorted(choices, key=lambda choice: -choice["at"]),
        "prompt_scan": {
            "state": coverage["state"],
            "bound": coverage["bound"],
            **({"ambiguous": True} if coverage.get("ambiguous") else {}),
        },
        **({"prompt_hold_version": coverage["hold_version"]} if "hold_version" in coverage else {}),
        **({"latest_prompt": latest} if latest is not None else {}),
    }


def _latest_codex_source(application: Any, row: dict[str, Any]) -> dict[str, Any] | None:
    sid = str(row["sid"])
    path = transcript_lookup.resolve_transcript(application.config, application.state, "codex", sid)
    if path is None:
        return None
    fact = codex_goal_sources.latest(application.config, path, sid, row)
    if fact is None:
        return None
    marked = copied_corrections.mark({"semantic": {"facts": [fact]}}, [row])
    (source,) = marked["semantic"]["facts"]
    return (
        cast("dict[str, Any]", source)
        if reading_records.author_of(source) == reading_records.AUTHOR_PERSON
        else None
    )


def _latest_prompt_offer(application: Any, row: dict[str, Any]) -> dict[str, Any] | None:
    """Verify the focused fallback when the passive row cannot name its native source."""
    if (
        row.get("harness") != "codex"
        or row.get("prompt_states_work") is not True
        or row.get("first_prompt_control") is True
        or annotation_prompts.prompt_candidate(row, "first-prompt")[1] is not None
        or annotation_prompts.prompt_candidate(row, "latest-prompt")[1] is not None
    ):
        return None
    displayed = reading_records.valid_prompt_time(row.get("prompt_at"))
    words = annotation_prompts.latest_codex_words(row)
    if displayed is None or not isinstance(words, str) or not words.strip():
        return None
    sid = str(row["sid"])
    source = codex_holds.fact_reference(_latest_codex_source(application, row), sid)
    if source is None:
        return None
    windows = codex_holds.for_session(application.config, sid)
    displayed_ref: codex_holds.NativeReference = {**source, "at": displayed}
    if codex_holds.held(windows, source) or codex_holds.held(windows, displayed_ref):
        return None
    return {
        "text": words,
        "at": source["at"],
        "displayed_at": displayed,
        "hold_version": codex_holds.version(windows),
    }


def _adopted_goal_sources(
    application: Any, row: dict[str, Any], path: str, revision: Mapping[str, Any]
) -> list[dict[str, Any]]:
    config, state = application.config, application.state
    harness, sid = str(row["harness"]), str(row["sid"])
    facts = (
        codex_goal_sources.prompt_facts(config, state, path, sid)
        if harness == "codex" and revision.get("goal_source_digest")
        else transcript_words.transcript_user_facts(
            config, state, path, harness, sid, goal_choices=True
        )
    )
    marked = copied_corrections.mark({"semantic": {"facts": facts}}, [row])
    return codex_holds.mark_facts(config, marked["semantic"]["facts"])


_facts_of = focused_reading.facts_of
_record_page = focused_reading.record_page
