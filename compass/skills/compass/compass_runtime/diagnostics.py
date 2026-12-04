"""Why a harness is not showing up: store paths, what is on disk, and errors."""

from __future__ import annotations

import http.client
import json
import os
import stat as stat_module
import sys
from typing import TYPE_CHECKING, Any

from compass_runtime import config as runtime_config
from compass_runtime import io as runtime_io
from compass_runtime import (
    loopback_transport,
    project_context,
    project_scripts,
    reader_checks,
    records,
    tripwires,
)
from compass_runtime.plan import markdown as plan_markdown
from compass_runtime.plan import readers as plan_readers
from compass_runtime.plan import settings as plan_settings
from compass_runtime.plan import tracker_cli
from compass_runtime.terminal_sessions import printable_text

if TYPE_CHECKING:
    from compass_runtime.aggregate import Application
    from compass_runtime.config import RuntimeConfig
    from compass_runtime.state import RuntimeState


# Report order only. The paths come from the resolved configuration, never from
# a second table, so a relocated store cannot be reported at a path nothing
# searches. Pinned here so reordering the resolver cannot reshuffle output that
# gets diffed between machines.
_REPORT_KEY_ORDER = (
    "claude.projects",
    "claude.tasks",
    "claude.teams",
    "codex.sessions",
    "pi.sessions",
    "gemini.tmp",
    "antigravity.root",
    "copilot.root",
    "opencode.data",
    "cursor.chats",
    "goose.db",
    "droid.projects",
)


def store_primaries(config: RuntimeConfig) -> dict[str, str]:
    """Primary root per store, in the order the report renders them.

    A store the resolver knows about but this module does not is still reported,
    at the end, rather than silently dropped from the one place a user looks to
    find out where Compass searched.
    """
    resolved = {key: roots[0] for key, roots in config.store_roots.items() if roots}
    ordered = {key: resolved[key] for key in _REPORT_KEY_ORDER if key in resolved}
    ordered.update({key: value for key, value in resolved.items() if key not in ordered})
    return ordered


def candidate_report(path: str) -> dict[str, Any]:
    """What a single candidate store path actually is on disk."""
    entry: dict[str, Any] = {"path": path, "kind": "missing", "readable": False, "entries": None}
    # stat(), not isdir()/isfile(): those swallow OSError and return False, so
    # a candidate under an unreadable parent reported "missing" — the exact
    # confusion between "absent" and "inaccessible" this exists to remove.
    try:
        stat_result = os.stat(path)
    except FileNotFoundError:
        # stat() follows symlinks, so a dangling one lands here. Say so rather
        # than calling it absent — the target is what the user needs to fix.
        if os.path.islink(path):
            entry["kind"] = "broken symlink"
        return entry
    except OSError as exc:
        entry["kind"] = "inaccessible"
        entry["error"] = f"{type(exc).__name__}: {exc}"
        return entry
    if stat_module.S_ISDIR(stat_result.st_mode):
        entry["kind"] = "directory"
        try:
            with os.scandir(path) as scan:
                # Streamed, not materialised: this is an arbitrary user store
                # root, so len(list(...)) would hold every entry in memory.
                entry["entries"] = sum(1 for _ in scan)
            entry["readable"] = True
        except OSError as exc:
            entry["error"] = f"{type(exc).__name__}: {exc}"
    elif stat_module.S_ISREG(stat_result.st_mode):
        entry["kind"] = "file"
        entry["readable"] = os.access(path, os.R_OK)
    else:
        # A FIFO or socket at a store path is never a usable store; reporting
        # it as a readable file would send someone looking in the wrong place.
        entry["kind"] = "special file"
    return entry


def _tracker_conflicts(
    config: RuntimeConfig, plan: plan_settings.Settings, port: int
) -> list[tuple[int, int]]:
    from compass_runtime import lifecycle  # noqa: PLC0415 - lifecycle imports the HTTP server

    instance = lifecycle.read_state(config, port)
    if instance is None or not {"pid", "started"} <= instance.keys():
        return []
    cap = 4096
    try:
        status, raw = loopback_transport.exchange(
            "GET",
            port,
            "/api/plan-diagnosis",
            headers={"X-Compass-Plan-Digest": plan.digest},
            timeout=0.5,
            cap=cap,
        )
        if status != 200 or len(raw) > cap:
            return []
        reply = json.loads(raw)
    except (OSError, http.client.HTTPException, ValueError, RecursionError):
        return []
    if not isinstance(reply, dict) or any(
        reply.get(key) != instance[key] for key in ("pid", "started")
    ):
        return []
    conflicts = reply.get("conflicts")
    count = len(plan.trackers)
    if not isinstance(conflicts, list) or len(conflicts) >= count:
        return []
    return [
        (pair[0], pair[1])
        for pair in conflicts
        if isinstance(pair, list)
        and len(pair) == 2
        and type(pair[0]) is int
        and type(pair[1]) is int
        and 1 <= pair[0] < pair[1] <= count
    ]


def _plan_report(state: RuntimeState, port: int | None = None) -> dict[str, Any]:
    config = state.config
    loaded = plan_settings.load(
        config.state_home, enabled=config.plan_enabled, git_enabled=config.git_probe_enabled
    )
    report = plan_settings.report(loaded)
    report["trackers"] = []
    if loaded.settings is None:
        return report
    sentences = {source.done_when for source in loaded.settings.trackers} - {None}
    if port is not None and config.plan_trackers_enabled and len(sentences) > 1:
        conflicts = _tracker_conflicts(config, loaded.settings, port)
        if conflicts:
            report["tracker_done_when_conflicts"] = conflicts
    environment = tracker_cli.environment(os.environ)
    for source in loaded.settings.trackers:
        resolves = tracker_cli.resolve(source, environment) is not None
        reason = None if resolves else tracker_cli.Reason.CLI_MISSING
        report["trackers"].append(
            {
                "provider": source.provider,
                "kind": source.kind,
                "executable": source.executable,
                "resolves": resolves,
                "reason": reason if config.plan_trackers_enabled else tracker_cli.Reason.DISABLED,
                "measurement": None,
            }
        )
    result = plan_readers.read_plan(
        loaded.settings, git_timeout_sec=config.git_probe_timeout_sec, state=state
    )
    positions = {source: index for index, source in enumerate(result.model.sources, 1)}
    sources = [
        {"kind": source.display_kind, "reason": source.reason} for source in result.model.sources
    ]
    if loaded.settings.trackers:
        checked = {
            lane.slug
            for lane in result.model.lanes
            if lane.folder is not None or lane.folder_reason is not None
        }
        for slug, folder in loaded.settings.tracker_lane_folders().items():
            if slug in checked:
                continue
            _, folder_reason = loaded.settings.sources.lane_folder(folder)
            if folder_reason is not None:
                sources.append({"kind": "lane folder", "reason": folder_reason})
    report.update(
        sources=sources,
        log_rejected=result.model.log_rejected,
        goal_lane_mismatches=result.diagnostics.goal_lane_mismatches,
        unknown_statuses=[
            {
                "source": positions[status.origin.source],
                "line": status.origin.line,
                "word": _plan_status_word(status.word),
            }
            for status in result.diagnostics.unknown_statuses
        ],
    )
    return report


def _plan_status_word(text: str) -> str:
    if (
        all(word.isalpha() for word in text.replace("-", " ").split(" "))
        and records.redact_secrets(text) == text
    ):
        return printable_text(text)
    return plan_markdown.STATUS_UNKNOWN


def diagnose(application: Application, *, port: int | None = None) -> dict[str, Any]:
    """Everything needed to explain a harness that is not showing up.

    Collectors swallow their errors so one broken store cannot take down the
    dashboard, which means a wrong path looks exactly like an idle machine.
    This is the counterweight: it names every location searched and what was
    found there. Local only — nothing is transmitted anywhere.

    It runs the application's own collection and registry rather than building
    a second one, so the report describes the process it was asked about.
    """
    config, state = application.config, application.state
    with state.cache_lock:
        state.store_errors.clear()  # this run's failures only
    data = application.collect(show_all=True, notify=False)
    with state.cache_lock:
        store_errors = dict(state.store_errors)
    sessions_by_harness: dict[str, int] = {}
    for session in data["sessions"]:
        key = str(session["harness"])
        sessions_by_harness[key] = sessions_by_harness.get(key, 0) + 1
    overrides_vars = (
        *runtime_config.STORE_ENV_VARS,
        runtime_config.COMPASS_HOME_ENV,
        "XDG_DATA_HOME",
    )
    return {
        "tripwires": {
            "enabled": config.tripwires_enabled,
            "path": tripwires.store_path(config) if config.tripwires_enabled else None,
            "error": data["tripwires"]["error"],
        },
        # The unasked lane is the one model caller an operator can switch on
        # at startup without the observer flag, so whether the off switch
        # refused it is reported here rather than left to the page (DRC-4649).
        "unasked": {"enabled": config.unasked_enabled},
        "platform": config.platform_name,
        "python": sys.version.split()[0],
        "executable": sys.executable,
        "home": config.home,
        "compass_home": config.state_home,
        "sqlite": {
            "available": runtime_io.sqlite_available(),
            "error": runtime_io.SQLITE_IMPORT_ERROR,
            "version": (
                runtime_io.sqlite_module.sqlite_version if runtime_io.sqlite_available() else None
            ),
        },
        "env": {name: os.environ[name] for name in overrides_vars if os.environ.get(name)},
        # Failures the collectors swallowed. Without these a corrupt database
        # reads as a healthy store with no sessions.
        "store_errors": store_errors,
        # Declaring files (package.json, a Makefile, a justfile) the collection above found and
        # did not trust, with why. Names and a closed reason only, never a file's content.
        "project_scripts": project_scripts.problems(config.home),
        # The reader's own list of check commands: where it is, whether it could be read, and each
        # entry that was ignored with its program and why. Never an argument or a path.
        "reader_checks": reader_checks.report(config, project_context.listed_entry_refusal),
        "plan": _plan_report(state, port),
        "stores": {
            key: {
                "primary": primary,
                "candidates": [
                    candidate_report(root) for root in runtime_config.store_roots(config, key)
                ],
            }
            for key, primary in store_primaries(config).items()
        },
        "harnesses": [
            {**harness, "sessions": sessions_by_harness.get(str(harness["key"]), 0)}
            for harness in data["harnesses"]
        ],
    }


def _project_script_lines(problems: list[dict[str, str]]) -> list[str]:
    if not problems:
        return []
    lines = ["", "Project scripts not read as checks"]
    for problem in problems:
        lines.extend([f"  [  --] {problem['file']}", f"           {problem['reason']}"])
    return lines


def _reader_check_lines(report: dict[str, Any] | None) -> list[str]:
    return render_reader_checks(report).split("\n") if report else []


def render_reader_checks(report: dict[str, Any]) -> str:
    return printable_text(_reader_checks_text(report))


def _reader_checks_text(report: dict[str, Any]) -> str:
    lines = ["", "Reader-listed checks", f"  file       {report['path']}"]
    if report["error"]:
        lines.append(f"  [  --] not read: {report['error']}")
    elif not report["projects"]:
        lines.append("  none listed")
    else:
        lines.append(
            f"  {report['listed']} command(s) for {report['projects']} project(s) count as checks"
        )
    if report.get("projects_dropped"):
        lines.append(f"  [  --] {report['projects_dropped']} project(s) past the cap were not read")
    for item in report["ignored"]:
        program = item["program"] or "an entry"
        lines.extend([f"  [  --] {program}", f"           ignored: {item['reason']}"])
    if report.get("ignored_more"):
        lines.append(f"  [  --] and {report['ignored_more']} more ignored")
    return "\n".join(lines)


def render_diagnosis(report: dict[str, Any]) -> str:
    """ASCII-only rendering — this output gets pasted into bug reports from
    consoles whose encoding we do not control.

    Cleaned once, at the end and line by line: a repo path, a store error or a harness message is
    text a person or another process wrote, and the report keeps its shape."""
    return printable_text(_diagnosis_text(report))


def _plan_lines(report: dict[str, Any] | None) -> list[str]:
    if report is None:
        return []
    lines = ["", "Plan settings", f"  file       {report['path']}"]
    if report["reason"]:
        lines.append(f"  [  --] {report['reason']}")
        return lines
    lines.extend(
        [
            f"  private roots: {report['private_roots']}",
            f"  private name markers: {report['private_markers']}",
            f"  private marker files: {report['private_marker_files']}",
        ]
    )
    for index, source in enumerate(report["sources"], start=1):
        detail = source["reason"] or "read"
        lines.append(f"  {index}. {source['kind']}: {detail}")
    for index, tracker in enumerate(report.get("trackers", ()), start=1):
        detail = "resolves" if tracker["resolves"] else "missing"
        if tracker["reason"] == tracker_cli.Reason.DISABLED:
            detail += ", disabled"
        lines.append(
            f"  Tracker {index}. {tracker['provider']} {tracker['kind']} "
            f"({tracker['executable']}): {detail}, not measured"
        )
    lines.extend(
        f"  Tracker {later}: done_when conflicts with Tracker {first}. "
        "The later sentence is ignored."
        for first, later in report.get("tracker_done_when_conflicts", ())
    )
    if report.get("log_rejected") is not None:
        lines.append(f"  rejected event log lines: {report['log_rejected']}")
    if report.get("goal_lane_mismatches") is not None:
        lines.append(f"  goal and lane link mismatches: {report['goal_lane_mismatches']}")
    for status in report.get("unknown_statuses", ()):
        location = f"source {status['source']}"
        if status["line"] is not None:
            location += f", line {status['line']}"
        lines.append(f"  Status not recognised ({location}): {status['word']}")
    return lines


def _diagnosis_text(report: dict[str, Any]) -> str:
    sqlite_info = report["sqlite"]
    lines = [
        "Compass diagnostics",
        f"  platform   {report['platform']} (python {report['python']})",
        f"  python at  {report['executable']}",
        f"  home       {report['home']}",
        f"  compass   {report.get('compass_home') or report['home']}",
        f"  sqlite3    {sqlite_info['version'] or 'UNAVAILABLE: ' + str(sqlite_info['error'])}",
    ]
    stage = report["tripwires"]
    lines.append(
        f"  tripwires  {stage['path'] or 'disabled'}"
        + (": " + stage["error"] if stage["error"] else "")
    )
    lines.append(f"  unasked    {'on' if report['unasked']['enabled'] else 'off'}")
    env = report["env"]
    lines.append(
        "  overrides  " + (", ".join(f"{k}={v}" for k, v in env.items()) if env else "none")
    )

    lines.append("")
    lines.append("Harnesses")
    for harness in report["harnesses"]:
        mark = "ok  " if harness["discovered"] else "  --"
        detail = f"{harness['sessions']} session(s)" if harness["discovered"] else "not discovered"
        lines.append(f"  [{mark}] {harness['label']!s:<10} {detail}")
        if harness["error"]:
            lines.append(f"           error: {harness['error']}")

    if report["store_errors"]:
        lines.append("")
        lines.append("Stores that failed to open or query")
        for path, message in report["store_errors"].items():
            lines.append(f"  [  --] {path}")
            lines.append(f"           {message}")

    lines.extend(_project_script_lines(report.get("project_scripts") or []))
    lines.extend(_reader_check_lines(report.get("reader_checks")))
    lines.extend(_plan_lines(report.get("plan")))

    lines.append("")
    lines.append("Stores searched (in order)")
    for key, store in report["stores"].items():
        lines.append(f"  {key}")
        for candidate in store["candidates"]:
            mark = "ok  " if candidate["kind"] != "missing" else "  --"
            detail = candidate["kind"]
            if candidate["entries"] is not None:
                detail += f", {candidate['entries']} entries"
            if not candidate["readable"] and candidate["kind"] != "missing":
                detail += ", NOT READABLE"
            if candidate.get("error"):
                detail += f", {candidate['error']}"
            lines.append(f"    [{mark}] {candidate['path']}  ({detail})")
    return "\n".join(lines)
