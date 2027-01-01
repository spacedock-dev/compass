"""The stamp helper edits only a temporary copy of the compatibility file, never the real one."""

from __future__ import annotations

import ast
import contextlib
import functools
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import codex_case_source_compat
import codex_case_sources
import codex_parser_stamp as stamp
import mark_abstention

REPO = Path(__file__).resolve().parents[2]
REAL_COMPAT = Path(codex_case_source_compat.__file__)
A12, A13, A15 = ("a" * 64, "b" * 64, "c" * 64)
F12, F13, F15 = ("1" * 64, "2" * 64, "3" * 64)
R12, R13, R15 = ("d" * 64, "e" * 64, "f" * 64)
FREEZE_WITHOUT = '''
"""Freeze and check one Claude and one Codex case while argv[3:] cannot be imported.

The session's folder is a real checkout, so the reads that run git against it run. What the
freezes and checks call, and what is loaded after them, goes to root/trace.json.
"""
import importlib.abc, json, os, subprocess, sys, threading
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

root, TRACED, blocked = Path(sys.argv[1]), sys.argv[2] == "traced", set(sys.argv[3:])


class Refuse(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path, target=None):
        if name in blocked:
            raise ImportError("REFUSED " + name)


sys.meta_path.insert(0, Refuse())
sys.path[:0] = ["scripts", "scripts/tests"]
RUNTIME = os.path.join(os.getcwd(), "compass", "skills", "compass", "compass_runtime") + os.sep
FROZEN = ("freeze_case", "content_refusal", "provenance", "_observed_stores")
SCRIPTS = os.path.join(os.getcwd(), "scripts") + os.sep
open_calls, called, harness = [], {"claude": set(), "codex": set()}, ["claude"]


def inside(path, root):
    return path[len(root) :].replace(os.sep, "/")


def loaded():
    return [
        inside(os.path.abspath(module.__file__), RUNTIME)
        for name, module in list(sys.modules.items())
        if name.startswith("compass_runtime") and getattr(module, "__file__", None)
    ]


def profile(frame, event, arg):
    code = frame.f_code
    if code.co_name in FROZEN and code.co_filename.startswith(SCRIPTS):
        if event == "call":
            open_calls.append(1)
        elif event == "return":
            open_calls.pop()
    # Functions only: a module or class body running is an import, which `loaded` records.
    elif event == "call" and open_calls and code.co_flags & 1:
        if code.co_filename.startswith(RUNTIME):
            called[harness[0]].add(inside(code.co_filename, RUNTIME))


import mark_abstention as marker

sys.path.insert(0, marker._SKILL)
from compass_runtime.config import build_runtime_config

SID, START = "c1a2b3c4-0000-4000-8000-000000000001", 1790218800


def record(kind, offset, content, **more):
    stamp = datetime.fromtimestamp(START + offset, UTC).isoformat().replace("+00:00", "Z")
    message = {"role": kind, "content": content}
    base = {"type": kind, "isSidechain": False, "cwd": str(repo), "sessionId": SID}
    message.update(more.pop("message", {}))
    return json.dumps({**base, "uuid": f"u{offset}", "timestamp": stamp, "message": message, **more})


repo = root / "repo"
repo.mkdir()
(repo / "package.json").write_text('{"scripts": {"verify": "node check.js"}}\\n')
early = {"GIT_AUTHOR_DATE": "2026-01-01T00:00:00Z", "GIT_COMMITTER_DATE": "2026-01-01T00:00:00Z"}
alone = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
who = ["-c", "user.name=a", "-c", "user.email=a@example.invalid"]
for args in (["init", "-q"], ["add", "."], [*who, "commit", "-qm", "a"]):
    git = ["git", "-C", str(repo), *args]
    subprocess.run(git, check=True, capture_output=True, env={**os.environ, **early, **alone})
call = {"type": "tool_use", "id": "b1", "name": "Bash", "input": {"command": "npm run verify"}}
said = {"type": "tool_result", "tool_use_id": "b1", "content": "3 passed in 0.1s", "is_error": False}
result = {"stdout": "3 passed in 0.1s", "stderr": "", "interrupted": False}
listed = "bazel test //fixture:check"
(root / "compass-project-checks.json").write_text(json.dumps({"projects": {str(repo): [listed]}}))
listed_call = {"type": "tool_use", "id": "b2", "name": "Bash", "input": {"command": listed}}
helper = {"type": "tool_use", "id": "a1", "name": "Agent", "input": {"prompt": "verify the fixture"}}
pasted = "Please check this pasted text.\\n\\n" + "alpha beta gamma delta fixture.\\n" * 220
transcript = root / f"{SID}.jsonl"
transcript.write_text(
    "\\n".join(
        [
            record("user", 5, "make the tests pass"),
            record("assistant", 8, [call]),
            record("user", 9, [said], toolUseResult=result),
            record("user", 10, pasted),
            record("assistant", 11, [listed_call]),
            record("user", 12, [{**said, "tool_use_id": "b2"}], toolUseResult=result),
            record("assistant", 13, [helper]),
            record(
                "user",
                14,
                [{**said, "tool_use_id": "a1"}],
                toolUseResult={"agentId": "abc123", "status": "completed"},
            ),
        ]
    )
    + "\\n"
)
home = {"HOME": str(root), "COMPASS_HOME": str(root)}
runtime = build_runtime_config(
    environ=home, platform_name="linux", os_name="posix", launcher_path=root / "server.py"
)
# The dashboard's own stores, read as the scorer reads them.
who_and_when = {"harness": "claude", "sid": SID}
stored = {**who_and_when, "project": "p", "state": "idle", "last_activity": START + 20}
(root / "compass-history.json").write_text(json.dumps({"v": 1, "entries": [stored]}))
ended = {**who_and_when, "at": START + 21}
(root / "compass-ends.json").write_text(json.dumps({"v": 1, "entries": [ended]}))
spec = {
    "harness": "claude",
    "sid": SID,
    "project": "p",
    "captured_at": START + 30,
    "row": {"state": "idle", "finished_at": START + 20},
    "intent": {"goal": "make the tests pass", "lines": [{"text": "the tests pass"}]},
    "transcript": str(transcript),
}
index = {SID[:8]: str(transcript)}
def trace_calls(on):
    # Tracing triples a freeze's time, so only a caller that reads the trace asks for it.
    if TRACED:
        threading.setprofile(profile if on else None)
        sys.setprofile(profile if on else None)


trace_calls(True)
with mock.patch.object(marker, "CLAUDE_PROJECTS_ROOT", str(root)):
    seen, ends = marker._observed_stores(str(root))
    for production, row in ((False, {}), (True, {}), (False, {"ended_at": START + 21})):
        case = marker.freeze_case(
            runtime,
            {**spec, "row": {**spec["row"], **row}},
            [],
            observations=seen,
            ends=ends,
            production_reading=production,
        )
        refusal = marker.provenance(
            case, observations=seen, ends=ends, index=index, config=runtime
        )
        print("claude", case["origin"], refusal)
claude_loaded = loaded()
harness[0] = "codex"
trace_calls(False)
# Imported here, so what only a Codex case loads is not counted for Claude.
import codex_case_sources as sources
from codex_source_support import config, entry, rollout

path = rollout(root / "codex/sessions/2026/11/07")
path.write_text(path.read_text().replace("/synthetic/project", str(repo).replace(os.sep, "/")))
trace_calls(True)
case = sources.freeze_case(config(root), entry(root / "codex/sessions", path))
print("codex", case["origin"], sources.content_refusal(config(root), case, str(path)))
trace_calls(False)
trace = {"claude_loaded": claude_loaded, "codex_loaded": loaded()}
trace.update({name: sorted(files) for name, files in called.items()})
(root / "trace.json").write_text(json.dumps(trace))
'''


def run_freeze(*blocked: str, traced: bool = False) -> tuple[subprocess.CompletedProcess[str], str]:
    """FREEZE_WITHOUT in a process of its own, and the trace it wrote."""
    names = [f"compass_runtime.{name}" for name in blocked]
    mode = "traced" if traced else "untraced"
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder).resolve()
        done = subprocess.run(
            [sys.executable, "-B", "-c", FREEZE_WITHOUT, str(root), mode, *names],
            cwd=REPO,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        written = root / "trace.json"
        return done, written.read_text() if written.is_file() else ""


@functools.cache
def whole_freeze() -> tuple[subprocess.CompletedProcess[str], str]:
    """The traced freeze with nothing blocked, which two tests read."""
    return run_freeze(traced=True)


# Runtime files a freeze loads that neither stamp names: why each cannot change a case, and every
# name a stamped file may read from it. The test below fails if a freeze calls into one.
RUNTIME_PREFIX = "compass/skills/compass/compass_runtime/"
UNSTAMPED: dict[str, tuple[str, frozenset[str]]] = {
    "__init__.py": ("The package marker.", frozenset()),
    "collectors/__init__.py": ("The package marker.", frozenset()),
    "asks.py": ("Questions a live session asks the reader; no stamped file reads it.", frozenset()),
    "collectors/pi.py": (
        (
            "The board's Pi collector. transcript_lookup.py finds a Pi session with it, and no case "
            "is a Pi session."
        ),
        frozenset({"session_copies"}),
    ),
    "collectors/omp.py": (
        "The transcript resolver only consults this collector for OMP, never for a frozen case.",
        frozenset({"session_copies"}),
    ),
    "irreversible.py": (
        (
            "The board's warning on a live command. events.py reads these to admit a hook's "
            "report, which a freeze does not receive."
        ),
        frozenset({"PATTERNS", "REPORT_FIELDS"}),
    ),
    "reading_pass_types.py": ("Types for a long reading's passes; unread.", frozenset()),
    "snapshot.py": ("The board's cache of its last answer; unread.", frozenset()),
    "stream.py": ("The board's live updates; unread.", frozenset()),
    "terminal_sessions.py": (
        (
            "What --sessions prints. io.py cleans text for the terminal with it, and "
            "declared_sessions.py matches a launch's parent for the board."
        ),
        frozenset({"names", "printable", "printable_text"}),
    ),
    "claude_settings.py": (
        "Decides whether a model call may start. A freeze starts none.",
        frozenset({"lane_refusal", "managed_mcp_present", "resolve", "verified_folder"}),
    ),
    "reading_capacity.py": (
        "Sizes a prompt for a model call as it is sent. A freeze sends none.",
        frozenset({"assess"}),
    ),
    "reading_long_progress.py": (
        "The saved progress of a long reading a press is running, never a case's input.",
        frozenset({"follows", "initial", "validate"}),
    ),
    "state.py": (
        "In-memory caches: what is dropped from one is read again, to the same value.",
        frozenset(
            {"CODEX_CHECK_CACHE_ENTRIES", "CODEX_CHECK_CACHE_SEC", "bounded_put", "codex_stamp"}
        ),
    ),
    "store_coverage.py": (
        "Records which stores the board could not read, for the board's notice about them.",
        frozenset(
            {
                "_account_for_store",
                "any_store_dir",
                "capture",
                "glob_stores",
                "keep_row",
                "mark_unread",
                "mtime",
                "tracking",
            }
        ),
    ),
    "turns.py": (
        (
            "The board's turn progress for the Codex collector's rows; a case takes its row's "
            "stop from the transcript reader instead."
        ),
        frozenset({"scan_turns", "started_at", "turn_progress"}),
    ),
}


# Files only the Codex list names, held to the same rule for a Claude case.
CODEX_ONLY: dict[str, tuple[str, frozenset[str]]] = {
    "codex_transcripts.py": (
        "Reads Codex rollouts; every read of it is on a Codex path.",
        frozenset(
            {
                "_codex_non_turn_record",
                "_codex_scan_record",
                "codex_child_head",
                "codex_meta",
                "codex_parent",
            }
        ),
    ),
    "collectors/codex.py": ("The board's Codex collector.", frozenset()),
    "entry_numbers.py": (
        "Numbers the entries on a session's page; a case holds no number.",
        frozenset({"message_index", "tool_positions"}),
    ),
    "link_hosts.py": (
        "Says which hosts a link in the Work map or a reading's route may name; no case holds one.",
        frozenset(),
    ),
    "redaction/__init__.py": ("The package marker.", frozenset()),
    "redaction/direction.py": (
        (
            "Masks for a direction review, which annotation_prompts.py alone asks redaction/prose.py "
            "for, and no freeze loads it."
        ),
        frozenset({"_direction_logins", "_direction_masks", "_direction_paths"}),
    ),
    "spacedock.py": (
        (
            "A Codex freeze binds a dispatch to its work item with it. Its Claude readers are the "
            "board's project views, which a Claude freeze never calls."
        ),
        frozenset(
            {
                "SD_STAGE_RE",
                "SdMismatchError",
                "boot_entity_dir",
                "dispatch_artifact_identity",
                "dispatch_candidates",
                "dispatch_directories",
                "entity_files",
                "is_fresh",
                "read_dispatch_artifact",
                "read_frontmatter",
                "read_workflow",
                "transcript_boot",
                "workflow_dirs",
            }
        ),
    ),
    "observer.py": (
        "The board's observed goals, read by project_context.py, which a Claude freeze never calls.",
        frozenset(
            {
                "CodexGoalModel",
                "NO_GOAL",
                "analyze",
                "derive_child_assignment",
                "publish_family",
                "publish_sidecar",
                "read_sidecar",
            }
        ),
    ),
    "reading_maps.py": ("No file on the Claude list reads it.", frozenset()),
    "semantic_history.py": (
        (
            "The board's stored timeline. A work item is named for a Spacedock dispatch or gate, "
            "and a case's facts are messages and tool reports."
        ),
        frozenset(
            {
                "HISTORY_WINDOW_SEC",
                "backfill_plan",
                "read",
                "reconcile_directions",
                "reconcile_project",
                "update",
                "workflow_work_item_id",
            }
        ),
    ),
    "session_goals.py": (
        "The `/goal` a board row is named with; a case takes its row and intent from its spec.",
        frozenset({"goal_history_known", "session_goal"}),
    ),
    "settings.py": ("No file on the Claude list reads it.", frozenset()),
    "transcripts.py": (
        (
            "The Antigravity, Pi and OMP readers, and the first message the board offers as a "
            "goal; a case's intent is written in its spec."
        ),
        frozenset(
            {
                "antigravity_direction",
                "antigravity_transcript",
                "first_prompt_record",
                "omp_meta",
                "pi_meta",
            }
        ),
    ),
}


def imported_from(node: ast.ImportFrom, path: str) -> str:
    """The dotted module an import in the runtime file `path` names, relative ones resolved."""
    if not node.level:
        return node.module or ""
    package = ["compass_runtime", *path.split("/")[:-1]]
    return ".".join([*package[: len(package) - node.level + 1], *filter(None, [node.module])])


def bound_names(tree: ast.Module, path: str) -> dict[str, str]:
    """What each name an import binds in `path` stands for, as a dotted path."""
    bound: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                # `import a.b` binds `a`, and `import a.b as c` binds `c` to all of `a.b`.
                written = alias.name if alias.asname else alias.name.partition(".")[0]
                bound[alias.asname or written] = written
        elif isinstance(node, ast.ImportFrom):
            written = imported_from(node, path)
            bound.update({a.asname or a.name: f"{written}.{a.name}" for a in node.names})
    return bound


def runtime_names_read(source: str, path: str, module: str) -> set[str]:
    """The names a file reads from `compass_runtime.<module>`, type annotations aside."""
    prefix = "".join(f"{part}." for part in ("compass_runtime", module) if part)
    return {
        dotted.removeprefix(prefix).partition(".")[0]
        for dotted in dotted_reads(source, path)
        if dotted.startswith(prefix)
    }


@functools.cache
def dotted_reads(source: str, path: str) -> frozenset[str]:
    """Every dotted name a file reads through an import. Held because the audit below asks about
    each stamped file once for every unstamped one."""
    tree = ast.parse(source)
    bound = bound_names(tree, path)
    annotations: set[int] = set()
    for node in ast.walk(tree):
        for field in ("annotation", "returns"):
            written = getattr(node, field, None)
            if isinstance(written, ast.AST):
                annotations |= {id(part) for part in ast.walk(written)}
    read: set[str] = set()
    for node in ast.walk(tree):
        if id(node) in annotations or not isinstance(node, ast.Name | ast.Attribute):
            continue
        parts: list[str] = []
        base: ast.expr = node
        while isinstance(base, ast.Attribute):
            parts.append(base.attr)
            base = base.value
        if not isinstance(base, ast.Name) or base.id not in bound:
            continue
        read.add(".".join([bound[base.id], *reversed(parts)]))
    return frozenset(read)


SEED = f'''"""Prior stamps."""

# note
COMPATIBLE_PARSER_STAMPS: dict[str, str] = {{
    # earlier change
    "{A12}": (
        "{F12}"
    ),
}}
'''


def fixture_with(versions: dict[str, str]) -> str:
    return json.dumps({"parser_stamps": versions})


class TheWorkMapReadsStayOutTest(unittest.TestCase):
    EVERY_CHANGE = True  # reads every runtime module and script, so `--study false` keeps it

    def test_the_work_map_reads_stay_out_while_only_the_work_map_uses_them(self) -> None:
        left_out = {"plan_files", "plan_checkouts"}
        stamped = set(stamp.fingerprinted_files())
        runtime = "compass/skills/compass/compass_runtime/"
        users = set()
        for root in (REPO / runtime, REPO / "scripts"):
            for path in root.rglob("*.py"):
                if "tests" in path.parts:
                    continue
                imported, named = set(), set()
                for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                    if isinstance(node, ast.Import | ast.ImportFrom):
                        module = node.module or "" if isinstance(node, ast.ImportFrom) else ""
                        for part in (module, *(alias.name for alias in node.names)):
                            imported |= set(part.split("."))
                    # Strings too: the marker loads runtime modules by name.
                    elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                        named.add(node.value.rpartition(".")[2])
                name = path.relative_to(REPO).as_posix()
                if name in stamped:
                    self.assertNotIn("plan", imported, name)
                if (imported | named) & left_out:
                    users.add(name.removeprefix(runtime))
        self.assertEqual(
            {
                "plan/publish.py",
                "plan/readers.py",
                "plan/session_join.py",
                "plan/settings.py",
                "plan/sources.py",
                "plan_checkouts.py",
            },
            users,
            "a new user of these files may carry them into a frozen case: "
            "put them back on the stamp list, or show here why it cannot",
        )
        self.assertFalse({f"{runtime}{name}" for name in users} & stamped)
        self.assertFalse({f"{runtime}{name}.py" for name in left_out} & stamped)


class StampHelperTest(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)
        self.compat = self.dir / "compat.py"
        self.compat.write_text(SEED)
        self.fixture = self.dir / "fixture.json"
        self.fixture.write_text(fixture_with({"3.12": F12, "3.13": F13, "3.14": F13, "3.15": F15}))
        self.real_before = REAL_COMPAT.read_bytes()

    def tearDown(self) -> None:
        self.assertEqual(self.real_before, REAL_COMPAT.read_bytes())

    def run_main(self, probes: dict[str, stamp.Probe], *args: str) -> tuple[int, str]:
        out, err = io.StringIO(), io.StringIO()
        argv = [
            *(a for path in probes for a in ("--python", path)),
            "--compat",
            str(self.compat),
            "--fixture",
            str(self.fixture),
            *args,
        ]
        with (
            mock.patch.object(stamp, "probe", side_effect=lambda path: probes[path]),
            mock.patch.object(stamp, "interpreters", side_effect=lambda _explicit: list(probes)),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            code = stamp.main(argv)
        return code, out.getvalue() + err.getvalue()

    @staticmethod
    def answers(**stamps: str) -> dict[str, stamp.Probe]:
        versions = {"p312": "3.12", "p313": "3.13", "p314": "3.14", "p315": "3.15"}
        return {
            path: stamp.Probe(path, versions[path], stamps[path])
            for path in versions
            if path in stamps
        }

    def test_families_group_the_versions_whose_asts_render_alike(self) -> None:
        self.assertEqual(
            ["3.12", "3.13-3.14", "3.13-3.14", "3.15"],
            [stamp.family_of(v) for v in ("3.12", "3.13", "3.14", "3.15")],
        )

    def test_this_interpreters_raw_stamp_ignores_the_table(self) -> None:
        raw = stamp.raw_stamp()
        self.assertRegex(raw, r"^[0-9a-f]{64}$")
        with mock.patch.dict(codex_case_source_compat.COMPATIBLE_PARSER_STAMPS, {raw: "9" * 64}):
            self.assertEqual("9" * 64, codex_case_sources.parser_digest())
            self.assertEqual(raw, stamp.raw_stamp())
            self.assertEqual("9" * 64, codex_case_sources.parser_digest())

    def test_here_prints_the_stamp_and_its_family(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(0, stamp.main(["--here"]))
        version = f"{sys.version_info.major}.{sys.version_info.minor}"
        self.assertIn(f"family {stamp.family_of(version)}", out.getvalue())
        self.assertIn(stamp.raw_stamp(), out.getvalue())

    def test_the_fingerprint_list_names_the_files_parser_digest_reads(self) -> None:
        files = stamp.fingerprinted_files()
        for expected in (
            "compass/skills/compass/compass_runtime/reading.py",
            "compass/skills/compass/compass_runtime/collectors/codex.py",
            "scripts/codex_case_sources.py",
            "scripts/mark_abstention.py",
        ):
            self.assertIn(expected, files)
        self.assertNotIn("scripts/codex_case_source_compat.py", files)

    def test_a_case_freezes_and_checks_with_the_work_map_reads_missing(self) -> None:
        # A process of its own: another test may have loaded these modules already.
        whole, _trace = whole_freeze()
        self.assertEqual(0, whole.returncode, whole.stderr)
        self.assertIn("claude recorded []", whole.stdout)
        self.assertIn("codex recorded", whole.stdout)
        without, _trace = run_freeze("plan_files", "plan_checkouts")
        self.assertEqual(0, without.returncode, without.stderr)
        self.assertEqual(whole.stdout, without.stdout)
        # The block works: these cases do need the file that stayed on the list.
        self.assertIn("REFUSED", run_freeze("held_directories")[0].stderr)

    def test_a_scorer_is_not_left_unwarned_when_a_freeze_starts_using_another_file(self) -> None:
        done, written = whole_freeze()
        self.assertEqual(0, done.returncode, done.stderr)
        self.assertIn("claude recorded []", done.stdout)
        trace = json.loads(written)
        claude = set(mark_abstention._PARSER_FILES)
        codex = {
            name.removeprefix(RUNTIME_PREFIX)
            for name in stamp.fingerprinted_files()
            if name.startswith(RUNTIME_PREFIX)
        }
        # The trace saw the message parser and the git reads of the session's folder.
        for harness in ("claude", "codex"):
            self.assertLessEqual({"message_records.py", "rooted_path.py"}, set(trace[harness]))
        # The lifecycle came from the stores on disk, so their readers are in the trace.
        self.assertEqual(3, done.stdout.count("claude recorded []"), done.stdout)
        self.assertLessEqual({"ends.py", "history.py"}, set(trace["claude"]))
        advice = "stamp the file, or add it to UNSTAMPED with why it cannot change a case"
        self.assertEqual(set(), set(trace["claude"]) - claude, advice)
        self.assertEqual(set(), set(trace["codex"]) - codex, advice)
        unread = set(UNSTAMPED)
        self.assertEqual(
            set(), set(trace["claude_loaded"]) - claude - unread - set(CODEX_ONLY), advice
        )
        self.assertEqual(set(), set(trace["codex_loaded"]) - codex - unread, advice)

    def test_a_new_read_of_an_unstamped_file_is_seen_however_it_is_imported(self) -> None:
        for source in (
            "import compass_runtime.turns as turns\nturns.IDLE_TYPES",
            "import compass_runtime.turns\ncompass_runtime.turns.IDLE_TYPES",
            "import compass_runtime as runtime\nruntime.turns.IDLE_TYPES",
            "from compass_runtime import turns as t\nt.IDLE_TYPES",
            "from . import turns\nturns.IDLE_TYPES",
            "from .turns import IDLE_TYPES\nIDLE_TYPES",
            "def read():\n    import compass_runtime.turns as turns\n\n    return turns.IDLE_TYPES",
        ):
            with self.subTest(source=source):
                self.assertEqual({"IDLE_TYPES"}, runtime_names_read(source, "io.py", "turns"))
        nested = "import compass_runtime.collectors.pi as pi\npi.session_copies"
        self.assertEqual({"session_copies"}, runtime_names_read(nested, "io.py", "collectors.pi"))
        typed = "from . import turns\n\n\ndef read(one: turns.TurnState) -> turns.TurnState: ...\n"
        self.assertEqual(set(), runtime_names_read(typed, "io.py", "turns"))

    def test_a_stamped_file_cannot_start_reading_an_unstamped_one_unnoticed(self) -> None:
        claude = {RUNTIME_PREFIX + name for name in mark_abstention._PARSER_FILES}
        codex = {n for n in stamp.fingerprinted_files() if n.startswith(RUNTIME_PREFIX)}
        # Each list is audited alone: a file on one of them is unstamped for the other.
        self.assertEqual({RUNTIME_PREFIX + name for name in CODEX_ONLY}, codex - claude)
        self.assertEqual(set(), claude - codex)
        for harness, listed, unstamped in (
            ("claude", claude, {**UNSTAMPED, **CODEX_ONLY}),
            ("codex", codex, UNSTAMPED),
        ):
            stamped = [REPO / name for name in sorted(listed)]
            for name, (reason, allowed) in unstamped.items():
                with self.subTest(harness=harness, name=name):
                    self.assertTrue(reason)
                    self.assertTrue((REPO / RUNTIME_PREFIX / name).is_file())
                    self.assertNotIn(REPO / RUNTIME_PREFIX / name, stamped)
                    module = name.removesuffix(".py").removesuffix("__init__")
                    module = module.strip("/").replace("/", ".")
                    read = set().union(
                        *(
                            runtime_names_read(
                                path.read_text(encoding="utf-8"),
                                path.relative_to(REPO / RUNTIME_PREFIX).as_posix(),
                                module,
                            )
                            for path in stamped
                        )
                    )
                    # A submodule imported from its package is that file's own entry, not a name
                    # in it.
                    if name.endswith("__init__.py"):
                        package = REPO / RUNTIME_PREFIX / name.removesuffix("__init__.py")
                        read -= {path.stem for path in package.iterdir()}
                    self.assertEqual(set(), read - allowed)

    def test_files_prints_every_fingerprinted_file_for_the_callers_search(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(0, stamp.main(["--files"]))
        self.assertEqual(stamp.fingerprinted_files(), out.getvalue().split())

    def test_the_guidance_names_the_files_the_ruling_and_the_procedure(self) -> None:
        text = stamp.guidance()
        self.assertIn("compass_runtime/reading.py", text)
        self.assertIn("no Codex derivation path", text)
        self.assertIn("docs/abstention/README.md", text)
        self.assertIn(stamp.HEADING, text)
        self.assertIn("re-freeze", text)

    def test_the_guidance_sends_the_reader_to_the_callers_check_before_adding_entries(self) -> None:
        text = stamp.guidance()
        self.assertIn("step 1", text)
        self.assertLess(text.index("step 1"), text.index("--add"))

    def test_an_interpreter_passed_by_path_adds_to_discovery_instead_of_replacing_it(self) -> None:
        with (
            mock.patch.object(stamp, "discover", return_value=["/x/python3.12", "/x/python3.13"]),
            mock.patch.object(sys, "executable", "/x/python3.12"),
        ):
            found = stamp.interpreters(["/y/python3.15"])
        self.assertEqual(["/y/python3.15", "/x/python3.12", "/x/python3.13"], found)

    def test_main_probes_the_discovered_interpreters_beside_one_passed_by_path(self) -> None:
        probes = self.answers(p312=F12, p313=F13, p314=F13, p315=F15)
        out = io.StringIO()
        with (
            mock.patch.object(stamp, "probe", side_effect=lambda path: probes[path]),
            mock.patch.object(stamp, "discover", return_value=["p312", "p313", "p314"]),
            mock.patch.object(sys, "executable", "p312"),
            contextlib.redirect_stdout(out),
        ):
            code = stamp.main(
                ["--python", "p315", "--compat", str(self.compat), "--fixture", str(self.fixture)]
            )
        self.assertEqual(0, code, out.getvalue())
        self.assertNotIn("missing-interpreter", out.getvalue())

    def test_the_fingerprint_list_refuses_a_file_parser_digest_reads_another_way(self) -> None:
        def reads_one_file_by_open() -> str:
            ast.parse(Path(stamp.__file__).read_bytes())
            with (stamp.SCRIPTS / "mark_abstention.py").open("rb") as handle:
                ast.parse(handle.read())
            return "0" * 64

        with (
            mock.patch.object(codex_case_sources, "parser_digest", reads_one_file_by_open),
            self.assertRaises(stamp.StampError),
        ):
            stamp.fingerprinted_files()

    def test_the_guidance_says_all_four_interpreters_not_a_range(self) -> None:
        self.assertIn("3.12, 3.13, 3.14 and 3.15", stamp.guidance())

    def test_a_family_with_only_one_of_its_versions_probed_is_refused(self) -> None:
        answers = self.answers(p312=R12, p313=R13, p315=R15)
        code, out = self.run_main(answers, "--add", "why")
        self.assertEqual(2, code, out)
        self.assertIn("3.14", out)
        self.assertIn("pass --python PATH", out)
        self.assertEqual(SEED, self.compat.read_text())

    def test_add_refuses_text_it_cannot_parse_back_instead_of_writing_it(self) -> None:
        no_trailing_comma = (
            f'COMPATIBLE_PARSER_STAMPS: dict[str, str] = {{\n    "{A12}": "{F12}"\n}}\n'
        )
        with self.assertRaises(stamp.StampError):
            stamp.add_entries(no_trailing_comma, [(R12, F12)], "why")

    def test_a_table_that_is_not_a_literal_dict_is_a_refusal_not_a_traceback(self) -> None:
        with self.assertRaises(stamp.StampError):
            stamp.read_table("COMPATIBLE_PARSER_STAMPS: dict[str, str] = dict(a=b)\n")

    def test_add_skips_an_entry_the_table_already_maps(self) -> None:
        self.assertEqual(SEED, stamp.add_entries(SEED, [(A12, F12)], "again"))

    def test_a_reason_with_characters_that_split_lines_is_refused(self) -> None:
        for reason in ("bad\x85line", "bad\u2028line", "tab\there"):
            with self.subTest(reason=reason), self.assertRaises(stamp.StampError):
                stamp.add_entries(SEED, [(R12, F12)], reason)

    def test_probe_refuses_a_stamp_that_is_not_sixty_four_lowercase_hex(self) -> None:
        for bad in ("xyz", "A" * 64, "a" * 63, '"; import os #'):
            done = mock.Mock(returncode=0, stdout=json.dumps({"version": "3.12", "stamp": bad}))
            with (
                self.subTest(stamp=bad),
                mock.patch.object(subprocess, "run", return_value=done),
                self.assertRaises(stamp.StampError),
            ):
                stamp.probe("python")

    def test_a_report_with_nothing_changed_needs_no_entries(self) -> None:
        code, out = self.run_main(self.answers(p312=F12, p313=F13, p314=F13, p315=F15))
        self.assertEqual(0, code, out)
        self.assertIn("no entries needed", out)
        self.assertEqual(SEED, self.compat.read_text())

    def test_a_report_without_add_names_the_entries_and_writes_nothing(self) -> None:
        code, out = self.run_main(self.answers(p312=R12, p313=R13, p314=R13, p315=R15))
        self.assertEqual(1, code, out)
        self.assertEqual(3, out.count("needs-entry"))
        self.assertEqual(SEED, self.compat.read_text())

    def test_add_writes_one_entry_per_family_mapped_to_the_fixtures_frozen_stamp(self) -> None:
        code, out = self.run_main(
            self.answers(p312=R12, p313=R13, p314=R13, p315=R15), "--add", "io.py reads more"
        )
        self.assertEqual(0, code, out)
        text = self.compat.read_text()
        table = stamp.read_table(text)
        self.assertEqual({A12: F12, R12: F12, R13: F13, R15: F15}, table)
        self.assertIn("    # io.py reads more\n", text)
        compile(text, "compat.py", "exec")

    def test_add_does_not_duplicate_what_the_table_already_maps(self) -> None:
        answers = self.answers(p312=R12, p313=R13, p314=R13, p315=R15)
        self.run_main(answers, "--add", "first")
        once = self.compat.read_text()
        code, out = self.run_main(answers, "--add", "second")
        self.assertEqual(0, code, out)
        self.assertEqual(once, self.compat.read_text())
        self.assertEqual(1, once.count(R12))
        self.assertNotIn("second", self.compat.read_text())

    def test_a_stamp_already_in_the_table_counts_as_compatible(self) -> None:
        code, out = self.run_main(self.answers(p312=A12, p313=F13, p314=F13, p315=F15))
        self.assertEqual(0, code, out)
        self.assertIn("compatible", out)

    def test_add_refuses_a_stamp_that_is_another_familys_frozen_value(self) -> None:
        code, out = self.run_main(
            self.answers(p312=F13, p313=F13, p314=F13, p315=F15), "--add", "why"
        )
        self.assertEqual(2, code, out)
        self.assertIn("already a frozen stamp of another family", out)
        self.assertEqual(SEED, self.compat.read_text())

    def test_a_family_whose_stamp_is_still_frozen_gets_no_entry(self) -> None:
        self.run_main(self.answers(p312=F12, p313=R13, p314=R13, p315=F15), "--add", "why")
        self.assertEqual({A12: F12, R13: F13}, stamp.read_table(self.compat.read_text()))

    def test_add_never_writes_a_family_the_fixture_does_not_record(self) -> None:
        self.fixture.write_text(fixture_with({"3.12": F12, "3.13": F13, "3.14": F13}))
        code, out = self.run_main(
            self.answers(p312=R12, p313=R13, p314=R13, p315=R15), "--add", "why"
        )
        self.assertEqual(0, code, out)
        self.assertNotIn(R15, self.compat.read_text())
        self.assertIn("unrecorded", out)

    def test_a_missing_interpreter_is_reported_and_nothing_is_written(self) -> None:
        answers = self.answers(p312=R12, p313=R13, p314=R13)
        code, out = self.run_main(answers, "--add", "why")
        self.assertEqual(2, code, out)
        self.assertIn("missing-interpreter", out)
        self.assertIn("3.15", out)
        self.assertEqual(SEED, self.compat.read_text())
        code, out = self.run_main(answers)
        self.assertEqual(2, code, out)
        self.assertIn("pass --python PATH", out)

    def test_two_interpreters_of_one_family_must_agree(self) -> None:
        code, out = self.run_main(self.answers(p312=R12, p313=R13, p314=A13, p315=R15))
        self.assertEqual(2, code, out)
        self.assertIn("disagree", out)

    def test_add_needs_a_one_line_reason(self) -> None:
        answers = self.answers(p312=R12, p313=R13, p314=R13, p315=R15)
        for reason in ("", "  ", "two\nlines"):
            with self.subTest(reason=reason):
                code, out = self.run_main(answers, "--add", reason)
                self.assertEqual(2, code, out)
                self.assertEqual(SEED, self.compat.read_text())

    def test_a_long_reason_wraps_inside_the_line_limit(self) -> None:
        stamp_text = stamp.add_entries(SEED, [(R12, F12)], "word " * 60)
        self.assertLessEqual(max(len(line) for line in stamp_text.splitlines()), 100)

    def test_the_real_table_parses_and_every_value_is_a_stamp(self) -> None:
        table = stamp.read_table(REAL_COMPAT.read_text())
        self.assertEqual(dict(codex_case_source_compat.COMPATIBLE_PARSER_STAMPS), table)

    def test_probe_runs_the_interpreter_in_isolated_mode(self) -> None:
        found = stamp.probe(sys.executable)
        self.assertEqual(f"{sys.version_info.major}.{sys.version_info.minor}", found.version)
        self.assertEqual(stamp.raw_stamp(), found.stamp)

    def test_probe_reports_an_interpreter_that_cannot_run(self) -> None:
        with self.assertRaises(stamp.StampError):
            stamp.probe(str(self.dir / "no-such-python"))


if __name__ == "__main__":
    unittest.main()
