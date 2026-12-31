"""What `--drift` and `--drift again` do: read a session against the reader's goal, from a shell.

Standard library only, importing `terminal_sessions`, `terminal_intent` and `terminal_reading`, for
the reason `terminal_client` gives: a short command answers before any collector loads
([R-1](docs/design-runtime-architecture.md#r-1-one-responsibility-per-file-and-the-launcher-owns-none)).
`terminal_client` resolves the session, finds or starts the dashboard and hands this module a
`Board`: the four loopback exchanges it needs and nothing else, so every rule here runs against a
fake in the tests.

This module decides a press and runs it. `terminal_intent` holds the goal a goal-less session
arrives with and where it came from, and `terminal_reading` turns a published reading into lines.
What is ported from the page here is the refusals an Analyze press can meet (`drift/route.ts`,
`drift/actions.ts`) and the allowance drawn above it (`api/promptCapacity.ts`, held by
`frontend/test/fixtures/prompt-allowance.json` in both suites). A refusal's wording changes only
where the page's names a place on the page.

A press here settles nothing: no `settle_through`, no `/api/annotate`, no `/api/direction`. That is
the page's own Analyze, under which an unsettled later message demotes a departure it could change;
the output says how many were left and that the session page can answer them.
"""

from __future__ import annotations

import json
import math
import re
import signal
import time
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING, Any, Final, NamedTuple, Protocol

from compass_runtime import terminal_intent, terminal_reading, terminal_sessions
from compass_runtime.terminal_sessions import names, printable, printable_text

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping
    from typing import TextIO

Row = dict[str, Any]

# How often a running reading is asked about. The board's own `/api/data` read, which measured about
# 1 MB on a real board (`terminal_client.DATA_CAP_BYTES`), so not much faster than the page polls.
POLL_SEC: Final = 5.0
# Inside a session the command runs under the harness's tool timeout, two minutes by default in
# Claude Code's documentation (not measured here). Stopping short of it leaves the job running and
# says so; a plain `--drift` attaches to it or prints what it stored and spends nothing, which is
# how a long reading still reaches the reader there. "Inside a session" is every run not `at_shell`,
# so a `--session` run read through a pipe is capped too. A terminal waits for the job or Ctrl+C.
# The budget counts from the command's start, so a dashboard it started and slow board reads come
# out of it; a wait counted from its own start once overran the timeout it was set under.
IN_SESSION_WAIT_SEC: Final = 100.0
# A press is sent only with one exchange's full timeout (terminal_client's
# DRIFT_REQUEST_TIMEOUT_SEC) and one poll left, so the run can still say whether it started: a
# press cut short is unknowable.
PRESS_RESERVE_SEC: Final = 35.0
# What the wait keeps back for its last board read, which `terminal_client` cuts to what is left.
LAST_READ_SEC: Final = 5.0
EXIT_INTERRUPTED: Final = 130
# How the skill's own run, and only it, names the next step: a plugin install has no
# `spacedock-compass` on PATH, and this is the command the person types in the session.
SKILL_COMMAND: Final = "/compass:compass"
# What the reader types in Codex, where the skill is invoked as `$compass <action>`.
CODEX_SKILL_COMMAND: Final = "$compass"


def skill_command(harness: str) -> str:
    return CODEX_SKILL_COMMAND if harness == "codex" else SKILL_COMMAND


# The page's refusal sentences (`drift/sentences.ts`, `intent/sentences.ts`, `drift/route.ts`,
# `drift/actions.ts`). Where the page's words name the page itself, the terminal names the session
# page instead; every other sentence is the page's own.
SAVE_STEP: Final = "Save a goal on the session page to analyze drift."
NO_WORDS: Final = (
    f"Nothing has been typed for this session, so there is nothing to read it against. {SAVE_STEP}"
)
MODEL_UNREAD: Final = (
    "Reading availability has not been read, so no reading can be offered. "
    "Compass asks again with the next update."
)
MODEL_OFF: Final = (
    "Model calls are off for this run. Restart without --no-observer-model or its alias "
    "--no-harness-usage to allow a reading."
)
UNAUTHORIZED: Final = (
    "Analyzing drift is not enabled in this build, because the abstention check that gates it has "
    "not been recorded. It waits on a later release; nothing here lifts it."
)
ANNOTATIONS_OFF: Final = (
    "Annotations are off for this run. Start without --no-annotations to type a goal and analyze "
    "drift."
)
ROUTE_UNREAD: Final = (
    "Who would read this session is not published, so no analysis is offered. "
    "Compass asks again with the next update."
)
POLICY_UNREADABLE: Final = (
    "Reading permission or its daily budget could not be read or saved. Restore access to the "
    "Compass store before checking progress."
)
READINGS_OFF: Final = "AI use is paused. Nothing is sent until you resume."
PROMPT_TIME_UNPUBLISHED: Final = (
    "The prompt time was not published, so it cannot be adopted. Type a goal to check progress."
)
_REVIEW_RECIPIENT: Final = (
    "Review What is sent on the session page to see who will receive the check."
)
PROVIDER_CHANGED: Final = (
    "The reader for this session changed while this was sending, so nothing was sent. "
    f"{_REVIEW_RECIPIENT}"
)
DESTINATION_CHANGED: Final = (
    "Where this session would be sent changed while this was sending, so nothing was sent. "
    f"{_REVIEW_RECIPIENT}"
)
REVISION_CHANGED: Final = (
    "No analysis was started: your intent changed while this was sending. "
    "Run it again to read against your words as they stand."
)
SEND_SETTINGS_CHANGED: Final = (
    "Check settings changed. No check started. Review What is sent on the session page "
    "before running the command again."
)
CLIENT_OUTDATED: Final = (
    "Compass could not confirm what this check would send. No check started. "
    "Update Compass and restart the board on the computer running it."
)
CLIENT_OUTDATED_IN_SESSION: Final = (
    "Compass could not confirm what this check would send. No check started. "
    f"Update Compass, then ask `{SKILL_COMMAND}` to stop the board and type "
    f"`{SKILL_COMMAND}` to start this version."
)


# The press from inside a session that no typed command backs (`typed_press`, owner 2026-11-06).
def typed_required(harness: str) -> str:
    return (
        "Compass asks for a reading from inside a session only right after you type "
        f"`{skill_command(harness)} drift again` (or `drift` when none is stored), "
        "so nothing was read or spent."
    )


TYPED_REQUIRED: Final = typed_required("claude")
TYPED_UNCONFIRMED: Final = (
    "Compass could not confirm that you typed the command, so nothing was read or spent."
)
NO_TIME: Final = (
    "Compass answered too slowly to ask for a reading and hear back before this command's time "
    "runs out, so nothing was started or spent. Ask again in a moment."
)
STORE_BUSY: Final = (
    "Another tab or dashboard is saving to the store of what you typed, so nothing was started "
    "or spent. Try again in a moment."
)
STORE_UNUSABLE: Final = (
    "Compass could not use the file that holds what you typed, so nothing was started or spent."
)
IN_FLIGHT: Final = (
    "A reading is already in progress for this session. Wait for it to finish; this did not "
    "start another."
)
ADOPTION_REFUSED: Final = (
    "The prompt or saved goal changed. Review the current goal before analyzing again."
)
NOTHING_PRODUCED: Final = "No new reading was produced."
LOST: Final = (
    "Could not confirm the reading. The request has not been retried. "
    "Run --drift to check for a result before asking again."
)
# Piped output can be read by an agent, so the reader copies the correction from the page.
CORRECTION_READY: Final = (
    "A correction is ready to copy on the session page. `{command}` prints it only when you run "
    "it in your own terminal."
)
CORRECTION_READY_IN_SESSION: Final = (
    "A correction is ready to copy on the session page. This output{invocation} shows only "
    "that it is ready."
)
# Plain `--drift`, spelled out: `--drift again` presses, and would spend a second reading once this
# one has ended. Plain `--drift` presses only where nothing was stored, which the line says.
STILL_READING: Final = (
    "Still reading. It keeps running; {ask} to see the result, which spends nothing "
    "while this reading runs or once it has stored one."
)
STOPPED_WAITING: Final = (
    "Stopped waiting. This run did not start the reading, so it was not cancelled and keeps "
    "running; the session page shows it:"
)
CONTEXT_UNREAD: Final = (
    "Compass couldn't show the progress check. Open the session page. "
    "Once it loads, look for the last saved check before trying again."
)
INTERRUPTED: Final = (
    "Interrupted before Compass said whether a reading started, so nothing was cancelled. "
    "The session page shows whether one is running:"
)
CANCELLED: Final = (
    "Cancelled. Nothing more will be read. The attempt still counts toward today's limit."
)
CANCEL_LATE: Final = "The reading had already ended, so there was nothing to cancel."
CANCEL_LOST: Final = "Could not confirm the cancel; the session page shows whether it is running."

# `drift/sentences.ts` PRESS_LINES: the line beside an inert progress check, per reason.
PRESS_LINES: Final[dict[str, str]] = {
    "idle-unknown": "{control} opens while this session runs.",
    "unobservable": "This harness sends no events, so {control} opens only while it runs.",
    "turn-stop": "{control} opens while a turn runs or once the session ends.",
    "settling": "Ready in a few seconds.",
    "stop-settling": "Ready in a few seconds.",
    "revision-after-end": "Your goal was saved after this session ended.",
    "no-record-reader": "Compass reads only prompts and titles here, so {control} stays off.",
}
PRESS_EVENTS: Final = "{control} opens while this session runs or once it ends."
READ_HARNESSES: Final = ("claude", "codex")
CORRECTION_HARNESSES: Final = ("claude", "codex")
LEVEL_HARNESSES: Final = ("claude",)
PROVIDER_LABELS: Final[dict[str, str]] = {"codex": "Codex", "claude": "Claude Code"}

_CAPACITY_FIELDS: Final = frozenset(
    {
        "kind",
        "policy",
        "maximum_prompt_bytes",
        "window_tokens",
        "window_source",
        "generation_reserve_tokens",
        "cli_reserve_tokens",
        "estimated_system_tokens",
        "estimate_method",
        "fit_verified",
        "policy_verified",
        "configuration_reason",
        "reason",
        "can_lower_prompt_setting",
    }
)
_CAPACITY_REASONS: Final = (
    "settings-refused",
    "estimated",
    "context-config",
    "context-no-room",
    "context-dynamic",
    "context-compaction",
    "context-fallback",
    "unavailable",
)
_CONFIGURATION_REASONS: Final = (
    "managed-mcp",
    "",
    "context-config",
    "dynamic-policy",
    "compaction-policy-conflict",
    "fallback-policy-conflict",
)
_SAFE_INTEGER: Final = 2**53 - 1
_ALLOWANCE_HEAD: Final = "Next Analyze prompt: "
_ALLOWANCE_TEXT: Final[dict[str, str]] = {
    "settings-refused": (
        "Claude Code cannot run this reading while managed-mcp.json is present. "
        "Ask your administrator to resolve the conflict."
    ),
    "context-no-room": (
        "The current context configuration leaves no room for this reading. "
        "Choose a larger context window."
    ),
    "context-dynamic": (
        "This route\u2019s policy can change when it starts, so its allowance cannot be "
        "established. Check its managed settings or choose another route."
    ),
    "context-config": (
        "The route\u2019s context settings could not be checked. Check the managed settings "
        "before trying Analyze."
    ),
    "context-compaction": (
        "Managed settings conflict with keeping compaction off for Analyze. "
        "Ask your administrator to resolve the conflict."
    ),
    "context-fallback": (
        "Managed settings conflict with keeping automatic model switching off for Analyze. "
        "Ask your administrator to resolve the conflict."
    ),
    "unavailable": "Allowance unknown. No reading route is selected.",
}
_ALLOWANCE_UNKNOWN: Final = "Allowance unknown. This server did not provide a usable estimate."
_ALLOWANCE_ESTIMATED: Final = (
    "These estimates do not confirm model availability or that a prompt will fit. An assembled "
    "prompt above this allowance is refused before a model call; it is not automatically shortened."
)
_ALLOWANCE_CONSERVATIVE: Final = (
    "Conservative estimate; this route\u2019s context window is unknown."
)
_LINES_MAX: Final = 6


class Lost(Exception):  # noqa: N818 — a reply that never came, not a programming error
    """No answer came back, so whether the dashboard acted is unknown."""


class _Terminated(BaseException):
    """SIGTERM during an in-session wait: the harness's tool timeout, which ends the wait only.

    A BaseException, as KeyboardInterrupt is, so no `except Exception` on the way swallows it.
    """


class Board(Protocol):
    """The dashboard as `--drift` reaches it. `terminal_client` builds the real one."""

    def data(self) -> Any: ...
    def context(self, project: str, session: str) -> Any: ...
    def post(self, path: str, body: Mapping[str, Any]) -> tuple[int, Any]: ...


def session_url(port: int, project: str, harness: str, sid: str) -> str:
    """The session page, in the route grammar the board's own links use (`terminal_sessions`)."""
    return terminal_sessions.session_url(port, project, harness, sid)


# ---------------------------------------------------------------------------------------------
# The allowance, ported from `api/promptCapacity.ts` and `drift/ReadingAllowance.tsx`.


def _count(value: object) -> bool:
    """`Number.isSafeInteger(value) && value >= 0`, where JSON may have read 512 as 512.0."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return False
    if isinstance(value, float) and not (math.isfinite(value) and value.is_integer()):
        return False
    return 0 <= value <= _SAFE_INTEGER


def capacity_preview(value: object) -> Mapping[str, Any] | None:
    """The route's closed capacity preview, or None for an absent or malformed one."""
    if not isinstance(value, dict) or set(value) != _CAPACITY_FIELDS:
        return None
    reason = value["reason"]
    counts = (
        "maximum_prompt_bytes",
        "generation_reserve_tokens",
        "cli_reserve_tokens",
        "estimated_system_tokens",
    )
    ok = (
        value["kind"] == "capacity-preview"
        and value["policy"] == "analyze-context-v1"
        and value["fit_verified"] is False
        and value["policy_verified"] is False
        and isinstance(value["can_lower_prompt_setting"], bool)
        and all(_count(value[key]) for key in counts)
        and (value["window_tokens"] is None or _count(value["window_tokens"]))
        and value["window_source"] in ("documented", "configured", "learned", "unknown")
        and value["estimate_method"] in ("utf8-bytes-div-3", "legacy-byte-cap")
        and isinstance(reason, str)
        and reason in _CAPACITY_REASONS
        and isinstance(value["configuration_reason"], str)
        and value["configuration_reason"] in _CONFIGURATION_REASONS
        and not (reason == "estimated" and value["configuration_reason"] != "")
        and (reason == "estimated") == (value["maximum_prompt_bytes"] > 0)
    )
    return value if ok else None


def _amount(value: float) -> str:
    """`Intl.NumberFormat('en-US', {maximumFractionDigits: 3})`: grouped, half away from zero."""
    rounded = Decimal(repr(value)).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
    whole, _, fraction = f"{rounded:,.3f}".partition(".")
    fraction = fraction.rstrip("0")
    return f"{whole}.{fraction}" if fraction else whole


def allowance_text(preview: Mapping[str, Any] | None) -> str:
    if preview is None:
        return _ALLOWANCE_UNKNOWN
    if preview["reason"] == "estimated":
        size = int(preview["maximum_prompt_bytes"])
        if size < 1024:
            return f"Estimated allowance: {_amount(size)} {'byte' if size == 1 else 'bytes'}."
        return f"Estimated allowance: {_amount(size / 1024)} KB."
    return _ALLOWANCE_TEXT[preview["reason"]]


def allowance_lines(route: Mapping[str, Any] | None) -> list[str]:
    """The allowance block as the page draws it above Analyze: one line per paragraph."""
    preview = capacity_preview(route.get("capacity") if terminal_intent._rec(route) else None)  # noqa: SLF001
    lines = [_ALLOWANCE_HEAD + allowance_text(preview)]
    if preview is not None and preview["reason"] == "estimated":
        lines.append(_ALLOWANCE_ESTIMATED)
        if preview["window_source"] == "unknown":
            lines.append(_ALLOWANCE_CONSERVATIVE)
    learned = route.get("learned_context") if terminal_intent._rec(route) else None  # noqa: SLF001
    if preview is not None and isinstance(learned, dict):
        limit, learned_at = learned.get("limit_tokens"), learned.get("learned_at")
        if (
            type(limit) is int
            and 0 < limit <= 999_999_999
            and type(learned_at) is int
            and 0 < learned_at <= 253_402_300_799
        ):
            at = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(learned_at))
            lines.append(
                f"Learned context limit: {limit:,} tokens (reported by Claude Code on {at} UTC)."
            )
    return lines


def unavailable_goal_reason(row: Mapping[str, Any]) -> str:
    return (
        printable(row.get("annotation_goal_why"))
        or printable(row.get("annotation_binding_why"))
        or "Saved goal unavailable. Open the session page to review it."
    )


# ---------------------------------------------------------------------------------------------
# Whether a press may go (`drift/route.ts` `promptReadingRefusal`, nothing held).


def _route(payload: Mapping[str, Any], harness: str) -> Mapping[str, Any] | None:
    routes = payload.get("reading_routes")
    route = routes.get(harness) if terminal_intent._rec(routes) else None  # noqa: SLF001
    return route if terminal_intent._rec(route) else None  # noqa: SLF001


def _route_refusal(route: Mapping[str, Any] | None) -> str:
    if route is None:
        return ROUTE_UNREAD
    return (
        "" if route.get("provider") else (terminal_intent._text(route.get("note")) or ROUTE_UNREAD)  # noqa: SLF001
    )


def _press_line(row: Mapping[str, Any], held: Mapping[str, Any]) -> str:
    reason = str(held.get("reason"))
    template = (
        PRESS_EVENTS
        if reason == "idle-unknown" and row.get("acquisition") == "event"
        else PRESS_LINES.get(reason)
    )
    if template is None:
        return terminal_intent._text(held.get("sentence"))  # noqa: SLF001
    control = (
        "Check progress again"
        if terminal_intent._rec(row.get("annotation_assessment"))  # noqa: SLF001
        else "Check progress"
    )
    return template.format(control=control)


def _withheld(row: Mapping[str, Any], now: float) -> Mapping[str, Any] | None:
    held = row.get("reading_eligibility")
    if (
        not terminal_intent._rec(held)  # noqa: SLF001
        or held.get("ok") is not False
        or not isinstance(held.get("reason"), str)
    ):
        return None
    until = terminal_intent._number(held.get("until"))  # noqa: SLF001
    return None if until is not None and now >= until else held


def cap_reset(retry_at: float, now: float) -> str:
    at, today = time.localtime(retry_at), time.localtime(now)
    same_day = (at.tm_year, at.tm_yday) == (today.tm_year, today.tm_yday)
    return (
        terminal_intent.clock_text(retry_at)
        if same_day
        else f"{terminal_intent.clock_text(retry_at)} tomorrow"
    )


def policy_reason(policy: object, now: float) -> str:  # noqa: PLR0911 - the page's rank order
    if not terminal_intent._rec(policy):  # noqa: SLF001
        return MODEL_UNREAD
    reason = policy.get("reason")
    if reason == "run-disabled":
        return MODEL_OFF
    if reason == "store-unavailable":
        return POLICY_UNREADABLE
    if policy.get("off") is True or reason == "model-calls-paused":
        warning = terminal_sessions.pending_pause(policy.get("pause_pending"))
        return f"AI use is paused. {warning}" if warning else READINGS_OFF
    if reason == "daily-cap":
        at = terminal_intent._number(policy.get("retry_at"))  # noqa: SLF001
        if at is None:
            return "Analysis limit reached. Wait for the next update."
        return f"Analysis limit reached. You can analyze again at {cap_reset(at, now)}."
    return ""


def _lines_of(row: Mapping[str, Any]) -> list[str]:
    found = [
        terminal_intent._text(row.get(f"annotation_line_{k}"))  # noqa: SLF001
        for k in range(1, _LINES_MAX + 1)
    ]
    return [line for line in found if line.strip()]


def press_refusal(  # noqa: C901, PLR0911, PLR0912 - the page's rank order, one exit per refusal
    payload: Mapping[str, Any], row: Mapping[str, Any], now: float
) -> str:
    """The one reason an Analyze press cannot run, in the page's rank order, or ""."""
    if not terminal_intent._annotate_on(payload):  # noqa: SLF001
        return ANNOTATIONS_OFF
    if row.get("annotation_goal_unreadable"):
        return unavailable_goal_reason(row)
    route = _route(payload, terminal_intent._text(row.get("harness")))  # noqa: SLF001
    if route is not None and not route.get("provider"):
        return _route_refusal(route)
    held = _withheld(row, now)
    if held is not None:
        return _press_line(row, held)
    goal = terminal_intent._text(row.get("annotation_goal"))  # noqa: SLF001
    discarded = terminal_intent._discarded(row)  # noqa: SLF001
    if not goal.strip():
        drafted = terminal_intent.draft(row, payload)
        candidate = drafted
        if candidate is None and not terminal_intent._opened_with_control(row):  # noqa: SLF001
            candidate = terminal_intent.prompt_candidate(row, "latest-prompt")
        if candidate is not None and candidate.at is None:
            return PROMPT_TIME_UNPUBLISHED
        if candidate is not None:
            goal, discarded = candidate.text, False
    states = ""
    if discarded:
        said = payload.get("annotate_discard")
        why = printable(said.get("unreadable")) if terminal_intent._rec(said) else ""  # noqa: SLF001
        states = f"{why} {SAVE_STEP}" if why else SAVE_STEP
    elif terminal_intent._text(payload.get("annotate_unreadable")):  # noqa: SLF001
        states = terminal_intent._text(payload.get("annotate_unreadable"))  # noqa: SLF001
    elif not goal.strip() and not _lines_of(row):
        states = NO_WORDS
    else:
        states = policy_reason(payload.get("reading"), now)
    if states:
        return states
    if payload.get("reading_check") not in ("passed", "accepted"):
        return UNAUTHORIZED
    return _route_refusal(route)


def _press_disclosure(route: Mapping[str, Any]) -> str:
    token = route.get("consent_token")
    if not isinstance(token, str) or not re.fullmatch(r"[0-9a-f]{64}", token):
        return ""
    disclosure = printable(terminal_intent._text(route.get("disclosure")))  # noqa: SLF001
    if not disclosure:
        return ""
    match route.get("ci_read"):
        case "on":
            return disclosure
        case "off":
            return f"{disclosure} Pull request checks are off."
        case "flag-off":
            return f"{disclosure} Pull request checks are off (--no-ci-read)."
        case _:
            return ""


def press_body(
    row: Mapping[str, Any], route: Mapping[str, Any], drafted: terminal_intent.Draft | None
) -> Row:
    """The page's Analyze press (`drift/actions.ts`), with no `settle_through` and no long mode."""
    provider = str(route.get("provider"))
    body: Row = {
        "harness": row.get("harness"),
        "sid": row.get("sid"),
        "provider": provider,
        "consent_token": route["consent_token"],
        "press": True,
        "observer_model": 1,
    }
    if drafted is not None:
        body.update(
            adopt=drafted.source, expected_prompt=drafted.text, expected_prompt_at=drafted.at
        )
    revision = terminal_intent._number(row.get("annotation_revision"))  # noqa: SLF001
    body["expected_revision"] = int(revision) if revision is not None else 0
    if provider == "claude":
        body["model"] = str(route.get("model") or "")
    return body


class Pressed(NamedTuple):
    """What a press answered: a job to wait on, or one sentence and nothing started."""

    job: Mapping[str, Any] | None
    notice: Mapping[str, Any] | None
    refusal: str


def press_outcome(  # noqa: C901, PLR0911 - the page's reply order, one exit per answer
    status: int, answer: object, row: Mapping[str, Any], now: float
) -> Pressed:
    """`askForReading`'s reply handling, in its order, as one outcome."""
    body: Mapping[str, Any] = answer if terminal_intent._rec(answer) else {}  # noqa: SLF001
    reason = body.get("reason")
    ok = 200 <= status < 300
    if not ok and reason == "annotation-store-busy":
        return Pressed(None, None, STORE_BUSY)
    if not ok and reason == "annotation-store-unavailable":
        return Pressed(None, None, STORE_UNUSABLE)
    if status == 409 and terminal_intent._rec(body.get("job")):  # noqa: SLF001
        return Pressed(body["job"], None, "")
    refusals = {
        (409, "provider-changed"): PROVIDER_CHANGED,
        (409, "revision-changed"): REVISION_CHANGED,
        (400, "page-outdated"): CLIENT_OUTDATED,
        (409, "send-settings-changed"): SEND_SETTINGS_CHANGED,
        (409, "destination-changed"): DESTINATION_CHANGED,
        (409, "typed-command-required"): typed_required(terminal_intent._text(row.get("harness"))),  # noqa: SLF001
        (409, "typed-command-unconfirmed"): TYPED_UNCONFIRMED,
    }
    refused = refusals.get((status, str(reason)))
    if refused is not None:
        return Pressed(None, None, refused)
    if status == 409:
        return Pressed(None, None, IN_FLIGHT)
    route = body.get("route")
    if terminal_intent._rec(route) and not route.get("provider"):  # noqa: SLF001
        return Pressed(None, None, _route_refusal(route))
    if reason == "withheld" and isinstance(body.get("withheld"), str):
        held = {"reason": body["withheld"], "sentence": body.get("sentence")}
        return Pressed(None, None, _press_line(row, held))
    if body.get("adoption_refused"):
        return Pressed(None, None, ADOPTION_REFUSED)
    if terminal_intent._rec(body.get("reading")):  # noqa: SLF001
        return Pressed(None, None, policy_reason(body["reading"], now) or NOTHING_PRODUCED)
    if not ok:
        return Pressed(None, None, LOST)
    if body.get("ok") is True and terminal_intent._rec(body.get("job")):  # noqa: SLF001
        notice = body.get("notice")
        return Pressed(body["job"], notice if terminal_intent._rec(notice) else None, "")  # noqa: SLF001
    if body.get("ok") is not True or not isinstance(body.get("produced"), bool):
        return Pressed(None, None, LOST)
    return Pressed(None, None, NOTHING_PRODUCED)


def notice_line(notice: Mapping[str, Any]) -> str:
    """`noticeAnnouncement`: what this request sends, where, as the server recorded it."""
    provider = terminal_intent._text(notice.get("provider"))  # noqa: SLF001
    label = PROVIDER_LABELS.get(provider, provider) or "a model"
    destination = printable(notice.get("destination")) or "destination not published"
    parts = [f"Notice: this request sends to {label}.", f"Words go to: {destination}."]
    output = printable(notice.get("tool_output"))
    if output:
        parts.append(f"Tool output goes to: {output}.")
    return " ".join(parts)


# ---------------------------------------------------------------------------------------------
# Finding this session's entry in `sources.work.drift_views`, and saying when it is unavailable.
# `terminal_reading.adapt` reads the rest of its shape.


def _work(context: object) -> Mapping[str, Any] | None:
    sources = context.get("sources") if terminal_intent._rec(context) else None  # noqa: SLF001
    work = sources.get("work") if terminal_intent._rec(sources) else None  # noqa: SLF001
    return work if terminal_intent._rec(work) else None  # noqa: SLF001


def view_of(context: object, harness: str, sid: str) -> Mapping[str, Any] | None:
    """This session's row of the focused context's `drift_views`, or None."""
    work = _work(context)
    views = work.get("drift_views") if work is not None else None
    if not isinstance(views, list):
        return None
    for view in views:
        if terminal_intent._rec(view) and view.get("harness") == harness and view.get("sid") == sid:  # noqa: SLF001
            return view
    return None


def publishes_views(context: object) -> bool:
    work = _work(context)
    return work is not None and isinstance(work.get("drift_views"), list)


def unavailable_sentence(view: Mapping[str, Any] | None, url: str) -> str:
    if view is None or view.get("state") != "unavailable":
        return ""
    if view.get("reason") == "identity-not-unique":
        return (
            "Compass couldn't tell which session you meant. Open the board and choose the session."
        )
    return f"{CONTEXT_UNREAD} {url}"


def correction_text(parts: object) -> str | None:
    """`correctionText`: each text part, a placeholder drawn as nothing; None when unreadable."""
    if not isinstance(parts, list):
        return None
    text = "".join(part for part in parts if isinstance(part, str))
    # Line by line, so the server's line breaks survive and nothing in them steers the terminal.
    return "\n".join(printable(line) for line in text.split("\n"))


# ---------------------------------------------------------------------------------------------
# The run.


def _emit(stream: TextIO, lines: Iterable[str]) -> None:
    text = printable_text("".join(f"{line}\n" for line in lines))
    encoding = getattr(stream, "encoding", None) or "utf-8"
    stream.write(text.encode(encoding, "replace").decode(encoding, "replace"))
    stream.flush()


def _row_of(payload: object, harness: str, sid: str) -> Mapping[str, Any] | None:
    rows = payload.get("sessions") if terminal_intent._rec(payload) else None  # noqa: SLF001
    if not isinstance(rows, list):
        return None
    for row in rows:
        if terminal_intent._rec(row) and row.get("harness") == harness and _names(row, sid):  # noqa: SLF001
            return row
    return None


def _names(row: Mapping[str, Any], sid: str) -> bool:
    """Whether `sid` names this row. Claude Code hands the command its full session UUID while the
    board keys the row by the first eight characters and keeps the full id as `resume_id`, so the
    rule is `terminal_sessions._is_caller`'s: the full id must equal `resume_id` where the row has
    one, and only a row without one is matched on the prefix."""
    return names(row, sid)


def _job_of(payload: Mapping[str, Any], key: str) -> Mapping[str, Any] | None:
    jobs = payload.get("reading_jobs")
    job = jobs.get(key) if terminal_intent._rec(jobs) else None  # noqa: SLF001
    return job if terminal_intent._rec(job) and isinstance(job.get("id"), str) else None  # noqa: SLF001


def _context_project(row: Mapping[str, Any]) -> str:
    """The project `/api/project-context` is asked for: the identity key, which it matches first.

    The session page's link is not built from this: the page routes by the project label, as
    `terminal_sessions._url` does, and a link built from the key opens to no session.
    """
    return terminal_intent._text(row.get("project_key")) or terminal_intent._text(  # noqa: SLF001
        row.get("project")
    )


def _assessment(row: Mapping[str, Any]) -> str:
    return json.dumps(row.get("annotation_assessment"), sort_keys=True, default=str)


class _Run:
    """One `--drift`: the board, the streams and the clock, and the session it is about."""

    def __init__(  # noqa: PLR0913 — each is a seam the tests drive
        self,
        harness: str,
        sid: str,
        *,
        again: bool,
        at_shell: bool,
        in_session: bool,
        board: Board,
        port: int,
        out: TextIO,
        err: TextIO,
        clock: Callable[[], float],
        sleep: Callable[[float], None],
        began: float,
        note: str,
    ) -> None:
        self.harness, self.sid, self.key = harness, sid, f"{harness}:{sid}"
        self.again, self.at_shell, self.board, self.port = again, at_shell, board, port
        self.in_session, self.began, self.note = in_session, began, note
        self.out, self.err, self.clock, self.sleep = out, err, clock, sleep
        self.page = ""
        self.stage = "before-press"
        self.owned_job: str | None = None

    def left(self) -> float | None:
        """Seconds left of the in-session budget; None at a shell, which waits for the job."""
        return None if self.at_shell else IN_SESSION_WAIT_SEC - (self.clock() - self.began)

    def ask_to_see(self) -> str:
        if self.in_session:
            return f"type `{skill_command(self.harness)} drift`"
        return f"run `spacedock-compass --drift --session {self.key}`"

    def url(self, row: Mapping[str, Any]) -> str:
        self.page = session_url(
            self.port,
            terminal_intent._text(row.get("project")),  # noqa: SLF001
            self.harness,
            self.sid,
        )
        return self.page

    def noted(self, lines: list[str]) -> list[str]:
        """`lines` led by the started-Compass line, which the skill shows from either stream."""
        return [self.note, *lines] if self.note else lines

    def interrupted(self) -> int:
        if self.stage == "ended":
            sentence = (
                "Interrupted after the reading ended; check the session page for what it stored:"
            )
        elif self.owned_job is not None:
            return self.cancel(self.owned_job)
        elif self.stage in {"posting", "answered", "waiting"}:
            # One bounded exchange, never a search for an owned job: even a job for this same
            # session may have been started by a tab or another invocation during the POST.
            payload = self.data()
            if payload is None:
                sentence = (
                    "Interrupted; Compass could not confirm whether a reading is running, "
                    "so nothing was cancelled:"
                )
            elif _job_of(payload, self.key) is not None:
                sentence = (
                    "A reading is running now; this run could not confirm it started that job, "
                    "so nothing was cancelled:"
                )
            else:
                sentence = (
                    "Interrupted; no reading is running now, so nothing was cancelled; "
                    "a reading may have finished:"
                )
        else:
            sentence = INTERRUPTED
        _emit(self.err, self.noted([f"{sentence} {self.page}".rstrip()]))
        return EXIT_INTERRUPTED

    def refuse(self, sentence: str) -> int:
        if sentence in (SEND_SETTINGS_CHANGED, PROVIDER_CHANGED, DESTINATION_CHANGED):
            sentence = f"{sentence} {self.page}"
        if self.in_session and sentence == CLIENT_OUTDATED:
            sentence = CLIENT_OUTDATED_IN_SESSION.replace(
                SKILL_COMMAND, skill_command(self.harness)
            )
        _emit(self.err, self.noted([sentence]))
        return 1

    def data(self) -> Mapping[str, Any] | None:
        try:
            payload = self.board.data()
        except Lost:
            return None
        return (
            payload
            if terminal_intent._rec(payload) and isinstance(payload.get("sessions"), list)  # noqa: SLF001
            else None
        )

    def again_hint(self) -> str:
        """How to ask over a stale reading. `again` presses, so the hint says it spends."""
        if self.in_session:
            command = skill_command(self.harness)
            return f"Type `{command} drift again` for a new reading; that spends one."
        return (
            f"Run `spacedock-compass --drift again --session {self.key}` for a new reading; "
            "that spends one."
        )

    def main(self) -> int:  # noqa: PLR0911 - each exit is one refusal or one answer
        payload = self.data()
        if payload is None:
            return self.refuse(LOST)
        row = _row_of(payload, self.harness, self.sid)
        if row is None:
            return self.refuse(
                f"Compass has no session {printable(self.key)} on the board, so nothing was read."
            )
        # From here the board's own key names the session: the reading job, the drift view, the
        # press and the page are all keyed by the row's `sid`, not the id the command was given.
        self.sid = terminal_intent._text(row.get("sid")) or self.sid  # noqa: SLF001
        self.key = f"{self.harness}:{self.sid}"
        self.url(row)
        if self.harness not in READ_HARNESSES:
            # The page reads every harness it has a route for; this command reads Claude Code's
            # and Codex's. So any other reader is sent to the page, and nothing says it cannot
            # read.
            _emit(self.out, [f"Read this session's drift on its page: {self.url(row)}"])
            return 0
        if not terminal_intent._annotate_on(payload):  # noqa: SLF001
            return self.refuse(ANNOTATIONS_OFF)
        job = _job_of(payload, self.key)
        if job is not None:
            return self.wait(job, row, adopted=None, pressed=False)
        try:
            context = self.board.context(_context_project(row), self.key)
        except Lost:
            context = None
        refusal = self.context_refusal(context, row)
        if refusal:
            return self.refuse(refusal)
        if terminal_intent._rec(row.get("annotation_assessment")) and not self.again:  # noqa: SLF001
            return self.show(payload, row, context, adopted=None)
        return self.press(payload, row)

    def context_refusal(self, context: object, row: Mapping[str, Any]) -> str:
        if _work(context) is None:
            return f"{CONTEXT_UNREAD} {self.url(row)}"
        if not publishes_views(context):
            return (
                "This dashboard does not publish the reading this command prints, so nothing was "
                f"read. Read the session on its page: {self.url(row)}"
            )
        return unavailable_sentence(view_of(context, self.harness, self.sid), self.url(row))

    def goal_refusal(self, sentence: str, row: Mapping[str, Any]) -> str:
        """Identify the goal's session without offering words from any other session."""
        sentence = printable(sentence)
        if sentence != PROMPT_TIME_UNPUBLISHED and not sentence.endswith(SAVE_STEP):
            return sentence
        if sentence == NO_WORDS and terminal_intent._opened_with_control(row):  # noqa: SLF001
            command = printable(row.get("first_prompt")).split()
            if command:
                # Match the goal box's noDraftWhy lead, including only the command name:
                # local-command arguments are not the person's goal.
                sentence = (
                    f"This session opened with {command[0]}, so there is no first prompt "
                    f"to draft a goal from. {SAVE_STEP}"
                )
        # Clean each value before joining: an unterminated string escape in an identity or
        # prompt must not consume the URL, reason or next step when the report is emitted.
        sentence = f"{printable(self.key)} · {self.url(row)} · {sentence}"
        if self.in_session:
            sentence += (
                " Drift reads only the session it was typed in. "
                "Another session's reading is on that session's page."
            )
        return sentence

    def press(self, payload: Mapping[str, Any], row: Mapping[str, Any]) -> int:
        now = self.clock()
        refusal = press_refusal(payload, row, now)
        if refusal:
            return self.refuse(self.goal_refusal(refusal, row))
        left = self.left()
        if left is not None and left < PRESS_RESERVE_SEC:
            return self.refuse(NO_TIME)
        route = _route(payload, self.harness) or {}
        disclosure = _press_disclosure(route)
        if not disclosure:
            return self.refuse(CLIENT_OUTDATED)
        drafted = terminal_intent.draft(row, payload)
        _emit(self.out, [*allowance_lines(route), disclosure])
        body = press_body(row, route, drafted)
        if self.in_session:
            # The server reads the transcript for the person's own typed command for this action.
            body["typed_action"] = "drift again" if self.again else "drift"
        self.stage = "posting"
        try:
            status, answer = self.board.post("/api/reading", body)
        except Lost:
            return self.refuse(LOST)
        self.stage = "answered"
        pressed = press_outcome(status, answer, row, now)
        if 200 <= status < 300 and pressed.job is not None:
            job_id = pressed.job.get("id")
            self.owned_job = job_id if isinstance(job_id, str) and job_id else None
        if pressed.refusal:
            return self.refuse(pressed.refusal)
        if pressed.notice is not None:
            _emit(self.out, [notice_line(pressed.notice)])
        assert pressed.job is not None  # noqa: S101 — `press_outcome` gives one or the other
        started = status == 202 and drafted is not None
        return self.wait(
            pressed.job,
            row,
            adopted=drafted.source if started and drafted else None,
            # A 409 carrying a job is one another tab or process started: waited on, not owned.
            pressed=200 <= status < 300,
        )

    def wait(
        self,
        job: Mapping[str, Any],
        row: Mapping[str, Any],
        *,
        adopted: str | None,
        pressed: bool,
    ) -> int:
        """Wait for `job` to leave the board, then show what it stored, or why it stored none.

        Ctrl+C cancels the job only when this run `pressed` it. One found running, perhaps pressed
        on the page, is the reader's elsewhere, so an interrupt stops the waiting and leaves it.
        Inside a session SIGTERM is the harness ending the tool call, never the reader asking to
        cancel, so it leaves the job running and says so, as running out of time does.
        """
        self.stage = "waiting"
        job_id = str(job.get("id"))
        seen = _assessment(row)
        said = ""
        payload: Mapping[str, Any] | None = None
        restore = self.catch_term()
        try:
            while True:
                payload = self.data()
                left = self.left()
                out_of_time = left is not None and left < POLL_SEC + LAST_READ_SEC
                if payload is None:
                    # A read cut short at what was left is time running out, not a lost board.
                    return self.still_reading() if out_of_time else self.refuse(LOST)
                running = _job_of(payload, self.key)
                if running is None or running.get("id") != job_id:
                    self.stage = "ended"
                    self.owned_job = None
                    break
                step = self.step(running)
                if step and step != said:
                    _emit(self.err, [f"Analyzing drift: {step}"])
                    said = step
                if out_of_time:
                    return self.still_reading()
                self.sleep(POLL_SEC)
        except _Terminated:
            return self.still_reading()
        except KeyboardInterrupt:
            if not pressed or self.owned_job != job_id:
                _emit(self.out, [f"{STOPPED_WAITING} {self.page}".rstrip()])
                return EXIT_INTERRUPTED
            return self.cancel(job_id)
        finally:
            restore()
        return self.ended(
            payload, _row_of(payload, self.harness, self.sid) or row, seen, job, adopted=adopted
        )

    def still_reading(self) -> int:
        _emit(self.out, [STILL_READING.format(ask=self.ask_to_see())])
        return 0

    def catch_term(self) -> Callable[[], None]:
        """Turn SIGTERM into `_Terminated` for an in-session wait; the returned call undoes it."""
        if self.at_shell:
            return lambda: None

        def terminated(_signum: int, _frame: object) -> None:
            raise _Terminated

        try:
            before = signal.signal(signal.SIGTERM, terminated)
        except ValueError:  # not the main thread, where no handler can be set
            return lambda: None

        def restore() -> None:
            signal.signal(signal.SIGTERM, before)

        return restore

    def ended(
        self,
        payload: Mapping[str, Any],
        row: Mapping[str, Any],
        seen: str,
        job: Mapping[str, Any],
        *,
        adopted: str | None,
    ) -> int:
        """What a job that left the board stored: a reading, a withhold, or nothing."""
        started_at = terminal_intent._number(job.get("started_at"))  # noqa: SLF001
        # Whether the press's adoption saved the draft is read from the board, never assumed: a
        # job withheld before any model call (a route under managed policy, measured) has still
        # saved it, and one refused earlier has not.
        drafted = adopted is not None
        if adopted is not None and row.get("annotation_goal_source") != adopted:
            adopted = None
        withheld = terminal_intent._text(row.get("annotation_reading_withheld"))  # noqa: SLF001
        withheld_at = terminal_intent._number(row.get("annotation_reading_withheld_at"))  # noqa: SLF001
        if withheld and (started_at is None or (withheld_at or 0) >= started_at):
            if drafted:
                _emit(self.out, self.goal_line(payload, row))
            paused = policy_reason(payload.get("reading"), self.clock()).startswith(
                "AI use is paused."
            )
            return self.refuse(
                f"{printable(withheld)} Next step: {terminal_reading.withheld_step(row, paused=paused)}"  # noqa: E501
            )
        if _assessment(row) == seen or not terminal_intent._rec(row.get("annotation_assessment")):  # noqa: SLF001
            return self.refuse(NOTHING_PRODUCED)
        try:
            context = self.board.context(_context_project(row), self.key)
        except Lost:
            context = None
        return self.show(payload, row, context, adopted=adopted)

    @staticmethod
    def goal_line(payload: Mapping[str, Any], row: Mapping[str, Any]) -> list[str]:
        """The goal as the board holds it now, with where it came from."""
        goal = printable(terminal_intent.goal_text(row, payload))
        source = terminal_intent.goal_source_line(row, payload)
        if not goal:
            return []
        return [f"Goal ({source}): {goal}" if source else f"Goal: {goal}"]

    @staticmethod
    def step(job: Mapping[str, Any]) -> str:
        steps = job.get("steps")
        for step in steps if isinstance(steps, list) else []:
            if terminal_intent._rec(step) and step.get("phase") == job.get("phase"):  # noqa: SLF001
                return printable(step.get("text"))
        return ""

    def cancel(self, job_id: str) -> int:
        body = {
            "harness": self.harness,
            "sid": self.sid,
            "job": job_id,
            "press": True,
            "observer_model": 1,
        }
        try:
            status, _answer = self.board.post("/api/reading/cancel", body)
        except Lost:
            _emit(self.out, [CANCEL_LOST])
            return EXIT_INTERRUPTED
        _emit(self.out, [CANCELLED if 200 <= status < 300 else CANCEL_LATE])
        return EXIT_INTERRUPTED

    def show(
        self,
        payload: Mapping[str, Any],
        row: Mapping[str, Any],
        context: object,
        *,
        adopted: str | None,
    ) -> int:
        raw = view_of(context, self.harness, self.sid)
        refusal = unavailable_sentence(raw, self.url(row))
        if refusal:
            return self.refuse(refusal)
        view = terminal_reading.adapt(raw) if raw is not None else None
        if view is None or view.malformed:
            return self.refuse(f"{CONTEXT_UNREAD} {self.url(row)}")
        if self.harness not in LEVEL_HARNESSES:
            # A Codex reading draws no level on the page, whatever a view carries
            # ([DEC-26](docs/design-reading-a-session.md#dec-26-four-drift-levels-and-a-live-estimate-after-every-turn)).  # noqa: E501
            view = view._replace(level=None, level_so_far=False, earlier=None)
        lines = terminal_reading.render(
            row, payload, view, adopted=adopted, again_hint=self.again_hint()
        )
        if view.departures and self.harness in CORRECTION_HARNESSES:
            lines.extend(self.correction())
        lines.append(f"Session page: {self.url(row)}")
        _emit(self.out, lines)
        return 0

    def correction(self) -> list[str]:
        """The composed correction from a shell; inside a session, one line that it is ready.

        Printed into a session, the correction would be read by the agent it is addressed to,
        which is delivery without the reader's paste
        ([DEC-25](docs/design-reading-a-session.md#dec-25-a-correction-stays-yours-to-copy)).
        """
        offset = time.localtime().tm_gmtoff // 60
        body = {"harness": self.harness, "sid": self.sid, "utc_offset_minutes": offset}
        try:
            status, answer = self.board.post("/api/correction", body)
        except Lost:
            return []
        reply: Mapping[str, Any] = answer if terminal_intent._rec(answer) else {}  # noqa: SLF001
        if not 200 <= status < 300:
            return []
        if reply.get("ok") is not True:
            why = reply.get("why") if reply.get("reason") == "too-long" else None
            return [printable(why)] if isinstance(why, str) and why else []
        text = correction_text(reply.get("parts"))
        if not text:
            return []
        if self.at_shell:
            return ["Correction to copy:", text]
        if self.in_session:
            invocation = ""
            if self.harness == "codex":
                action = "drift again" if self.again else "drift"
                invocation = f" from `{skill_command(self.harness)} {action}`"
            ready = CORRECTION_READY_IN_SESSION.format(invocation=invocation)
        else:
            ready = CORRECTION_READY.format(
                command=f"spacedock-compass --drift --session {self.key}"
            )
        return [ready]


def run(  # noqa: PLR0913 — the seams `terminal_client` fills and the tests replace
    harness: str,
    sid: str,
    *,
    again: bool,
    at_shell: bool,
    in_session: bool = False,
    board: Board,
    port: int,
    out: TextIO,
    err: TextIO,
    clock: Callable[[], float] = time.time,
    sleep: Callable[[float], None] = time.sleep,
    began: float | None = None,
    note: str = "",
) -> int:
    """`--drift`: print the stored reading for free, or spend one and wait for it.

    `at_shell` is whether a person reads this at a terminal rather than an agent inside the session:
    `terminal_client` sets it only for `--session` with standard output a terminal. It decides
    whether the correction is printed and whether the run stops `IN_SESSION_WAIT_SEC` after
    `began`, the command's start in `clock`'s terms. `in_session` is the skill's own run, named by
    the environment and read through a pipe: its next steps name the skill's command, not the CLI.
    `note` is the line saying this run started Compass, said first on whichever stream answers.
    """
    drift = _Run(
        harness,
        sid,
        again=again,
        at_shell=at_shell,
        in_session=in_session,
        board=board,
        port=port,
        out=out,
        err=err,
        clock=clock,
        sleep=sleep,
        began=clock() if began is None else began,
        note=note,
    )
    if note:
        _emit(out, [note])
    try:
        return drift.main()
    except KeyboardInterrupt:
        # The stage and a positively identified owned job survive leaving the wait.
        return drift.interrupted()
