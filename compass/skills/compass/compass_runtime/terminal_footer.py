"""The status line's two operations: the footer it prints and the quota windows it forwards.

`--footer` is the one operation that never reaches the dashboard. It runs on every status line
refresh, so it reads what the dashboard already wrote and the JSON the status line hands it.
`terminal_client` imports `http.client` only in the functions that do reach the dashboard, which
keeps it out of this command's import set. `--forward-usage` runs on the same refresh beside it
and does reach the dashboard, once, with Claude's two quota windows and nothing else; it is a
separate operation so the footer's promise stays whole.
"""

from __future__ import annotations

import json
import math
import os
import re
import stat
import time
from typing import TYPE_CHECKING, Any, Final, NamedTuple

from compass_runtime import terminal_client, terminal_sessions

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import TextIO


# Four times the dashboard's 15 s refresh of its line files: one missed refresh and the
# collection that follows it still leave the file fresh. A constant here rather than a
# `config.py` value because the footer's time budget is mostly imports, so it never loads `config`.
LINE_STALE_SEC: Final = 60.0
# `--forward-usage`'s whole budget after stdin: discovery and the one POST together. A status line
# waits for its command, so this bounds what a hung or missing dashboard can cost each refresh; a
# live loopback dashboard answers both in a few milliseconds.
FORWARD_BUDGET_SEC: Final = 1.0
FORWARD_ROUTE: Final = "/api/usage/claude"
FORWARD_REPLY_CAP_BYTES: Final = 1024
LINE_CAP_BYTES: Final = 8192
# A file dated further ahead than this is a clock that moved or a file nobody wrote.
LINE_FUTURE_SLACK_SEC: Final = 5.0
LABEL_CAP_CHARS: Final = 40
SHAPE_VERSION: Final = 1
FOOTER_DIRECTORY: Final = "footer"
_MS_EPOCH_FLOOR: Final = 1e11  # a seconds value this large is the year 5138; it is milliseconds
# Cortado's rule for a reset written as text: a full ISO 8601 date and time, an optional fraction
# and an optional offset, and nothing else. A bare date would be read as midnight.
_ISO_RESET = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]+)?(Z|[+-][0-9]{2}:[0-9]{2})?"
)


def parse_footer_args(argv: list[str]) -> tuple[bool, str | None]:
    """Whether `argv` is exactly a footer request, and the `--session` value it carries.

    `--footer` once, and optionally `--session X` or `--session=X` once, in either order.
    Anything else is not the client's: argparse keeps judging it.
    """
    rest = list(argv)
    if rest.count("--footer") != 1:
        return False, None
    rest.remove("--footer")
    if not rest:
        return True, None
    if len(rest) == 1 and rest[0].startswith("--session="):
        return True, rest[0][len("--session=") :]
    if len(rest) == 2 and rest[0] == "--session":
        return True, rest[1]
    return False, None


class Window(NamedTuple):
    """One quota window the status line reported: its label, percent used and reset (epoch)."""

    label: str
    used: float
    resets_at: float | None


class Line(NamedTuple):
    """What the dashboard last wrote for one session: others waiting (None if unmeasured)."""

    waiting: int | None
    blind: tuple[str, ...]
    monitor: bool = False
    stored_progress: str | None = None
    last_end: tuple[str, float] | None = None
    model_calls_paused: bool | None = None


# Copies of the producer vocabularies, held equal by tests without importing the runtime here.
FOOTER_LEVELS: Final = terminal_sessions.STORED_DEPARTURE_LEVELS
# Short forms of the page's `drift/monitor.ts` END_NOTES; the reader's own Off stays silent.
MONITOR_END_NOTES: Final = {
    "ended": "monitor off: session ended",
    "left": "monitor off: check-in expired",
    "paused": "monitor off",
    "unanswered": "monitor off: no answer",
    "declined": "monitor off: as you asked",
    "cap": "monitor off: check limit reached",
    "settings-refused": "monitor off: Claude Code settings",
    "stopped": "",
}
MONITOR_END_SEC: Final = 300.0


_WINDOWS: Final = (("five_hour", "5h"), ("seven_day", "7d"))


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    try:
        return float(value) if math.isfinite(value) else None
    except OverflowError:
        # A JSON integer past a float's range: `isfinite` raises on it, and the blanket handler
        # in `run_footer` would then hide a valid waiting count along with the window.
        return None


def _reset_epoch(value: object) -> float | None:
    """Epoch seconds, or ISO text, or None. No capture of the real payload exists yet, so both."""
    if isinstance(value, str):
        from datetime import UTC, datetime  # noqa: PLC0415

        try:
            moment = datetime.fromisoformat(value.strip())
        except ValueError:
            return None
        return (moment if moment.tzinfo else moment.replace(tzinfo=UTC)).timestamp()
    seconds = _number(value)
    return seconds if seconds is not None and 0 < seconds < _MS_EPOCH_FLOOR else None


def tightest_window(payload: Mapping[str, Any] | None, now: float) -> Window | None:
    """The window with the higher percent used, among those that can be read and have not reset.

    A percent that is not a number from 0 to 100 withholds its window: zero would be a statement
    about the schema. A window that has already reset describes a finished period, so it is
    dropped rather than shown at its old, alarming figure. A usable percent with no usable reset
    is kept and shown without one.
    """
    limits = payload.get("rate_limits") if payload is not None else None
    if not isinstance(limits, dict):
        return None
    found: list[Window] = []
    for key, label in _WINDOWS:
        window = limits.get(key)
        if not isinstance(window, dict):
            continue
        used = _number(window.get("used_percentage"))
        if used is None or not 0 <= used <= 100:
            continue
        resets_at = _reset_epoch(window.get("resets_at"))
        if resets_at is not None and resets_at <= now:
            continue
        found.append(Window(label, used, resets_at))
    # Higher use first, then the sooner reset (none last), then the five-hour window.
    found.sort(key=lambda w: (-w.used, math.inf if w.resets_at is None else w.resets_at))
    return found[0] if found else None


def _until(seconds: float) -> str:
    minutes = max(1, int(seconds // 60))
    if minutes >= 1440:
        return f"{minutes // 1440}d {minutes % 1440 // 60}h"
    if minutes >= 60:
        return f"{minutes // 60}h {minutes % 60}m"
    return f"{minutes}m"


def format_window(window: Window, now: float) -> str:
    text = f"{window.label} {int(window.used + 0.5)}%"
    if window.resets_at is None:
        return text
    return f"{text} resets in {_until(window.resets_at - now)}"


def line_name(harness: str, sid: str) -> str:
    """The dashboard's name for one session's file, written again because the client imports no
    runtime module. A test holds the two equal.
    """
    import hashlib  # noqa: PLC0415

    return f"{harness}-{hashlib.sha256(sid.encode('utf-8', 'replace')).hexdigest()[:32]}.json"


def _label(value: object) -> str | None:
    ok = isinstance(value, str) and 0 < len(value) <= LABEL_CAP_CHARS
    return (
        value
        if ok and isinstance(value, str) and value.isprintable() and value == value.strip()
        else None
    )


def read_line(home: str, session: terminal_client.Session, now: float) -> Line | None:
    """The dashboard's file for `session`, or None for anything that is not fresh and plain.

    Missing, unreadable, not a regular file, oversized, not JSON, another shape version, older
    than the ceiling or dated in the future all leave the segments out. The file is opened
    without following a link, and the name is a hash, so an outside id reaches no path.
    """
    path = os.path.join(home, FOOTER_DIRECTORY, line_name(session.harness, session.sid))
    try:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        fd = os.open(path, flags)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                return None
            raw = os.read(fd, LINE_CAP_BYTES + 1)
        finally:
            os.close(fd)
        data = json.loads(raw) if len(raw) <= LINE_CAP_BYTES else None
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(data, dict) or type(data.get("v")) is not int or data["v"] != SHAPE_VERSION:
        return None
    at = _number(data.get("at"))
    if at is None or at > now + LINE_FUTURE_SLACK_SEC or now - at > LINE_STALE_SEC:
        return None
    waiting = data.get("waiting")
    count = waiting if type(waiting) is int and waiting >= 0 else None
    labels = data.get("blind")
    blind = tuple(x for x in (_label(v) for v in labels) if x) if isinstance(labels, list) else ()
    monitor = data.get("monitor") is True
    # Older dashboards published a live estimate as "level". Only the stored verdict can name one.
    stored = terminal_sessions.stored_departure({**data, "harness": session.harness})
    raw_end = data.get("last_end")
    last_end = None
    if data.get("monitor") is False and isinstance(raw_end, dict):
        reason, ended_at = raw_end.get("reason"), _number(raw_end.get("at"))
        if (
            isinstance(reason, str)
            and reason in MONITOR_END_NOTES
            and ended_at is not None
            and ended_at <= now + LINE_FUTURE_SLACK_SEC
        ):
            last_end = (reason, ended_at)
    paused = data.get("model_calls_paused")
    return Line(count, blind, monitor, stored, last_end, paused if type(paused) is bool else None)


def _monitor_note(line: Line, now: float) -> str:
    if line.monitor:
        return "Live monitor on"
    if line.last_end is not None:
        reason, ended_at = line.last_end
        if -LINE_FUTURE_SLACK_SEC <= now - ended_at < MONITOR_END_SEC:
            return MONITOR_END_NOTES.get(reason, "")
    return ""


def compose_footer(payload: Mapping[str, Any] | None, line: Line | None, now: float) -> str:
    """The one line: monitor, waiting, who cannot report a wait, then the tightest quota window.

    A stored departure and the monitor state are independent. A steady board is silent.
    """
    parts: list[str] = []
    if line is not None:
        if line.model_calls_paused is True:
            parts.append("AI use paused")
        if word := FOOTER_LEVELS.get(line.stored_progress or ""):
            parts.append(word)
        if note := _monitor_note(line, now):
            parts.append(note)
    if line is not None and line.waiting:
        parts.append(f"{line.waiting} waiting")
    if line is not None and line.blind:
        parts.append(f"waits not reported for {', '.join(line.blind)}")
    window = tightest_window(payload, now)
    if window is not None:
        parts.append(format_window(window, now))
    return " · ".join(parts)


def run_footer(
    argv: list[str],
    environ: Mapping[str, str],
    stdin: TextIO | None,
    stdout: TextIO,
    *,
    now: float | None = None,
) -> int:
    """Print the status line segment. Always 0, and silent when it cannot tell.

    A status line discards stderr and shows a nonzero exit as nothing useful, so every failure
    here is an empty line. It sends no request: there is nothing in this path that could.
    """
    try:
        moment = time.time() if now is None else now
        flag = parse_footer_args(argv)[1]
        payload = terminal_client.read_status_line(stdin)
        session = terminal_client.resolve_session(flag, environ, None, payload=payload or {})
        if isinstance(session, terminal_client.Session):
            line = read_line(terminal_client.state_home(environ), session, moment)
            text = compose_footer(payload, line, moment)
            if text:
                stdout.write(text + "\n")
    except Exception:  # noqa: BLE001 — nothing may reach a status bar but the line
        return 0
    return 0


def _strict_reset(value: object) -> float | None:
    """A reset as epoch seconds, from a number or a full ISO 8601 stamp only."""
    if isinstance(value, str) and _ISO_RESET.fullmatch(value) is None:
        return None
    return _reset_epoch(value)


def forwarded_windows(payload: Mapping[str, Any] | None, now: float) -> dict[str, dict[str, Any]]:
    """The two windows `--forward-usage` may send, rebuilt from their four numbers.

    Only `rate_limits.five_hour` and `rate_limits.seven_day` are read, and of each only
    `used_percentage` and `resets_at`. The body is built fresh from those, so the session id,
    transcript path, folder, model, cost and `spend_limit` the payload also carries cannot ride
    along. A window is withheld when its percent is not a number from 0 to 100, or its reset is
    not a number or a full ISO stamp, or has already passed: the board needs the reset to tell
    a newer window from an older one, and drops a finished period anyway.
    """
    limits = payload.get("rate_limits") if payload is not None else None
    if not isinstance(limits, dict):
        return {}
    found: dict[str, dict[str, Any]] = {}
    for key, _label in _WINDOWS:
        window = limits.get(key)
        if not isinstance(window, dict):
            continue
        used = _number(window.get("used_percentage"))
        resets_at = _strict_reset(window.get("resets_at"))
        if used is None or not 0 <= used <= 100 or resets_at is None or resets_at <= now:
            continue
        found[key] = {"used_percentage": window["used_percentage"], "resets_at": int(resets_at)}
    return found


def run_forward_usage(
    stdin: TextIO | None,
    *,
    environ: Mapping[str, str] | None = None,
    port: int | None = None,
    now: float | None = None,
) -> int:
    """Hand Claude Code's quota windows to the board. Always 0, and never a word.

    A status line shows whatever its command prints, so this prints nothing, and it exits 0
    whatever happens because a failure here must not disturb the line beside it. It never
    starts a dashboard: a status line refresh is no reason to launch one. Without a usable
    window it sends nothing, so a session's first render, before Claude Code has any
    `rate_limits`, costs no connection at all.
    """
    try:
        moment = time.time() if now is None else now
        windows = forwarded_windows(terminal_client.read_status_line(stdin), moment)
        if windows:
            env = os.environ if environ is None else environ
            _forward(terminal_client.state_home(env), {"rate_limits": windows}, port)
    except Exception:  # noqa: BLE001 — nothing may reach a status bar, and the exit stays 0
        return 0
    return 0


def _forward(home: str, body: Mapping[str, Any], port: int | None) -> None:
    """Post `body` to the newest-started dashboard, all inside one budget.

    Discovery is `find_dashboard`'s, rewritten only to share one deadline across the probes and
    the post, so eight stale state files cannot cost eight health timeouts on one refresh. The
    reply is not read for meaning: an older dashboard's 404 and a refusal are both silence here.
    """
    end = time.monotonic() + FORWARD_BUDGET_SEC
    best: terminal_client.Dashboard | None = None
    for candidate in terminal_client.candidate_ports(home, port):
        left = end - time.monotonic()
        if left <= 0:
            return
        answer = terminal_client.probe(candidate, min(left, terminal_client.HEALTH_TIMEOUT_SEC))
        if isinstance(answer, terminal_client.Dashboard) and (
            best is None or answer.started > best.started
        ):
            best = answer
    left = end - time.monotonic()
    if best is None or left <= 0:
        return
    terminal_client.post(best.port, FORWARD_ROUTE, body, timeout=left, cap=FORWARD_REPLY_CAP_BYTES)
