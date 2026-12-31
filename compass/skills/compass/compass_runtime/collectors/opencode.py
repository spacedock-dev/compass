"""OpenCode collection from its read-only SQLite store.

Kilo Code keeps OpenCode's 1.x layout, so `collectors/kilo.py` reads its store
through `collect_databases`, naming its own `Product`.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from compass_runtime import harness_prompts, records, sessions, store_coverage, turns
from compass_runtime import io as runtime_io
from compass_runtime.redaction import rows as redaction_rows

if TYPE_CHECKING:
    from collections.abc import Callable

    from compass_runtime.config import RuntimeConfig
    from compass_runtime.sessions import Session
    from compass_runtime.state import RuntimeState

_DB_GLOB = ("opencode*.db",)


@dataclass(frozen=True)
class Product:
    """Which tool's store is being read, as its rows and warnings name it."""

    key: str
    name: str
    check: str


OPENCODE = Product("opencode", "OpenCode", "check_opencode")


@dataclass(frozen=True)
class Wait:
    """A request a store shows as open, on the top-level session that must answer it."""

    state: str
    since: float
    detail: str  # fixed words: a row never carries what was asked
    helper: str | None  # the waiting helper, or None for the session's own request


# (connection, config, now, activity window in seconds, (row, updated) pairs) ->
# the wait on each top-level session, and the ones whose history went unread.
type WaitReader = Callable[
    [Any, "RuntimeConfig", float, float, list[tuple[Any, float]]],
    tuple[dict[str, Wait], set[str]],
]

# The `session` selects, widest first. Each one down is a column the widest read
# wants and an older store may not have, filled in so every caller
# indexes the same row shape. Keep the 1.x reads first for stores with those tables.
_SESSION_COLUMNS = (
    "SELECT id, ifnull(parent_id, '') AS parent_id, directory, title, time_updated, "
    "time_updated IS NULL AS updated_is_null, "
)
_SESSION_WITHOUT_ARCHIVE = (
    f"{_SESSION_COLUMNS}0 AS time_archived, NULL AS model, "
    "0 AS v2, NULL AS time_busy, NULL AS time_idle FROM session"
)
_SESSION_SELECTS: tuple[str, ...] = (
    (
        f"{_SESSION_COLUMNS}ifnull(time_archived, 0) AS time_archived, model, "
        "0 AS v2, NULL AS time_busy, NULL AS time_idle FROM session"
    ),
    (
        f"{_SESSION_COLUMNS}ifnull(time_archived, 0) AS time_archived, "
        "NULL AS model, 0 AS v2, NULL AS time_busy, NULL AS time_idle FROM session"
    ),
    _SESSION_WITHOUT_ARCHIVE,
    (
        f"{_SESSION_COLUMNS}ifnull(time_archived, 0) AS time_archived, "
        "model, 1 AS v2, time_busy, time_idle FROM session_v2"
    ),
)


def _session_text(raw: bytes) -> str | None:
    # Replacement characters could merge unrelated session IDs. The selects
    # distinguish real NULLs from decoding failures for parent links,
    # archive markers and 1.x activity times.
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _json(raw: Any) -> dict[str, Any]:
    try:
        return records.as_dict(json.loads(raw or "{}"))
    except (ValueError, TypeError):
        return {}


def history_data(raw: Any, gaps: set[str]) -> dict[str, Any]:
    try:
        return _json(raw)
    except RecursionError:
        gaps.add(sessions.UNREAD_HISTORY)
        return {}


def _model_name(identifier: Any) -> str | None:
    if not isinstance(identifier, str) or not identifier.strip():
        return None
    return redaction_rows.safe_text(identifier, sessions.MODEL_CAP_CHARS).strip() or None


def _session_model(raw: Any) -> str | None:
    """The model on a `session` or `session_v2` row.

    Measured on a real 1.18.20 store:
    `{"id": "...", "providerID": "...", "variant": "default"}`, the shape its
    own `Session.setAgentModel` writes. OpenCode 2.4.6 uses the same `id`.
    A bare string is accepted too, since
    the column is untyped text and an older build's spelling is not measured
    here.
    """
    if not isinstance(raw, str) or not raw:
        return None
    if not raw.lstrip().startswith(("{", "[")):
        return _model_name(raw)
    try:
        return _model_name(_json(raw).get("id"))
    except RecursionError:
        return None


def discover(config: RuntimeConfig, _state: RuntimeState) -> bool:
    """Whether an OpenCode database is present and readable at all.

    False without sqlite3: reporting the harness as discovered when it can
    never be opened would show it as present but permanently empty.
    """
    return store_coverage.discover_sqlite_store(config, "opencode.data", *_DB_GLOB)


def _incomplete_listing(product: Product) -> None:
    store_coverage.report_unread_store(
        f"Compass can't list all {product.name} sessions. Check your sessions in {product.name}.",
        next_step=product.check,
    )


def _retry_read(product: Product) -> None:
    store_coverage.report_unread_store(
        f"Compass couldn't read all {product.name} sessions. Some sessions may be missing. "
        "Try refreshing the board.",
        next_step="refresh_board",
    )


def _session_rows(
    con: Any,
    state: RuntimeState,
    db: str,
    limit: int,
    product: Product = OPENCODE,
) -> list[Any] | None:
    """Session rows from either layout, tolerating optional 1.x columns."""
    sqlite3 = runtime_io.sqlite_module
    last: Exception | None = None
    empty_layouts: set[str] = set()
    for select in _SESSION_SELECTS:
        # Only a missing column justifies assuming every session is unarchived.
        if select == _SESSION_WITHOUT_ARCHIVE and str(last) != "no such column: time_archived":
            continue
        try:
            rows = list(
                con.execute(
                    f"{select} ORDER BY time_updated DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            )
        except sqlite3.Error as exc:
            # Deferred BEGIN takes its snapshot on the first read. A lock here
            # says nothing about the layout. Extended codes keep the low byte.
            if getattr(exc, "sqlite_errorcode", 0) & 0xFF in (
                sqlite3.SQLITE_BUSY,
                sqlite3.SQLITE_LOCKED,
            ):
                raise
            last = exc
            continue
        layout = "session_v2" if select == _SESSION_SELECTS[-1] else "session"
        if rows:
            # Matching IDs across versions do not establish that the sessions are the same.
            if _other_layout_empty(con, layout, empty_layouts):
                return rows
            _incomplete_listing(product)
            return None
        empty_layouts.add(layout)
    # An empty read rules out sessions only in its own layout. The other table
    # may hold rows that none of our column lists can select, so it is probed
    # unless it has already answered empty itself.
    if empty_layouts:
        empty = _other_layout_empty(con, next(iter(empty_layouts)), empty_layouts)
    else:
        empty = _empty_v2_store(con) or store_coverage.database_has_no_schema(con)
    if empty:
        return []
    # Not every layout answered, so a select failed and `last` is set.
    if last is not None:
        store_coverage.record_database_error(state, db, last)
    _incomplete_listing(product)
    return None


def _other_layout_empty(con: Any, layout: str, empty_layouts: set[str]) -> bool:
    other = "session_v2" if layout == "session" else "session"
    if other in empty_layouts:
        return True
    return _empty_or_missing(con, other)


def _empty_or_missing(con: Any, table: str) -> bool:
    """A missing or empty table has no rows. A failed probe leaves rows possible."""
    try:
        probe = f"SELECT 1 FROM {table} LIMIT 1"  # noqa: S608 -- fixed layout names
        return con.execute(probe).fetchone() is None
    except runtime_io.sqlite_module.OperationalError as exc:
        # A broken view names its missing dependency instead.
        return str(exc) == f"no such table: {table}"
    except runtime_io.sqlite_module.Error:
        return False


def _empty_v2_store(con: Any) -> bool:
    """An empty OpenCode 2.x store has no sessions to miss, even with fewer columns.

    OpenCode 2.3.2 had the new table names. The populated read follows the
    OpenCode 2.4.6 capture in docs/captures/opencode/store-shapes-2.4.6-macos.jsonl.
    """
    try:
        tables = {
            (row[0], row[1])
            for row in con.execute(
                "SELECT type, lower(name) FROM sqlite_master WHERE type IN ('table', 'view') "
                "AND name COLLATE NOCASE IN ('session', 'session_v2')"
            )
        }
        if tables != {("table", "session_v2")}:
            return False
        return con.execute("SELECT 1 FROM session_v2 LIMIT 1").fetchone() is None
    except runtime_io.sqlite_module.Error:
        return False


def _prompt_from_parts(con: Any, config: RuntimeConfig, message_id: Any, gaps: set[str]) -> str:
    """The text of one user message, out of its `part` rows.

    Bounded by ``sql_message_limit`` even though these are parts rather than
    messages: the capture recorded 58 parts behind 23 messages, so the two
    cannot share one budget, and the same ceiling applied per table is a bound
    on both without a second knob nobody can calibrate.

    Only ``type == "text"`` parts count. A user message also carries file and
    agent-mention parts, and admitting those would publish an attached
    filename as the prompt the person typed.
    """
    sqlite3 = runtime_io.sqlite_module
    try:
        rows = con.execute(
            "SELECT data FROM part WHERE message_id = ? ORDER BY id LIMIT ?",
            (message_id, config.sql_message_limit),
        ).fetchall()
    except sqlite3.Error:
        gaps.add(sessions.UNREAD_HISTORY)
        return ""
    texts = []
    for row in rows:
        data = history_data(row["data"], gaps)
        if not data:
            # Losing even one word can reverse the meaning of the remaining text.
            gaps.add(sessions.UNREAD_HISTORY)
            return ""
        if data.get("type") != "text":
            continue
        text = records.extract_text(data)
        if text:
            texts.append(text)
    return " ".join(texts)


def _v2_messages(
    con: Any, config: RuntimeConfig, now: float, sid: str, read_model: bool, gaps: set[str]
) -> tuple[list[Any], dict[Any, float]]:
    sqlite3 = runtime_io.sqlite_module
    try:
        messages = con.execute(
            "SELECT id, type, time_created, time_updated, CASE WHEN type = 'assistant' AND ? "
            "THEN data END AS assistant_data FROM session_message "
            "WHERE session_id = ? ORDER BY seq DESC LIMIT ?",
            (read_model, sid, config.sql_message_limit),
        ).fetchall()
    except sqlite3.Error:
        gaps.add(sessions.UNREAD_HISTORY)
        return [], {}

    activity = {
        message["id"]: sessions.newest_plausible(
            config,
            now,
            (records.norm_epoch(message[key]) for key in ("time_created", "time_updated")),
        )
        for message in messages
        if message["type"] == "assistant"
    }
    try:
        for message_id, message_at in activity.items():
            # Ordinal orders parts within a message. Edits to earlier parts can
            # still be the latest write in the bounded read. These stamps are ms.
            part = con.execute(
                "SELECT MAX(time_updated) FROM (SELECT time_updated FROM session_part "
                "WHERE session_id = ? AND message_id = ? ORDER BY ordinal DESC LIMIT ?) "
                "WHERE time_updated <= ?",
                (
                    sid,
                    message_id,
                    config.sql_message_limit,
                    (now + config.future_skew_tolerance_sec) * 1000,
                ),
            ).fetchone()
            activity[message_id] = max(message_at, records.norm_epoch(part[0]))
    except sqlite3.Error:
        gaps.add(sessions.UNREAD_HISTORY)
    return messages, activity


def _v2_lifecycle(
    config: RuntimeConfig, now: float, row: Any, updated: float, work: float
) -> tuple[str | None, float]:
    busy = records.norm_epoch(row["time_busy"])
    idle = records.norm_epoch(row["time_idle"])
    activity = sessions.newest_plausible(config, now, (updated, busy, idle, work))
    if sessions.age(config, now, busy) is None or sessions.age(config, now, idle) is None:
        return None, activity
    if idle > busy:
        return "idle", activity
    # The busy transition itself is evidence of work. A session row can be
    # updated for other reasons, so only work within the open interval renews it.
    if busy > idle and sessions.is_fresh(
        config, now, max(busy, work), config.working_threshold_sec
    ):
        return "working", activity
    return None, activity


def _v2_history(
    con: Any,
    config: RuntimeConfig,
    now: float,
    sid: str,
    model: str | None,
    gaps: set[str],
    messages: list[Any],
    activity: dict[Any, float],
) -> tuple[str, float | None, str, str | None, list[tuple[float, bool | None]]]:
    sqlite3 = runtime_io.sqlite_module
    first_prompt = last_prompt = ""
    first_at = None
    events: list[tuple[float, bool | None]] = []
    try:
        # User text lives on the message. The first and last user rows by seq
        # are independent of the bounded scan used for turn timing.
        prompts = con.execute(
            "SELECT time_created, data, "
            "(SELECT data FROM session_message WHERE session_id = ? AND type = 'user' "
            "ORDER BY seq DESC LIMIT 1) AS latest_data "
            "FROM session_message WHERE session_id = ? AND type = 'user' ORDER BY seq LIMIT 1",
            (sid, sid),
        ).fetchone()
        if prompts is not None:
            first_text = history_data(prompts["data"], gaps).get("text")
            last_text = history_data(prompts["latest_data"], gaps).get("text")
            if isinstance(first_text, str):
                first_prompt = redaction_rows.safe_text(
                    first_text, harness_prompts.LAST_PROMPT_CAP_CHARS
                )
                if first_prompt.strip():
                    first_at = records.norm_epoch(prompts["time_created"]) or None
                else:
                    first_prompt = ""
            if isinstance(last_text, str):
                last_prompt = redaction_rows.safe_text(
                    last_text, harness_prompts.LAST_PROMPT_CAP_CHARS
                )
                if not last_prompt.strip():
                    last_prompt = ""
    except sqlite3.Error:
        gaps.add(sessions.UNREAD_HISTORY)

    from_message = None
    for message in reversed(messages):
        role = message["type"]
        created = records.norm_epoch(message["time_created"])
        if role in ("user", "idle"):
            if sessions.age(config, now, created) is not None:
                events.append((created, True if role == "user" else None))
        elif role == "assistant":
            events.append((activity[message["id"]], False))
            if message["assistant_data"] is not None:
                data = records.as_dict(history_data(message["assistant_data"], gaps).get("model"))
                from_message = _model_name(data.get("id")) or from_message
        elif role != "synthetic":
            gaps.add(sessions.UNREAD_HISTORY)
    return first_prompt, first_at, last_prompt, model or from_message, events


def collect(
    config: RuntimeConfig,
    state: RuntimeState,
    now: float,
    window_hours: float,
    show_all: bool,
) -> list[Session]:
    if not runtime_io.sqlite_available():
        return []
    databases = store_coverage.glob_stores(config, "opencode.data", *_DB_GLOB)
    return collect_databases(config, state, databases, now, window_hours, show_all, OPENCODE)


def collect_databases(
    config: RuntimeConfig,
    state: RuntimeState,
    databases: list[str],
    now: float,
    window_hours: float,
    show_all: bool,
    product: Product,
    waits: WaitReader | None = None,
) -> list[Session]:
    """The rows in each database that has OpenCode's layout, published as ``product``'s."""
    sqlite3 = runtime_io.sqlite_module
    out: list[Session] = []
    for db in databases:
        try:
            con = store_coverage.open_database(db, state)
        except sqlite3.Error:
            _retry_read(product)
            continue
        try:
            # A writer can populate both layouts in one commit between SELECTs.
            # Release the snapshot before scanning messages and parts.
            try:
                con.execute("BEGIN")
                con.text_factory = _session_text
                rows = _session_rows(con, state, db, -1 if show_all else 200, product)
                con.text_factory = str
                con.rollback()
            except sqlite3.Error as exc:
                store_coverage.record_database_error(state, db, exc)
                _retry_read(product)
                continue
            if rows is None:
                continue
            listed: list[tuple[Any, float]] = []
            for r in rows:
                if isinstance(r["time_archived"], bytes):
                    _incomplete_listing(product)
                    continue
                if r["time_archived"]:
                    continue  # archival bumps time_updated; don't ghost as working
                if (
                    not isinstance(r["id"], str)
                    or not r["id"].strip()
                    or not isinstance(r["parent_id"], str)
                    or (r["parent_id"] and not r["parent_id"].strip())
                    or r["time_archived"] is None
                ):
                    _incomplete_listing(product)
                    continue
                listed.append((r, records.norm_epoch(r["time_updated"])))
            # Read before the roster is built: a helper that is waiting stays on
            # it, under the top-level session, though nothing has updated it.
            found, unread = (
                waits(con, config, now, window_hours * 3600, listed) if waits else ({}, set())
            )
            owners = {wait.helper: top for top, wait in found.items() if wait.helper}
            children: dict[
                Any, list[tuple[str, float, str | None]]
            ] = {}  # parent session id -> [(title, epoch, model)]
            tops: list[tuple[Any, float]] = []
            for r, row_updated in listed:
                upd = row_updated  # a 2.x child's own lifecycle replaces this below
                if r["parent_id"]:
                    if r["v2"]:
                        _, activity = _v2_messages(con, config, now, r["id"], False, set())
                        child_state, upd = _v2_lifecycle(
                            config, now, r, upd, max(activity.values(), default=0)
                        )
                        running = child_state == "working"
                    else:
                        running = sessions.is_fresh(config, now, upd, config.working_threshold_sec)
                    owner = owners.get(r["id"])
                    if running or owner:
                        title = r["title"]
                        label = (
                            redaction_rows.safe_text(title, 70) if isinstance(title, str) else ""
                        )
                        if not label.strip():
                            label = "subagent"
                        children.setdefault(owner or r["parent_id"], []).append(
                            (label, upd, _session_model(r["model"]))
                        )
                else:
                    tops.append((r, upd))
            for r, upd in tops:
                # One row's cost, and never the store's or the harness's. Same
                # rule and same reason as `collectors/goose.py`: this body is a
                # straight-line build, so an exception in it does not say which
                # published field is wrong and the row is the smallest unit it
                # invalidates.
                # [U-5](docs/design-unread-sources.md#u-5).
                try:
                    agents = sorted(children.get(r["id"], []), key=lambda a: -a[1])
                    gaps: set[str] = set()
                    session_state = None
                    model = None
                    own_activity = upd
                    if r["v2"]:
                        model = _session_model(r["model"])
                        messages, activity = _v2_messages(
                            con, config, now, r["id"], model is None, gaps
                        )
                        session_state, own_activity = _v2_lifecycle(
                            config, now, r, upd, max(activity.values(), default=0)
                        )
                    unknown_activity = (
                        not r["v2"]
                        and not agents
                        and r["time_updated"] is None
                        and not r["updated_is_null"]
                    )
                    if unknown_activity:
                        _incomplete_listing(product)
                    activity_sources = (own_activity, *(m for _, m, _ in agents))
                    last_activity = sessions.newest_plausible(config, now, activity_sources)
                    active = sessions.is_fresh(config, now, last_activity, window_hours * 3600)
                    if not store_coverage.keep_row(
                        product.key,
                        r["id"],
                        now,
                        last_activity,
                        active=active,
                        show_all=show_all,
                    ):
                        continue
                    # A child session keeps its own `session` row, so its model is
                    # the same read done twice rather than the parent's attributed
                    # downwards — the shape `collectors/cursor.py` already uses.
                    subagents = [
                        {
                            "name": label,
                            "model": child_model,
                            "started_at": None,
                            "active": None,
                            "parent": None,
                        }
                        for label, _, child_model in agents
                    ]
                    if not r["v2"]:
                        model = _session_model(r["model"])
                        session_state = None if unknown_activity else "idle"
                        if sessions.is_fresh(
                            config, now, last_activity, config.working_threshold_sec
                        ):
                            session_state = "working"
                    state_detail = ""
                    if session_state == "working":
                        state_detail = sessions.working_detail(None, subagents)
                    elif session_state == "idle":
                        state_detail = "awaiting your message"
                    if r["id"] in unread:
                        gaps.add(sessions.UNREAD_HISTORY)
                    # Only while the row is active: an abandoned request ages out
                    # with the window, and there is no other limit on a real one.
                    wait = found.get(r["id"]) if active else None
                    blocked_since = None
                    if wait is not None:
                        session_state = wait.state
                        blocked_since = wait.since
                        waited = sessions.fmt_duration(sessions.age(config, now, blocked_since))
                        state_detail = f"{wait.detail}, waiting {waited}"

                    turn = None
                    first_prompt = ""
                    first_at = None
                    last_prompt = ""
                    if active and r["v2"]:
                        first_prompt, first_at, last_prompt, model, v2_events = _v2_history(
                            con, config, now, r["id"], model, gaps, messages, activity
                        )
                        if session_state == "working":
                            scan = turns.turns_from_events(v2_events)
                            if (scan["turn_start"] or 0) > records.norm_epoch(r["time_idle"]):
                                turn = turns.turn_progress(scan, session_state, now, config)
                    elif active:
                        events = []
                        newest_user: Any = None
                        from_message: str | None = None
                        try:
                            # On OpenCode 1.18.20, turns and prompts live in
                            # `message` and `part`. Measured there:
                            # `opencode db` ran the migrations and `opencode import`
                            # wrote one session, and `session_message` came back
                            # with 0 rows against 2 messages and 2 parts; the
                            # capture at docs/captures/opencode/ records the same
                            # store with 0 against 23 and 58. `message` has no
                            # `type` column — the role is inside `data` — and the
                            # text is inside `part.data`, so both halves of the read
                            # this replaced were wrong, not just the table name.
                            msgs = con.execute(
                                "SELECT id, time_created, data FROM message "
                                "WHERE session_id = ? ORDER BY time_created DESC LIMIT ?",
                                (r["id"], config.sql_message_limit),
                            ).fetchall()
                            for m in reversed(msgs):
                                data = history_data(m["data"], gaps)
                                role = data.get("role")
                                if role not in ("user", "assistant"):
                                    gaps.add(sessions.UNREAD_HISTORY)
                                    # This could be a newer user prompt.
                                    newest_user = None
                                    # An unknown role cannot extend a measured turn
                                    # as though it were a recognised reply.
                                    continue
                                is_user = role == "user"
                                events.append((records.norm_epoch(m["time_created"]), is_user))
                                if is_user:
                                    newest_user = m["id"]  # oldest-first, so the last wins
                                elif role == "assistant":
                                    # `modelID` on the newest assistant message,
                                    # measured populated on a real 1.18.20 store.
                                    # It stands behind `session.model` rather than
                                    # in front of it, because that column is what
                                    # the next turn will run on — but it is
                                    # optional in OpenCode's own session schema, so
                                    # a row can carry none while its transcript
                                    # still names what ran.
                                    from_message = _model_name(data.get("modelID")) or from_message
                        except sqlite3.Error:
                            # The turn, the prompt and the model fallback all ride
                            # this one read, so the row that survives it is thinner
                            # than a quiet session's and looks identical to one.
                            gaps.add(sessions.UNREAD_HISTORY)
                        model = model or from_message
                        if newest_user is not None:
                            last_prompt = redaction_rows.redact_clip(
                                _prompt_from_parts(con, config, newest_user, gaps),
                                harness_prompts.LAST_PROMPT_CAP_CHARS,
                            )
                        turn = turns.turn_progress(
                            turns.turns_from_events(events), session_state or "", now, config
                        )

                    directory = r["directory"] if isinstance(r["directory"], str) else ""
                    s = sessions.base_session(
                        product.key,
                        r["id"],
                        sessions.project_from_cwd(config, directory) or product.key,
                    )
                    sessions.apply_project_identity(config, s, directory)
                    title = r["title"]
                    s.update(
                        {
                            "title": redaction_rows.redact_clip(
                                title.strip() if isinstance(title, str) else "",
                                harness_prompts.PROMPT_TITLE_CAP_CHARS,
                            )
                            or None,
                            "first_prompt": first_prompt,
                            "first_prompt_at": first_at,
                            "last_prompt": last_prompt,
                            "model": model,
                            "state": session_state,
                            "state_detail": state_detail,
                            "blocked_since": blocked_since,
                            "active": active,
                            "last_activity": last_activity,
                            "turn": turn,
                            "subagents": subagents,
                            "source_gaps": sorted(gaps) if active else [],
                        }
                    )
                    out.append(s)
                except Exception as exc:  # noqa: BLE001 — one bad row, not the harness
                    store_coverage.record_database_error(state, db, exc)
                    _incomplete_listing(product)
                    continue
        except Exception as exc:  # noqa: BLE001 — one bad store, not the harness
            # Classification precedes the per-parent guard. A failure there
            # can hide every session in this store.
            store_coverage.record_database_error(state, db, exc)
            _incomplete_listing(product)
        finally:
            con.close()
    return out
