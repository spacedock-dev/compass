"""Closed metadata for an Analyze outcome; never text or transmission proof.

Missing sections are unknown. In particular, no input measurement exists before
assembly, and a preflight refusal can have input bytes without a capacity result.
The store uses this validator on write, load and publication.

A failed Claude Code call adds `cli_failure`: closed labels and small numbers read from the CLI's
own fixed templates, never a word of its output, because a provider or gateway message can repeat
words of the request. A press sized down after a context limit adds `sizing`. The smaller size
itself is a separate stored record (`prompt_sizing`), set by an overflow and kept until the reader
changes the Prompt size limit, because every outcome replaces the press record.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any, NamedTuple

if TYPE_CHECKING:
    from collections.abc import Callable

INPUT_OUTCOMES = frozenset(
    {
        "ok",
        "error",
        "timeout",
        "unavailable",
        "closed",
        "cancelled",
        "unstopped",
        "oversized",
        "refused",
        "context-admission",
        "context-small-window",
        "context-config",
        "settings-refused",
        "context-no-room",
        "context-dynamic",
        "context-compaction",
        "context-fallback",
        "context-config-after-reserve",
        "context-limit",
    }
)
_INPUT_COUNTS = ("prompt_bytes", "elapsed_ms")
_INPUT_BOOL = ("attempt_reserved", "model_invoked")
_CAPACITY_COUNTS = (
    "prompt_bytes",
    "system_prompt_bytes",
    "maximum_prompt_bytes",
    "estimated_input_tokens",
    "estimated_system_tokens",
    "generation_reserve_tokens",
    "cli_reserve_tokens",
    "requested_maximum",
)
_CAPACITY_NULLABLE = ("window_tokens", "estimated_total_tokens")
_CAPACITY_LABELS = {
    "reason": {
        "allowed",
        "prompt-too-large",
        "context-no-room",
        "context-config",
        "no-route",
        "settings-refused",
    },
    "window_source": {"documented", "configured", "learned", "unknown"},
    "estimate_method": {"utf8-bytes-div-3", "legacy-byte-cap"},
    "policy": {"analyze-context-v1"},
    "configuration_reason": {
        "",
        "context-config",
        "managed-mcp",
        "dynamic-policy",
        "compaction-policy-conflict",
        "fallback-policy-conflict",
    },
}
_SELECTION_COUNTS = (
    "eligible_entries",
    "selected_entries",
    "eligible_messages",
    "selected_messages",
    "serialized_message_bytes",
)
_SELECTION_NULLABLE = ("expanded_message_characters", "selected_source_characters")


# `model_runners._claude_failure_reason`'s closed labels for a nonzero exit.
CLI_FAILURE_REASONS = frozenset(
    {
        "unknown",
        "context-limit",
        "login-required",
        "authentication-rejected",
        "rate-limited",
        "model-unavailable",
        "network-error",
        "cli-option-error",
    }
)
_CLI_FAILURE_SOURCES = frozenset({"stdout", "stderr", "none"})
_CLI_FAILURE_KEYS = frozenset(
    {"reason", "source", "returncode", "api_status", "reported_tokens", "reported_limit"}
)
# The observer reads at most nine digits for either reported figure.
_REPORTED_MAX = 999_999_999
# Claude Code's own nonzero exit, inclusive. A signal's negative code is Compass or the system
# ending the call (a Cancel, a stop), never the CLI's failure. POSIX codes only: a Windows code
# above 255 leaves the copy out (SECURITY.md).
CLI_FAILURE_RETURNCODES = (1, 255)
CLI_FAILURE_STATUSES = (400, 599)
# `settings.ANALYZE_PROMPT_MIN_BYTES` and the Prompt size limit's maximum, restated because this
# module imports nothing; `CliFailureSchemaTest` holds them equal.
SIZING_FLOOR_BYTES = 16_384
SIZING_CEILING_BYTES = 2_097_152
MAX_LEARNED_EPOCH = 253_402_300_799
# The share of Claude Code's reported limit the next press aims at. See `sized_prompt_bytes`.
_SIZING_SHARE = (3, 4)
# The one route whose CLI reports a count and limit; another route neither reads nor clears it.
_SIZING_PROVIDER = "claude"
_PROMPT_SIZING_KEYS = frozenset(
    {"configured_prompt_bytes", "sized_prompt_bytes", "reported_limit", "provider"}
)


class PressSetting(NamedTuple):
    """The Prompt size limit a press read at, and the route it ran on."""

    configured_prompt_bytes: int
    provider: str


def _count(value: Any) -> bool:
    return type(value) is int and 0 <= value < 2**53


def _reported(value: Any) -> bool:
    return type(value) is int and 1 <= value <= _REPORTED_MAX


def _cli_failure(value: Any) -> bool:
    if not isinstance(value, dict) or set(value) != _CLI_FAILURE_KEYS:
        return False
    reason, status = value["reason"], value["api_status"]
    tokens, limit = value["reported_tokens"], value["reported_limit"]
    numbers = tokens is not None or limit is not None
    named = reason != "unknown" or status is not None or numbers
    return (
        isinstance(reason, str)
        and reason in CLI_FAILURE_REASONS
        and isinstance(value["source"], str)
        and value["source"] in _CLI_FAILURE_SOURCES
        and type(value["returncode"]) is int
        and CLI_FAILURE_RETURNCODES[0] <= value["returncode"] <= CLI_FAILURE_RETURNCODES[1]
        and (
            status is None
            or (
                type(status) is int and CLI_FAILURE_STATUSES[0] <= status <= CLI_FAILURE_STATUSES[1]
            )
        )
        # The figures are read only from the overflow template, so they come as a pair and only
        # beside the context-limit label.
        and (not numbers or (_reported(tokens) and _reported(limit) and reason == "context-limit"))
        and (value["source"] == "none") == (not named)
    )


def cli_failure(value: Any) -> dict[str, Any] | None:
    """An independent copy of a closed failed-call record, or None for anything else."""
    return dict(value) if _cli_failure(value) else None


def _sized_below(value: dict[str, Any]) -> bool:
    return (
        type(value["configured_prompt_bytes"]) is int
        and type(value["sized_prompt_bytes"]) is int
        and SIZING_FLOOR_BYTES
        <= value["sized_prompt_bytes"]
        < value["configured_prompt_bytes"]
        <= SIZING_CEILING_BYTES
        and _reported(value["reported_limit"])
    )


def _sizing(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and set(value) - {"learned_at"} == _PROMPT_SIZING_KEYS - {"provider"}
        and _sized_below(value)
        and (
            "learned_at" not in value
            or (type(value["learned_at"]) is int and 0 < value["learned_at"] <= MAX_LEARNED_EPOCH)
        )
    )


def prompt_sizing(value: Any) -> dict[str, Any] | None:
    """An independent copy of a stored smaller size, or None for anything else."""
    if (
        isinstance(value, dict)
        and set(value) == _PROMPT_SIZING_KEYS
        and value["provider"] == _SIZING_PROVIDER
        and _sized_below(value)
    ):
        return dict(value)
    return None


def _failure_agrees(failure: dict[str, Any], measured: dict[str, Any] | None) -> bool:
    """A failed call was invoked, and its label and the press's outcome name the same end."""
    return (
        measured is not None
        and measured["model_invoked"]
        and measured["outcome"] in {"error", "context-limit"}
        and (failure["reason"] == "context-limit") == (measured["outcome"] == "context-limit")
    )


def _input(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and set(value) == {*_INPUT_COUNTS, *_INPUT_BOOL, "kind", "outcome"}
        and all(_count(value[key]) for key in _INPUT_COUNTS)
        and all(type(value[key]) is bool for key in _INPUT_BOOL)
        and value["kind"] == "actual-input"
        and isinstance(value["outcome"], str)
        and value["outcome"] in INPUT_OUTCOMES
        and (not value["model_invoked"] or value["attempt_reserved"])
    )


def _capacity(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and set(value)
        == {
            *_CAPACITY_COUNTS,
            *_CAPACITY_NULLABLE,
            *_CAPACITY_LABELS,
            "allowed",
            "fit_verified",
            "policy_verified",
        }
        and all(_count(value[key]) for key in _CAPACITY_COUNTS)
        and all(value[key] is None or _count(value[key]) for key in _CAPACITY_NULLABLE)
        and all(
            isinstance(value[key], str) and value[key] in choices
            for key, choices in _CAPACITY_LABELS.items()
        )
        and type(value["allowed"]) is bool
        and value["allowed"] == (value["reason"] == "allowed")
        and value["fit_verified"] is False
        and value["policy_verified"] is False
    )


def _prepared(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and set(value) == {"prompt_bytes", "build_elapsed_ms"}
        and all(_count(item) for item in value.values())
    )


def _selection(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and set(value) == {*_SELECTION_COUNTS, *_SELECTION_NULLABLE}
        and all(_count(value[key]) for key in _SELECTION_COUNTS)
        and all(value[key] is None or _count(value[key]) for key in _SELECTION_NULLABLE)
        and value["selected_entries"] <= value["eligible_entries"]
        and value["selected_messages"] <= value["selected_entries"]
        and value["selected_messages"] <= value["eligible_messages"] <= value["eligible_entries"]
    )


def _construction(value: dict[str, Any]) -> bool:
    if "prepared" not in value:
        return True  # Earlier metadata has no preparation measurements.
    prepared, selection, measured = value["prepared"], value["selection"], value["input"]
    if prepared is None:
        return selection is None and measured is None
    return (
        _prepared(prepared)
        and _selection(selection)
        and selection["serialized_message_bytes"] <= prepared["prompt_bytes"]
        and (measured is None or measured["prompt_bytes"] == prepared["prompt_bytes"])
    )


def _failure_and_sizing(value: dict[str, Any], measured: dict[str, Any] | None) -> bool:
    """The optional sections, each closed; asked only once the input section has passed."""
    failure, sizing = value.get("cli_failure"), value.get("sizing")
    return (failure is None or (_cli_failure(failure) and _failure_agrees(failure, measured))) and (
        sizing is None or _sizing(sizing)
    )


def validate(value: Any, *, spent: bool | None = None) -> dict[str, Any] | None:
    """Return an independent closed record, or None for absent/invalid metadata."""
    if (
        not isinstance(value, dict)
        or set(value) - {"cli_failure", "sizing"}
        not in (
            {"version", "input", "capacity"},
            {"version", "input", "capacity", "prepared", "selection"},
        )
        or type(value["version"]) is not int
        or value["version"] != 1
    ):
        return None
    measured, capacity = value["input"], value["capacity"]
    if measured is not None and not _input(measured):
        return None
    if measured is not None and spent is not None and measured["attempt_reserved"] != spent:
        return None
    if capacity is not None and (
        not _capacity(capacity)
        or measured is None
        or capacity["prompt_bytes"] != measured["prompt_bytes"]
    ):
        return None
    if not _construction(value) or not _failure_and_sizing(value, measured):
        return None
    return {
        "version": 1,
        "input": dict(measured) if measured is not None else None,
        "capacity": dict(capacity) if capacity is not None else None,
        **{
            key: dict(value[key]) if value[key] is not None else None
            for key in ("prepared", "selection", "cli_failure", "sizing")
            if key in value
        },
    }


def sized_prompt_bytes(prompt_bytes: int, reported_tokens: int, reported_limit: int) -> int | None:
    """The prompt budget a press takes after a context limit, or None when it cannot read less.

    Tokens become bytes through this session's own measure: the bytes the refused press sent
    over the tokens Claude Code counted for it. That count also covers the system prompt, so the
    ratio understates the prompt's bytes per token, which errs toward reading less. The budget
    then aims at three quarters of the reported limit, leaving a quarter for the CLI's rounded
    estimate ("~"), for the session growing before the next press and for the parts of the prompt
    a smaller budget does not shrink. A limit the CLI counted under, when the provider refused
    anyway, still shrinks by that quarter. Never below the Prompt size limit's floor.
    """
    if not all(_reported(value) for value in (prompt_bytes, reported_tokens, reported_limit)):
        return None
    numerator, denominator = _SIZING_SHARE
    scaled = prompt_bytes * reported_limit * numerator
    sized = max(SIZING_FLOOR_BYTES, scaled // (max(reported_tokens, reported_limit) * denominator))
    return sized if sized < prompt_bytes else None


def _sized_after(last: Any) -> tuple[int, int] | None:
    """The smaller budget and the reported limit it came from, when the record supports one."""
    checked = validate(last)
    failure = checked.get("cli_failure") if checked else None
    measured = checked["input"] if checked else None
    if (
        not failure
        or measured is None
        or failure["reason"] != "context-limit"
        or failure["reported_limit"] is None
    ):
        return None
    sized = sized_prompt_bytes(
        measured["prompt_bytes"], failure["reported_tokens"], failure["reported_limit"]
    )
    return None if sized is None else (sized, failure["reported_limit"])


def reads_less(last: Any) -> bool:
    """Whether a press after this record will send fewer bytes than the press it records."""
    return _sized_after(last) is not None


def prompt_sizing_after(
    existing: Any, last: Any, configured: int, provider: str
) -> dict[str, Any] | None:
    """The smaller size to keep once a press on `provider` at `configured` stored `last`.

    Owner, 2026-12-02: the size lasts until the reader changes the Prompt size limit. Only an
    overflow Claude Code reported with both figures sets or shrinks it, from the bytes that press
    actually sent. A Cancel that arrives after the overflow was reported can still set the size.
    Every other outcome keeps it, including an overflow at the floor. A size set at another
    setting is no longer in force, so it is dropped here. Another route's press neither reads
    nor changes it, since only Claude Code reported the figures.
    """
    current = prompt_sizing(existing)
    if provider != _SIZING_PROVIDER:
        return current
    if current is not None and current["configured_prompt_bytes"] != configured:
        current = None
    sized = _sized_after(last)
    if sized is None or sized[0] >= configured:
        return current
    return {
        "configured_prompt_bytes": configured,
        "sized_prompt_bytes": sized[0],
        "reported_limit": sized[1],
        "provider": _SIZING_PROVIDER,
    }


def next_prompt_bytes(
    stored: Any, configured: int, provider: str
) -> tuple[int, dict[str, Any] | None]:
    """A press's prompt budget, and the `sizing` record when it reads less than the setting.

    From the stored smaller size (`prompt_sizing_after`), only while the setting is the one it
    was sized at and only on the route that reported it: any change to the setting reads at the
    new setting, raised or lowered.
    """
    current = prompt_sizing(stored)
    if (
        current is None
        or provider != _SIZING_PROVIDER
        or current["configured_prompt_bytes"] != configured
    ):
        return configured, None
    return current["sized_prompt_bytes"], {
        key: current[key]
        for key in ("configured_prompt_bytes", "sized_prompt_bytes", "reported_limit")
    }


class Capture:
    """One producer invocation; snapshots contain only validated measurements."""

    def __init__(self, sink: Callable[[dict[str, Any]], None] | None) -> None:
        self.sink = sink
        self.value: dict[str, Any] = {
            "version": 1,
            "input": None,
            "capacity": None,
            "prepared": None,
            "selection": None,
        }
        self._publish()

    def _publish(self) -> None:
        if self.sink is not None and (checked := validate(self.value)) is not None:
            self.sink(checked)

    def start(self) -> float:
        return time.monotonic() if self.sink is not None else 0.0

    def prepared(self, prompt: str, selection: dict[str, Any] | None, started: float) -> None:
        if self.sink is None:
            return
        self.value.pop("cli_failure", None)
        self.value.update(
            prepared={
                "prompt_bytes": len(prompt.encode("utf-8", "replace")),
                "build_elapsed_ms": max(0, round((time.monotonic() - started) * 1000)),
            },
            selection=selection,
        )
        self._publish()

    def called(self, model: Any) -> None:
        if self.sink is None:
            return
        self.value.update(
            input=getattr(model, "analyze_diagnostic", None),
            capacity=getattr(getattr(model, "admit_prompt", None), "measurement", None),
        )
        # Present only for a failed call, so a record without one reads as it always did.
        failure = getattr(model, "cli_failure", None)
        self.value.pop("cli_failure", None)
        if failure is not None:
            self.value["cli_failure"] = failure
        self._publish()
