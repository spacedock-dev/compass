"""Generic incremental turn scanning and turn display data."""

from __future__ import annotations

import json
import os
from typing import TYPE_CHECKING, Any

from . import codex_transcripts, records, sessions
from . import io as runtime_io

if TYPE_CHECKING:
    from collections.abc import Iterable

    from .config import RuntimeConfig
    from .state import CodexKey, RuntimeState


# Record types Claude Code appends to an open, idle session with no `timestamp`.
# Observed on Claude Code 2.1.34x parked sessions (the reporter's transcript);
# `api-request-*` and the other untimestamped types are NOT here, because they
# look like per-call writes that a working turn also makes.
IDLE_BOOKKEEPING_TYPES = frozenset(
    {"mode", "permission-mode", "atis-latch", "ai-title", "last-prompt"}
)


def _turn_signal(record: Any, harness: str) -> tuple[str, Any] | None:
    """The record's turn boundary. Claude Code ends a turn on its main thread's
    `system/turn_duration` record, which `records._turn_signal` (inside the
    Codex parser fingerprint) does not report; a subagent's own does not end
    the main turn."""
    if (
        harness == "claude"
        and isinstance(record, dict)
        and record.get("type") == "system"
        and record.get("subtype") == "turn_duration"
        and not record.get("isSidechain")
    ):
        return ("end", None)
    return records._turn_signal(record, harness)  # noqa: SLF001


def _note_untimestamped(st: dict[str, Any], record: Any) -> None:
    """Track whether what follows the last timestamped record is only idle
    bookkeeping (`idle_seen`) or holds anything else (`tail_unknown`)."""
    kind = record.get("type") if isinstance(record, dict) else None
    if isinstance(kind, str) and kind in IDLE_BOOKKEEPING_TYPES:
        st["idle_seen"] = True
    else:
        st["tail_unknown"] = True


def _clear_error_run(st: dict[str, Any]) -> None:
    """Forget the failure run. Called at every turn boundary, and at the
    mid-turn quiet gap that re-anchors the clock: a run of failures split by
    five minutes of silence is a session waiting on a person, not a loop, which
    is the only thing this count is for."""
    st["err_run"] = 0
    st["err_peak"] = 0
    st["err_tool"] = None
    # A sibling returning after the gap must not put back the peak just cleared.
    st["batch_counted"] = False


def _note_calls(st: dict[str, Any], record: Any, calls: dict[str, str]) -> None:
    """Keep the calls of the message now issuing them: the calls sent together.

    Claude Code writes one record per call and may write a result between two
    of them, so the message id they share, not the record, is what groups them.
    An empty id is no id. Only the newest message's ids can still be looked up,
    which bounds these maps with no cap and no eviction rule to get wrong.

    The session's own newest attempt is kept apart from a subagent's records:
    only one of its own calls can say the session recovered.
    """
    message_id = records.message_dict(record).get("id")
    message_id = message_id if isinstance(message_id, str) and message_id else None
    if record.get("isSidechain") is not True:
        if message_id is None or message_id != st["own_id"]:
            st["own_id"], st["own_calls"] = message_id, set()
            st["recovered"] = False
        st["own_calls"] |= calls.keys()
    if message_id is not None and message_id == st["batch_id"]:
        st["tool_names"] = {**st["tool_names"], **calls}
        return
    st["tool_names"] = calls
    st["batch_id"] = message_id
    st["batch_counted"] = st["batch_worked"] = False


def _apply_tool_outcome(st: dict[str, Any], record: Any, harness: str) -> None:
    """Track the run of consecutive failed attempts inside this turn.

    Calls sent together are one attempt, and it failed only if none of them
    worked. Their results arrive one at a time, so a failure counts as it is
    read and is taken back when a sibling then works.
    """
    calls, results = records.tool_outcome(record, harness, sessions.TOOL_NAME_CAP_CHARS)
    if calls:
        _note_calls(st, record, calls)
    for tool_id, failed in results:
        # A result whose call is not the newest message's stands as its own attempt.
        sent_together = tool_id in st["tool_names"]
        if not failed:
            st["ok_total"] += 1
            st["err_run"] = st["uncounted_run"] = 0
            if tool_id in st["own_calls"]:
                st["recovered"] = True
            if sent_together:
                # A lone call has no sibling whose success could answer for it.
                if st["batch_counted"] and len(st["tool_names"]) > 1:
                    st["err_peak"] = st["uncounted_peak"]
                    st["together"] = True
                    st["batch_counted"] = False
                st["batch_worked"] = True
            continue
        st["err_total"] += 1
        # Every failure, not just one that sets a new peak. The page says "most
        # recently", and naming it only at the peak made that false whenever the
        # failures after the peak used a different tool: three Bash failures, a
        # success, three Read failures published "most recently Bash".
        st["err_tool"] = st["tool_names"].get(tool_id)
        if sent_together and (st["batch_worked"] or st["batch_counted"]):
            st["together"] = True
            continue
        if sent_together:
            # The run and peak as they would be had this attempt never counted,
            # for a sibling that then works. Other failures still move them.
            st["batch_counted"] = True
            st["uncounted_run"], st["uncounted_peak"] = st["err_run"], st["err_peak"]
        else:
            st["uncounted_run"] += 1
            st["uncounted_peak"] = max(st["uncounted_peak"], st["uncounted_run"])
        st["err_run"] += 1
        # The peak, not the live run, is what the turn publishes.
        st["err_peak"] = max(st["err_peak"], st["err_run"])


def _apply_usage(st: dict[str, Any], value: int | None) -> None:
    """Add one measured usage reading where the scan covers its whole range."""
    if value is None:
        return
    if st["scanned_from_zero"]:
        st["session_output_tokens"] = (st["session_output_tokens"] or 0) + value
    if st["turn_complete"]:
        st["turn_output_tokens"] = (st["turn_output_tokens"] or 0) + value


def _apply_turn_record(
    config: RuntimeConfig,
    st: dict[str, Any],
    record: Any,
    harness: str,
) -> None:
    """Apply one chronological transcript record to incremental turn state."""
    usage = records.usage_signal(record, harness)
    model = records.model_signal(record, harness, sessions.MODEL_CAP_CHARS)
    if model:
        # Overwrite on every hit, so the last declaration in file order wins.
        # That is the model in current use and the whole of what is published:
        # no sort, no comparison against the previous value, and no claim about
        # whether the session ever changed model.
        #
        # Read before the timestamp guard below, because a model is a fact
        # about the session rather than about a moment in it, and a record
        # arriving without a usable stamp should not cost the reading.
        st["model"] = model
    ep = records.parse_ts(record.get("timestamp") or "")
    if harness == "claude":
        if ep:
            st["idle_seen"] = False
            st["tail_unknown"] = False
        elif record.get("timestamp"):
            st["tail_unknown"] = True  # a stamp nobody can read is not bookkeeping
        else:
            _note_untimestamped(st, record)
    if not ep:
        # Usage is ordered by the file rather than by wall-clock arithmetic, so
        # a malformed timestamp does not make an otherwise measured count vanish.
        _apply_usage(st, usage)
        return
    if st["first_ts"] is None:
        st["first_ts"] = ep
    # A quiet stretch longer than the gap-reset window inside a turn means the
    # agent was not generating (permission wait, AskUserQuestion, sleep).
    # Bank the active segment and restart the clock at the post-gap event so
    # "elapsed" reflects work, not waiting.
    if st["turn_start"] and st["prev_ts"] and ep - st["prev_ts"] > config.turn_gap_reset_sec:
        if st["prev_ts"] > st["turn_start"]:
            st["durations"].append(st["prev_ts"] - st["turn_start"])
        st["turn_start"] = ep
        st["last_start"] = ep
        _clear_error_run(st)
    sig = _turn_signal(record, harness)
    if sig:
        kind, override = sig
        if kind == "end":
            if st["turn_start"] and ep > st["turn_start"]:
                st["durations"].append(ep - st["turn_start"])
            st["turn_start"] = None
        else:
            if (
                kind == "prompt"
                and st["turn_start"]
                and st["prev_ts"]
                and st["prev_ts"] > st["turn_start"]
            ):
                st["durations"].append(st["prev_ts"] - st["turn_start"])
            start = records.norm_epoch(override) or ep
            st["turn_start"] = start
            st["last_start"] = start
            # A prompt/start is the completeness boundary for the turn total.
            # Quiet-gap re-anchoring above is deliberately not: it changes the
            # duration clock but does not begin a new human turn.
            st["turn_output_tokens"] = None
            st["turn_complete"] = True
            # The totals reset HERE and not in `_clear_error_run`, because that
            # is also called at the quiet gap, and a gap re-anchors the clock
            # without beginning a new request. Zeroing `ok_total` there let a
            # permission wait manufacture "none succeeded" about a request whose
            # calls had succeeded before the wait: five successes, a six-minute
            # pause, three failures, and the page said nothing had worked.
            st["err_total"] = 0
            st["ok_total"] = 0
            st["recovered"] = st["together"] = False
            # Only a new request clears the run, never the end of one: an
            # agent that fails four times and gives up writes its end at once,
            # and the stopped loop is what the reader comes back to find.
            _clear_error_run(st)
    # After the boundary reset, so a reading on the same record belongs to the
    # turn that record opens rather than to the one it closes.
    _apply_usage(st, usage)
    # Last, so the ordering against the boundary resets above is stated rather
    # than incidental: an outcome belongs to the turn its own record sits in.
    _apply_tool_outcome(st, record, harness)
    st["prev_ts"] = ep


def _latest_turn_context(
    config: RuntimeConfig,
    path: str,
    end_pos: int,
    harness: str,
) -> dict[str, Any]:
    """Find the nearest turn boundary before ``end_pos`` without loading the
    prefix into memory. Used when the file is larger than the forward-read
    budget so a long current turn is not lost.

    ``model`` is in the returned mapping only when this pass actually read one.
    ``scan_turns`` merges the result with ``st.update()``, so a key carrying
    None would overwrite a model an earlier pass already found — the key is
    absent, never null, and absence there means "this pass has nothing to say".
    """
    context: dict[str, Any] = {"turn_start": None, "last_start": None, "prev_ts": None}
    if end_pos <= 0:
        return context
    active_decided = False
    later_ts: float | None = None
    for raw in runtime_io.reverse_lines(config, path, end_pos):
        if not raw.startswith(b"{"):
            continue
        try:
            decoded = records.decode_line(raw)
        except ValueError:
            continue
        if not isinstance(decoded, dict):
            continue
        transcript_records = (
            reversed(records.gemini_records(decoded)) if harness == "gemini" else (decoded,)
        )
        for record in transcript_records:
            # Walking backward, the first declaration met is the last one in
            # file order, so the first hit is kept and later ones ignored. The
            # forward pass over the tail runs after this and legitimately
            # overwrites it, being later still.
            if "model" not in context:
                model = records.model_signal(record, harness, sessions.MODEL_CAP_CHARS)
                if model:
                    context["model"] = model
            ep = records.parse_ts(record.get("timestamp") or "")
            if not ep:
                continue
            # Walking backward: `later_ts` is the timestamp of the record that
            # chronologically FOLLOWS this one. A quiet gap re-anchors the turn
            # at the post-gap record, same rule as the forward scanner.
            if later_ts is not None and later_ts - ep > config.turn_gap_reset_sec:
                if not active_decided:
                    context["turn_start"] = later_ts
                context["last_start"] = later_ts
                return context
            later_ts = ep
            if context["prev_ts"] is None:
                context["prev_ts"] = ep
            sig = _turn_signal(record, harness)
            if not sig:
                continue
            kind, override = sig
            if not active_decided:
                active_decided = True
                if kind != "end":
                    context["turn_start"] = records.norm_epoch(override) or ep
            if kind != "end":
                context["last_start"] = records.norm_epoch(override) or ep
                return context
    return context


# What a scan result carries. The scanner's own bookkeeping stays behind — the
# id-to-name map for the last tool batch, and Gemini's dedup ledger, which no
# caller reads and which alone costs 5.9 us a call to copy against 0.55 for all
# of these together.
_RESULT_FIELDS = (
    "pos",
    "scanned_from_zero",
    "first_ts",
    "turn_start",
    "last_start",
    "prev_ts",
    "model",
    "session_output_tokens",
    "turn_output_tokens",
    "err_run",
    "err_peak",
    "err_total",
    "ok_total",
    "err_tool",
    "recovered",
    "together",
    "turn_complete",
)


def _snapshot(st: dict[str, Any], size: int) -> dict[str, Any]:
    """Detach a result from the accumulator ``state.turn_scan`` keeps.

    Returning ``st`` itself made every result an alias of the next one, so a
    caller holding the first read the second call's numbers — which showed up
    as a false test failure during DRC-4024 rather than as a bug. ``durations``
    is copied rather than shared because it is appended to in place and rebound
    by the tail trim, so a top-level copy alone still points at the list the
    next call grows.

    0.55 us a call, against a 32 ms collection pass over the `balanced-five`
    bench profile whose 48 scanned paths make that 0.08% of the pass.
    """
    snapshot = {field: st[field] for field in _RESULT_FIELDS}
    snapshot["durations"] = list(st["durations"])
    # Only when every byte is read: an unterminated last line is a write in
    # flight, and the file's mtime is then the only evidence of it.
    snapshot["idle_tail"] = st["idle_seen"] and not st["tail_unknown"] and st["pos"] >= size
    return snapshot


def _codex_key(
    config: RuntimeConfig, state: RuntimeState, path: str, info: os.stat_result
) -> CodexKey:
    key = state.codex_key(path, info)
    if key.owner is None:
        # Direct scans can precede collection. A cold restart here would
        # lose a model declared before a long gap outside the tail budget.
        codex_transcripts.codex_meta(config, state, path)
        key = state.codex_key(path, info)
    return key


def scan_turns(
    config: RuntimeConfig,
    state: RuntimeState,
    path: str,
    harness: str,
) -> dict[str, Any] | None:
    """Whole-file turn tracker for JSONL harnesses. The transcript tail can
    be shorter than the current turn (long turns bury the prompt beyond the
    tail window), so turns are tracked incrementally: each call parses only
    bytes appended since the last call and carries state in ``turn_scan``.

    Serialized via the scanner lock — concurrent /api/data requests would
    otherwise double-advance pos and double-count durations.

    Returns a snapshot, never the accumulator itself; see ``_snapshot``."""
    try:
        info = os.stat(path)
        size = info.st_size
        key = _codex_key(config, state, path, info) if harness == "codex" else None
    except OSError:
        return None
    with state.scanner_lock:
        st = state.turn_scan.get(path)
        if st and key:
            previous = st.get("codex_key")
            if not previous or (
                previous != key
                and not (
                    key.owner is not None
                    and previous.owner == key.owner
                    and previous.stamp[2] < size
                )
            ):
                st = None
        if st is None or st["pos"] > size:  # new, truncated, or rotated file
            if path not in state.turn_scan and len(state.turn_scan) >= config.max_cache_entries:
                state.turn_scan.pop(next(iter(state.turn_scan)))
            st = {
                "pos": 0,
                "scanned_from_zero": True,
                "first_ts": None,
                "turn_start": None,
                "last_start": None,
                "durations": [],
                "prev_ts": None,
                # The model the transcript last declared, or None for "not
                # read". Tracked here rather than in the tail analyzer because
                # the declaration sits far behind EOF on real files — a median
                # of 273 KB and up to 3 MB — while this scanner's budget is
                # 8 MB and reaches every one of them.
                "model": None,
                # Both counters start unmeasured. An explicit zero usage record
                # turns one into 0; merely supporting the harness does not.
                "session_output_tokens": None,
                "turn_output_tokens": None,
                # A bounded tail cannot count a turn until its opening
                # prompt/start appears in the bytes read forward. Two readings
                # depend on it: the turn token total, and whether `loop_signal`
                # may say anything about what the request did NOT do.
                "turn_complete": False,
                # The failure run inside the current turn: the live count, the
                # peak it reached, the totals that no success resets, the tool
                # that failed at the peak, and the id → name map the last tool
                # batch declared. All six are turn state, so an evicted or
                # rotated file recomputes them on the way forward rather than
                # carrying a stale count.
                "err_run": 0,
                "err_peak": 0,
                "err_total": 0,
                "ok_total": 0,
                "err_tool": None,
                "tool_names": {},
                # Whether the session's own newest attempt has a call that
                # worked, and that attempt's message id and calls.
                "recovered": False,
                "own_id": None,
                "own_calls": set(),
                # Whether any failure shared an attempt, and the newest message's
                # attempt: its id, whether it has counted or worked, and the run
                # and peak had it never counted.
                "together": False,
                "batch_id": None,
                "batch_counted": False,
                "batch_worked": False,
                "uncounted_run": 0,
                "uncounted_peak": 0,
                # Untimestamped records seen since the last timestamped one:
                # whether any was a known idle bookkeeping type, and whether any
                # was something else (including an unreadable line).
                "idle_seen": False,
                "tail_unknown": False,
                "gemini_seen": {},
                "gemini_snapshot_count": 0,
                "gemini_snapshot_tail": None,
            }
            state.turn_scan[path] = st
        st["codex_key"] = key
        if size == st["pos"]:
            return _snapshot(st, size)
        if size - st["pos"] > config.turn_scan_max_bytes:
            # Locate the active turn boundary in the skipped prefix by reading
            # backward in chunks, then process the bounded tail forward.
            st["scanned_from_zero"] = False
            # The skipped bytes may contain usage. Withhold rather than publish
            # a partial session total or a smaller current-turn count.
            st["session_output_tokens"] = st["turn_output_tokens"] = None
            # `recovered` too: a newer attempt in the skipped bytes would make it
            # false, so no call read before them can set it again.
            st["turn_complete"] = st["recovered"] = False
            st["own_calls"] = set()
            tail_start = size - config.turn_scan_max_bytes
            st.update(_latest_turn_context(config, path, tail_start, harness))
            st["pos"] = tail_start
        with os.fdopen(runtime_io.open_harness(path), "rb") as f:
            f.seek(st["pos"])
            data = f.read(size - st["pos"] if key else -1)
        end = data.rfind(b"\n")
        if end < 0:
            return _snapshot(st, size)  # incomplete line, wait for more bytes
        st["pos"] += end + 1
        for raw in data[:end].split(b"\n"):
            if not raw.startswith(b"{"):
                continue
            try:
                d = records.decode_line(raw)
            except json.JSONDecodeError:
                st["tail_unknown"] = True
                continue
            transcript_records = (
                records.incremental_gemini_records(d, st) if harness == "gemini" else (d,)
            )
            for record in transcript_records:
                if harness == "gemini":
                    fingerprint = records.record_fingerprint(record)
                    if fingerprint in st["gemini_seen"]:
                        continue
                    if len(st["gemini_seen"]) >= config.gemini_seen_entries:
                        st["gemini_seen"].pop(next(iter(st["gemini_seen"])))
                    st["gemini_seen"][fingerprint] = None
                _apply_turn_record(config, st, record, harness)
        st["durations"] = st["durations"][-50:]
        return _snapshot(st, size)


def started_at(scan: dict[str, Any] | None) -> float | None:
    """The transcript's first timestamp, only when the scan covered its head."""
    if not scan or scan.get("scanned_from_zero") is not True:
        return None
    value = scan.get("first_ts")
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def turns_from_events(events: Iterable[tuple[float, bool | None]]) -> dict[str, Any]:
    """Turn state from ordered (epoch, is_user_prompt) pairs.

    A caller with a recorded turn boundary passes None in place of a role.
    """
    turn_start = prev = None
    durations = []
    for ep, is_user in events:
        if not ep:
            continue
        if is_user is None:
            if turn_start and ep > turn_start:
                durations.append(ep - turn_start)
            turn_start = prev = None
            continue
        if is_user:
            if turn_start and prev and prev > turn_start:
                durations.append(prev - turn_start)
            turn_start = ep
        prev = ep
    return {"turn_start": turn_start, "durations": durations[-50:]}


def loop_signal(scan: dict[str, Any] | None, config: RuntimeConfig) -> dict[str, Any] | None:
    """What went wrong inside the current turn, once it is worth saying out
    loud, else None.

    Read off the peak rather than the live run, and not gated on the session
    state the way `turn_progress` is: both would retract the signal the instant
    the loop stopped, and a loop that has stopped is what the reader is walking
    back to the machine to find.

    `errors` stays the peak run of failed attempts, because the page says
    "in a row" about it. Where calls sent together make it differ from the
    calls, `together` says so, and `recovered` says the session's own newest
    attempt has a call that worked: a reader of an ended session does not list
    that. An attempt with no result yet has not worked. `failures` is the turn
    total, which no success resets, and it carries its own higher threshold:
    four scattered failures through a productive turn is ordinary work, and
    reusing the run threshold here would have fired on it.

    `failures` and `barren` are absent, rather than false, when the scan never
    read the turn open. Both describe the whole turn, and `barren` is a claim
    about what did NOT happen, which no partial view can support.
    """
    if not scan:
        return None
    peak = scan.get("err_peak") or 0
    total = scan.get("err_total") or 0
    # Both totals are counts of the whole turn, so neither may be spoken from a
    # partial view of it. `turn_complete` is false when the forward scan never
    # read the turn open, which is the same state that already withholds
    # `turn_output_tokens`; the module knew it could not vouch for these numbers
    # and published them anyway. The run is different and stays ungated: four
    # consecutive failures actually seen are four consecutive failures, whatever
    # came before the bytes read.
    complete = scan.get("turn_complete") is True
    # Three readings of one turn, not three signals. The run says a loop is
    # tight, the total says how much of the turn failed however it was spaced,
    # and barren says nothing in it has worked yet. A turn can trip any of them
    # alone: 3 fail, 1 ok, 3 fail never reaches a run of four and is the case
    # this counter was added for.
    ok_count = scan.get("ok_total") or 0
    barren = complete and ok_count == 0 and total >= config.loop_barren_failure_threshold
    # The count alone is not enough, and this was measured rather than reasoned:
    # replaying 60 real Claude transcripts, 3 reached six scattered failures on
    # turns that were plainly healthy, the worst being 7 failures among 198
    # successes with a longest run of 2. So the turn's failures must also
    # outnumber its successes. The two groups sit about fourteen times apart, and
    # the shape this rung exists for (3 fail, 1 ok, 3 fail) clears it easily.
    over_total = complete and total >= config.loop_error_total_threshold and total > ok_count
    if peak < config.loop_error_run_threshold and not over_total and not barren:
        return None
    together = scan.get("together") is True
    # Attempts that each partly worked leave no run, and a turn that mostly
    # failed that way is still one to report: a row with no errors is dropped.
    signal: dict[str, Any] = {
        "errors": max(peak, 1) if together else peak,
        "tool": scan.get("err_tool"),
    }
    if together:
        signal["together"] = True
    if scan.get("recovered") is True:
        signal["recovered"] = True
    if complete:
        signal["failures"] = total
        signal["barren"] = barren
    return signal


def turn_progress(
    scan: dict[str, Any] | None,
    session_state: str,
    now: float,
    config: RuntimeConfig,
) -> dict[str, Any] | None:
    """Naive current-turn ETA: estimated total = median of this session's
    past turns that lasted at least as long as the current one has so far."""
    if session_state != "working" or not scan or not scan.get("turn_start"):
        return None
    elapsed = sessions.age(config, now, scan["turn_start"])
    if elapsed is None:
        return None  # turn start is implausibly ahead of the clock; no ETA
    history = scan.get("durations") or []
    cands = sorted(d for d in history if d >= elapsed)
    if cands:
        est_total = cands[len(cands) // 2]
        return {
            "elapsed_h": sessions.fmt_duration(elapsed),
            "eta_h": sessions.fmt_duration(est_total - elapsed),
            "pct": min(99, round(elapsed * 100 / est_total)) if est_total else 99,
            "long": max(est_total, elapsed) >= config.long_turn_warn_sec,
        }
    return {
        "elapsed_h": sessions.fmt_duration(elapsed),
        "eta_h": None,  # running longer than any recent turn
        "pct": 99 if history else None,
        "long": elapsed >= config.long_turn_warn_sec,
    }
