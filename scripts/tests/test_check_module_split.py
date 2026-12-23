"""A reviewer of a module split can rely on what `check_module_split` says about it."""

from __future__ import annotations

import io
import subprocess
import sys
import tempfile
import textwrap
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import ClassVar

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import check_module_split as split

SKILL = "compass/skills/compass"
RUNTIME = f"{SKILL}/compass_runtime"
RECORDS = f"{RUNTIME}/records.py"

ORIGINAL = """
    import re

    LIMIT = 3
    SHAPE = re.compile("x+")


    def helper(text):
        return text[:LIMIT]


    def masked(text):
        return SHAPE.sub("-", helper(text))
"""

LEXER = """
    import re

    LIMIT = 3
    SHAPE = re.compile("x+")


    def helper(text):
        return text[:LIMIT]


    def masked(text):
        return SHAPE.sub("-", helper(text))
"""


class Repository:
    """A throwaway repository holding one base commit of runtime modules."""

    def __init__(self, test: unittest.TestCase, files: dict[str, str]) -> None:
        folder = tempfile.TemporaryDirectory()
        test.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.git("init", "--quiet")
        self.write({"__init__.py": "", **files})
        self.base = self.commit()

    def git(self, *args: str) -> str:
        settings = (
            "user.name=test",
            "user.email=test@example.invalid",
            "commit.gpgsign=false",
            f"core.hooksPath={self.root / 'no-hooks'}",
        )
        command = ["git", *(part for setting in settings for part in ("-c", setting)), *args]
        return subprocess.run(
            command, cwd=self.root, check=True, capture_output=True, text=True
        ).stdout.strip()

    def write(self, files: dict[str, str]) -> None:
        for name, source in files.items():
            path = self.root / RUNTIME / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(textwrap.dedent(source).lstrip("\n"), encoding="utf-8")

    def commit(self) -> str:
        self.git("add", "-A")
        self.git("commit", "--quiet", "--allow-empty", "-m", "state")
        return self.git("rev-parse", "HEAD")

    def check(self, *extra: str, modules: tuple[str, ...] = (RECORDS,)) -> tuple[int, str]:
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            code = split.main(["--base", self.base, *modules, *extra], root=self.root)
        return code, output.getvalue()


def section(output: str, title: str) -> str:
    """The lines a reader finds under one heading."""
    lines = output.splitlines()
    if title not in lines:
        return ""
    found: list[str] = []
    for line in lines[lines.index(title) + 1 :]:
        if not line.startswith(" "):
            break
        found.append(line.strip())
    return "\n".join(found)


class MoveTest(unittest.TestCase):
    def split(self, records: str, lexer: str, **others: str) -> tuple[int, str]:
        repo = Repository(self, {"records.py": ORIGINAL})
        repo.write({"records.py": records, "lexer.py": lexer, **others})
        return repo.check()

    def test_a_reader_sees_a_clean_move_pass_with_each_name_and_where_it_went(self) -> None:
        code, output = self.split("", LEXER)
        self.assertEqual(0, code, output)
        self.assertIn("definitions at base: 4", output)
        self.assertIn("moved unchanged: 4", output)
        moved = section(output, "Moved unchanged")
        self.assertIn("compass_runtime/records.py -> compass_runtime/lexer.py (4)", moved)
        self.assertIn("LIMIT, SHAPE, helper, masked", moved)
        self.assertTrue(output.rstrip().endswith("PASS"), output)

    def test_a_reader_is_not_told_about_comments_and_formatting(self) -> None:
        reformatted = LEXER.replace(
            "return text[:LIMIT]", "# the cap\n        return text[\n            :LIMIT\n        ]"
        )
        code, output = self.split("", reformatted)
        self.assertEqual(0, code, output)

    def test_a_reader_sees_one_edited_line_in_a_moved_definition_fail(self) -> None:
        code, output = self.split("", LEXER.replace("text[:LIMIT]", "text[: LIMIT + 1]"))
        self.assertEqual(1, code, output)
        self.assertIn(
            "helper: compass_runtime/records.py -> compass_runtime/lexer.py",
            section(output, "Changed"),
        )
        self.assertIn("moved unchanged: 3", output)

    def test_a_reader_sees_an_edited_docstring_fail(self) -> None:
        edited = LEXER.replace("def helper(text):", 'def helper(text):\n        """New."""')
        code, output = self.split("", edited)
        self.assertEqual(1, code, output)
        self.assertIn("helper:", section(output, "Changed"))

    def test_a_reader_sees_a_dropped_definition_reported_missing(self) -> None:
        code, output = self.split("", LEXER.replace('SHAPE = re.compile("x+")\n', ""))
        self.assertEqual(1, code, output)
        self.assertIn("SHAPE (compass_runtime/records.py)", section(output, "Missing"))

    def test_a_reader_sees_a_definition_copied_into_two_modules_fail(self) -> None:
        code, output = self.split("", LEXER, **{"other.py": "LIMIT = 3\n"})
        self.assertEqual(1, code, output)
        self.assertIn(
            "LIMIT: compass_runtime/lexer.py, compass_runtime/other.py",
            section(output, "Duplicated"),
        )

    def test_a_reader_sees_a_definition_left_behind_and_also_copied_fail(self) -> None:
        code, output = self.split("LIMIT = 3\n", LEXER)
        self.assertEqual(1, code, output)
        self.assertIn(
            "LIMIT: compass_runtime/records.py, compass_runtime/lexer.py",
            section(output, "Duplicated"),
        )

    def test_a_reader_sees_a_new_definition_fail_until_it_is_allowed_by_name(self) -> None:
        repo = Repository(self, {"records.py": ORIGINAL})
        repo.write({"records.py": "", "lexer.py": LEXER, "other.py": "EXTRA = 1\n"})
        code, output = repo.check()
        self.assertEqual(1, code, output)
        self.assertIn("EXTRA (compass_runtime/other.py)", section(output, "New"))
        code, output = repo.check("--allow-new", "EXTRA")
        self.assertEqual(0, code, output)
        self.assertIn("EXTRA (compass_runtime/other.py), allowed", section(output, "New"))

    def test_a_reader_sees_that_an_allowed_name_admits_no_other_new_definition(self) -> None:
        code, output = self.split("", LEXER, **{"other.py": "EXTRA = 1\nMORE = 2\n"})
        self.assertEqual(1, code, output)
        repo = Repository(self, {"records.py": ORIGINAL})
        repo.write({"records.py": "", "lexer.py": LEXER, "other.py": "EXTRA = 1\nMORE = 2\n"})
        code, output = repo.check("--allow-new=EXTRA")
        self.assertEqual(1, code, output)

    def test_a_reader_sees_a_changed_decorator_fail(self) -> None:
        repo = Repository(
            self,
            {"records.py": "from functools import cache\n\n@cache\ndef helper():\n    return 1\n"},
        )
        repo.write({"records.py": "", "lexer.py": "def helper():\n    return 1\n"})
        code, output = repo.check()
        self.assertEqual(1, code, output)
        self.assertIn("helper:", section(output, "Changed"))

    def test_a_reader_sees_a_definition_moved_out_of_its_condition_fail(self) -> None:
        before = "import sys\n\nif sys.platform == 'win32':\n    SEP = 1\nelse:\n    SEP = 2\n"
        repo = Repository(self, {"records.py": before})
        repo.write({"records.py": "", "lexer.py": before})
        code, output = repo.check()
        self.assertEqual(0, code, output)
        repo.write({"lexer.py": "SEP = 1\nSEP = 2\n"})
        code, output = repo.check()
        self.assertEqual(1, code, output)
        self.assertIn("SEP:", section(output, "Changed"))

    def test_a_reader_sees_an_augmented_assignment_left_behind_fail(self) -> None:
        repo = Repository(self, {"records.py": "NAMES = [1]\nNAMES += [2]\n"})
        repo.write({"records.py": "", "lexer.py": "NAMES = [1]\n"})
        code, output = repo.check()
        self.assertEqual(1, code, output)
        self.assertIn("NAMES:", section(output, "Changed"))

    def test_a_reader_sees_a_redefinition_that_moved_with_its_name_pass(self) -> None:
        before = "def f():\n    return 1\n\ndef f():\n    return 2\n"
        repo = Repository(self, {"records.py": before})
        repo.write({"records.py": "", "lexer.py": before})
        code, output = repo.check()
        self.assertEqual(0, code, output)
        self.assertIn("definitions at base: 1", output)
        repo.write({"lexer.py": "def f():\n    return 2\n"})
        code, output = repo.check()
        self.assertEqual(1, code, output)
        self.assertIn("f:", section(output, "Changed"))

    def test_a_reader_sees_each_name_of_a_tuple_assignment_counted(self) -> None:
        repo = Repository(self, {"records.py": "LEFT, RIGHT = (1, 2)\n"})
        repo.write({"records.py": "", "lexer.py": "LEFT, RIGHT = (1, 2)\n"})
        code, output = repo.check()
        self.assertEqual(0, code, output)
        self.assertIn("definitions at base: 2", output)
        repo.write({"lexer.py": "LEFT = 1\nRIGHT = 2\n"})
        code, output = repo.check()
        self.assertEqual(1, code, output)

    def test_a_reader_sees_a_definition_that_replaced_another_of_its_name_fail(self) -> None:
        repo = Repository(
            self, {"records.py": "def f():\n    return 1\n", "lexer.py": "def f():\n    return 2\n"}
        )
        repo.write({"records.py": "", "lexer.py": "def f():\n    return 1\n"})
        code, output = repo.check()
        self.assertEqual(1, code, output)
        self.assertIn("replaced a different f", section(output, "Changed"))

    def test_a_reader_is_not_told_another_modules_own_name_is_a_duplicate(self) -> None:
        repo = Repository(
            self,
            {
                "records.py": "def published():\n    return 1\n",
                "other.py": "def published():\n    return 2\n",
            },
        )
        repo.write({"records.py": "", "lexer.py": "def published():\n    return 1\n"})
        code, output = repo.check()
        self.assertEqual(0, code, output)

    def test_a_reader_sees_a_module_that_became_a_package_as_the_same_module(self) -> None:
        repo = Repository(self, {"records.py": ORIGINAL})
        (repo.root / RECORDS).unlink()
        repo.write({"records/__init__.py": ORIGINAL})
        code, output = repo.check()
        self.assertEqual(0, code, output)
        self.assertIn("stayed unchanged: 4", output)

    def test_a_reader_sees_each_of_two_same_named_definitions_paired_with_its_own_module(
        self,
    ) -> None:
        repo = Repository(
            self,
            {
                "records.py": "def main():\n    return 1\n",
                "other.py": "def main():\n    return 2\n",
            },
        )
        repo.write(
            {
                "records.py": "",
                "lexer.py": "def main():\n    return 10\n",
                "other.py": "def main():\n    return 20\n",
            }
        )
        code, output = repo.check(modules=(RECORDS, f"{RUNTIME}/other.py"))
        self.assertEqual(1, code, output)
        changed = section(output, "Changed")
        self.assertIn("main: compass_runtime/records.py -> compass_runtime/lexer.py", changed)
        self.assertIn("main: compass_runtime/other.py -> compass_runtime/other.py", changed)


class ReferenceTest(unittest.TestCase):
    BEFORE = """
        def helper():
            return 1


        def caller():
            return helper()
    """
    HELPER = "def helper():\n    return 1\n"

    def split(self, files: dict[str, str]) -> tuple[int, str]:
        repo = Repository(self, {"records.py": self.BEFORE})
        repo.write({"records.py": "", **files})
        return repo.check()

    def test_a_reader_sees_a_gained_qualifier_reported_with_both_spellings(self) -> None:
        code, output = self.split(
            {
                "other.py": self.HELPER,
                "lexer.py": "from . import other\n\ndef caller():\n    return other.helper()\n",
            }
        )
        self.assertEqual(0, code, output)
        self.assertIn("moved, requalified: 1", output)
        self.assertIn("caller: helper -> other.helper", section(output, "Requalified"))

    def test_a_reader_sees_a_stayed_body_that_reaches_a_moved_name_as_requalified(self) -> None:
        repo = Repository(self, {"records.py": self.BEFORE})
        repo.write(
            {
                "other.py": self.HELPER,
                "records.py": "from . import other\n\ndef caller():\n    return other.helper()\n",
            }
        )
        code, output = repo.check()
        self.assertEqual(0, code, output)
        self.assertIn("stayed, requalified: 1", output)
        self.assertIn("caller: helper -> other.helper", section(output, "Requalified"))

    def test_a_reader_sees_a_qualifier_that_names_the_wrong_module_fail(self) -> None:
        code, output = self.split(
            {
                "other.py": self.HELPER,
                "wrong.py": "",
                "lexer.py": "from . import wrong\n\ndef caller():\n    return wrong.helper()\n",
            }
        )
        self.assertEqual(1, code, output)
        self.assertIn("caller:", section(output, "Changed"))
        self.assertIn("wrong.helper", section(output, "Changed"))

    def test_a_reader_sees_a_qualifier_that_only_re_exports_the_name_fail(self) -> None:
        code, output = self.split(
            {
                "other.py": self.HELPER,
                "facade.py": "from .other import helper\n",
                "lexer.py": "from . import facade\n\ndef caller():\n    return facade.helper()\n",
            }
        )
        self.assertEqual(1, code, output)
        self.assertIn("only imports helper", section(output, "Changed"))

    def test_a_reader_sees_an_identical_body_that_now_calls_another_helper_fail(self) -> None:
        caller = "from .wrong import helper\n\ndef caller():\n    return helper()\n"
        repo = Repository(self, {"records.py": self.BEFORE, "wrong.py": self.HELPER})
        repo.write({"records.py": "", "other.py": self.HELPER, "lexer.py": caller})
        code, output = repo.check()
        self.assertEqual(1, code, output)
        self.assertIn("caller:", section(output, "Changed"))

    def test_a_reader_sees_a_body_whose_name_resolves_nowhere_fail(self) -> None:
        code, output = self.split(
            {"other.py": self.HELPER, "lexer.py": "def caller():\n    return helper()\n"}
        )
        self.assertEqual(1, code, output)
        self.assertIn("helper", section(output, "Changed"))

    def test_a_reader_sees_a_local_variable_is_not_read_as_a_module(self) -> None:
        before = "def caller(items):\n    other = []\n    other.append(items)\n    return other\n"
        repo = Repository(self, {"records.py": before})
        repo.write(
            {
                "records.py": "",
                "other.py": "",
                "lexer.py": before.replace("other.append", "append"),
            }
        )
        code, output = repo.check()
        self.assertEqual(1, code, output)

    def test_a_reader_sees_a_qualified_name_replaced_by_a_local_one_fail(self) -> None:
        before = "from . import other\n\ndef caller(helper):\n    return other.helper(helper)\n"
        repo = Repository(
            self, {"records.py": before, "other.py": "def helper(x):\n    return x\n"}
        )
        repo.write(
            {"records.py": "", "lexer.py": "def caller(helper):\n    return helper(helper)\n"}
        )
        code, output = repo.check()
        self.assertEqual(1, code, output)

    def test_a_reader_sees_a_function_level_import_rewritten_for_its_new_depth(self) -> None:
        before = "def caller():\n    from .config import CAP\n\n    return CAP\n"
        repo = Repository(self, {"records.py": before, "config.py": "CAP = 1\n"})
        repo.write(
            {
                "records.py": "",
                "inner/__init__.py": "",
                "inner/lexer.py": before.replace(".config", "..config"),
            }
        )
        code, output = repo.check()
        self.assertEqual(0, code, output)
        self.assertIn(
            "caller: from .config import CAP -> from ..config import CAP",
            section(output, "Requalified"),
        )

    def test_a_reader_sees_a_global_write_through_an_import_fail(self) -> None:
        before = "COUNT = 0\n\ndef bump():\n    global COUNT\n    COUNT = 1\n"
        repo = Repository(self, {"records.py": before})
        repo.write(
            {
                "records.py": "",
                "state.py": "COUNT = 0\n",
                "lexer.py": "from .state import COUNT\n\ndef bump():\n    global COUNT\n    COUNT = 1\n",
            }
        )
        code, output = repo.check()
        self.assertEqual(1, code, output)
        self.assertIn("writes COUNT through an import", section(output, "Changed"))

    def test_a_reader_sees_a_rebound_name_imported_by_value_fail(self) -> None:
        before = (
            "COUNT = 0\n\ndef bump():\n    global COUNT\n    COUNT = 1\n\n"
            "def read():\n    return COUNT\n"
        )
        repo = Repository(self, {"records.py": before})
        repo.write(
            {
                "records.py": "",
                "state.py": "COUNT = 0\n\ndef bump():\n    global COUNT\n    COUNT = 1\n",
                "lexer.py": "from .state import COUNT\n\ndef read():\n    return COUNT\n",
            }
        )
        code, output = repo.check()
        self.assertEqual(1, code, output)
        self.assertIn("imports COUNT by value", section(output, "Changed"))

    def test_a_reader_sees_a_body_that_reads_its_module_name_fail(self) -> None:
        before = "def who():\n    return __name__\n"
        repo = Repository(self, {"records.py": before})
        repo.write({"records.py": "", "lexer.py": before})
        code, output = repo.check()
        self.assertEqual(1, code, output)
        self.assertIn("__name__", section(output, "Changed"))

    def test_a_reader_sees_a_builtin_that_lost_its_qualifier_as_requalified(self) -> None:
        before = "import builtins\n\ndef caller(x):\n    return builtins.len(x)\n"
        repo = Repository(self, {"records.py": before})
        repo.write({"records.py": "", "lexer.py": "def caller(x):\n    return len(x)\n"})
        code, output = repo.check()
        self.assertEqual(0, code, output)
        self.assertIn("caller: builtins.len -> len", section(output, "Requalified"))

    def test_a_reader_is_told_a_forgotten_module_import_and_not_an_edit(self) -> None:
        before = "from . import other\n\ndef caller():\n    return other.CAP\n"
        repo = Repository(self, {"records.py": before, "other.py": "CAP = 1\n"})
        repo.write({"records.py": "", "lexer.py": "def caller():\n    return other.CAP\n"})
        code, output = repo.check()
        self.assertEqual(1, code, output)
        self.assertIn(
            "the text is the same, but `other` is not a module in compass_runtime/lexer.py",
            section(output, "Changed"),
        )

    def test_a_reader_sees_a_deleted_module_named_by_its_path(self) -> None:
        before = "def caller():\n    return __file__\n"
        repo = Repository(self, {"records.py": before})
        (repo.root / RECORDS).unlink()
        repo.write({"lexer.py": before})
        code, output = repo.check()
        self.assertEqual(1, code, output)
        self.assertIn("not compass_runtime/records.py:__file__", section(output, "Changed"))

    def test_a_reader_sees_a_name_imported_only_for_type_checking_fail_where_it_runs(self) -> None:
        before = "from .config import CAP\n\ndef caller():\n    return CAP\n"
        repo = Repository(self, {"records.py": before, "config.py": "CAP = 1\n"})
        typed = (
            "from typing import TYPE_CHECKING\n\nif TYPE_CHECKING:\n    from .config import CAP\n"
            "\ndef caller():\n    return CAP\n"
        )
        repo.write({"records.py": "", "lexer.py": typed})
        code, output = repo.check()
        self.assertEqual(1, code, output)
        self.assertIn("`CAP` now means nothing", section(output, "Changed"))

    def test_a_reader_sees_a_name_used_only_in_annotations_pass_from_a_type_import(self) -> None:
        bodies = {
            "an argument": "def caller(x: Cap):\n    return x\n",
            "a return": "def caller() -> Cap:\n    return 1\n",
            "a variable": "caller: Cap = 1\n",
            "a type alias": "type caller = Cap\n",
        }
        for where, body in bodies.items():
            typed = (
                "from typing import TYPE_CHECKING\n\nif TYPE_CHECKING:\n"
                "    from .config import Cap\n\n"
            )
            with self.subTest(where=where):
                repo = Repository(self, {"records.py": typed + body, "config.py": "Cap = int\n"})
                repo.write({"records.py": "", "lexer.py": typed + body})
                code, output = repo.check()
                self.assertEqual(0, code, output)
                repo.write({"lexer.py": body})
                code, output = repo.check()
                self.assertEqual(1, code, output)


class ScopeTest(unittest.TestCase):
    """A name a body binds for itself is not the module's, however it binds it."""

    LOCALS: ClassVar[dict[str, str]] = {
        "a parameter": "def caller(shared):\n    return shared\n",
        "an assignment": "def caller():\n    shared = 1\n    return shared\n",
        "a loop": "def caller(items):\n    for shared in items:\n        return shared\n",
        "a context": "def caller(lock):\n    with lock as shared:\n        return shared\n",
        "an exception": (
            "def caller():\n    try:\n        pass\n    except ValueError as shared:\n"
            "        return shared\n"
        ),
        "an import": "def caller():\n    import shared\n\n    return shared\n",
        "a nested function": "def caller():\n    def shared():\n        pass\n\n    return shared\n",
        "a nested class": "def caller():\n    class shared:\n        pass\n\n    return shared\n",
        "a walrus": "def caller(items):\n    [(shared := item) for item in items]\n    return shared\n",
        "a list": "def caller(items):\n    return [shared for shared in items]\n",
        "a set": "def caller(items):\n    return {shared for shared in items}\n",
        "a mapping": "def caller(items):\n    return {shared: 1 for shared in items}\n",
        "a generator": "def caller(items):\n    return (shared for shared in items)\n",
        "a lambda": "def caller():\n    return lambda shared: shared\n",
        "an enclosing function": (
            "def caller(shared):\n    def inner():\n        return shared\n\n    return inner\n"
        ),
        "a class body": "class caller:\n    shared = 1\n    again = shared\n",
        "a capture": "def caller(value):\n    match value:\n        case shared:\n            return shared\n",
        "a starred capture": (
            "def caller(value):\n    match value:\n        case [*shared]:\n            return shared\n"
        ),
        "a mapping rest": (
            "def caller(value):\n    match value:\n        case {**shared}:\n            return shared\n"
        ),
    }

    def moved_apart(self, caller: str, *, shared: str = "shared = 1\n") -> tuple[int, str]:
        repo = Repository(self, {"records.py": f"{shared}\n\n{caller}"})
        repo.write({"records.py": "", "other.py": shared, "lexer.py": caller})
        return repo.check()

    def test_a_reader_is_not_told_a_local_name_broke_when_a_module_name_moved(self) -> None:
        for how, caller in self.LOCALS.items():
            with self.subTest(how=how):
                code, output = self.moved_apart(caller)
                self.assertEqual(0, code, output)

    def test_a_reader_sees_a_method_still_reads_the_module_past_a_class_name(self) -> None:
        caller = "class caller:\n    shared = 2\n\n    def read(self):\n        return shared\n"
        code, output = self.moved_apart(caller)
        self.assertEqual(1, code, output)
        self.assertIn("caller:", section(output, "Changed"))

    def test_a_reader_sees_a_declared_global_read_as_the_modules(self) -> None:
        caller = (
            "def caller():\n    global shared\n\n    def inner():\n        return shared\n\n"
            "    shared = 2\n    return inner\n"
        )
        code, output = self.moved_apart(caller)
        self.assertEqual(1, code, output)

    def test_a_reader_sees_every_outside_position_of_a_definition_checked(self) -> None:
        positions = {
            "a decorator": "@shared\ndef caller():\n    pass\n",
            "a default": "def caller(x=shared):\n    return x\n",
            "a return type": "def caller() -> shared:\n    pass\n",
            "a base": "class caller(shared):\n    pass\n",
            "a keyword": "class caller(metaclass=shared):\n    pass\n",
            "a class decorator": "@shared\nclass caller:\n    pass\n",
            "an async body": "async def caller():\n    return shared\n",
            "a lambda default": "caller = lambda x=shared: x\n",
        }
        for where, caller in positions.items():
            with self.subTest(where=where):
                code, output = self.moved_apart(caller)
                self.assertEqual(1, code, output)


class ConditionTest(unittest.TestCase):
    BLOCKS: ClassVar[dict[str, str]] = {
        "if": "if FLAG:\n    X = 1\n",
        "else": "if FLAG:\n    pass\nelse:\n    X = 1\n",
        "try": "try:\n    X = 1\nexcept OSError:\n    pass\n",
        "except": "try:\n    pass\nexcept OSError:\n    X = 1\n",
        "try else": "try:\n    pass\nexcept OSError:\n    pass\nelse:\n    X = 1\n",
        "finally": "try:\n    pass\nfinally:\n    X = 1\n",
        "for": "for item in ITEMS:\n    X = 1\n",
        "for else": "for item in ITEMS:\n    pass\nelse:\n    X = 1\n",
        "while": "while FLAG:\n    X = 1\n",
        "while else": "while FLAG:\n    pass\nelse:\n    X = 1\n",
        "with": "with LOCK:\n    X = 1\n",
        "match": "match FLAG:\n    case 1:\n        X = 1\n",
        "guard": "match FLAG:\n    case 1 if LOCK:\n        X = 1\n",
        "group": "try:\n    X = 1\nexcept* OSError:\n    pass\n",
    }

    def test_a_reader_sees_a_definition_keep_its_block_or_fail(self) -> None:
        for block, source in self.BLOCKS.items():
            with self.subTest(block=block):
                repo = Repository(self, {"records.py": source})
                repo.write({"records.py": "", "lexer.py": source})
                code, output = repo.check()
                self.assertEqual(0, code, output)
                repo.write({"lexer.py": "X = 1\n"})
                code, output = repo.check()
                self.assertEqual(1, code, output)
                self.assertIn("X:", section(output, "Changed"))

    def test_a_reader_sees_an_import_and_its_fallback_definition_travel_together(self) -> None:
        before = (
            "try:\n    from fast import f\nexcept ImportError:\n    def f():\n        return 1\n"
        )
        repo = Repository(self, {"records.py": before})
        repo.write({"records.py": "", "lexer.py": before})
        code, output = repo.check()
        self.assertEqual(0, code, output)
        repo.write({"lexer.py": before.replace("from fast", "from slow")})
        code, output = repo.check()
        self.assertEqual(1, code, output)

    def test_a_reader_sees_a_deletion_left_behind_fail(self) -> None:
        repo = Repository(self, {"records.py": "X = 1\ndel X\n"})
        repo.write({"records.py": "", "lexer.py": "X = 1\n"})
        code, output = repo.check()
        self.assertEqual(1, code, output)


class ReExportTest(unittest.TestCase):
    def check(self, records: str) -> tuple[int, str]:
        repo = Repository(self, {"records.py": ORIGINAL})
        repo.write({"records.py": records, "lexer.py": LEXER})
        return repo.check()

    def test_a_reader_sees_an_import_left_in_the_original_module_fail(self) -> None:
        code, output = self.check("from .lexer import helper as helper\n")
        self.assertEqual(1, code, output)
        self.assertIn(
            "helper in compass_runtime/records.py", section(output, "Leftover re-exports")
        )
        self.assertIn("leftover re-exports: 1", output)
        self.assertIn("moved unchanged: 4", output)

    def test_a_reader_sees_an_assignment_alias_left_in_the_original_module_fail(self) -> None:
        code, output = self.check("from . import lexer\n\nhelper = lexer.helper\n")
        self.assertEqual(1, code, output)
        self.assertIn(
            "helper in compass_runtime/records.py", section(output, "Leftover re-exports")
        )
        self.assertIn("duplicated: 0", output)

    def test_a_reader_sees_an_export_list_that_still_names_a_moved_name_fail(self) -> None:
        code, output = self.check('__all__ = ["helper"]\n')
        self.assertEqual(1, code, output)
        self.assertIn(
            "helper in compass_runtime/records.py", section(output, "Leftover re-exports")
        )

    def test_a_reader_sees_a_star_import_that_brings_a_moved_name_back_fail(self) -> None:
        code, output = self.check("from .lexer import *\n")
        self.assertEqual(1, code, output)
        self.assertIn(
            "helper in compass_runtime/records.py", section(output, "Leftover re-exports")
        )

    def test_a_reader_sees_an_import_made_only_for_type_checking_listed_and_passed(self) -> None:
        code, output = self.check(
            "from typing import TYPE_CHECKING\n\nif TYPE_CHECKING:\n    from .lexer import helper\n"
        )
        self.assertEqual(0, code, output)
        self.assertIn("(type checking only)", section(output, "Imports changed"))

    def test_a_reader_sees_import_changes_listed_apart_from_definitions(self) -> None:
        code, output = self.check("")
        self.assertEqual(0, code, output)
        changed = section(output, "Imports changed")
        self.assertIn("compass_runtime/records.py: - import re", changed)
        self.assertIn("compass_runtime/lexer.py: + import re", changed)

    def test_a_reader_sees_a_constant_that_already_forwarded_another_name_counted(self) -> None:
        before = "from . import other\n\nKEY = other.KEY\n"
        repo = Repository(self, {"records.py": before, "other.py": "KEY = 'k'\n"})
        repo.write({"records.py": "", "lexer.py": before})
        code, output = repo.check()
        self.assertEqual(0, code, output)
        self.assertIn("definitions at base: 1", output)
        repo.write({"lexer.py": ""})
        code, output = repo.check()
        self.assertEqual(1, code, output)
        self.assertIn("KEY (compass_runtime/records.py)", section(output, "Missing"))

    def test_a_reader_sees_a_forwarding_constant_follow_its_name_to_a_new_module(self) -> None:
        records = "from . import other\n\nKEY = other.KEY\n"
        repo = Repository(self, {"records.py": records, "other.py": "KEY = 'k'\n"})
        repo.write(
            {
                "records.py": records.replace("other", "lexer"),
                "other.py": "",
                "lexer.py": "KEY = 'k'\n",
            }
        )
        code, output = repo.check(modules=(RECORDS, f"{RUNTIME}/other.py"))
        self.assertEqual(0, code, output)
        self.assertIn("KEY: other.KEY -> lexer.KEY", section(output, "Requalified"))


class ClassTest(unittest.TestCase):
    BEFORE = """
        class Store:
            SIZE = 1

            def read(self):
                return self.SIZE

            def write(self, value):
                self.value = value

            def clear(self):
                self.value = None
    """

    def test_a_reader_sees_methods_moved_out_of_a_class_reported_by_name(self) -> None:
        repo = Repository(self, {"records.py": self.BEFORE})
        repo.write(
            {
                "records.py": "class Store:\n    SIZE = 1\n\n    def read(self):\n        return self.SIZE\n",
                "writer.py": "class Writer:\n    def write(self, value):\n        self.value = value\n",
            }
        )
        code, output = repo.check("--allow-new", "Writer")
        self.assertEqual(1, code, output)
        methods = section(output, "Methods moved out of a class")
        self.assertIn(
            "Store.write (compass_runtime/records.py) -> Writer.write in compass_runtime/writer.py,"
            " identical",
            methods,
        )
        self.assertIn("Store.clear (compass_runtime/records.py) -> not found", methods)
        self.assertNotIn("Store.read", methods)
        self.assertIn("methods moved out of a class: 2", output)
        self.assertIn("Store:", section(output, "Changed"))
        self.assertIn("moved unchanged: 0", output)

    def test_a_reader_sees_a_method_that_became_a_function_and_was_edited(self) -> None:
        repo = Repository(self, {"records.py": self.BEFORE})
        kept = textwrap.dedent(self.BEFORE).split("    def clear")[0]
        repo.write(
            {
                "records.py": kept,
                "writer.py": "def clear(store):\n    store.value = None\n",
            }
        )
        code, output = repo.check()
        self.assertEqual(1, code, output)
        self.assertIn(
            "Store.clear (compass_runtime/records.py) -> clear in compass_runtime/writer.py,"
            " different",
            section(output, "Methods moved out of a class"),
        )


class ReportTest(unittest.TestCase):
    def test_a_reader_sees_a_function_that_reads_the_export_list_still_counted(self) -> None:
        before = '__all__ = ["public"]\n\ndef public():\n    return __all__\n'
        repo = Repository(self, {"records.py": before})
        code, output = repo.check()
        self.assertIn("definitions at base: 1", output)
        repo.write({"records.py": ""})
        code, output = repo.check()
        self.assertEqual(1, code, output)
        self.assertIn("public (compass_runtime/records.py)", section(output, "Missing"))

    def test_a_reader_sees_an_export_list_built_in_steps_treated_as_metadata(self) -> None:
        for step in (
            '__all__ += ["helper"]',
            '__all__.append("helper")',
            '__all__.extend(["helper"])',
        ):
            with self.subTest(step=step):
                repo = Repository(self, {"records.py": ORIGINAL})
                repo.write({"records.py": f"__all__ = []\n{step}\n", "lexer.py": LEXER})
                code, output = repo.check()
                self.assertEqual(1, code, output)
                self.assertIn("still named in __all__", output)
                self.assertNotIn("__all__ (compass_runtime", output)

    def test_a_reader_is_told_which_removed_definition_had_an_identical_twin(self) -> None:
        repo = Repository(self, {"records.py": "CAP = 1\n", "other.py": "CAP = 1\n"})
        repo.write({"records.py": ""})
        code, output = repo.check()
        self.assertEqual(1, code, output)
        self.assertIn(
            "CAP (compass_runtime/records.py); an identical one was already in"
            " compass_runtime/other.py",
            section(output, "Missing"),
        )

    def test_a_reader_is_told_where_a_statement_that_defines_no_name_went(self) -> None:
        repo = Repository(self, {"records.py": "T = []\nT.append(1)\n"})
        repo.write({"records.py": "", "lexer.py": "T = []\nT.append(1)\n"})
        code, output = repo.check()
        self.assertEqual(0, code, output)
        self.assertIn(
            "compass_runtime/records.py: T.append(1), now in compass_runtime/lexer.py", output
        )

    def test_a_reader_is_told_an_allowed_name_admitted_nothing(self) -> None:
        repo = Repository(self, {"records.py": ORIGINAL})
        code, output = repo.check("--allow-new", "Nothing")
        self.assertEqual(0, code, output)
        self.assertIn("--allow-new Nothing: no new definition has that name", output)

    def test_a_reader_is_told_when_a_module_and_a_package_share_a_name(self) -> None:
        repo = Repository(self, {"records.py": ORIGINAL})
        repo.write({"records/__init__.py": ""})
        code, output = repo.check()
        self.assertEqual(2, code, output)
        self.assertIn("are both module compass_runtime.records", output)

    def test_a_reader_is_not_told_a_private_or_unlisted_name_came_back_by_star(self) -> None:
        before = "def _hidden():\n    return 1\n\ndef shown():\n    return 2\n"
        repo = Repository(self, {"records.py": before})
        repo.write({"records.py": "from .lexer import *\n", "lexer.py": before})
        output = repo.check()[1]
        leftovers = section(output, "Leftover re-exports")
        self.assertIn("shown in", leftovers)
        self.assertNotIn("_hidden", leftovers)
        repo.write({"lexer.py": f'__all__ = ["_hidden"]\n{before}'})
        output = repo.check()[1]
        leftovers = section(output, "Leftover re-exports")
        self.assertIn("_hidden in", leftovers)
        self.assertNotIn("shown in", leftovers)

    def test_a_reader_sees_statements_that_define_no_name_listed_and_not_judged(self) -> None:
        before = '"""Docs."""\nTABLE = {}\nTABLE.update(a=1)\nif TABLE:\n    print(TABLE)\n'
        repo = Repository(self, {"records.py": before})
        repo.write({"records.py": "TABLE = {}\nprint('hello')\n"})
        code, output = repo.check()
        self.assertEqual(0, code, output)
        listed = section(output, "Statements that define no name (not judged)")
        self.assertIn("compass_runtime/records.py: TABLE.update(a=1), gone", listed)
        self.assertIn("compass_runtime/records.py: if TABLE:, gone", listed)
        self.assertIn("compass_runtime/records.py: print('hello'), new", listed)
        self.assertNotIn("Docs.", listed)

    def test_a_reader_can_compare_a_named_commit_instead_of_the_working_tree(self) -> None:
        repo = Repository(self, {"records.py": ORIGINAL})
        repo.write({"records.py": "", "lexer.py": LEXER})
        head = repo.commit()
        repo.write({"lexer.py": ""})
        self.assertEqual(1, repo.check()[0])
        code, output = repo.check("--head", head)
        self.assertEqual(0, code, output)
        self.assertIn(f"head: {head[:9]}", output)

    def test_a_reader_can_name_a_module_as_the_report_prints_it_or_in_full(self) -> None:
        repo = Repository(self, {"records.py": ORIGINAL})
        for spelling in ("compass_runtime/records.py", f"./{RECORDS}", str(repo.root / RECORDS)):
            with self.subTest(spelling=spelling):
                code, output = repo.check(modules=(spelling,))
                self.assertEqual(0, code, output)
                self.assertIn("definitions at base: 4", output)

    def test_a_reader_is_told_when_a_module_was_not_there_at_the_base(self) -> None:
        repo = Repository(self, {"records.py": ORIGINAL})
        code, output = repo.check(modules=(f"{RUNTIME}/absent.py",))
        self.assertEqual(2, code, output)
        self.assertIn("absent.py is not a runtime module at", output)

    def test_a_reader_is_told_when_a_commit_or_a_source_file_cannot_be_read(self) -> None:
        repo = Repository(self, {"records.py": ORIGINAL})
        code, output = repo.check("--head", "no-such-commit")
        self.assertEqual(2, code, output)
        repo.write({"records.py": "def broken(:\n"})
        code, output = repo.check()
        self.assertEqual(2, code, output)
        self.assertIn("compass_runtime/records.py", output)

    def test_a_reader_is_not_shown_the_tests_as_runtime_modules(self) -> None:
        repo = Repository(self, {"records.py": ORIGINAL})
        repo.write({"../tests/test_records.py": "def helper():\n    return 0\n"})
        code, output = repo.check()
        self.assertEqual(0, code, output)


if __name__ == "__main__":
    unittest.main()
