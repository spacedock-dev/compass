"""Records each unittest test's time, and with FITNESS_LINES the source lines it reaches.

`scripts/test_fitness.py` puts this directory on PYTHONPATH, so Python imports it at startup in
every worker of `scripts/run_tests.py` without that runner knowing. It does nothing unless
FITNESS_OUT is set, and records only tests defined under FITNESS_TESTS: a test that runs a
fixture suite of its own must not add that suite to the figures.
"""  # noqa: INP001 - found by name at startup, not a package

# A test may start an older Python, which inherits PYTHONPATH and would fail on the hints below.
from __future__ import annotations

import os
import sys

if os.environ.get("FITNESS_OUT"):
    import json
    import time
    import unittest

    _out = os.environ["FITNESS_OUT"]
    _root = os.path.realpath(os.environ["FITNESS_ROOT"]) + os.sep
    _tests = tuple(
        os.path.realpath(path) + os.sep for path in os.environ["FITNESS_TESTS"].split(os.pathsep)
    )
    _monitoring = getattr(sys, "monitoring", None) if os.environ.get("FITNESS_LINES") else None
    _tool = 4
    _self = os.path.realpath(__file__)
    _reached: set[tuple[str, int]] = set()
    _files: dict[str, str] = {}
    _run = unittest.TestCase.run

    def _source(filename: str) -> str:
        """The repository path of a source file, or "" for a test file or anything outside.

        This file counts as outside: its own lines would join the set while it is read.
        """
        path = os.path.realpath(filename)
        if path == _self or not path.startswith(_root):
            return ""
        if f"{os.sep}tests{os.sep}" in path[len(_root) - 1 :]:
            return ""
        return path[len(_root) :].replace(os.sep, "/")

    def _line(code: object, line: int) -> object:
        name = code.co_filename  # type: ignore[attr-defined]
        found = _files.get(name)
        if found is None:
            found = _files[name] = _source(name)
        if found:
            _reached.add((found, line))
        return _monitoring.DISABLE  # type: ignore[union-attr]

    def _recorded(self: unittest.TestCase) -> bool:
        module = sys.modules.get(type(self).__module__)
        path = getattr(module, "__file__", None)
        return path is not None and os.path.realpath(path).startswith(_tests)

    def run(self: unittest.TestCase, result: unittest.TestResult | None = None) -> object:
        if not _recorded(self):
            return _run(self, result)
        if _monitoring is not None:
            if _monitoring.get_tool(_tool) is None:
                _monitoring.use_tool_id(_tool, "fitness")
                _monitoring.register_callback(_tool, _monitoring.events.LINE, _line)
                _monitoring.set_events(_tool, _monitoring.events.LINE)
            _reached.clear()
            # Each line reports once and is then switched off; this switches them back on.
            _monitoring.restart_events()
        started, cpu = time.perf_counter(), time.process_time()
        try:
            return _run(self, result)
        finally:
            record: dict[str, object] = {
                "id": self.id(),
                "s": time.perf_counter() - started,
                "cpu": time.process_time() - cpu,
            }
            if _monitoring is not None:
                lines: dict[str, list[int]] = {}
                # A copy: a thread the test left running may still be adding.
                for name, number in _reached.copy():
                    lines.setdefault(name, []).append(number)
                record["lines"] = lines
            # A test that patches `open` or removes the folder must still pass.
            try:
                with open(os.path.join(_out, f"{os.getpid()}.jsonl"), "a") as handle:
                    handle.write(json.dumps(record) + "\n")
            except OSError:
                pass

    unittest.TestCase.run = run  # type: ignore[method-assign,assignment]
