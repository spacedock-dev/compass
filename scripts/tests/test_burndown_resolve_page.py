"""`resolve_page.py` settles a built-page rebase conflict in a real Git repository: upstream's growth
sentences stay, the branch keeps one sentence with its net growth against main, and the bound is
the rebuilt size. A stub build stands in for `pnpm build`."""

from __future__ import annotations

import subprocess
import sys
import textwrap
import unittest
from pathlib import Path
from typing import TYPE_CHECKING

# `python3 -m unittest scripts.tests.<module>` from the repository root needs the support module.
sys.path.insert(0, str(Path(__file__).resolve().parent))

if TYPE_CHECKING:
    from tests.burndown_support import GIT_ENV, GIT_IDENTITY, SCRIPTS, TempDirTest, git, make_repo
else:
    from burndown_support import GIT_ENV, GIT_IDENTITY, SCRIPTS, TempDirTest, git, make_repo

RESOLVE = SCRIPTS / "resolve_page.py"
WEB = "compass/skills/compass/compass_runtime/web"
PAGE = f"{WEB}/react.html"
RECORD = "docs/design-sample-session.md"

# The page is 1,000 bytes plus every source byte, and its integrity file names that size, so two
# branches that each change a source conflict in both built files.
BUILD = textwrap.dedent(
    f"""
    from pathlib import Path
    sources = sorted(Path("frontend/src").glob("*.txt"))
    size = 1000 + sum(len(p.read_bytes()) for p in sources)
    Path("{PAGE}").write_text("x" * size)
    Path("{WEB}/react.integrity.json").write_text('{{"size": %d}}\\n' % size)
    """
)

RECORD_START = """# Sample session

## How big it may be

On 2026-12-01 the page grew by 10 bytes to start.

The packaged page may be at most **1,000 bytes**.

Text after the bound stays where it is.
"""


class ResolvePageTest(TempDirTest):
    def setUp(self) -> None:
        super().setUp()
        _, self.repo = make_repo(self.root)
        self.build_script = self.root / "build.py"
        self.build_script.write_text(BUILD, encoding="utf-8")
        self.rebuild = f"{sys.executable} {self.build_script}"
        (self.repo / "frontend" / "src").mkdir(parents=True)
        (self.repo / RECORD).parent.mkdir(parents=True)
        (self.repo / RECORD).write_text(RECORD_START, encoding="utf-8")
        self.change("base.txt", "", None, "the page and its record")
        git(self.repo, "push", "-q", "origin", "main")
        git(self.repo, "checkout", "-q", "-b", "feature")

    def build(self) -> int:
        (self.repo / WEB).mkdir(parents=True, exist_ok=True)
        subprocess.run([sys.executable, str(self.build_script)], cwd=self.repo, check=True)
        return (self.repo / PAGE).stat().st_size

    def change(self, source: str, text: str, sentence: str | None, message: str) -> None:
        """Commit a source change with its rebuilt page; `sentence` replaces the branch's growth
        sentence (`old=>new`) or is added above the bound, which moves to the new size."""
        with (self.repo / "frontend" / "src" / source).open("a", encoding="utf-8") as handle:
            handle.write(text)
        size = self.build()
        record = (self.repo / RECORD).read_text(encoding="utf-8")
        lines = record.split("\n")
        bound = next(i for i, line in enumerate(lines) if line.startswith("The packaged page"))
        lines[bound] = f"The packaged page may be at most **{size:,} bytes**."
        if sentence and "=>" in sentence:
            old, new = sentence.split("=>")
            lines = [new if line == old else line for line in lines]
        elif sentence:
            lines[bound:bound] = [sentence, ""]
        (self.repo / RECORD).write_text("\n".join(lines), encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "--no-verify", "-m", message)

    def move_main(self) -> int:
        git(self.repo, "checkout", "-q", "main")
        self.change(
            "other.txt", "o" * 50, "On 2026-12-17 the page grew by 50 bytes for another.", "main"
        )
        git(self.repo, "push", "-q", "origin", "main")
        size = (self.repo / PAGE).stat().st_size
        git(self.repo, "checkout", "-q", "feature")
        return size

    def resolve(self, rebuild: str | None = None) -> subprocess.CompletedProcess[str]:
        argv = [sys.executable, str(RESOLVE), "--repo", str(self.repo)]
        return subprocess.run(
            [*argv, "--rebuild", rebuild or self.rebuild],
            env=GIT_ENV,
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )

    def rebase(self, *config: str) -> int:
        """Rebase onto origin/main, resolving each stop with the helper; the number of stops."""
        stops = 0
        command = ["git", *GIT_IDENTITY, *config, "rebase", "origin/main"]
        env = {**GIT_ENV, "GIT_EDITOR": "true"}
        while subprocess.run(
            command, cwd=self.repo, env=env, capture_output=True, check=False
        ).returncode:
            stops += 1
            self.assertLess(stops, 5, "the rebase never finished")
            done = self.resolve()
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(git(self.repo, "diff", "--name-only", "--diff-filter=U"), "")
            command = ["git", *GIT_IDENTITY, *config, "rebase", "--continue"]
        return stops

    def record_lines(self) -> list[str]:
        return (self.repo / RECORD).read_text(encoding="utf-8").split("\n")

    def growth(self, lines: list[str]) -> list[str]:
        return [line for line in lines if "the page grew by" in line]

    def test_a_branch_sentence_keeps_main_sentences_and_carries_the_net_growth(self) -> None:
        # The branch's figure was measured on an older main; only the net growth is true now.
        self.change(
            "feature.txt", "f" * 200, "On 2026-12-18 the page grew by 210 bytes for f.", "f"
        )
        main_size = self.move_main()
        self.assertEqual(self.rebase(), 1)
        size = (self.repo / PAGE).stat().st_size
        self.assertEqual(size, main_size + 200)
        lines = self.record_lines()
        self.assertEqual(
            self.growth(lines),
            [
                "On 2026-12-01 the page grew by 10 bytes to start.",
                "On 2026-12-17 the page grew by 50 bytes for another.",
                "On 2026-12-18 the page grew by 200 bytes for f.",
            ],
        )
        bounds = [line for line in lines if line.startswith("The packaged page")]
        self.assertEqual(bounds, [f"The packaged page may be at most **{size:,} bytes**."])
        self.assertIn("Text after the bound stays where it is.", lines)
        at = lines.index(bounds[0])
        self.assertEqual(
            lines[at - 2 : at], ["On 2026-12-18 the page grew by 200 bytes for f.", ""]
        )
        self.assertFalse(any(line.startswith(("<<<<<<<", "=======", ">>>>>>>")) for line in lines))

    def test_a_later_commit_rewording_the_branch_sentence_leaves_one_sentence(self) -> None:
        first = "On 2026-12-18 the page grew by 100 bytes for f."
        second = "On 2026-12-18 the page grew by 300 bytes for f and its detail."
        self.change("feature.txt", "f" * 100, first, "f")
        self.change("feature.txt", "d" * 200, f"{first}=>{second}", "f detail")
        main_size = self.move_main()
        self.assertEqual(self.rebase("-c", "merge.conflictStyle=diff3"), 2)
        size = (self.repo / PAGE).stat().st_size
        self.assertEqual(size, main_size + 300)
        branch = [line for line in self.growth(self.record_lines()) if "2026-12-18" in line]
        self.assertEqual(branch, ["On 2026-12-18 the page grew by 300 bytes for f and its detail."])
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")
        self.assertEqual(len(git(self.repo, "log", "--format=%s", "origin/main..").split()), 3)

    def test_a_restack_that_kept_both_paragraphs_is_settled_after_the_rebase(self) -> None:
        # restack.sh resolves the record by keeping both sides, then stops on two bounds.
        main_size = self.move_main()
        git(self.repo, "reset", "-q", "--hard", "origin/main")
        with (self.repo / "frontend" / "src" / "feature.txt").open("w", encoding="utf-8") as handle:
            handle.write("f" * 200)
        self.build()
        lines = self.record_lines()
        at = next(i for i, line in enumerate(lines) if line.startswith("The packaged page"))
        sentence = "On 2026-12-18 the page grew by 210 bytes for f."
        lines[at + 1 : at + 1] = [
            "",
            sentence,
            "",
            "The packaged page may be at most **1,210 bytes**.",
        ]
        (self.repo / RECORD).write_text("\n".join(lines), encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "--no-verify", "-m", "restacked")
        done = self.resolve()
        self.assertEqual(done.returncode, 0, done.stderr)
        lines = self.record_lines()
        bounds = [line for line in lines if line.startswith("The packaged page")]
        self.assertEqual(
            bounds, [f"The packaged page may be at most **{main_size + 200:,} bytes**."]
        )
        self.assertEqual(
            self.growth(lines)[-2:],
            [
                "On 2026-12-17 the page grew by 50 bytes for another.",
                "On 2026-12-18 the page grew by 200 bytes for f.",
            ],
        )
        self.assertEqual(git(self.repo, "diff", "--name-only"), "")
        self.assertIn(RECORD, git(self.repo, "diff", "--cached", "--name-only"))

    def test_a_failed_rebuild_or_a_source_conflict_changes_nothing(self) -> None:
        self.change(
            "feature.txt", "f" * 200, "On 2026-12-18 the page grew by 200 bytes for f.", "f"
        )
        self.move_main()
        env = {**GIT_ENV, "GIT_EDITOR": "true"}
        command = ["git", *GIT_IDENTITY, "rebase", "origin/main"]
        self.assertNotEqual(
            subprocess.run(
                command, cwd=self.repo, env=env, capture_output=True, check=False
            ).returncode,
            0,
        )
        before = (self.repo / RECORD).read_text(encoding="utf-8")
        failed = self.resolve(rebuild=f"{sys.executable} -c 'raise SystemExit(3)'")
        self.assertEqual(failed.returncode, 1)
        self.assertIn("rebuild failed", failed.stderr)
        self.assertEqual((self.repo / RECORD).read_text(encoding="utf-8"), before)
        self.assertIn(RECORD, git(self.repo, "diff", "--name-only", "--diff-filter=U"))
        git(self.repo, "rebase", "--abort")
        # A source both sides changed is for a person or an agent, not this helper.
        (self.repo / "frontend" / "src" / "other.txt").write_text("mine", encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "--no-verify", "--amend", "--no-edit")
        self.assertNotEqual(
            subprocess.run(
                command, cwd=self.repo, env=env, capture_output=True, check=False
            ).returncode,
            0,
        )
        before = (self.repo / RECORD).read_text(encoding="utf-8")
        refused = self.resolve()
        self.assertEqual(refused.returncode, 1)
        self.assertIn("frontend/src/other.txt", refused.stderr)
        self.assertEqual((self.repo / RECORD).read_text(encoding="utf-8"), before)


if __name__ == "__main__":
    unittest.main()
