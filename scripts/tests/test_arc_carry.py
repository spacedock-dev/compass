"""When a person's decision carries over to a new candidate, and every case where it must not."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from typing import TYPE_CHECKING

sys.path.insert(0, str(Path(__file__).resolve().parent))

if TYPE_CHECKING:
    from tests.arc_support import (
        LINES,
        ArcTest,
        SealedTest,
        edited,
        fixture,
        page_record,
        write,
    )  # fmt: skip
    from tests.burndown_support import git
else:
    from arc_support import (
        LINES,
        ArcTest,
        SealedTest,
        edited,
        fixture,
        page_record,
        write,
    )  # fmt: skip
    from burndown_support import git

from unittest import mock

import arc_board
import arc_carry
from arc_compose import Part, Sealed, seal_at, seals
from arc_git import BUILT, FIXTURE, PAGE_RECORD, Repo
from arc_record import ArcError

CARRIES = "a: decision carries over: main moved by 1 commit, no shared source files"
NEEDS_NEW = "a: needs a new decision: "


class CarryTest(SealedTest):
    def setUp(self) -> None:
        super().setUp()
        self.cell = f'{self.name}: land "land it" Sam, 2026-12-23'
        self.decide(self.cell)

    def decide(self, cell: str) -> None:
        self.record(self.row("a", decision=cell))

    def again(self) -> str:
        """Seal on the main there is now; what the seal says about the decision."""
        self.new = self.sealed("a")
        return self.said

    def refused(self, words: str) -> None:
        """The seal asks for a new decision, and offers no text for the cell."""
        self.asks_again(self.again(), words)

    def asks_again(self, text: str, words: str) -> None:
        self.assertIn(f"{NEEDS_NEW}{words}", text)
        self.assertNotIn("decision carries over", text)
        self.assertNotIn("carried to", text)

    def test_it_carries_when_only_main_moved_and_no_file_is_shared(self) -> None:
        self.advance("other.txt", "x\n")
        for text in (self.again(), self.status()):
            self.assertIn(f"{CARRIES}; ignored generated files: none", text)
            self.assertIn(f"Decision cell for a: {self.cell} carried to {self.new}\n", text)
            self.assertNotIn("the built page also differs", text)
        self.assertIn("The check must name this candidate", self.said)

    def test_a_recorded_carry_is_not_asked_for_again(self) -> None:
        self.advance("other.txt", "x\n")
        self.again()
        self.decide(f"{self.cell} carried to {self.new}")
        text = self.status()
        self.assertIn(CARRIES, text)
        self.assertNotIn("THIS DECISION IS FOR AN EARLIER CANDIDATE", text)
        self.assertNotIn("Decision cell for a", text)
        self.advance("app.txt", edited(LINES, l25="main"))
        self.assertIn("THIS DECISION IS FOR AN EARLIER CANDIDATE", self.status())

    def test_each_doubt_about_the_two_candidates_is_a_no(self) -> None:
        self.advance("other.txt", "x\n")
        self.again()
        self.assertIn(CARRIES, self.status())
        repo = Repo(self.repo)
        old = seal_at(repo, "demo", self.rev("land/demo/a^2"))
        assert old
        twin = Sealed(old.commit, old.tree, old.base, {"b": old.parts["a"]})
        both = mock.patch.object(arc_carry, "seals", return_value=[old, twin])
        lost = mock.patch.object(arc_carry, "own_change", side_effect=ArcError("no such object"))
        with self.subTest("a commit that cannot be read is never no difference"):
            missing = "1" * 40
            for pair in ((missing, self.main), (self.main, missing)):
                with self.assertRaisesRegex(ArcError, "git ls-tree 1{40} -- failed: fatal: "):
                    repo.normal(*pair)
        with self.subTest("two of one name"), both:
            self.asks_again(self.status(), f"more than one candidate is named {self.name}")
        with self.subTest("unreadable"), lost:
            self.asks_again(self.status(), "it could not be compared: no such object")
        with self.subTest("found by its main too"):
            other = f"{self.name[:12]} on {'0' * 12}"
            self.decide(self.cell.replace(self.name, other))
            gone = "the candidate that was decided on, {}, is not in this repository"
            self.asks_again(self.status(), gone.format(other))
        with self.subTest("a no"):
            self.decide(self.cell.replace("land ", "no ", 1))
            text = self.seal("a")[1]
            self.assertIn("the same as before", text)
            self.asks_again(text, "the owner said no, and a no carries nowhere")
        self.decide(self.cell)
        with self.subTest("source put into the sealed commit by hand"):
            git(self.built, "checkout", "-q", "land/demo/a")
            write(self.built, "extra.txt", "nobody chose this\n")
            git(self.built, "add", "-A")
            git(self.built, "commit", "-q", "--amend", "--no-edit")
            words = f"{self.named('a')} holds source that its intents do not make"
            self.asks_again(self.status(), words)
        with self.subTest("the first one's branch is gone"):
            alone = git(self.repo, "commit-tree", "-p", self.rev("main"), "-m", "x",
                        "-m", f"Arc-Intent: demo/a {old.parts['a'].tip} {self.main}",
                        self.rev("land/demo/a^{tree}")).strip()  # fmt: skip
            git(self.built, "checkout", "-q", "--detach")
            git(self.repo, "update-ref", "refs/heads/land/demo/a", alone)
            self.asks_again(self.status(), gone.format(self.name))

    def test_a_commit_that_names_its_intents_badly_is_not_a_candidate(self) -> None:
        tree, tip = self.rev("land/demo/a^{tree}"), self.rev("arc/demo/a")
        good = f"Arc-Intent: demo/a {tip} {self.main}"
        for lines, wanted in (
            (good, 1),
            (f"{good}\n{good}", 0),
            (f"{good}\nArc-Intent: demo/b", 0),
            (f"{good}\nArc-Intent: other/b {tip} {self.main}", 0),
        ):
            with self.subTest(lines):
                made = git(self.repo, "commit-tree", "-p", self.main, "-m", "x", "-m", lines, tree)
                git(self.repo, "update-ref", "refs/heads/land/demo/a", made.strip())
                self.assertEqual(len(seals(Repo(self.repo), "demo")), wanted)

    def test_an_overlap_only_in_generated_content_carries_and_is_named(self) -> None:
        self.advance("src/z.txt", "main's page\n")
        self.advance(BUILT[0], "BUILT\na\nmain's page\n")
        self.advance(PAGE_RECORD, page_record("120", "10", "20"))
        text = self.again()
        self.assertIn("main moved by 3 commits, no shared source files; ignored generated", text)
        self.assertIn(f"files: {BUILT[0]}\n", text)
        self.assertIn("the built page also differs because main changed the page", text)

    def test_generated_text_written_by_hand_that_differs_is_printed_in_full(self) -> None:
        self.advance(PAGE_RECORD, page_record("120", "10", "20"))
        self.arc("candidate", "demo", "a")
        write(self.built, PAGE_RECORD, page_record("150", "10", "20", "30"))
        text = self.again()
        self.assertIn(f"ignored generated files: {PAGE_RECORD}", text)
        said = text[text.index("a: decision carries over") :]
        self.assertIn(f"for {self.new}, written by hand in {PAGE_RECORD}:", said)
        self.assertIn("+ On 2026-12-20 the page grew by 30 bytes", said)
        self.assertIn("+ The packaged page may be at most **150 bytes**.", said)

    def test_a_shared_source_file_needs_a_new_decision(self) -> None:
        self.advance("app.txt", edited(LINES, l25="main"))
        self.refused("main changed files this candidate changes: app.txt")

    def test_the_source_part_of_a_partly_derived_file_still_overlaps(self) -> None:
        self.intent("a", **{PAGE_RECORD: page_record("100", "10", tail="The intent's end.")})
        self.decide(f'{self.sealed("a")}: land "land it" Sam, 2026-12-23')
        text = page_record("100", "10").replace("Intro.", "Main's intro.")
        self.advance(PAGE_RECORD, text)
        self.refused(f"main changed files this candidate changes: {PAGE_RECORD}")

    def test_a_changed_indent_needs_a_new_decision(self) -> None:
        self.intent("a", **{"src/n.txt": " 1\n"})
        self.advance("other.txt", "x\n")
        self.refused("the intent changed: a")

    def test_another_set_of_intents_needs_a_new_decision(self) -> None:
        self.intent("b", **{"b.txt": "b\n"})
        self.advance("other.txt", "x\n")
        self.record(self.row("a", decision=self.cell), self.row("b", decision=self.cell))
        self.arc("candidate", "demo", "a", "b")
        text = self.seal("a", "b", "--name", "a")[1]
        self.assertIn(f"{NEEDS_NEW}it was for a, and this holds a, b", text)
        self.assertIn("b: needs a new decision: it was for a, and this holds a, b", text)

    def test_the_same_main_with_another_tree_needs_a_new_decision(self) -> None:
        self.arc("candidate", "demo", "a")
        write(self.built, FIXTURE, fixture("another stamp"))
        self.refused("main did not move, so what differs is in the candidate itself")

    def test_a_chain_is_always_judged_from_the_candidate_the_person_saw(self) -> None:
        self.advance("other.txt", "x\n")
        self.decide(f"{self.cell} carried to {'1' * 12} on {self.rev('main')[:12]}")
        self.advance("more.txt", "x\n")
        text = self.again()
        self.assertIn("a: decision carries over: main moved by 2 commits", text)
        self.assertIn(f"Decision cell for a: {self.cell} carried to {self.new}\n", text)
        # Shared between the first and the second, and not between the second and the third.
        self.advance("app.txt", edited(LINES, l25="main"))
        self.again()
        self.decide(f"{self.cell} carried to {self.new}")
        self.advance("last.txt", "x\n")
        self.refused("main changed files this candidate changes: app.txt")

    def test_a_main_that_was_rewritten_carries_nothing(self) -> None:
        git(self.repo, "commit", "-q", "--amend", "-m", "rewritten")
        git(self.repo, "push", "-q", "--force", "origin", "main")
        new = self.rev("main")
        self.on_line("a", "rebase", "-q", "--onto", new, self.main)
        self.record(self.row("a", decision=self.cell, base=new))
        self.refused(f"{self.rev('main')[:12]} does not come after {self.main[:12]} on main")

    def test_a_page_that_differs_with_no_cause_on_main_carries_nothing(self) -> None:
        self.advance("other.txt", "x\n")
        script = f"for n in {BUILT!r}: open(n, 'w').write('odd')"
        with mock.patch.object(arc_board, "BUILD", ((sys.executable, "-c", script),)):
            text = self.again()
        self.assertIn(f"{NEEDS_NEW}the built page differs, and main did not change the page", text)


class RebasedTest(ArcTest):
    """The intent's line may be rebuilt on a later main, as long as every byte it brings stays."""

    BODY = "def f{n}():\n    begin()\n    middle()\n    end()\n    done()\n    return\n\n\n"

    def carried(self, before: str, first: str, second: str) -> str:
        """Decide on `first`, then rebuild the line as `second` on a main that moved elsewhere."""
        self.advance("m.py", before)
        self.main = self.rev("main")
        self.intent("a", "main", **{"m.py": first})
        self.record(self.row("a"))
        name = self.sealed("a")
        self.advance("other.txt", "x\n")
        git(self.repo, "branch", "-q", "-D", "arc/demo/a")
        self.intent("a", "main", **{"m.py": second})
        self.record(self.row("a", decision=f'{name}: land "yes" Sam, 2026-12-23'))
        self.sealed("a")
        return self.said

    def test_a_line_rebuilt_with_the_same_bytes_carries(self) -> None:
        body = "".join(LINES)
        text = self.carried(body, body + "tail\n", body + "tail\n")
        self.assertIn(CARRIES, text)

    def test_a_hunk_that_moved_to_a_twin_place_does_not_carry(self) -> None:
        same = self.BODY.replace("f{n}", "f")
        moved = same.replace("    done()\n", "    DELETE()\n    done()\n")
        text = self.carried(same * 3, moved + same * 2, same * 2 + moved)
        self.assertIn(f"{NEEDS_NEW}the candidate's own files differ: m.py", text)


class OwnChangeTest(ArcTest):
    def change(self, before: str, after: str) -> bytes:
        repo = Repo(self.repo)
        base, tip = self.rev(before), self.rev(after)
        return arc_carry.own_change(repo, Part(tip, base), self.main)

    def test_an_intents_own_change_is_compared_byte_for_byte(self) -> None:
        text = "if x:\n    safe()\n    delete_all()\n"
        first = self.intent("a", **{"m.py": text})
        cases = {
            "indent": {"m.py": "if x:\n    safe()\ndelete_all()\n"},
            "trailing space": {"m.py": text.replace("safe()", "safe() ")},
            "line ending": {"m.py": text.replace("safe()\n", "safe()\r\n")},
            "last newline": {"m.py": text.rstrip("\n")},
            "another path": {"n.py": text},
        }
        seen = {self.change("main", first)}
        for number, (what, files) in enumerate(cases.items()):
            with self.subTest(what):
                found = self.change("main", self.intent(f"b{number}", **files))
                self.assertNotIn(found, seen)
                seen.add(found)

    def test_a_mode_and_a_binary_change_count(self) -> None:
        self.intent("a", **{"m.sh": "x\n", "p.bin": "\0one"})
        self.intent("b", **{"m.sh": "x\n", "p.bin": "\0two"})
        self.assertNotEqual(self.change("main", "arc/demo/a"), self.change("main", "arc/demo/b"))
        git(self.lines, "checkout", "-q", "arc/demo/a")
        (self.lines / "m.sh").chmod(0o755)
        git(self.lines, "commit", "-q", "-a", "-m", "mode")
        git(self.lines, "checkout", "-q", "--detach")
        self.assertNotEqual(self.change("main", "arc/demo/a"), self.change("main", "arc/demo/a^"))

    def test_only_where_main_put_the_hunk_is_let_go(self) -> None:
        self.intent("a", **{"app.txt": edited(LINES, l20="a")})
        self.advance("app.txt", "new\nnew\n" + "".join(LINES))
        self.intent("b", "main", **{"app.txt": "new\nnew\n" + edited(LINES, l20="a")})
        self.assertEqual(self.change(self.main, "arc/demo/a"), self.change("main", "arc/demo/b"))


if __name__ == "__main__":
    unittest.main()
