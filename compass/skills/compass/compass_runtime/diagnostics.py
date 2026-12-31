"""Why a harness is not showing up: store paths, what is on disk, and errors."""

from __future__ import annotations

import os
import stat as stat_module
import sys
import time
from typing import TYPE_CHECKING, Any

from compass_runtime import config as runtime_config
from compass_runtime import io as runtime_io
from compass_runtime import project_scripts, reader_checks, shell_checks, tripwires
from compass_runtime.plan import markdown as plan_markdown
from compass_runtime.plan import readers as plan_readers
from compass_runtime.plan import settings as plan_settings
from compass_runtime.plan import tracker_cli, tracker_statuses
from compass_runtime.plan.tracker_refresh import FRESH_SECONDS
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
    "omp.sessions",
    "kimi.sessions",
    "qwen.projects",
    "gemini.tmp",
    "antigravity.root",
    "copilot.root",
    "opencode.data",
    "kilo.db",
    "cursor.chats",
    "goose.db",
    "droid.projects",
)
_POST_QUANTUM_GROUP = "X25519MLKEM768"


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


def _plan_report(state: RuntimeState) -> dict[str, Any]:
    config = state.config
    loaded = plan_settings.load(
        config.state_home, enabled=config.plan_enabled, git_enabled=config.git_probe_enabled
    )
    report = plan_settings.report(loaded)
    report["trackers"] = []
    if loaded.settings is None:
        return report
    environment = tracker_cli.environment(os.environ)
    now = time.time()
    for index, source in enumerate(loaded.settings.trackers, 1):
        resolves = tracker_cli.resolve(source, environment) is not None
        reason = None if resolves else tracker_cli.Reason.CLI_MISSING
        tracker = {
            "provider": source.provider,
            "kind": source.kind,
            "executable": source.executable,
            "resolves": resolves,
            "reason": reason if config.plan_trackers_enabled else tracker_cli.Reason.DISABLED,
            "measurement": None,
        }
        if source.provider == "linear" or source.kind == "project":
            tracker["statuses"] = (
                _tracker_status_report(config.state_home, index, loaded.settings.digest, now)
                if config.plan_trackers_enabled
                else None
            )
            if config.plan_trackers_enabled and tracker["statuses"] is None:
                action = (
                    "Refresh Work map on the board."
                    if resolves
                    else "Install the CLI, then refresh Work map."
                )
                tracker["status_help"] = f"No usable saved read is available. {action}"
        report["trackers"].append(tracker)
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
                "word": tracker_statuses.status_word(status.word),
            }
            for status in result.diagnostics.unknown_statuses
        ],
    )
    if any(
        row["word"] == plan_markdown.STATUS_UNKNOWN for row in report["unknown_statuses"]
    ) or any(
        plan_markdown.STATUS_UNKNOWN in statuses["unmapped"]
        for tracker in report["trackers"]
        if (statuses := tracker.get("statuses"))
    ):
        report["status_help"] = (
            "Compass hides some status labels for privacy or because of their characters. "
            "Check the status in the listed tracker or plan file. "
            "Try a short name using letters, digits and spaces. Leave out private information."
        )
    return report


def _tracker_status_report(
    home: str, index: int, settings: str, now: float
) -> dict[str, Any] | None:
    saved = tracker_statuses.load(home, index, settings, now=now)
    if saved is None:
        return None
    age = max(0.0, now - saved.read_at)
    return {
        "read_at": saved.read_at,
        "age_seconds": int(age),
        "stale": age >= FRESH_SECONDS,
        "unmapped": list(saved.words.unmapped),
        "truncated": saved.words.truncated,
    }


def _ssl_report() -> dict[str, Any]:
    try:
        import ssl  # noqa: PLC0415
    except ImportError:
        return {"error": "Python could not import ssl"}

    version = ssl.OPENSSL_VERSION_INFO
    available: bool | None = version[:3] >= (3, 5, 0)
    method = "inferred"
    get_groups = getattr(ssl.SSLContext, "get_groups", None)
    if get_groups is not None:
        try:
            groups = get_groups(ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT))
        except NotImplementedError:
            # Python 3.15 exposes the method even with older OpenSSL builds.
            pass
        except ssl.SSLError:
            available = None
            method = "unmeasured"
        else:
            available = _POST_QUANTUM_GROUP in groups
            method = "measured"
    return {
        "openssl_version": ssl.OPENSSL_VERSION,
        "openssl_version_info": list(version),
        "x25519mlkem768": {"available": available, "method": method},
    }


def diagnose(application: Application) -> dict[str, Any]:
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
        "ssl": _ssl_report(),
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
        "reader_checks": reader_checks.report(config, shell_checks.listed_entry_refusal),
        "plan": _plan_report(state),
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
        lines.extend(_tracker_lines(index, tracker))
    if report.get("log_rejected") is not None:
        lines.append(f"  rejected event log lines: {report['log_rejected']}")
    if report.get("goal_lane_mismatches") is not None:
        lines.append(f"  goal and lane link mismatches: {report['goal_lane_mismatches']}")
    for status in report.get("unknown_statuses", ()):
        location = f"source {status['source']}"
        if status["line"] is not None:
            location += f", line {status['line']}"
        lines.append(f"  Status not recognised ({location}): {status['word']}")
    if "status_help" in report:
        lines.append(f"  {report['status_help']}")
    return lines


def _tracker_lines(index: int, tracker: dict[str, Any]) -> list[str]:
    detail = "resolves" if tracker["resolves"] else "missing"
    if tracker["reason"] == tracker_cli.Reason.DISABLED:
        detail += ", disabled"
    heading = (
        f"  Tracker {index}. {tracker['provider']} {tracker['kind']} "
        f"({tracker['executable']}): {detail}, not measured"
    )
    lines = [heading]
    if "statuses" in tracker:
        lines.extend(_tracker_status_lines(index, tracker["statuses"]))
        if "status_help" in tracker:
            lines.append("    " + tracker["status_help"])
    return lines


def _tracker_status_lines(index: int, statuses: dict[str, Any] | None) -> list[str]:
    if statuses is None:
        return ["    Tracker statuses were not checked"]
    lines = []
    if statuses["stale"]:
        lines.append(f"    Tracker statuses are stale ({statuses['age_seconds']} seconds old)")
    if not statuses["unmapped"]:
        lines.append("    No unmapped tracker statuses in the last read")
    lines.extend(
        f"    {plan_markdown.STATUS_UNKNOWN} (tracker {index})"
        if word == plan_markdown.STATUS_UNKNOWN
        else f"    Status not in your words map (tracker {index}): {word}"
        for word in statuses["unmapped"]
    )
    if statuses["truncated"]:
        lines.append(
            f"    Unmapped tracker status list was capped at {tracker_statuses.MAX_WORDS} words"
        )
    return lines


def _ssl_text(report: dict[str, Any]) -> str:
    if "error" in report:
        return str(report["error"])
    group = report["x25519mlkem768"]
    if group["available"] is None:
        return f"{report['openssl_version']}, {_POST_QUANTUM_GROUP} could not be measured"
    available = "available" if group["available"] else "unavailable"
    return f"{report['openssl_version']}, {_POST_QUANTUM_GROUP} {available} ({group['method']})"


def _diagnosis_text(report: dict[str, Any]) -> str:
    sqlite_info = report["sqlite"]
    lines = [
        "Compass diagnostics",
        f"  platform   {report['platform']} (python {report['python']})",
        f"  python at  {report['executable']}",
        f"  ssl        {_ssl_text(report['ssl'])}",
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
