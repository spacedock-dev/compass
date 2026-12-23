#!/usr/bin/env python3
"""Zero-call replay: what the board says about real sessions on one commit, with no model call.

`copy` makes a writable copy of a frozen Compass home and marks it. `run` archives a commit, serves
that copy on it with every model call refused and counted and every write refused, captures the
board's answers with GET requests, stops the board, renders the board's own progress card from the
capture under jsdom with the clock pinned, runs the profile's panel projection when it names one,
and writes a per-session summary. A model call attempted fails the run. `serve` is what `run`
starts; never run it by hand.

  replay.py copy <frozen home> <copy>
  replay.py run --repo <checkout> --commit <sha> --home <copy> --port <port> --out <dir>
                --sid <id> [--sid <id> ...] [--now <epoch>] [--baseline <run dir>]
                [--panel-repo <checkout> --panel-commit <sha>]

Everything it writes holds real session data: keep `--out` outside every repository, and never
hand it to a delegate.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import difflib
import http.server
import importlib.util
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

SCRIPTS = Path(__file__).resolve().parent
SKILL_REPO = SCRIPTS.parents[3]
MARKER = ".burndown-replay-copy"
CARD_TEST = "frontend/src/sessions/zz_replay_card.test.tsx"
SKILL_DIR = "compass/skills/compass"
SERVE_ARGS = ["--no-update-check", "--no-usage"]
READY_ROUTE = "/api/sessions"
# The bundle runs under Node as ESM, so the plugin's CommonJS dependencies need a require.
ESM_REQUIRE = (
    "--banner:js=import { createRequire as __cr } from 'node:module'; "
    "const require = __cr(import.meta.url);"
)


class ReplayError(Exception):
    """A refusal or a failed step; the message is what the caller prints."""


# serve: runs inside the board's own process, under `python3 -I`, so it imports only the stdlib.


def _log(path: str, record: dict[str, Any]) -> None:
    with Path(path).open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, default=str) + "\n")


def guard_writes(log: str) -> None:
    """Answer every request but GET and HEAD with 405 before any handler reads it."""
    original = http.server.BaseHTTPRequestHandler.parse_request

    def parse_request(self: http.server.BaseHTTPRequestHandler) -> bool:
        if not original(self):
            return False
        if self.command in ("GET", "HEAD"):
            return True
        _log(log, {"write_refused": self.command, "path": self.path, "t": time.time()})
        # Written raw: a handler's own send_header may read state its parse_request sets later.
        self.wfile.write(
            b"HTTP/1.0 405 Method Not Allowed\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
        )
        self.wfile.flush()
        self.close_connection = True
        return False

    http.server.BaseHTTPRequestHandler.parse_request = parse_request  # type: ignore[method-assign]


def guard_model(log: str) -> None:
    """Install both refusals before the archived CLI can import either wrapper."""
    from compass_runtime import reading_policy  # noqa: PLC0415 (the archived tree, on sys.path now)

    def refusal(provider: object, unasked: object) -> Callable[..., tuple[str, str]]:
        def refused(*_args: object, **_kwargs: object) -> tuple[str, str]:
            _log(
                log,
                {
                    "model_call_refused": True,
                    "t": time.time(),
                    "provider": provider,
                    "unasked": unasked,
                },
            )
            return "", "unavailable"

        return refused

    # Archives from before the guarded model had its own module keep it in reading_policy.
    seam: Any = reading_policy
    if importlib.util.find_spec("compass_runtime.guarded_model") is not None:
        seam = importlib.import_module("compass_runtime.guarded_model")
    guarded = getattr(seam, "GuardedModel", None)
    if not isinstance(guarded, type):
        raise ReplayError("this commit has no GuardedModel to guard")

    class Refused(guarded):  # type: ignore[misc, valid-type]
        def __init__(self, config: object, model: object, *args: object, **kwargs: object) -> None:
            del model
            deny = refusal(kwargs.get("provider"), kwargs.get("unasked"))
            super().__init__(config, deny, *args, **kwargs)

    seam.GuardedModel = Refused

    # Older archives predate summaries. A present module that fails to import or
    # lacks its guard must still stop startup.
    if importlib.util.find_spec("compass_runtime.summary_jobs") is None:
        return
    from compass_runtime import summary_jobs  # noqa: PLC0415 (after guarding reading imports)

    summary = getattr(summary_jobs, "GuardedSummaryModel", None)
    if not isinstance(summary, type):
        raise ReplayError("this commit has no summary_jobs.GuardedSummaryModel to guard")

    class RefusedSummary(summary):  # type: ignore[misc, valid-type]
        def __init__(
            self, application: object, job: object, model: object, **kwargs: object
        ) -> None:
            del model
            super().__init__(application, job, refusal("claude", False), **kwargs)

    summary_jobs.GuardedSummaryModel = RefusedSummary  # type: ignore[misc]


def serve(skill_dir: str, log: str, server_args: list[str]) -> int:
    sys.path.insert(0, skill_dir)
    _log(log, {"started": time.time()})
    guard_writes(log)
    guard_model(log)
    from compass_runtime import cli  # noqa: PLC0415 (the archived tree, on sys.path now)

    return int(cli.main(server_args) or 0)


# run: the coordinator's side.


def live_homes() -> set[Path]:
    homes = {(Path.home() / ".compass").resolve()}
    if os.environ.get("COMPASS_HOME", "").strip():
        homes.add(Path(os.environ["COMPASS_HOME"]).resolve())
    return homes


def copy_home(frozen: Path, dest: Path) -> None:
    if not frozen.is_dir():
        raise ReplayError(f"no home at {frozen}")
    if dest.exists():
        raise ReplayError(f"{dest} already exists; copy into a new directory")
    shutil.copytree(frozen, dest, symlinks=True)
    for path in [dest, *dest.rglob("*")]:
        if not path.is_symlink():
            path.chmod(path.stat().st_mode | 0o200)
    marker = {"source": str(frozen.resolve()), "copied_at": time.time()}
    (dest / MARKER).write_text(json.dumps(marker) + "\n", encoding="utf-8")


def check_copy(home: Path) -> dict[str, Any]:
    """A home is served only when `copy` made it, it is not a live home, and nothing served it."""
    resolved = home.resolve()
    if resolved in live_homes():
        raise ReplayError(f"{home} is a live Compass home; serve a copy (replay.py copy)")
    marker = resolved / MARKER
    if not marker.is_file():
        raise ReplayError(f"{home} is not a copy made by replay.py copy")
    data = json.loads(marker.read_text(encoding="utf-8"))
    if Path(data.get("source", "")).resolve() == resolved:
        raise ReplayError(f"{home} names itself as its source")
    if data.get("served_at"):
        raise ReplayError(f"{home} was already served once; replay a fresh copy")
    return dict(data)


def check_outside(paths: list[Path], repos: list[Path]) -> None:
    for path in paths:
        for repo in repos:
            if path.resolve().is_relative_to(repo.resolve()):
                raise ReplayError(f"{path} is inside {repo}; real session data stays out of it")


def port_in_use(port: int) -> bool:
    with contextlib.suppress(OSError), socket.create_connection(("127.0.0.1", port), timeout=1):
        return True
    return False


def full_sha(repo: Path, commit: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--verify", f"{commit}^{{commit}}"],
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode:
        raise ReplayError(f"{commit} is not a commit in {repo}")
    return done.stdout.strip()


def archive(repo: Path, sha: str, dest: Path) -> None:
    dest.mkdir(parents=True)
    git = subprocess.Popen(["git", "-C", str(repo), "archive", sha], stdout=subprocess.PIPE)
    if git.stdout is None:
        raise ReplayError("git archive gave no output")
    with tarfile.open(fileobj=git.stdout, mode="r|") as tar:
        tar.extractall(dest, filter="data")
    if git.wait():
        raise ReplayError(f"git archive {sha} failed")


def install(cwd: Path, argv: list[str], log: Path) -> None:
    with log.open("w", encoding="utf-8") as handle:
        done = subprocess.run(argv, cwd=cwd, stdout=handle, stderr=subprocess.STDOUT, check=False)
    if done.returncode:
        raise ReplayError(f"{' '.join(argv)} failed in {cwd}; see {log}")


def prepare_tree(repo: Path, sha: str, trees: Path) -> Path:
    """An archive of the commit with its frontend dependencies, reused while it is complete."""
    tree = trees / f"c-{sha}"
    if not (tree / ".replay-ready").is_file():
        shutil.rmtree(tree, ignore_errors=True)
        archive(repo, sha, tree)
        argv = ["pnpm", "install", "--frozen-lockfile", "--ignore-scripts", "--prefer-offline"]
        install(tree, argv, trees / f"c-{sha}.install.log")
        (tree / ".replay-ready").touch()
    return tree


def prepare_panel(repo: Path, sha: str, trees: Path, config: dict[str, Any], out: Path) -> Path:
    """Bundle the profile's panel projection against an archive of the plugin commit."""
    tree = trees / f"p-{sha}"
    folder = tree / str(config["folder"])
    if not (tree / ".replay-ready").is_file():
        shutil.rmtree(tree, ignore_errors=True)
        archive(repo, sha, tree)
        install(folder, [str(a) for a in config["install"]], trees / f"p-{sha}.install.log")
        (tree / ".replay-ready").touch()
    source = out / "panel-render.ts"
    template = (SCRIPTS / str(config["template"])).read_text(encoding="utf-8")
    source.write_text(template.replace("__PLUGIN__", str(folder)), encoding="utf-8")
    bundle = out / "panel-render.mjs"
    esbuild = folder / "node_modules" / ".bin" / "esbuild"
    argv = [str(esbuild), str(source), "--bundle", "--platform=node", "--format=esm"]
    argv += [f"--outfile={bundle}", "--log-level=warning", ESM_REQUIRE]
    install(folder, argv, out / "panel-bundle.log")
    return bundle


@contextlib.contextmanager
def serving(
    skill_dir: Path, home: Path, port: int, out: Path, extra: list[str]
) -> Iterator[subprocess.Popen[bytes]]:
    argv = [sys.executable, "-I", str(Path(__file__).resolve()), "serve", str(skill_dir)]
    argv += [str(out / "serve.log"), "--", "--port", str(port), *SERVE_ARGS, *extra]
    env = {**os.environ, "COMPASS_HOME": str(home)}
    # The board runs in its own session, so a signal to the replay never reaches it: turn a stop
    # signal into an exception, so the finally block below stops the board.
    previous = {sig: signal.signal(sig, stop_signal) for sig in (signal.SIGTERM, signal.SIGHUP)}
    try:
        with (out / "serve.out").open("wb") as sink:
            board = subprocess.Popen(
                argv, env=env, stdout=sink, stderr=subprocess.STDOUT, start_new_session=True
            )
        try:
            yield board
        finally:
            stop(board, port)
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def stop_signal(signum: int, _frame: object) -> None:
    raise SystemExit(128 + signum)


def stop(board: subprocess.Popen[bytes], port: int) -> None:
    """Stop the board and everything it started, then make sure the port is free."""
    for sig, wait in ((signal.SIGTERM, 15.0), (signal.SIGKILL, 5.0)):
        with contextlib.suppress(ProcessLookupError):
            os.killpg(board.pid, sig)
        with contextlib.suppress(subprocess.TimeoutExpired):
            board.wait(timeout=wait)
            break
    deadline = time.monotonic() + 10
    while port_in_use(port):
        if time.monotonic() > deadline:
            raise ReplayError(f"port {port} is still held after the board stopped")
        time.sleep(0.2)


def get(port: int, route: str, timeout: float = 120) -> bytes:
    request = urllib.request.Request(f"http://127.0.0.1:{port}{route}", method="GET")
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 (loopback)
        body: bytes = response.read()
        return body


def wait_ready(
    board: subprocess.Popen[bytes], port: int, timeout: float, out: Path | None = None
) -> None:
    deadline = time.monotonic() + timeout
    last: BaseException | None = None
    while time.monotonic() < deadline:
        if board.poll() is not None:
            raise ReplayError(f"the board exited with {board.returncode} before it answered")
        try:
            get(port, READY_ROUTE, timeout=5)
        except (OSError, urllib.error.URLError) as exc:
            last = exc
        else:
            return
        time.sleep(1)
    # A wait that fails on one runner and nowhere else is unreadable without what was tried and
    # what the board printed, so the refusal carries both.
    detail = f"; the last attempt raised {last!r}" if last else ""
    tail = board_output(out) if out else ""
    raise ReplayError(
        f"the board did not answer on port {port} within {timeout:.0f} s{detail}{tail}"
    )


def board_output(out: Path, limit: int = 2000) -> str:
    """The end of what the board wrote, for a refusal message; empty when it wrote nothing."""
    text = ""
    for name in ("serve.out", "serve.log"):
        with contextlib.suppress(OSError):
            data = (out / name).read_bytes()[-limit:].decode("utf-8", "replace").strip()
            if data:
                text += f"\n--- {name} ---\n{data}"
    return text


def capture(port: int, cap: Path, sids: list[str]) -> None:
    """GET exactly what a session page reads, and index each answer by the URL the page asks."""
    cap.mkdir(parents=True)
    index: dict[str, str] = {}

    def keep(route: str, name: str, *, optional: bool = False) -> bytes:
        try:
            body = get(port, route)
        except urllib.error.HTTPError:
            if not optional:
                raise
            body = b"{}"
        (cap / name).write_bytes(body)
        index[route] = name
        return body

    data = json.loads(keep("/api/data", "data.json"))
    keep("/api/plan", "plan.json", optional=True)
    for sid in sids:
        rows = [s for s in data.get("sessions", []) if str(s.get("sid", "")).startswith(sid)]
        if len(rows) != 1:
            raise ReplayError(f"session {sid} matches {len(rows)} rows on the board, not one")
        row = rows[0]
        project = urllib.parse.quote(
            str(row.get("project_key") or row.get("project") or ""), safe=""
        )
        session = urllib.parse.quote(f"{row['harness']}:{row['sid']}", safe="")
        keep(f"/api/project-context?project={project}", f"context-{project[:40]}.json")
        keep(f"/api/project-context?project={project}&session={session}", f"context-{sid}.json")
        record = f"/api/session-record?project={project}&session={session}&limit=50"
        keep(record, f"record-{sid}.json")
        keep(f"/api/paseo/session?harness={row['harness']}&sid={row['sid']}", f"paseo-{sid}.json")
    (cap / "index.json").write_text(json.dumps(index, indent=1) + "\n", encoding="utf-8")


def render_card(tree: Path, cap: Path, sid: str, now: float) -> dict[str, Any] | None:
    """The board's progress card for one session, rendered from the capture; None if it failed."""
    shutil.copyfile(SCRIPTS / "replay_card.test.tsx", tree / CARD_TEST)
    out = cap / f"card-{sid}.json"
    env = {**os.environ, "CARD_NOW": repr(now), "CARD_DIR": str(cap), "CARD_SID": sid}
    env["CARD_OUT"] = str(out)
    vitest = [str(tree / "node_modules" / ".bin" / "vitest"), "run", "--project", "dom", CARD_TEST]
    with (cap / f"card-{sid}.log").open("w", encoding="utf-8") as log:
        done = subprocess.run(
            vitest, cwd=tree, env=env, stdout=log, stderr=subprocess.STDOUT, check=False
        )
    if done.returncode or not out.is_file():
        return None
    card: dict[str, Any] = json.loads(out.read_text(encoding="utf-8"))
    return card


def project_panel(bundle: Path, paseo: Path) -> dict[str, Any] | None:
    done = subprocess.run(
        ["node", str(bundle), str(paseo)], capture_output=True, text=True, check=False
    )
    if done.returncode:
        return None
    panel: dict[str, Any] = json.loads(done.stdout)
    return panel


def count(log: Path, key: str) -> int:
    if not log.is_file():
        return 0
    lines = log.read_text(encoding="utf-8").splitlines()
    return sum(1 for line in lines if line.strip() and key in json.loads(line))


def clock(t: object) -> str | None:
    return dt.datetime.fromtimestamp(float(t)).strftime("%H:%M:%S") if t else None  # type: ignore[arg-type]


def same(stored: object, sid: str) -> bool:
    """Compass keys some records by a session's short id; either side may be the prefix."""
    return bool(stored) and (str(stored).startswith(sid) or sid.startswith(str(stored)))


def summarize(
    cap: Path,
    home: Path,
    sids: list[str],
    cards: dict[str, dict[str, Any] | None],
    panels: dict[str, dict[str, Any] | None] | None,
    calls: int,
) -> str:
    """One stable block per session: the stored reading, staleness, the card, the server's step."""
    annotations = json.loads((home / "compass-annotations.json").read_text(encoding="utf-8"))
    entries = annotations.get("entries", [])
    lines = [f"model calls attempted: {calls}"]
    for sid in sids:
        paseo = json.loads((cap / f"paseo-{sid}.json").read_text(encoding="utf-8"))
        context = json.loads((cap / f"context-{sid}.json").read_text(encoding="utf-8"))
        view, session = paseo.get("drift_view") or {}, paseo.get("session") or {}
        facts = [
            f
            for f in ((context.get("semantic") or {}).get("facts") or [])
            if same((f.get("source_session") or {}).get("sid"), sid)
        ]
        newest = max((float(f.get("at") or 0) for f in facts), default=None)
        entry: dict[str, Any] = next((e for e in entries if same(e.get("sid"), sid)), {})
        reading = entry.get("assessment") or {}
        analysis = view.get("analysis") or {}
        withheld = session.get("annotation_reading_withheld_reason")
        lines += [
            f"===== {sid}",
            (
                f"stored reading: read_at {clock(reading.get('read_at'))} | analysis "
                f"{analysis.get('level')} {analysis.get('reasons')}"
            ),
            (
                f"stale: {view.get('stale')} | withheld: {withheld!r} | evidence_through "
                f"{clock(reading.get('evidence_through'))} vs newest page fact {clock(newest)} "
                f"({len(facts)} facts)"
            ),
        ]
        card = cards.get(sid)
        if card is None:
            lines.append(f"BOARD card: render failed, see card-{sid}.log")
        else:
            refused = [r for r in card.get("requests", []) if not r.startswith("GET")]
            lines += [
                f"BOARD word/pill: {card.get('word') or '-'} / {card.get('pill') or '-'}",
                "BOARD card:\n  " + str(card.get("card", "")).replace("\n", "\n  "),
                "BOARD posts refused: " + ", ".join(refused),
            ]
        if panels is not None:
            panel = panels.get(sid)
            if panel is None:
                lines.append("PANEL: projection failed")
            else:
                check = panel.get("check") or {}
                lines += [
                    (
                        f"PANEL: {check.get('word') or check.get('level')} | why: "
                        f"{check.get('why')} | lean: {check.get('lean')} | kind {check.get('kind')}"
                    ),
                    f"PANEL step: {json.dumps(panel.get('step'))}",
                    f"PANEL keep: {json.dumps(panel.get('keep'))}",
                ]
        lines.append(f"SERVER next_step: {json.dumps(paseo.get('next_step'))}")
    return "\n".join(lines) + "\n"


def baseline_diff(baseline: Path, summary: str) -> str:
    before = (baseline / "summary.txt").read_text(encoding="utf-8").splitlines(keepends=True)
    after = summary.splitlines(keepends=True)
    diff = difflib.unified_diff(before, after, str(baseline / "summary.txt"), "summary.txt")
    return "".join(diff) or "no change from the baseline\n"


def panel_config(args: argparse.Namespace) -> dict[str, Any] | None:
    import bdlib  # noqa: PLC0415 (serve runs isolated, so only run reads the profile)

    config = bdlib.load_profile().get("replay_panel")
    if config and not (args.panel_repo and args.panel_commit):
        raise ReplayError("the profile names a panel projection: pass --panel-repo, --panel-commit")
    if not config and (args.panel_repo or args.panel_commit):
        raise ReplayError("the profile names no panel projection")
    return dict(config) if config else None


def run(args: argparse.Namespace) -> int:
    repo, home, out = Path(args.repo).resolve(), Path(args.home), Path(args.out).resolve()
    trees = Path(args.trees).resolve() if args.trees else out / "trees"
    marker = check_copy(home)
    panel_repo = [Path(args.panel_repo).resolve()] if args.panel_repo else []
    check_outside([home, out, trees], [repo, SKILL_REPO, *panel_repo])
    panel = panel_config(args)
    if port_in_use(args.port):
        raise ReplayError(f"port {args.port} is busy")
    sha = full_sha(repo, args.commit)
    baseline = Path(args.baseline).resolve() if args.baseline else None
    now = args.now
    if now is None and baseline is not None:
        now = json.loads((baseline / "run.json").read_text(encoding="utf-8")).get("now")
    out.mkdir(parents=True, exist_ok=True)
    cap = out / "cap"
    shutil.rmtree(cap, ignore_errors=True)
    for name in ("serve.log", "serve.out", "summary.txt", "diff.txt"):
        (out / name).unlink(missing_ok=True)
    tree = prepare_tree(repo, sha, trees)
    bundle = None
    if panel:
        panel_sha = full_sha(Path(args.panel_repo).resolve(), args.panel_commit)
        bundle = prepare_panel(Path(args.panel_repo).resolve(), panel_sha, trees, panel, out)
    marker["served_at"] = time.time()
    (home / MARKER).write_text(json.dumps(marker) + "\n", encoding="utf-8")
    extra = ["--window-hours", str(args.window_hours), *args.board_arg]
    with serving(tree / SKILL_DIR, home, args.port, out, extra) as board:
        wait_ready(board, args.port, args.start_timeout, out)
        capture(args.port, cap, args.sid)
    if now is None:
        now = float(json.loads((cap / "data.json").read_text(encoding="utf-8"))["generated"])
    cards = {sid: render_card(tree, cap, sid, float(now)) for sid in args.sid}
    panels = None
    if bundle is not None:
        panels = {sid: project_panel(bundle, cap / f"paseo-{sid}.json") for sid in args.sid}
    calls = count(out / "serve.log", "model_call_refused")
    summary = summarize(cap, home, args.sid, cards, panels, calls)
    (out / "summary.txt").write_text(summary, encoding="utf-8")
    failed = [s for s, c in cards.items() if c is None]
    failed += [s for s, p in (panels or {}).items() if p is None]
    record = {
        "commit": sha,
        "now": now,
        "port": args.port,
        "sids": args.sid,
        "model_calls": calls,
        "writes_refused": count(out / "serve.log", "write_refused"),
        "failed": sorted(set(failed)),
        "panel_commit": args.panel_commit if panel else None,
    }
    (out / "run.json").write_text(json.dumps(record, indent=1) + "\n", encoding="utf-8")
    print(summary, end="")
    if baseline is not None:
        diff = baseline_diff(baseline, summary)
        (out / "diff.txt").write_text(diff, encoding="utf-8")
        print(diff, end="")
    print(f"replay {sha[:9]} | model calls attempted: {calls} | summary: {out / 'summary.txt'}")
    if calls:
        print(f"FAILED: the board attempted {calls} model call(s); all were refused")
    if failed:
        print(f"FAILED: no card or panel for {', '.join(sorted(set(failed)))}")
    return 1 if calls or failed else 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["serve"]:
        # Everything after `--` belongs to the board's own command line.
        split = argv.index("--") if "--" in argv else len(argv)
        skill_dir, log = argv[1:split][:2]
        return serve(skill_dir, log, argv[split + 1 :])
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("copy")
    p.add_argument("frozen")
    p.add_argument("dest")
    p = sub.add_parser("run")
    p.add_argument("--repo", required=True, help="the Compass checkout holding the commit")
    p.add_argument("--commit", required=True)
    p.add_argument("--home", required=True, help="a copy made by replay.py copy")
    p.add_argument("--port", type=int, required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--sid", action="append", required=True, help="a session id or its prefix")
    p.add_argument("--now", type=float, help="the card's clock; default the baseline's")
    p.add_argument("--baseline", help="a previous run directory to diff the summary against")
    p.add_argument("--trees", help="where archived commits are kept; default <out>/trees")
    p.add_argument("--window-hours", type=int, default=72)
    p.add_argument("--board-arg", action="append", default=[], help="one more board argument")
    p.add_argument("--start-timeout", type=float, default=180)
    p.add_argument("--panel-repo")
    p.add_argument("--panel-commit")
    args = parser.parse_args(argv)
    try:
        if args.command == "copy":
            copy_home(Path(args.frozen), Path(args.dest))
            print(f"copied to {args.dest}")
            return 0
        return run(args)
    except (ReplayError, OSError, urllib.error.URLError) as exc:
        print(f"replay: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
