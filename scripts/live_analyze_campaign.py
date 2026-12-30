"""Instrumented production-server launch for the reviewed live Analyze study.

This wraps the real restricted Claude executor; it does not drive another CLI.
The UI/HTTP consent route stays unchanged. Successful transport remains pending
until native live evidence is classified and reviewed outside the server. This
instrumentation is not a process/network trace or a pristine-main walkthrough.
"""

# ruff: noqa: INP001 - operator scripts intentionally have no package root
from __future__ import annotations

import contextlib
import shutil
import sys
import threading
from pathlib import Path
from typing import Any

import abstention_ledger
import analyze_campaign
import score_abstention

# `open` on the reserving thread only, between a reservation and the one Claude process it pays for:
# the board is threaded, and the Live monitor must not start on another press's reservation.
# `recording` while that thread builds the command a request digest names, before any reservation.
_RESERVATION = threading.local()


class _CommandRecordedError(Exception):
    """The command the real executor built, raised where it would have started."""

    def __init__(self, command: Any) -> None:
        super().__init__()
        self.command = command


def _record_only(command: Any, **_kwargs: Any) -> Any:
    """The one runner a recording may be prepared with. It starts nothing."""
    raise _CommandRecordedError(command)


class LiveTransport:
    """Reserve immediately before the actual executor, never on a declined UI press."""

    def __init__(self, runners: Any, *, verified: Any, retry_slot: str = "") -> None:
        self.runners = runners
        self.inner = runners.claude_exec
        self.source = Path(runners.__file__).parent
        self.retry_slot = retry_slot
        self.campaign = analyze_campaign.Campaign()
        self.verified = verified
        self.pinned_binary = score_abstention.PinnedClaude(verified.path, verified.identity)

    def __call__(  # noqa: PLR0913 - must preserve the production executor signature
        self,
        config: Any,
        prompt: str,
        *,
        output_cap_bytes: int,
        on_spawn: Any = None,
        runner: Any = None,
        binary_resolver: Any = None,
        on_diagnostic: Any = None,
        system_prompt: str | None = None,
        timeout: float | None = None,
        analyze: bool = False,
    ) -> tuple[str, str]:
        from compass_runtime import supervise  # noqa: PLC0415 - exact production default seam

        # The reading model passes its own failure sink since 2026-10-20. It is never forwarded:
        # the campaign keeps its own receipts, so its calls write no stderr file and a failure
        # reads as the unlabelled one.
        del on_diagnostic
        if (
            runner not in (None, supervise.run)
            or binary_resolver not in (None, shutil.which)
            # Only the reading's own call reaches this wrapper. A summary call names its own
            # prompt and timeout, and the Analyze campaign must never carry one.
            or system_prompt is not None
            or timeout is not None
        ):
            raise abstention_ledger.LedgerError("the live wrapper refuses a substituted executor")
        if self.runners.claude_exec is not self:
            raise abstention_ledger.LedgerError(
                "the live production transport seam is not installed"
            )
        if not self.pinned_binary("claude"):
            raise abstention_ledger.LedgerError("the verified live binary changed before reserve")
        producer = analyze_campaign.verified_transport_binding(
            config, self.verified, self.runners, claude_executor=self._recorded, analyze=analyze
        )
        source = analyze_campaign.runtime_source_digest(self.source)
        request = analyze_campaign.request_digest(prompt, producer, source, output_cap_bytes)
        slot = self.retry_slot or self.campaign.request_slot("live", request)
        charge = self.campaign.reserve("live", slot, request, retry=bool(self.retry_slot))
        self.retry_slot = ""
        _RESERVATION.open = True
        try:
            raw, status = self.inner(
                config,
                prompt,
                output_cap_bytes=output_cap_bytes,
                on_spawn=on_spawn,
                runner=supervise.run,
                binary_resolver=self.pinned_binary,
                analyze=analyze,
            )
        finally:
            _RESERVATION.open = False
        if status != "ok":
            self.campaign.settle(charge, "unusable")
        return raw, status

    def _recorded(self, config: Any, prompt: str, *, runner: Any, **kwargs: Any) -> Any:
        """The real executor for `argv_digest`, whose `runner` only notes the command."""
        _RESERVATION.recording = True
        try:
            return self.inner(config, prompt, runner=_record_only, **kwargs)
        except _CommandRecordedError as recorded:
            command = recorded.command
        finally:
            _RESERVATION.recording = False
        return runner(command)


def _refuse_unmetered_codex(*_args: Any, **_kwargs: Any) -> tuple[str, str]:
    """The Claude-only live allowance grants no unmetered alternate executor."""
    raise abstention_ledger.LedgerError("the live campaign refuses unmetered Codex calls")


def _only_reserved(runners: Any, prepare: Any) -> Any:
    """`prepare_claude_exec`, refused unless a reservation is open or it can only record.

    Every Claude process starts from what this yields. The Live monitor comes here directly, and
    is refused rather than metered: its Haiku prompt has no reviewed campaign request to reserve.
    It gets the lane's own local refusal, so it charges the reader nothing.
    """

    @contextlib.contextmanager
    def guarded(*args: Any, **kwargs: Any) -> Any:
        if kwargs.get("runner") is _record_only and getattr(_RESERVATION, "recording", False):
            with prepare(*args, **kwargs) as prepared:
                yield prepared
            return
        if not getattr(_RESERVATION, "open", False):
            raise runners.ClaudePreparationError("unavailable")
        _RESERVATION.open = False
        with prepare(*args, **kwargs) as prepared:
            yield _one_start(runners, prepared)

    return guarded


def _one_start(runners: Any, prepared: Any) -> Any:
    """`prepared`, refused after its first call: a reservation pays for one process."""
    unused = [prepared]

    def start(prompt: str, *, output_cap_bytes: int) -> Any:
        if not unused:
            raise runners.ClaudePreparationError("unavailable")
        return unused.pop()(prompt, output_cap_bytes=output_cap_bytes)

    return start


def main(argv: list[str] | None = None) -> int:
    """Launch the shipped server with guarded Claude calls and no alternate executor."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "compass/skills/compass"))
    from compass_runtime import cli, model_runners  # noqa: PLC0415 - runtime path installed here

    args = list(sys.argv[1:] if argv is None else argv)
    retry = ""
    if len(args) >= 2 and args[0] == "--retry-slot":
        retry = args.pop(1)
        args.pop(0)
    # The shipped argparse parser also accepts these unambiguous abbreviations.
    if any(
        len(option := arg.split("=", 1)[0]) >= 4 and "--daemon".startswith(option) for arg in args
    ):
        raise abstention_ledger.LedgerError(
            "the instrumented server must stay in the pinned foreground process"
        )
    actual = model_runners.claude_exec
    actual_codex = model_runners.codex_exec
    actual_prepare = model_runners.prepare_claude_exec
    with score_abstention.verify_claude_binary() as verified:
        model_runners.claude_exec = LiveTransport(
            model_runners, verified=verified, retry_slot=retry
        )
        model_runners.codex_exec = _refuse_unmetered_codex
        model_runners.prepare_claude_exec = _only_reserved(model_runners, actual_prepare)
        try:
            return cli.main(args)
        finally:
            model_runners.claude_exec = actual
            model_runners.codex_exec = actual_codex
            model_runners.prepare_claude_exec = actual_prepare


if __name__ == "__main__":
    raise SystemExit(main())
