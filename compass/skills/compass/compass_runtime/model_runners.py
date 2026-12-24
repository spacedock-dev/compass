"""One read-only Codex or Claude answer: private folders and a bounded environment."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, NamedTuple

from . import claude_settings, reading_capacity, rooted_path, supervise
from . import config as runtime_config
from . import io as runtime_io
from .redaction import rows

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping
    from typing import BinaryIO

    from .config import RuntimeConfig


OBSERVER_MODEL = "gpt-5.6-luna"
OBSERVER_MODEL_REASONING_EFFORT = "max"
OBSERVER_MODEL_TIMEOUT_SEC = 60
# A reading's own timeout (DRC-4759); goal summaries keep the 60 above. Measured
# 2026-10-01 on the Codex lane at max effort: five synthetic readings of 3-16 KiB
# took 23.8-81.7 s, two past 60 including a small one, so the time is provider
# variance, not prompt size. 180 is about 2.2x the slowest seen. Applied inside
# the execs rather than passed by the reading models, because `reading.py` is in
# the parser digest `scripts/mark_abstention.py` freezes; a goal summary passes 60.
OBSERVER_READING_TIMEOUT_SEC = 180
# The most a model call's output file may hold before the CLI is killed
# (DRC-4667). Checked every 0.1 s, so the file can pass it by one slice of
# writes. 128 times the reading's read cap, and never near it on purpose: a
# reply past the read cap is salvaged as cut, not failed.
OUTPUT_FILE_LIMIT_BYTES = 1 << 20
_CLAUDE_DIAGNOSTIC_PREFIX_BYTES = 8192
OBSERVER_MODEL_MAX_PROMPT_BYTES = 16_384
# Read-only shell sandboxing still permits reading files. Disable the CLI's
# execution and integration surfaces too; ignoring user config alone leaves
# default-on hooks and plugin discovery available in current Codex builds.
_MODEL_DISABLED_FEATURES = (
    "shell_tool",
    "unified_exec",
    "shell_snapshot",
    "hooks",
    "plugins",
    "apps",
    "multi_agent",
    "multi_agent_v2",
    "browser_use",
    "computer_use",
    "image_generation",
    "skill_search",
    "code_mode",
    "tool_suggest",
)


@dataclass(frozen=True)
class CheckedRunner:
    """One explicit final runner check without hiding the supervised output limits."""

    runner: Any
    before_call: Callable[[], None]
    before_spawn: Callable[[], None] | None = None
    launch: supervise.Launch | None = None

    @classmethod
    def for_launch(cls, runner: Any, call: supervise.Launch) -> CheckedRunner:
        return cls(runner, call.before_spawn, launch=call)

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        supervised = self.runner is supervise.run
        with self.launch.launch() if supervised and self.launch else contextlib.nullcontext():
            self.before_call()
            if supervised and self.before_spawn is not None:
                kwargs["before_spawn"] = self.before_spawn
            if supervised and self.launch:
                kwargs["launch"] = self.launch
            return self.runner(*args, **kwargs)


def _supervised_runner(runner: Any) -> bool:
    return runner is supervise.run or (
        type(runner) is CheckedRunner and runner.runner is supervise.run
    )


def _spawn_hook(
    on_spawn: Callable[[supervise.Group], None] | None, runner: Any, output_path: str
) -> dict[str, Any]:
    # Only what the runner takes, so a runner injected with `subprocess.run`'s
    # signature, as the argv tests do, is still called with keywords it accepts.
    options: dict[str, Any] = {"on_spawn": on_spawn} if on_spawn is not None else {}
    if _supervised_runner(runner):
        options["output_limit"] = (output_path, OUTPUT_FILE_LIMIT_BYTES)
    return options


def rooted(path: str) -> bool:
    """No working directory can reinterpret this path, on any OS: `rooted_path.rooted`."""
    return rooted_path.rooted(path)


def codex_binary(name: str) -> str | None:
    """Where a model CLI is, against the PATH with every unrooted element removed.

    The rule `git_status.executable` applies to `git`, so a relative PATH element cannot supply
    the program a reading starts.
    """
    return rooted_path.which(name)


def codex_refusal(state_dir: Path | None = None) -> tuple[str, str]:
    """Why a Codex call cannot start on this machine now, or "" and the folder to work in.

    Asked by `codex_exec`, by a goal line before its notice, and, before a reading is
    charged, by the reading model's `settings_refusal`, so a refused call spends nothing and is
    published as `settings-refused`, not as a failed call.
    """
    # An unverified CODEX_HOME would choose the account the call signs in as, and the published
    # destination already names nothing for it; nothing is started rather than a silent switch
    # to the default folder's account.
    if os.environ.get("CODEX_HOME") and "CODEX_HOME" not in codex_environment(os.environ):
        return "failed", ""
    # Codex tells the model its working directory, and `--sandbox read-only` still lets it read
    # there, so the call runs in an empty owner-only folder that does not name the account,
    # as a Claude Code reading does (`reading_workdir_root`).
    root = reading_workdir_root(state_dir)
    # Without a runtime folder the root falls back under state, which must exist to be checked.
    # Created only then, so a platform whose root is elsewhere touches nothing here.
    if root is None and state_dir is not None and not state_dir.exists():
        try:
            runtime_io.ensure_owner_dir(str(state_dir), root=str(state_dir))
        except OSError:
            return "failed", ""
        root = reading_workdir_root(state_dir)
    return ("failed", "") if root is None else ("", root)


def _codex_preflight(binary: str | None, state_dir: Path) -> tuple[str, str]:
    """A refusal status, or "" and the folder to work in; a missing binary creates nothing."""
    # Rooted, not `os.path.isabs`: on Windows a driveless root is absolute to `isabs` and
    # still resolves against the current drive.
    if not binary or not rooted(binary):
        return "unavailable", ""
    return codex_refusal(state_dir)


# The suite checks the exact packet at launch. Rewriting it here would break
# the byte ranges and receipts that long readings already computed.
_CHECK_PROMPTS = False


class UnredactedPromptError(AssertionError):
    """A test detected a prompt that must never reach the provider."""


def _check_prompt(prompt: str) -> None:
    if rows.redact_secrets(prompt) != prompt:
        raise UnredactedPromptError("unredacted model prompt")


def codex_exec(
    config: RuntimeConfig,
    prompt: str,
    *,
    output_cap_bytes: int,
    runner: Any = supervise.run,
    binary_resolver: Any = codex_binary,
    on_spawn: Callable[[supervise.Group], None] | None = None,
    timeout: float | None = None,
    before_call: Callable[[], None] | None = None,
) -> tuple[str, str]:
    """One bounded, ephemeral Codex call. Returns the output and a status.

    `unavailable` when no rooted `codex` resolves, `failed` on a non-zero
    exit, a timeout or an OS error, `unstopped` when a killed CLI would not
    exit, `oversized` when it wrote past `OUTPUT_FILE_LIMIT_BYTES` and was
    killed for it, `ok` otherwise. What an EMPTY output means
    is the caller's to decide, because a goal line and a reading disagree
    about it.

    Extracted so a second lane cannot drift from the first one's sandboxing.
    Every flag below is load-bearing and the whole list shipped unpinned:
    `CodexExecArgvTest` is the first thing in the suite to assert any of them,
    and it was written because the extraction made a second caller possible.

    The caller owns the prompt bound and must redact BEFORE it clips. Clipping
    first can cut a recognizable credential into a fragment the scrub misses.
    """
    if _CHECK_PROMPTS:
        _check_prompt(prompt)
    binary = binary_resolver("codex")
    refusal, root = _codex_preflight(binary, config.state_dir)
    if refusal or not binary:
        return "", refusal
    runtime_io.ensure_owner_dir(str(config.state_dir), root=str(config.state_dir))
    output_path = ""
    workdir = ""
    try:
        workdir = tempfile.mkdtemp(prefix=CODEX_WORKDIR_PREFIX, dir=root)
        with tempfile.NamedTemporaryFile(
            prefix="observer-model-",
            suffix=".txt",
            dir=config.state_dir,
            delete=False,
        ) as output:
            output_path = output.name
        command = [
            binary,
            "exec",
            "--ignore-user-config",
            *[
                item
                for feature in _MODEL_DISABLED_FEATURES
                for item in ("--config", f"features.{feature}=false")
            ],
            "--config",
            'web_search="disabled"',
            "--config",
            "project_doc_max_bytes=0",
            "--config",
            "skills.include_instructions=false",
            # Asks for no MCP servers. Measured on codex-cli 0.167.2 with the provider pointed at
            # a closed loopback port: a CODEX_HOME server did not start under
            # `--ignore-user-config`, and this override alone did not stop one, because a `-c`
            # table merges into the loaded one rather than replacing it. So the flag above is
            # what keeps the user's servers out; this one only states the request.
            "--config",
            "mcp_servers={}",
            "--model",
            OBSERVER_MODEL,
            "--config",
            f"model_reasoning_effort={OBSERVER_MODEL_REASONING_EFFORT}",
            "--sandbox",
            "read-only",
            "--skip-git-repo-check",
            "--ephemeral",
            "--ignore-rules",
            "--output-last-message",
            output_path,
            "-",
        ]
        if before_call is not None:
            before_call()
        result = runner(
            command,
            input=prompt,
            cwd=workdir,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=codex_environment(os.environ),
            text=True,
            encoding="utf-8",
            timeout=OBSERVER_READING_TIMEOUT_SEC if timeout is None else timeout,
            check=False,
            **_spawn_hook(on_spawn, runner, output_path),
        )
        if result.returncode != 0:
            return "", "failed"
        return (
            runtime_io.read_prefix_bytes(
                output_path, max_bytes=output_cap_bytes, root=str(config.state_dir)
            )
            .decode("utf-8", "replace")
            .strip()
        ), "ok"
    except supervise.UnstoppedError:
        # Killed and not gone within the bound: said as its own status, since
        # "did not complete" would hide that the CLI may still be running.
        return "", "unstopped"
    except supervise.OversizedError:
        return "", "oversized"
    except (OSError, subprocess.SubprocessError):
        return "", "failed"
    finally:
        # The supervised runner has killed and reaped the CLI's group before any exception
        # reaches here, a timeout's included; `unstopped` is the one case it may outlive this.
        if output_path:
            with contextlib.suppress(OSError):
                os.unlink(output_path)
        if workdir:
            shutil.rmtree(workdir, ignore_errors=True)


# The default is an explicit request, never the CLI's floating alias. Accounts
# may refuse it; the call never retries with another model.
CLAUDE_READING_MODEL = runtime_config.CLAUDE_READING_DEFAULT_MODEL
# Bounded below the CLI's top levels so one reading fit the 60 seconds readings
# then had. Both lanes now share `OBSERVER_READING_TIMEOUT_SEC`; this effort was
# not re-measured against it.
CLAUDE_READING_EFFORT = "high"
# Replaces Claude Code's default system prompt, about 13,000 characters of agent
# instructions on 2.1.283 (owner ruling, DRC-4666, 2026-09-27). The CLI still
# sends its environment block beside it; SECURITY.md lists what that holds. The
# reading prompt on stdin carries the whole task, so this only frames it. One
# line and nothing of this machine, so the argv digest moves with its wording
# and with nothing else. The wording awaits the owner's approval.
CLAUDE_READING_SYSTEM_PROMPT = (
    "You assess a record of an agent's work session against goals a reader wrote. "
    "Use only the text of the user message. Reply with the JSON object it asks for "
    "and nothing else."
)
# Passed as a JSON string, which `claude --help` (2.1.280) documents for
# `--mcp-config` beside files, so no temp file exists to leak or race.
CLAUDE_EMPTY_MCP_CONFIG = '{"mcpServers":{}}'
# The markers of the Claude Code session a daemon may have been started from.
# The 2.1.280 CLI deletes these itself before it spawns a fresh session, so
# inheriting them is what the vendor treats as wrong: they make a reading the
# opener's child and hand it the opener's peer-messaging socket and token.
# Auth and provider variables (`ANTHROPIC_*`, `CLAUDE_CODE_USE_*`) are kept on
# purpose, because they are how the operator chose an endpoint and account.
_CLAUDE_SESSION_MARKERS = frozenset(
    {
        "CLAUDECODE",
        "CLAUDE_PID",
        "CLAUDE_EFFORT",
        "CLAUDE_CODE_ENTRYPOINT",
        "CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS",
    }
)


def _account() -> tuple[str, str]:
    """The account's home and name, from the password database rather than `HOME`."""
    import pwd  # noqa: PLC0415 - POSIX only; the caller never reaches this on Windows

    entry = pwd.getpwuid(os.getuid())
    return entry.pw_dir, entry.pw_name


def _names_the_account(path: str, home: str, name: str) -> bool:
    """Whether a path sits under the account's home or names the account in a component.

    Both tests ignore case (review N1): on a case-insensitive volume
    `/Users/ALICE` is the home, and the CLI names the canonical spelling. So
    "under home" asks the filesystem, `os.path.samefile` on each parent, and
    the name is compared casefolded. A component contains the name for names
    of three characters or more; a shorter name must be a whole component, or
    every path would match.
    """
    real = os.path.realpath(path)
    homes = {os.path.realpath(home), os.path.realpath(os.path.expanduser("~"))}
    folded = os.path.normcase(real).casefold()
    for root in homes:
        prefix = os.path.normcase(root).casefold().rstrip(os.sep)
        if folded == prefix or folded.startswith(prefix + os.sep):
            return True
    walk = real
    while True:
        for root in homes:
            try:
                if os.path.samefile(walk, root):
                    return True
            except OSError:
                continue
        parent = os.path.dirname(walk)
        if parent == walk:
            break
        walk = parent
    parts = [part for part in folded.split(os.sep) if part]
    needle = name.casefold()
    if len(needle) >= 3:
        return any(needle in part for part in parts)
    return needle in parts


# The folders each call is started in, under `reading_workdir_root`.
CLAUDE_WORKDIR_PREFIX: Final = "reading-claude-cwd-"
CODEX_WORKDIR_PREFIX: Final = "reading-codex-cwd-"


def _private_reading_parent(path: str, *, owner_only: bool) -> str | None:
    # Shims search above cwd for executable project configuration. A sticky parent still
    # lets another account plant a new config name, unlike the config-folder identity check.
    if not path or not os.path.isabs(path):
        return None
    real = Path(os.path.realpath(path))
    uid = os.getuid()
    try:
        for folder in (real, *real.parents):
            info = folder.stat()
            if (
                not stat.S_ISDIR(info.st_mode)
                or info.st_uid not in {0, uid}
                or info.st_mode & 0o022
            ):
                return None
        leaf = real.stat()
        if owner_only and (leaf.st_uid != uid or stat.S_IMODE(leaf.st_mode) != 0o700):
            return None
    except OSError:
        return None
    return str(real)


def reading_workdir_root(state_dir: Path | None = None) -> str | None:
    """An unnamed, trusted parent for the empty cwd, or None to refuse.

    Linux shims must never search /tmp's project files. Prefer a private runtime directory,
    then a private child of state, retaining the account-name refusal even for that fallback.
    macOS keeps its private system temp directory, but no shared /tmp fallback. Windows
    retains its profile temp behavior; SECURITY.md owns that disclosure.
    """
    if os.name == "nt":
        return tempfile.gettempdir()
    try:
        home, name = _account()
    except (KeyError, OSError):
        return None
    if not home or os.path.realpath(home) == os.path.abspath(os.sep) or not name:
        return None
    if platform.system() != "Linux":
        candidate = _private_reading_parent(tempfile.gettempdir(), owner_only=True)
        return candidate if candidate and not _names_the_account(candidate, home, name) else None
    candidate = _private_reading_parent(os.environ.get("XDG_RUNTIME_DIR", ""), owner_only=True)
    if candidate and not _names_the_account(candidate, home, name):
        return candidate
    return _state_reading_root(state_dir, home, name)


def _state_reading_root(state_dir: Path | None, home: str, name: str) -> str | None:
    if state_dir is None or _names_the_account(str(state_dir), home, name):
        return None
    # Check state before creating the child folder: ensure_owner_dir alone permits shared ancestors.
    parent = _private_reading_parent(str(state_dir), owner_only=True)
    if parent is None:
        return None
    folder = os.path.join(parent, "reading-workdirs")
    if _names_the_account(folder, home, name):
        return None
    try:
        Path(folder).mkdir(mode=0o700, exist_ok=True)
        if Path(folder).is_symlink():
            return None
    except OSError:
        return None
    return _private_reading_parent(folder, owner_only=True)


# What a model CLI child may inherit from the daemon: an allowlist, because a denylist misses
# whatever a shell adds next (NODE_OPTIONS can preload code into the CLI; OTEL_* exports what it
# records). Kept: the account and locale basics a CLI needs to find its own sign-in (on macOS the
# login keychain is found from HOME and USER), temp folders, proxies and extra CA certificates
# (a proxy carries the call without changing who answers it, owner 2026-09-24, and a TLS-
# inspecting proxy needs its CA), and on Windows the profile and system folders. Not proven
# unneeded, so kept: XDG_* (Linux credential and config folders) and DBUS_SESSION_BUS_ADDRESS
# (a Linux secret service). The Windows names are case-sensitive here, as `os.environ` reports
# them on that platform.
_CHILD_NAMES: Final = frozenset(
    {
        "PATH",
        "HOME",
        "USER",
        "LOGNAME",
        "SHELL",
        "TMPDIR",
        "TMP",
        "TEMP",
        "LANG",
        "LANGUAGE",
        "TZ",
        "TERM",
        "DBUS_SESSION_BUS_ADDRESS",
        "__CF_USER_TEXT_ENCODING",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "NO_PROXY",
        "http_proxy",
        "https_proxy",
        "all_proxy",
        "no_proxy",
        "NODE_EXTRA_CA_CERTS",
        "NODE_USE_SYSTEM_CA",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
        "REQUESTS_CA_BUNDLE",
        "SYSTEMROOT",
        "SystemRoot",
        "SYSTEMDRIVE",
        "WINDIR",
        "COMSPEC",
        "PATHEXT",
        "USERPROFILE",
        "USERNAME",
        "APPDATA",
        "LOCALAPPDATA",
        "PROGRAMDATA",
        "ProgramData",
        "PROGRAMFILES",
        "ProgramFiles",
        # A version manager's home, read by its shim to find the CLI it starts when moved from
        # the default under HOME: Volta's `volta_home`, asdf's data directory and mise's. Read
        # from each tool's source, not measured on a shim here. PATH already decides which
        # program runs, so these choose nothing it does not.
        "VOLTA_HOME",
        "ASDF_DATA_DIR",
        "MISE_DATA_DIR",
    }
)
_CHILD_PREFIXES: Final = ("LC_", "XDG_")
# Claude Code's own: how the operator chose an endpoint and account, which `reading_route`
# reads to name the destination, and the variables that only lower the context window, which
# `claude_settings` reads. `CLAUDE_CODE_*` beyond these is not passed: the session markers,
# telemetry, and shell variables such as `CLAUDE_CODE_SHELL_PREFIX` are among them.
_CLAUDE_PREFIXES: Final = (
    "ANTHROPIC_",
    "CLAUDE_CODE_USE_",
    "AWS_",
    "AZURE_",
    "GOOGLE_",
    "GCLOUD_",
    "CLOUDSDK_",
    "VERTEX_REGION_",
)
_CLAUDE_NAMES: Final = frozenset(
    {
        "CLOUD_ML_REGION",
        "CLAUDE_CODE_OAUTH_TOKEN",
        "CLAUDE_CODE_CUSTOM_OAUTH_URL",
        "CLAUDE_CODE_CLIENT_CERT",
        "CLAUDE_CODE_CLIENT_KEY",
        "CLAUDE_CODE_CLIENT_KEY_PASSPHRASE",
        "CLAUDE_CODE_SKIP_BEDROCK_AUTH",
        "CLAUDE_CODE_SKIP_VERTEX_AUTH",
        "CLAUDE_CODE_SKIP_FOUNDRY_AUTH",
        "CLAUDE_CODE_HTTP_PROXY",
        "CLAUDE_CODE_HTTPS_PROXY",
        "CLAUDE_CODE_PROXY_URL",
        "CLAUDE_CODE_CERT_STORE",
        "CLAUDE_CODE_GIT_BASH_PATH",
        "API_TIMEOUT_MS",
        "GCE_METADATA_HOST",
        "CLAUDE_CODE_DISABLE_1M_CONTEXT",
        "CLAUDE_CODE_AUTO_COMPACT_WINDOW",
        "CLAUDE_CODE_MAX_CONTEXT_TOKENS",
        "CLAUDE_CODE_MAX_OUTPUT_TOKENS",
        "DISABLE_COMPACT",
        "DISABLE_TELEMETRY",
        "DISABLE_ERROR_REPORTING",
        "DISABLE_AUTOUPDATER",
    }
)
# Codex's own: its OpenAI sign-in (`OPENAI_BASE_URL` and `OPENAI_API_BASE` are passed so the
# destination `reading_route` refuses to name for them is the one the child would use) and its
# CA bundle variable.
_CODEX_PREFIXES: Final = ("OPENAI_",)
_CODEX_NAMES: Final = frozenset({"CODEX_CA_CERTIFICATE"})


def _allowlisted(
    environ: Mapping[str, str], names: frozenset[str], prefixes: tuple[str, ...]
) -> dict[str, str]:
    return {
        key: value
        for key, value in environ.items()
        if key in _CHILD_NAMES
        or key in names
        or key.startswith(_CHILD_PREFIXES)
        or key.startswith(prefixes)
    }


def _verified_folder_variable(environ: Mapping[str, str], name: str, env: dict[str, str]) -> None:
    value = environ.get(name, "")
    if value and claude_settings.verified_folder(value):
        env[name] = value


def claude_environment(environ: Mapping[str, str], *, analyze: bool = False) -> dict[str, str]:
    """The reading call's environment: an allowlist of the daemon's.

    Public, as the git probe's environment is, so a test asserts it without spawning
    anything. It stats `CLAUDE_CONFIG_DIR` and is pure otherwise: an unverified folder is not
    passed on, and every lane also refuses before starting the CLI while one is set
    (`claude_settings.documents`), so a reading never runs signed in as another account.
    """
    env = _allowlisted(environ, _CLAUDE_NAMES, _CLAUDE_PREFIXES)
    _verified_folder_variable(environ, "CLAUDE_CONFIG_DIR", env)
    # Measured on 2.1.283 under a no-egress sandbox: without it the CLI looked
    # up six other hosts per call (telemetry, feature flags); with it, none
    # (review, Sent F3). Forced, so an operator's 0 does not turn it back on.
    env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] = "1"
    if analyze:
        env["DISABLE_COMPACT"] = "1"
    return env


def codex_environment(environ: Mapping[str, str]) -> dict[str, str]:
    """The Codex call's environment: the same allowlist, with Codex's own sign-in variables.

    `CODEX_HOME` is passed only when verified; while an unverified one is set, `codex_exec`
    refuses before it starts anything.
    """
    env = _allowlisted(environ, _CODEX_NAMES, _CODEX_PREFIXES)
    _verified_folder_variable(environ, "CODEX_HOME", env)
    return env


# The reason a lane other than Analyze publishes when the settings check refuses it before
# anything is charged: its own token, so the page can say so rather than "unavailable".
SETTINGS_REFUSED: Final = "settings-refused"


def claude_lane_refusal(model: str, *, analyze: bool = False) -> str:
    """The status a Claude lane refuses with before it starts the CLI, or "".

    The one check all five lanes share (Analyze, goal find, unasked checks, summaries and the
    Live monitor): `prepare_claude_exec` runs it for every call, and the models whose lane
    charges before calling (the reading model and the summary model) ask
    it from `available` too, so a refused press is not charged. Analyze refuses on all of
    `claude_settings.resolve`; the others on what moves the call (`claude_settings.lane_refusal`).
    """
    if claude_settings.managed_mcp_present():
        return SETTINGS_REFUSED
    if analyze:
        return "context-config" if claude_settings.resolve(model).refusal else ""
    return "context-config" if claude_settings.lane_refusal(model) else ""


def claude_exec(  # noqa: PLR0913 - summary calls supply their own prompt and timeout
    config: RuntimeConfig,
    prompt: str,
    *,
    output_cap_bytes: int,
    runner: Any = supervise.run,
    binary_resolver: Any = rooted_path.which,
    on_spawn: Callable[[supervise.Group], None] | None = None,
    system_prompt: str = CLAUDE_READING_SYSTEM_PROMPT,
    # None, resolved at the call: a default bound to the constant at import
    # would stop the 180 s limit following the module value.
    timeout: float | None = None,
    on_diagnostic: Callable[[dict[str, Any]], None] | None = None,
    analyze: bool = False,
) -> tuple[str, str]:
    """One bounded, non-persistent Claude Code call. Returns the output and a status.

    The same contract as `codex_exec`: `unavailable` when no absolute `claude`
    resolves, before anything is created or spent; `failed` on a non-zero exit,
    a timeout or an OS error; `ok` otherwise.

    These flags are CLI restrictions, not an OS sandbox. Claude Code has no
    equivalent of Codex `--sandbox read-only`: what stands between the model
    and this machine is `--tools ""` (no built-in tools), `--restricted` (no
    code-running tools, no user/project/local settings), `--safe-mode` (no
    CLAUDE.md, skills, plugins, hooks or MCP servers -- and so none of
    Compass's own hooks, which would otherwise post this call to the board as
    a session), an empty MCP set held strict, and `dontAsk` with nobody to
    answer a permission prompt. The installed CLI still owns authentication,
    caches and its own logs; `--no-session-persistence` keeps the conversation
    off disk and does not govern those. `--bare` is deliberately absent: it
    refuses OAuth sign-in, which is how most operators are signed in.
    `--system-prompt` replaces the default system prompt; the environment
    block the CLI sends beside it is not governed by any flag. Every flag was
    checked against `claude --help` on 2.1.280, and `--system-prompt` on 2.1.283.

    The working directory is a fresh owner-only directory, empty, so even a
    tool the flags failed to remove would find nothing of Compass's there. It
    is rooted by reading_workdir_root, which checks privacy and account anonymity,
    because the CLI still tells the model its working directory, platform, shell,
    OS version and the date.
    """
    try:
        with prepare_claude_exec(
            config,
            runner=runner,
            binary_resolver=binary_resolver,
            on_spawn=on_spawn,
            on_diagnostic=on_diagnostic,
            system_prompt=system_prompt,
            timeout=timeout,
            analyze=analyze,
        ) as prepared:
            return prepared(prompt, output_cap_bytes=output_cap_bytes)
    except ClaudePreparationError as error:
        return "", error.status


class ClaudePreparationError(Exception):
    """A local refusal before a Claude call can be charged or started."""

    def __init__(self, status: str) -> None:
        super().__init__(status)
        self.status = status


class PreparedClaude:
    """A single call whose private files already exist; the context owns cleanup."""

    def __init__(  # noqa: PLR0913 - prepared execution handles and optional diagnostic sink
        self,
        binary: str,
        workdir: str,
        output_path: str,
        output: Any,
        runner: Any,
        on_spawn: Callable[[supervise.Group], None] | None,
        model: str,
        *,
        system_prompt: str = CLAUDE_READING_SYSTEM_PROMPT,
        timeout: float | None = None,
        error_path: str = "",
        error_output: Any = subprocess.DEVNULL,
        on_diagnostic: Callable[[dict[str, Any]], None] | None = None,
        validator: Callable[[str], str] = runtime_config.validate_claude_reading_model,
        effort: str = "",
        analyze: bool = False,
    ) -> None:
        self.binary = binary
        self.workdir = workdir
        self.output_path = output_path
        self.output = output
        self.runner = runner
        self.on_spawn = on_spawn
        self.model = model
        self.system_prompt = system_prompt
        self.timeout = timeout
        self.error_path = error_path
        self.error_output = error_output
        self.on_diagnostic = on_diagnostic
        # The Live monitor's own model rule and effort ride the same envelope; a reading
        # keeps the Sonnet floor and `CLAUDE_READING_EFFORT` by passing neither.
        self.validator = validator
        self.effort = effort
        self.analyze = analyze

    def __call__(self, prompt: str, *, output_cap_bytes: int) -> tuple[str, str]:
        if _CHECK_PROMPTS:
            _check_prompt(prompt)
            _check_prompt(self.system_prompt)
        environment = claude_environment(os.environ, analyze=self.analyze)
        # Re-read immediately before launching. This narrows, but cannot remove,
        # the file-mutation/remote-refresh race inside the external CLI.
        if refusal := claude_lane_refusal(self.model, analyze=self.analyze):
            return "", refusal
        if self.analyze:
            controls = claude_settings.resolve(self.model, environ=environment)
            capacity = reading_capacity.assess(
                prompt,
                system_prompt=self.system_prompt,
                provider="claude",
                model=self.model,
                deployment=controls.deployment,
                window_limits=controls.window_limits,
                configuration_ambiguous=bool(controls.refusal),
            )
            if not capacity.allowed:
                return "", "context-config"
        command = [
            self.binary,
            *_claude_reading_argv(
                self.model,
                system_prompt=self.system_prompt,
                validator=self.validator,
                effort=self.effort,
                analyze=self.analyze,
            ),
        ]
        started = time.monotonic()
        status = "failed"
        returncode: int | None = None
        exception_kind: str | None = None
        try:
            options = _spawn_hook(self.on_spawn, self.runner, self.output_path)
            if _supervised_runner(self.runner) and self.error_path:
                options["output_limits"] = ((self.error_path, OUTPUT_FILE_LIMIT_BYTES),)
            result = self.runner(
                command,
                input=prompt,
                cwd=self.workdir,
                stdout=self.output,
                stderr=self.error_output,
                env=environment,
                text=True,
                encoding="utf-8",
                timeout=OBSERVER_READING_TIMEOUT_SEC if self.timeout is None else self.timeout,
                check=False,
                **options,
            )
            returncode = int(result.returncode)
            self.output.flush()
            if returncode != 0:
                return "", "failed"
            status = "ok"
            return (
                runtime_io.read_prefix_bytes(
                    self.output_path,
                    max_bytes=output_cap_bytes,
                    root=os.path.dirname(self.output_path),
                )
                .decode("utf-8", "replace")
                .strip()
            ), "ok"
        except (OSError, subprocess.SubprocessError) as error:
            status, exception_kind = _claude_exception_category(error)
            return "", status
        finally:
            if self.on_diagnostic is not None:
                self.on_diagnostic(self._diagnostic(started, status, returncode, exception_kind))

    def _diagnostic(
        self, started: float, status: str, returncode: int | None, exception_kind: str | None
    ) -> dict[str, Any]:
        elapsed_ms = max(0, round((time.monotonic() - started) * 1000))
        failure = _ClaudeFailure("none" if status == "ok" else "unknown")
        source = "none"
        if status == "failed" and returncode is not None and returncode != 0:
            with contextlib.suppress(OSError, ValueError):
                self.output.flush()
                self.error_output.flush()
            # One stream supplies every closed detail, so a label and a number never come from
            # two different messages. The first stream with a recognised label wins; only when
            # neither has one does a bare HTTP status name the failure, so stderr's
            # "API Error: 529" cannot hide an overflow Claude Code printed on stdout.
            streams = [
                (_claude_failure_details(path, analyze=self.analyze), candidate)
                for path, candidate in ((self.error_path, "stderr"), (self.output_path, "stdout"))
            ]
            labelled = [entry for entry in streams if entry[0].reason != "unknown"]
            named = labelled or [entry for entry in streams if entry[0].named()]
            if named:
                failure, source = named[0]
        return {
            "schema": 1,
            "status": status,
            "reason": failure.reason,
            "reason_source": source,
            "api_status": failure.api_status,
            "reported_tokens": failure.reported_tokens,
            "reported_limit": failure.reported_limit,
            "returncode": returncode,
            "elapsed_ms": elapsed_ms,
            "exception_kind": exception_kind,
            "diagnostic_prefix_bytes": _CLAUDE_DIAGNOSTIC_PREFIX_BYTES,
        }


def _claude_exception_category(error: BaseException) -> tuple[str, str]:
    for exception, status, category in (
        (supervise.UnstoppedError, "unstopped", "unstopped"),
        (supervise.OversizedError, "oversized", "output-limit"),
        (subprocess.TimeoutExpired, "failed", "timeout"),
        (supervise.ClosedError, "failed", "closed"),
        (OSError, "failed", "os-error"),
    ):
        if isinstance(error, exception):
            return status, category
    return "failed", "subprocess-error"


_CLAUDE_OVERFLOW_CONSTANT = "Prompt is too long"
# The closed numbers a failed call may keep, each read only from the CLI's own fixed template at
# the very start of a stream (docs/captures/claude/cli-failure-shapes-2.1.333-macos): never from
# the provider's message after it, which can repeat words of the request. ASCII digits only, and
# bounded, so nothing but a small count survives.
# "Repeated" is the CLI's own word once its retries run out ("API Error: Repeated 529 Overloaded
# errors.", docs/captures/claude/cli-failure-shapes-2.1.333-macos).
_CLAUDE_API_STATUS = re.compile(r"API Error: (?:Repeated )?([0-9]{3})(?![0-9])")
_CLAUDE_OVERFLOW_COUNTS = re.compile(
    r"Prompt is too long[^\n~]{0,64}~([0-9]{1,9}) tokens \(limit ([0-9]{1,9})\)"
)


class _ClaudeFailure(NamedTuple):
    """What a failed call's stream names, as closed labels and numbers only."""

    reason: str
    api_status: int | None = None
    reported_tokens: int | None = None
    reported_limit: int | None = None

    def named(self) -> bool:
        return (
            self.reason != "unknown"
            or self.api_status is not None
            or self.reported_limit is not None
        )


def _claude_failure_details(path: str, *, analyze: bool = False) -> _ClaudeFailure:
    """The closed details of a bounded CLI error prefix, never its original words."""
    try:
        prefix = runtime_io.read_prefix_bytes(
            path, max_bytes=_CLAUDE_DIAGNOSTIC_PREFIX_BYTES, root=os.path.dirname(path)
        )
    except OSError:
        return _ClaudeFailure("unknown")
    head = prefix.decode("utf-8", "replace").lstrip("\ufeff \t\r\n")
    reason = _claude_failure_reason(prefix, analyze=analyze)
    status = _CLAUDE_API_STATUS.match(head)
    counts = _CLAUDE_OVERFLOW_COUNTS.match(head) if reason == "context-limit" else None
    # A zero figure is no count a press can be sized from: the label stays, the figures go.
    figures = (int(counts[1]), int(counts[2])) if counts else (0, 0)
    kept = all(figures)
    return _ClaudeFailure(
        reason,
        api_status=int(status[1]) if status and 400 <= int(status[1]) <= 599 else None,
        reported_tokens=figures[0] if kept else None,
        reported_limit=figures[1] if kept else None,
    )


def _claude_failure_reason(prefix: bytes, *, analyze: bool = False) -> str:
    """A closed label from a bounded CLI error prefix, never its original words.

    A text match is a hint reported by the CLI, not proof of remote causality.
    Only nonzero exits are inspected: successful model answers are untrusted
    session content and must never turn into a supposed authentication error.
    """
    decoded = prefix.decode("utf-8", "replace")
    lowered = decoded.casefold()
    # The documented input overflow error, as reported by this failed CLI.
    # This is a bounded text hint, not an API receipt or a generation stop reason.
    # https://platform.claude.com/docs/en/build-with-claude/context-windows
    # Claude Code 2.1.333's text mode prints its own fixed constant first, on stdout, and never
    # prints `invalid_request_error`; the capture is
    # docs/captures/claude/cli-failure-shapes-2.1.333-macos. Anchoring at the start keeps a
    # sentence that merely mentions the phrase, or any other 400, out of this label.
    overflow = decoded.lstrip("\ufeff \t\r\n").startswith(_CLAUDE_OVERFLOW_CONSTANT)
    if analyze and (
        overflow or ("invalid_request_error" in lowered and "prompt is too long" in lowered)
    ):
        return "context-limit"
    for reason, fragments in (
        ("login-required", ("not logged in", "please run /login", "please log in")),
        ("authentication-rejected", ("invalid api key", "authentication failed")),
        ("rate-limited", ("rate limit exceeded", "usage limit reached", "quota exceeded")),
        ("model-unavailable", ("unknown model", "model not found", "model unavailable")),
        ("network-error", ("econnrefused", "enotfound", "connection timed out")),
        ("cli-option-error", ("unknown option", "unrecognized option")),
    ):
        if any(fragment in lowered for fragment in fragments):
            return reason
    return "unknown"


def _claude_reading_argv(
    model: str,
    *,
    system_prompt: str = CLAUDE_READING_SYSTEM_PROMPT,
    validator: Callable[[str], str] = runtime_config.validate_claude_reading_model,
    effort: str = "",
    analyze: bool = False,
) -> list[str]:
    return [
        "--print",
        "--safe-mode",
        "--restricted",
        "--tools",
        "",
        "--strict-mcp-config",
        "--mcp-config",
        CLAUDE_EMPTY_MCP_CONFIG,
        "--disable-slash-commands",
        "--no-chrome",
        "--no-session-persistence",
        "--permission-mode",
        "dontAsk",
        "--permission-prompts",
        "none",
        "--output-format",
        "text",
        "--model",
        validator(model),
        "--effort",
        effort or CLAUDE_READING_EFFORT,
        "--system-prompt",
        system_prompt,
        *(["--settings", '{"switchModelsOnFlag":false}'] if analyze else []),
    ]


def claude_reading_provenance(config: RuntimeConfig, *, analyze: bool = False) -> dict[str, Any]:
    """Bind the requested model/envelope, without inventing a remote receipt."""
    argv = _claude_reading_argv(config.claude_reading_model, analyze=analyze)
    envelope: Any = [argv, {"DISABLE_COMPACT": "1"}] if analyze else argv
    return {
        "provider": "claude",
        "selected_model": config.claude_reading_model,
        "resolved_model": None,
        "effort": CLAUDE_READING_EFFORT,
        "model_policy": runtime_config.CLAUDE_READING_MODEL_POLICY,
        "admission_rank": list(
            runtime_config.claude_reading_model_rank(config.claude_reading_model)
        ),
        "envelope_digest": hashlib.sha256(json.dumps(envelope).encode("utf-8")).hexdigest(),
    }


@contextlib.contextmanager
def prepare_claude_exec(  # noqa: PLR0913 (each keyword is one thing its caller names)
    config: RuntimeConfig,
    *,
    runner: Any = supervise.run,
    binary_resolver: Any = rooted_path.which,
    on_spawn: Callable[[supervise.Group], None] | None = None,
    system_prompt: str = CLAUDE_READING_SYSTEM_PROMPT,
    timeout: float | None = None,
    on_diagnostic: Callable[[dict[str, Any]], None] | None = None,
    model: str | None = None,
    validator: Callable[[str], str] = runtime_config.validate_claude_reading_model,
    effort: str = "",
    analyze: bool = False,
) -> Iterator[PreparedClaude]:
    """Prepare the private cwd and output before qualification spends a call.

    The charged seam enters this context before the ledger, so an unknown
    account or unwritable local directory cannot consume the call allowance.
    Normal readings enter the same context through `claude_exec`.
    """
    workdir = ""
    output_path = ""
    descriptor = -1
    output: BinaryIO | None = None
    error_path = ""
    error_descriptor = -1
    error_output: BinaryIO | None = None
    try:
        try:
            selected_model = validator(config.claude_reading_model if model is None else model)
        except ValueError as error:
            raise ClaudePreparationError("unavailable") from error
        if refusal := claude_lane_refusal(selected_model, analyze=analyze):
            raise ClaudePreparationError(refusal)
        try:
            binary = binary_resolver("claude")
            # Rooted, not `os.path.isabs`, which keeps a driveless Windows root at 3.12.
            if not binary or not rooted(binary):
                raise ClaudePreparationError("unavailable")
            # Before the work folder is chosen: without a runtime folder it falls back to a
            # folder under state, and that fallback refuses a state folder that does not exist.
            runtime_io.ensure_owner_dir(str(config.state_dir), root=str(config.state_dir))
            root = reading_workdir_root(config.state_dir)
            if root is None:
                raise ClaudePreparationError("failed")
            workdir = tempfile.mkdtemp(prefix=CLAUDE_WORKDIR_PREFIX, dir=root)
            descriptor, output_path = tempfile.mkstemp(
                prefix=CLAUDE_SCRATCH_PREFIX, suffix=".txt", dir=config.state_dir
            )
            output = os.fdopen(descriptor, "wb")
            if on_diagnostic is not None:
                error_descriptor, error_path = tempfile.mkstemp(
                    prefix=f"{CLAUDE_SCRATCH_PREFIX}error-", suffix=".txt", dir=config.state_dir
                )
                error_output = os.fdopen(error_descriptor, "wb")
        except (KeyError, OSError) as error:
            raise ClaudePreparationError("failed") from error
        yield PreparedClaude(
            binary,
            workdir,
            output_path,
            output,
            runner,
            on_spawn,
            selected_model,
            system_prompt=system_prompt,
            timeout=timeout,
            error_path=error_path,
            error_output=error_output if error_output is not None else subprocess.DEVNULL,
            on_diagnostic=on_diagnostic,
            validator=validator,
            effort=effort,
            analyze=analyze,
        )
    finally:
        # Ownership starts at allocation, before a stream or yielded context
        # exists. Cancellation keeps its exception and cannot strand the cwd.
        try:
            _cleanup_claude_output(error_output, error_descriptor, error_path)
        finally:
            try:
                _cleanup_claude_output(output, descriptor, output_path)
            finally:
                if workdir:
                    shutil.rmtree(workdir, ignore_errors=True)


CLAUDE_SCRATCH_PREFIX = "reading-claude-"


def sweep_claude_scratch(config: RuntimeConfig, *, now: float | None = None) -> int:
    """Remove the reading output and stderr files a hard kill left in `state_dir`.

    `prepare_claude_exec` removes both on every path it runs to the end of; a SIGKILL or a power
    loss runs none, and the stderr file holds the CLI's raw words. Only regular files of this
    prefix older than `reading_scratch_stale_sec` go, so a call in flight in another instance
    sharing the directory keeps its files. Returns how many were removed.
    """
    cutoff = (time.time() if now is None else now) - config.reading_scratch_stale_sec
    removed = 0
    try:
        entries = list(os.scandir(config.state_dir))
    except OSError:
        return 0
    for entry in entries:
        if not (entry.name.startswith(CLAUDE_SCRATCH_PREFIX) and entry.name.endswith(".txt")):
            continue
        try:
            if not entry.is_file(follow_symlinks=False):
                continue
            if entry.stat(follow_symlinks=False).st_mtime >= cutoff:
                continue
            os.unlink(entry.path)
        except OSError:
            continue
        removed += 1
    return removed


def reading_workdir_stale_sec(config: RuntimeConfig) -> float:
    """How old a call folder must be before a start may sweep it: twice the longest call.

    Every lane that makes one is bounded by one of these: a reading, a long reading's map call
    and an Analyze press by `OBSERVER_READING_TIMEOUT_SEC`, a goal line by
    `OBSERVER_MODEL_TIMEOUT_SEC`, a summary by its call timeout and the Live monitor by its own.
    The supervised runner kills and reaps the CLI at that bound before the folder is removed, so
    twice it leaves room for the reap and still keeps another instance's call in flight.
    """
    longest = max(
        OBSERVER_READING_TIMEOUT_SEC,
        OBSERVER_MODEL_TIMEOUT_SEC,
        config.session_summary_call_timeout,
        config.live_monitor_timeout_sec,
    )
    return 2 * float(longest)


def sweep_reading_workdirs(config: RuntimeConfig, *, now: float | None = None) -> int:
    """Remove the empty call folders a hard kill left under `reading_workdir_root`.

    Every call removes its own folder on every path it returns by; a SIGKILL or a power loss runs
    none. The root can hold another instance's calls, so only what a call here makes goes:
    a real directory, not a link, with one of the two prefixes, owned by this account with mode
    0700, older than `reading_workdir_stale_sec`, so a call in flight in another instance keeps
    its folder. `os.rmdir` removes only an empty one and never follows a link. Windows has no
    owner or mode bits to match, so nothing is swept there. Returns how many were removed.
    """
    if os.name == "nt":
        return 0
    root = reading_workdir_root(config.state_dir)
    if root is None:
        return 0
    cutoff = (time.time() if now is None else now) - reading_workdir_stale_sec(config)
    uid = os.getuid()
    removed = 0
    try:
        entries = list(os.scandir(root))
    except OSError:
        return 0
    for entry in entries:
        if not entry.name.startswith((CLAUDE_WORKDIR_PREFIX, CODEX_WORKDIR_PREFIX)):
            continue
        try:
            info = entry.stat(follow_symlinks=False)
            if not (
                stat.S_ISDIR(info.st_mode)
                and info.st_uid == uid
                and stat.S_IMODE(info.st_mode) == 0o700
                and info.st_mtime < cutoff
            ):
                continue
            os.rmdir(entry.path)
        except OSError:
            continue
        removed += 1
    return removed


def _cleanup_claude_output(output: BinaryIO | None, descriptor: int, path: str) -> None:
    try:
        if output is not None:
            output.close()
        elif descriptor >= 0:
            with contextlib.suppress(OSError):
                os.close(descriptor)
    finally:
        if path:
            with contextlib.suppress(OSError):
                os.unlink(path)
