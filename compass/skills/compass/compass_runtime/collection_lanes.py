"""What a collection asks of the services attached to it: overlays, history, the footer."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

    from .events import Heard, Overlay
    from .git_status import GitStatus


class HistoryLane(Protocol):
    """The local history store, as the collection reaches it.

    Declared here rather than imported for the reason `OverlaySource` is: the
    dependency would otherwise run outward from the module that owns collection
    toward one that owns a file. `history` is a leaf over `config` alone, and it
    stays one.

    Injected at assembly rather than reached through `overlays`, because that
    source is None forever under `--no-events` and history's only off switch is
    `--no-history`.
    """

    def record(self, rows: Iterable[Mapping[str, Any]], *, now: float) -> list[dict[str, Any]]: ...

    def notice(self) -> str | None: ...


class FooterLane(Protocol):
    """The status line's file writer, as a collection reaches it.

    A protocol for `HistoryLane`'s reason: `footer_lines` stays a leaf over `io`, and the module
    that owns collection takes no edge toward a module that owns files.
    """

    def update(
        self,
        collection: Mapping[str, Any],
        now: float,
        *,
        validate_progress: Callable[[float, tuple[str, str]], bool] | None = None,
        validate_stores: Callable[[], bool] | None = None,
        validate_prefixes: Callable[[], set[str]] | None = None,
        on_progress_change: Callable[[], None] | None = None,
    ) -> frozenset[str]: ...

    def withheld_progress(self) -> frozenset[str]: ...

    def touch(self, now: float) -> None: ...

    def remove_all(self) -> None: ...


class OverlaySource(Protocol):
    """The narrow view of the coordinator that a collection needs.

    The first two run the traffic both ways. A collection reads the overlays for
    each row it produced, and then reports back which rows exist at all, which is
    how an overlay for a session no collection has yet seen resolves or expires.
    Stated as a Protocol so `aggregate` stays below `observation` and the
    dependency does not invert.

    `drop_counters` is neither: it is read only when a dispute is recorded, and
    it is here because an envelope that arrived and was dropped leaves no overlay
    to find. Without it a record cannot separate that from one never posted,
    which is two of the four readings in
    [N-5](docs/design-needs-input.md#n-5).

    `finished_at` is separate from `overlays_for` because it deliberately
    outlives the ledger: `session_ended` retires a session's overlays, and a
    `claude -p` run that finished and exited is exactly the row the mark is for.

    `ended_at` outlives it for the stronger version of that reason: the event
    that sets it is the event that pops the ledger, so it could never have lived
    there at all.

    `heard` and `close_question` answer for Qwen Code alone: whether its hooks have reached this
    run, and a question whose process a collection found gone.
    """

    def heard(self, harness: str, sid: str) -> Heard | None: ...

    def close_question(self, harness: str, sid: str, arrival_seq: int) -> None: ...

    def overlays_for(self, harness: str, sid: str) -> list[Overlay]: ...

    def finished_at(self, harness: str, sid: str) -> float: ...

    def ended_at(self, harness: str, sid: str) -> float: ...

    def git_for(self, harness: str, sid: str) -> GitStatus | None: ...

    def read_restored_end(self, harness: str, sid: str, at: float, left: str, cwd: str) -> None: ...

    def reread_git(self, harness: str, sid: str) -> None: ...

    def focusable(self, harness: str, sid: str) -> bool: ...

    def note_rows(self, keys: set[tuple[str, str]]) -> None: ...

    def drop_counters(self) -> dict[str, int]: ...

    def command_reports(self) -> list[dict[str, Any]]: ...
