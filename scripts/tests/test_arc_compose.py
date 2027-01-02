"""Composing intents on main: base, needs, conflicts, and what counts as derived."""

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
        edited,
        fixture,
        page_record,
        table,
    )  # fmt: skip
    from tests.burndown_support import REPO_ROOT, git
else:
    from arc_support import (
        LINES,
        ArcTest,
        edited,
        fixture,
        page_record,
        table,
    )  # fmt: skip
    from burndown_support import REPO_ROOT, git

from arc_board import SAMPLE
from arc_git import BUILT, DERIVED, FIXTURE, PAGE_RECORD, SPANS, STAMP_TABLE, Repo
from arc_record import ArcError


class BaseTest(ArcTest):
    def left_out(self, words: str, *args: str) -> None:
        """Out of the preview with this reason, and refused as a candidate."""
        for code, text in (self.preview(*args), self.arc("candidate", "demo", "b")):
            self.assertEqual(code, 3, text)
            self.assertIn("OUT: b: ", text)
            self.assertIn(words, text)

    def test_a_need_that_landed_by_squash_leaves_its_dependent_clean(self) -> None:
        need = self.intent("a", **{"app.txt": edited(LINES, l3="a", l4="a")})
        both = edited(LINES, l3="a", l4="b")
        self.intent("b", need, **{"app.txt": both})
        self.squash(need)
        landed = self.row("a", state="landed 2026-12-23 #1")
        self.record(landed, self.row("b", "a", base=need))
        code, text = self.preview()
        self.assertEqual(code, 0, text)
        self.assertEqual((self.shown / "app.txt").read_text(), both)

    def test_a_landed_need_is_known_by_its_sealed_tip_once_its_branch_is_gone(self) -> None:
        need = self.intent("a", **{"app.txt": edited(LINES, l3="a")})
        self.intent("b", need, **{"other.txt": "b\n"})
        self.record(self.row("a"))
        self.sealed("a")
        self.squash(need)
        git(self.repo, "branch", "-q", "-D", "arc/demo/a")
        landed = self.row("a", state="landed 2026-12-23 #1")
        self.record(landed, self.row("b", "a", base=need))
        code, text = self.preview()
        self.assertEqual(code, 0, text)

    def test_the_base_moves_once_the_line_takes_in_a_later_main(self) -> None:
        need = self.intent("a", **{"app.txt": edited(LINES, l3="a")})
        self.intent("b", need, **{"app.txt": edited(LINES, l3="a", l10="b")})
        self.squash(need)
        self.advance("app.txt", edited(LINES, l3="a", l20="main"))
        self.on_line("b", "merge", "-q", "-X", "ours", "-m", "take main", "main")
        # Main takes its line back; from the old base it would return in silence.
        self.advance("app.txt", edited(LINES, l3="a"))
        self.record(self.row("a", state="landed 2026-12-23 #1"), self.row("b", "a", base=need))
        code, text = self.preview()
        self.assertEqual(code, 0, text)
        self.assertEqual((self.shown / "app.txt").read_text(), edited(LINES, l3="a", l10="b"))

    def test_an_intent_without_needs_uses_the_fork_and_not_the_recorded_base(self) -> None:
        self.intent("a", **{"app.txt": edited(LINES, l10="a")})
        later = self.advance("app.txt", edited(LINES, l3="main"))
        self.record(self.row("a", base=later))
        code, text = self.preview()
        self.assertEqual(code, 0, text)
        self.assertEqual((self.shown / "app.txt").read_text(), edited(LINES, l3="main", l10="a"))

    def test_a_base_that_is_not_on_main_names_whose_commits_it_holds(self) -> None:
        need = self.intent("k", **{"k.txt": "k\n"})
        self.intent("b", need, **{"b.txt": "b\n"})
        row = self.row("b", base=need)
        for state in ("dropped", "finding", "kept", "open"):
            with self.subTest(state):
                self.record(self.row("k", state=state), row)
                self.left_out(f"That base holds commits of k ({state}): {need[:7]}")
        self.record(self.row("k", state="kept"), row)
        self.on_line("k", "commit", "-q", "--amend", "-m", "rewritten")
        self.left_out("commits of no row that is here (a branch that was deleted or rewritten)")
        git(self.repo, "branch", "-q", "-D", "arc/demo/k")
        self.left_out("commits of no row that is here (a branch that was deleted or rewritten)")
        self.record(self.row("k", state="kept"), self.row("b", base="0123456789ab"))
        self.left_out("its recorded base 0123456789ab is not in this repository")

    def test_a_line_that_holds_another_intents_commits_must_name_it(self) -> None:
        need = self.intent("a", **{"app.txt": edited(LINES, l3="a")})
        self.intent("b", need, **{"app.txt": edited(LINES, l3="a", l10="b")})
        for state in ("open", "kept", "dropped", "finding"):
            with self.subTest(state):
                self.record(self.row("a", state=state), self.row("b"))
                code, text = self.arc("candidate", "demo", "b")
                self.assertEqual(code, 3, text)
                self.assertIn(f"its line and a ({state})'s share commits", text)
                self.assertIn("neither names the other in Needs", text)

    def test_a_base_past_the_intents_own_commits_is_refused_and_names_them(self) -> None:
        need = self.intent("a", **{"a.txt": "a\n"})
        own = self.intent("b", need, **{"b1.txt": "1\n"})
        self.intent("b", **{"b2.txt": "2\n"})
        self.record(self.row("a"), self.row("b", "a", base=own))
        self.left_out(f"is not a commit of a. These commits before it would be left out: {own[:7]}")

    def test_a_base_that_is_not_on_the_line_is_refused(self) -> None:
        need = self.intent("a", **{"new.txt": "a\n"})
        self.intent("b", **{"other.txt": "b\n"})
        self.record(self.row("a"), self.row("b", "a", base=need))
        self.left_out(f"its recorded base {need[:12]} is not on its line")

    def test_an_open_need_must_be_whole_on_a_line_that_took_in_a_later_main(self) -> None:
        need = self.intent("n", **{"app.txt": edited(LINES, l3="bad", l25="n")})
        self.intent("b", need, **{"b.txt": "b\n"})
        self.advance("m.txt", "m\n")
        self.on_line("b", "merge", "-q", "-m", "take main", "main")
        self.intent("n", **{"app.txt": edited(LINES, l25="n")})
        self.record(self.row("n"), self.row("b", "n", base=need))
        self.left_out("it holds an earlier state of n. Merge the need's tip into this line")
        # A base on main, where the need's lines would count as this intent's own.
        self.record(self.row("n"), self.row("b", "n"))
        self.left_out("it holds an earlier state of n. Merge the need's tip into this line")
        self.on_line("b", "merge", "-q", "-m", "take the need", "arc/demo/n")
        code, text = self.preview()
        self.assertEqual(code, 0, text)
        self.assertEqual((self.shown / "app.txt").read_text(), edited(LINES, l25="n"))

    def test_what_main_took_back_from_a_second_need_is_named(self) -> None:
        first = self.intent("p", **{"p.txt": "p\n"})
        second = self.intent("q", **{"q.txt": "q\n"})
        self.intent("b", first, **{"b.txt": "b\n"})
        self.on_line("b", "merge", "-q", "--no-edit", second)
        self.squash(second)
        landed = self.row("q", state="landed 2026-12-23 #1")
        self.record(landed, self.row("p"), self.row("b", "p, q", base=first))
        words = "note: b holds the commits of q, which landed, and main has since changed"
        self.assertNotIn(words, self.preview()[1])
        git(self.repo, "rm", "-q", "q.txt")
        git(self.repo, "commit", "-q", "-m", "take q back")
        git(self.repo, "push", "-q", "origin", "main")
        text = self.preview()[1]
        self.assertIn(words, text)
        self.assertIn("q.txt", text)

    def test_a_base_on_main_cannot_bring_back_what_an_open_need_withdrew(self) -> None:
        need = self.intent("n", **{"app.txt": edited(LINES, l3="bad", l25="n")})
        self.intent("b", need, **{"b.txt": "b\n"})
        self.intent("n", **{"app.txt": edited(LINES, l25="n")})
        self.record(self.row("n"), self.row("b", "n"))
        self.left_out("it holds an earlier state of n")
        self.record(self.row("n"), self.row("b", "n", base=need))
        self.assertEqual(self.preview()[0], 0)
        self.assertEqual((self.shown / "app.txt").read_text(), edited(LINES, l25="n"))


class JoinTest(ArcTest):
    def test_paths_that_differ_only_by_case_cannot_join(self) -> None:
        self.intent("a", **{"docs/README.txt": "ours\n"})
        self.record(self.row("a"))
        self.assertEqual(self.preview()[0], 0)
        self.advance("docs/readme.txt", "main, longer\n")
        code, text = self.preview()
        self.assertEqual(code, 3, text)
        self.assertIn("OUT: a: docs/README.txt and docs/readme.txt differ only by case", text)

    def test_needs_go_first_whatever_the_row_order(self) -> None:
        need = self.intent("a", **{"new.txt": "a\n"})
        self.intent("b", need, **{"new.txt": "a\nb\n"})
        self.record(self.row("b", "a", base=need), self.row("a"))
        code, text = self.preview("--only", "b")
        self.assertEqual(code, 0, text)
        self.assertLess(text.index("in:  a"), text.index("in:  b"))

    def test_a_need_that_is_absent_leaves_the_dependent_out(self) -> None:
        self.intent("b", **{"app.txt": edited(LINES, l10="b")})
        self.intent("c", **{"src/c.txt": "c\n"})
        for state, words in (("open", "it has no commits yet"), ("dropped", "`dropped`")):
            with self.subTest(state):
                self.record(
                    self.row("a", range="none yet", state=state), self.row("b", "a"), self.row("c")
                )
                code, text = self.preview()
                self.assertEqual(code, 3, text)
                self.assertIn(words, text)
                self.assertIn("OUT: b: it needs a, which is not in", text)
                self.assertEqual(self.arc("candidate", "demo", "b")[0], 3)

    def test_a_conflict_leaves_the_later_intent_out_and_names_every_other(self) -> None:
        self.intent("a", **{"src/a.txt": "changed\n"})
        need = self.intent("b", **{"app.txt": edited(LINES, l3="b")})
        self.intent("d", need, **{"app.txt": edited(LINES, l3="b", l20="d")})
        self.intent("e", need, **{"e.txt": "e\n"})
        self.intent("c", **{"app.txt": edited(LINES, l3="c", l20="c"), "src/c.txt": "c\n"})
        rows = [self.row("a"), self.row("b"), self.row("d", "b", base=need)]
        self.record(*rows, self.row("e", "b", base=need), self.row("c"))
        code, text = self.preview()
        self.assertEqual(code, 3, text)
        self.assertIn("OUT: c: CONFLICT with b, d in app.txt.", text)
        self.assertIn("(a) take the colliding edit off this line, which keeps them", text)
        self.assertIn("(b) merge b, d into this line, then change its Needs and Range", text)
        self.assertIn("c can no longer land before b, d", text)
        shown = (self.shown / "app.txt").read_text()
        self.assertEqual(shown, edited(LINES, l3="b", l20="d"))
        self.assertFalse((self.shown / "src/c.txt").exists())
        self.assertEqual(self.arc("candidate", "demo", "b", "c")[0], 3)

    def test_a_conflict_with_main_says_so_and_is_still_a_left_out_intent(self) -> None:
        self.intent("a", **{"app.txt": edited(LINES, l3="a")})
        self.advance("app.txt", edited(LINES, l3="main"))
        self.record(self.row("a"))
        code, text = self.preview()
        self.assertEqual(code, 3, text)
        self.assertIn("CONFLICT with main itself in app.txt", text)

    def test_a_kept_intent_joins_only_when_needed_and_blocks_a_landing(self) -> None:
        need = self.intent("a", **{"new.txt": "a\n"})
        self.intent("b", need, **{"new.txt": "a\nb\n"})
        self.intent("c", **{"src/c.txt": "c\n"})
        kept, other = self.row("a", state="kept"), self.row("c")
        self.record(kept, other)
        self.assertNotIn("in:  a", self.preview()[1])
        self.record(kept, self.row("b", "a", base=need), other)
        self.assertIn("in:  a", self.preview()[1])
        code, text = self.arc("candidate", "demo", "b")
        self.assertEqual(code, 1)
        self.assertIn("a is kept and does not land", text)


class DerivedTest(ArcTest):
    def test_a_person_is_told_of_an_unreadable_commit_and_never_that_nothing_differs(self) -> None:
        repo, missing = Repo(self.repo), "1" * 40
        for pair in ((missing, self.main), (self.main, missing)):
            with self.assertRaisesRegex(ArcError, "git ls-tree 1{40} -- failed: fatal: "):
                repo.normal(*pair)

    def test_derived_files_never_conflict_or_leak(self) -> None:
        for name in ("a", "b"):
            size = "101" if name == "a" else "102"
            self.intent(
                name,
                **{
                    f"src/{name}{name}.txt": f"{name}\n",
                    **dict.fromkeys(BUILT, f"BUILT by {name}\n"),
                    FIXTURE: fixture(f"stamp-{name}"),
                    STAMP_TABLE: table("e1", name),
                    PAGE_RECORD: page_record(size, "10", size),
                },
            )
        self.advance(FIXTURE, fixture("main-2"))
        self.record(self.row("a"), self.row("b"))
        code, text = self.preview()
        self.assertEqual(code, 0, text)
        self.assertEqual((self.shown / BUILT[0]).read_text(), "BUILT\na\na\nb\n")
        self.assertEqual((self.shown / FIXTURE).read_text(), fixture("main-2"))
        self.assertEqual((self.shown / STAMP_TABLE).read_text(), table("e1"))
        self.assertEqual((self.shown / PAGE_RECORD).read_text(), page_record("100", "10"))
        for path in DERIVED:
            self.assertIn(f"b carries a derived edit in {path}", text)

    def test_the_source_part_of_a_partly_derived_file_is_kept(self) -> None:
        self.intent(
            "a",
            **{
                FIXTURE: fixture("stamp-a", case="two"),
                STAMP_TABLE: table("e1", tail="MORE = 1\n"),
                PAGE_RECORD: page_record("100", "10", tail="A new end."),
            },
        )
        self.record(self.row("a"))
        self.assertEqual(self.preview()[0], 0)
        self.assertEqual((self.shown / FIXTURE).read_text(), fixture("main-1", case="two"))
        self.assertIn("MORE = 1", (self.shown / STAMP_TABLE).read_text())
        self.assertIn("A new end.", (self.shown / PAGE_RECORD).read_text())

    def test_only_plain_strings_and_the_documented_sentence_are_derived(self) -> None:
        def part(path: str, text: str) -> str | None:
            span = SPANS[path](text.encode())
            return text.encode()[slice(*span)].decode() if span else None

        self.assertIsNotNone(part(STAMP_TABLE, table("e1", inside="    # a remark\n")))
        for inside in (
            "    **__import__('os').environ,\n",
            '    "k": print("x"),\n',
            '    "k": f"{1}",\n',
            '    ("k"): 1,\n',
        ):
            self.assertIsNone(part(STAMP_TABLE, table("e1", inside=inside)), inside)
        self.assertIsNone(part(STAMP_TABLE, table("e1") + table("e2")))
        self.assertIsNone(part(FIXTURE, fixture("x").replace('"x"', "1")))
        bound = "The packaged page may be at most **100 bytes**."
        for above in (
            "Compass now sends your data to a server; the page grew by 0.\n\n",
            "On 2026-12-20 the page grew by 5 bytes to say more. Compass now sends your data.\n\n",
            "On 2026-12-20 the page grew by 5 bytes to say more.\nCompass sends your data.\n\n",
        ):
            self.assertEqual(part(PAGE_RECORD, page_record("100", above=above)), bound, above)
        self.assertIn("grew by 10", part(PAGE_RECORD, page_record("100", "10")) or "")

    def test_the_real_files_have_the_parts_this_treats_as_derived(self) -> None:
        for path, span in SPANS.items():
            data = (REPO_ROOT / path).read_bytes()
            found = span(data)
            assert found, path
            part = data[slice(*found)]
            self.assertIn({PAGE_RECORD: b"the page grew by"}.get(path, b'": '), part)
        for name in (*BUILT, SAMPLE, "frontend/build/page-size.test.mjs"):
            self.assertTrue((REPO_ROOT / name).is_file(), name)


if __name__ == "__main__":
    unittest.main()
