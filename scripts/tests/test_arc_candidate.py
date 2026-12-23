"""The preview, the candidate, sealing, and the boards that show them."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from typing import TYPE_CHECKING

sys.path.insert(0, str(Path(__file__).resolve().parent))

if TYPE_CHECKING:
    from tests.burndown_support import REPO_ROOT, git
    from tests.test_arc_support import (
        LINES,
        ArcTest,
        edited,
        fixture,
        page_record,
        table,
        write,
    )  # fmt: skip
else:
    from burndown_support import REPO_ROOT, git
    from test_arc_support import (
        LINES,
        ArcTest,
        edited,
        fixture,
        page_record,
        table,
        write,
    )  # fmt: skip

import contextlib
import os
import socket
from typing import Any
from unittest import mock

import arc_board
import arc_candidate
from arc_board import Board, Tree
from arc_git import BUILT, FIXTURE, PAGE_RECORD, STAMP_TABLE, Repo


def free_port() -> int:
    for port in reversed(arc_board.PORTS):
        with socket.socket() as probe, contextlib.suppress(OSError):
            probe.bind(("127.0.0.1", port))
            return port
    raise AssertionError("no free port in 4800-4899")


class FakeBoards:
    """Boards by port: `server` starts and stops one, `ask` answers for it."""

    def __init__(self) -> None:
        self.up: dict[int, int] = {}
        self.hung = False
        self.calls: list[tuple[str, int]] = []

    def server(self, board: Board, port: int, *args: str) -> str:
        what = "stop" if "--stop" in args else "start"
        self.calls.append((what, port))
        if what == "stop":
            del self.up[port]
        else:
            self.up[port] = os.getpid()
        return board.tree.kind

    def ask(self, port: int, route: str, timeout: float = 30) -> dict[str, Any]:
        del route, timeout
        return {} if self.hung or port not in self.up else {"ok": True, "pid": self.up[port]}

    def held(self, port: int) -> bool:
        return port in self.up


class BoardTest(ArcTest):
    def boards(self) -> FakeBoards:
        fake = FakeBoards()
        # A function, so that the class binds it and it is given the board.
        served = lambda board, *args: fake.server(board, *args)  # noqa: E731, PLW0108
        self.enterContext(mock.patch.object(Board, "server", served))
        self.enterContext(mock.patch.object(arc_board, "ask", fake.ask))
        self.enterContext(mock.patch.object(arc_board, "held", fake.held))
        return fake


class PreviewTest(BoardTest):
    def setUp(self) -> None:
        super().setUp()
        self.intent("a", **{"src/n.txt": "1\n", "gone.txt": "x\n"})
        self.record(self.row("a"))

    def test_a_fill_that_was_cut_short_is_not_read_as_a_hand_edit(self) -> None:
        self.assertEqual(self.preview()[0], 0)
        self.intent("a", **{"src/n.txt": "2\n"})
        real = Repo.git

        def cut(repo: Repo, *args: str, **more: Any) -> str:
            done = real(repo, *args, **more)
            if args[:2] == ("read-tree", "--reset"):
                raise KeyboardInterrupt
            return done

        with mock.patch.object(Repo, "git", cut), self.assertRaises(KeyboardInterrupt):
            self.preview()
        self.assertEqual(self.preview()[0], 0)
        self.assertEqual((self.shown / "src/n.txt").read_text(), "2\n")

    def test_a_preview_edited_by_hand_is_not_overwritten(self) -> None:
        self.assertEqual(self.preview()[0], 0)
        write(self.shown, "app.txt", "mine\n")
        code, text = self.preview()
        self.assertEqual(code, 1)
        self.assertIn("edited by hand: app.txt", text)
        self.assertEqual((self.shown / "app.txt").read_text(), "mine\n")

    def test_an_edit_in_the_second_of_the_checkout_is_seen(self) -> None:
        self.assertEqual(self.preview()[0], 0)
        git(self.shown, "config", "core.trustctime", "false")
        path = self.shown / "app.txt"
        index = Path(git(self.shown, "rev-parse", "--absolute-git-dir").strip()) / "index"
        # An hour ago, so that the second in which this test runs cannot decide it.
        then = (int(path.stat().st_mtime) - 3600,) * 2
        os.utime(path, then)
        git(self.shown, "update-index", "-q", "--refresh")
        path.write_text(path.read_text().replace("line", "LINE"), encoding="utf-8")
        os.utime(path, then)
        os.utime(index, then)
        self.assertIn("edited by hand: app.txt", self.preview()[1])

    def test_a_worktree_arc_did_not_make_is_never_overwritten(self) -> None:
        git(self.repo, "worktree", "add", "-q", "--detach", str(self.shown), "main")
        write(self.shown, "app.txt", "UNCOMMITTED WORK")
        code, text = self.preview()
        self.assertEqual(code, 1)
        self.assertIn("arc.py did not make it, so it is left alone", text)
        self.assertEqual((self.shown / "app.txt").read_text(), "UNCOMMITTED WORK")

    def test_a_rebuild_follows_the_line_and_main(self) -> None:
        self.assertEqual(self.preview()[0], 0)
        git(self.lines, "checkout", "-q", "arc/demo/a")
        git(self.lines, "rm", "-q", "gone.txt")
        self.intent("a", **{"src/n.txt": "2\n"})
        self.advance("src/a.txt", "main\n")
        self.assertEqual(self.preview()[0], 0)
        self.assertEqual((self.shown / BUILT[0]).read_text(), "BUILT\nmain\n2\n")
        self.assertFalse((self.shown / "gone.txt").exists())

    def test_a_port_it_may_not_use_is_refused_before_anything_is_built(self) -> None:
        with socket.socket() as other:
            port = free_port()
            other.bind(("127.0.0.1", port))
            other.listen()
            for given, words in ((4553, "the owner's own board"), (99999, "outside 4800-4899"),
                                 (port, "held by something else")):  # fmt: skip
                with self.subTest(given):
                    code, text = self.arc("preview", "demo", "--port", str(given))
                    self.assertEqual(code, 1)
                    self.assertIn(words, text)
        self.assertFalse(self.shown.exists())

    def test_a_port_taken_while_it_was_building_is_refused(self) -> None:
        boards = self.boards()
        with mock.patch.object(Tree, "build", lambda _tree: boards.up.update({4870: 1})):
            code, text = self.arc("preview", "demo")
        self.assertEqual(code, 1)
        self.assertIn("port 4870 is held by something else", text)
        self.assertEqual(boards.calls, [])

    def test_it_serves_replaces_its_own_board_and_stops_it(self) -> None:
        boards = self.boards()
        code, text = self.arc("preview", "demo")
        self.assertEqual(code, 0, text)
        self.assertIn("http://127.0.0.1:4870/", text)
        self.arc("preview", "demo")
        self.assertEqual(boards.calls, [("start", 4870), ("stop", 4870), ("start", 4870)])
        self.assertIn("Stopped the preview's board", self.arc("preview", "demo", "--stop")[1])
        self.assertIn("No board of this arc's preview", self.arc("preview", "demo", "--stop")[1])

    def test_a_failed_build_says_the_old_board_shows_the_old_preview(self) -> None:
        self.boards()
        text = self.arc("preview", "demo")[1]
        shown = text[text.index("  tree ") + 7 :].partition(". ")[0]
        with mock.patch.object(arc_board, "BUILD", (("false",),)):
            code, text = self.arc("preview", "demo")
        self.assertEqual(code, 2)
        self.assertIn(f"board on port 4870 still shows the old preview, {shown}.", text)
        self.intent("a", **{"app.txt": edited(LINES, l3="a")})
        self.advance("app.txt", edited(LINES, l3="main"))
        code, text = self.arc("preview", "demo")
        self.assertEqual(code, 3)
        self.assertIn("so there is no preview. The board on port 4870 still shows", text)

    def test_stop_asks_only_the_process_the_preview_started(self) -> None:
        self.preview()
        Tree(Repo(self.repo), "demo", "preview").write(port=4899, pid=1, shows="x")
        boards = self.boards()
        boards.up[4899] = 2
        code, text = self.arc("preview", "demo", "--stop")
        self.assertEqual(code, 0)
        self.assertIn("No board", text)
        self.assertEqual(boards.calls, [])

    def test_a_board_that_hangs_is_not_called_gone(self) -> None:
        boards = self.boards()
        self.arc("preview", "demo")
        boards.hung = True
        code, text = self.arc("preview", "demo", "--stop")
        self.assertEqual(code, 1)
        self.assertIn(f"port 4870, process {os.getpid()}, does not answer", text)

    def test_the_board_is_isolated_and_its_switches_are_all_off(self) -> None:
        found = Tree(Repo(self.repo), "demo", "preview")
        with mock.patch.dict(os.environ, {"CODEX_HOME": "/real", "COMPASS_HOME": "/real"}):
            board, mine = Board(found), Board(found, my_sessions=True)
        self.assertEqual(set(board.env), {"PATH", "LANG", "HOME", "COMPASS_HOME"})
        self.assertEqual(board.env["HOME"], str(board.own))
        self.assertEqual(mine.env["COMPASS_HOME"], str(board.own / ".compass"))
        self.assertEqual(mine.env["CODEX_HOME"], "/real")
        cli = (REPO_ROOT / "compass/skills/compass/compass_runtime/cli.py").read_text()
        for switch in (s for s in arc_board.OFF if s.startswith("--")):
            self.assertIn(f'"{switch}"', cli)


class CandidateTest(BoardTest):
    def setUp(self) -> None:
        super().setUp()
        self.tip = self.intent("a", **{"src/n.txt": "1\n", "app.txt": edited(LINES, l3="a")})
        self.other = self.intent("b", **{"other.txt": "b\n"})
        self.record(self.row("a"), self.row("b"))

    def test_a_sealed_candidate_is_main_plus_the_intent_and_the_built_page(self) -> None:
        self.sealed("a")
        head = self.rev("land/demo/a")
        self.assertIn(f"Candidate {self.named('a')}\n", self.said)
        self.assertEqual(self.rev(f"{head}^1"), self.main)
        self.assertEqual(self.rev(f"{head}^2"), self.tip)
        self.assertEqual(git(self.repo, "show", f"{head}:{BUILT[0]}"), "BUILT\na\n1\n")
        self.assertNotIn("other.txt", git(self.repo, "ls-tree", "--name-only", head))
        message = git(self.repo, "log", "-1", "--format=%B", head)
        self.assertIn("Signed-off-by: arc-test <arc-test@example.invalid>", message)
        self.assertIn(f"Arc-Intent: demo/a {self.tip} {self.main}", message)

    def test_seal_runs_the_hooks_and_refuses_what_a_hook_changed(self) -> None:
        hook = self.repo / ".git/hooks/pre-commit"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        hook.chmod(0o755)
        self.arc("candidate", "demo", "a")
        self.assertEqual(self.seal("a")[0], 2)
        hook.write_text("#!/bin/sh\necho x > hooked && git add hooked\n", encoding="utf-8")
        code, text = self.seal("a")
        self.assertEqual(code, 2)
        self.assertIn("is not the candidate; a hook may have changed it", text)
        self.assertEqual(git(self.repo, "branch", "--list", "land/*"), "")

    def test_several_intents_land_together(self) -> None:
        self.sealed("a", "b")
        parents = git(self.repo, "log", "-1", "--format=%P", "land/demo/a-b").split()
        self.assertEqual(parents, [self.main, self.tip, self.other])

    def test_intents_that_change_nothing_are_no_candidate(self) -> None:
        self.intent("e", **{"app.txt": "".join(LINES)})
        self.record(self.row("e"))
        code, text = self.arc("candidate", "demo", "e")
        self.assertEqual(code, 1)
        self.assertIn("these intents change nothing on this main", text)

    def test_seal_refuses_a_hand_edit_outside_derived_work(self) -> None:
        self.arc("candidate", "demo", "a")
        code_in_table = table("e1", inside="    **__import__('os').environ,\n")
        prose = "Compass now sends your data to a server; the page grew by 0.\n\n"
        for path, text in (("app.txt", "mine\n"), (FIXTURE, fixture("s", case="mine")),
                           (STAMP_TABLE, code_in_table), ("stray.txt", "x\n"),
                           (PAGE_RECORD, page_record("100", "10", above=prose))):  # fmt: skip
            with self.subTest(path):
                write(self.built, path, text)
                code, said = self.seal("a")
                self.assertEqual(code, 1, said)
                self.assertIn(f"differ from the intents: {path}", said)
                git(self.built, "checkout", "-q", "--", ".")
                (self.built / "stray.txt").unlink(missing_ok=True)
        self.assertEqual(git(self.repo, "branch", "--list", "land/*"), "")

    def test_seal_takes_written_derived_work_prints_it_and_builds_the_page_itself(self) -> None:
        self.arc("candidate", "demo", "a")
        write(self.built, FIXTURE, fixture("new-stamp"))
        write(self.built, PAGE_RECORD, page_record("120", "10", "20"))
        write(self.built, BUILT[0], "forged\n")
        # Building the candidate again must not throw the written work away.
        self.assertEqual(self.arc("candidate", "demo", "a")[0], 0)
        write(self.built, BUILT[0], "forged again\n")
        code, text = self.seal("a")
        self.assertEqual(code, 0, text)
        head = "land/demo/a"
        self.assertEqual(git(self.repo, "show", f"{head}:{FIXTURE}"), fixture("new-stamp"))
        self.assertEqual(git(self.repo, "show", f"{head}:{BUILT[0]}"), "BUILT\na\n1\n")
        for words in (f"written by hand in {FIXTURE}:", '+     "3.12": "new-stamp"',
                      "+ On 2026-12-20 the page grew by 20 bytes", "at most **120 bytes**"):  # fmt: skip
            self.assertIn(words, text)

    def test_seal_refuses_a_page_over_its_bound_and_warns_on_a_stale_stamp(self) -> None:
        self.arc("candidate", "demo", "a")
        for wrong in ("false", "no-such-program"):
            with mock.patch.object(arc_candidate, "PAGE_BOUND", (wrong, "bound")):
                code, text = self.seal("a")
            self.assertEqual(code, 1, text)
            self.assertIn("not sealed: the page is over its bound", text)
        self.assertEqual(git(self.repo, "branch", "--list", "land/*"), "")
        with mock.patch.object(arc_candidate, "STAMPS", ("false", "stamps")):
            code, text = self.seal("a")
        self.assertEqual(code, 0, text)
        self.assertIn("parser stamps: STILL TO WRITE BY HAND", text)
        self.assertIn("A stale stamp does not stop the seal: docs/abstention/README.md", text)

    def test_seal_refuses_when_main_or_the_intent_moved(self) -> None:
        self.arc("candidate", "demo", "a")
        self.intent("a", **{"src/n.txt": "2\n"})
        code, text = self.seal("a")
        self.assertEqual(code, 1)
        self.assertIn("an intent changed since this was built", text)
        self.arc("candidate", "demo", "a")
        self.advance("app2.txt", "x\n")
        code, text = self.seal("a")
        self.assertEqual(code, 1)
        self.assertIn("main moved by 1 commit since this was built", text)

    def test_a_message_that_names_intents_itself_is_refused(self) -> None:
        self.arc("candidate", "demo", "a")
        message = self.root / "forged"
        message.write_text("x\n\nArc-Intent: demo/b 1 2\n", encoding="utf-8")
        code, text = self.arc("candidate", "demo", "a", "--seal", "-F", str(message))
        self.assertEqual(code, 2)
        self.assertIn("only arc.py writes those", text)

    def test_a_new_candidate_says_what_changed_and_needs_no_force(self) -> None:
        first = self.sealed("a")
        head = self.rev("land/demo/a")
        self.advance("app.txt", edited(LINES, l20="main"))
        self.sealed("a")
        self.assertIn(f"Since the earlier candidate {first}:", self.said)
        self.assertIn("main moved by 1 commit; files both touch: app.txt", self.said)
        self.assertIn("a: its own lines are identical", self.said)
        git(self.repo, "merge-base", "--is-ancestor", head, "land/demo/a")
        self.intent("a", **{"src/n.txt": "2\n"})
        second = self.named("a")
        self.sealed("a")
        self.assertIn(f"Since the earlier candidate {second}:\n    main did not move", self.said)
        self.assertIn("a: its own lines are CHANGED", self.said)
        self.assertIn(f"Candidate {self.named('a')}: the same as before", self.seal("a")[1])

    def test_a_line_rebuilt_after_its_need_landed_still_seals_with_exit_0(self) -> None:
        self.intent("c", self.other, **{"c.txt": "c\n"})
        self.record(self.row("a"), self.row("b"), self.row("c", "b", base=self.other))
        self.sealed("b", "c")
        new = self.squash(self.other)
        self.on_line("c", "rebase", "-q", "--onto", new, self.other)
        self.record(self.row("b", state="landed 2026-12-23 #1"), self.row("c", "b", base=new))
        self.arc("candidate", "demo", "c")
        code, text = self.seal("c", "--name", "b-c")
        self.assertEqual(code, 0, text)
        self.assertIn("b: no longer in it", text)
        self.assertIn("c: its own lines are identical", text)

    def test_two_landings_do_not_share_a_branch_by_default(self) -> None:
        self.intent("a-b", **{"ab.txt": "x\n"})
        self.record(self.row("a"), self.row("b"), self.row("a-b"))
        self.sealed("a-b")
        self.arc("candidate", "demo", "a", "b")
        code, text = self.seal("a", "b")
        self.assertEqual(code, 1, text)
        self.assertIn("land/demo/a-b already holds other intents: a-b. Pass --name", text)
        self.assertEqual(self.seal("a", "b", "--name", "both")[0], 0)

    def test_serve_shows_the_sealed_candidate_beside_the_preview(self) -> None:
        boards = self.boards()
        self.assertIn("no sealed candidate", self.arc("candidate", "demo", "a", "--serve")[1])
        self.arc("preview", "demo")
        name = self.sealed("a")
        code, text = self.arc("candidate", "demo", "a", "--serve")
        self.assertEqual(code, 0, text)
        self.assertEqual(text.splitlines()[0], f"Candidate {name}")
        self.assertIn("http://127.0.0.1:4871/", text)
        self.assertEqual(set(boards.up), {4870, 4871})
        self.intent("a", **{"src/n.txt": "2\n"})
        text = self.arc("candidate", "demo", "a")[1]
        self.assertIn(f"The board on port 4871 still shows the earlier candidate {name}", text)
        code, text = self.arc("candidate", "demo", "a", "--serve")
        self.assertEqual(code, 1, text)
        self.assertIn(f"does not hold the sealed candidate {name}", text)
        code, text = self.arc("candidate", "demo", "--stop")
        self.assertIn("Stopped the candidate's board on port 4871", text)
        self.assertEqual(set(boards.up), {4870})
        self.assertEqual(self.arc("candidate", "demo", "a", "--serve", "--port", "4553")[0], 1)


if __name__ == "__main__":
    unittest.main()
