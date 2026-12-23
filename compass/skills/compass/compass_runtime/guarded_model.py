"""The seam every paid model call passes: check, reserve, then invoke."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any, Protocol

from . import analyze_diagnostics, reading_policy, supervise

if TYPE_CHECKING:
    from collections.abc import Callable

    from .config import RuntimeConfig


# The only refusal reasons a long reading carries out of a refused call or construction.
# Closed on purpose: any other reason (quota, consent, deadline, marker faults) is private
# or already has its own outcome, and stays a plain "refused".
LONG_REFUSAL_CAUSES = frozenset(
    {
        "context-changed",
        "intent-changed",
        "permission-changed",
        "run-disabled",
        "model-calls-paused",
    }
)


# Internal faults a refusal can also carry. They are not changes the reader made, but a
# refusal that drops them publishes as a plain call refusal, which names neither.
LONG_FAULT_CAUSES = frozenset({"probe-failed", "header-unavailable", "slot-unavailable"})


def long_refusal_cause(refusal: reading_policy.RefusedError) -> str:
    """The allow-listed reason a refusal carries, or "" when it is not one a reader can see."""
    reason = refusal.answer.get("reason")
    allowed = LONG_REFUSAL_CAUSES | LONG_FAULT_CAUSES
    return reason if isinstance(reason, str) and reason in allowed else ""


class PromptPermit(Protocol):
    """Reservation authority for this invocation, independent of historical charges."""

    @property
    def launch(self) -> bool: ...

    @property
    def fresh_charge(self) -> bool: ...

    @property
    def reason(self) -> str: ...


_INVOKE_REFUSALS = frozenset(
    {"intent-changed", "permission-changed", "job-deadline", "job-clock-invalid"}
)


class GuardedModel:
    """Reserve at the actual model seam, after eligibility and evidence checks."""

    def __init__(  # noqa: PLR0913 (each hook is one keyword its caller names)
        self,
        config: RuntimeConfig,
        model: Callable[..., tuple[str, str]],
        clock: Callable[[], float],
        *,
        provider: str = reading_policy.LEGACY_PROVIDER,
        destination: str = "",
        resolve_destination: Callable[[], str] | None = None,
        on_reserved: Callable[[], None] | None = None,
        before_reserve: Callable[[], str | None] | None = None,
        cancelled: Callable[[], bool] | None = None,
        content: int = reading_policy.CONTENT_VERSION,
        unasked: bool = False,
        reserve_with: Callable[..., reading_policy.Status] | None = None,
        admit_prompt: Callable[[str], str | None] | None = None,
        reserve_prompt: Callable[[str, int], PromptPermit] | None = None,
        before_invoke: Callable[[], str | None] | None = None,
    ) -> None:
        if before_invoke is not None and reserve_prompt is None:
            raise ValueError("Before-invoke checks require prompt-aware reservation")
        if reserve_prompt is not None and (
            reserve_with is not None or before_reserve is not None or unasked
        ):
            raise ValueError("Prompt reservation requires its own requested-call reservation path")
        if reserve_with is not None and before_reserve is not None:
            # `before_reserve` returns the job id the charge is recorded under, and a ledger of
            # its own records none, so the pair would drop the marker's promise silently.
            msg = "A ledger of its own takes no job marker"
            raise ValueError(msg)
        self.config = config
        self.content = content
        self.unasked = unasked
        # A ledger of its own for a caller that must not spend Analyze's budget: the Live monitor
        # charges `reserve_monitor` here, at the same seam and in the same order.
        self.reserve_with = reserve_with
        self.reserve_prompt = reserve_prompt
        # A current-context/deadline refusal after a fresh charge, not authority.
        # Exceptions preserve the charge and never enter the model adapter.
        self.before_invoke = before_invoke
        self.admit_prompt = admit_prompt
        self.reserved = False
        self.analyze_diagnostic: dict[str, Any] | None = None
        self._model_invoked = False
        self.model = model
        self.clock = clock
        self.provider = provider
        self.destination = destination
        # Where the words go now, asked again at the reservation (consent F4,
        # ui5): a managed drop-in or remote settings file can move the endpoint
        # while the job collects the record, which takes seconds for a large
        # one, and a reservation against the press-time value would pass.
        self.resolve_destination = resolve_destination
        # A reading job is told the spend is committed (DRC-4686).
        self.on_reserved = on_reserved
        # And its marker before the reservation: a hook that raises here
        # stops the call with nothing spent. What it returns is the job id the
        # charge is recorded under, so the marker and the ledger row it
        # promises come from one place (DRC-4713).
        self.before_reserve = before_reserve
        # A reader's Cancel, asked here so one that lands before the
        # reservation spends nothing (owner, 2026-09-24; see the Cancel
        # section of docs/design-reading-a-session.md).
        self.cancelled = cancelled
        # Passed through, so the refusal names the CLI this press would have used.
        self.unavailable_reason: str | None = getattr(model, "unavailable_reason", None)
        # The allow-listed cause of the last invocation-time refusal, "" when there was none.
        self.refusal_cause = ""

    @property
    def cli_failure(self) -> dict[str, Any] | None:
        """The wrapped model's closed copy of a failed call, only when this invocation ran it."""
        return getattr(self.model, "cli_failure", None) if self._model_invoked else None

    def failure_reason(self) -> str:
        """The wrapped model's own account of its last failed call, or "" for none."""
        failure = getattr(self.model, "failure_reason", None)
        return str(failure()) if callable(failure) else ""

    def _reserve(self) -> reading_policy.Status:
        if self.reserve_with is not None:
            return self.reserve_with(self.config, now=self.clock())
        job_id = self.before_reserve() if self.before_reserve is not None else None
        return reading_policy.reserve(
            self.config,
            now=self.clock(),
            provider=self.provider,
            job_id=job_id or "",
            destination=self.destination,
            content=self.content,
        )

    def _preflight(self) -> str | None:
        # A model's own settings check (Claude Code's lanes, Codex's set-up), under its own
        # reason and before any charge.
        refused = getattr(self.model, "settings_refusal", None)
        reason = refused() if callable(refused) else ""
        if isinstance(reason, str) and reason:
            return reason
        available = getattr(self.model, "available", None)
        if available is not None and not available():
            return "unavailable"
        if supervise.closed():
            return "closed"
        if self.cancelled is not None and self.cancelled():
            return "cancelled"
        if self.resolve_destination is not None and self.resolve_destination() != self.destination:
            raise reading_policy.RefusedError(
                reading_policy._answer(reason=reading_policy.DESTINATION_MOVED)  # noqa: SLF001
            )
        return None

    def _admission(self, prompt: str) -> str | None:
        if self.admit_prompt is None and self.reserve_prompt is None:
            return None
        # Pause/consent precede capacity work. The reservation transaction
        # authoritatively checks them again before committing a charge.
        answer = reading_policy.status(
            self.config,
            now=self.clock(),
            provider=self.provider,
            destinations={self.provider: self.destination},
            content=self.content,
        )
        if answer["reason"]:
            raise reading_policy.RefusedError(answer)
        refusal = self.admit_prompt(prompt) if self.admit_prompt is not None else None
        if refusal is not None:
            return refusal
        # Configuration reads can take time. Recheck the live gates before
        # reaching either the job marker or the reservation.
        return self._preflight()

    def __call__(self, prompt: str, *, output_cap_bytes: int) -> tuple[str, str]:
        self.reserved = False
        self._model_invoked = False
        self.analyze_diagnostic = None
        if (self.admit_prompt is None and self.reserve_prompt is None) or self.unasked:
            return self._call(prompt, output_cap_bytes=output_cap_bytes)
        reset = getattr(self.admit_prompt, "reset", None)
        if callable(reset):
            reset()
        started = time.monotonic()
        outcome = "error"
        try:
            raw, status = self._call(prompt, output_cap_bytes=output_cap_bytes)
        except reading_policy.RefusedError as refusal:
            outcome = "refused"
            self.refusal_cause = long_refusal_cause(refusal)
            raise
        else:
            outcome = status if status in analyze_diagnostics.INPUT_OUTCOMES else "error"
            return raw, status
        finally:
            # Input is the already assembled argument, not source transcript
            # size. Invocation is not proof of transmission or provider use.
            # Elapsed time covers this seam, including its gates; source
            # collection happened before entry and is not timed here.
            self.analyze_diagnostic = {
                "kind": "actual-input",
                "prompt_bytes": len(prompt.encode("utf-8", "replace")),
                "elapsed_ms": max(0, round((time.monotonic() - started) * 1000)),
                "outcome": outcome,
                "attempt_reserved": self.reserved,
                "model_invoked": self._model_invoked,
            }

    def _reserve_call(self, prompt: str, output_cap_bytes: int) -> str | None:
        if self.reserve_prompt is not None:
            permit = self.reserve_prompt(prompt, output_cap_bytes)
            # A committed charge survives a failed marker write. Replay's
            # historical charge cannot count as this invocation's reservation.
            self.reserved = permit.fresh_charge is True
            answer = reading_policy._answer(  # noqa: SLF001
                reason=permit.reason
                or ("" if permit.launch is True and self.reserved else "reservation-refused")
            )
        else:
            answer = self._reserve()
            self.reserved = not answer["reason"]
        if self.reserved and self.on_reserved is not None:
            self.on_reserved()
        if answer["reason"] == "stopping":
            return "closed"
        if answer["reason"]:
            raise reading_policy.RefusedError(answer)
        return None

    def _call(self, prompt: str, *, output_cap_bytes: int) -> tuple[str, str]:
        if refusal := self._preflight():
            return "", refusal
        if self.unasked:
            answer = reading_policy.unasked_status(
                self.config, now=self.clock(), provider=self.provider, destination=self.destination
            )
            if answer["reason"]:
                raise reading_policy.RefusedError(answer)
            return self.model(prompt, output_cap_bytes=output_cap_bytes)
        if refusal := self._admission(prompt):
            return "", refusal
        if refusal := self._reserve_call(prompt, output_cap_bytes):
            return "", refusal
        if refusal := self._before_invoke():
            return "", refusal
        self._model_invoked = True
        raw, outcome = self.model(prompt, output_cap_bytes=output_cap_bytes)
        # A last-moment managed-policy change can stop the child after the
        # reservation. It must not inherit the initial refusal's unspent claim.
        if outcome in {"context-config", "settings-refused"}:
            outcome = "context-config-after-reserve"
        return raw, outcome

    def _after_charge(self) -> str | None:
        """`_preflight` once the charge is committed.

        A settings refusal here (an unverified `CODEX_HOME`, no owner-only folder) is the
        after-charge reason the Claude lanes already use, because the page's settings wording
        says nothing was counted and the reservation says otherwise.
        """
        refusal = self._preflight()
        return "context-config-after-reserve" if refusal == "settings-refused" else refusal

    def _before_invoke(self) -> str | None:
        """Recheck after reservation callbacks; this is adapter entry, not child spawn."""
        if self.reserve_prompt is None:
            return "cancelled" if self.cancelled is not None and self.cancelled() else None
        if refusal := self._after_charge():
            return refusal
        if self.before_invoke is not None:
            reason = self.before_invoke()
            if reason is not None:
                if not isinstance(reason, str) or reason not in _INVOKE_REFUSALS:
                    raise ValueError("Invalid before-invoke refusal")
                raise reading_policy.RefusedError(reading_policy._answer(reason=reason))  # noqa: SLF001
            # Context checks can block. A Cancel or destination change during
            # them still prevents entry, without undoing the committed charge.
            return self._after_charge()
        return None
