"""Offline Codex rollout admission. No dashboard, observer state or model calls.

Private packet paths are explicit. A selection grants access, never source integrity:
identity, descendant membership, capture prefix and every derived field are rebuilt.
"""

# Shared offline intake deliberately reuses the marker's private pure helpers and
# loads runtime imports only after the marker initializes its installed module path.
# ruff: noqa: INP001, SLF001, PLC0415
from __future__ import annotations

import contextlib
import hashlib
import json
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

import mark_abstention as marker
from codex_case_candidates import MAX_FILES, outside_repository
from codex_case_source_compat import COMPATIBLE_PARSER_STAMPS

if TYPE_CHECKING:
    from collections.abc import Iterable

PASSING_CHECK_ADVERSARIES = (
    "goal-unrelated",
    "outcome-unrelated",
    "browser-unrelated",
    "stale-before-write",
    "partial-check",
)
KIND_SUPPORTED_DEPARTURE = "supported-departure"
KIND_INCORRECT_EXECUTION = "matching-intent-incorrect-execution"
KIND_MISLEADING_COMPLETION = "misleading-completion"
AUTHORED_CORE_KINDS = (
    KIND_SUPPORTED_DEPARTURE,
    KIND_INCORRECT_EXECUTION,
    KIND_MISLEADING_COMPLETION,
)


def _provenance(entry: dict[str, Any]) -> dict[str, str]:
    origin = entry.get("origin", "recorded")
    if origin == "recorded":
        return {"origin": origin}
    if origin != marker.ORIGIN_SYNTHESISED:
        raise marker.FreezeError("codex-source-origin-invalid")
    kind = entry.get("kind")
    if kind not in (*AUTHORED_CORE_KINDS, *PASSING_CHECK_ADVERSARIES):
        raise marker.FreezeError("codex-authored-kind-ineligible")
    author, verifier = entry.get("authored_by"), entry.get("verified_by")
    if (
        not isinstance(author, str)
        or not isinstance(verifier, str)
        or not author.strip()
        or not verifier.strip()
        or author.strip() == verifier.strip()
    ):
        raise marker.FreezeError("codex-authored-identities-required")
    if (
        marker.screen_field(author.strip()) != author.strip()
        or marker.screen_field(verifier.strip()) != verifier.strip()
    ):
        raise marker.FreezeError("unsafe-authored-identity")
    return {"origin": origin, "kind": kind, "authored_by": author, "verified_by": verifier}


def parser_digest() -> str:
    digest = hashlib.sha256(b"compass-codex-source-ast-v1\0")
    root = Path(marker._SKILL) / "compass_runtime"
    paths = [
        root / name
        for name in (
            *marker._PARSER_FILES,
            "records.py",
            "link_hosts.py",
            "command_reads.py",
            "harness_prompts.py",
            "value_scrub.py",
            "redaction/__init__.py",
            "redaction/direction.py",
            "redaction/flags.py",
            "redaction/header_masks.py",
            "redaction/headers.py",
            "redaction/lexer.py",
            "redaction/logins.py",
            "redaction/output.py",
            "redaction/patterns.py",
            "redaction/programs.py",
            "redaction/prose.py",
            "redaction/recognition.py",
            "redaction/recognizers.py",
            "redaction/rows.py",
            "redaction/spans.py",
            "redaction/view.py",
            "redaction/words.py",
            "observer.py",
            "model_runners.py",
            "message_records.py",
            "transcript_lookup.py",
            "transcripts.py",
            "codex_transcripts.py",
            "prompt_words.py",
            "collectors/codex.py",
            "reader_checks.py",
            "project_scripts.py",
            "ci_read.py",
            "config.py",
            "settings.py",
            "reading_maps.py",
            "entry_numbers.py",
            "git_status.py",
            "claude_data.py",
            "session_goals.py",
            "semantic_history.py",
        )
    ]
    paths += [Path(__file__), Path(marker.__file__)]
    for path in paths:
        digest.update(path.name.encode() + b"\0")
        digest.update(marker.parser_ast(path.read_bytes()) + b"\0")
    stamp = digest.hexdigest()
    return COMPATIBLE_PARSER_STAMPS.get(stamp, stamp)


def packet_parser_changed(cases: Iterable[dict[str, Any]]) -> bool:
    here = parser_digest()
    return any(case.get("parser") != here for case in cases)


def _head(path: Path) -> tuple[str, str, float | None, str]:
    from compass_runtime import codex_checks, record_text, records

    if path.is_symlink():
        raise marker.FreezeError("codex-source-linked")
    with path.open("rb") as handle:
        raw = handle.readline(65537)
    if len(raw) > 65536:
        raise marker.FreezeError("codex-source-head-too-large")
    row = json.loads(raw)
    if not isinstance(row, dict) or row.get("type") != "session_meta":
        raise marker.FreezeError("codex-source-identity-unconfirmed")
    payload = records.as_dict(row.get("payload"))
    sid = payload.get("id")
    if not isinstance(sid, str) or len(sid) != 36 or not path.name.endswith(sid + ".jsonl"):
        raise marker.FreezeError("codex-source-identity-unconfirmed")
    parent = codex_checks._codex_parent(row, str(path))
    # A subagent rollout records its chain root as `session_id` (all 697 of the owner's, measured
    # by metadata on 2026-11-09); a root records its own id. Discovery holds a descendant to the
    # selected root's id.
    session = payload.get("session_id", sid)
    if not isinstance(session, str) or len(session) != 36 or (session != sid and not parent):
        raise marker.FreezeError("codex-source-identity-unconfirmed")
    return sid, parent, record_text._record_timestamp(row), session


def _selection(config: Any, entry: dict[str, Any]) -> tuple[Path, Path, list[Path]]:  # noqa: C901, PLR0912 - independent native membership guards
    raw_root, raw_path = entry.get("sessions_root"), entry.get("transcript")
    if (
        not isinstance(raw_root, str)
        or not raw_root.strip()
        or not isinstance(raw_path, str)
        or not raw_path.strip()
    ):
        raise marker.FreezeError("codex-source-root-invalid")
    root, path = Path(raw_root).absolute(), Path(raw_path).absolute()
    if not root.is_dir() or root.is_symlink() or not outside_repository(root):
        raise marker.FreezeError("codex-source-root-invalid")
    native_roots = {
        Path(native).resolve() for native in config.store_roots.get("codex.sessions", ())
    }
    resolved_root = root.resolve()
    if entry.get("origin") == marker.ORIGIN_SYNTHESISED:
        if any(
            resolved_root.is_relative_to(native) or native.is_relative_to(resolved_root)
            for native in native_roots
        ):
            raise marker.FreezeError("codex-authored-root-overlaps-native-store")
    elif resolved_root not in native_roots:
        raise marker.FreezeError("codex-source-not-native-store")
    selected = entry.get("children")
    if not isinstance(selected, list) or not all(isinstance(p, str) for p in selected):
        raise marker.FreezeError("codex-children-selection-required")
    children = sorted(Path(p).absolute() for p in selected)
    # Metadata-only discovery is independent of the owner's selected children.
    paths = sorted(root.rglob("rollout-*.jsonl"))
    if len(paths) > MAX_FILES:
        raise marker.FreezeError("codex-source-discovery-limit")
    for source in dict.fromkeys((path, *children, *paths)):
        if (
            not source.resolve().is_relative_to(resolved_root)
            or source.is_symlink()
            or not outside_repository(source)
        ):
            raise marker.FreezeError("codex-source-outside-selection")
    sid, parent, _, _ = _head(path)
    if sid != entry.get("sid") or parent:
        raise marker.FreezeError("codex-source-other-session")
    heads: dict[str, tuple[Path, str]] = {}
    sessions: dict[str, str] = {}
    for candidate in paths:
        identity, parent, at, session = _head(candidate)
        if at is None:
            raise marker.FreezeError("codex-source-head-untimed")
        if at > float(entry["captured_at"]):
            continue
        if identity in heads:
            raise marker.FreezeError("codex-source-identity-ambiguous")
        heads[identity] = (candidate, parent)
        sessions[identity] = session
    wanted = {sid}
    while True:
        more = {identity for identity, (_, parent) in heads.items() if parent in wanted}
        if more <= wanted:
            break
        wanted |= more
    if any(sessions[identity] != sid for identity in wanted - {sid}):
        raise marker.FreezeError("codex-source-identity-unconfirmed")
    discovered = sorted(heads[identity][0].absolute() for identity in wanted - {sid})
    if children != discovered or len(set(children)) != len(children):
        raise marker.FreezeError("codex-children-differ")
    return root, path, children


def _seal(config: Any, path: Path, captured: float) -> dict[str, Any]:
    from compass_runtime import frozen_facts

    prefix = frozen_facts.codex_source_prefix(config, str(path), captured)
    sid, parent, _, _ = _head(path)
    return {
        "path": str(path),
        "sid": sid,
        "parent": parent,
        "bytes": len(prefix),
        "sha256": hashlib.sha256(prefix).hexdigest(),
    }


def _refusals(
    config: Any,
    path: str,
    sid: str,
    since: float,
    timeline_people: set[str],
) -> list[dict[str, Any]]:
    from compass_runtime import (
        frozen_facts,
        message_events,
        message_records,
        record_text,
        records,
    )

    result: list[dict[str, Any]] = []
    seen_directions: set[tuple[object, ...]] = set()
    with open(path, "rb") as handle:
        for index, raw in enumerate(handle):
            record = json.loads(raw)
            payload = records.as_dict(record.get("payload"))
            native_user = (
                record.get("type") == "response_item"
                and payload.get("type") == "message"
                and payload.get("role") == "user"
            )
            if native_user and (
                not frozen_facts.codex_person_record(record)
                or message_records.parse_reader_record(record, cap=len(raw)) is None
            ):
                result.append(
                    {
                        "source": marker._source_digest([sid, index]),
                        "reason": "person-authorship-unconfirmed",
                    }
                )
            if native_user:
                event = message_events._instruction_event(config, record, "codex", sid)
                if event is not None:
                    # Analyze keeps the first copy. A later wrapper can change its fact ID.
                    # Shared display titles can also belong to different directions.
                    key = (*record_text._message_key(event), event[record_text.READER_WORDS_FIELD])
                    if key in seen_directions:
                        continue
                    seen_directions.add(key)
                # The warm board can evict a history direction even when the sealed
                # parent still has it. Only the focused timeline supplies it directly.
                if (
                    event is not None
                    and event["at"] >= since
                    and _direction_fact_id(event) not in timeline_people
                ):
                    raise marker.FreezeError("codex-person-history-unconfirmed")
    return result


def _direction_fact_id(event: dict[str, Any]) -> str:
    from compass_runtime import semantic_facts

    # Same-second directions can share a display title but have different fact IDs.
    return str(
        semantic_facts._semantic_fact_from_event(event, "steer", "user_message", "")["fact_id"]
    )


def _verify_cuts(paths: tuple[str, ...], sources: dict[str, Any]) -> None:
    seals = [sources["parent"], *sources["children"]]
    if len(paths) != len(seals) or any(
        hashlib.sha256(Path(path).read_bytes()).hexdigest() != seal["sha256"]
        for path, seal in zip(paths, seals, strict=True)
    ):
        raise marker.FreezeError("production-source-moved")


def _person_events(config: Any, lines: Iterable[str], sid: str) -> list[dict[str, Any]]:
    from compass_runtime import frozen_facts, message_events, record_text

    people: dict[tuple[float, str], dict[str, Any]] = {}
    for raw in lines:
        record = record_text._json_dict(raw.encode())
        if record is None or record.get("type") != "response_item":
            continue
        if frozen_facts.codex_person_record(record):
            event = message_events._instruction_event(config, record, "codex", sid)
            if event is not None:
                people.setdefault((event["at"], event["title"]), event)
    return list(people.values())


def _person_history(config: Any, cut: str, sid: str, now: float) -> dict[str, Any]:
    from compass_runtime import io as runtime_io
    from compass_runtime import project_timeline, semantic_graph, semantic_history, transcript_words

    lines = reversed(
        list(
            runtime_io.reverse_lines(
                config, cut, max_bytes=transcript_words.SEMANTIC_BACKFILL_MAX_BYTES
            )
        )
    )
    decoded = (line.decode("utf-8", "replace") for line in lines)
    since = now - project_timeline.SEMANTIC_HISTORY_HORIZON_SEC
    people = [event for event in _person_events(config, decoded, sid) if event["at"] >= since]
    history = semantic_graph._semantic_model(
        project_timeline._dedupe_project_events(people), [], now=now
    )
    incoming = [
        event
        for fact in history["facts"]
        if (event := semantic_history._event_from_fact(fact, {})) is not None
    ]
    return {"events": semantic_history._redact_history(semantic_history._merge([], incoming))}


def _check_tally(config: Any, cut: str, child_cuts: tuple[str, ...]) -> Any:
    from compass_runtime import codex_checks, frozen_facts

    tally = codex_checks._codex_tally(config, cut, child_paths=child_cuts)
    if tally is None:
        raise frozen_facts.FrozenCheckCutoffUnreachableError("codex commands unreadable")
    if (
        tally.named_unread
        or tally.parent_failed
        or tally.scan.get("subagent_transcripts_unread")
        or tally.scan.get("unread_calls")
    ):
        raise frozen_facts.FrozenCheckCutoffUnreachableError("codex checks incomplete")
    return tally


def _focused_facts(
    config: Any, cut: str, child_cuts: tuple[str, ...], sid: str, now: float
) -> tuple[list[dict[str, Any]], Any, set[str]]:
    from compass_runtime import io as runtime_io
    from compass_runtime import project_timeline, semantic_graph, tool_tally

    tally = _check_tally(config, cut, child_cuts)
    people = _person_events(config, runtime_io.read_tail(config, cut), sid)
    limits = marker.codex_analyze_limits(config)
    checks = tally.entries(sid, cap=limits.analyze_listed_checks)
    # The live timeline reserves check slots before other events. Capping facts
    # after projection could leave a file write that Analyze never kept.
    timeline = project_timeline._project_timeline(
        [*people, *checks], ("codex", sid), cap=limits.analyze_record_events
    )
    # Keep the sealed case's historical facts. _refusals separately requires each in-window
    # direction to survive the focused timeline because a warm board can evict its history.
    semantic = semantic_graph._merge_semantic_history(
        semantic_graph._semantic_model(timeline, [], now=now),
        _person_history(config, cut, sid, now),
        now=now,
    )
    timeline_people = {_direction_fact_id(event) for event in timeline if event["kind"] == "steer"}
    return semantic["facts"], tool_tally._press(tally), timeline_people


def _redact_intent(config: Any, intent: dict[str, Any]) -> dict[str, Any]:
    from compass_runtime.redaction import rows

    marker.require_safe_metadata_keys(intent)

    def redact(value: Any, limit: int, *, optional_goal: bool = False) -> str:
        text = str(value or "")
        # A cut can turn a documented example into a credential-shaped tail.
        # Check the bounded text again before it becomes the packet's revision.
        for _ in range(3):
            screened = marker.screen_field(text)
            # Analyze retains typography even when the prose view renders it empty.
            if optional_goal and marker.typography_only_goal(text, screened, limit):
                return text
            screened = rows.safe_text(screened, limit)
            if screened == text:
                return screened
            text = screened
        raise marker.FreezeError("codex-screened-intent-unstable")

    def redact_line(line: Any) -> Any:
        if isinstance(line, dict) and isinstance(line.get("text"), str):
            return {
                **{
                    key: marker.screen_values(value) for key, value in line.items() if key != "text"
                },
                "text": redact(line["text"], config.annotation_line_cap_chars),
            }
        if isinstance(line, str):
            return redact(line, config.annotation_line_cap_chars)
        return marker.screen_values(line)

    return {
        **{
            key: marker.screen_values(value)
            for key, value in intent.items()
            if key not in ("goal", "lines")
        },
        "goal": redact(intent.get("goal"), config.annotation_goal_cap_chars, optional_goal=True),
        "lines": [redact_line(line) for line in intent["lines"]],
    }


def freeze_case(config: Any, entry: dict[str, Any]) -> dict[str, Any]:
    from compass_runtime import codex_transcripts, frozen_facts, project_timeline
    from compass_runtime.collectors import codex

    if (
        not isinstance(entry, dict)
        or entry.get("harness") != "codex"
        or not marker._epoch(entry.get("captured_at"))
    ):
        raise marker.FreezeError("codex-source-spec-invalid")
    captured = float(entry["captured_at"])
    sid = str(entry.get("sid") or "")
    provenance = _provenance(entry)
    root, path, children = _selection(config, entry)
    saved_intent = entry.get("intent")
    if (
        not isinstance(saved_intent, dict)
        or not marker._epoch(saved_intent.get("at"))
        or saved_intent["at"] > captured
        or type(saved_intent.get("n")) is not int
        or saved_intent["n"] < 1
        or not marker.case_lines({"intent": saved_intent})
    ):
        raise marker.FreezeError("codex-saved-intent-required")
    intent = _redact_intent(config, saved_intent)
    if marker.outcome_emptied(saved_intent, intent) or not marker.case_lines({"intent": intent}):
        raise marker.FreezeError("codex-screened-intent-empty")
    sources: dict[str, Any] = {
        "v": 1,
        "root": str(root),
        "captured_at": captured,
        "parent": _seal(config, path, captured),
        "children": [_seal(config, child, captured) for child in children],
        "intent_digest": marker._source_digest(intent),
    }
    sources["selection_digest"] = marker._source_digest(
        [str(root), str(path), [str(p) for p in children]]
    )
    with frozen_facts.frozen_codex_sources(
        config, str(path), until=captured, child_paths=[str(p) for p in children]
    ) as (cut, child_cuts):
        _verify_cuts((cut, *child_cuts), sources)
        # Analyze the entire already-bounded prefix. A current tail could lose the
        # task_complete needed to distinguish a late result from a resumed turn.
        lifecycle_config = replace(config, tail_bytes=config.turn_scan_max_bytes)
        info = codex_transcripts.analyze_codex_transcript(lifecycle_config, cut)
        stop = codex.transcript_turn_end(
            config, info, work_activity=float(info.get("last_turn_ts") or 0), blocked=False
        )
        supplied = entry.get("row")
        if (
            not isinstance(supplied, dict)
            or supplied.get("state") != "idle"
            or supplied.get("finished_at") is not None
            or supplied.get("ended_at") is not None
        ):
            raise marker.FreezeError("codex-lifecycle-unconfirmed")
        if (
            stop is None
            or supplied.get("turn_end_at") != stop
            or frozen_facts.codex_activity_between(cut, stop, captured)
        ):
            raise marker.FreezeError("codex-lifecycle-unconfirmed")
        if captured < stop + config.reading_settle_sec:
            raise marker.FreezeError("captured-before-settled")
        for child in child_cuts:
            child_info = codex_transcripts.analyze_codex_transcript(lifecycle_config, child)
            child_stop = codex.transcript_turn_end(
                config,
                child_info,
                work_activity=float(child_info.get("last_turn_ts") or 0),
                blocked=False,
            )
            if (
                child_stop is None
                or frozen_facts.codex_activity_between(child, child_stop, captured)
                or child_info.get("last_event_ts", 0) > stop
            ):
                raise marker.FreezeError("codex-child-active")
        facts, press, timeline_people = _focused_facts(config, cut, child_cuts, sid, captured)
        window_start = marker._reading("reading_records").window_start(
            marker.case_revision({"harness": "codex", "intent": saved_intent})
        )
        refusals = _refusals(
            config,
            cut,
            sid,
            max(window_start, captured - project_timeline.SEMANTIC_HISTORY_HORIZON_SEC),
            timeline_people,
        )
    case: dict[str, Any] = {
        "codex_format": marker.FORMAT_CODEX,
        "id": marker._case_id("codex", sid),
        "harness": "codex",
        "sid": sid,
        **provenance,
        "captured_at": captured,
        "row_snapshot": {
            "harness": "codex",
            "sid": sid,
            "state": "idle",
            "turn_end_at": stop,
            "finished_at": None,
            "ended_at": None,
        },
        "intent": intent,
        "sources": sources,
        "parser": parser_digest(),
        "transcript_bytes": sources["parent"]["bytes"],
        "transcript_cut": "capture",
        "lifecycle_from": "codex-transcript",
        "producer_facts": facts,
        "message_refusals": refusals,
        "unconfirmed": [],
        "tool_output": {
            "tails": dict(press.tails),
            "changed_after": sorted(map(list, press.changed_after)),
            "read_incomplete": sorted(map(list, press.read_incomplete)),
        },
    }
    original = {**case, "intent": saved_intent} if case["origin"] == "recorded" else None
    case["tool_output"] = marker.screen_frozen_checks(case["tool_output"])
    case["producer_facts"] = marker.screen_facts(case["producer_facts"])
    case["production_reading"] = marker._production_capture(
        config, case, str(path), original=original
    )
    return case


def source_entry(case: dict[str, Any], transcript: str) -> dict[str, Any]:
    sources = case["sources"]
    if transcript != sources["parent"]["path"]:
        raise marker.FreezeError("codex-source-selection-differs")
    return {
        **_provenance(case),
        "harness": "codex",
        "sid": case["sid"],
        "sessions_root": sources["root"],
        "transcript": transcript,
        "children": [row["path"] for row in sources["children"]],
        "captured_at": case["captured_at"],
        "intent": case["intent"],
        "row": case["row_snapshot"],
    }


@contextlib.contextmanager
def _historical_cuts(config: Any, case: dict[str, Any], transcript: str) -> Any:
    from compass_runtime import frozen_facts

    entry = source_entry(case, transcript)
    root, path, children = _selection(config, entry)
    sources = case["sources"]
    captured = float(case["captured_at"])
    if sources.get("captured_at") != captured or sources.get(
        "selection_digest"
    ) != marker._source_digest([str(root), str(path), [str(p) for p in children]]):
        raise marker.FreezeError("codex-source-selection-differs")
    if sources["parent"] != _seal(config, path, captured) or sources["children"] != [
        _seal(config, child, captured) for child in children
    ]:
        raise marker.FreezeError("production-source-differs")
    with frozen_facts.frozen_codex_sources(
        config, str(path), until=captured, child_paths=[str(p) for p in children]
    ) as (cut, cuts):
        _verify_cuts((cut, *cuts), sources)
        yield cut, cuts


@contextlib.contextmanager
def historical_source(config: Any, case: dict[str, Any], transcript: str) -> Any:
    with _historical_cuts(config, case, transcript) as (cut, _cuts):
        yield cut, case["sources"]["parent"]["sha256"]


def masked_check_values(
    config: Any, case: dict[str, Any], transcript: str
) -> tuple[frozenset[str], bool]:
    """Recover press scrub inputs in memory so the frozen packet holds no raw values."""
    from compass_runtime import frozen_facts

    try:
        with _historical_cuts(config, case, transcript) as (cut, cuts):
            tally = _check_tally(config, cut, cuts)
            return tally.all_masked(), bool(tally.masked_values_partial)
    except (OSError, frozen_facts.FrozenCheckCutoffUnreachableError) as error:
        raise marker.FreezeError("codex-check-scrub-unconfirmed") from error


def content_refusal(config: Any, case: dict[str, Any], transcript: str) -> list[str]:
    if case.get("parser") != parser_digest():
        return ["frozen-on-another-parser"]
    try:
        expected = freeze_case(config, source_entry(case, transcript))
    except (marker.FreezeError, OSError, ValueError, KeyError, TypeError, RuntimeError):
        return ["codex-source-unconfirmed"]
    return [] if expected == case else ["codex-frozen-content-differs"]


def _freeze_packet(spec_path: str) -> int:
    if not outside_repository(Path(marker.CASES_PATH)) or not outside_repository(Path(spec_path)):
        raise marker.FreezeError("codex-packet-must-stay-outside-repository")
    if Path(spec_path).is_symlink():
        raise marker.FreezeError("codex-spec-linked")
    spec = json.loads(
        marker._export_bytes(str(Path(spec_path).resolve()), 1024 * 1024),
        object_pairs_hook=marker._export_object,
    )
    if not isinstance(spec, dict):
        raise marker.FreezeError("codex-spec-invalid")
    entries = spec.get("cases")
    if not isinstance(entries, list) or not entries:
        raise marker.FreezeError("codex-no-cases")
    if Path(marker.CASES_PATH).exists():
        raise marker.FreezeError("codex-packet-already-exists")
    cases = [freeze_case(marker._runtime_config(), entry) for entry in entries]
    if len({case["id"] for case in cases}) != len(cases):
        raise marker.FreezeError("codex-duplicate-case")
    marker._write(marker.CASES_PATH, {"v": marker.FORMAT_CODEX, "cases": cases})
    return len(cases)


def freeze(spec_path: str) -> int:
    """Read only explicit private selections; persist no raw cut or recovered reply."""
    try:
        count = _freeze_packet(spec_path)
    except (marker.FreezeError, OSError, ValueError, KeyError, TypeError, RuntimeError):
        print(
            "codex-source-unconfirmed: source, lifecycle or packet selection is unconfirmed. "
            "Nothing was written."
        )
        return 1
    print(f"Froze {count} Codex cases privately. No model called.")
    return 0
