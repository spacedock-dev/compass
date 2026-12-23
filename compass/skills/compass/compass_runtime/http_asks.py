"""A session's question to the person: asking, polling, withdrawing and answering."""

from __future__ import annotations

import json
from typing import Any, NamedTuple

from compass_runtime import asks as runtime_asks
from compass_runtime import config as runtime_config
from compass_runtime import events as runtime_events
from compass_runtime import (
    http_server,
    notifications,
    records,
)
from compass_runtime.redaction import rows as redaction_rows

# The longest question a cut count may claim. The stdio server reads one frame of
# at most 1 MiB (`mcp_server.MAX_FRAME_BYTES`), so no question it forwards had
# more characters than that.
_ASK_SENT_CHARS_MAX = 1 << 20


class AskText(NamedTuple):
    """A question and its options as the card shows them, and what the card says
    about a cut."""

    question: str
    options: tuple[str, ...]
    question_sent_chars: int | None
    dropped_options: int


def ask_text(payload: dict[str, Any], config: runtime_config.RuntimeConfig) -> AskText | None:
    """The card's text for a register body, or None if the body is unusable.

    The one normaliser for a question and its options: `records.cut_text`, which
    redacts the whole text before it cuts and keeps every cut inside its cap. The
    stdio server sends its strings uncut, runs that same function on them, and
    withdraws a question whose registered text differs from its own, so the label a reader
    clicks is the string the session gets back. A test double of this route
    calls this rather than copying it.

    Past `ask_max_options` the leading options are kept rather than a sample,
    and an option that bounds to empty refuses the whole request rather than
    being dropped. Both follow from the answer being an index: the asking peer
    resolves it against its own copy of the list, so keeping a prefix stays
    aligned with that copy while dropping a member from the middle would
    silently shift every later index onto the wrong option.

    A non-string question or option is refused rather than coerced.
    `rows.safe_text` does `str(value or "")`, so it does not fail on one:
    `[{"a": 1}]` published the label `{'a': 1}`, and falsiness rather than type
    decided the rest, which is why `[1, 2]` was accepted while `[0, 1]` was
    refused. The answer is an index into this tuple, so a stringified option is
    a choice the asking session never offered.
    """
    raw_question = payload.get("question")
    raw_options = payload.get("options")
    if not isinstance(raw_question, str) or not isinstance(raw_options, list):
        return None
    whole = config.ask_body_cap_bytes
    question, cut = records.cut_text(raw_question, config.ask_question_cap_chars, whole)
    offered = raw_options[: config.ask_max_options]
    if not all(isinstance(item, str) for item in offered):
        return None
    options = tuple(
        records.cut_text(item, config.ask_option_cap_chars, whole)[0] for item in offered
    )
    # Two is the floor for a question worth putting on the board: one option is
    # not a choice, and nothing can be rendered from an empty list. Two options
    # the cut made identical are refused too: a reader cannot tell the buttons
    # apart, and the asking session cannot tell the answers apart.
    if not question or len(options) < 2 or not all(options) or len(set(options)) != len(options):
        return None
    return AskText(
        question=question,
        options=options,
        question_sent_chars=_ask_sent_chars(
            payload.get("question_sent_chars"), cut=cut, arrived=len(raw_question.strip())
        ),
        # Leading options are kept, so the dropped ones are the tail: the card
        # says how many rather than leaving a reader to think the session
        # offered only these.
        dropped_options=len(raw_options) - len(options),
    )


def _ask_sent_chars(claim: Any, *, cut: bool, arrived: int) -> int | None:
    """How many characters the session's question had, when this route cut it.

    None unless the question's made-safe text was past the cap, so a card never
    reports a cut nobody made: a sender cannot claim one by ending a short
    question in "…". Otherwise the length that arrived, which is the whole
    question since the stdio server sends it uncut. A sender's own
    `question_sent_chars` is taken only where it is larger and no larger than
    one frame, for a client that cut before sending. Any local process can post
    a question, so that is consistency with a real cut rather than proof of
    where the number came from. A bool is refused although it is an int, for
    the reason `/api/answer` gives.

    It can be under the cap: redacting a short credential lengthens it, so a
    question the session sent at 1,995 characters can still be cut. The page
    words that case by comparing this with the text it shows.
    """
    if not cut:
        return None
    if isinstance(claim, int) and not isinstance(claim, bool) and claim <= _ASK_SENT_CHARS_MAX:
        return max(arrived, claim)
    return arrived


class AskRoutes(http_server.RouteBase):
    def _ask_poll(self, ask_id: str) -> None:
        """One bounded hold on a question's answer, for the peer that asked it.

        Strictly same-origin, like `/api/cleared`: the poller is a local MCP
        server, and nothing navigates here.

        Bounded rather than held until a reader clicks. A request that returned
        only on an answer would pin a handler thread for as long as a human
        takes, with nothing to join it at shutdown; docs/design-ask-lane.md
        records why that was rejected in favour of a repeated short poll.
        """
        if not self._local_ok() or self._is_frame_navigation():
            self.send_error(403)
            return
        application = self.server.application
        config = application.config
        if not config.ask_enabled:
            # 503 rather than 404, the same call `/api/cleared` makes under
            # `--no-dismiss`: the route exists and the registry does not.
            self.send_error(503, "the ask lane is disabled on this server")
            return
        ask = application.state.asks.get(ask_id)
        if ask is None:
            self.send_error(404)
            return
        outcome = ask.wait(timeout=config.ask_poll_timeout_sec)
        if outcome is None:
            # 204 rather than an empty 200: "nothing yet, ask again" is already
            # in the status line, so there is no body for it to disagree with.
            self.send_response(204)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return
        name, index = outcome
        answer: dict[str, Any] = {"state": name}
        if index is not None:
            answer["index"] = index
        # Released before the write, not after: the outcome is settled either
        # way, and a peer that vanished mid-reply must not leave a resolved ask
        # in the table for the deadline to sweep.
        application.state.asks.release(ask_id)
        self._send(json.dumps(answer, separators=(",", ":")).encode(), "application/json")

    def _ask_unavailable(self, reason: str, *, body_read: bool) -> None:
        """Refuse an ask route at 503, saying which kind of no this is.

        503 for both reasons, because both are honest "not right now" answers
        rather than anything the caller got wrong. What the machine-readable
        reason adds is whether waiting helps: a `disabled` build will never take
        a question and a `busy` one will as soon as a slot frees. A bare 503 was
        indistinguishable from a wrong port, and the stdio server read it as one:
        it walked on to the next candidate and registered the question on a
        second dashboard that had the lane switched on, defeating `--no-ask`.

        `_reject` cannot carry a body, hence `_send` at 503. The drain `_reject`
        would have done is conditional here: on the refusal that happens before
        the body is read it is still required, because closing a socket over
        unread inbound data makes the OS send RST and the reply already written
        can be discarded. After the body has been read it would be actively
        wrong, since a second read on a keep-alive connection would consume the
        next request's bytes.
        """
        if not body_read:
            self._drain_body()
        self._send(
            json.dumps({"ok": False, "reason": reason}, separators=(",", ":")).encode(),
            "application/json",
            503,
        )

    def _ask(self) -> None:
        """Register a question a session is holding its tool call open for.

        Guarded exactly like `/api/dismiss`: `_local_ok()` has already run, the
        declared length is checked before any read, and a malformed or non-object
        body degrades to `{}`.

        Where it differs is that an unusable body is a 400 rather than a 200
        no-op, and the difference is the point. A dismissal naming nothing has
        nothing to do; a caller here is about to wait for an answer, and has to
        learn now that none is coming rather than after the deadline.

        This route also owns the server half of the ask notification, below the
        reply. The browser half is gated by `native_notify` in the payload, which
        is the same reading this makes — exactly one layer alerts for one
        question.

        The question and the options are bounded in `ask_text` and nowhere else
        on this side. `asks` imports nothing, so it cannot reach
        `rows.safe_text`, and every field read below was written by an agent.
        """
        application = self.server.application
        config = application.config
        if not config.ask_enabled:
            self._ask_unavailable("disabled", body_read=False)
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= config.ask_body_cap_bytes:
            self._reject(413)
            return
        try:
            payload = json.loads(self._read_body(length) or b"{}")
        except (ValueError, json.JSONDecodeError, RecursionError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        text = ask_text(payload, config)
        if text is None:
            self._reject(400)
            return
        label_cap = config.ask_option_cap_chars
        # harness and session_id share the option cap: they really are short
        # labels of the same order. `project` does not, and gets its own knob
        # below, because it is a filesystem path.
        harness = redaction_rows.safe_text(payload.get("harness"), label_cap).strip()
        native_sid = redaction_rows.safe_text(payload.get("session_id"), label_cap).strip()
        # The stdio server sends Claude's whole CLAUDE_CODE_SESSION_ID, and rows key
        # on the collector's sid, so an unmapped id attached to no row: the page
        # matches the two exactly. The event route's mapping is the one rule for
        # both. An id it cannot map is kept as sent, which still matches nothing
        # rather than guessing a row.
        session_id = runtime_events.normalize_session_id(harness, native_sid) or native_sid
        ask = runtime_asks.PendingAsk(
            harness=harness,
            session_id=session_id,
            project=self._ask_project(payload.get("project")),
            question=text.question,
            options=text.options,
            created=application.clock(),
            question_sent_chars=text.question_sent_chars,
            dropped_options=text.dropped_options,
        )
        if not application.state.asks.register(
            ask,
            limit=config.ask_max_pending,
            deadline=config.ask_deadline_sec,
            retention=config.ask_retention_sec,
        ):
            self._ask_unavailable("busy", body_read=True)
            return
        # The published bodies are dropped rather than waited out, exactly as a
        # dismissal drops them.
        application.state.snapshot.clear()
        # Dropping the body is not a wake path on its own: nothing collects until
        # something asks it to, and a dashboard with no browser tab open asks for
        # nothing. Measured before this call existed: 18.2 to 22.3 s to first
        # render on the default build, where the page's own 20-second fallback
        # poll was what eventually noticed.
        #
        # After `register` has returned, and never inside it: `note_ask` takes
        # `Observation._lock`, and `_due` reads the registry while holding that
        # lock, so this is the only order that stays acyclic. `AskRegistry` and
        # `Observation.note_ask` carry the same note.
        #
        # None under `--no-events`, where there is no coordinator to wake and
        # `lifecycle.run_producer` is collecting on its own timer instead.
        coordinator = self.server.observation
        if coordinator is not None:
            coordinator.note_ask()
        # The registered text goes back with the id, so the stdio server can
        # check that the card shows what it will answer with before anyone can
        # click it.
        reply = {"ok": True, "id": ask.id, "question": ask.question, "options": list(ask.options)}
        self._send(json.dumps(reply, separators=(",", ":")).encode(), "application/json")
        # Gated on the same expression `/api/data` publishes as `native_notify`,
        # and not on `notify_mac`'s own platform guard: the page decides whether
        # to raise its own notification by reading that field, so a second,
        # independent reading is a second place the one-layer rule can drift —
        # and it does drift for an injected notifier.
        #
        # After `_send` and not before, unlike `/api/notify`. osascript runs on
        # this handler thread with a 5s timeout, against the stdio client's 3s
        # register POST: a lost reply is not a retry there, it walks to the next
        # candidate port and registers the question on a second dashboard while
        # this one keeps a card nobody can withdraw, because its id was in the
        # reply that never arrived. `_send` writes through an unbuffered wfile, so
        # the bytes are on the socket by the time this runs.
        if application.native_notifier(config.platform_name):
            notifications.maybe_ask_popup(
                config,
                application.state,
                notifications.AskSubject(
                    harness=ask.harness,
                    sid=ask.session_id,
                    label=application.harness_label(ask.harness),
                    question=ask.question,
                    project=ask.project,
                ),
                now=ask.created,
                popup_notifier=application.popup_notifier,
            )

    def _ask_project(self, value: object) -> str:
        """The asking session's directory, bounded but still identifiable.

        `safe_text` truncates from the front, which is wrong for a path: the
        distinctive part is the tail. A 122-character cwd against the old
        120-char label cap published `.../e2e/adop` for a directory named
        `adopt2`, so the card named somewhere that does not exist. An over-long
        path therefore keeps its end and marks the cut.
        """
        config = self.server.application.config
        cap = config.ask_project_cap_chars
        # Stripped at the request body's own cap, not at `cap`: `safe_text`
        # truncates from the front, so pre-trimming to anything near `cap` throws
        # away the very tail this method exists to keep. The body cap already
        # bounds how much can arrive, so this cannot run long.
        project = redaction_rows.safe_text(value, config.ask_body_cap_bytes).strip()
        if len(project) > cap:
            return "\u2026" + project[-(cap - 1) :]
        return project

    def _withdraw(self) -> None:
        """Take a question off the board on its asking session's behalf.

        The session that asked is the one that gives up: its tool call was
        aborted, or its poll ran out. Without this route the card stayed
        clickable for the rest of the deadline, and the reader's click was
        accepted and thrown away, so a person answered a question nobody was
        listening for and was told nothing about it.

        A 200 for an unknown id, exactly as `/api/answer` gives one: a 404 would
        make this an oracle for which asks exist. The caller reads `withdrawn`.

        Bounded at the answer route's cap rather than the register route's: the
        body carries an id and nothing else.
        """
        application = self.server.application
        config = application.config
        if not config.ask_enabled:
            self._ask_unavailable("disabled", body_read=False)
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= config.ask_answer_body_cap_bytes:
            self._reject(413)
            return
        try:
            payload = json.loads(self._read_body(length) or b"{}")
        except (ValueError, json.JSONDecodeError, RecursionError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        ask_id = payload.get("id")
        withdrawn = isinstance(ask_id, str) and application.state.asks.withdraw(ask_id)
        if withdrawn:
            # The same reason an answer drops it: a card that has left the
            # registry has to leave the board on the next collection, or it goes
            # on offering a choice nobody can act on.
            application.state.snapshot.clear()
        self._send(
            json.dumps({"ok": True, "withdrawn": withdrawn}, separators=(",", ":")).encode(),
            "application/json",
        )

    def _answer(self) -> None:
        """Record the option the reader chose.

        Guarded exactly like `/api/dismiss`, and a no-op in the same way: an
        unknown id, a non-integer index and an out-of-range one all answer 200
        with `answered: false`. A 404 for an unknown id would turn this route
        into an oracle for which asks exist, so the page reads `answered` rather
        than the status line to decide whether anyone heard.
        """
        application = self.server.application
        config = application.config
        if not config.ask_enabled:
            self._reject(503)
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= config.ask_answer_body_cap_bytes:
            self._reject(413)
            return
        try:
            payload = json.loads(self._read_body(length) or b"{}")
        except (ValueError, json.JSONDecodeError, RecursionError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        ask_id, index = payload.get("id"), payload.get("index")
        answered = (
            isinstance(ask_id, str)
            and isinstance(index, int)
            # A bool IS an int in Python, so `"index": true` would otherwise
            # answer option 1 for a body that named no option at all.
            and not isinstance(index, bool)
            and application.state.asks.answer(ask_id, index)
        )
        if answered:
            # The card has to leave the board on the next collection, or it goes
            # on offering a choice that has already been made.
            application.state.snapshot.clear()
        self._send(
            json.dumps({"ok": True, "answered": answered}, separators=(",", ":")).encode(),
            "application/json",
        )
