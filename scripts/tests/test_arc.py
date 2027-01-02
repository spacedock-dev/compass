"""An arc's record, its state, and what the skill's own files say about `arc.py`."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import unittest
from pathlib import Path
from typing import TYPE_CHECKING
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

if TYPE_CHECKING:
    from tests.arc_support import LINES, ArcTest, SealedTest, edited
    from tests.burndown_support import REPO_ROOT, git
else:
    from arc_support import LINES, ArcTest, SealedTest, edited
    from burndown_support import REPO_ROOT, git

import arc
import arc_git
from arc_record import parse_record

SKILL = REPO_ROOT / ".claude" / "skills" / "arc"
NAME = "0123456789ab on ba9876543210"


class RecordTest(ArcTest):
    def refused(self, *rows: str, **fields: str) -> str:
        self.record(*rows, **fields)
        code, text = self.arc("status", "demo")
        self.assertEqual(code, 2, text)
        self.assertIn("NOT READ. demo:", text)
        return text

    def test_new_makes_the_branch_the_worktree_and_a_record_other_worktrees_can_read(self) -> None:
        code, text = self.arc("new", "wait-reasons")
        self.assertEqual(code, 0, text)
        shown = git(self.repo, "show", "arcs:wait-reasons.md")
        self.assertTrue(shown.startswith("# wait-reasons\n"))
        self.assertEqual(git(self.repo, "rev-list", "--count", "refs/heads/arcs").strip(), "1")
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")
        code, text = self.arc("new", "wait-reasons")
        self.assertEqual(code, 1)
        self.assertIn("already there", text)
        self.assertEqual(self.arc("new", "second")[0], 0)

    def test_a_person_in_an_intents_worktree_is_shown_the_record_the_main_checkout_holds(
        self,
    ) -> None:
        self.record()
        self.repo = self.lines
        self.assertIn("demo: Starved", self.status())

    def test_a_record_that_is_still_the_template_is_not_read_as_an_arc(self) -> None:
        self.arc("new", "fresh")
        code, text = self.arc("status")
        self.assertEqual(code, 2)
        self.assertIn("line 3: Purpose still holds the template's text", text)

    def test_the_template_parses_once_its_blanks_are_filled(self) -> None:
        text = arc.TEMPLATE.read_text(encoding="utf-8").replace("<arc>", "demo")
        found = parse_record("demo", re.sub(r"<[^>]+>", "filled", text))
        self.assertEqual(found.fields["Cap"], "5")

    def test_a_malformed_line_is_named(self) -> None:
        good = self.row("a", range="none yet")
        cases = {
            "line 10: Cap is `lots`": ((good,), {"Cap": "lots"}),
            "line 14: Hold is `paused by Sam`": ((good,), {"Hold": "paused by Sam"}),
            "line 14: Hold is `blocked:`": ((good,), {"Hold": "blocked:"}),
            "line 14: Hold is `blocked`": ((good,), {"Hold": "blocked"}),
            "line 9: Met is yes, and the metric was never measured": ((good,), {"Met": "yes"}),
            "a date that does not exist: 2026-13-40": ((good,), {"Reading": "3 on 2026-13-40"}),
            "line 18: the row has 3 cells": (("| a | b | c |",), {}),
            "line 18: Purpose is empty": ((good.replace("why a", ""),), {}),
            "line 18: State is `done`": ((self.row("a", state="done"),), {}),
            "line 18: Path is `heavy`": ((self.row("a", path="heavy"),), {}),
            "line 18: Range is soon; write none yet": ((self.row("a", range="soon"),), {}),
            "line 18: `a` needs `ghost`, which has no row": ((self.row("a", "ghost"),), {}),
            "`a` needs itself": ((self.row("a", "b"), self.row("b", "a")), {}),
            "line 19: `a` is there twice": ((good, good), {}),
            "line 18: `preview` cannot name an intent": ((self.row("preview"),), {}),
            "line 18: `candidate` cannot name an intent": ((self.row("candidate"),), {}),
        }
        for message, (rows, fields) in cases.items():
            with self.subTest(message):
                self.assertIn(message, self.refused(*rows, **fields))

    def test_a_line_of_no_known_shape_is_named_and_not_skipped(self) -> None:
        good = self.row("a", range="none yet")
        for stray in (good.lstrip("| "), "a remark", "- **Owner:** Kim", "## More", "<!-- x -->"):
            with self.subTest(stray):
                self.assertIn("line 19: not a line this record has", self.refused(good, stray))
        self.record()
        path = self.repo / "arcs/demo.md"
        path.write_text(path.read_text().replace("- **Cap", "stray\n- **Cap"), encoding="utf-8")
        self.assertIn("line 10: not a line this record has: stray", self.arc("status", "demo")[1])

    def test_a_missing_line_is_named(self) -> None:
        self.record()
        path = self.repo / "arcs/demo.md"
        path.write_text(path.read_text().replace("- **Cap:** 5\n", ""), encoding="utf-8")
        self.assertIn("no line for: Cap", self.arc("status", "demo")[1])

    def test_a_cell_must_name_the_candidate_the_answer_and_a_real_day(self) -> None:
        land = f'{NAME}: land "yes" Sam, 2026-12-23'
        for cell in ("green", "0123456789ab: tests, passed", f"{NAME}:"):
            with self.subTest(check=cell):
                self.assertIn(f"Check is `{cell}`", self.refused(self.row("a", check=cell)))
        for cell in (
            "yes",
            '0123456789ab: "yes" Sam, 2026-12-23',
            f'{NAME}: "yes" Sam, 2026-12-23',
            f'{NAME}: land "" Sam, 2026-12-23',
            f"{NAME}: land yes Sam, 2026-12-23",
            f'{NAME}: land "yes" Sam, 2026-13-40',
            f'{NAME}: maybe "yes" Sam, 2026-12-23',
            f'{land}; no "stop" Sam, 2026-12-23',
            f"{land} carried to 0123456789ab",
        ):
            with self.subTest(decision=cell):
                self.assertIn(f"Decision is `{cell}`", self.refused(self.row("a", decision=cell)))
        self.record(
            self.row("a", range="none yet", check=f"{NAME}: passed", decision=land),
            self.row("b", range="none yet", decision=f"{land} carried to {NAME}"),
        )
        self.status()

    def test_a_finding_needs_no_tree_and_an_open_intent_does(self) -> None:
        cells = {
            "range": "none yet",
            "check": "no tree: the cache was not the cause",
            "decision": 'no tree: "good to know" Sam, 2026-12-23',
        }
        for state in ("finding", "kept", "dropped: too slow"):
            self.record(self.row("a", state=state, **cells))
            self.status()
        self.assertIn("only for a kept, dropped or finding", self.refused(self.row("a", **cells)))


class StateTest(ArcTest):
    def test_each_state_and_which_wins(self) -> None:
        one = self.row("a", range="none yet")
        two = self.row("b", range="none yet")
        met = {"Reading": "95% on 2026-12-20", "Met": "yes"}
        paused = {"Hold": "paused by Sam until the release"}
        blocked = {"Hold": "blocked: the vendor's review"}
        closed = {"Hold": 'closed by Sam: "enough"'}
        grew = {"Backlog": "4 on 2026-12-23, was 3"}
        kept = self.row("a", range="none yet", state="kept")
        cases: list[tuple[str, str, tuple[str, ...], dict[str, str]]] = [
            ("Flowing", "inside the cap", (one,), {}),
            ("Flowing", "inside the cap", (one,), {"Backlog": "3 on 2026-12-23, was 3"}),
            ("Starved", "nothing is open", (), {}),
            ("Starved", "nothing is open", (kept,), {"Cap": "1"}),
            ("Starved", "the backlog grew from 3 to 4", (), grew),
            ("Clogged", "at the cap: land or drop", (one, two), {"Cap": "2"}),
            ("Clogged", "from 3 to 4: say so and work it down; new work may", (one,), grew),
            ("Clogged", "at the cap: land or drop", (one, two), {"Cap": "2", **grew}),
            ("Blocked", "the vendor's review", (one, two), {"Cap": "2", **blocked}),
            ("Blocked", "the vendor's review", (), blocked),
            ("Paused", "the release", (one, two), {"Cap": "2", **paused}),
            ("Done", "95%", (one, two), {"Cap": "2", **met}),
            ("Done", "95%", (one,), {**met, **paused}),
            ("Done", "enough", (one,), closed),
        ]
        for word, why, rows, fields in cases:
            with self.subTest(word, fields=fields):
                self.record(*rows, **fields)
                text = self.status()
                self.assertEqual(text.splitlines()[0], f"demo: {word}")
                self.assertIn(why, text.splitlines()[1])

    def test_absences_are_spelled_out(self) -> None:
        landed = [self.row(f"l{n}", state=f"landed 2026-12-2{n} #{n}") for n in (0, 1)]
        self.record(self.row("a", range="none yet"), *landed)
        text = self.status()
        for words in ("NOT MEASURED since 2 landings", "no commits yet", "check: NOT RUN",
                      "decision: NONE", "path not chosen", "Backlog: not counted"):  # fmt: skip
            self.assertIn(words, text)
        self.record(*landed, Reading="22% on 2026-12-21")
        self.assertIn("1 intent(s) landed on or after that date", self.status())

    def test_status_says_who_cannot_join(self) -> None:
        for name in "bcd":
            self.intent(name, **{"app.txt": edited(LINES, l3=name)})
        self.record(self.row("b"), self.row("c"), self.row("d"))
        text = self.status()
        self.assertIn("CANNOT JOIN: CONFLICT with b in app.txt", text)
        self.assertEqual(text.count("CANNOT JOIN"), 2)

    def test_a_candidate_not_here_is_not_called_current(self) -> None:
        self.record(self.row("a", check=f"{NAME}: tests, passed"))
        self.assertIn("is not in this repository, so it cannot be compared", self.status())


class StaleTest(SealedTest):
    def cells(self, answer: str = "land") -> None:
        decision = f'{self.name}: {answer} "my words" Sam, 2026-12-23'
        self.record(self.row("a", check=f"{self.name}: tests, passed", decision=decision))

    def test_a_check_goes_stale_when_main_moves_or_the_intent_changes(self) -> None:
        self.cells()
        self.assertNotIn("EARLIER CANDIDATE", self.status())
        self.advance("other.txt", "x\n")
        text = self.status()
        self.assertIn("THIS CHECK IS FOR AN EARLIER CANDIDATE: main moved by 1 commit.", text)
        self.assertIn("THIS DECISION IS FOR AN EARLIER CANDIDATE: main moved by 1 commit.", text)
        self.intent("a", **{"app.txt": edited(LINES, l3="again")})
        self.assertIn("main moved by 1 commit and the intent changed: a", self.status())

    def test_the_same_tree_on_another_main_is_another_candidate(self) -> None:
        self.cells()
        # Main takes in the intent's own change, so the tree stays and what enters is nothing.
        git(self.repo, "checkout", "-q", "--detach", "origin/main")
        git(self.repo, "read-tree", "--reset", "-u", "land/demo/a")
        git(self.repo, "commit", "-q", "-m", "the same content")
        git(self.repo, "push", "-q", "origin", "HEAD:main")
        self.assertEqual(self.rev("origin/main^{tree}"), self.rev("land/demo/a^{tree}"))
        self.assertIn("THIS CHECK IS FOR AN EARLIER CANDIDATE", self.status())

    def test_a_no_is_shown_as_a_no(self) -> None:
        self.cells("no")
        self.assertIn(f'THE OWNER SAID NO to {self.name}: "my words" Sam', self.status())

    def test_a_newer_sealed_candidate_is_named(self) -> None:
        self.cells()
        self.assertNotIn("newest sealed", self.status())
        self.intent("a", **{"src/n.txt": "2\n"})
        newer = self.sealed("a")
        text = self.status()
        self.assertIn(f"newest sealed candidate: {newer}\n", text)
        self.assertIn("a: needs a new decision: main did not move", text)

    def test_status_leaves_no_objects_behind(self) -> None:
        self.cells()
        self.advance("app.txt", edited(LINES, l20="main"))
        self.status()  # the fetch may write; composing on the new main may not
        before = git(self.repo, "count-objects", "-v")
        self.status()
        self.assertEqual(git(self.repo, "count-objects", "-v"), before)

    def test_an_old_git_is_refused(self) -> None:
        with mock.patch.object(arc_git.Repo, "git", return_value="git version 2.44.1"):
            code, text = self.arc("status")
        self.assertEqual(code, 2)
        self.assertIn("needs Git 2.45 or newer", text)

    def test_a_reader_that_leaves_early_gets_no_traceback(self) -> None:
        read, write = os.pipe()
        os.close(read)
        done = subprocess.run(
            [sys.executable, "-B", str(SKILL / "scripts/arc.py"),
             "--repo-dir", str(self.repo), "status"],
            stdout=write, stderr=subprocess.PIPE, text=True, check=False,
        )  # fmt: skip
        os.close(write)
        self.assertEqual((done.returncode, done.stderr), (141, ""))


class SkillFilesTest(unittest.TestCase):
    def pages(self) -> list[Path]:
        return sorted(SKILL.rglob("*.md"))

    def test_every_link_and_every_path_the_skill_names_exists(self) -> None:
        self.assertTrue(self.pages())
        for page in self.pages():
            text = page.read_text(encoding="utf-8")
            for target in re.findall(r"\]\(([^)#\s]+)[^)]*\)", text):
                if "://" not in target:
                    self.assertTrue((page.parent / target).exists(), f"{page.name}: {target}")
            if "`$S` is `.claude/skills/burndown/scripts`" in text:
                text = text.replace("$S/", ".claude/skills/burndown/scripts/")
            named = re.findall(
                r"(?<![\w/.<>-])((?:\.claude/skills|\.github|scripts|docs|frontend|compass)/[\w./-]*\w)",
                text,
            )
            for name in named:
                if "arc-" not in name:
                    self.assertTrue((REPO_ROOT / name).exists(), f"{page.name}: {name}")

    def test_every_arc_command_and_option_the_skill_shows_is_one_this_script_has(self) -> None:
        usage = arc.options().format_help()
        for page in self.pages():
            for line in page.read_text(encoding="utf-8").splitlines():
                for command, rest in re.findall(r"(?:\$A|arc\.py) ([a-z]+)([^`#]*)", line):
                    self.assertIn(command, usage, page.name)
                    known = subprocess.run(
                        [sys.executable, "-B", str(SKILL / "scripts/arc.py"), command, "--help"],
                        capture_output=True, text=True, check=True,
                    ).stdout  # fmt: skip
                    for option in re.findall(r"(?<!\S)-{1,2}[A-Za-z][\w-]*", rest):
                        self.assertIn(option, known, f"{page.name}: {line}")

    def test_no_script_passes_600_lines(self) -> None:
        for path in (SKILL / "scripts").glob("*.py"):
            self.assertLess(len(path.read_text(encoding="utf-8").splitlines()), 600, path.name)

    def test_codex_finds_the_skill(self) -> None:
        alias = REPO_ROOT / ".agents" / "skills" / "arc"
        self.assertEqual(os.readlink(alias), "../../.claude/skills/arc")
        self.assertIn("$arc", (SKILL / "agents" / "openai.yaml").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
