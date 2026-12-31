"""Argument parsing, runtime assembly, and the three serve branches."""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import ipaddress
import json
import math
import os
import platform
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Final

from compass_runtime import (
    aggregate,
    annotation_discard,
    annotation_locks,
    annotation_words,
    context_windows,
    copied_corrections,
    daemon_log,
    daemon_start,
    declared_parent_store,
    deliveries,
    diagnostics,
    ends,
    focused_context,
    footer_lines,
    frontend_dev,
    frozen_facts,
    harness_registry,
    history,
    http_api,
    http_server,
    lane_permission,
    lifecycle,
    model_runners,
    notifications,
    observation,
    reading_policy,
    summary_store,
    terminal_auto_steer,
    terminal_client,
    terminal_dispatch,
    unasked,
    update_check,
)
from compass_runtime import config as runtime_config
from compass_runtime import interaction_prototype as runtime_interaction
from compass_runtime import io as runtime_io
from compass_runtime import state as runtime_state
from compass_runtime.web import page as frontend_page

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from compass_runtime.config import RuntimeConfig
    from compass_runtime.state import RuntimeState

DESCRIPTION = """Compass: live coding-agent session activity across harnesses.

Stdlib-only local server. Supported harnesses (each shown only if its local
data is discovered): Claude Code, Codex, Pi, Gemini CLI (retired, legacy
stores only), Antigravity CLI, GitHub Copilot CLI, OpenCode, Cursor CLI,
Goose, Factory Droid, Oh My Pi, Kilo Code, Kimi Code, Qwen Code. Serves a summary UI at
http://127.0.0.1:<port>/ and JSON at /api/data.
"""

LAUNCHER_PATH = Path(__file__).resolve().parents[1] / "server.py"
# scripts/package-cli.sh writes the release version here. The binary is built before the release
# job bumps the manifests, so the plugin manifest still names the previous release at that point.
TOOL_OUTPUT_ENV = "COMPASS_ALLOW_TOOL_OUTPUT"


def collected_session_ids(application: aggregate.Application) -> frozenset[str]:
    """Freeze collected identities before registration can cause effects."""
    _revision, body = application.collect_json(show_all=True)
    try:
        payload = json.loads(body)
    except (ValueError, json.JSONDecodeError):
        return frozenset()
    rows = payload.get("sessions") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        return frozenset()
    return frozenset(
        f"{row['harness']}:{row['sid']}"
        for row in rows
        if isinstance(row, dict)
        and isinstance(row.get("harness"), str)
        and isinstance(row.get("sid"), str)
    )


def build_server(
    address: tuple[str, int],
    application: aggregate.Application,
    page_bytes: bytes,
    coordinator: observation.Observation | None,
) -> http_api.CompassHTTPServer:
    """Assemble without binding until the serving process has published its state."""
    return http_api.CompassHTTPServer(
        address,
        application,
        page_bytes,
        coordinator,
        bind_and_activate=False,
        injected_page_bytes=(
            inject_focus_capability(page_bytes, coordinator.focus_capability())
            if coordinator is not None and application.config.focus_enabled
            else page_bytes
        ),
    )


def prepare_interaction(
    server: http_api.CompassHTTPServer,
    application: aggregate.Application,
    session: str,
    registration_file: Path | None,
) -> None:
    # Collection can write history and overlays. Freeze identities only after
    # publication excludes cleanup, before registration or readiness can proceed.
    known_sessions = collected_session_ids(application)
    server.interaction_prototype = runtime_interaction.InteractionPrototype(
        collected_session_id=session,
        session_exists=known_sessions.__contains__,
        registration_file=registration_file,
    )


def prepare_serving(
    server: http_api.CompassHTTPServer,
    application: aggregate.Application,
    args: argparse.Namespace,
    coordinator: observation.Observation | None,
) -> None:
    # Publication must precede binding and any store work, including the sweeps.
    # Otherwise --forget on another port cannot see the process using those stores.
    if coordinator is not None:
        coordinator.restore_parent_claims()
    server.server_bind()
    # The launching parent owns the bootstrap pipe through bind. State is
    # published by now, so cleanup can no longer unlink this child's log.
    spawned = getattr(args, "spawned_child", False) is True
    if spawned:
        daemon_log.daemon_redirect_stdio(lifecycle.log_path(application.config, args.port))
    server.server_activate()
    if not args.daemon and not spawned:
        # Detached runs leave their launching parent to print the hint after readiness.
        update_check.print_startup_hint(application.config)
    config = application.config
    model_runners.sweep_claude_scratch(config)
    model_runners.sweep_reading_workdirs(config)
    frozen_facts.sweep_codex_cuts(config)
    if args.interaction_origin_session is not None:
        prepare_interaction(
            server,
            application,
            args.interaction_origin_session,
            args.interaction_origin_registration_file,
        )


def runtime_environ(home: str | None = None) -> dict[str, str]:
    """Capture ambient process inputs at the executable boundary.

    The one place the environment is read. Everything downstream takes the
    result as an argument, which is what lets the whole runtime be exercised
    for another platform on any runner (design decision
    [D-4](docs/design-cross-platform.md#d-4)).
    """
    environ = dict(os.environ)
    resolved_home = os.path.expanduser("~") if home is None else home
    environ["HOME"] = resolved_home
    if sys.platform == "win32":
        environ["USERPROFILE"] = resolved_home
    return environ


# The two binds the rest of the runtime works against. Not a taste for round
# numbers: everything that talks *to* the server talks to loopback, and loopback
# is an interface of both of these and of nothing else. `--status` and `--stop`
# probe `127.0.0.1:<port>`; the four hook forwarders and the MCP server refuse a
# non-loopback destination by design (SECURITY.md's first invariant); the
# announced URL is loopback. A single-interface bind like `--host 10.0.0.2`
# leaves all of them talking to a closed port, and the worst of them is not the
# dead hook — `--stop` reads "not running", exits 0, and deletes the live
# instance's state file, event-ingress capability tokens and all, while the
# server keeps serving. Binding one interface is a reasonable thing to want; it
# needs the bind address threaded through the state file and every client, and
# refusing it is the honest answer until that exists.
BIND_HOSTS = ("127.0.0.1", "0.0.0.0")  # noqa: S104 — the documented wildcard opt-in


def bind_host(value: str) -> str:
    """An argparse type for the dashboard's bind address.

    Two accepted values, and IPv6 is not among them: the server is IPv4-only, so
    ``::`` or ``::1`` is out of scope and rejected at parse time rather than
    becoming a confusing bind failure. See ``BIND_HOSTS`` for why a single
    non-loopback interface is refused rather than allowed and left broken.

    ``ipaddress`` rather than a hand-rolled dotted-quad split, which is where
    this started: ``int()`` accepts a sign, surrounding whitespace and
    non-ASCII digits, so ``"+1.2.3.4"`` and ``"1.2.3.4\n"`` parsed and then
    reached ``socket.bind`` — the confusing bind failure the check exists to
    turn into a usage error.
    """
    try:
        ipaddress.IPv4Address(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f"must be an IPv4 address, one of {' or '.join(BIND_HOSTS)}"
        ) from exc
    if value not in BIND_HOSTS:
        raise argparse.ArgumentTypeError(
            f"must be {' or '.join(BIND_HOSTS)}. A single-interface bind is refused rather "
            "than half-supported: --status, --stop, the hook forwarders and the MCP server all "
            "reach the dashboard over loopback, which such a bind does not answer"
        )
    return value


def allowed_host(value: str) -> str:
    try:
        return runtime_config.normalize_allowed_host(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def login_proxy(value: str) -> str:
    try:
        return runtime_config.normalize_login_proxy(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def allowed_user(value: str) -> str:
    try:
        return runtime_config.normalize_allowed_user(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def positive_float(value: str) -> float:
    """A float above zero, or an argparse error naming what was wrong.

    Zero or negative is refused rather than clamped: a retention window of zero
    days is a store that evicts everything it records, which reads as the store
    being broken rather than as the operator having turned it off — and there is
    already a switch that turns it off. Rejected at parse time, so a daemon
    cannot be respawned with a bound the parent would not have accepted.
    """
    try:
        number = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{value!r} is not a number") from None
    if not math.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError(f"must be greater than zero, not {value!r}")
    return number


def positive_int(value: str) -> int:
    """An int above zero, or an argparse error naming what was wrong."""
    try:
        number = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{value!r} is not a whole number") from None
    if number <= 0:
        raise argparse.ArgumentTypeError(f"must be greater than zero, not {value!r}")
    return number


def claude_reading_model_arg(value: str) -> str:
    """An invalid CLI value is refused without copying it into diagnostics."""
    try:
        return runtime_config.validate_claude_reading_model(value)
    except ValueError as error:
        msg = "Choose an explicit Claude Sonnet or Opus generation 5 or later model ID."
        raise argparse.ArgumentTypeError(msg) from error


def claude_monitor_model_arg(value: str) -> str:
    """An invalid CLI value is refused without copying it into diagnostics."""
    try:
        return runtime_config.validate_claude_monitor_model(value)
    except ValueError as error:
        msg = "Choose an explicit Claude Haiku model ID, such as claude-haiku-5-5."
        raise argparse.ArgumentTypeError(msg) from error


def attach_footer_lines(application: aggregate.Application, config: RuntimeConfig) -> None:
    """The status line's file writer, on the serving path only.

    Not in `build_application`: `--diagnose` and every test build one, and none of them may write
    into the reader's home.
    """

    def paused() -> bool | None:
        answer = reading_policy.status(config, now=application.clock())
        return None if answer["reason"] in ("store-unavailable", "run-disabled") else answer["off"]

    application.footer_lines = footer_lines.Lines(
        config.state_home,
        monitor=focused_context.FooterMonitorSource(application),
        model_calls_paused=paused,
        diagnostic_sink=print,
    )


def refuse_footer_with_other_options(
    parser: argparse.ArgumentParser, args: argparse.Namespace
) -> None:
    """A lone `--footer` never reaches here (`entry.main` answers it), so any that does has company.

    It reaches no dashboard, so it cannot also serve, stop or report one.
    """
    if args.monitor or args.auto_steer or args.off:
        parser.error(
            "--monitor and --auto-steer stand alone or with --off, --session and --no-update-check"
        )
    if args.update or args.again or args.summaries or args.summary:
        parser.error("--update and --again need --summary; --summaries accepts off only")
    if args.clear or args.adopt:
        parser.error("--clear and --adopt need --goal")
    if args.footer or args.session is not None:
        parser.error(
            "--footer and --session stand alone: they read the status line, not a dashboard"
        )
    if args.forward_usage:
        parser.error("--forward-usage stands alone: it reads the status line on stdin")


def https_reach_url(value: str) -> str:
    """Keep webhook credentials off clear-text connections."""
    url = value.strip()
    if not url.startswith("https://"):
        raise argparse.ArgumentTypeError("Reach requires HTTPS to protect the webhook URL")
    return url


def _add_proxy_options(parser: argparse.ArgumentParser) -> None:
    """The options for a board read through a login proxy: the names it serves, and its readers."""
    parser.add_argument(
        "--allow-host",
        action="append",
        type=allowed_host,
        default=[],
        metavar="NAME",
        help="trust an exact DNS hostname behind a login proxy (repeatable)",
    )
    parser.add_argument(
        "--login-proxy",
        type=login_proxy,
        default=None,
        metavar="PROXY",
        help=(
            "the login proxy in front of an --allow-host name (exe.dev); with --allow-user, "
            "its signed-in reader may run the board's actions"
        ),
    )
    parser.add_argument(
        "--allow-user",
        action="append",
        type=allowed_user,
        default=[],
        metavar="EMAIL",
        help="an email --login-proxy may sign in to run the board's actions (repeatable)",
    )


def _add_local_store_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--no-history",
        action="store_true",
        help=(
            "do not keep a local history of what this server observed for this "
            "run: nothing is written and an existing store is not read back, so "
            "the board opens with no memory of earlier sessions."
        ),
    )
    parser.add_argument(
        "--plan-slice",
        action="store_true",
        help="preview the enabled SessionStart Work map summary without starting the dashboard",
    )
    parser.add_argument(
        "--lane",
        metavar="NAME",
        help="lane for --plan-slice, overriding COMPASS_LANE and the current folder",
    )
    parser.add_argument(
        "--no-plan",
        action="store_true",
        help="do not read plan settings or sources for this run",
    )
    parser.add_argument(
        "--no-plan-trackers",
        action="store_true",
        help="do not run tracker CLIs for the plan board in this run",
    )
    parser.add_argument(
        "--no-dismiss",
        action="store_true",
        help=(
            "do not read or write the dismissal store for this run: sessions "
            "marked handled come back onto the board and the page offers no "
            "control to clear them. The rollback switch for the dismissal store "
            "Compass writes on your behalf"
        ),
    )
    parser.add_argument(
        "--no-annotations",
        action="store_true",
        help=(
            "do not read or write the annotation store for this run: the goal "
            "and expected output you typed against a session are neither shown "
            "nor saved, and the page offers no field to type them in. The "
            "rollback switch for the one store holding prose you composed "
            "rather than anything a harness published"
        ),
    )


def build_parser() -> argparse.ArgumentParser:
    """The CLI surface. argparse owns --help and its own usage errors."""
    # Abbreviations are off so a removed option stays refused: `--frontend` is a unique prefix of
    # `--frontend-dev-manifest`, and a habit from the retired renderer switch (`--frontend react`)
    # would otherwise be read as a development ticket path instead of an unknown option.
    parser = argparse.ArgumentParser(description=DESCRIPTION, allow_abbrev=False)
    for operation in (*terminal_dispatch.OPERATIONS, *terminal_dispatch.SWITCHES):
        if operation.flag == "--set-group":
            parser.add_argument("--set-group", metavar="LABEL", default=None, help=operation.help)
        elif operation.flag == "--goal":
            parser.add_argument(
                "--goal", nargs="?", const="", default=None, metavar="TEXT", help=operation.help
            )
        elif operation.choices:
            parser.add_argument(
                operation.flag,
                nargs="?",
                # Not a string: argparse checks a string `const` against `choices` and refuses it.
                const=True,
                choices=operation.choices,
                metavar="|".join(operation.choices),
                help=operation.help,
            )
        else:
            parser.add_argument(operation.flag, action="store_true", help=operation.help)
    for option in terminal_dispatch.OPTIONS:
        parser.add_argument(option.flag, metavar=option.metavar, default=None, help=option.help)
    parser.add_argument(
        "--internal",
        nargs="?",
        const=True,
        choices=("on", "off"),
        help="show or save the internal-use marker in the Compass home, and exit",
    )
    parser.add_argument(
        "--no-update-check",
        action="store_true",
        help="refuse the daily release lookup for this run",
    )
    parser.add_argument("--port", type=lifecycle.tcp_port, default=4553)
    parser.add_argument(
        "--frontend-dev-manifest",
        type=Path,
        help="owned contributor Vite startup ticket; requires a foreground server on loopback",
    )
    parser.add_argument(
        "--host",
        type=bind_host,
        default="127.0.0.1",
        help="bind address: 127.0.0.1 (default) or 0.0.0.0 for remote access",
    )
    _add_proxy_options(parser)
    parser.add_argument(
        "--diagnose",
        action="store_true",
        help="report where each harness's data is searched for, and exit",
    )
    parser.add_argument(
        "--observer-model",
        action="store_true",
        help="accepted for one release; does nothing and will be removed in a later release",
    )
    parser.add_argument(
        "--claude-reading-model",
        type=claude_reading_model_arg,
        default=runtime_config.CLAUDE_READING_DEFAULT_MODEL,
        help=(
            "explicit Claude reading model; Sonnet/Opus generation 5 or later (default Sonnet 5.6)"
        ),
    )
    parser.add_argument(
        "--claude-monitor-model",
        type=claude_monitor_model_arg,
        default=runtime_config.CLAUDE_MONITOR_DEFAULT_MODEL,
        help="explicit Claude Haiku model for the Live monitor (default Haiku 5.5)",
    )
    parser.add_argument(
        "--no-observer-model",
        "--no-harness-usage",
        action="store_true",
        help=(
            "refuse every model call for this run, "
            "overriding --observer-model and --unasked-readings"
        ),
    )
    parser.add_argument(
        "--allow-tool-output",
        action="store_true",
        help=(
            "accepted for one release; does nothing and will be removed in a later release; "
            f"{TOOL_OUTPUT_ENV}=1 is also accepted and does nothing"
        ),
    )
    parser.add_argument("--json", action="store_true", help="machine-readable --diagnose output")
    parser.add_argument(
        "--no-tripwires",
        action="store_true",
        help="Do not read or write saved workflow stage conditions.",
    )
    parser.add_argument(
        "--no-spacedock",
        action="store_true",
        help="do not read Spacedock workflow definitions (drops the stage strips)",
    )
    parser.add_argument(
        "--no-usage",
        action="store_true",
        help=(
            "for this run, do not fetch vendor quota over the network and do "
            "not publish quota a harness pushed in, regardless of the "
            "dashboard's stored setting. Quota a harness writes into its own "
            "store (Codex, Copilot) still shows"
        ),
    )
    parser.add_argument(
        "--no-git",
        action="store_true",
        help=(
            "do not run the end-of-session git probe in any session's working "
            "repository (the dirty and changed fields then stay empty), and "
            "do not read a project's own check scripts or plan sources from git"
        ),
    )
    parser.add_argument(
        "--no-ci-read",
        action="store_true",
        help=(
            "do not read a pull request's or merge request's CI checks from GitHub or GitLab when "
            "Check progress is pressed (no `gh` or `glab` command runs, and a reading goes "
            "without those checks)"
        ),
    )
    parser.add_argument(
        "--no-focus",
        action="store_true",
        help=(
            "do not raise a session's terminal for this run: no focus command "
            "runs, no terminal identity is recorded, and the page is handed no "
            "capability to ask with. --no-events turns it off as well"
        ),
    )
    _add_local_store_options(parser)
    parser.add_argument(
        "--unasked-readings",
        action="store_true",
        help=(
            "check annotated sessions against what you asked for without being "
            "asked, and raise a departure through the notification lane. OFF by "
            "default and the only feature here that spends your model capacity "
            "with nobody watching: each check uses Claude Code or Codex, bounded per "
            "session and per day, and only a departure is ever raised. A check "
            "uses the session's own provider for Claude Code and Codex, and prefers "
            "Claude Code elsewhere, falling back only when unavailable. Codex needs "
            "the 'Allow Codex to run unasked checks' toggle in 'Is it on track?' for the "
            "current destination. Checks send your typed goal and bounded reader messages "
            "through your signed-in CLI to where its settings send them, with no agent "
            "messages or outcome lines. On a Claude Code session a check or command that "
            "failed also goes, with its masked line, its exit status and the last 180 "
            "characters of its output; one that passed never does. Claude Code also "
            "sends its working directory, platform, shell, OS version, date and device "
            "identifier, and under a Claude account sign-in your email address and account ID. "
            "Pause all AI use stops checks too. "
            "--no-observer-model refuses it for the run"
        ),
    )
    parser.add_argument(
        "--no-ask",
        action="store_true",
        help=(
            "do not let a session ask the reader a question for this run: the "
            "register, poll and answer routes refuse and the page offers no "
            "control. The rollback switch for the one feature that answers a "
            "waiting agent"
        ),
    )
    parser.add_argument(
        "--no-reach",
        action="store_true",
        help=(
            "do not send off-machine nudges for this run, regardless of the "
            "configured webhook URL. The off switch for the one pathway that "
            "reaches outside this machine"
        ),
    )
    parser.add_argument(
        "--reach-url",
        type=https_reach_url,
        help=(
            "HTTPS webhook endpoint for off-machine nudges when a session needs human attention; "
            "HTTP is refused to protect the credential in the URL"
        ),
    )
    parser.add_argument(
        "--quiet-hours",
        help=(
            "time window (HH:MM-HH:MM in 24-hour local time) during which non-ask "
            "notifications and nudges are suppressed (e.g. 22:00-08:00 or 13:00-14:00)"
        ),
    )
    parser.add_argument(
        "--no-quiet-hours",
        action="store_true",
        help=(
            "do not suppress notifications for quiet hours for this run, "
            "regardless of the stored setting or environment variable"
        ),
    )
    parser.add_argument(
        "--no-irreversible",
        action="store_true",
        help="disable hook command-shape matching, report ingress and publication for this run",
    )
    parser.add_argument(
        "--no-events",
        action="store_true",
        help=(
            "do not run the event coordinator for this run: no event overlays, "
            "no coarse store probe, and the older fixed-interval producer keeps "
            "the snapshot warm instead. The independent rollback switch if event "
            "acquisition misbehaves"
        ),
    )
    parser.add_argument(
        "--status",
        action="store_true",
        help="report whether a Compass is running on --port, and exit",
    )
    parser.add_argument(
        "--stop",
        action="store_true",
        help="stop the Compass running on --port, and exit",
    )
    parser.add_argument(
        "--forget",
        action="store_true",
        help=(
            "delete daemon logs, local observation stores and session summaries, and exit. "
            "Refused while a "
            "dashboard is running on --port, which would write it back"
        ),
    )
    parser.add_argument(
        "--daemon",
        action="store_true",
        help="detach and keep running after the session that started it exits",
    )
    parser.add_argument(
        "--window-hours",
        type=float,
        default=24,
        help="sessions with no activity in this window are hidden (default 24)",
    )
    parser.add_argument(
        "--interaction-origin-session",
        help="bind one explicitly registered collected harness:sid to read-only output",
    )
    parser.add_argument(
        "--interaction-origin-registration-file",
        type=Path,
        help="write the one-use session-side tmux registration capability here",
    )
    parser.add_argument(
        "--history-days",
        type=positive_float,
        default=runtime_config.HISTORY_RETENTION_DEFAULT_DAYS,
        help=(
            "how long the local history keeps an observation, in days "
            f"(default {runtime_config.HISTORY_RETENTION_DEFAULT_DAYS:g}). Eviction is by "
            "age first, so narrowing this drops what falls outside it and "
            "widening it again brings nothing back"
        ),
    )
    parser.add_argument(
        "--history-max-bytes",
        type=positive_int,
        default=runtime_config.HISTORY_MAX_BYTES_DEFAULT,
        help=(
            "the size cap on the local history store, in bytes (default "
            f"{runtime_config.HISTORY_MAX_BYTES_DEFAULT}). It is the read cap too: a "
            "file larger than it is discarded unread rather than parsed"
        ),
    )
    return parser


def build_runtime(
    args: argparse.Namespace,
    *,
    started: float,
    launcher_path: Path = LAUNCHER_PATH,
) -> tuple[RuntimeConfig, RuntimeState]:
    """Freeze configuration and create state, with no operational side effects.

    Nothing here touches a store, a socket, or a log. That is what makes
    --diagnose, --status and --stop usable on a machine where serving would
    fail.
    """
    environ = runtime_environ()
    config = runtime_config.build_runtime_config(
        environ=environ,
        platform_name=sys.platform,
        os_name=os.name,
        launcher_path=launcher_path,
        host=args.host,
        allowed_hosts=tuple(args.allow_host),
        login_proxy=args.login_proxy or "",
        allowed_users=tuple(args.allow_user),
        port=args.port,
        window_hours=args.window_hours,
        spacedock_enabled=not args.no_spacedock,
        tripwires_enabled=not args.no_tripwires,
        usage_fetch_enabled=not args.no_usage,
        observer_model_enabled=not args.no_observer_model,
        model_calls_disabled=args.no_observer_model,
        claude_reading_model=args.claude_reading_model,
        claude_monitor_model=args.claude_monitor_model,
        git_probe_enabled=not args.no_git,
        ci_read_enabled=not getattr(args, "no_ci_read", False),
        focus_enabled=not args.no_focus,
        irreversible_enabled=not args.no_irreversible and not args.no_events,
        dismissals_enabled=not args.no_dismiss,
        annotations_enabled=not args.no_annotations,
        # The lane reads typed goals, which `--no-annotations` turns off, and the
        # Codex toggle is refused there: publishing either would draw a control
        # that can never work.
        unasked_enabled=args.unasked_readings
        and not args.no_observer_model
        and not args.no_annotations,
        ask_enabled=not args.no_ask,
        reach_enabled=not args.no_reach,
        reach_url=args.reach_url,
        quiet_hours_enabled=not getattr(args, "no_quiet_hours", False),
        quiet_hours=getattr(args, "quiet_hours", None),
        history_enabled=not args.no_history,
        plan_enabled=not args.no_plan,
        plan_trackers_enabled=not args.no_plan_trackers,
        history_retention_sec=args.history_days * runtime_config.SECONDS_PER_DAY,
        history_max_bytes=args.history_max_bytes,
        update_check_disabled=args.no_update_check,
        update_check_arch=platform.machine(),
        release_version=terminal_client.release_version(),
    )
    return config, runtime_state.build_runtime_state(config, started=started)


def bound_popup_notifier(
    config: RuntimeConfig,
    diagnostic_sink: Callable[[str], None],
) -> Callable[[str, str], str | None]:
    """The application's popup notifier: config and sink bound, two arguments left.

    Returns the outcome rather than `None`, so the caller that spends the
    cooldown can record what became of the raise it spent it on.
    """

    def notify(title: str, message: str) -> str:
        return notifications.notify_mac(config, title, message, diagnostic_sink=diagnostic_sink)

    return notify


def build_application(
    config: RuntimeConfig,
    state: RuntimeState,
    *,
    diagnostic_sink: Callable[[str], None] = print,
    clock: Callable[[], float] = time.time,
    record_history: bool = True,
    frontend_page_bytes: bytes | None = None,
) -> aggregate.Application:
    """One application over one config and state, with every service injected.

    `record_history` is the one service a caller has to think about, and only
    one caller says no to it: `--diagnose` reports what the stores hold and must
    not write while doing it. Attached unconditionally, one `--diagnose` into a
    clean `COMPASS_HOME` created a 26,086-byte store of 189 records spanning
    13.41 days — 176 of them outside `window_hours` and unreachable from a
    serving collection — and `--forget && --diagnose` put back the file the
    delete had just removed.

    The unasked reading lane rides the same switch and adds one of its own, the
    ruling being
    [DEC-18](docs/design-reading-a-session.md#dec-18-an-unasked-reading-is-permitted-and-gated-on-delivery-first).
    """
    popup_notifier = (
        (lambda _title, _message: deliveries.OUTCOME_NO_LANE)
        if config.frontend_dev is not None
        else bound_popup_notifier(config, diagnostic_sink)
    )
    application = aggregate.Application(
        config,
        state,
        harness_registry.default_harnesses(usage_fetch_enabled=config.usage_fetch_enabled),
        native_notifier=(lambda _: "")
        if config.frontend_dev is not None
        else notifications.native_notifier,
        popup_notifier=popup_notifier,
        diagnostic_sink=diagnostic_sink,
        clock=clock,
        frontend_page_bytes=frontend_page_bytes,
    )
    if record_history:
        # Attached here rather than reached through the overlay source, which is
        # None forever under --no-events: the store's only off switch is
        # --no-history, so the lane must not hang off an unrelated flag.
        application.history_lane = history.Lane(config, diagnostic_sink=diagnostic_sink)
    if record_history and config.unasked_enabled:
        # Two conditions and both are load bearing. `--diagnose` passes
        # `record_history=False` and runs a collection, which must not start a
        # `codex` subprocess while reporting what the stores hold; and the
        # switch is off by default under the ruling cited in this function's
        # docstring, so an installed board never spends the reader's capacity
        # unless they asked it to. It shares
        # `record_history` with the history lane rather than owning a second
        # is-this-diagnose signal, which is the thing there must not be two of.
        application.unasked_lane = unasked.Lane(
            config,
            popup_notifier=popup_notifier,
            # The registry's own display label, so a departure banner says what
            # the board says. Without it a row badged Antigravity produced a
            # notification headed `antigravity`.
            harness_label=application.harness_label,
            diagnostic_sink=diagnostic_sink,
            clock=clock,
        )
    return application


def load_frontend_page() -> bytes | None:
    """Load the dashboard page, or say why it cannot be served.

    A failure serves nothing rather than a stand-in: a dashboard that looks fine over a
    damaged installation would hide the damage.
    """
    try:
        return frontend_page.load_frontend_page()
    except (OSError, UnicodeError, RuntimeError) as exc:
        runtime_io.diag(
            f"Compass: cannot load frontend assets ({type(exc).__name__}: "
            f"{runtime_io.value(exc)}).",
            lambda message: print(message, file=sys.stderr),
        )
        print("Compass: reinstall the plugin to repair this build.", file=sys.stderr)
        return None


def validate_interaction_args(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """Reject a partial collected-session registration boundary."""
    if bool(args.interaction_origin_session) != bool(args.interaction_origin_registration_file):
        parser.error(
            "--interaction-origin-session and --interaction-origin-registration-file "
            "must be used together"
        )


def validate_frontend_args(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    if args.frontend_dev_manifest is None:
        return
    if args.host != "127.0.0.1" or args.daemon or args.diagnose or args.forget:
        parser.error(
            "development frontend requires a foreground server on 127.0.0.1; "
            "diagnose/forget are not development commands"
        )
    for name in (
        "no_observer_model",
        "no_usage",
        "no_git",
        "no_ci_read",
        "no_focus",
        "no_events",
        "no_spacedock",
        "no_tripwires",
        "no_reach",
        "no_ask",
        "no_history",
        "no_plan",
    ):
        setattr(args, name, True)


def prepare_frontend(
    config: RuntimeConfig, args: argparse.Namespace
) -> tuple[RuntimeConfig, bytes | None]:
    if args.frontend_dev_manifest is None:
        return config, load_frontend_page()
    try:
        dev = frontend_dev.admit(args.frontend_dev_manifest, config)
        return dataclasses.replace(config, frontend_dev=dev), frontend_dev.load_page(dev)
    except RuntimeError as exc:
        runtime_io.diag(
            f"Compass: cannot admit development frontend ({runtime_io.value(exc)}).",
            lambda message: print(message, file=sys.stderr),
        )
        return config, None


FOCUS_META_NAME = "compass-focus"
# The focus consumer key is hex, so nothing legitimate is turned away and nothing
# that could close the attribute or open a tag gets in. Checked rather than
# escaped: an escape would make an unexpected token renderable, and a token this
# server did not mint is a bug rather than a value to accommodate.
_FOCUS_TOKEN_CHARS = frozenset("0123456789abcdefABCDEF")


def inject_focus_capability(page: bytes, token: str) -> bytes:
    """Put this run's focus capability into the served document.

    Injected here rather than baked into an asset, and the seam matters: the
    page's bytes are verified against `react.integrity.json`, so a token inside
    `compass_runtime/web/` would break that check and make the page
    non-deterministic. This runs between `load_frontend_page()` and the server
    construction, which leaves the verified bytes untouched.

    Returns the page unchanged when there is nothing safe to inject, because a
    page with no control is the documented off state rather than an error.
    """
    if not token or not set(token) <= _FOCUS_TOKEN_CHARS:
        return page
    marker = b"</head>"
    index = page.find(marker)
    if index < 0:
        return page
    meta = f'<meta name="{FOCUS_META_NAME}" content="{token}">'.encode()
    return page[:index] + meta + page[index:]


def _forget_refused(config: RuntimeConfig, port: int) -> bool:
    # In the family of --stop and --status rather than the family of per-run
    # switches, because what it does is not reversible by running the next
    # command without it. It deletes the file whether or not the store is
    # enabled, and it adds no route: nothing over the loopback port can
    # delete history.
    path = history.store_path(config)
    ends_path = ends.store_path(config)
    annotations_path = annotation_locks.store_path(config)
    summaries_path = summary_store.store_path(config)
    # Refused while an instance is up, because a running dashboard holds its
    # own baseline in memory and republishes it on the next transition: the
    # delete reported success and every record came back. The probe is the
    # one `--status` and `--stop` already use, so it needs neither the home
    # the dashboard was started with nor a state file. It covers the port
    # this invocation names, including a dashboard without a state file.
    # The folder-wide guard below covers every other status and recorded
    # writers on other ports, without masking this known-running diagnostic.
    if lifecycle.instance_status(config, port)["state"] in ("running", "busy"):
        # All three files, because the refusal keeps all three (DRC-4547,
        # DRC-4565): a reader who ran this to drop a recorded end is owed
        # the end store's name, and one who ran it for the discard records
        # is owed the annotation store's. A sentence naming the history
        # store alone reads as though the rest had gone.
        #
        # The clauses differ because the reasons do, and the third is not
        # the first two. The history lane would write its baseline back and
        # the coordinator would go on publishing the ends it still holds,
        # so those two would be undone. The annotation store would not: every
        # mutator re-reads the file inside the lock and `refresh` picks a
        # sweep up on the next collection, which is the deliberate opposite
        # of `history.Lane`. What is true of it is simply that the sweep did
        # not run, because this command refuses whole rather than in parts.
        runtime_io.diag(
            f"Compass: a dashboard is running on port {port} and would "
            f"write {runtime_io.value(path)} back from memory and go on publishing the ends in "
            f"{runtime_io.value(ends_path)}; the summaries in "
            f"{runtime_io.value(summaries_path)} and discard records and progress check history "
            f"in {runtime_io.value(annotations_path)} were not "
            "swept either, because the command refuses whole; stop it with "
            "--stop first, then --forget",
            print,
        )
        return True
    if refusal := lifecycle.forget_refusal(config):
        runtime_io.diag(refusal, print)
        return True
    return False


def _forget_stores(config: RuntimeConfig) -> int:
    path = history.store_path(config)
    ends_path = ends.store_path(config)
    annotations_path = annotation_locks.store_path(config)
    summaries_path = summary_store.store_path(config)
    runtime_io.diag(
        f"Compass: deleted {runtime_io.value(path)}"
        if history.forget(config)
        else f"Compass: no history store at {runtime_io.value(path)}",
        print,
    )
    # The session-end store goes with it (decisions.md, DRC-4547): the
    # command removes the machine's memory of what it observed, and an end
    # this board saw is exactly that class. The running-instance refusal
    # above covers it too, for a neighbouring reason: the coordinator does
    # not republish its memory the way the history lane does, but it still
    # holds the ends it observed and publishes them on every collection, so
    # the delete would change the file and not the board.
    runtime_io.diag(
        f"Compass: deleted {runtime_io.value(ends_path)}"
        if ends.forget(config)
        else f"Compass: no session-end store at {runtime_io.value(ends_path)}",
        print,
    )
    # And the records of what this machine deleted (DRC-4565). A sweep and
    # not a delete, which is the distinction the whole command rests on:
    # a record that Compass discarded something is its memory of an act it
    # observed, and the words a reader typed are not --
    # `annotation_discard.forget`'s docstring says `--forget` does not reach those
    # and it still does not.
    #
    # An unwritable store still holds every record, and reporting that as
    # "no discard records" is the one wrong sentence this command can say.
    # `forget` silences the store's own failure line so this one stands
    # alone; that line is worded for a reader losing what they typed, and
    # here nothing was written and nothing was lost.
    receipt = annotation_discard.ForgetReceipt()
    swept = annotation_discard.forget(config, receipt=receipt)
    location = runtime_io.value(annotations_path)
    kept = []
    if receipt.unmatched:
        kept.append(
            "discard records it could not match safely or progress check history "
            "on unmatched annotations"
        )
    if receipt.repeated_fields:
        kept.append("annotations with repeated fields")
    if receipt.retained_markers:
        kept.append("discard markers on annotations that need repair")
    removed = []
    if receipt.removed_markers:
        removed.append("the other discard records" if kept else "discard records")
    if receipt.removed_checks:
        removed.append("progress check history")
    cleared = " and ".join(removed)
    retained = f"Compass: kept {' and '.join(kept)} in {location}"
    runtime_io.diag(
        {
            annotation_words.FORGET_SWEPT: f"Compass: cleared {cleared} in {location}",
            annotation_words.FORGET_NOTHING: (
                f"Compass: no discard records or progress check history in {location}"
            ),
            annotation_words.FORGET_KEPT_UNBOUND: f"{retained}. There was nothing else to remove.",
            annotation_words.FORGET_SWEPT_EXCEPT_UNBOUND: (
                f"{retained}. Compass removed {cleared}."
            ),
            annotation_words.FORGET_UNWRITABLE: (
                f"Compass: could not write {location}, so any discard "
                "records and progress check history are still there. "
                "Check write access to the file and its folder, then run --forget again."
            ),
            annotation_words.FORGET_UNTRUSTED: (
                f"Compass: {location} could not be read, "
                "so nothing in it was "
                "changed; move or repair that file and run --forget again"
            ),
        }[swept],
        print,
    )
    if receipt.retained_markers:
        runtime_io.diag("Repair the affected annotations, then run --forget again.", print)
    if receipt.damaged_numbers:
        runtime_io.diag(
            f"Compass: kept goal revisions with missing or invalid numbers in {location}.", print
        )
    # The digests of corrections the reader copied (DRC-4678): no text, and
    # the machine's memory of an act, the class the discard records are in.
    # Deleted with the other two, and the refusal above returns before it.
    copies_path = copied_corrections.store_path(config)
    runtime_io.diag(
        f"Compass: deleted {runtime_io.value(copies_path)}"
        if copied_corrections.forget(config)
        else f"Compass: no copied-correction store at {runtime_io.value(copies_path)}",
        print,
    )
    # The lane states the board saved for the SessionStart summary: published state words and
    # lane IDs only, and the board's to write again on its next plan read.
    from compass_runtime.plan import summary_states, tracker_statuses  # noqa: PLC0415

    states_path = summary_states.path(config.state_home)
    runtime_io.diag(
        f"Compass: deleted {runtime_io.value(states_path)}"
        if summary_states.forget(config.state_home)
        else f"Compass: no saved plan lane states at {runtime_io.value(states_path)}",
        print,
    )
    statuses_forgotten = tracker_statuses.forget(config.state_home)
    runtime_io.diag(
        "Compass: cleared saved tracker statuses"
        if statuses_forgotten
        else "Compass: could not clear every saved tracker status file",
        print,
    )
    summary_outcome = summary_store.forget(config)
    runtime_io.diag(
        f"Compass: summary store {runtime_io.value(summaries_path)}: {summary_outcome}",
        print,
    )
    parents_forgotten = declared_parent_store.forget(config)
    runtime_io.diag(
        "Compass: forgot parent declarations"
        if parents_forgotten
        else "Compass: could not forget parent declarations; the store is unavailable",
        print,
    )
    permission_forgotten = lane_permission.forget(config)
    runtime_io.diag(
        "Compass: forgot reading permission; unexpired spend timestamps remain"
        if permission_forgotten
        else "Compass: could not forget reading permission; the store is unavailable",
        print,
    )
    logs_forgotten = lifecycle.forget_logs(config)
    runtime_io.diag(
        "Compass: forgot daemon logs"
        if logs_forgotten
        else "Compass: could not forget daemon logs",
        print,
    )
    context_forgotten = context_windows.forget(config)
    runtime_io.diag(
        "Compass: forgot learned context limits"
        if context_forgotten
        else "Compass: could not forget learned context limits; the store is unavailable",
        print,
    )
    return int(
        not (
            logs_forgotten
            and permission_forgotten
            and parents_forgotten
            and context_forgotten
            and statuses_forgotten
        )
        or summary_outcome == "unwritable"
        or swept == annotation_words.FORGET_UNWRITABLE
    )


def _forget(config: RuntimeConfig, port: int) -> int:
    if _forget_refused(config, port):
        return 1
    try:
        with lifecycle.state_folder_lock(config):
            # The preflight can race publication; only this check under the shared
            # lock authorizes deletion, and the lock covers the last consent write.
            if _forget_refused(config, port):
                return 1
            return _forget_stores(config)
    except daemon_log.StateOwnershipError as exc:
        runtime_io.diag(
            f"Compass: cleanup refused ({runtime_io.value(exc)}); no stores were changed.", print
        )
        return 1


def run_one_shot(
    args: argparse.Namespace,
    config: RuntimeConfig,
    state: RuntimeState,
) -> int | None:
    """The commands that report and exit, or None when this run is to serve.

    Gathered out of `main` rather than left as consecutive branches there,
    because `main` sits on ruff's branch cap and `--forget` was the flag that
    put it over. They are one family: each answers a question or performs one
    irreversible act, none of them binds a socket, and `--daemon` is refused
    with each.
    """
    if args.internal is not None:
        try:
            if args.internal is not True:
                update_check.save_internal(config, args.internal == "on")
            print("on" if update_check.internal(config) else "off")
        except OSError:
            runtime_io.diag("Compass: the internal marker could not be saved.", print)
            return 1
        return 0
    if args.diagnose:
        # No recording lane: diagnostics read the stores and report, and
        # `SKILL.md` sends the reader here first whenever a harness is missing.
        report = diagnostics.diagnose(build_application(config, state, record_history=False))
        runtime_io.diag(
            json.dumps(report, indent=2) if args.json else diagnostics.render_diagnosis(report),
            print,
        )
        return 0
    if args.forget:
        return _forget(config, args.port)
    if args.stop:
        message, code = lifecycle.stop_instance(config, args.port)
        runtime_io.diag(message, print)
        return code
    if args.status:
        status = lifecycle.instance_status(config, args.port)
        runtime_io.diag(lifecycle.render_status(status), print)
        return 0 if status["state"] == "running" else 1
    return None


_STARTUP_OPTIONS = ("--allow-host", "--host", "--login-proxy", "--allow-user")


def _client_server_argv(args: argparse.Namespace, argv: Sequence[str]) -> list[str]:
    if not args.allow_host:
        return list(argv)
    # argparse already validated these startup values. Remove them only from
    # the terminal operation's grammar; ServerOptions carries them to its start.
    rest: list[str] = []
    tokens = iter(argv)
    for token in tokens:
        if token in _STARTUP_OPTIONS:
            next(tokens)
        elif not token.startswith(tuple(option + "=" for option in _STARTUP_OPTIONS)):
            rest.append(token)
    return rest


def _group_without_port(argv: list[str]) -> list[str]:
    remaining: list[str] = []
    skip = False
    for arg in argv:
        if skip:
            skip = False
        elif arg == "--port":
            skip = True
        elif not arg.startswith("--port="):
            remaining.append(arg)
    return remaining


def refuse_login_proxy_without_its_parts(
    parser: argparse.ArgumentParser, args: argparse.Namespace
) -> None:
    """A trusted user header needs the proxy that sets it, a name it serves, and a reader list.

    Any one alone would read as switched on while admitting nobody, or, worse, an --allow-user
    list with no proxy would look like protection that nothing enforces.
    """
    if (args.login_proxy or args.allow_user) and not (
        args.login_proxy and args.allow_user and args.allow_host
    ):
        parser.error("--login-proxy and --allow-user need each other and at least one --allow-host")


# What may ride with --plan-slice: its own lane, the plan switch it honours, and the update-check
# switch, which a preview never uses. Anything else names a second operation.
_PLAN_SLICE_COMPANIONS: Final = frozenset({"plan_slice", "lane", "no_plan", "no_update_check"})


def _given_options(argv: Sequence[str]) -> set[str]:
    """The destinations `argv` names, even where it repeats a default value."""
    parser = build_parser()
    for action in parser._actions:  # noqa: SLF001 - argparse has no public way to suppress defaults
        action.default = argparse.SUPPRESS
    return set(vars(parser.parse_args(argv)))


def _plan_slice(
    parser: argparse.ArgumentParser, args: argparse.Namespace, argv: Sequence[str]
) -> int:
    if _given_options(argv) - _PLAN_SLICE_COMPANIONS:
        parser.error("--plan-slice stands alone, with only --lane, --no-plan and --no-update-check")
    if args.no_plan:
        return 0
    from compass_runtime.plan import publish  # noqa: PLC0415 - only the preview needs it here

    summary = publish.session_summary(
        terminal_client.state_home(os.environ),
        lane=args.lane if args.lane is not None else os.environ.get("COMPASS_LANE"),
    )
    if summary:
        # The bytes a session would get, whatever this terminal's encoding.
        sys.stdout.flush()
        sys.stdout.buffer.write(summary.encode("utf-8") + b"\n")
        sys.stdout.buffer.flush()
    return 0


def run_client_operation(args: argparse.Namespace, argv: Sequence[str]) -> int | None:  # noqa: PLR0912, PLR0915 - one dispatch per operation
    """The operations the terminal client owns, when `args` named one; None to carry on.

    These reads beside other options honor only `--port` (and `--project` and `--drift` their
    `--session`), and only when it was typed:
    `args.port` always holds 4553 when the flag was left out, and passing that would turn off the
    client's discovery of a dashboard on another port.
    """
    if (args.update or args.again) and not args.summary:
        build_parser().error("--update and --again need --summary")
    startup = terminal_client.server_start_kwargs(
        terminal_client.ServerOptions(
            args.host, tuple(args.allow_host), args.login_proxy or "", tuple(args.allow_user)
        )
        if args.allow_host
        else None
    )
    argv = _client_server_argv(args, argv)
    if args.monitor:
        claimed, off, session = terminal_client.parse_monitor_args(
            [arg for arg in argv if arg != "--no-update-check"]
        )
        if not claimed:
            build_parser().error("--monitor accepts --off, --session and server startup options")
        return terminal_client.run_monitor(
            off=off, session=session, no_update_check=args.no_update_check, **startup
        )
    if args.auto_steer:
        claimed, off, session, choice = terminal_auto_steer.parse(
            [arg for arg in argv if arg != "--no-update-check"]
        )
        if not claimed:
            build_parser().error(
                "--auto-steer accepts ask, finish, keep, now or cancel, --off, --session "
                "and server startup options"
            )
        return terminal_auto_steer.run(
            off=off, session=session, choice=choice, no_update_check=args.no_update_check, **startup
        )
    if args.summary or args.summaries:
        remaining = [arg for arg in argv if arg != "--no-update-check"]
        for index, arg in enumerate(remaining):
            if arg == "--port":
                del remaining[index : index + 2]
                break
            if arg.startswith("--port="):
                del remaining[index]
                break
        typed = any(a == "--port" or a.startswith("--port=") for a in argv)
        if remaining in (["--summaries", "off"], ["--summaries=off"]):
            return terminal_client.run_summaries_off(port=args.port if typed else None)
        summary = terminal_client.parse_summary_args(remaining)
        if summary is None:
            build_parser().error(
                "--summary accepts --update or --again, "
                "with --session, --port and --no-update-check only"
            )
        return terminal_client.run_summary(
            summary,
            port=args.port if typed else None,
            no_update_check=args.no_update_check,
            **startup,
        )
    if args.set_group is not None:
        remaining = _group_without_port([arg for arg in argv if arg != "--no-update-check"])
        group = terminal_client.parse_group_args(remaining)
        if group is None:
            build_parser().error(
                "--set-group accepts LABEL, --session, --port and --no-update-check only"
            )
        typed = any(a == "--port" or a.startswith("--port=") for a in argv)
        return terminal_client.run_group(
            *group,
            port=args.port if typed else None,
            no_update_check=args.no_update_check,
            **startup,
        )
    if args.goal is not None:
        remaining = [arg for arg in argv if arg != "--no-update-check"]
        for index, arg in enumerate(remaining):
            if arg == "--port":
                del remaining[index : index + 2]
                break
            if arg.startswith("--port="):
                del remaining[index]
                break
        goal = terminal_client.parse_goal_args(remaining)
        if goal is None:
            build_parser().error(
                "--goal accepts text, --clear or --adopt, "
                "with --session, --port and --no-update-check only"
            )
        typed = any(a == "--port" or a.startswith("--port=") for a in argv)
        return terminal_client.run_goal(
            goal,
            port=args.port if typed else None,
            no_update_check=args.no_update_check,
            **startup,
        )
    if args.pause_model_calls:
        remaining = [arg for arg in argv if arg != "--pause-model-calls"]
        if not (
            not remaining
            or (len(remaining) == 2 and remaining[0] == "--port")
            or (len(remaining) == 1 and remaining[0].startswith("--port="))
        ):
            build_parser().error("--pause-model-calls stands alone or with --port")
        typed = any(a == "--port" or a.startswith("--port=") for a in argv)
        return terminal_client.run_pause_model_calls(port=args.port if typed else None)
    if args.version:
        return terminal_client.print_version()
    typed = any(a == "--port" or a.startswith("--port=") for a in argv)
    if args.sessions:
        return terminal_client.run_sessions(args.sessions, port=args.port if typed else None)
    if args.project:
        return terminal_client.run_project(session=args.session, port=args.port if typed else None)
    if args.drift:
        return terminal_client.run_drift(
            again=args.drift == "again",
            session=args.session,
            port=args.port if typed else None,
            no_update_check=args.no_update_check,
            **startup,
        )
    return None


def main(argv: Sequence[str] | None = None) -> int:  # noqa: PLR0912, PLR0915 — each serve path owns its readiness report
    """Parse, assemble, and run. Returns an exit code.

    argparse keeps its own SystemExit for --help and usage errors; every other
    exit is a returned code, so the CLI is callable from a test without
    catching SystemExit.
    """
    child_role = os.environ.pop("_COMPASS_DAEMON_CHILD", "")
    if child_role.startswith("writer:") and not argv:
        return daemon_log.drain_log(int(child_role.removeprefix("writer:")))
    lifecycle.unignore_sigterm()
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.plan_slice:
        return _plan_slice(parser, args, sys.argv[1:] if argv is None else argv)
    if args.lane is not None:
        parser.error("--lane requires --plan-slice")
    refuse_login_proxy_without_its_parts(parser, args)
    answered = run_client_operation(args, sys.argv[1:] if argv is None else argv)
    if answered is not None:
        return answered
    refuse_footer_with_other_options(parser, args)
    # Sampled before the combination check: the start stamp names this process,
    # and must not shift depending on which validation ran first.
    started = time.time()
    if args.daemon and (
        args.diagnose or args.stop or args.status or args.forget or args.internal is not None
    ):
        # These commands exit without serving, so --daemon cannot apply.
        # Accepting it silently would teach that it had been honored.
        parser.error(
            "--daemon cannot be combined with --diagnose, --stop, --status, --forget or --internal"
        )
    validate_interaction_args(parser, args)
    validate_frontend_args(parser, args)
    config, state = build_runtime(args, started=started)

    one_shot = run_one_shot(args, config, state)
    if one_shot is not None:
        return one_shot
    args.spawned_child = config.os_name == "nt" and child_role == "1" and not args.daemon

    if not runtime_io.sqlite_available():
        runtime_io.diag(
            f"Compass: sqlite3 unavailable ({runtime_io.value(runtime_io.SQLITE_IMPORT_ERROR)}) "
            "— OpenCode, "
            "Cursor, Goose and Kilo Code sessions cannot be read; Antigravity still appears "
            "but without its token rate or turn ETA. Install the sqlite3 "
            "extension for this interpreter to enable them.",
            print,
        )
    # After the recovery commands above, so --status and --stop still work on an
    # installation whose assets are missing, and while stderr is still attached.
    config, page_bytes = prepare_frontend(config, args)
    state.config = config
    if page_bytes is None:
        return 1
    if refusal := lifecycle.start_refusal(config, args.port):
        runtime_io.diag(refusal, print)
        return 1
    lifecycle.sweep_stale_states(config)
    log_file = lifecycle.log_path(config, args.port)
    if args.daemon and not daemon_start.prepare_daemon_home(config, log_file):
        # Reported already; the message has to reach the terminal that asked,
        # which is why this is checked before anything detaches.
        return 1

    if args.daemon and config.os_name == "nt":
        # No fork on Windows: re-spawn, then wait to be sure
        # ([D-2](docs/design-daemon.md#d-2)).
        # This branch returns before any bind, so the parent never holds the port it handed
        # over, and never constructs a server at all — the spawned foreground
        # child owns the bind and therefore owns reporting a bind failure.
        message, code = daemon_start.await_spawned(
            config,
            daemon_start.spawn_detached(config, args, log_file),
            args.port,
            log_file,
        )
        if code == 0:
            update_check.print_startup_hint(config)
        runtime_io.diag(message, print)
        return code

    # Assembly is inert. The serving process publishes before binding so every
    # process that can use the stores is discoverable by --forget on any port.
    try:
        application = build_application(config, state, frontend_page_bytes=page_bytes)
        # Constructed inert and attached both ways: the coordinator reads the
        # application to collect, and the application reads the coordinator for
        # overlays. Nothing has started a thread yet, which is what lets the
        # daemon fork below happen safely.
        attach_footer_lines(application, config)
        coordinator = None
        if not args.no_events:
            coordinator = observation.Observation(application, load_parent_claims=False)
            application.overlays = coordinator
        server = build_server(
            (args.host, args.port),
            application,
            page_bytes,
            coordinator,
        )
    except OSError as exc:
        runtime_io.diag(http_server.bind_error_message(exc, args.port, args.host), print)
        return 1

    announce_fd: int | None = None
    if args.daemon:
        role, fd = daemon_start.fork_daemon()
        if role == "parent":
            # The daemon owns the unbound socket; this parent only waits for readiness.
            with contextlib.suppress(OSError):
                server.server_close()
            message, code = daemon_start.await_daemon(config, fd, args.port, log_file)
            if code == 0:
                update_check.print_startup_hint(config)
            runtime_io.diag(message, print)
            return code
        announce_fd = fd
        daemon_log.daemon_redirect_stdio(log_file)

    try:
        lifecycle.serve(
            config,
            server,
            args.port,
            started=started,
            announce_fd=announce_fd,
            before_ready=lambda: prepare_serving(server, application, args, coordinator),
        )
    except daemon_log.StateOwnershipError as exc:
        runtime_io.diag(runtime_io.value(exc), print)
        return 1
    except OSError as exc:
        runtime_io.diag(http_server.bind_error_message(exc, args.port, args.host), print)
        return 1
    return 0
