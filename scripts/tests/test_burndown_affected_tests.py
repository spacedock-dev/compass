"""`affected_tests.py` lists every test module a change reaches through imports or by naming a
changed file, and never through a shared test helper's imports."""

from __future__ import annotations

import contextlib
import io
import sys
from pathlib import Path
from typing import TYPE_CHECKING

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / ".claude/skills/burndown/scripts"))
# `python3 -m unittest scripts.tests.<module>` from the repository root needs the support module.
sys.path.insert(0, str(Path(__file__).resolve().parent))

import affected_tests

if TYPE_CHECKING:
    from tests.burndown_support import TempDirTest, commit, git
else:
    from burndown_support import TempDirTest, commit, git

# A runtime package whose modules import each other, and a test package whose shared helper loads
# the whole runtime, as Compass's `tests/support.py` does.
TREE = {
    "pkg/rt/__init__.py": "",
    "pkg/rt/a.py": "from . import b\n",
    "pkg/rt/b.py": "VALUE = 1\n",
    "pkg/rt/c.py": "VALUE = 2\n",
    "pkg/rt/io.py": "VALUE = 3\n",
    "pkg/tests/__init__.py": "from . import support\n",
    "pkg/tests/support.py": "from rt import a, b, c\n",
    "pkg/tests/test_a.py": "from rt import a\n",
    "pkg/tests/test_c.py": "from rt import c\nfrom .support import a\n",
    "pkg/tests/test_dynamic.py": 'import importlib\nMOD = importlib.import_module("rt.c")\n',
    "pkg/tests/test_io.py": "import io\n",
    "pkg/tests/test_fixture.py": 'from pathlib import Path\nCASES = Path(__file__).parent / "data" / "cases"\n',
    "pkg/tests/data/cases/one.json": "{}\n",
    "pkg/tests/test_gone.py": "from rt import gone\n",
    "pkg/tests/test_broken.py": "from rt import c\nthis is not python\n",
    "other/tests/test_other.py": "from rt import b\n",
}


class AffectedTestsTest(TempDirTest):
    def setUp(self) -> None:
        super().setUp()
        for name, text in TREE.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")

    def affected(self, *changed: str, tests: list[str] | None = None) -> list[str]:
        return affected_tests.affected(self.root, list(changed), tests)

    def test_a_test_reaches_a_change_through_the_runtime_packages_own_imports(self) -> None:
        found = self.affected("pkg/rt/b.py")
        self.assertIn("pkg/tests/test_a.py", found)
        self.assertIn("other/tests/test_other.py", found)

    def test_a_shared_helper_that_loads_the_whole_runtime_does_not_make_every_test_reach_it(
        self,
    ) -> None:
        found = self.affected("pkg/rt/b.py")
        self.assertNotIn("pkg/tests/test_c.py", found)
        self.assertNotIn("pkg/tests/test_io.py", found)

    def test_a_changed_helper_reaches_the_tests_that_import_it(self) -> None:
        self.assertEqual(self.affected("pkg/tests/support.py"), ["pkg/tests/test_c.py"])

    def test_a_dotted_string_counts_as_an_import(self) -> None:
        found = self.affected("pkg/rt/c.py")
        self.assertIn("pkg/tests/test_dynamic.py", found)
        self.assertIn("pkg/tests/test_c.py", found)

    def test_a_standard_library_import_is_not_the_runtime_module_of_the_same_name(self) -> None:
        self.assertNotIn("pkg/tests/test_io.py", self.affected("pkg/rt/io.py"))

    def test_a_fixture_is_found_by_its_directory_name(self) -> None:
        self.assertEqual(
            self.affected("pkg/tests/data/cases/one.json"), ["pkg/tests/test_fixture.py"]
        )

    def test_a_deleted_module_is_found_by_its_name(self) -> None:
        self.assertIn("pkg/tests/test_gone.py", self.affected("pkg/rt/gone.py"))

    def test_a_file_that_does_not_parse_is_matched_to_every_module_it_names(self) -> None:
        self.assertIn("pkg/tests/test_broken.py", self.affected("pkg/rt/c.py"))

    def test_a_changed_test_module_is_listed_and_a_glob_limits_the_tests(self) -> None:
        self.assertEqual(self.affected("pkg/tests/test_io.py"), ["pkg/tests/test_io.py"])
        found = self.affected("pkg/rt/b.py", tests=["other/tests/*"])
        self.assertEqual(found, ["other/tests/test_other.py"])

    def test_the_change_is_read_from_git_with_uncommitted_and_untracked_files(self) -> None:
        git(self.root, "init", "-q", "-b", "main")
        git(self.root, "add", ".")
        git(self.root, "commit", "-q", "--no-verify", "-m", "base")
        commit(self.root, "pkg/rt/c.py", "VALUE = 4\n", "change c")
        (self.root / "pkg/rt/b.py").write_text("VALUE = 5\n", encoding="utf-8")
        (self.root / "pkg/tests/data/cases/two.json").write_text("{}\n", encoding="utf-8")
        changed = affected_tests.changed_files(self.root, "HEAD~1")
        self.assertEqual(changed, ["pkg/rt/b.py", "pkg/rt/c.py", "pkg/tests/data/cases/two.json"])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = affected_tests.main([str(self.root), "--base", "HEAD~1"])
        self.assertEqual(code, 0)
        self.assertIn("pkg/tests/test_fixture.py", out.getvalue().splitlines())
        self.assertIn("pkg/tests/test_a.py", out.getvalue().splitlines())


if __name__ == "__main__":
    import unittest

    unittest.main()
