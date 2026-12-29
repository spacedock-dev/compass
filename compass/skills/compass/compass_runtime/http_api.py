"""The loopback HTTP service: one server instance, one application, one assembled page."""

from __future__ import annotations

import base64
import contextlib
import hashlib
import io
import ipaddress
import json
import os
import re
import select
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, cast
from urllib.parse import ParseResult, parse_qs, urlparse

from compass_runtime import config as runtime_config
from compass_runtime import events as runtime_events
from compass_runtime import (
    http_asks,
    http_auto_steer,
    http_board,
    http_goal_find,
    http_intent,
    http_model_lanes,
    http_press,
    http_readings,
    http_server,
    http_settings,
)
from compass_runtime.frontend_dev import DevelopmentFrontend

if TYPE_CHECKING:
    from collections.abc import Callable

    from _typeshed import WriteableBuffer

    from compass_runtime.interaction_prototype import InteractionPrototype

_WEBSOCKET_GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def _websocket_accept(value: str) -> str | None:
    try:
        raw = base64.b64decode(value, validate=True)
    except ValueError:
        return None
    if len(raw) != 16:
        return None
    # RFC 6455 requires this SHA-1 handshake response, not a collision-resistant signature.
    digest = hashlib.sha1(  # nosemgrep: python.lang.security.insecure-hash-algorithm-sha1
        value.encode("ascii") + _WEBSOCKET_GUID, usedforsecurity=False
    ).digest()
    return base64.b64encode(digest).decode("ascii")


# How much of a body one socket write may carry. The handler's timeout bounds each write, so
# a whole body in one write gave a slow reader the timeout for the whole page: measured, a
# 2.3 MB page read at 150 KB/s arrived short. 64 KiB drains within the timeout at any rate a
# reader that is still reading can manage.
WRITE_SLICE_BYTES = 65_536


def _write_in_slices(write: Callable[[memoryview], object], payload: bytes) -> None:
    """Write `payload` through `write`, at most WRITE_SLICE_BYTES at a time."""
    view = memoryview(payload)
    for start in range(0, len(view), WRITE_SLICE_BYTES):
        write(view[start : start + WRITE_SLICE_BYTES])


class _DeadlineSocketIO(socket.SocketIO):
    """A connection's read side that gives up at one deadline for the whole request.

    The socket timeout bounds each wait for a byte, so a peer that sends one byte inside every
    wait never meets it. Before each receive the timeout is narrowed to what is left of the
    deadline, and put back after, so a write that follows still has the whole per-wait timeout
    and a narrower timeout someone set for a drain is kept.
    """

    def __init__(self, sock: socket.SocketType, seconds: float) -> None:
        # Typed as SocketType and cast for SocketIO: the launch-and-send table's scan reads a
        # `socket.socket` annotation as opening a connection, which this reader never does.
        super().__init__(cast("socket.socket", sock), "rb")
        self._connection = sock
        self.restart(seconds)

    def restart(self, seconds: float) -> None:
        self._deadline = time.monotonic() + seconds

    def readinto(self, b: WriteableBuffer) -> int | None:
        remaining = self._deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("request read deadline passed")
        previous = self._connection.gettimeout()
        if previous is not None and previous <= remaining:
            return super().readinto(b)
        self._connection.settimeout(remaining)
        try:
            return super().readinto(b)
        finally:
            with contextlib.suppress(OSError):
                self._connection.settimeout(previous)


def _websocket_frame(opcode: int, payload: bytes) -> bytes:
    length = len(payload)
    if length < 126:
        header = bytes((0x80 | opcode, length))
    elif length <= 65_535:
        header = bytes((0x80 | opcode, 126)) + length.to_bytes(2, "big")
    else:
        header = bytes((0x80 | opcode, 127)) + length.to_bytes(8, "big")
    return header + payload


def normalize_host(value: str) -> str:
    """Reduce a ``Host`` header to a bare, lowercased hostname.

    Naive ``rsplit(":", 1)`` mishandles two legitimate forms: a bracketed IPv6
    authority (``[::1]`` with no port becomes ``[:``) and any host whose case
    differs from the allowlist, even though DNS names are case-insensitive and
    ``LOCALHOST`` is as valid as ``localhost``. Both were rejected as non-local.
    """
    host = (value or "").strip()
    if host.startswith("["):
        end = host.find("]")
        if end < 0:
            return ""
        # Only a port may follow the bracketed literal. Without this check
        # "[::1]evil.example" reduced to "::1" and passed as loopback.
        rest = host[end + 1 :]
        if rest and not (rest.startswith(":") and rest[1:].isdigit()):
            return ""
        return host[1:end].lower()
    if host.count(":") > 1:
        return host.lower()  # bare IPv6 with no port
    if ":" not in host:
        return host.lower()
    name, _, port = host.rpartition(":")
    # Same rule as the bracketed branch: only a numeric port may follow, so
    # "localhost:evil.example" does not reduce to "localhost".
    return name.lower() if port.isdigit() else ""


def _same_host(first: str | None, second: str | None) -> bool:
    """Whether two parsed hostnames name one host: equal addresses, or equal names."""
    if not first or not second:
        return False
    try:
        return ipaddress.ip_address(first) == ipaddress.ip_address(second)
    except ValueError:
        return first.lower() == second.lower()


# The page shows its own copy of this sentence (frontend/src/shell/Notices.tsx), never this one.
LOOPBACK_ONLY_SENTENCE = (
    "This action works only on the computer running Compass, or through an ssh -L tunnel to it. "
    "Through a web proxy or a network address you can read the board but not run it."
)


class _RequestHandler(
    http_board.BoardRoutes,
    http_intent.IntentRoutes,
    http_readings.ReadingRoutes,
    http_press.PressRoutes,
    http_model_lanes.ModelLaneRoutes,
    http_goal_find.GoalFindRoutes,
    http_auto_steer.AutoSteerRoutes,
    http_asks.AskRoutes,
    http_settings.SettingsRoutes,
    BaseHTTPRequestHandler,
):
    server: CompassHTTPServer
    # Loopback-origin requests only: the Host check defeats DNS rebinding,
    # the Origin check defeats cross-site fetch()es from web pages (both
    # reach 127.0.0.1-bound servers through the victim's browser).
    LOCAL_HOSTS: ClassVar[set[str]] = {"127.0.0.1", "localhost", "::1"}

    # Per socket operation, not per request: `StreamRequestHandler.setup` applies it, so a
    # connection that sends nothing, or stops partway through its request, ends and returns
    # its slot. Between Paseo requests the shorter idle limit applies. The two
    # long-lived routes only write (SSE sets its own equal `stream_write_timeout_sec`, the
    # terminal socket reads only when `select` says a frame arrived); and an ask poll's
    # 10-second hold is a wait on a condition, off the socket.
    timeout = 10.0

    # The whole request, line, headers and any body, must arrive within this many seconds of
    # acceptance or the first byte after a kept response. `timeout`
    # alone bounds each wait, so a peer sending a byte inside every wait kept its slot for as
    # long as it liked, and 64 of them held the board. Every caller writes its request at once:
    # hooks, the MCP server, the terminal client and the status line's 128 KiB usage receipt over
    # loopback; the page's largest body is a copied correction (about 118 KB), which a slow
    # remote link delivers within the deadline at about 4 KB/s. Only reading is bounded: a
    # stream, the terminal socket and an ask poll's hold all begin after the request is read,
    # and none of them reads `rfile` again.
    REQUEST_DEADLINE_SEC: ClassVar[float] = 30.0

    # Each of these is a single value. `headers.get` answers with the first of a repeated
    # field, so a second copy could say one thing to a proxy and another to this gate.
    SINGLE_ADMISSION_HEADERS: ClassVar[tuple[str, ...]] = (
        "Host",
        "Origin",
        "Sec-Fetch-Site",
        "Sec-Fetch-Mode",
        "Sec-Fetch-Dest",
    )

    # A request that passed through a proxy is not a loopback request, whatever socket it
    # arrived on and whatever Host the proxy forwarded.
    PROXY_HEADERS: ClassVar[frozenset[str]] = frozenset({"forwarded", "via", "x-real-ip"})

    # How much of a POST body to discard on refusal or shutdown. This covers
    # every accepted payload without letting a declared length force an unbounded read.
    REJECT_DRAIN_CAP_BYTES: ClassVar[int] = 1 << 20

    # How long to spend draining a rejected body. Bounded in time as well as in
    # bytes: a peer may declare a length it never sends, which a limit test does
    # on purpose and a hostile client would do to stall a handler.
    REJECT_DRAIN_SECONDS: ClassVar[float] = 0.25

    # The store's token for the settlement a Keep press wrote, or None when the
    # press carried none. Reset per request: a kept-alive connection reuses
    # this handler for the next one.
    _keep_outcome: str | None = None
    _reading_adoption_receipt: dict[str, int] | None = None
    _keep_at: float | None = None
    _press_revision: int | None = None
    _long_press_row: dict[str, Any] | None = None

    # Body bytes this request has already taken off the wire. Reset per request,
    # and a class default so a handler-level test that calls one method directly
    # still has it.
    _body_consumed: int = 0

    _paseo_slot = False
    _paseo_requested = False

    class _ResponseDisconnectError(Exception):
        """Unwind the route without running work that depends on a delivered reply."""

    class _ShortBodyError(Exception):
        """EOF before Content-Length, even if the prefix parses as valid JSON."""

    def setup(self) -> None:
        super().setup()
        self.rfile.close()  # the plain reader, never read from; the socket stays open
        self._reader = _DeadlineSocketIO(self.connection, self.REQUEST_DEADLINE_SEC)
        self.rfile = io.BufferedReader(self._reader)

    def handle(self) -> None:
        try:
            while True:
                # Only a framed reply can opt back in through send_header. The default
                # stays HTTP/1.0 even on the second request, including errors and streams.
                self.close_connection = True
                self.handle_one_request()
                if self.close_connection:
                    return
                # The next line may already be buffered. Replacing the reader or
                # waiting on the socket alone would lose it or time it out.
                self._reader.restart(runtime_config.PASEO_IDLE_SEC)
                try:
                    if not cast("io.BufferedReader", self.rfile).peek(1):
                        return
                except OSError:
                    return
                self._reader.restart(self.REQUEST_DEADLINE_SEC)
        except self._ResponseDisconnectError:
            self.close_connection = True
            print("Client disconnected during response.", file=sys.stderr)
        except self._ShortBodyError:
            self.send_error(400, "Incomplete request body. Resend the full body.")
        finally:
            if self._paseo_slot:
                self.server.paseo_slots.release()

    def _paseo_keep_alive(self) -> bool:
        return (
            self.headers.get_all(runtime_config.PASEO_CLIENT_HEADER)
            == [runtime_config.PASEO_CLIENT_VALUE]
            and self.request_version == "HTTP/1.1"
            and [v.lower() for v in self.headers.get_all("Connection", [])] == ["keep-alive"]
            and self.headers.get_all("Host") == [f"127.0.0.1:{self.server.server_port}"]
            and self._direct_loopback()
            and "Origin" not in self.headers
            and "User-Agent" not in self.headers
            and not any(name.lower().startswith("sec-fetch-") for name in self.headers)
        )

    def _framed_request(self) -> bool:
        lengths = self.headers.get_all("Content-Length", [])
        if self.command == "POST":
            # do_POST refuses transfer coding before dispatch, including on reuse.
            return "Transfer-Encoding" in self.headers or (
                len(lengths) == 1 and re.fullmatch(r"[0-9]+", lengths[0].strip(" \t")) is not None
            )
        return "Transfer-Encoding" not in self.headers and lengths in ([], ["0"])

    def _read_body(self, length: int) -> bytes:
        """Read a declared body, remembering how much of it is now gone.

        Every refusal that follows a successful read used to re-drain the same
        bytes: `_drain_body` reads Content-Length again, the peer has nothing
        left to send, and `read1` blocks until REJECT_DRAIN_SECONDS gives up. So
        a validation 400 — an unusable question, a bad option list — cost its
        handler thread the full 250ms drain, measured on the shipped /api/ask
        route. Counting what was consumed leaves the drain for what it is for: a
        peer still mid-write.
        """
        body: bytes = self.rfile.read(length)
        self._body_consumed += len(body)
        if len(body) != length:
            raise self._ShortBodyError
        return body

    def _drain_body(self) -> None:
        """Read and discard a rejected request's body before answering.

        Closing a socket that still holds unread inbound data makes the OS send
        RST rather than FIN, and an RST can discard the reply already written.
        The client then sees ECONNRESET, or WSAECONNABORTED on Windows, instead
        of the 403 or 413 it was told to expect. That is what failed on the
        macOS and Windows runners.

        Bounded three ways, and all three are load-bearing. By the declared
        length, so a well-behaved client is drained exactly. By
        REJECT_DRAIN_CAP_BYTES, so a hostile declared length cannot turn a
        refusal into an unbounded read. And by REJECT_DRAIN_SECONDS, because a
        peer that declares more than it sends would otherwise stall this handler
        until the connection timeout: `read1` blocks for at least one byte, and
        a request-limit test sends exactly that shape deliberately.
        """
        try:
            declared = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return
        self._discard(max(0, min(declared - self._body_consumed, self.REJECT_DRAIN_CAP_BYTES)))

    def _discard(self, remaining: int) -> None:
        """Read and drop up to `remaining` bytes, within REJECT_DRAIN_SECONDS."""
        if not remaining:
            return
        deadline = time.monotonic() + self.REJECT_DRAIN_SECONDS
        previous = None
        try:
            previous = self.connection.gettimeout()
            self.connection.settimeout(self.REJECT_DRAIN_SECONDS)
        except (OSError, AttributeError):
            previous = None  # not a real socket, as in a handler-level test
        try:
            while remaining > 0 and time.monotonic() < deadline:
                try:
                    # read1, not read: one syscall returning what is available,
                    # rather than blocking until the full count arrives.
                    chunk = self.rfile.read1(min(remaining, 65_536))
                except (OSError, ValueError, AttributeError):
                    return
                if not chunk:
                    return  # end of stream, or nothing more is coming
                remaining -= len(chunk)
        finally:
            if previous is not None:
                with contextlib.suppress(OSError):
                    self.connection.settimeout(previous)

    def _reject(self, code: int, why: str | None = None) -> None:
        """Refuse a POST without stranding the peer mid-write.

        `why` reaches the caller in the status line and the error body. Passed
        only where the refusal is a rule the client can obey rather than a
        malformed request: a client told "this names a session" can stop sending
        one, where a bare 400 reads as a bug in its own encoder.
        """
        self._drain_body()
        if why is None:
            self.send_error(code)
        else:
            self.send_error(code, why)

    def _refuse_transfer_coding(self) -> None:
        """Refuse a body framed by a transfer coding, and close the connection.

        Every route sizes its body by Content-Length, so a chunked body read as zero bytes
        and the route ran on an empty payload. No caller sends one: urllib, http.client and
        Node's `request(...).end(body)` all send Content-Length, and the page's fetches send
        string bodies. 501 is RFC 9112's answer to a transfer coding a server does not
        implement. The Content-Length drain cannot be trusted with a body it does not frame,
        so whatever has already arrived is discarded within the same bounds, only so the
        close sends FIN rather than an RST that could swallow the 501.
        """
        self.close_connection = True
        self._discard(self.REJECT_DRAIN_CAP_BYTES)
        self.send_error(501, "Transfer-Encoding is not supported; send Content-Length")

    def _host_admitted(self, host: str) -> bool:
        """Whether a host string is local enough for this server's bind.

        Any bind admits the DNS names the operator explicitly trusted, and a remote
        bind also admits reachable IP literals. Never resolve a name to decide admission:
        that would admit an attacker's name as soon as its DNS rebinds here.
        """
        # Measured rebinding exposure: SECURITY.md's Known and accepted section.
        if self._loopback_host(host):
            return True
        bound = getattr(self.server, "bound_host", "127.0.0.1")
        if self._loopback_host(bound):
            # A login proxy on this machine reaches a loopback bind, so a trusted name needs no
            # wider one. exe.dev's does: docs/captures/exe-dev/login-proxy-headers-2026-11-26.jsonl
            return self._name_allowed(host)
        try:
            literal = ipaddress.ip_address(host)
        except ValueError:
            return self._name_allowed(host)
        if bound == "0.0.0.0":  # noqa: S104
            # The operator asked for every interface, so any address a client
            # could have arrived on is theirs. The wildcard itself is not a
            # connectable destination, and neither is a multicast group.
            return not (literal.is_unspecified or literal.is_multicast)
        # `cli.BIND_HOSTS` no longer produces a bind that reaches here, but this
        # server is constructible directly, so the gate answers for whatever
        # address it was actually given rather than assuming the launcher.
        return host == bound

    def _loopback_host(self, host: str) -> bool:
        host = normalize_host(host)
        if host in self.LOCAL_HOSTS:
            return True
        try:
            return ipaddress.ip_address(host).is_loopback
        except ValueError:
            return False

    def _name_allowed(self, host: str) -> bool:
        config = getattr(getattr(self.server, "application", None), "config", None)
        names = getattr(config, "allowed_hosts", ())
        return (
            isinstance(names, tuple)
            and host.isascii()
            and host.lower().removesuffix(".") not in self.LOCAL_HOSTS
            and host.lower().removesuffix(".") in names
        )

    def _allowed_authority(self, value: str) -> tuple[str, int | None] | None:
        name, separator, port_text = value.partition(":")
        try:
            name = runtime_config.normalize_allowed_host(name)
        except ValueError:
            return None
        if not self._name_allowed(name):
            return None
        port = None
        if separator:
            if not (port_text.isascii() and port_text.isdigit() and len(port_text) <= 5):
                return None
            port = int(port_text)
            if (
                port == 0
                or str(port) != port_text
                or port not in {80, 443, self.server.server_port}
            ):
                return None
        return name, port

    def _allowed_origin_ok(self, host: str, origin: str) -> bool:
        scheme, separator, authority = origin.partition("://")
        if not separator or scheme.lower() not in {"http", "https"}:
            return False
        source = self._allowed_authority(authority)
        target = self._allowed_authority(host)
        if source is None or target is None:
            return False
        source_name, source_port = source
        target_name, target_port = target
        # A proxy may terminate TLS on 443 while Compass listens on 8000.
        # Plain HTTP is direct access only; port 80 is never a trusted named origin.
        if scheme.lower() == "https":
            source_port = 443 if source_port is None else source_port
            admitted = source_port == 443
        else:
            admitted = source_port == self.server.server_port and source_port != 80
        return (
            source_name == target_name
            and (target_port is None or source_port == target_port)
            and admitted
        )

    def _request_target_ok(self, authority: str) -> bool:
        try:
            source = urlparse(getattr(self, "path", ""))
            target = source.netloc
            if not target:
                return True
            if self._name_allowed(normalize_host(authority)):
                identity = self._allowed_authority(authority)
                return identity is not None and self._allowed_authority(target) == identity
            host = urlparse("//" + authority.strip(" \t"))
            default_port = {"http": 80, "https": 443}.get(source.scheme)
            source_port = source.port if source.port is not None else default_port
            host_port = host.port if host.port is not None else default_port
            matches = (
                source.username is None
                and source.password is None
                and source_port == host_port
                and (
                    source.hostname == host.hostname
                    or ipaddress.ip_address(source.hostname or "")
                    == ipaddress.ip_address(host.hostname or "")
                )
            )
        except ValueError:
            return False
        return matches

    def _development_authority_ok(self) -> bool:
        config = getattr(getattr(self.server, "application", None), "config", None)
        dev = getattr(config, "frontend_dev", None)
        # Only an admitted immutable startup identity selects this policy.
        if not isinstance(dev, DevelopmentFrontend):
            return True
        hosts = self.headers.get_all("Host", [])
        origins = self.headers.get_all("Origin", [])
        return hosts == [dev.python_origin.removeprefix("http://")] and (
            not origins or origins == [dev.python_origin]
        )

    def parse_request(self) -> bool:
        """Parse as the standard library does, then refuse any header block it reports a
        defect or a payload for.

        At a line such as `Name : value` the parser records a defect and stops, leaving every
        later header in the message payload, where admission never looks: a `Sec-Fetch-Site`
        or `Transfer-Encoding` after it went unseen. RFC 9112 section 5.1 asks for a 400 on
        whitespace before the colon. The rule is wider than that line: the parser also records
        a defect for a `multipart/*` or `message/rfc822` Content-Type, which no Compass caller
        sends, and those are refused too. Curl-style headers, empty values and folded lines
        raise no defect.
        """
        if not super().parse_request():
            return False
        # Closing a ThreadingHTTPServer leaves its daemon handlers alive.
        if self._paseo_slot:
            stopping = getattr(self.server, "stopping", None)
            if self.server.socket.fileno() < 0 or (stopping is not None and stopping.is_set()):
                return False
        if self.headers.defects or self.headers.get_payload():
            self.close_connection = True
            self.send_error(400, "Unreadable header block")
            return False
        self._keep_outcome = None
        self._reading_adoption_receipt = None
        self._keep_at = None
        self._press_revision = None
        self._long_press_row = None
        self._body_consumed = 0
        self._paseo_requested = self._paseo_keep_alive()
        if (
            self.command == "POST" or self._paseo_slot or self._paseo_requested
        ) and not self._framed_request():
            self._reject(
                400,
                "Send one Content-Length header with the byte count in decimal digits."
                if self.command == "POST"
                else "Invalid request framing",
            )
            return False
        return True

    def _single_admission_headers(self) -> bool:
        """Exactly one Host, at most one of each other admission header, none combined.

        Unconditional, on every bind: the named-host branch below used to be the only place
        that counted, so a loopback Host ahead of an allowed name skipped the count.
        """
        for name in self.SINGLE_ADMISSION_HEADERS:
            values = self.headers.get_all(name, [])
            if len(values) > 1 or (name == "Host" and not values):
                return False
            if any("," in value for value in values):
                return False
        return True

    def _local_ok(self, *, allow_cross_site_navigation: bool = False) -> bool:
        if not self._single_admission_headers():
            return False
        authority = self.headers.get("Host") or ""
        host = normalize_host(authority)
        if (
            not self._development_authority_ok()
            or not self._host_admitted(host)
            or not self._request_target_ok(authority)
        ):
            return False
        named = self._name_allowed(host)
        if named and self._allowed_authority(authority) is None:
            return False
        if (self.headers.get("Sec-Fetch-Site") or "").lower() == "cross-site" and not (
            allow_cross_site_navigation and self._is_document_navigation()
        ):
            return False
        origin = self.headers.get("Origin")
        if named:
            return (
                getattr(self, "command", "GET") in {"GET", "HEAD"}
                if origin is None
                else self._allowed_origin_ok(authority, origin)
            )
        return not origin or self._address_origin_ok(authority, origin)

    def _address_origin_ok(self, authority: str, origin: str) -> bool:
        # Compare the whole origin, not just the host. Every port on this
        # machine is the *same site*, so Sec-Fetch-Site reports "same-site" for
        # a page served from another local port — and a hostname-only check
        # then trusted it. Any unrelated local dev server could POST here
        # (text/plain is CORS-safelisted, so no preflight would stop it).
        parsed = urlparse(origin)
        # A serialized origin is a scheme and an authority and nothing else. Rebuilt and
        # compared whole, because urlparse drops an empty "?" or "#" and reads past userinfo.
        if (
            parsed.scheme != "http"
            or origin[len("http://") :] != parsed.netloc
            or "@" in parsed.netloc
            or self._name_allowed(parsed.hostname or "")
            or not self._host_admitted(parsed.hostname or "")
        ):
            return False
        target = urlparse("//" + authority.strip(" \t"))
        listening_port = getattr(self.server, "server_port", None)
        try:
            # Browsers omit the port when it is the scheme default, so
            # "http://localhost" is a legitimate same-origin value on port 80.
            origin_port = parsed.port if parsed.port is not None else 80
            host_port = target.port if target.port is not None else 80
        except ValueError:
            return False  # unparseable port in the Origin or Host header
        # The page that sent this was served from the authority the request names. Under
        # --host 0.0.0.0 an origin on another admitted address is another site's page.
        return (
            _same_host(parsed.hostname, target.hostname)
            and origin_port == host_port == listening_port
        )

    def _is_document_navigation(self) -> bool:
        """Whether this is the browser navigating a tab to us, top level.

        Chrome labels *any* navigation whose initiator was another origin
        ``Sec-Fetch-Site: cross-site`` — including one the user started by
        clicking a link to the dashboard. Rejecting those returned 403 for a
        perfectly ordinary way to open the page.

        Serving them is safe: the initiating page cannot read a cross-origin
        document, so there is nothing to exfiltrate, and the Host check above
        still blocks DNS rebinding. Everything else cross-site — ``fetch``,
        XHR, an iframe, a subresource — *can* be read by its initiator and
        stays blocked, which is what ``Sec-Fetch-Dest: document`` distinguishes
        (an iframe reports ``iframe``). GET only: a cross-site form submission
        is also a "navigation", so POST never takes this path.
        """
        return (self.headers.get("Sec-Fetch-Mode") or "").lower() == "navigate" and (
            self.headers.get("Sec-Fetch-Dest") or ""
        ).lower() == "document"

    def _is_frame_navigation(self) -> bool:
        """Whether a browser is navigating a FRAME to us rather than a tab.

        The routes that hold a socket open refuse this, and the reason is the
        browser's connection pool rather than this server's own budget. Measured
        2026-09-07, Chrome, eight frames on `/api/stream` from a page on another
        loopback port: the frames took SIX sockets, not eight, because a browser
        caps concurrent HTTP/1.1 connections per origin at six, so the eight-slot
        stream budget was never drained and a seventh client still got a 200.
        What the six frames did drain was Chrome's own pool for that origin, and
        the board then would not load AT ALL in the same browser -- the
        navigation sat pending and committed the instant the frames were removed.
        `stream_max_clients` being above the browser's six is why the budget was
        never the vulnerable resource; see the note in `config`.

        So this buys exactly one thing: the framed request is refused before it
        can hold a socket, instead of holding one for as long as the framer likes.
        It is worth what `frame-ancestors` is worth and no more, since a local
        process the attacker controls sends no `Sec-Fetch` headers at all and a
        `curl` caller sends none either. SECURITY.md's disclaimer paragraph owns
        that reasoning.

        Every port on this machine is the same site, so `Sec-Fetch-Site` reads
        `same-site` for a frame from another local port and never reaches the
        cross-site check, and a frame navigation carries no `Origin` for the
        check below it. `Sec-Fetch-Dest` is the header that distinguishes it.
        """
        return (self.headers.get("Sec-Fetch-Dest") or "").lower() in {"iframe", "frame"}

    def _send(
        self,
        body: bytes,
        ctype: str,
        code: int = 200,
        *,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        # A route can answer without consuming the body. Never treat the rest
        # of that body as a request line.
        if (
            self._paseo_requested
            and self.headers.get("Content-Length", "0") == str(self._body_consumed)
            and urlparse(self.path).path != "/api/shutdown"
        ):
            if not self._paseo_slot:
                self._paseo_slot = self.server.paseo_slots.acquire(blocking=False)
            if self._paseo_slot:
                self.send_header("Connection", "keep-alive")
        self.send_header("Cache-Control", "no-store")
        # No default-src: the core script, stylesheet and fonts use data: URLs.
        # These directives close framing, plugins and base-URL rewriting without
        # restricting those resources. frame-ancestors requires a response header.
        self.send_header(
            "Content-Security-Policy",
            "frame-ancestors 'none'; object-src 'none'; base-uri 'none'",
        )
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        try:
            self.end_headers()
            _write_in_slices(self.wfile.write, body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError) as exc:
            raise self._ResponseDisconnectError from exc

    def _health(self) -> None:
        """Liveness and identity, with no filesystem access.

        `/api/data` can answer "is a dashboard here?" only by scanning every
        harness store on the machine. The daemon readiness wait and --status ask
        that question in a loop, so they need an answer that costs nothing. The
        pid is part of it because "something is listening on the port" is not
        the same claim as "Compass is running on the port".

        ``started`` is the value ``build_runtime_state`` captured, read straight
        off this server's own state. Sampling a clock here instead would make
        every poll report a different uptime for the same process.
        """
        self._send(
            json.dumps(
                {
                    "ok": True,
                    "pid": os.getpid(),
                    "port": getattr(self.server, "server_port", 0),
                    "started": self.server.application.state.server_started,
                    "version": self.server.application.config.release_version,
                }
            ).encode(),
            "application/json",
        )

    def _shutdown(self) -> None:
        """Stop the server: `--stop` and any local client land here.

        Not the page: the dashboard's stop control was removed during the UI
        promotion
        ([D-7](docs/design-daemon.md#d-7)),
        so nothing the board serves
        posts to this route.

        Answer first, then stop. `socketserver.shutdown()` blocks until the
        accept loop notices the request and exits, which can take up to one
        poll interval (0.5s by default) — running it on its own thread lets
        this handler return and the connection close immediately, instead of
        holding the client for that long. It also keeps this correct if the
        server class ever stops being a threading one: on a non-threading
        server the handler runs on the serve loop's own thread, and calling
        `shutdown()` inline would then deadlock, exactly as `BaseServer.
        shutdown`'s docstring warns.
        """
        # --stop sends an empty body. Other clients may send one, so require it
        # in full before waking anyone, within the same bound as other discarded bodies.
        try:
            length = int(self.headers["Content-Length"])
        except ValueError:
            length = -1
        if not 0 <= length <= self.REJECT_DRAIN_CAP_BYTES:
            self._reject(413, "Send an empty body to stop the board.")
            return
        self._read_body(length)
        # Wake every stream first. shutdown() stops the accept loop but never
        # touches handler threads, and a stream is asleep in wait() rather than
        # in the socket, so nothing else would tell it to stop.
        with contextlib.suppress(Exception):
            self.server.application.state.streams.close_all()
        # And every parked poll, for the same reason: a poll is asleep in
        # wait(), not in the socket, so nothing else would tell it to stop.
        # Measured without this line, a poll mid-stop holds silently for the rest
        # of its timeout and then loses the connection when the process exits.
        # The asking session reads that as a transport failure rather than as the
        # decline the contract promises it.
        with contextlib.suppress(Exception):
            self.server.application.state.asks.decline_all()
        if self.server.interaction_prototype is not None:
            with contextlib.suppress(Exception):
                self.server.interaction_prototype.stop()
        try:
            self._send(b'{"ok":true,"stopping":true}', "application/json")
            with contextlib.suppress(OSError, ValueError):
                self.wfile.flush()
        except (OSError, ValueError):
            # The request was accepted even if the peer vanished before it
            # could read the reply. Do not let that disconnect cancel the stop.
            pass
        finally:
            threading.Thread(target=self.server.shutdown, daemon=True).start()

    def do_GET(self) -> None:
        if not self._local_ok(allow_cross_site_navigation=True):
            self.send_error(403)
            return
        url = urlparse(self.path)
        if url.path == "/" and "next" not in parse_qs(url.query, keep_blank_values=True):
            page = (
                self.server.injected_page_bytes
                if self._direct_loopback()
                else self.server.page_bytes
            )
            self._send(page, "text/html; charset=utf-8")
        elif url.path.startswith("/assets/"):
            self._interaction_asset(url.path)
        elif not self._get_api(url):
            self.send_error(404)

    def _direct_loopback(self) -> bool:
        return (
            ipaddress.ip_address(self.client_address[0]).is_loopback
            and not self._proxied()
            and self._loopback_host(self.headers.get("Host") or "")
        )

    def _loopback_resource_ok(self) -> bool:
        site = (self.headers.get("Sec-Fetch-Site") or "").lower()
        return (
            self._direct_loopback() and site not in {"same-site", "cross-site"} and self._local_ok()
        )

    def _signed_in_reader(self) -> bool:
        """Whether a trusted login proxy on this machine names a reader the operator listed.

        Only with `--login-proxy` and `--allow-user`, and only for a loopback peer whose Host is
        an allowed name: the proxy connects from loopback, and a peer on any other interface
        could set the header itself. Exactly one header value, compared whole after the CLI's
        own normalization. Forwarding headers are never read here: the capture behind this,
        docs/captures/exe-dev/login-proxy-headers-2026-11-26.jsonl, shows a client's
        X-Forwarded-For and X-Real-IP reach Compass unchanged. A process on this machine can send
        the header too, but it already holds every power a direct loopback reader has, so the
        header gives it nothing new.
        """
        config = getattr(getattr(self.server, "application", None), "config", None)
        header = runtime_config.LOGIN_PROXY_USER_HEADERS.get(getattr(config, "login_proxy", ""))
        users = getattr(config, "allowed_users", ())
        if (
            header is None
            or not users
            or not ipaddress.ip_address(self.client_address[0]).is_loopback
        ):
            return False
        authority = self.headers.get("Host") or ""
        if not self._name_allowed(normalize_host(authority)) or (
            self._allowed_authority(authority) is None
        ):
            return False
        values = self.headers.get_all(header, [])
        if len(values) != 1:
            return False
        try:
            return runtime_config.normalize_allowed_user(values[0].strip(" \t")) in users
        except ValueError:
            return False

    def _reader_resource_ok(self) -> bool:
        """`_loopback_resource_ok`, or the same checks for a signed-in reader a login proxy names.

        The reader routes: what the board's own buttons spend or open. The native desktop, the
        terminal interaction and the status line's receipt stay `_loopback_resource_ok` alone,
        because they act on this machine's screen and processes rather than on the board.

        A signed-in reader must also send `Sec-Fetch-Site: same-origin`, not merely lack a
        cross-site value: the proxy's sign-in cookie rides a top-level link from another site, and
        on a browser without fetch metadata that link would otherwise pass for the board's own
        fetch on the GET routes, where no Origin is sent and one of them can spend a model call.
        """
        site = (self.headers.get("Sec-Fetch-Site") or "").lower()
        return self._loopback_resource_ok() or (
            self._signed_in_reader() and site == "same-origin" and self._local_ok()
        )

    def _proxied(self) -> bool:
        """Whether a proxy says it forwarded this request.

        A local reverse proxy connects from loopback and may pass the client's Host through,
        so neither the peer nor Host shows the request came from elsewhere. Only these do.
        """
        return any(
            name.lower() in self.PROXY_HEADERS or name.lower().startswith("x-forwarded-")
            for name in self.headers
        )

    def _resource_admitted(self) -> bool:
        """`_reader_resource_ok` for a POST, which a document navigation never carries."""
        return not self._is_document_navigation() and self._reader_resource_ok()

    def _refuse_resource(self) -> None:
        """Refuse a loopback-only POST, saying why when the request came from somewhere else.

        A board read through a login proxy or a `--host` bind passes admission, so its reader sees
        every button, and a bare 403 left the page to report a failed summary or an unreadable
        message instead. The reason is closed and the sentence fixed: neither echoes a header, and
        both are sent before the body is read, so availability and body validity stay undisclosed.
        A direct loopback request refused for its fetch metadata, or any navigation, keeps the bare
        403: those are another page's requests, not this board's reader.
        """
        if self._is_document_navigation() or self._direct_loopback():
            self._reject(403)
            return
        self._paseo_requested = False
        self._drain_body()
        self._send(
            json.dumps(
                {"ok": False, "reason": "loopback-only", "message": LOOPBACK_ONLY_SENTENCE}
            ).encode(),
            "application/json",
            403,
        )

    def _loopback_read_ok(self) -> bool:
        """`_loopback_resource_ok` for a GET a page fetches and never navigates to."""
        return (
            self._loopback_resource_ok()
            and not self._is_document_navigation()
            and not self._is_frame_navigation()
        )

    def _interaction_asset(self, path: str) -> None:
        if not self._loopback_resource_ok():
            self.send_error(403)
            return
        asset = {
            "/assets/xterm.js": ("xterm.js", "text/javascript"),
            "/assets/xterm.css": ("xterm.css", "text/css"),
        }.get(path)
        if self.server.interaction_prototype is None or asset is None:
            self.send_error(404)
            return
        name, content_type = asset
        try:
            vendor = Path(__file__).parent / "web" / "vendor"
            body = (vendor / name).read_bytes()
            sources = (vendor / "SOURCES.txt").read_text(encoding="utf-8")
            digests = re.findall(
                rf"^  (?:lib|css)/{re.escape(name)}\s+\d+ bytes\s+"
                r"sha384-\S+\s+sha256-([0-9a-f]{64})$",
                sources,
                re.MULTILINE,
            )
        except OSError:
            self.send_error(404)
            return
        except UnicodeError:
            self.send_error(503)
            return
        if len(digests) != 1 or hashlib.sha256(body).hexdigest() != digests[0]:
            self.send_error(503)
            return
        self._send(body, content_type)

    def _get_api(self, url: ParseResult) -> bool:
        """Route one GET API path, or return False so `do_GET` can 404 it.

        Split off the page arm rather than kept as one chain: adding the
        observer route took the single method to mccabe 11 against ruff's cap
        of 10, and this file has never needed a complexity exemption. The
        split keeps the next route free rather than buying it one.

        The exact matches are a table now, for the reason `do_POST` gives at
        its own: adding `/api/annotations` took the ladder back to 11, and a
        table adds the route after it for nothing. The two prefix arms stay
        ahead of it so they cannot be shadowed by an exact key.
        """
        if url.path.startswith("/api/interaction/"):
            self._interaction_get(url)
            return True
        if url.path.startswith("/api/ask/"):
            self._ask_poll(url.path[len("/api/ask/") :])
            return True
        # Two tables, split by whether the handler reads the query rather than
        # by anything about the route, so neither grows a branch per entry.
        with_url = {
            "/api/data": self._data,
            "/api/session": self._session,
            "/api/paseo/session": self._paseo,
            "/api/paseo/checks": self._paseo,
            "/api/live-monitor": self._live_monitor_state,
            "/api/auto-steer": self._auto_steer_state,
            "/api/summary": self._summary_get,
            "/api/sessions": self._sessions,
            "/api/observe": self._observe,
            "/api/project-context": self._project_context,
            "/api/session-record": self._session_record,
            "/api/reading-long-plan": self._reading_long_plan,
            "/api/reading-long-history": self._reading_long_history,
        }.get(url.path)
        if with_url is not None:
            with_url(url)
            return True
        bare = {
            "/api/overlays": self._overlays,
            "/api/cleared": self._cleared,
            "/api/annotations": self._annotations,
            "/api/settings": self._settings_get,
            "/api/plan": self._plan_get,
            "/api/stream": self._stream,
            "/api/health": self._health,
        }.get(url.path)
        if bare is None:
            return False
        bare()
        return True

    def _interaction_get(self, url: ParseResult) -> None:
        prototype = self.server.interaction_prototype
        if prototype is None:
            # Run-wide, and published by the 404 already: answered before the guard so a
            # reader it refuses is still told the terminal is off, not that it failed.
            self.send_error(404)
            return
        # Live terminal output, so loopback-only like `_interaction_asset`, and never a
        # navigation: `do_GET` relaxes its check for a cross-site tab, which nothing here is.
        if not self._loopback_read_ok():
            self.send_error(403)
            return
        route = url.path[len("/api/interaction/") :]
        query = parse_qs(url.query)
        if route == "origin":
            self._interaction_origin(prototype, query)
            return
        if query:
            self._reject(400)
            return
        if route == "stream":
            self._interaction_stream_bounded(prototype)
            return
        handler = {"state": prototype.state, "view": prototype.view}.get(route)
        if handler is None:
            self.send_error(404)
            return
        result = handler(self.server.server_port)
        self._send(json.dumps(result, separators=(",", ":")).encode(), "application/json")

    def _interaction_origin(
        self, prototype: InteractionPrototype, query: dict[str, list[str]]
    ) -> None:
        if set(query) != {"harness", "sid"}:
            self._reject(400)
            return
        harness, sid = query["harness"], query["sid"]
        if len(harness) != 1 or len(sid) != 1 or not harness[0] or not sid[0]:
            self._reject(400)
            return
        result = prototype.resolve_session(self.server.server_port, f"{harness[0]}:{sid[0]}")
        self._send(json.dumps(result, separators=(",", ":")).encode(), "application/json")

    def _interaction_stream_bounded(self, prototype: InteractionPrototype) -> None:
        slots = self.server.interaction_stream_slots
        if not slots.acquire(blocking=False):
            # A refusal, not a queue, as `/api/stream` refuses past its budget.
            self._reject(503)
            return
        try:
            self._interaction_stream(prototype)
        finally:
            slots.release()

    def _interaction_stream(self, prototype: InteractionPrototype) -> None:
        """Upgrade one output-only socket; any client frame revokes the connection.

        A write to a peer that stopped reading gives up at the handler's socket timeout, so
        a stalled viewer releases its slot instead of holding it.
        """
        if self.headers.get("Upgrade", "").lower() != "websocket":
            self._reject(426)
            return
        connections = (
            value.strip() for value in self.headers.get("Connection", "").lower().split(",")
        )
        if "upgrade" not in connections or self.headers.get("Sec-WebSocket-Version") != "13":
            self._reject(400)
            return
        accept = _websocket_accept(self.headers.get("Sec-WebSocket-Key", ""))
        if accept is None:
            self._reject(400)
            return
        self.send_response(101)
        self.send_header(
            "Content-Security-Policy",
            "frame-ancestors 'none'; object-src 'none'; base-uri 'none'",
        )
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", accept)
        self.end_headers()
        self.close_connection = True
        sequence = 0
        try:
            while True:
                readable, _, _ = select.select([self.connection], [], [], 0)
                if readable:
                    self.connection.recv(2)
                    reason = b"read-only-capability"
                    payload = (1008).to_bytes(2, "big") + reason
                    _write_in_slices(self.connection.sendall, _websocket_frame(8, payload))
                    break
                frame = prototype.wait_stream(self.server.server_port, sequence, 0.2)
                if frame.get("state") != "streamed":
                    payload = json.dumps(frame, separators=(",", ":")).encode()
                    _write_in_slices(self.connection.sendall, _websocket_frame(1, payload))
                    break
                next_sequence = frame.get("sequence")
                if isinstance(next_sequence, int) and next_sequence > sequence:
                    payload = json.dumps(frame, separators=(",", ":")).encode()
                    _write_in_slices(self.connection.sendall, _websocket_frame(1, payload))
                    sequence = next_sequence
        except (ConnectionError, OSError, ValueError):
            pass

    def _events(self, harness: str) -> None:
        """A harness's lifecycle events, forwarded by its own hook.

        The harness comes from the route, never from the body: a payload field
        naming its own source would let one adapter's token post as any harness.
        The route alone proves nothing about the caller, so the capability is
        checked as well, which is the difference between this and `/api/notify`.

        Order is deliberate. Unknown route first, so an unsupported harness is a
        404 and not an authentication oracle. Then the capability. Then the rate
        ceiling, which is independent of the token because a looping adapter holds
        a valid one by definition. Then the length, before any read.
        """
        coordinator = self.server.observation
        if coordinator is None or harness not in runtime_events.IDENTITY_NORMALIZERS:
            self._reject(404)
            return
        if not coordinator.authorized(harness, self.headers.get("X-Compass-Capability")):
            self._reject(403)
            return
        if not coordinator.within_budget(harness):
            self._reject(429)
            return
        config = self.server.application.config
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= config.event_body_cap_bytes:
            self._reject(413)
            return
        try:
            payload = json.loads(self._read_body(length) or b"{}")
        except (ValueError, json.JSONDecodeError, RecursionError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        outcome = coordinator.submit(harness, payload)
        # Always 200, even for a rejected envelope. The hook must not learn to
        # retry, and must never be the reason an agent session stalls; the
        # outcome string is for diagnostics.
        self._send(
            json.dumps({"ok": True, "outcome": outcome}, separators=(",", ":")).encode(),
            "application/json",
        )

    def _focus(self) -> None:
        """Raise the terminal one session is running in. Answers one boolean.

        The check order differs from `/api/events/<harness>` deliberately, and
        the difference is the whole security property. That route 404s an unknown
        harness BEFORE consulting the capability, because a harness name is
        public and an unsupported one is not an authentication oracle. **A
        session id is not public.** So here the capability comes first, then the
        rate ceiling, then the session lookup — getting it backwards would turn
        this route into an oracle for which sessions exist.

        The ceiling is claimed AFTER the body is read rather than before it, and
        that ordering is load-bearing too: `_read_body` is a blocking read that
        a peer sending a `Content-Length` and then trickling its body can keep
        going until REQUEST_DEADLINE_SEC, so claiming the one-slot gate first
        let that peer hold focus shut for as long as it kept sending. Reading
        first takes no process-wide state on a request that may never finish,
        and the gate still precedes the raise,
        which is what "a repeated or looped request cannot repeat the raise"
        actually asks for. Nothing about the body distinguishes one session from
        another, so moving it ahead of the ceiling adds no oracle.

        The body names a session and a harness and never a target: the target
        comes from an authenticated event, and nothing in this body reaches an
        argv position. The answer is a single boolean, so an unknown session, a
        session with no terminal, a declined lookup and a failed command are all
        the same answer to a caller.
        """
        application = self.server.application
        config = application.config
        coordinator = self.server.observation
        if coordinator is None or not config.focus_enabled:
            # 503 rather than 404, for `/api/dismiss`'s reason: under `--no-focus`
            # or `--no-events` the route exists and the feature does not, and a
            # 404 would read as a build too old to have it. It leaks nothing
            # about sessions, being a run-wide fact.
            self._reject(503)
            return
        if not self._loopback_resource_ok():
            self._post_admission_refusal()
            return
        if not coordinator.focus_authorized(self.headers.get("X-Compass-Capability")):
            self._drain_body()
            self._send(
                json.dumps(
                    {
                        "ok": False,
                        "reason": "stale-capability",
                        "message": "Raise refused: the dashboard restarted. Reload the page.",
                    }
                ).encode(),
                "application/json",
                code=403,
            )
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= config.focus_body_cap_bytes:
            self._reject(413)
            return
        try:
            payload = json.loads(self._read_body(length) or b"{}")
        except (ValueError, json.JSONDecodeError, RecursionError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        harness, sid = payload.get("harness"), payload.get("sid")
        if not coordinator.claim_focus():
            # The floor and the in-flight gate together: a repeated or looped
            # request cannot repeat the raise.
            self._reject(429)
            return
        try:
            target = (
                coordinator.focus_target(harness, sid)
                if isinstance(harness, str) and isinstance(sid, str)
                else None
            )
            focused = target is not None and coordinator.raise_focus(target)
        finally:
            coordinator.release_focus()
        self._send(
            json.dumps({"focused": focused}, separators=(",", ":")).encode(),
            "application/json",
        )

    def do_POST(self) -> None:
        self._body_consumed = 0
        if "Transfer-Encoding" in self.headers:
            self._refuse_transfer_coding()
            return
        if not self._local_ok():
            self._post_admission_refusal()
            return
        path = urlparse(self.path).path
        # Prefix-matched, so it cannot join the exact-match table below.
        if path.startswith("/api/events/"):
            self._events(path[len("/api/events/") :])
            return
        if path.startswith("/api/interaction/"):
            self._interaction_post(path[len("/api/interaction/") :])
            return
        # A table rather than a ladder of ifs: every entry is one route to one
        # handler, and the ladder had grown to the point where the last branch
        # carried a whole request body inline while the ones above it did not.
        route = {
            "/api/shutdown": self._shutdown,
            "/api/usage": self._usage_receipt,
            "/api/usage/claude": self._claude_usage_receipt,
            "/api/dismiss": self._dismiss,
            "/api/tripwire": self._tripwire,
            "/api/annotate": self._annotate,
            "/api/direction": self._direction,
            "/api/correction": self._correction,
            "/api/correction/copied": self._correction_copied,
            "/api/reading": self._reading,
            "/api/reading/cancel": self._reading_cancel,
            "/api/reading-long-discard": self._reading_long_discard,
            "/api/goal/find": self._goal_find,
            "/api/live-monitor": self._live_monitor,
            "/api/auto-steer": self._auto_steer,
            "/api/auto-steer/offer": self._auto_steer_offer,
            "/api/auto-steer/claim": self._auto_steer_claim,
            "/api/auto-steer/confirm": self._auto_steer_confirm,
            "/api/summary": self._summary,
            "/api/summary/cancel": self._summary_cancel,
            "/api/summary/delete": self._summary_delete,
            "/api/focus": self._focus,
            "/api/ask": self._ask,
            "/api/ask/withdraw": self._withdraw,
            "/api/answer": self._answer,
            "/api/notify": self._notify,
            "/api/lane": self._lane,
            "/api/settings": self._settings_post,
        }.get(path)
        if route is None:
            self._reject(404)
            return
        route()

    def _tunnel_port_mismatch(self) -> bool:
        if not (
            self._single_admission_headers()
            and self._direct_loopback()
            and self._development_authority_ok()
        ):
            return False
        authority = (self.headers.get("Host") or "").strip(" \t")
        origin = self.headers.get("Origin") or ""
        try:
            parsed = urlparse(origin)
            port = parsed.port if parsed.port is not None else 80
        except ValueError:
            return False
        # A diagnosis only, never an admission exception. Reflect no supplied authority.
        return (
            origin == "http://" + parsed.netloc
            and parsed.netloc == authority
            and "@" not in authority
            and 0 < port <= 65535
            and port != self.server.server_port
        )

    def _post_admission_refusal(self) -> None:
        self._paseo_requested = False
        if not self._tunnel_port_mismatch():
            self._drain_body()
            self._send(
                json.dumps(
                    {
                        "ok": False,
                        "reason": "admission-refused",
                        "message": (
                            "Compass refused this request: board actions require "
                            "direct loopback access from the same origin."
                        ),
                    }
                ).encode(),
                "application/json",
                code=403,
            )
            return
        self._drain_body()
        self._send(
            json.dumps(
                {
                    "ok": False,
                    "reason": "tunnel-port-mismatch",
                    "message": (
                        "For an ssh -L tunnel, the local port must match the Compass server's port."
                    ),
                }
            ).encode(),
            "application/json",
            403,
        )

    def _interaction_post(self, route: str) -> None:
        prototype = self.server.interaction_prototype
        if prototype is None:
            self._reject(404)  # run-wide, as `_interaction_get` answers it
            return
        if not self._loopback_resource_ok():
            self._reject(403)
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= 8_192:
            self._reject(413)
            return
        try:
            body = json.loads(self._read_body(length) or b"null")
        except (ValueError, json.JSONDecodeError, RecursionError):
            body = None
        if not isinstance(body, dict):
            self._reject(400)
            return
        handler = {
            "register": self._interaction_register,
            "renew": self._interaction_renew,
            "probe-unregistered": self._interaction_probe,
            "probe-spoofed": self._interaction_probe_spoofed,
            "control": self._interaction_reject_control,
            "input": self._interaction_reject_control,
            "expire": self._interaction_expire,
            "disconnect": self._interaction_disconnect,
            "reconnect": self._interaction_reconnect,
            "reset": self._interaction_reset,
        }.get(route)
        if handler is None:
            self._reject(404)
            return
        result = handler(prototype, body)
        if result is None:
            self._reject(400)
            return
        self._send(json.dumps(result, separators=(",", ":")).encode(), "application/json")

    def _interaction_register(
        self, prototype: InteractionPrototype, body: dict[str, Any]
    ) -> dict[str, Any] | None:
        if set(body) != {"registration_token", "compass_session_id", "origin"}:
            return None
        token, session_id = body.get("registration_token"), body.get("compass_session_id")
        if not isinstance(token, str) or not isinstance(session_id, str):
            return None
        return prototype.register(token, session_id, body.get("origin"), now=time.monotonic())

    def _interaction_renew(
        self, prototype: InteractionPrototype, body: dict[str, Any]
    ) -> dict[str, Any] | None:
        if set(body) != {"origin_id", "lease_token"}:
            return None
        origin_id, lease_token = body.get("origin_id"), body.get("lease_token")
        if not isinstance(origin_id, str) or not isinstance(lease_token, str):
            return None
        return prototype.renew(origin_id, lease_token, now=time.monotonic())

    def _interaction_reject_control(
        self, _prototype: InteractionPrototype, _body: dict[str, Any]
    ) -> dict[str, str]:
        return {"state": "refused", "reason": "read-only-capability"}

    def _interaction_probe(
        self, prototype: InteractionPrototype, body: dict[str, Any]
    ) -> dict[str, Any] | None:
        return prototype.probe_unregistered() if not body else None

    def _interaction_probe_spoofed(
        self, prototype: InteractionPrototype, body: dict[str, Any]
    ) -> dict[str, Any] | None:
        return prototype.probe_spoofed() if not body else None

    def _interaction_expire(
        self, prototype: InteractionPrototype, body: dict[str, Any]
    ) -> dict[str, Any] | None:
        return prototype.expire(self.server.server_port) if not body else None

    def _interaction_disconnect(
        self, prototype: InteractionPrototype, body: dict[str, Any]
    ) -> dict[str, Any] | None:
        return prototype.disconnect(self.server.server_port) if not body else None

    def _interaction_reconnect(
        self, prototype: InteractionPrototype, body: dict[str, Any]
    ) -> dict[str, Any] | None:
        return prototype.reconnect(self.server.server_port) if not body else None

    def _interaction_reset(
        self, prototype: InteractionPrototype, body: dict[str, Any]
    ) -> dict[str, Any] | None:
        return prototype.reset(self.server.server_port) if not body else None

    def log_message(self, *args: Any) -> None:
        pass  # keep the terminal quiet


class CompassHTTPServer(http_server.BoardServer):
    """The board's server: `BoardServer` answering with this module's handler."""

    handler_class = _RequestHandler
