"""Per-runtime Plan tracker refreshes. Only an admitted fetch can submit work."""

from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from compass_runtime import supervise

from . import model, tracker_cli, tracker_github, tracker_linear

if TYPE_CHECKING:
    import subprocess
    from collections.abc import Callable, Mapping

    from .tracker_source import Declaration, SourceKey

REFRESH_SECONDS = 8.0
FRESH_SECONDS = 30.0
# A complete result's next read starts this long before it expires, so a read that runs to its
# deadline still lands in time. The page asks again 12 s ahead (frontend/src/transport/runtime.ts).
AHEAD_SECONDS = REFRESH_SECONDS + 7.0
MAX_WORKERS = 4

TrackerData = model.TrackerData

type Adapter = Callable[[Declaration, tracker_cli.TrackerCLI], TrackerData]
_ADAPTERS: Mapping[str, Adapter] = MappingProxyType(
    {"github": tracker_github.read, "linear": tracker_linear.read}
)


@dataclass(frozen=True)
class Observation:
    data: TrackerData | None = None
    reason: tracker_cli.Reason | None = None
    observed_at: float | None = None
    retrying: bool = False


@dataclass(frozen=True)
class _Cached:
    observation: Observation
    valid_until: float
    # A failed read ahead waits here until the complete result it would replace expires.
    failed_ahead: _Cached | None = None


@dataclass
class _Flight:
    superseded: threading.Event
    group: supervise.Group | None = None


class TrackerRefresh:
    def __init__(
        self,
        *,
        adapters: Mapping[str, Adapter] | None = None,
        clock: Callable[[], float] = time.monotonic,
        environ: Mapping[str, str] | None = None,
        runner: Callable[..., subprocess.CompletedProcess[Any]] | None = None,
    ) -> None:
        self._adapters = _ADAPTERS if adapters is None else MappingProxyType(dict(adapters))
        self._clock = clock
        self._environment = tracker_cli.environment(os.environ if environ is None else environ)
        self._runner = runner
        # Keep the admitted settings load and its submission in the same order.
        self.settings_lock = threading.Lock()
        self._lock = threading.Lock()
        self._digest: str | None = None
        self._superseded = threading.Event()
        self._waiting: dict[SourceKey, Declaration] = {}
        self._active: dict[SourceKey, _Flight] = {}
        self._cache: dict[SourceKey, _Cached] = {}

    def invalidate(self) -> None:
        with self.settings_lock, self._lock:
            self._use_digest(None)

    def _use_digest(self, digest: str | None) -> None:
        if digest == self._digest:
            return
        previous = self._superseded
        previous.set()
        for flight in self._active.values():
            if flight.superseded is previous and flight.group is not None:
                flight.group.cancel()
        self._superseded = threading.Event()
        self._digest = digest
        self._waiting.clear()
        self._cache.clear()

    def observe(
        self,
        digest: str,
        sources: tuple[Declaration, ...],
        *,
        enabled: bool,
    ) -> tuple[Observation, ...]:
        """Return current measurements and submit cold, expiring or expired sources at once."""
        with self._lock:
            self._use_digest(digest if enabled and sources else None)
            now = self._clock()
            result = tuple(self._observe_source(source, enabled, now) for source in sources)
            self._start_waiting()
            if supervise.closed():
                return tuple(
                    replace(observation, retrying=False) if observation.retrying else observation
                    for observation in result
                )
            return result

    def remaining_ms(self, observations: tuple[Observation, ...]) -> tuple[int, ...]:
        now = self._clock()
        return tuple(
            0
            if observation.observed_at is None
            else max(0, int((observation.observed_at + FRESH_SECONDS - now) * 1000))
            for observation in observations
        )

    def cached(
        self, digest: str, sources: tuple[Declaration, ...]
    ) -> tuple[Observation, ...] | None:
        """Copy current evidence for diagnosis without starting or queuing a read."""
        with self._lock:
            if digest != self._digest:
                return None
            return tuple(
                entry.observation if (entry := self._cache.get(source.key)) else Observation()
                for source in sources
            )

    def _observe_source(self, source: Declaration, enabled: bool, now: float) -> Observation:
        if not enabled or source.provider not in self._adapters:
            return Observation(reason=tracker_cli.Reason.DISABLED)
        key = source.key
        cached = self._cache.get(key)
        if cached is not None and cached.failed_ahead is not None and now >= cached.valid_until:
            cached = self._cache[key] = cached.failed_ahead
        active = self._active.get(key)
        idle = active is None or active.superseded.is_set()
        if cached is not None and now < cached.valid_until:
            # Waiting for expiry would withdraw the result for as long as the next read takes.
            if (
                idle
                and cached.observation.reason is None
                and cached.failed_ahead is None
                and cached.valid_until - now <= AHEAD_SECONDS
            ):
                self._waiting.setdefault(key, source)
            return cached.observation
        if idle:
            self._waiting.setdefault(key, source)
        # A poll can miss a fast failure entirely if we drop it when scheduling the next read.
        if cached is not None and cached.observation.reason is not None:
            return replace(cached.observation, retrying=True)
        self._cache.pop(key, None)
        return Observation(reason=tracker_cli.Reason.REFRESHING)

    def _reading_ahead(self, key: SourceKey, now: float) -> bool:
        cached = self._cache.get(key)
        return cached is not None and cached.observation.reason is None and now < cached.valid_until

    def _waiting_order(self) -> list[SourceKey]:
        # A source still showing a valid result waits behind one that shows nothing.
        now = self._clock()
        tiers: tuple[list[SourceKey], list[SourceKey]] = ([], [])
        for key in self._waiting:
            if key not in self._active:
                tiers[self._reading_ahead(key, now)].append(key)
        order: list[SourceKey] = []
        for tier in tiers:
            # A slow provider can fill the pool before another provider gets its first read.
            providers = {key[0] for key in self._active}
            first: list[SourceKey] = []
            rest: list[SourceKey] = []
            for key in tier:
                provider = self._waiting[key].provider
                if provider in providers:
                    rest.append(key)
                else:
                    first.append(key)
                    providers.add(provider)
            order += first + rest
        return order

    def _start_waiting(self) -> None:
        if not self._waiting:
            return
        with supervise.admitting() as open_for_work:
            if not open_for_work:
                self._waiting.clear()
                return
            for key in self._waiting_order():
                if len(self._active) >= MAX_WORKERS:
                    break
                source = self._waiting.pop(key)
                flight = _Flight(self._superseded)
                self._active[key] = flight
                worker = threading.Thread(
                    target=self._refresh,
                    args=(source, flight, self._clock() + REFRESH_SECONDS),
                    name="compass-plan-tracker",
                    daemon=True,
                )
                try:
                    worker.start()
                except RuntimeError:
                    del self._active[key]
                    self._store(
                        key, Observation(reason=tracker_cli.Reason.CLI_FAILED), self._clock()
                    )

    def _store(self, key: SourceKey, result: Observation, finished_at: float) -> None:
        entry = _Cached(result, finished_at + FRESH_SECONDS)
        current = self._cache.get(key)
        if (
            result.reason is not None
            and current is not None
            and current.observation.reason is None
            and finished_at < current.valid_until
        ):
            # A fresh complete result is still true; the failure shows once it expires.
            entry = replace(current, failed_ahead=entry)
        self._cache[key] = entry

    def _measure(self, source: Declaration, flight: _Flight, deadline: float) -> Observation:
        def check_current() -> None:
            # Also called inside supervise's launch lock. An Event check takes no runtime lock.
            if flight.superseded.is_set():
                raise tracker_cli.TrackerError(tracker_cli.Reason.DISABLED)

        def register(group: supervise.Group) -> None:
            with self._lock:
                flight.group = group
                if flight.superseded.is_set():
                    group.cancel()

        try:
            check_current()
            child = tracker_cli.TrackerCLI(
                source,
                deadline=deadline,
                clock=self._clock,
                environ=self._environment,
                runner=self._runner,
                check_current=check_current,
                on_spawn=register,
            )
            data = self._adapters[source.provider](source, child)
            now = self._clock()
            if now >= deadline:
                return Observation(reason=tracker_cli.Reason.TIMEOUT)
        except tracker_cli.TrackerError as exc:
            return Observation(reason=exc.reason)
        except Exception:  # noqa: BLE001 - adapter errors cannot leave a read permanently in flight
            return Observation(reason=tracker_cli.Reason.CLI_FAILED)
        return Observation(data=data, observed_at=now)

    def _refresh(self, source: Declaration, flight: _Flight, deadline: float) -> None:
        result = Observation(reason=tracker_cli.Reason.CLI_FAILED)
        try:
            result = self._measure(source, flight, deadline)
        finally:
            with self._lock:
                del self._active[source.key]
                if not flight.superseded.is_set():
                    finished_at = (
                        result.observed_at if result.observed_at is not None else self._clock()
                    )
                    self._store(source.key, result, finished_at)
                # A settings change drops the queue and a late result cannot restore its data.
                self._start_waiting()
