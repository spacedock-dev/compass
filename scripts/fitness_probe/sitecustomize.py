"""Records each unittest test's time and outcome, and with FITNESS_LINES the lines it reaches.

`scripts/test_fitness.py` puts this directory on PYTHONPATH, so Python imports it at startup in
every worker of `scripts/run_tests.py` without that runner knowing. It does nothing unless
FITNESS_OUT is set, and records only tests defined under FITNESS_TESTS: a test that runs a
fixture suite of its own must not add that suite to the figures.

Lines run in `setUpClass` and `setUpModule` are recorded under the class or module, for the report
to credit to its tests. Lines of a module or class body run when it loads, whichever test happens
to import it first, so they are credited to no test.
"""  # noqa: INP001 - found by name at startup, not a package

# A test may start an older Python, which inherits PYTHONPATH and would fail on the hints below.
from __future__ import annotations

import os
import sys

if os.environ.get("FITNESS_OUT"):
    import contextlib
    import json
    import time
    import unittest
    import unittest.suite
    from typing import TYPE_CHECKING, Any

    if TYPE_CHECKING:
        from collections.abc import Iterator

    _out = os.environ["FITNESS_OUT"]
    _root = os.path.realpath(os.environ["FITNESS_ROOT"]) + os.sep
    _tests = tuple(
        os.path.realpath(path) + os.sep for path in os.environ["FITNESS_TESTS"].split(os.pathsep)
    )
    _monitoring = getattr(sys, "monitoring", None) if os.environ.get("FITNESS_LINES") else None
    _tool = 3  # coverage takes 1, and the dashboard suite's step counter takes 4
    _self = os.path.realpath(__file__)
    _function = 0x2  # CO_NEWLOCALS: a function's code, not a module's or a class body's
    _reached: set[tuple[str, int]] = set()
    _files: dict[str, str] = {}
    _run = unittest.TestCase.run

    def _source(filename: str) -> str:
        """The repository path of a source file, or "" for a test file or anything outside.

        This file counts as outside: its own lines would join the set while it is read. So does
        code with a made-up name such as `<string>`, which `realpath` would put under the folder
        the process is in.
        """
        if filename.startswith("<") or not os.path.isfile(filename):
            return ""
        path = os.path.realpath(filename)
        if path == _self or not path.startswith(_root):
            return ""
        if f"{os.sep}tests{os.sep}" in path[len(_root) - 1 :]:
            return ""
        return path[len(_root) :].replace(os.sep, "/")

    def _line(code: object, line: int) -> object:
        if code.co_flags & _function:  # type: ignore[attr-defined]
            name = code.co_filename  # type: ignore[attr-defined]
            found = _files.get(name)
            if found is None:
                found = _files[name] = _source(name)
            if found:
                _reached.add((found, line))
        return _monitoring.DISABLE  # type: ignore[union-attr]

    def _recorded(cls: type) -> bool:
        module = sys.modules.get(cls.__module__)
        path = getattr(module, "__file__", None)
        return path is not None and os.path.realpath(path).startswith(_tests)

    def _save(record: dict[str, object]) -> None:
        # A test that patches `open` or removes the folder must still pass.
        try:
            with open(os.path.join(_out, f"{os.getpid()}.jsonl"), "a") as handle:
                handle.write(json.dumps(record) + "\n")
        except OSError:
            pass

    @contextlib.contextmanager
    def _window(record: dict[str, object]) -> Iterator[None]:
        """Save `record` with the lines run inside, keeping whatever ran around it."""
        if _monitoring is None:
            yield
            if "id" in record:
                _save(record)
            return
        if _monitoring.get_tool(_tool) is None:
            _monitoring.use_tool_id(_tool, "fitness")
            _monitoring.register_callback(_tool, _monitoring.events.LINE, _line)
            _monitoring.set_events(_tool, _monitoring.events.LINE)
        around = _reached.copy()
        _reached.clear()
        # Each line reports once and is then switched off; this switches them back on.
        _monitoring.restart_events()
        try:
            yield
        finally:
            lines: dict[str, list[int]] = {}
            # A copy: a thread the test left running may still be adding.
            for name, number in _reached.copy():
                lines.setdefault(name, []).append(number)
            record["lines"] = lines
            if "id" in record or lines:
                _save(record)
            _reached.update(around)
            _monitoring.restart_events()

    def _watch(test: unittest.TestCase, result: object, seen: set[str]) -> dict[str, object]:
        """Note what `result` is told about `test`, and return what to put back."""
        before: dict[str, object] = {}

        def watch(method: str, outcome: str) -> None:
            original = getattr(result, method)
            before[method] = vars(result).get(method)

            def told(item: unittest.TestCase, *more: object) -> object:
                # A subtest stands for its test; `addSubTest` with no error says nothing.
                mine = item is test or getattr(item, "test_case", None) is test
                if mine and (method != "addSubTest" or more[1] is not None):
                    seen.add(outcome)
                return original(item, *more)

            setattr(result, method, told)

        for method, outcome in (
            ("addSuccess", "passed"),
            ("addExpectedFailure", "passed"),
            ("addSkip", "skipped"),
            ("addFailure", "failed"),
            ("addError", "failed"),
            ("addSubTest", "failed"),
            ("addUnexpectedSuccess", "failed"),
        ):
            watch(method, outcome)
        return before

    # A test can run tests of its own, some planted to fail under its own id. Only the outer
    # run is a measurement: the inner ones' lines are the outer test's.
    running: list[str] = []

    def run(self: unittest.TestCase, result: unittest.TestResult | None = None) -> object:
        if result is None or running or not _recorded(type(self)):
            return _run(self, result)
        seen: set[str] = set()
        record: dict[str, object] = {"id": self.id()}
        before = _watch(self, result, seen)
        running.append(self.id())
        try:
            with _window(record):
                started, cpu = time.perf_counter(), time.process_time()
                try:
                    return _run(self, result)
                finally:
                    record["s"] = time.perf_counter() - started
                    record["cpu"] = time.process_time() - cpu
                    record["outcome"] = next(
                        (kind for kind in ("failed", "passed", "skipped") if kind in seen), "failed"
                    )
        finally:
            running.pop()
            for method, original in before.items():
                if original is None:
                    delattr(result, method)
                else:
                    setattr(result, method, original)

    _suite = unittest.suite.TestSuite
    _class_setup = _suite._handleClassSetUp  # type: ignore[attr-defined]  # noqa: SLF001
    _module_setup = _suite._handleModuleFixture  # type: ignore[attr-defined]  # noqa: SLF001

    def class_setup(suite: object, test: object, result: object) -> Any:
        cls = type(test)
        if running or cls is getattr(result, "_previousTestClass", None) or not _recorded(cls):
            return _class_setup(suite, test, result)
        with _window({"setup": f"{cls.__module__}.{cls.__qualname__}"}):
            return _class_setup(suite, test, result)

    def module_setup(suite: object, test: object, result: object) -> Any:
        cls = type(test)
        previous = getattr(getattr(result, "_previousTestClass", None), "__module__", None)
        if running or cls.__module__ == previous or not _recorded(cls):
            return _module_setup(suite, test, result)
        # The module before is torn down in here too; its few lines land on the next module.
        with _window({"setup": cls.__module__}):
            return _module_setup(suite, test, result)

    _suite._handleClassSetUp = class_setup  # type: ignore[attr-defined]  # noqa: SLF001
    _suite._handleModuleFixture = module_setup  # type: ignore[attr-defined]  # noqa: SLF001
    unittest.TestCase.run = run  # type: ignore[method-assign,assignment]
