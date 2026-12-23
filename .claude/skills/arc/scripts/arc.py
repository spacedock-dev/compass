#!/usr/bin/env python3
"""Build an arc's preview and candidates, say what state it is in, and guard its landings.

The record is `arcs/<arc>.md`, on the orphan branch `arcs`. Only `new` writes there; every other
command reads it. An intent is a declared range, so nothing is merged into its line: a preview or a
candidate is composed on current `origin/main` with `git merge-tree`, and files other files decide
(the built page, the parser stamps, the page-size record) are taken from main and written again.

Exit status: 0 yes, 1 refused or different, 2 an error, 3 an intent was left out, 4 not yet,
5 the watcher was lost.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from arc_board import Board, Tree
from arc_candidate import candidate, named, report_parts
from arc_compose import compose
from arc_git import Repo, read_arc
from arc_land import compare, land
from arc_record import NAME, ArcError, say
from arc_status import status

TEMPLATE = Path(__file__).resolve().parents[1] / "templates" / "arc.md"


def new(repo: Repo, args: argparse.Namespace) -> int:
    name = args.arc
    if not NAME.fullmatch(name):
        raise ArcError(f"`{name}` is not an arc name (lower case, digits and hyphens)")
    if not TEMPLATE.is_file():
        raise ArcError(f"the template is missing: {TEMPLATE}")
    seat = repo.home / "arcs"
    if not (seat / ".git").exists():
        if seat.exists():
            raise ArcError(f"{seat} is there and is not a worktree of the branch `arcs`")
        if repo.sha("refs/heads/arcs"):
            how = [str(seat), "arcs"]
        elif repo.sha("refs/remotes/origin/arcs"):
            how = ["--track", "-b", "arcs", str(seat), "origin/arcs"]
        else:
            how = ["--orphan", "-b", "arcs", str(seat)]
        repo.git("worktree", "add", "-q", *how)
    path = seat / f"{name}.md"
    if path.exists():
        raise ArcError(f"{path} is already there", 1)
    path.write_text(TEMPLATE.read_text(encoding="utf-8").replace("<arc>", name), encoding="utf-8")
    repo.git("add", "--", path.name, cwd=seat)
    repo.git("commit", "-q", "-s", "-m", f"Open {name}", "--", path.name, cwd=seat)
    say(f"Opened {path}, on the branch `arcs`. It is local; pushing it makes it public.")
    if repo.run("check-ignore", "-q", "arcs/x", cwd=repo.home).returncode:
        say("arcs/ is not ignored in the main checkout, so do not run `git add -A` there.")
    say("Fill in every <...> line, then commit it there.")
    return 0


def preview(repo: Repo, args: argparse.Namespace) -> int:
    tree = Tree(repo, args.arc, "preview")
    board = Board(tree, my_sessions=args.my_sessions)
    if args.stop:
        return board.stop_and_say()
    arc = read_arc(repo, args.arc)
    names = named(arc, args.only.split(",")) if args.only else [r.name for r in arc.open if r.tip]
    if not args.no_serve:
        board.usable(args.port)
    port, shows = board.running()
    still = f"The board on port {port} still shows the old preview, {shows}." if port else ""
    main = repo.fetch_main(needed=False)
    try:
        done = compose(repo, arc, names, main)
        if not done.parts:
            report_parts(arc, done)
            words = "no open intent could join, so there is no preview"
            # The handler below adds what an old board still shows.
            raise ArcError(words, 3 if done.out else 1)  # noqa: TRY301
        tree.ensure(main)
        tree.fill(done)
        tree.build()
    except ArcError as error:
        raise ArcError(f"{error}. {still}".strip(), error.code) from error
    shows = f"{repo.snapshot(tree.path)[:12]} on {main[:12]}"
    if args.no_serve:
        say(f"Preview of {arc.name}, not served: {tree.path}")
        if still:
            say(f"  {still}")
    else:
        say(f"Preview of {arc.name}")
        board.replace(args.port, shows)
        say(f"  Stop it with: preview {arc.name} --stop")
    say(f"  tree {shows}. Page-size bound: not evaluated in a preview.")
    report_parts(arc, done)
    idle = [r.name for r in arc.open if not r.tip]
    if idle and not args.only:
        say(f"  not in it, no commits yet: {', '.join(idle)}")
    return 3 if done.out else 0


def options() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--repo-dir", type=Path, default=Path())
    sub = parser.add_subparsers(dest="command", required=True)
    add = sub.add_parser("new", help="open an arc: its record, from the template")
    add.add_argument("arc")
    add = sub.add_parser("status", help="each arc's state, and everything that is missing")
    add.add_argument("arcs", nargs="*")
    add = sub.add_parser("preview", help="all open intents on current main, running")
    add.add_argument("arc")
    add.add_argument("--only", help="these intents, comma separated, and what they need")
    add.add_argument("--port", type=int, default=4870, help="4800-4899")
    add.add_argument("--no-serve", action="store_true")
    add.add_argument("--my-sessions", action="store_true", help="show this machine's sessions")
    add.add_argument("--stop", action="store_true")
    add = sub.add_parser("candidate", help="one exact state to check and decide on")
    add.add_argument("arc")
    add.add_argument("intents", nargs="*")
    does = add.add_mutually_exclusive_group()
    does.add_argument("--seal", action="store_true", help="commit it, which gives it its name")
    does.add_argument("--serve", action="store_true", help="run the sealed candidate")
    does.add_argument("--stop", action="store_true", help="stop the sealed candidate's board")
    add.add_argument("-F", dest="message", help="the commit message file")
    add.add_argument("--name", help="the landing's name; the intents' names by default")
    add.add_argument("--port", type=int, default=4871, help="for --serve, 4800-4899")
    add = sub.add_parser("compare", help="is the queue's commit, or what landed, the candidate?")
    add.add_argument("pr", type=int)
    add.add_argument("--tree", required=True)
    add.add_argument("--base", required=True)
    add = sub.add_parser("land", help="queue a decided candidate, and compare until it lands")
    add.add_argument("arc")
    add.add_argument("pr", type=int)
    add.add_argument("--interval", type=float, default=15.0)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = options().parse_args(argv)
    commands = {
        "new": new,
        "status": lambda repo, given: status(repo, given.arcs),
        "preview": preview,
        "candidate": candidate,
        "compare": compare,
        "land": land,
    }
    try:
        return commands[args.command](Repo(args.repo_dir.resolve()), args)
    except ArcError as error:
        print(f"arc: {error}", file=sys.stderr)
        return error.code
    except BrokenPipeError:
        # The reader left, as `| head` does. Python would fail once more at its last flush.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 141


if __name__ == "__main__":
    sys.exit(main())
