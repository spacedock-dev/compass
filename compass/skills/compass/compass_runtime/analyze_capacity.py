"""Requested Analyze admission over the final assembled prompt, never a rebuild."""

from __future__ import annotations

from dataclasses import asdict
from typing import TYPE_CHECKING, Any

from . import analyze_diagnostics, claude_settings, context_windows, reading_capacity, settings

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from .config import RuntimeConfig


def _assess(
    prompt: str,
    provider: str,
    model: str,
    system_prompt: str,
    *,
    environ: Mapping[str, str] | None = None,
    root: Path | None = None,
    learned: context_windows.Window | None = None,
    controls: claude_settings.Controls | None = None,
) -> tuple[reading_capacity.Capacity, claude_settings.Controls]:
    controls = controls or (
        claude_settings.resolve(model, environ=environ, root=root)
        if provider == "claude"
        else claude_settings.Controls()
    )
    return reading_capacity.assess(
        prompt,
        system_prompt=system_prompt,
        provider=provider,
        model=model,
        deployment=controls.deployment,
        window_limits=controls.window_limits,
        configuration_ambiguous=bool(controls.refusal),
        learned_window_tokens=learned.limit_tokens if learned else None,
        learned_prompt_bytes=(learned.sized_bytes or None) if learned else None,
    ), controls


def _refusal(capacity: reading_capacity.Capacity, controls: claude_settings.Controls) -> str | None:
    if controls.refusal:
        return {
            "managed-mcp": "settings-refused",
            "dynamic-policy": "context-dynamic",
            "compaction-policy-conflict": "context-compaction",
            "fallback-policy-conflict": "context-fallback",
        }.get(controls.refusal, "context-config")
    if (
        capacity.reason == "prompt-too-large"
        and capacity.maximum_prompt_bytes < settings.ANALYZE_PROMPT_MIN_BYTES
    ):
        return "context-small-window"
    return {
        "allowed": None,
        "prompt-too-large": "context-admission",
        "context-no-room": "context-no-room",
        "context-config": "context-config",
        "no-route": "unavailable",
    }[capacity.reason]


def preview(
    provider: str,
    model: str,
    system_prompt: str,
    *,
    environ: Mapping[str, str] | None = None,
    root: Path | None = None,
    learned: context_windows.Window | None = None,
) -> dict[str, Any]:
    """A route's policy allowance, with no actual input or admission claim.

    The empty string computes the policy headroom only. None of its input
    counts, total estimate or allowed verdict is published as a measurement.
    """
    capacity, controls = _assess(
        "", provider, model, system_prompt, environ=environ, root=root, learned=learned
    )
    return {
        "kind": "capacity-preview",
        "policy": capacity.policy,
        "maximum_prompt_bytes": capacity.maximum_prompt_bytes,
        "window_tokens": capacity.window_tokens,
        "window_source": capacity.window_source,
        "generation_reserve_tokens": capacity.generation_reserve_tokens,
        "cli_reserve_tokens": capacity.cli_reserve_tokens,
        "estimated_system_tokens": capacity.estimated_system_tokens,
        "estimate_method": capacity.estimate_method,
        "fit_verified": capacity.fit_verified,
        "policy_verified": controls.policy_verified,
        "configuration_reason": controls.refusal,
        "reason": _refusal(capacity, controls) or "estimated",
        "can_lower_prompt_setting": capacity.maximum_prompt_bytes
        >= settings.ANALYZE_PROMPT_MIN_BYTES,
    }


class Admission:
    """Resolve controls at the call; retain only word-free estimated measurements."""

    def __init__(
        self,
        provider: str,
        model: str,
        system_prompt: str,
        *,
        requested_maximum: int,
        config: RuntimeConfig | None = None,
        destination: str = "",
    ) -> None:
        self.provider = provider
        self.model = model
        self.system_prompt = system_prompt
        self.configured_maximum = self.requested_maximum = requested_maximum
        self.measurement: dict[str, Any] | None = None
        self.config = config
        self.key = context_windows.route_key(provider, model, destination)
        self.retried: context_windows.Window | None = None

    def size(self, budget: int, sizing: dict[str, Any] | None) -> tuple[int, dict[str, Any] | None]:
        learned = context_windows.lookup(self.config, self.key)
        if learned is not None and learned.applies(self.configured_maximum):
            baseline, controls = _assess("", self.provider, self.model, self.system_prompt)
            capacity, _ = _assess(
                "",
                self.provider,
                self.model,
                self.system_prompt,
                learned=learned,
                controls=controls,
            )
            if (
                settings.ANALYZE_PROMPT_MIN_BYTES
                <= capacity.maximum_prompt_bytes
                < min(budget, baseline.maximum_prompt_bytes)
            ):
                budget = capacity.maximum_prompt_bytes
                sizing = {
                    "configured_prompt_bytes": self.configured_maximum,
                    "sized_prompt_bytes": budget,
                    "reported_limit": learned.limit_tokens,
                    "learned_at": learned.learned_at,
                }
        self.requested_maximum = budget
        return budget, sizing

    def reset(self) -> None:
        """A new invocation may stop before admission measures any capacity."""
        self.measurement = None
        self.retried = None

    def __call__(self, prompt: str) -> str | None:
        learned = context_windows.lookup(self.config, self.key)
        if learned is not None and not learned.applies(self.configured_maximum):
            self.retried, learned = learned, None
        capacity, controls = _assess(
            prompt, self.provider, self.model, self.system_prompt, learned=learned
        )
        self.measurement = {
            **asdict(capacity),
            "requested_maximum": self.requested_maximum,
            "configuration_reason": controls.refusal,
            "policy_verified": controls.policy_verified,
        }
        return _refusal(capacity, controls)

    def observe(
        self, diagnostic: dict[str, Any] | None, *, succeeded: bool, spent: bool, now: float
    ) -> None:
        if self.config is None or self.key is None or not spent:
            return
        checked = analyze_diagnostics.validate(diagnostic)
        if checked is None:
            return
        measured = checked["input"]
        if measured is None or not measured["model_invoked"]:
            return
        capacity, failure = checked["capacity"], checked.get("cli_failure")
        limit = failure["reported_limit"] if failure else None
        # Unused generation and CLI reserves are not evidence that the request fit a larger window.
        estimate = (
            capacity["estimated_input_tokens"] + capacity["estimated_system_tokens"]
            if succeeded and capacity
            else None
        )
        sized = None
        if failure and limit is not None and limit < reading_capacity.DOCUMENTED_WINDOW:
            sized = analyze_diagnostics.sized_prompt_bytes(
                measured["prompt_bytes"], failure["reported_tokens"], limit
            )
        else:
            limit = None
        if limit is not None or estimate is not None or self.retried is not None:
            context_windows.observe(
                self.config,
                self.key,
                at=int(now),
                limit=limit,
                successful_estimate=estimate,
                configured_bytes=self.configured_maximum,
                sized_bytes=sized or settings.ANALYZE_PROMPT_MIN_BYTES,
                retried=self.retried,
            )
