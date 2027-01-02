"""`replay.py` serves only a marked copy of a Compass home, refuses every write and every model
call while it does, fails a run that attempted a model call, and writes a summary whose format
stays put. The board here is a tiny fake package and the card renderer is stubbed; every session
is synthetic."""

from __future__ import annotations

import contextlib
import io
import json
import os
import signal
import socket
import stat
import subprocess
import sys
import textwrap
import time
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / ".claude/skills/burndown/scripts"))
# `python3 -m unittest scripts.tests.<module>` from the repository root needs the support module.
sys.path.insert(0, str(Path(__file__).resolve().parent))

import replay

if TYPE_CHECKING:
    from tests.burndown_support import REPO_ROOT, TempDirTest
else:
    from burndown_support import REPO_ROOT, TempDirTest

SID = "aaaa1111-0000-4000-8000-000000000001"
PREFIX = SID[:8]
PROJECT = "/work/example"
READ_AT = 1_800_000_000.0

FAKE_POLICY = """
class GuardedModel:
    def __init__(self, config, model, clock=None, **kwargs):
        self.model = model

    def __call__(self, *args):
        return self.model(*args)
"""

FAKE_SUMMARY = """
class GuardedSummaryModel:
    def __init__(self, application, job, model, *, deadline):
        self.model = model

    def __call__(self, prompt, *, output_cap_bytes):
        return self.model(prompt, output_cap_bytes=output_cap_bytes)
"""

FAKE_CLI = """
import json, os, socketserver
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from compass_runtime import reading_policy
from compass_runtime.summary_jobs import GuardedSummaryModel

try:
    from compass_runtime import guarded_model
except ImportError:
    guarded_model = reading_policy

ANSWERS = Path(os.environ["FAKE_ANSWERS"])


def note(name, text):
    with (ANSWERS / name).open("a") as handle:
        handle.write(text + "\\n")


def main(argv):
    port = int(argv[argv.index("--port") + 1])
    note("argv", json.dumps(argv))
    if os.environ.get("FAKE_MODEL_CALL"):
        def real(*args, **kwargs):
            note("model-ran", "ran")
            return "a reading", "ok"
        if os.environ["FAKE_MODEL_CALL"] == "summary":
            model = GuardedSummaryModel(None, None, real, deadline=10)
            result = model("prompt", output_cap_bytes=256)
            note("denied", str(result == ("", "unavailable")))
        else:
            guarded_model.GuardedModel(None, real, None, provider="claude", unasked=True)("prompt")

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            note("methods", "GET " + self.path)
            path, _, query = self.path.partition("?")
            name = {
                "/api/sessions": "sessions",
                "/api/data": "data",
                "/api/plan": "plan",
                "/api/session-record": "record",
                "/api/paseo/session": "paseo",
            }.get(path)
            if path == "/api/project-context":
                name = "context-session" if "session=" in query else "context-project"
            body = (ANSWERS / f"{name}.json").read_bytes() if name else b"{}"
            self.send_response(200 if name else 404)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            note("posted", self.path)
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    class Server(ThreadingHTTPServer):
        # Like http_api's server: the base server_bind resolves 127.0.0.1 with getfqdn, a reverse
        # lookup that the macOS runners answer slowly enough to outlast wait_ready's 30 seconds.
        def server_bind(self):
            socketserver.TCPServer.server_bind(self)
            self.server_name, self.server_port = self.server_address[:2]

    Server(("127.0.0.1", port), Handler).serve_forever()
"""

CARD = {
    "sid": SID,
    "word": "On track",
    "pill": "",
    "card": "Is it on track?\nOn track\nThe tests pass.",
    "requests": [
        "GET /api/data -> 200",
        "POST /api/session-summary -> refused",
    ],
}

SUMMARY = """\
model calls attempted: 0
===== aaaa1111
stored reading: read_at 08:00:00 | analysis on_track ['tests pass']
stale: False | withheld: None | evidence_through 07:59:00 vs newest page fact 07:59:30 (1 facts)
BOARD word/pill: On track / -
BOARD card:
  Is it on track?
  On track
  The tests pass.
BOARD posts refused: POST /api/session-summary -> refused
SERVER next_step: {"sentence": "Open the pull request."}
"""


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def answers(root: Path) -> Path:
    """The fake board's GET answers and a frozen home, for one synthetic session."""
    folder = root / "answers"
    folder.mkdir()
    row = {"sid": SID, "harness": "claude", "project": PROJECT, "project_key": PROJECT}
    files: dict[str, Any] = {
        "sessions": {"sessions": [row]},
        "data": {"generated": READ_AT + 60, "sessions": [row]},
        "plan": {},
        "record": {"entries": []},
        "context-project": {"semantic": {}},
        "context-session": {
            "semantic": {
                "facts": [
                    {"at": READ_AT - 30, "source_session": {"sid": PREFIX}},
                    {"at": READ_AT + 999, "source_session": {"sid": "someone-else"}},
                ]
            }
        },
        "paseo": {
            "drift_view": {
                "stale": False,
                "analysis": {"level": "on_track", "reasons": ["tests pass"]},
            },
            "session": {"annotation_reading_withheld_reason": None},
            "next_step": {"sentence": "Open the pull request."},
        },
    }
    for name, value in files.items():
        (folder / f"{name}.json").write_text(json.dumps(value), encoding="utf-8")
    return folder


def frozen_home(root: Path) -> Path:
    home = root / "frozen"
    home.mkdir()
    entry = {
        "sid": PREFIX,
        "assessment": {"read_at": READ_AT, "evidence_through": READ_AT - 60},
    }
    (home / "compass-annotations.json").write_text(
        json.dumps({"entries": [entry]}), encoding="utf-8"
    )
    (home / "compass-annotations.json").chmod(0o444)
    home.chmod(0o555)
    return home


def fake_tree(root: Path) -> Path:
    tree = root / "tree"
    package = tree / replay.SKILL_DIR / "compass_runtime"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "reading_policy.py").write_text("", encoding="utf-8")
    (package / "guarded_model.py").write_text(textwrap.dedent(FAKE_POLICY), encoding="utf-8")
    (package / "summary_jobs.py").write_text(textwrap.dedent(FAKE_SUMMARY), encoding="utf-8")
    (package / "cli.py").write_text(textwrap.dedent(FAKE_CLI), encoding="utf-8")
    return tree


def kill_group(pgid: int) -> None:
    with contextlib.suppress(ProcessLookupError):
        os.killpg(pgid, signal.SIGKILL)


@contextlib.contextmanager
def utc() -> Any:
    old = os.environ.get("TZ")
    os.environ["TZ"] = "UTC"
    time.tzset()
    try:
        yield
    finally:
        if old is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = old
        time.tzset()


class ReplayTest(TempDirTest):
    def setUp(self) -> None:
        super().setUp()
        self.answers = answers(self.root)
        self.frozen = frozen_home(self.root)
        # A read-only home would keep the temporary directory from being removed.
        self.addCleanup(lambda: self.frozen.chmod(0o755))
        env = {"FAKE_ANSWERS": str(self.answers), "COMPASS_HOME": str(self.root / "live")}
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("FAKE_MODEL_CALL", None)

    def copy(self, name: str = "copy") -> Path:
        dest = self.root / name
        replay.copy_home(self.frozen, dest)
        return dest

    def note(self, name: str) -> list[str]:
        path = self.answers / name
        return path.read_text(encoding="utf-8").splitlines() if path.exists() else []


class HomeCopyTest(ReplayTest):
    def test_copy_makes_a_writable_marked_copy_and_leaves_the_frozen_home_alone(self) -> None:
        copy = self.copy()
        self.assertTrue((copy / replay.MARKER).is_file())
        self.assertTrue(os.access(copy / "compass-annotations.json", os.W_OK))
        self.assertFalse(stat.S_IMODE(self.frozen.stat().st_mode) & 0o200)
        self.assertEqual(replay.check_copy(copy)["source"], str(self.frozen.resolve()))
        with self.assertRaisesRegex(replay.ReplayError, "already exists"):
            replay.copy_home(self.frozen, copy)

    def test_a_home_that_is_not_a_copy_is_refused(self) -> None:
        with self.assertRaisesRegex(replay.ReplayError, "not a copy"):
            replay.check_copy(self.frozen)

    def test_the_live_home_is_refused_even_with_a_marker(self) -> None:
        live = self.copy("live")
        with self.assertRaisesRegex(replay.ReplayError, "live Compass home"):
            replay.check_copy(live)

    def test_a_copy_already_served_is_refused(self) -> None:
        copy = self.copy()
        marker = json.loads((copy / replay.MARKER).read_text(encoding="utf-8"))
        marker["served_at"] = 1.0
        (copy / replay.MARKER).write_text(json.dumps(marker), encoding="utf-8")
        with self.assertRaisesRegex(replay.ReplayError, "already served"):
            replay.check_copy(copy)

    def test_output_inside_a_repository_is_refused(self) -> None:
        with self.assertRaisesRegex(replay.ReplayError, "real session data stays out"):
            replay.check_outside([REPO_ROOT / "replay-out"], [REPO_ROOT])
        replay.check_outside([self.root / "out"], [REPO_ROOT])

    def test_run_refuses_output_inside_the_panel_repository(self) -> None:
        plugins = self.root / "plugins"
        plugins.mkdir()
        err = io.StringIO()
        argv = ["run", "--repo", str(REPO_ROOT), "--commit", "HEAD", "--home", str(self.copy())]
        argv += ["--port", str(free_port()), "--out", str(plugins / "out"), "--sid", PREFIX]
        argv += ["--panel-repo", str(plugins), "--panel-commit", "HEAD"]
        with (
            mock.patch.object(replay, "prepare_tree") as tree,
            mock.patch.dict(os.environ, {"BURNDOWN_PROFILE": "paseo-plugins"}),
            contextlib.redirect_stderr(err),
        ):
            self.assertEqual(replay.main(argv), 2)
        tree.assert_not_called()
        self.assertIn("real session data stays out", err.getvalue())

    def test_run_refuses_an_uncopied_home_before_it_archives_anything(self) -> None:
        err = io.StringIO()
        argv = ["run", "--repo", str(REPO_ROOT), "--commit", "HEAD", "--home", str(self.frozen)]
        argv += ["--port", str(free_port()), "--out", str(self.root / "out"), "--sid", PREFIX]
        with mock.patch.object(replay, "prepare_tree") as tree, contextlib.redirect_stderr(err):
            self.assertEqual(replay.main(argv), 2)
        tree.assert_not_called()
        self.assertIn("not a copy", err.getvalue())


class WaitReadyTest(TempDirTest):
    def test_a_board_that_never_answers_is_refused_with_its_last_error_and_output(self) -> None:
        out = self.root / "out"
        out.mkdir()
        (out / "serve.out").write_text("board started\nstill importing\n", encoding="utf-8")
        board = mock.Mock(spec=subprocess.Popen)
        board.poll.return_value = None
        # A clock that only moves when the wait sleeps, so the two seconds cost nothing.
        waits: list[float] = []
        clock = SimpleNamespace(monotonic=lambda: sum(waits), sleep=waits.append)
        with (
            mock.patch.object(replay, "time", clock),
            self.assertRaises(replay.ReplayError) as refused,
        ):
            replay.wait_ready(board, free_port(), 2, out)
        message = str(refused.exception)
        self.assertEqual(waits, [1, 1])
        self.assertIn("within 2 s; the last attempt raised", message)
        self.assertIn("--- serve.out ---\nboard started\nstill importing", message)
        self.assertNotIn("serve.log", message)

        # A board that takes a request and never answers costs each attempt its own five
        # seconds, and the last attempt is the one under way when the wait's time runs out.
        waits.clear()

        def hang(_port: int, _route: str, timeout: float) -> bytes:
            waits.append(timeout)
            if len(waits) > 20:
                self.fail("the wait went on past its deadline")
            raise TimeoutError

        with (
            mock.patch.object(replay, "time", clock),
            mock.patch.object(replay, "get", hang),
            self.assertRaisesRegex(replay.ReplayError, "within 8 s"),
        ):
            replay.wait_ready(board, free_port(), 8, out)
        self.assertEqual(waits, [5, 1, 5, 1])


class GuardTest(ReplayTest):
    REAL_TIME_TESTS = True  # starts the fake board as a real process and waits for its port

    def test_a_post_is_refused_before_the_board_sees_it(self) -> None:
        out, port = self.root / "out", free_port()
        out.mkdir()
        tree = fake_tree(self.root)
        with replay.serving(tree / replay.SKILL_DIR, self.copy(), port, out, []) as board:
            replay.wait_ready(board, port, 30, out)
            request = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/session-summary", data=b"{}", method="POST"
            )
            with self.assertRaises(urllib.error.HTTPError) as refused:
                urllib.request.urlopen(request, timeout=10)  # noqa: S310 (loopback)
            self.assertEqual(refused.exception.code, 405)
            self.assertEqual(json.loads(replay.get(port, "/api/plan")), {})
        self.assertEqual(self.note("posted"), [])
        self.assertEqual(replay.count(out / "serve.log", "write_refused"), 1)
        self.assertFalse(replay.port_in_use(port))

    def test_sigterm_to_the_replay_stops_the_board_and_frees_its_port(self) -> None:
        out, port = self.root / "out", free_port()
        out.mkdir()
        tree = fake_tree(self.root)
        driver = self.root / "driver.py"
        driver.write_text(
            textwrap.dedent(f"""
                import sys, time
                from pathlib import Path
                sys.path.insert(0, {str(replay.SCRIPTS)!r})
                import replay
                args = (Path({str(tree / replay.SKILL_DIR)!r}), Path({str(self.copy())!r}))
                with replay.serving(*args, {port}, Path({str(out)!r}), []) as board:
                    replay.wait_ready(board, {port}, 30, Path({str(out)!r}))
                    print(board.pid, flush=True)
                    time.sleep(120)
            """),
            encoding="utf-8",
        )
        child = subprocess.Popen([sys.executable, str(driver)], stdout=subprocess.PIPE, text=True)
        self.addCleanup(child.kill)
        assert child.stdout is not None
        board = int(child.stdout.readline())
        self.addCleanup(kill_group, board)
        child.send_signal(signal.SIGTERM)
        self.assertNotEqual(child.wait(timeout=60), 0)
        with self.assertRaises(ProcessLookupError):
            os.killpg(board, 0)
        self.assertFalse(replay.port_in_use(port))

    def run_replay(self, out: Path, tree: Path | None = None) -> tuple[int, str]:
        argv = ["run", "--repo", str(REPO_ROOT), "--commit", "HEAD", "--home", str(self.copy())]
        argv += ["--port", str(free_port()), "--out", str(out), "--sid", PREFIX]
        argv += ["--now", str(READ_AT + 60), "--start-timeout", "30"]
        printed = io.StringIO()
        with (
            mock.patch.object(replay, "prepare_tree", return_value=tree or fake_tree(self.root)),
            mock.patch.object(replay, "render_card", return_value=CARD) as render,
            mock.patch.dict(os.environ, {"BURNDOWN_PROFILE": "compass"}),
            contextlib.redirect_stdout(printed),
            utc(),
        ):
            code = replay.main(argv)
        render.assert_called_once()
        self.assertEqual(render.call_args.args[3], READ_AT + 60)
        return code, printed.getvalue()

    def pre_summary_tree(self) -> Path:
        tree = fake_tree(self.root)
        package = tree / replay.SKILL_DIR / "compass_runtime"
        (package / "summary_jobs.py").unlink()
        cli = FAKE_CLI.replace("from compass_runtime.summary_jobs import GuardedSummaryModel", "")
        (package / "cli.py").write_text(textwrap.dedent(cli), encoding="utf-8")
        return tree

    def test_the_reader_can_replay_an_archive_from_before_summaries(self) -> None:
        code, printed = self.run_replay(self.root / "out", self.pre_summary_tree())
        self.assertEqual(code, 0)
        self.assertIn("model calls attempted: 0", printed)

    def test_the_reader_still_gets_a_reading_refusal_in_a_pre_summary_archive(self) -> None:
        with mock.patch.dict(os.environ, {"FAKE_MODEL_CALL": "1"}):
            code, printed = self.run_replay(self.root / "out", self.pre_summary_tree())
        self.assertEqual(code, 1)
        self.assertIn("model calls attempted: 1", printed)
        self.assertEqual(self.note("model-ran"), [])

    def test_the_reader_gets_a_startup_refusal_for_an_unguardable_summary_module(self) -> None:
        tree = self.pre_summary_tree()
        (tree / replay.SKILL_DIR / "compass_runtime" / "summary_jobs.py").touch()
        out, port = self.root / "out", free_port()
        out.mkdir()
        with (
            replay.serving(tree / replay.SKILL_DIR, self.copy(), port, out, []) as board,
            self.assertRaises(replay.ReplayError),
        ):
            replay.wait_ready(board, port, 30, out)
        self.assertEqual(self.note("argv"), [])
        self.assertTrue(
            "no summary_jobs.GuardedSummaryModel to guard" in (out / "serve.out").read_text()
        )

    def test_a_clean_run_captures_with_gets_only_and_writes_the_summary(self) -> None:
        out = self.root / "out"
        code, printed = self.run_replay(out)
        self.assertEqual(code, 0, printed)
        self.assertEqual((out / "summary.txt").read_text(encoding="utf-8"), SUMMARY)
        self.assertIn("model calls attempted: 0", printed)
        methods = self.note("methods")
        self.assertTrue(methods)
        self.assertTrue(all(m.startswith("GET ") for m in methods))
        argv = json.loads(self.note("argv")[0])
        self.assertIn("--no-update-check", argv)
        self.assertIn("--no-usage", argv)
        record = json.loads((out / "run.json").read_text(encoding="utf-8"))
        self.assertEqual((record["model_calls"], record["failed"]), (0, []))
        index = json.loads((out / "cap" / "index.json").read_text(encoding="utf-8"))
        self.assertIn("/api/data", index)

    def test_a_model_call_attempt_is_refused_counted_and_fails_the_run(self) -> None:
        out = self.root / "out"
        with mock.patch.dict(os.environ, {"FAKE_MODEL_CALL": "1"}):
            code, printed = self.run_replay(out)
        self.assertEqual(code, 1)
        self.assertEqual(self.note("model-ran"), [])
        self.assertIn("FAILED: the board attempted 1 model call(s)", printed)
        summary = (out / "summary.txt").read_text(encoding="utf-8")
        self.assertTrue(summary.startswith("model calls attempted: 1\n"))
        record = json.loads((out / "run.json").read_text(encoding="utf-8"))
        self.assertEqual(record["model_calls"], 1)
        log = [json.loads(line) for line in (out / "serve.log").read_text().splitlines()]
        refused = [r for r in log if r.get("model_call_refused")]
        self.assertEqual((refused[0]["provider"], refused[0]["unasked"]), ("claude", True))

    def test_the_reader_is_still_refused_a_model_call_in_an_archive_from_before_the_move(
        self,
    ) -> None:
        tree = fake_tree(self.root)
        package = tree / replay.SKILL_DIR / "compass_runtime"
        (package / "guarded_model.py").replace(package / "reading_policy.py")
        with mock.patch.dict(os.environ, {"FAKE_MODEL_CALL": "1"}):
            code, printed = self.run_replay(self.root / "out", tree)
        self.assertEqual(code, 1)
        self.assertIn("model calls attempted: 1", printed)
        self.assertEqual(self.note("model-ran"), [])

    def test_the_reader_gets_a_startup_refusal_when_no_module_has_the_guarded_model(self) -> None:
        tree = fake_tree(self.root)
        (tree / replay.SKILL_DIR / "compass_runtime" / "guarded_model.py").write_text(
            "", encoding="utf-8"
        )
        out, port = self.root / "out", free_port()
        out.mkdir()
        with (
            replay.serving(tree / replay.SKILL_DIR, self.copy(), port, out, []) as board,
            self.assertRaises(replay.ReplayError),
        ):
            replay.wait_ready(board, port, 30, out)
        self.assertEqual(self.note("argv"), [])

    def test_the_reader_sees_one_refusal_and_no_provider_call_for_a_summary_without_post(
        self,
    ) -> None:
        out = self.root / "out"
        with mock.patch.dict(os.environ, {"FAKE_MODEL_CALL": "summary"}):
            code, printed = self.run_replay(out)
        record = json.loads((out / "run.json").read_text(encoding="utf-8"))
        self.assertEqual((record["model_calls"], len(self.note("model-ran"))), (1, 0))
        self.assertEqual((code, record["writes_refused"]), (1, 0))
        self.assertEqual(self.note("denied"), ["True"])
        log = [json.loads(line) for line in (out / "serve.log").read_text().splitlines()]
        refused = [row for row in log if row.get("model_call_refused")]
        self.assertEqual(len(refused), 1)
        self.assertTrue(refused[0]["provider"] == "claude")
        self.assertIs(refused[0]["unasked"], False)
        self.assertIn("FAILED: the board attempted 1 model call(s)", printed)

    def test_the_baseline_diff_names_what_changed(self) -> None:
        first, second = self.root / "first", self.root / "second"
        self.run_replay(first)
        changed = dict(CARD, word="Off track")
        with mock.patch.object(replay, "render_card", return_value=changed):
            argv = ["run", "--repo", str(REPO_ROOT), "--commit", "HEAD"]
            argv += ["--home", str(self.copy("copy2")), "--port", str(free_port())]
            argv += ["--out", str(second), "--sid", PREFIX, "--baseline", str(first)]
            with (
                mock.patch.object(replay, "prepare_tree", return_value=self.root / "tree"),
                contextlib.redirect_stdout(io.StringIO()),
                utc(),
            ):
                self.assertEqual(replay.main(argv), 0)
        diff = (second / "diff.txt").read_text(encoding="utf-8")
        self.assertIn("-BOARD word/pill: On track / -", diff)
        self.assertIn("+BOARD word/pill: Off track / -", diff)
        # The clock came from the baseline, so nothing else moved.
        self.assertEqual(json.loads((second / "run.json").read_text())["now"], READ_AT + 60)
        self.assertEqual(replay.baseline_diff(first, SUMMARY), "no change from the baseline\n")


class SummaryTest(ReplayTest):
    def capture(self) -> Path:
        cap = self.root / "cap"
        cap.mkdir()
        for name in ("paseo", "context-session"):
            target = f"{name.split('-')[0]}-{PREFIX}.json"
            (cap / target).write_bytes((self.answers / f"{name}.json").read_bytes())
        return cap

    def test_the_summary_format_is_stable(self) -> None:
        with utc():
            text = replay.summarize(self.capture(), self.frozen, [PREFIX], {PREFIX: CARD}, None, 0)
        self.assertEqual(text, SUMMARY)

    def test_a_failed_render_and_a_panel_are_reported_in_place(self) -> None:
        panel = {
            "check": {"word": "On track", "why": "tests pass", "lean": None, "kind": "check"},
            "step": {"text": "Open it"},
            "keep": None,
        }
        with utc():
            text = replay.summarize(
                self.capture(), self.frozen, [PREFIX], {PREFIX: None}, {PREFIX: panel}, 0
            )
        self.assertIn(f"BOARD card: render failed, see card-{PREFIX}.log\n", text)
        self.assertIn("PANEL: On track | why: tests pass | lean: None | kind check\n", text)
        self.assertIn('PANEL step: {"text": "Open it"}\nPANEL keep: null\n', text)


class RendererTest(ReplayTest):
    def test_the_card_renders_under_vitest_with_the_clock_pinned(self) -> None:
        tree, cap = self.root / "tree", self.root / "cap"
        (tree / "frontend/src/sessions").mkdir(parents=True)
        cap.mkdir()

        def vitest(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
            env = kwargs["env"]
            Path(env["CARD_OUT"]).write_text(json.dumps(CARD), encoding="utf-8")
            return subprocess.CompletedProcess(argv, 0)

        with mock.patch("subprocess.run", side_effect=vitest) as run:
            card = replay.render_card(tree, cap, PREFIX, READ_AT)
        self.assertEqual(card, CARD)
        argv, kwargs = run.call_args.args[0], run.call_args.kwargs
        self.assertEqual(argv[1:], ["run", "--project", "dom", replay.CARD_TEST])
        self.assertEqual(
            (kwargs["env"]["CARD_NOW"], kwargs["env"]["CARD_SID"]), (repr(READ_AT), PREFIX)
        )
        self.assertTrue((tree / replay.CARD_TEST).is_file())
        failed: subprocess.CompletedProcess[str] = subprocess.CompletedProcess([], 1)
        with mock.patch("subprocess.run", return_value=failed):
            (cap / f"card-{PREFIX}.json").unlink()
            self.assertIsNone(replay.render_card(tree, cap, PREFIX, READ_AT))

    def test_the_renderer_refuses_every_request_but_a_get(self) -> None:
        source = (replay.SCRIPTS / "replay_card.test.tsx").read_text(encoding="utf-8")
        self.assertIn("if (method !== 'GET' || body === null)", source)
        self.assertIn("CARD_NOW", source)


class PanelTest(ReplayTest):
    def namespace(self, **values: str | None) -> Any:
        return mock.Mock(panel_repo=values.get("repo"), panel_commit=values.get("commit"))

    def test_compass_names_no_panel_and_refuses_panel_arguments(self) -> None:
        with mock.patch.dict(os.environ, {"BURNDOWN_PROFILE": "compass"}):
            self.assertIsNone(replay.panel_config(self.namespace()))
            with self.assertRaisesRegex(replay.ReplayError, "names no panel"):
                replay.panel_config(self.namespace(repo="x", commit="y"))

    def test_paseo_plugins_names_its_projection_and_needs_the_plugin_commit(self) -> None:
        with mock.patch.dict(os.environ, {"BURNDOWN_PROFILE": "paseo-plugins"}):
            with self.assertRaisesRegex(replay.ReplayError, "--panel-repo"):
                replay.panel_config(self.namespace())
            config = replay.panel_config(self.namespace(repo="x", commit="y"))
        assert config is not None
        self.assertTrue((replay.SCRIPTS / config["template"]).is_file())

    def test_the_projection_is_bundled_against_the_archived_plugin(self) -> None:
        config = {
            "folder": "compass",
            "install": ["npm", "ci"],
            "template": "replay_paseo_panel.ts",
        }
        out = self.root / "out"
        out.mkdir()
        calls: list[list[str]] = []
        with (
            mock.patch.object(
                replay, "archive", side_effect=lambda _r, _s, d: d.mkdir(parents=True)
            ),
            mock.patch.object(
                replay, "install", side_effect=lambda _c, argv, _l: calls.append(argv)
            ),
        ):
            bundle = replay.prepare_panel(self.root, "abc", self.root / "trees", config, out)
        source = (out / "panel-render.ts").read_text(encoding="utf-8")
        self.assertNotIn("__PLUGIN__", source)
        self.assertIn(str(self.root / "trees" / "p-abc" / "compass"), source)
        self.assertEqual(calls[0], ["npm", "ci"])
        self.assertIn(f"--outfile={bundle}", calls[1])


if __name__ == "__main__":
    import unittest

    unittest.main()
