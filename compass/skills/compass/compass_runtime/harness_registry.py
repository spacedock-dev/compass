"""The supported harnesses, and how to find and read each one's store."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from .collectors import codex

if TYPE_CHECKING:
    from .config import RuntimeConfig
    from .sessions import Session
    from .state import RuntimeState


type Discoverer = Callable[["RuntimeConfig", "RuntimeState"], bool]
type Collector = Callable[
    ["RuntimeConfig", "RuntimeState", float, float, bool],
    "list[Session]",
]
type UsageProvider = Callable[
    ["RuntimeConfig", "RuntimeState", float, float],
    "list[dict[str, Any]]",
]


@dataclass(frozen=True)
class HarnessSpec:
    """One supported harness: how to discover its store and how to read it.

    ``usage`` is the optional quota reader. Most harnesses have none: the
    survey behind [DEC-1](docs/design-usage-quota.md#design-the-usage-quota-surface) found Codex
    alone writing quota to disk, and every other vendor keeping it behind an authenticated API.
    The field is where
    a quota source plugs in without widening the ``Collector`` contract.

    ``usage_is_fetch`` marks a provider whose numbers come from the network
    fetcher rather than from disk. Its presence on a discovered harness is
    what raises the payload's ``usage_fetch`` capability flag, and that flag
    is what wakes the page's first-run disclosure banner — a disk reader like
    Codex's must never raise it.

    ``reports_rate`` says whether this harness's collector can populate
    ``rate_per_min`` at all. Five of the fourteen cannot: OpenCode, Cursor, Droid
    and Kilo Code read no token accounting, and Copilot's store carries only
    quota receipts.
    Those rows publish null, while a reporting harness sends 0 for a session
    that generated nothing in the window. Declaring the capability here keeps
    collector defaults numeric while the application can still make the wire
    value honest and consumers can rank a real zero.

    ``reports_needs_input`` is the same shape on the field where getting it
    wrong costs more. Four of the fourteen cannot observe a gate at all, and their
    silence is byte-identical to the silence of one that can when nothing is
    waiting: no row, no count, no band. So a quiet board cannot say whether
    nothing is waiting or nothing could have told you, and the
    [gate inventory](docs/design-needs-input.md#n-1) notes that
    a reader assumes the former because everything else here is harness-agnostic.
    A `reports_rate` false row renders a dash; this one has nothing to draw a
    dash on, which is why the disclosure has to be per harness rather than per
    row.

    ``reports_needs_input_when`` qualifies that capability on a row whose
    mechanism can be switched off. For example, Codex's gate
    arrives through a permission hook, so an operator running with approvals
    disabled has a harness that reports a gate in principle and never will in
    practice. That is the all-clear reading the flag above exists to prevent,
    reaching the reader as silence rather than as a chip. Declared here rather
    than read off the harness's own config, which was tried and ruled out:
    `approval_policy` is overridable per invocation and per project, so a global
    read cannot say whether a given session will ask, and being wrong publishes
    "no gate observable here" over a session sitting at a prompt.

    It answers "can a gate on this harness reach the board", by ANY path -- not
    "can this collector detect one". The distinction is the whole of what the
    first review of this field caught: Codex reports a gate through the event
    overlay and has no collector detection at all, so a flag meaning the second
    thing labelled Codex blind on the same screen where a Codex gate was red.
    That is the inversion this field exists to prevent, shipped by the field
    itself. `tests/test_harness_registry.py` derives the expected set instead of
    listing it: every collector module is parsed for the state it actually
    writes, unioned with every harness whose adapter maps `input_requested` and
    which `events.IDENTITY_NORMALIZERS` will admit, because a hand-set bool
    beside a hand-written literal pinned the bug green. That union used to read
    `EVENTS_BY_HARNESS` alone, which is one adapter shape and not the table the
    server admits on, so it refused a truthful declaration for Antigravity
    (DRC-4440). The same file holds the count in the sentence above to the registry,
    since nothing else does and it has been wrong twice.
    """

    key: str
    label: str
    discover: Discoverer
    collect: Collector
    reports_rate: bool = False
    reports_needs_input: bool = False
    reports_needs_input_when: str | None = None
    reports_turn_bounds: bool = True
    usage: UsageProvider | None = None
    usage_is_fetch: bool = False


def default_harnesses(*, usage_fetch_enabled: bool = True) -> tuple[HarnessSpec, ...]:
    """Every supported harness, in display order.

    No collector notifies. Claude's did until DRC-4192, and this function took
    the popup notifier to bind that one row; the popup decision now belongs to
    `Application`, which is the only place that sees a row's final state, so
    ``Collector`` is one five-argument contract and every row is the collector
    module's own attribute.

    ``usage_fetch_enabled`` is ``--no-usage`` arriving at assembly: with the
    fetch off, no row that depends on the fetch keeps a usage provider, so
    nothing ever reads the fetch cache and the ``usage_fetch`` flag can never
    rise. That covers Claude and Cursor, which fetch, and Antigravity, whose
    quota is pushed rather than fetched but which the flag still drops because
    turning usage off means the whole section.
    """
    from .collectors import (  # noqa: PLC0415 — deferred to keep import order acyclic
        antigravity,
        claude,
        copilot,
        cursor,
        droid,
        gemini,
        goose,
        kilo,
        kimi,
        omp,
        opencode,
        pi,
        qwen,
    )

    return (
        HarnessSpec(
            "claude",
            "Claude",
            claude.discover,
            claude.collect,
            reports_rate=True,
            # Three paths, more than any other row: the bundled hook, an
            # actionable Notification POST, and a pending input tool in the
            # transcript. The other mechanisms are tracked per harness in
            # [gate inventory](docs/design-needs-input.md#n-1).
            reports_needs_input=True,
            usage=claude.usage if usage_fetch_enabled else None,
            usage_is_fetch=True,
        ),
        HarnessSpec(
            "codex",
            "Codex",
            codex.discover,
            codex.collect,
            reports_rate=True,
            # Through the event overlay, not the collector: its bundled
            # `PermissionRequest` hook maps to `input_requested`. Measured on
            # 0.149.0 -- the hook fires with the prompt open, and a hook that
            # prints nothing lets that prompt reach the human. A hook on a
            # prompt that never opens never fires, so the same measurement
            # bounds the capability: it holds where the operator asks to be
            # asked, and nowhere else.
            reports_needs_input=True,
            reports_needs_input_when="where approvals are enabled",
            usage=codex.usage,
        ),
        HarnessSpec(
            "pi",
            "Pi",
            pi.discover,
            pi.collect,
            reports_rate=True,
            reports_needs_input=True,
            reports_needs_input_when=(
                "extension UI prompts in persisted sessions; "
                "installed adapter on Pi 0.85.1 required; "
                "excludes startup trust; restart loses standing waits"
            ),
        ),
        HarnessSpec(
            "omp",
            "OMP",
            omp.discover,
            omp.collect,
            reports_rate=True,
            reports_needs_input=True,
            reports_needs_input_when=(
                "tool approvals and questions in saved main sessions with the OMP extension "
                "and events enabled; restart loses standing waits"
            ),
        ),
        # Gemini CLI was retired on 2026-06-18 and Antigravity replaced it.
        # They shared this row while both were Google's current surface; the
        # legacy row stays so a machine that ran Gemini CLI keeps its history.
        HarnessSpec("gemini", "Gemini", gemini.discover, gemini.collect, reports_rate=True),
        # Antigravity's quota arrives as a pushed status-line receipt rather
        # than a fetch, so `usage_is_fetch` stays False: there is no outbound
        # request to disclose, and the first-run banner must not appear for it.
        # `--no-usage` still drops the provider, because a user turning usage
        # off means the whole section, not just the network half.
        HarnessSpec(
            "antigravity",
            "Antigravity",
            antigravity.discover,
            antigravity.collect,
            reports_rate=True,
            usage=antigravity.usage if usage_fetch_enabled else None,
        ),
        # Copilot, OpenCode, Cursor and Droid leave `reports_rate` at False, and
        # for these four it is a reading of their stores rather than a gap in
        # their collectors:
        # OpenCode, Cursor and Droid record no token accounting, and Copilot's
        # store carries AI-Unit quota receipts and no per-message token counts.
        HarnessSpec(
            "copilot",
            "Copilot",
            copilot.discover,
            copilot.collect,
            # The third route, and neither of the other two: its own collector
            # reads the gate off the store. Copilot writes `permission.requested`
            # to `events.jsonl` when the dialog opens and `permission.completed`
            # only when the human answers, joined on `data.requestId`, so an
            # unanswered pair in the tail IS the standing prompt. No hook, no
            # adapter, nothing for the user to install.
            reports_needs_input=True,
            usage=copilot.usage,
        ),
        HarnessSpec(
            "opencode",
            "OpenCode",
            opencode.discover,
            opencode.collect,
            reports_needs_input=True,
            reports_needs_input_when=(
                "for parent sessions where the project adapter is installed and events are enabled"
            ),
        ),
        # Cursor's allowance is money against a monthly billing cycle, fetched
        # from the RPC its own CLI calls, so this is a second `usage_is_fetch`
        # row: the disclosure banner must cover it exactly as it covers Claude.
        HarnessSpec(
            "cursor",
            "Cursor",
            cursor.discover,
            cursor.collect,
            # Copilot's route, on a different store: the collector reads it, no
            # hook and nothing to install. A standing tool-call gate leaves a
            # non-empty `pendingToolExecutionContracts` on the newest blob of the
            # chat's SQLite store, and the answer appends one with the map
            # emptied. The hook surface is a decided negative and stays one:
            # `beforeShellExecution` runs BEFORE the permission decision and
            # feeds into it, so a wait posted from there would paint every Cursor
            # row on its first command.
            reports_needs_input=True,
            reports_turn_bounds=False,
            usage=cursor.usage if usage_fetch_enabled else None,
            usage_is_fetch=True,
        ),
        HarnessSpec("goose", "Goose", goose.discover, goose.collect, reports_rate=True),
        HarnessSpec("droid", "Droid", droid.discover, droid.collect),
        # Kilo records generation figures per step, so its output rate is not
        # read rather than not recorded. Last, so the other tools keep their places.
        HarnessSpec(
            "kilo",
            "Kilo Code",
            kilo.discover,
            kilo.collect,
            # Cursor's route: the collector reads the open request off the store.
            reports_needs_input=True,
            reports_needs_input_when=(
                "for questions, and permission requests from its shell, file, file search, "
                "web fetch, to-do, skill, helper, session recall and memory tools"
            ),
        ),
        # Kimi's session log records each approval and question as it is asked and
        # answered, so there is nothing to install and no condition to name.
        HarnessSpec(
            "kimi",
            "Kimi Code",
            kimi.discover,
            kimi.collect,
            reports_rate=True,
            reports_needs_input=True,
        ),
        HarnessSpec(
            "qwen",
            "Qwen Code",
            qwen.discover,
            qwen.collect,
            reports_rate=True,
            # A permission prompt's notification is left out: nothing ends that wait before the
            # command itself does, so an approved command would read as a question all along.
            reports_needs_input=True,
            reports_needs_input_when=(
                "for questions, with the Qwen Code hooks installed and events enabled; "
                "permission prompts are not reported; restart loses standing waits"
            ),
        ),
    )


def _harness_row(spec: HarnessSpec, *, found: bool) -> dict[str, Any]:
    """One harness's published row, before its collector has run.

    Lifted out of `collect` rather than inlined there: the coverage fields are
    properties of the store rather than of this pass, so they read better beside
    the spec than in the middle of a loop that is also collecting sessions,
    quota and overlays.
    """
    return {
        "key": spec.key,
        "label": spec.label,
        "discovered": found,
        # Whether a `rate_per_min` from this harness is a measurement at all.
        # Stated per harness because it is a property of the store; the matching
        # session field is null when the answer is no.
        "reports_rate": spec.reports_rate,
        # Whether this harness can report a gate at all, for the same reason
        # `reports_rate` is here: the page cannot derive it, and the absence of a
        # needs-input row is not evidence of quiet.
        "reports_needs_input": spec.reports_needs_input,
        # What that capability depends on, where it depends on anything. Null on
        # every row whose gate mechanism cannot be turned off, which is all but
        # one; the page cannot derive either half.
        "reports_needs_input_when": spec.reports_needs_input_when,
        # Whether this harness can report turn bounds at all. Stated per
        # harness because it is a property of the store and its collector;
        # a non-working row distinguishes "no turn in progress" from a harness
        # that never reports them (DRC-4548).
        "reports_turn_bounds": spec.reports_turn_bounds,
        "error": None,
    }


def _hide_unmeasured_rates(rows: list[Session], harnesses: tuple[HarnessSpec, ...]) -> None:
    """Replace a rate-blind collector's numeric placeholder with wire-level unknown."""
    reporting = {spec.key for spec in harnesses if spec.reports_rate}
    for row in rows:
        if row["harness"] not in reporting:
            row["rate_per_min"] = None
