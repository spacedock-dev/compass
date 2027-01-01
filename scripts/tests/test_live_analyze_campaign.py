"""Live study bindings follow the invocation; synthetic accounts never call a provider."""

from __future__ import annotations

import ast
import contextlib
import importlib
import importlib.util
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import abstention_ledger as ledger
import analyze_campaign
import live_analyze_campaign
import score_abstention

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from tests import test_analyze_campaign as campaign_cases
else:
    import test_analyze_campaign as campaign_cases

if TYPE_CHECKING:
    from tests.runtime_stub import stub_runtime_digest
else:
    from runtime_stub import stub_runtime_digest


def setUpModule() -> None:
    stub_runtime_digest()


NOW = 1_700_000_000.0


def security_inventory() -> Any:
    """The dashboard suite's reviewed process inventory, loaded from where it lives."""
    score_abstention._runtime()
    path = (
        Path(__file__).resolve().parents[2]
        / "compass/skills/compass/tests/test_security_primitives.py"
    )
    spec = importlib.util.spec_from_file_location("campaign_security_inventory", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def synthetic_config(case: unittest.TestCase) -> tuple[Any, Path]:
    """A config over an empty home, on a direct route no settings file of this desk can change."""
    config = importlib.import_module("compass_runtime.config")
    controls = importlib.import_module("compass_runtime.claude_settings")
    route = importlib.import_module("compass_runtime.reading_route")
    folder = tempfile.TemporaryDirectory()
    case.addCleanup(folder.cleanup)
    root = Path(folder.name).resolve()
    for patcher in (
        mock.patch.object(route, "destination", return_value=route.VENDORS["claude"]),
        mock.patch.object(controls, "managed_mcp_present", return_value=False),
        mock.patch.object(controls, "lane_refusal", return_value=""),
    ):
        patcher.start()
        case.addCleanup(patcher.stop)
    built = config.build_runtime_config(
        environ={"HOME": str(root)},
        platform_name="darwin",
        os_name="posix",
        launcher_path=root / "server.py",
    )
    return built, root


class TheCampaignServerSwapsEveryExecutor(unittest.TestCase):
    """`main` guards each way to a model before the board starts, and puts them back."""

    def setUp(self) -> None:
        score_abstention._runtime()
        self.cli = importlib.import_module("compass_runtime.cli")
        self.runners = importlib.import_module("compass_runtime.model_runners")
        # Recording stubs stand where the real executors were, so a call that gets past the
        # campaign is counted and no model or program is ever reached.
        self.claude = mock.Mock(return_value=("", "ok"))
        self.codex = mock.Mock(return_value=("", "ok"))
        self.prepare = self.runners.prepare_claude_exec
        verified = SimpleNamespace(path="never-executed-claude", identity=())
        for patcher in (
            mock.patch.object(self.runners, "claude_exec", self.claude),
            mock.patch.object(self.runners, "codex_exec", self.codex),
            mock.patch.object(
                score_abstention,
                "verify_claude_binary",
                return_value=contextlib.nullcontext(verified),
            ),
            mock.patch.object(analyze_campaign, "Campaign"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_board(self, board: Callable[[], None]) -> None:
        def stand_in(_args: list[str]) -> int:
            board()
            return 0

        with mock.patch.object(self.cli, "main", side_effect=stand_in) as served:
            self.assertEqual(0, live_analyze_campaign.main([]))
        served.assert_called_once_with([])
        self.assertIs(self.claude, self.runners.claude_exec)
        self.assertIs(self.codex, self.runners.codex_exec)
        self.assertIs(self.prepare, self.runners.prepare_claude_exec)

    def test_a_claude_call_from_the_board_goes_through_the_campaign(self) -> None:
        def board() -> None:
            # A prompt of the caller's own is one the campaign refuses before it charges.
            with self.assertRaisesRegex(ledger.LedgerError, "substituted executor"):
                self.runners.claude_exec(None, "prompt", output_cap_bytes=1, system_prompt="x")

        self.run_board(board)
        self.claude.assert_not_called()

    def test_a_codex_call_from_the_board_is_refused(self) -> None:
        def board() -> None:
            with self.assertRaisesRegex(ledger.LedgerError, "unmetered Codex"):
                self.runners.codex_exec(None, "prompt", output_cap_bytes=1)

        self.run_board(board)
        self.codex.assert_not_called()

    def test_a_live_monitor_check_from_the_board_is_refused_before_claude_starts(self) -> None:
        monitor = importlib.import_module("compass_runtime.live_monitor")
        config, root = synthetic_config(self)
        transcript = root / "session.jsonl"
        transcript.write_text("{}\n", encoding="utf-8")
        claude = mock.Mock(side_effect=AssertionError("the monitor started a model"))
        ticks: list[Any] = []

        def board() -> None:
            monitor.begin_window(config, "claude:one", now=NOW)
            ticks.append(
                monitor.tick(
                    config,
                    "claude:one",
                    now=NOW,
                    transcript_path=str(transcript),
                    facts=[
                        {
                            "fact_id": "u1",
                            "type": "user_message",
                            "at": NOW - 60,
                            "reader_words": "Fix the parser.",
                            "source_session": {"harness": "claude", "sid": "one"},
                        }
                    ],
                    intent="Fix the parser.",
                    estimate={"level": "none_or_low"},
                    runner=claude,
                    binary_resolver=lambda _name: str(root / "never-executed-claude"),
                )
            )
            monitor.end(config, "claude:one")

        self.run_board(board)
        claude.assert_not_called()
        self.assertEqual([("refused", "unavailable")], [(t.status, t.reason) for t in ticks])
        permission = importlib.import_module("compass_runtime.lane_permission")
        self.assertEqual(0, permission.monitor_status(config, now=NOW)["used"])

    def test_one_campaign_reservation_lets_exactly_one_claude_process_start(self) -> None:
        config, root = synthetic_config(self)
        binary = str(root / "never-executed-claude")
        started: list[str] = []

        def runner(command: list[str], **_kwargs: Any) -> Any:
            started.append(command[0])
            return SimpleNamespace(returncode=0)

        def prepare() -> None:
            with self.runners.prepare_claude_exec(
                config, runner=runner, binary_resolver=lambda _name: binary
            ) as prepared:
                prepared("local prompt", output_cap_bytes=10)
                with self.assertRaises(self.runners.ClaudePreparationError):
                    prepared("local prompt", output_cap_bytes=10)

        others: list[str] = []

        def another_thread() -> None:
            try:
                prepare()
            except self.runners.ClaudePreparationError as error:
                others.append(error.status)

        def reserved(*_args: Any, **_kwargs: Any) -> tuple[str, str]:
            # The board is threaded: a monitor tick must not start on a press's reservation.
            thread = threading.Thread(target=another_thread)
            thread.start()
            thread.join(timeout=10)
            prepare()
            with self.assertRaises(self.runners.ClaudePreparationError):
                prepare()
            return "", "ok"

        def board() -> None:
            with self.assertRaises(self.runners.ClaudePreparationError):
                prepare()
            self.runners.claude_exec(config, "local prompt", output_cap_bytes=10)
            with self.assertRaises(self.runners.ClaudePreparationError):
                prepare()

        self.claude.side_effect = reserved
        for patcher in (
            mock.patch.object(score_abstention, "PinnedClaude", return_value=lambda _name: binary),
            mock.patch.object(analyze_campaign, "verified_transport_binding"),
            mock.patch.object(analyze_campaign, "runtime_source_digest"),
            mock.patch.object(analyze_campaign, "request_digest"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.run_board(board)
        self.assertEqual([binary], started)
        self.assertEqual(["unavailable"], others)

    def test_a_call_that_fails_before_it_prepares_leaves_nothing_to_start_on(self) -> None:
        config, root = synthetic_config(self)
        binary = str(root / "never-executed-claude")
        claude = mock.Mock(side_effect=AssertionError("a model started on a spent reservation"))
        self.claude.side_effect = ValueError("before it prepares")

        def board() -> None:
            with self.assertRaisesRegex(ValueError, "before it prepares"):
                self.runners.claude_exec(config, "local prompt", output_cap_bytes=10)
            with (
                self.assertRaises(self.runners.ClaudePreparationError),
                self.runners.prepare_claude_exec(
                    config, runner=claude, binary_resolver=lambda _name: binary
                ) as prepared,
            ):
                prepared("local prompt", output_cap_bytes=10)

        for patcher in (
            mock.patch.object(score_abstention, "PinnedClaude", return_value=lambda _name: binary),
            mock.patch.object(analyze_campaign, "verified_transport_binding"),
            mock.patch.object(analyze_campaign, "runtime_source_digest"),
            mock.patch.object(analyze_campaign, "request_digest"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.run_board(board)
        claude.assert_not_called()


class APressUnderTheCampaignReservesOnceAndStartsOnce(unittest.TestCase):
    """The shipped executor, digest and guard under `main`; only the process start is a stub."""

    def setUp(self) -> None:
        score_abstention._runtime()
        self.cli = importlib.import_module("compass_runtime.cli")
        self.runners = importlib.import_module("compass_runtime.model_runners")
        self.supervise = importlib.import_module("compass_runtime.supervise")
        controls = importlib.import_module("compass_runtime.claude_settings")
        self.config, root = synthetic_config(self)
        binary = root / "never-executed-claude"
        binary.write_text("synthetic verified identity, never executable")
        self.verified = score_abstention.VerifiedClaude(
            "synthetic-cli",
            "synthetic-version",
            str(binary),
            "synthetic-signature",
            score_abstention.file_identity(str(binary)),
        )
        self.events: list[str] = []
        self.campaign = mock.Mock()
        self.campaign.request_slot.return_value = "live000"
        self.campaign.reserve.side_effect = lambda *_a, **_k: self.events.append("reserve")

        def start(_command: list[str], **options: Any) -> Any:
            self.events.append(f"start {options['input']}")
            options["stdout"].write(b"local test answer")
            return SimpleNamespace(returncode=0)

        for patcher in (
            mock.patch.object(self.supervise, "run", side_effect=start),
            mock.patch.object(
                controls, "resolve", return_value=controls.Controls(deployment="direct")
            ),
            mock.patch.object(
                score_abstention,
                "verify_claude_binary",
                side_effect=lambda: contextlib.nullcontext(self.verified),
            ),
            mock.patch.object(analyze_campaign, "Campaign", return_value=self.campaign),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def press(self, *arguments: str, analyze: bool = False) -> tuple[str, str]:
        answers: list[tuple[str, str]] = []

        def board(_args: list[str]) -> int:
            answers.append(
                self.runners.claude_exec(
                    self.config, "local prompt", output_cap_bytes=100, analyze=analyze
                )
            )
            # The recording is over with the call, so even its own runner is refused now.
            with (
                self.assertRaises(self.runners.ClaudePreparationError),
                self.runners.prepare_claude_exec(
                    self.config,
                    runner=live_analyze_campaign._record_only,
                    binary_resolver=lambda _name: "/claude",
                ),
            ):
                self.fail("a recording outlived its call")
            return 0

        with mock.patch.object(self.cli, "main", side_effect=board):
            self.assertEqual(0, live_analyze_campaign.main(list(arguments)))
        return answers[0]

    def test_an_ordinary_an_analyze_and_a_retried_press_each_reserve_and_start_once(self) -> None:
        for name, arguments, analyze, slot in (
            ("ordinary", (), False, "live000"),
            ("analyze", (), True, "live000"),
            ("retry", ("--retry-slot", "live007"), True, "live007"),
        ):
            with self.subTest(name):
                self.events.clear()
                self.campaign.reserve.reset_mock()
                self.assertEqual(
                    ("local test answer", "ok"), self.press(*arguments, analyze=analyze)
                )
                self.assertEqual(["reserve", "start local prompt"], self.events)
                self.campaign.reserve.assert_called_once_with(
                    "live", slot, mock.ANY, retry=name == "retry"
                )

    def test_nothing_starts_while_the_campaign_reads_the_command_it_will_reserve(self) -> None:
        shipped = self.runners.claude_exec
        refused: list[str] = []

        def attempt(runner: Any) -> None:
            try:
                with self.runners.prepare_claude_exec(
                    self.config, runner=runner, binary_resolver=lambda _name: "/claude"
                ) as prepared:
                    prepared("unreserved", output_cap_bytes=100)
            except self.runners.ClaudePreparationError as error:
                refused.append(error.status)

        def meddling(config: Any, prompt: str, **options: Any) -> Any:
            if "reserve" not in self.events:
                # This thread with a runner that starts, then another thread with the recorder.
                attempt(self.supervise.run)
                thread = threading.Thread(target=attempt, args=(options["runner"],))
                thread.start()
                thread.join(timeout=10)
            return shipped(config, prompt, **options)

        with mock.patch.object(self.runners, "claude_exec", meddling):
            self.assertEqual(("local test answer", "ok"), self.press())
        self.assertEqual(["unavailable", "unavailable"], refused)
        self.assertEqual(["reserve", "start local prompt"], self.events)


# Every runtime function that starts a process, by what it starts. `codex_exec` and
# `PreparedClaude.__call__` start a model; the campaign server has to meter or refuse both.
MODEL_STARTERS = {
    ("compass_runtime/model_runners.py", "codex_exec"),
    ("compass_runtime/model_runners.py", "PreparedClaude.__call__"),
}
# Git, `ps`, tmux, osascript, the tracker CLIs, this installation's own launcher and the
# credential reader: a new row needs the same answer, that no model starts there.
OTHER_STARTERS = {
    ("compass_runtime/ci_read.py", "_run"),
    ("compass_runtime/daemon_log.py", "_start_log_writer"),
    ("compass_runtime/daemon_start.py", "spawn_detached"),
    ("compass_runtime/focus.py", "_run"),
    ("compass_runtime/focus.py", "run_rooted"),
    ("compass_runtime/git_status.py", "_capture_git_read"),
    ("compass_runtime/git_status.py", "_run_read"),
    ("compass_runtime/git_status.py", "identity.run"),
    ("compass_runtime/git_status.py", "is_ancestor"),
    ("compass_runtime/git_status.py", "probe"),
    ("compass_runtime/interaction_prototype.py", "TmuxAdapter._run"),
    ("compass_runtime/interaction_prototype.py", "TmuxAdapter.start_read_only_stream"),
    ("compass_runtime/model_runners.py", "CheckedRunner.__call__"),
    ("compass_runtime/notifications.py", "notify_mac"),
    ("compass_runtime/plan/tracker_cli.py", "TrackerCLI._capture"),
    ("compass_runtime/process_facts.py", "process_identity"),
    ("compass_runtime/project_context.py", "_run_project_workflow_discovery"),
    ("compass_runtime/quota.py", "_keychain_secret"),
    ("compass_runtime/reading_ci_acquire.py", "_Read.invoke"),
    ("compass_runtime/reading_source_collect.py", "_Collection.probe_git"),
    ("compass_runtime/supervise.py", "_group_running.read"),
    ("compass_runtime/supervise.py", "_spawn"),
    ("compass_runtime/supervise.py", "run"),
    ("compass_runtime/terminal_client.py", "start_daemon"),
    ("compass_runtime/terminal_monitor.py", "spawn"),
}
# A model starter reached only through another name. Holding one of these from before `main`
# swaps it would start a model the campaign never saw.
SWAPPED = ("claude_exec", "codex_exec", "prepare_claude_exec", "PreparedClaude")
# Named like a runner, and they start nothing: command-word readers and one predicate.
NOT_RUNNERS = (
    "_summary_runner",
    "_node_or_gradle_runner",
    "_is_named_runner",
    "_supervised_runner",
)


FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)


def parameter_defaults(function: Any) -> dict[str, ast.expr | None]:
    """Each parameter of `function` with its default, or None where it has none."""
    arguments = function.args
    positional = [*arguments.posonlyargs, *arguments.args]
    padded = [None] * (len(positional) - len(arguments.defaults)) + arguments.defaults
    names = [argument.arg for argument in (*positional, *arguments.kwonlyargs)]
    return dict(zip(names, [*padded, *arguments.kw_defaults], strict=True))


def import_time_nodes(node: ast.AST) -> Iterator[ast.AST]:
    """What runs when the module is imported: everything but function bodies and annotations."""
    if isinstance(node, FUNCTIONS):
        children: list[ast.AST] = [
            value for value in parameter_defaults(node).values() if value is not None
        ]
        children += getattr(node, "decorator_list", [])
    elif isinstance(node, ast.AnnAssign):
        children = [node.value] if node.value is not None else []
    else:
        yield node
        children = list(ast.iter_child_nodes(node))
    for child in children:
        yield from import_time_nodes(child)


def kept_model_starters(source: str, module: str) -> list[str]:
    """The model starters a module holds from import, before `main` swaps them.

    A function that saves one in a global when it runs is not seen.
    """
    reader = security_inventory()
    tree = ast.parse(source)
    imports = reader._imports(tree, module)
    kept = [
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        for alias in node.names
    ]
    kept += [
        reader._name(node, imports).rsplit(".", 1)[-1]
        for node in import_time_nodes(tree)
        if isinstance(node, (ast.Name, ast.Attribute, ast.Call))
    ]
    return [name for name in kept if name in SWAPPED]


def process_starters(source: str, module: str) -> set[str]:
    """The functions that call a process primitive or an injected runner, by qualified name.

    The names are resolved by the security inventory's own reader, so an aliased import of
    `subprocess` or `supervise.run` is still seen. A parameter counts whatever its name when its
    default is a process primitive. One with no such default counts only when its name ends in
    `runner`: `def extra(launch): return launch(["claude"])` is seen by neither inventory.
    """
    reader = security_inventory()
    tree = ast.parse(source)
    imports = reader._imports(tree, module)
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}

    def starts(name: str) -> bool:
        return bool(reader._process(name)) or name == "compass_runtime.supervise.run"

    def injected(node: ast.AST, called: str) -> bool:
        while node in parents:
            node = parents[node]
            if isinstance(node, FUNCTIONS) and called in (defaults := parameter_defaults(node)):
                value = defaults[called]
                return value is not None and starts(reader._name(value, imports))
        return False

    found = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = reader._name(node.func, imports)
        last = name.rsplit(".", 1)[-1]
        if (
            starts(name)
            or (isinstance(node.func, ast.Name) and injected(node, node.func.id))
            or (module.endswith("/supervise.py") and name == "_spawn")
            or (last.endswith("runner") and last not in NOT_RUNNERS)
        ):
            found.add(reader._owner(node, parents))
    return found


class EveryModelStarterIsOneTheCampaignCovers(unittest.TestCase):
    """The list is read from the shipped code, so a new way to start a process turns this red."""

    EVERY_CHANGE = True  # reads every runtime module, so `--study false` keeps it

    def test_every_function_that_starts_a_process_is_accounted_for(self) -> None:
        root = Path(__file__).resolve().parents[2] / "compass/skills/compass"
        found = {
            (module, name)
            for path in sorted((root / "compass_runtime").rglob("*.py"))
            for module in [path.relative_to(root).as_posix()]
            for name in process_starters(path.read_text(encoding="utf-8"), module)
        }
        self.assertEqual(MODEL_STARTERS | OTHER_STARTERS, found)

    def test_no_runtime_module_keeps_a_model_starter_from_import(self) -> None:
        root = Path(__file__).resolve().parents[2] / "compass/skills/compass"
        kept = [
            f"{module}: {name}"
            for path in sorted((root / "compass_runtime").rglob("*.py"))
            for module in [path.relative_to(root).as_posix()]
            for name in kept_model_starters(path.read_text(encoding="utf-8"), module)
        ]
        self.assertEqual([], kept)

    def test_a_starter_is_seen_under_another_parameter_name_or_in_a_module_variable(self) -> None:
        module = "compass_runtime/synthetic.py"
        head = "from compass_runtime import model_runners, supervise\n"
        for parameters in ("executor=supervise.run", "a, *, executor=supervise.run"):
            with self.subTest(parameters):
                source = f"{head}def extra({parameters}):\n    return executor(['claude'])\n"
                self.assertEqual({"extra"}, process_starters(source, module))
        for line in (
            "cached = model_runners.codex_exec",
            "cached: object = getattr(model_runners, 'claude_exec')",
            "TABLE = {'claude': model_runners.prepare_claude_exec}",
            "def extra(call=model_runners.codex_exec): ...",
            "from compass_runtime.model_runners import codex_exec as other",
        ):
            with self.subTest(line):
                self.assertEqual(1, len(kept_model_starters(f"{head}{line}\n", module)))
        late = f"{head}def extra():\n    return model_runners.codex_exec()\n"
        self.assertEqual([], kept_model_starters(late, module))


class LiveInvocationBinding(unittest.TestCase):
    def setUp(self) -> None:
        config, _, _ = score_abstention._runtime()
        self.runners = importlib.import_module("compass_runtime.model_runners")
        assert self.runners.__file__ is not None
        self.source = Path(self.runners.__file__).parent
        controls = importlib.import_module("compass_runtime.claude_settings")
        route = importlib.import_module("compass_runtime.reading_route")
        self.supervise = importlib.import_module("compass_runtime.supervise")
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.config = config.build_runtime_config(
            environ={"HOME": str(self.root)},
            platform_name="darwin",
            os_name="posix",
            launcher_path=self.root / "server.py",
        )
        binary = self.root / "never-executed-claude"
        binary.write_text("synthetic verified identity, never executable")
        self.verified = score_abstention.VerifiedClaude(
            "synthetic-cli",
            "synthetic-version",
            str(binary),
            "synthetic-signature",
            score_abstention.file_identity(str(binary)),
        )
        for patcher in (
            mock.patch.object(route, "destination", return_value=route.VENDORS["claude"]),
            mock.patch.object(
                controls, "resolve", return_value=controls.Controls(deployment="direct")
            ),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def binding(self, *, analyze: bool = False) -> dict[str, Any]:
        return analyze_campaign.verified_transport_binding(
            self.config,
            self.verified,
            self.runners,
            claude_executor=self.runners.claude_exec,
            analyze=analyze,
        )

    def test_default_binding_is_unchanged_and_analyze_binds_its_distinct_controls(self) -> None:
        baseline = analyze_campaign.verified_transport_binding(
            self.config,
            self.verified,
            self.runners,
            claude_executor=self.runners.claude_exec,
        )
        self.assertEqual(baseline, self.binding(analyze=False))
        self.assertEqual(self.runners.claude_reading_provenance(self.config), baseline["reading"])
        self.assertEqual(
            score_abstention.argv_digest("claude", self.config), baseline["argv_digest"]
        )
        changed = self.binding(analyze=True)
        self.assertEqual(
            self.runners.claude_reading_provenance(self.config, analyze=True), changed["reading"]
        )
        self.assertNotEqual(
            baseline["reading"]["envelope_digest"], changed["reading"]["envelope_digest"]
        )
        self.assertNotEqual(baseline["argv_digest"], changed["argv_digest"])

    def test_live_wrapper_binds_and_forwards_each_flag_without_starting_a_process(self) -> None:
        for analyze in (False, True):
            with self.subTest(analyze=analyze):
                invocations: list[tuple[list[str], dict[str, Any]]] = []

                def runner(
                    command: list[str],
                    *,
                    captured: list[tuple[list[str], dict[str, Any]]] = invocations,
                    **kwargs: Any,
                ) -> Any:
                    captured.append((command, kwargs))
                    kwargs["stdout"].write(b"local test answer")
                    return SimpleNamespace(returncode=0)

                def inner(config: Any, prompt: str, **kwargs: Any) -> tuple[str, str]:
                    if kwargs["runner"] is self.supervise.run:
                        kwargs["runner"] = runner
                    return cast(
                        "tuple[str, str]", self.runners.claude_exec(config, prompt, **kwargs)
                    )

                runners = SimpleNamespace(
                    __file__=self.runners.__file__,
                    claude_exec=inner,
                    claude_reading_provenance=self.runners.claude_reading_provenance,
                )
                campaign = mock.Mock()
                campaign.request_slot.return_value = "live000"
                campaign.reserve.return_value = "synthetic-charge"
                with mock.patch.object(analyze_campaign, "Campaign", return_value=campaign):
                    wrapper = live_analyze_campaign.LiveTransport(runners, verified=self.verified)
                runners.claude_exec = wrapper
                expected = analyze_campaign.request_digest(
                    "local prompt",
                    self.binding(analyze=analyze),
                    analyze_campaign.runtime_source_digest(wrapper.source),
                    100,
                )
                self.assertEqual(
                    ("local test answer", "ok"),
                    wrapper(
                        self.config,
                        "local prompt",
                        output_cap_bytes=100,
                        analyze=analyze,
                    ),
                )
                campaign.request_slot.assert_called_once_with("live", expected)
                campaign.reserve.assert_called_once_with("live", "live000", expected, retry=False)
                self.assertEqual(1, len(invocations))
                command, options = invocations[0]
                self.assertEqual("local prompt", options["input"])
                self.assertEqual(analyze, "--settings" in command)
                if analyze:
                    self.assertEqual(
                        '{"switchModelsOnFlag":false}', command[command.index("--settings") + 1]
                    )
                    self.assertEqual("1", options["env"]["DISABLE_COMPACT"])

    def test_an_old_reviewed_request_cannot_charge_the_altered_live_invocation(self) -> None:
        fixture = campaign_cases.CampaignReservations()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        source = analyze_campaign.runtime_source_digest(self.source)
        old_request = analyze_campaign.request_digest("local prompt", self.binding(), source, 100)
        slot = fixture.slots["live"][0]
        fixture.body["requests"]["live"][slot] = old_request
        fixture.activate()
        campaign = fixture.campaign()
        campaign_cases.seed_predecessor(campaign, "replay")
        campaign_cases.seed_predecessor(campaign, "qualification")
        before = fixture.state.read_bytes()
        runners = SimpleNamespace(
            __file__=self.runners.__file__,
            claude_exec=self.runners.claude_exec,
            claude_reading_provenance=self.runners.claude_reading_provenance,
        )
        with mock.patch.object(analyze_campaign, "Campaign", return_value=campaign):
            wrapper = live_analyze_campaign.LiveTransport(runners, verified=self.verified)
        runners.claude_exec = wrapper
        with (
            mock.patch.object(
                self.supervise, "run", side_effect=AssertionError("no process may start")
            ),
            mock.patch.object(campaign, "reserve", wraps=campaign.reserve) as reserve,
            self.assertRaisesRegex(ledger.LedgerError, "next frozen campaign request"),
        ):
            wrapper(self.config, "local prompt", output_cap_bytes=100, analyze=True)
        reserve.assert_not_called()
        self.assertEqual(before, fixture.state.read_bytes())
        changed = analyze_campaign.request_digest(
            "local prompt", self.binding(analyze=True), source, 100
        )
        with self.assertRaises(ledger.LedgerError):
            campaign.reserve("live", slot, changed)
        self.assertEqual(before, fixture.state.read_bytes())
        self.assertEqual(
            [], [call for call in campaign._state()["calls"] if call["lane"] == "live"]
        )
