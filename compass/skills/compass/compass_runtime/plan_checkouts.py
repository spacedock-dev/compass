"""Read a checkout's branch and origin from its Git files without running Git."""

from __future__ import annotations

import contextlib
import os
import re
import shlex
import sys
from dataclasses import dataclass, field
from functools import partial
from typing import TYPE_CHECKING

from . import git_config, git_status, held_directories, plan_files, reftable
from .plan_files import _GIT_CONFIG_BYTES

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator


# "ref: refs/heads/" plus a branch name; Git refuses longer names on most file systems anyway.
_GIT_HEAD_BYTES = 256
# How far above a session folder its checkout's root may sit.
_CHECKOUT_DEPTH = 64
_HEADS = b"refs/heads/"
_HEAD_REF = b"ref: " + _HEADS
# A reftable checkout's stack (`reftable.py`): its list names at most `reftable.MAX_TABLES`
# tables. A table holds every ref, so the main worktree's can be large; the cap on one table
# and on the stack keeps a refresh's read bounded, and a larger stack's branch goes unread.
_REFTABLE_LIST_BYTES = 16 * 1024
_REFTABLE_TABLE_BYTES = 4 * 1024 * 1024
_REFTABLE_TOTAL_BYTES = 8 * 1024 * 1024
# Git follows a symbolic ref at most five levels (refs.c `SYMREF_MAXDEPTH`), counting HEAD
# itself: so HEAD and three symbolic branches, with the branch at the end read as the fourth.
# A longer chain is one Git refuses, and this read names no branch for it.
_BRANCH_READS = 4
# Git's whitespace (git-compat-util.h `isspace`), which leaves out the vertical tab and form feed.
_GIT_SPACE = b" \t\n\r"
# A loose ref Git reads as a value, by the repository's object name length: an object name of
# exactly that length, then the end, a NUL or whitespace (refs/files-backend.c).
_LOOSE_OBJECTS = {
    length: re.compile(rb"[0-9a-fA-F]{%d}(?:[\0 \t\n\r].*)?" % (2 * length), re.DOTALL)
    for length in (20, 32)
}
# Git's `packed-refs`, which it reads for a branch with no loose file and stops on when the file
# is unreadable or holds a line it does not expect (refs/packed-backend.c): an optional header
# line starting `# pack-refs with: `, the space included (Git 2.56.1 stops on one without it),
# then `<object name> <ref>` lines of the repository's object name length, each optionally
# followed by one `^<object name>` peel line. Git checks less than this for one lookup; a file
# it might still read leaves the branch unread, never named wrongly.
_PACKED_REFS = {
    length: re.compile(
        rb"(?:# pack-refs with: [^\n]*\n)?"
        rb"(?:[0-9a-fA-F]{%d} [^\x00-\x20\x7f]+\n(?:\^[0-9a-fA-F]{%d}\n)?)*"
        % (2 * length, 2 * length)
    )
    for length in (20, 32)
}
# A `packed-refs` of about 100,000 refs; a larger one leaves the branch unread.
_PACKED_REFS_BYTES = 8 * 1024 * 1024
# Git takes a folder as a checkout when its HEAD is a commit or any `ref: refs/` line, and
# otherwise passes over it to the checkout above (setup.c `validate_headref`).
_GIT_HEAD = re.compile(rb"ref:\s*refs/.*", re.DOTALL)
_DETACHED = re.compile(rb"[0-9a-f]{40}(?:[0-9a-f]{24})?\n?")
_DOTTED_SECTIONS = frozenset({b"remote", b"url"})
# Where Git keeps a remote defined outside the config, in its common directory.
_LEGACY_REMOTES = ("remotes", "branches")
# `\s` takes the vertical tab and form feed that Git keeps in a value, and the NUL excluded here is
# where Git cuts a value short: either one makes the URL something this read does not name.
_PLAIN_URL = re.compile(rb'"?([^\s"#;\\\x00]+)"?')
# What `git check-ref-format` refuses in a branch name. A refused name says the real branch is
# one this read cannot name, while the folder is still that checkout and its origin still names
# its repository. A reftable repository's HEAD file names `.invalid`; its branch is in its tables.
_REFUSED_REF = re.compile(
    r"[\x00-\x20\x7f~^:?*\[\\]|\.\.|@\{|//|^/|/$|\.$|^@$|(?:^|/)\.|\.lock(?:/|$)"
)


@dataclass(frozen=True)
class PlanCheckout:
    """A session checkout's branch and its `origin` host and repository, for the lane join.

    Neither is published, logged or sent (docs/security/work-map.md#plan-session-join), so
    neither shows in a repr. A None branch is a detached HEAD or no checkout: no evidence either
    way.
    `branch_read` False is a checkout whose HEAD names a branch this read cannot see, such as
    a name Git would refuse or a reftable stack it cannot place: its branch might name any
    issue its origin allows. A None origin is
    unknown unless `origin_absent` says the config was read through and names no origin.
    """

    branch: str | None = field(repr=False)
    origin: tuple[str, str] | None = field(default=None, repr=False)
    branch_read: bool = field(default=True, repr=False)
    origin_absent: bool = field(default=False, repr=False)


# A checkout's origin repository and whether it has no origin remote at all: (None, False) is
# an origin this read cannot place.
type _Origin = tuple[tuple[str, str] | None, bool]
_UNKNOWN_ORIGIN: _Origin = (None, False)


def _head_branch(data: bytes) -> tuple[str | None, bool]:
    """The branch HEAD names and whether this read could see it.

    Raises for a HEAD Git would not take, since Git then reads the checkout above instead.
    """
    if _DETACHED.fullmatch(data):
        return None, True
    if not _GIT_HEAD.fullmatch(data):
        raise plan_files.PlanReadError(plan_files.PlanRefusal.UNREADABLE)
    if not data.startswith(_HEAD_REF):
        return None, False
    return _branch_name(data[len(_HEAD_REF) :].removesuffix(b"\n"))


def _branch_name(raw: bytes) -> tuple[str | None, bool]:
    """The branch a name under `refs/heads/` is, or (None, False) for one Git would refuse."""
    try:
        name = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None, False
    if not name or not name.isprintable() or _REFUSED_REF.search(name):
        return None, False
    return name, True


def _reftable_branch(head: reftable.Head | None) -> tuple[str | None, bool]:
    """The branch a reftable stack's HEAD names, under the same rules as a HEAD file's."""
    if head is None:
        return None, False
    if head.target is None:
        return None, True
    if not head.target.startswith(_HEADS):
        return None, False
    return _branch_name(head.target[len(_HEADS) :])


def _ref_storage(config: bytes | None) -> bytes | None:
    """Where Git keeps a repository's refs, from its common config: `files` or `reftable`.

    Git reads `extensions.refStorage` from that one file, includes not followed, and takes it
    only with `core.repositoryformatversion` 1. None is a value Git refuses, a location after
    `://` (the refs are elsewhere), a version Git refuses with it, or a config whose extensions
    Git refuses the whole repository for (`_format_refused`) or that sets a
    `compatObjectFormat`, which some builds of Git refuse, or a config Git's grammar rejects
    (Git dies on it). No config at all is `files`: Git reads that as version -1.
    """
    if config is None:
        return b"files"
    items = git_config.config_items(config)
    # Git dies on a config its grammar rejects ("bad config line"), so it names no branch.
    if items is None:
        return None
    version = _format_version(items)
    # Whether Git takes a second object format depends on how it was built, in a files checkout
    # as in a reftable one, so the branch is unread whichever Git this is.
    if _format_refused(items, version) or _sets_compat_format(items):
        return None
    storage = [
        item.value
        for item in items
        if item.section == b"extensions" and item.subsection is None and item.key == b"refstorage"
    ]
    if not storage:
        return b"files"
    # Git checks each value as it reads it and keeps the last; any explicit one needs format
    # version 1.
    if any(value not in {b"files", b"reftable"} for value in storage) or version != b"1":
        return None
    return storage[-1]


def _sets_compat_format(items: tuple[git_config.ConfigItem, ...]) -> bool:
    return any(
        item.section == b"extensions"
        and item.subsection is None
        and item.key == b"compatobjectformat"
        for item in items
    )


def _format_version(items: tuple[git_config.ConfigItem, ...]) -> bytes | None:
    """The last `core.repositoryformatversion` as written, which is the one Git keeps."""
    version: bytes | None = None
    for item in items:
        if (
            item.section == b"core"
            and item.subsection is None
            and item.key == b"repositoryformatversion"
        ):
            version = item.value
    return version


# The `extensions.<name>` keys Git 2.56 knows (setup.c): the first set at any format version, the
# second, which also checks its value as it reads it, only with version 1.
_V0_EXTENSIONS = frozenset({b"noop", b"preciousobjects", b"partialclone", b"worktreeconfig"})
_V1_EXTENSIONS = frozenset(
    {
        b"noop-v1",
        b"objectformat",
        b"compatobjectformat",
        b"refstorage",
        b"relativeworktrees",
        b"submodulepathconfig",
    }
)
# Keys Git refuses without a value, and the values a plain word may take for each (setup.c,
# hash.c, refs.c). A word in one pair of quotes, or before a comment, is that word to Git; a value
# quoted any other way is not judged here.
_EXTENSION_WORDS: dict[bytes, frozenset[bytes] | None] = {
    b"partialclone": None,
    b"objectformat": frozenset({b"sha1", b"sha256"}),
    b"compatobjectformat": frozenset({b"sha1", b"sha256"}),
    b"refstorage": frozenset({b"files", b"reftable"}),
}
_WORD = re.compile(rb'(?:([A-Za-z0-9_-]*)|"([A-Za-z0-9_-]*)")(?:[ \t]*[#;].*)?')
# Keys Git reads as booleans: a word other than these, in any case, is no number either, so Git
# refuses it (config.c `git_config_bool`). A value starting with a digit is not judged here.
_BOOLEAN_EXTENSIONS = frozenset(
    {b"preciousobjects", b"worktreeconfig", b"relativeworktrees", b"submodulepathconfig"}
)
_NOT_BOOLEAN = re.compile(rb"(?!(?i:true|false|yes|no|on|off)\Z)[A-Za-z][A-Za-z0-9_-]*")
_VERSION_ABOVE_1 = re.compile(rb"[1-9][0-9]+|[2-9]")


def _format_refused(items: tuple[git_config.ConfigItem, ...], version: bytes | None) -> bool:
    """Whether Git certainly refuses the repository for its format version or `extensions`.

    Git refuses a version above 1. It checks every extension as it reads it, so a later valid
    one does not rescue an earlier one: a key it refuses without a value, or a plain word it
    does not take. With format version 1 it also refuses any key it does not know, which
    includes every key under a subsection or a dotted section; with version 0, any key only
    version 1 knows. Only what Git refuses whatever its build is counted, so a config Git takes
    is never refused here: another spelling of the version, or a value quoted any other way than
    one word in one pair of quotes, is left to the callers.
    """
    if version is not None and _VERSION_ABOVE_1.fullmatch(version):
        return True
    for item in items:
        named = item.section == b"extensions" and item.subsection is None
        if item.key is None or not (named or item.section.split(b".")[0] == b"extensions"):
            continue
        key = item.key if named else None
        plain = None if item.value is None else _WORD.fullmatch(item.value)
        word = None if plain is None else plain[1] if plain[1] is not None else plain[2]
        if key in _EXTENSION_WORDS:
            words = _EXTENSION_WORDS[key]
            if item.value is None or (words is not None and word is not None and word not in words):
                return True
        if key in _BOOLEAN_EXTENSIONS and word and _NOT_BOOLEAN.fullmatch(word):
            return True
        if version == b"1" and key not in _V0_EXTENSIONS | _V1_EXTENSIONS:
            return True
        if version == b"0" and key in _V1_EXTENSIONS:
            return True
    return False


# The object name length of each `extensions.objectFormat` value Git takes, by exact name (hash.c).
_OBJECT_HASH_LENS = {b"sha1": 20, b"sha256": 32}


def _object_hash_len(config: bytes | None) -> int | None:
    """The object name length a repository's ref tables must carry, from its common config.

    Git checks every `extensions.objectFormat` as it reads it and keeps the last, SHA-1 without
    one, and refuses a table of another hash. A value Git might refuse, a config this read
    cannot parse, or a `compatObjectFormat`, which some builds of Git refuse, is None.
    """
    items = None if config is None else git_config.config_items(config)
    if items is None:
        return None
    formats: list[bytes | None] = []
    for item in items:
        if item.section != b"extensions" or item.subsection is not None:
            continue
        if item.key == b"compatobjectformat":
            return None
        if item.key == b"objectformat":
            formats.append(item.value)
    if not formats:
        return _OBJECT_HASH_LENS[b"sha1"]
    lengths = [None if value is None else _OBJECT_HASH_LENS.get(value) for value in formats]
    return None if None in lengths else lengths[-1]


def _config_items(data: bytes) -> tuple[git_config.ConfigItem, ...] | None:
    """The config's headers and keys, or None when this read cannot place them with confidence.

    Each of these could name an origin, or rewrite one, where this read does not look: a file
    Git's grammar rejects, an include, a dotted `remote` or `url` section (Git still reads the
    older names), a key on its header's line, and a remote Git refuses to load.
    """
    items = git_config.config_items(data)
    # Dotted include spellings are not includes to Git, so only the ones it follows count here.
    if items is None or git_config.includes_in(items, dotted=False):
        return None
    # Git dies loading any remote with an invalid refspec, so it fetches from none of them.
    if not git_config.remote_config_clear(items):
        return None
    for item in items:
        dotted = b"." in item.section and item.section.split(b".")[0] in _DOTTED_SECTIONS
        if dotted or item.inline:
            return None
    return items


def _names_origin(items: tuple[git_config.ConfigItem, ...]) -> bool:
    return any(
        item.key is None and item.section == b"remote" and item.subsection == b"origin"
        for item in items
    )


def _config_rewrites(items: tuple[git_config.ConfigItem, ...]) -> list[bytes] | None:
    """Every `insteadOf` prefix a config's `[url "<base>"]` sections declare, or None for a value
    not parsed.

    A comment, quoting or missing value this read does not follow could change the prefix.
    `pushInsteadOf` is another key and is not read.
    """
    rewrites: list[bytes] = []
    for item in items:
        if item.section == b"url" and item.subsection is not None and item.key == b"insteadof":
            if item.value is None or (plain := _PLAIN_URL.fullmatch(item.value)) is None:
                return None
            rewrites.append(plain[1])
    return rewrites


def _config_origin(data: bytes, worktree: bytes | None = None) -> _Origin:
    """The host and repository of the one plain `origin` URL, and whether there is no origin.

    The origin is unknown whenever Git might read another: a file this read cannot place (see
    `_config_items`), more or fewer than one plain URL, or an `insteadOf` rewrite in either
    config that covers the URL, since Git then fetches from somewhere else, such as a fork. A
    rewrite in the person's global or system config is not read: the guide records it as an
    accepted limit. Values are read as Git joins them, so a continued `url` or `insteadOf` is
    one value and a continued line that looks like a header is not one.
    """
    items = _config_items(data)
    extra = None if worktree is None else _config_items(worktree)
    if items is None or (worktree is not None and extra is None):
        return _UNKNOWN_ORIGIN
    if extra is not None and _names_origin(extra):
        # A worktree's own config could point origin elsewhere.
        return _UNKNOWN_ORIGIN
    if not _names_origin(items):
        return None, True
    urls = [
        item.value
        for item in items
        if item.section == b"remote" and item.subsection == b"origin" and item.key == b"url"
    ]
    if len(urls) != 1 or urls[0] is None or (plain := _PLAIN_URL.fullmatch(urls[0])) is None:
        return _UNKNOWN_ORIGIN
    for rewrites in (_config_rewrites(config) for config in (items, extra) if config):
        if rewrites is None or any(plain[1].startswith(prefix) for prefix in rewrites):
            return _UNKNOWN_ORIGIN
    return _url_origin(plain[1])


def _url_origin(url: bytes) -> _Origin:
    """The host and repository of a plain URL, or unknown when its bytes are not clean text.

    Text that is not valid UTF-8, or that holds a space or control character of its own, names
    no repository: a replacement character in the name would be one Git never fetched from, and
    `parse_remote` would trim a control byte at either end that Git keeps.
    """
    try:
        text = url.decode("utf-8")
    except UnicodeDecodeError:
        return _UNKNOWN_ORIGIN
    if not text.isprintable():
        return _UNKNOWN_ORIGIN
    # Only the host and repository leave here: the URL can carry a credential.
    host, repository = git_status.parse_remote(text)
    return ((host, repository.lower()), False) if host and repository else _UNKNOWN_ORIGIN


_BARE_REPOSITORY_KEY = "safe.barerepository"
_BARE_REPOSITORY_VALUES = {b"all", b"explicit"}
# config_items has already checked quotes and joined continuations. For these two words,
# quote boundaries can appear anywhere among their letters without changing the value.
_BARE_CONFIG_WORD = re.compile(rb'(?:[ \t\r]|"")*+([A-Za-z"]++)[ \t\r]*(?:[#;].*)?')
_COMMAND_CONFIG_KEY = re.compile(r"[A-Za-z0-9-]+\.(?:.*\.)?[A-Za-z][A-Za-z0-9-]*")
# Git passes -c options to child processes as single-quoted words, escaping ' and !.
_GIT_QUOTED_WORD = r"'[^']*'(?:\\['!]'[^']*')*"
_GIT_CONFIG_PARAMETER = re.compile(
    rf"({_GIT_QUOTED_WORD})(?:(=)({_GIT_QUOTED_WORD})?)?(?:\s+|$)", re.ASCII
)
# Git's numeric booleans use a signed int, C base prefixes and optional binary size suffixes.
_GIT_CONFIG_BOOL_NUMBER = re.compile(
    r"\s*([+-]?)(0x[0-9a-f]+|0[0-7]*|[1-9][0-9]*)([kmg]?)", re.ASCII
)
_GIT_CONFIG_BOOL_UNITS = {"": 1, "k": 1024, "m": 1024**2, "g": 1024**3}


def _skip_system_git_config() -> bool:
    value = os.environ.get("GIT_CONFIG_NOSYSTEM", "")
    if not value.isascii():
        raise ValueError("Invalid GIT_CONFIG_NOSYSTEM")
    value = value.lower()
    if value in {"true", "yes", "on"}:
        return True
    if value in {"false", "no", "off", ""}:
        return False
    match = _GIT_CONFIG_BOOL_NUMBER.fullmatch(value)
    if match is None:
        raise ValueError("Invalid GIT_CONFIG_NOSYSTEM")
    sign, number, unit = match.groups()
    base = 16 if number.startswith("0x") else 8 if number.startswith("0") else 10
    amount = int(sign + number, base) * _GIT_CONFIG_BOOL_UNITS[unit]
    if not -(2**31) <= amount < 2**31:
        raise ValueError("GIT_CONFIG_NOSYSTEM outside Git's integer range")
    return bool(amount)


def _usual_system_git_config() -> str | None:
    executable = git_status.executable(git_status.GIT_STATUS_ARGV[0], os.environ)
    if executable is None:
        return None
    try:
        binary = os.path.realpath(executable, strict=True)
    except OSError:
        return None
    # The canonical binary identifies UsrMerge and both aliases of a Homebrew keg.
    if sys.platform.startswith("linux"):
        return "/etc/gitconfig" if binary == "/usr/bin/git" else None
    if sys.platform == "darwin":
        brew = re.fullmatch(r"(/opt/homebrew|/usr/local)/Cellar/git/[^/]+/bin/git", binary)
        if brew is not None:
            return f"{brew[1]}/etc/gitconfig"
        if binary == "/opt/local/bin/git" and os.path.isfile(
            "/opt/local/libexec/git-core/git-subtree"
        ):
            return "/opt/local/etc/gitconfig"
    return None


def _bare_system_policy(policy: plan_files.PlanPathPolicy) -> tuple[bytes | None, bool]:
    if _skip_system_git_config():
        return None, True
    override = os.environ.get("GIT_CONFIG_SYSTEM")
    if override is not None and sys.platform != "darwin":
        return _bare_config_value(override, policy), True
    default = _usual_system_git_config()
    path = default if override is None else override
    value = None if path is None else _bare_config_value(path, policy)
    # Apple Git can load a toolchain config even when GIT_CONFIG_SYSTEM is overridden.
    return (value, True) if default is not None else (None, False)


def _protected_config_parent(path: str, policy: plan_files.PlanPathPolicy) -> int:
    def check(directory: int | None, name: str, info: os.stat_result) -> None:
        try:
            policy.check(directory, name, info)
        except FileNotFoundError as exc:
            raise plan_files.PlanReadError(plan_files.PlanRefusal.CHANGED) from exc

    # Walk one component at a time so an owned ancestor does not exclude an administrator's
    # directory. The first step retains the platform's verified root aliases.
    first, *parts = path[1:].split("/")
    directory = held_directories._directory_fd(  # noqa: SLF001
        f"/{first}", follow_links=False, directory_check=check, require_owner=False
    )
    try:
        for part in parts:
            child = held_directories._directory_fd(  # noqa: SLF001
                part,
                parent_fd=directory,
                follow_links=False,
                directory_check=check,
                require_owner=False,
            )
            os.close(directory)
            directory = child
    except BaseException:
        os.close(directory)
        raise
    return directory


def _protected_config_items(
    path: str, policy: plan_files.PlanPathPolicy
) -> tuple[git_config.ConfigItem, ...]:
    if path in {"", os.devnull}:
        return ()
    # Git normalizes system overrides differently from global overrides when links meet "..".
    if not path.startswith("/") or {"", ".", ".."}.intersection(path[1:].split("/")):
        raise plan_files.PlanReadError(plan_files.PlanRefusal.UNREADABLE)
    parent, name = os.path.split(path)
    try:
        directory = _protected_config_parent(parent, policy)
    except FileNotFoundError:
        return ()
    try:
        data = plan_files._read_plan_leaf_at(  # noqa: SLF001
            directory, name, _GIT_CONFIG_BYTES, require_owner=False
        )
    finally:
        os.close(directory)
    if data is None:
        return ()
    items = git_config.config_items(data)
    if items is None or git_config.includes_in(items, dotted=False):
        raise plan_files.PlanReadError(plan_files.PlanRefusal.UNREADABLE)
    return items


def _bare_config_value(path: str, policy: plan_files.PlanPathPolicy) -> bytes | None:
    value = None
    for item in _protected_config_items(path, policy):
        if (item.section, item.subsection, item.key) != (b"safe", None, b"barerepository"):
            continue
        word = _BARE_CONFIG_WORD.fullmatch(item.value or b"")
        # A comment marker can end the word only after its quotes have closed.
        if word is None or word[1].count(b'"') % 2:
            raise plan_files.PlanReadError(plan_files.PlanRefusal.UNREADABLE)
        value = word[1].replace(b'"', b"")
        if value not in _BARE_REPOSITORY_VALUES:
            raise plan_files.PlanReadError(plan_files.PlanRefusal.UNREADABLE)
    return value


def _command_config_pairs() -> Iterator[tuple[str, str]]:
    count = os.environ.get("GIT_CONFIG_COUNT") or "0"
    if re.fullmatch(r"\s*[+-]?[0-9]+", count, re.ASCII) is None:
        raise ValueError("Invalid GIT_CONFIG_COUNT")
    size = int(count)
    if not 0 <= size < 2**31:
        raise ValueError("Invalid GIT_CONFIG_COUNT")
    for index in range(size):
        yield os.environ[f"GIT_CONFIG_KEY_{index}"], os.environ[f"GIT_CONFIG_VALUE_{index}"]
    parameters = os.environ.get("GIT_CONFIG_PARAMETERS", "")
    offset = 0
    while offset < len(parameters):
        pair = _GIT_CONFIG_PARAMETER.match(parameters, offset)
        if pair is None:
            raise ValueError("Invalid GIT_CONFIG_PARAMETERS")
        key = shlex.split(pair[1])[0]
        if pair[2] is None:
            key, _, value = key.partition("=")
        else:
            value = "" if pair[3] is None else shlex.split(pair[3])[0]
        yield key, value
        offset = pair.end()


def plan_bare_repository_allowed(policy: plan_files.PlanPathPolicy) -> bool:
    """Whether protected Git configuration lets Work map use a discovered bare checkout."""
    try:
        value, system_known = _bare_system_policy(policy)
        user = os.environ.get("GIT_CONFIG_GLOBAL")
        if user is None:
            home = os.environ.get("HOME")
            xdg_home = os.environ.get("XDG_CONFIG_HOME") or (
                os.path.join(home or "/", ".config") if home is not None else None
            )
            if xdg_home is not None:
                value = _bare_config_value(os.path.join(xdg_home, "git/config"), policy) or value
            if home is not None:
                user = os.path.join(home or "/", ".gitconfig")
        if user is not None:
            value = _bare_config_value(user, policy) or value
        for key, setting in _command_config_pairs():
            lowered = key.lower()
            if (
                _COMMAND_CONFIG_KEY.fullmatch(key) is None
                or lowered == "include.path"
                or (lowered.startswith("includeif.") and lowered.endswith(".path"))
            ):
                return False
            if lowered == _BARE_REPOSITORY_KEY:
                value = os.fsencode(setting)
                if value not in _BARE_REPOSITORY_VALUES:
                    return False
    except (KeyError, OSError, plan_files.PlanReadError, ValueError):
        return False
    # An unknown system location can only be resolved by a setting in a later scope.
    return value == b"all" or (value is None and system_known)


def _checkout_root(start: int, walked: frozenset[tuple[int, int]]) -> tuple[int, bool] | None:
    """Hold the nearest checkout boundary and record whether discovery found a bare layout.

    Each parent must be one the privacy walk to the folder admitted: a folder moved after that
    walk could otherwise climb into a private one.
    """
    current = os.dup(start)
    try:
        for _ in range(_CHECKOUT_DEPTH):
            dotgit = plan_files._present_at(current, ".git")  # noqa: SLF001
            if dotgit or plan_files._bare_layout(current):  # noqa: SLF001
                found, current = current, -1
                return found, not dotgit
            if plan_files._present_at(current, "commondir") and plan_files._present_at(  # noqa: SLF001
                current, "HEAD"
            ):
                # Inside a linked worktree's Git directory, climbing could pick the main HEAD.
                raise plan_files.PlanReadError(plan_files.PlanRefusal.UNREADABLE)
            flags = os.O_RDONLY | (getattr(os, "O_DIRECTORY", 0) or 0) | os.O_NOFOLLOW
            parent = os.open("..", flags, dir_fd=current)
            identity = held_directories._identity(os.fstat(parent))  # noqa: SLF001
            if identity == held_directories._identity(os.fstat(current)):  # noqa: SLF001
                os.close(parent)
                return None
            if identity not in walked:
                os.close(parent)
                raise plan_files.PlanReadError(plan_files.PlanRefusal.CHANGED)
            os.close(current)
            current = parent
        raise plan_files.PlanReadError(plan_files.PlanRefusal.TOO_MANY)
    finally:
        if current != -1:
            os.close(current)


def plan_session_checkout(
    path: str, policy: plan_files.PlanPathPolicy, bare_allowed: Callable[[], bool] | None = None
) -> PlanCheckout | None:
    """The branch a session folder's checkout is on, and for GitHub where its origin points.

    Checks the layout of the common Git directory before reading `HEAD` (a reftable repository's
    stack instead, see `_reftable_stack`), the branch's own ref and the repository's `config`
    files. Looks for an `origin` entry in its `remotes` and `branches` folders without opening
    it. Uses the same guards as a plan source: held directories, the privacy policy on every
    folder walked, no links and a byte cap. The caller runs it only for a folder whose ancestry
    was admitted. None means the checkout could not be read.
    """
    if os.name == "nt" or not os.path.isabs(path):
        return None
    if bare_allowed is None:
        bare_allowed = partial(plan_bare_repository_allowed, policy)
    try:
        return _held_checkout(os.path.realpath(path, strict=True), policy, bare_allowed)
    except (
        plan_files.PlanReadError,
        held_directories.NotOwnedError,
        OSError,
        UnicodeDecodeError,
        ValueError,
    ):
        return None


def _held_checkout(
    real: str, policy: plan_files.PlanPathPolicy, bare_allowed: Callable[[], bool]
) -> PlanCheckout | None:
    walked: set[tuple[int, int]] = set()

    def check(directory: int | None, name: str, info: os.stat_result) -> None:
        policy.check(directory, name, info)
        walked.add(held_directories._identity(info))  # noqa: SLF001

    with contextlib.ExitStack() as held:
        folder = held_directories._directory_fd(  # noqa: SLF001
            real, follow_links=False, directory_check=check, require_owner=False
        )
        held.callback(os.close, folder)
        boundary = _checkout_root(folder, frozenset(walked))
        if boundary is None:
            return PlanCheckout(None)
        root, bare = boundary
        held.callback(os.close, root)
        # With both layouts, Git can fall back to the root if it refuses the .git entry.
        dual_layout = (
            plan_files._present_at(root, ".git") if bare else plan_files._bare_layout(root)  # noqa: SLF001
        )
        # A refused bare boundary cannot pass along evidence from an enclosing checkout.
        if dual_layout or (bare and not bare_allowed()):
            return None
        gitdir = root
        if not bare:
            gitdir = plan_files._plan_git_dir(root, policy, allow_bare=False)  # noqa: SLF001
            held.callback(os.close, gitdir)
        common = plan_files._plan_common_dir(gitdir, policy)  # noqa: SLF001
        held.callback(os.close, common)
        if bare and not os.path.samestat(os.fstat(root), os.fstat(common)):
            # A valid commondir does not prove the markers that stopped discovery are still here.
            _check_checkout_layout(root, policy)
        _check_checkout_layout(common, policy)
        head = plan_files._read_plan_leaf_at(gitdir, "HEAD", _GIT_HEAD_BYTES)  # noqa: SLF001
        if head is None:
            # Git passes over a folder with no HEAD to the checkout above it.
            return None
        branch, read = _head_branch(head)
        if read and branch is None:
            # A detached HEAD file is no evidence, so no config is read for it (SECURITY.md). A
            # reftable repository Git wrote keeps `.invalid` there, never a commit, and Git
            # ignores a HEAD file that holds one: the stack decides. Whether there is a stack is
            # one look for its folder; with one, the branch is one this read cannot place.
            return PlanCheckout(None, branch_read=not plan_files._present_at(gitdir, "reftable"))  # noqa: SLF001
        configs = _checkout_configs(gitdir, common, policy)
        storage = _ref_storage(None if configs is None else configs[0])
        branch, read = _stored_branch(gitdir, common, configs, storage, (branch, read), policy)
        if read and branch is None:
            return PlanCheckout(None)
        origin, absent = _checkout_origin(configs)
        return PlanCheckout(branch, origin, branch_read=read, origin_absent=absent)


def _check_checkout_layout(directory: int, policy: plan_files.PlanPathPolicy) -> None:
    for name in ("objects", "refs"):
        with plan_files.hold_plan_directory(name, policy, parent_fd=directory) as entry:
            # Opening a readable directory does not establish that Git can search it.
            os.stat(".", dir_fd=entry)


def _stored_branch(
    gitdir: int,
    common: int,
    configs: _Configs | None,
    storage: bytes | None,
    from_head_file: tuple[str | None, bool],
    policy: plan_files.PlanPathPolicy,
) -> tuple[str | None, bool]:
    """The branch Git reports for a checkout whose HEAD file did not say it was detached.

    A reftable repository's HEAD is in its stack, and either storage's branch may itself be a
    symbolic ref, which Git follows to the branch at its end.
    """
    if storage == b"reftable":
        hash_len = _object_hash_len(None if configs is None else configs[0])
        if hash_len is None:
            return None, False
        own = _reftable_stack(gitdir, hash_len, policy)
        branch, read = _reftable_branch(None if own is None else own.head())
        if branch is not None:
            same_dir = os.path.samestat(os.fstat(gitdir), os.fstat(common))
            shared = own if same_dir else _reftable_stack(common, hash_len, policy)
            return _reftable_symref_end(branch, shared)
        return branch, read
    if storage is None:
        return None, False
    branch, read = from_head_file
    if branch is None:
        return branch, read
    if configs is None:
        hash_len = None
    elif configs[0] is None:
        # Git takes a repository with no config as SHA-1.
        hash_len = _OBJECT_HASH_LENS[b"sha1"]
    else:
        hash_len = _object_hash_len(configs[0])
    return _loose_symref_end(common, branch, hash_len, policy)


def _symref_branch(target: bytes) -> tuple[str | None, bool]:
    """The branch a symbolic ref's target names, unread for a target outside `refs/heads/`."""
    if not target.startswith(_HEADS):
        return None, False
    return _branch_name(target[len(_HEADS) :])


def _reftable_symref_end(branch: str, stack: reftable.Stack | None) -> tuple[str | None, bool]:
    """The branch Git reports when `branch` is itself a symbolic ref, followed as Git does.

    A branch no table holds, a deleted one or one holding an object is a plain branch: Git
    names it, even before it is born. Past `_BRANCH_READS` reads, or for a stack this read
    cannot place, no branch is named.
    """
    if stack is None:
        return None, False
    name = branch
    for _ in range(_BRANCH_READS):
        found = stack.ref(_HEADS + name.encode())
        if found is None:
            return None, False
        if found.target is None:
            return name, True
        following, read = _symref_branch(found.target)
        if following is None:
            return None, read
        name = following
    return None, False


def _loose_symref_end(
    common: int, branch: str, hash_len: int | None, policy: plan_files.PlanPathPolicy
) -> tuple[str | None, bool]:
    """The branch Git reports when `branch` is itself a loose symbolic ref, followed as Git does.

    A branch with no loose file is a plain one (packed refs hold no symbolic ref, and a branch
    not yet born is named as it is), once `packed-refs` is absent or one Git reads (Git stops
    on one it cannot read, even for a branch it does not hold). A file that is no object name of
    the repository's length (`hash_len`, None when this read cannot tell it) or symbolic ref, one
    that cannot be read, or a chain past `_BRANCH_READS` names no branch. Git trims trailing
    whitespace, takes `ref:` and any whitespace before the target, and stops the target at a NUL.
    Reads go through the same held directories as the HEAD read, in the common directory a linked
    worktree shares.
    """
    value = None if hash_len is None else _LOOSE_OBJECTS.get(hash_len)
    try:
        name = branch
        for _ in range(_BRANCH_READS):
            data = _loose_ref(common, name, policy)
            if data is None:
                return (name, True) if _packed_refs_readable(common, hash_len) else (None, False)
            if value is not None and value.fullmatch(data):
                return name, True
            trimmed = data.rstrip(_GIT_SPACE)
            if not trimmed.startswith(b"ref:"):
                return None, False
            target = trimmed[len(b"ref:") :].lstrip(_GIT_SPACE).partition(b"\0")[0]
            following, read = _symref_branch(target)
            if following is None:
                return None, read
            name = following
    except (plan_files.PlanReadError, held_directories.NotOwnedError, OSError):
        return None, False
    return None, False


def _packed_refs_readable(common: int, hash_len: int | None) -> bool:
    """Whether the common directory's `packed-refs` is absent or one Git reads (`_PACKED_REFS`).

    With the repository's object name length unknown (`hash_len` None), a file that exists is
    not: Git stops on a record of the other length, and either length parses here. A link, a
    special file, a folder or a file over `_PACKED_REFS_BYTES` raises, as a loose ref does.
    """
    data = plan_files._read_plan_leaf_at(common, "packed-refs", _PACKED_REFS_BYTES)  # noqa: SLF001
    if data is None:
        return True
    pattern = None if hash_len is None else _PACKED_REFS.get(hash_len)
    return pattern is not None and pattern.fullmatch(data) is not None


def _loose_ref(common: int, branch: str, policy: plan_files.PlanPathPolicy) -> bytes | None:
    """A branch's loose ref file under a held common directory, or None when it has none."""
    parts = ["refs", "heads", *branch.split("/")]
    folders, leaf = parts[:-1], parts[-1]
    with contextlib.ExitStack() as held:
        directory = common
        for name in folders:
            child = plan_files._plan_subdirectory(directory, name, policy)  # noqa: SLF001
            if child is None:
                return None
            held.callback(os.close, child)
            directory = child
        try:
            return plan_files._read_plan_leaf_at(directory, leaf, _GIT_HEAD_BYTES)  # noqa: SLF001
        except plan_files.PlanReadError as exc:
            if exc.reason != plan_files.PlanRefusal.NOT_REGULAR:
                raise
            # Git falls back to packed refs (or names an unborn branch) for a directory leaf.
            # Apply the same privacy walk as for a directory in the middle of the ref name.
            child = plan_files._plan_subdirectory(directory, leaf, policy)  # noqa: SLF001
            if child is None:
                raise plan_files.PlanReadError(plan_files.PlanRefusal.CHANGED) from None
            os.close(child)
            return None


# What a read holds for reuse: the stacks it used last, up to two of the largest stack read. A
# reply's checkouts come mostly from one or two repositories, and a linked worktree's own stack,
# which holds little more than its HEAD, is small.
_REFTABLE_KEPT_BYTES = 2 * _REFTABLE_TOTAL_BYTES
_REFTABLE_STACKS_KEPT = 64


def _reftable_stack(
    gitdir: int, hash_len: int, policy: plan_files.PlanPathPolicy
) -> reftable.Stack | None:
    """A Git directory's own reftable stack, or None if unread.

    A linked worktree keeps its HEAD in its own Git directory's stack, the main worktree in the
    common one, so either way it is `<gitdir>/reftable`. Each file goes through the same guards
    as the HEAD read, with a cap per table and on the stack; a link, a refused folder or a name
    that could leave the folder is None. The stack is kept for the rest of this read (one Plan
    reply), by the folder, its `tables.list` and every table's identity, size and times: Git
    writes a new table rather than change one.

    Git compacts a stack by writing a new table and list, then deleting the tables it replaced,
    so a table the list names can be gone by the time it is opened. Git then reloads the list and
    tries again. This reads the list again once, whether or not it changed: a second miss leaves
    the stack unread, as does a table that stays missing.
    """
    try:
        folder = plan_files._plan_subdirectory(gitdir, "reftable", policy)  # noqa: SLF001
        if folder is None:
            return None
        try:
            for _ in range(_REFTABLE_OPENS):
                stack, gone = _open_reftable_stack(folder, hash_len, policy)
                if not gone:
                    return stack
            return None
        finally:
            os.close(folder)
    except (plan_files.PlanReadError, held_directories.NotOwnedError, OSError):
        return None


# A stack is listed and opened twice at most: once, and once more if compaction removed a table
# between listing it and opening it (Git's reload).
_REFTABLE_OPENS = 2


def _open_reftable_stack(
    folder: int, hash_len: int, policy: plan_files.PlanPathPolicy
) -> tuple[reftable.Stack | None, bool]:
    """One listing and opening of a held reftable folder: the stack or None, and whether Git was
    writing the stack under it, the one outcome that listing again can change.

    That is a listed table absent, a file replaced between its check and its open, or one
    rewritten while it was read. A link, a cap, a damaged stack or a refused folder is not.
    """
    try:
        return _read_reftable_stack(folder, hash_len, policy)
    except FileNotFoundError:
        return None, True
    except plan_files.PlanReadError as exc:
        if exc.reason is plan_files.PlanRefusal.CHANGED:
            return None, True
        raise


def _read_reftable_stack(
    folder: int, hash_len: int, policy: plan_files.PlanPathPolicy
) -> tuple[reftable.Stack | None, bool]:
    listing = plan_files._read_plan_leaf_at(folder, "tables.list", _REFTABLE_LIST_BYTES)  # noqa: SLF001
    names = None if listing is None else reftable.table_names(listing)
    if names is None:
        return None, False
    identities = _table_identities(folder, names)
    key = (held_directories._identity(os.fstat(folder)), listing, hash_len, identities)  # noqa: SLF001
    kept = policy.reftable_stacks
    if key in kept:
        # The most recently used goes last, and is let go last.
        kept[key] = kept.pop(key)
        return kept[key][0], False
    tables: list[bytes] = []
    for name in names:
        data = plan_files._read_plan_leaf_at(folder, name, _REFTABLE_TABLE_BYTES)  # noqa: SLF001
        if data is None:
            return None, True
        if sum(map(len, tables)) + len(data) > _REFTABLE_TOTAL_BYTES:
            return None, False
        tables.append(data)
    size = sum(map(len, tables))
    while kept and (
        len(kept) >= _REFTABLE_STACKS_KEPT
        or sum(held for _, held in kept.values()) + size > _REFTABLE_KEPT_BYTES
    ):
        del kept[next(iter(kept))]
    stack = reftable.Stack.read(tables, hash_len)
    kept[key] = (stack, size)
    return stack, False


def _table_identities(folder: int, names: tuple[str, ...]) -> tuple[tuple[int, ...], ...]:
    """Each table's identity, size and times, looked at without following a link."""
    identities = []
    for name in names:
        info = os.stat(name, dir_fd=folder, follow_symlinks=False)
        identities.append(
            (
                info.st_dev,
                info.st_ino,
                info.st_mode,
                info.st_size,
                info.st_mtime_ns,
                info.st_ctime_ns,
            )
        )
    return tuple(identities)


def _legacy_remote(common: int, folder: str, policy: plan_files.PlanPathPolicy) -> bool:
    """Whether a `remotes` or `branches` folder holds an `origin` entry, which Git still reads.

    The entry is only looked for, never read. The folder is held like every other one walked, so
    a link or anything but a plain folder raises rather than being followed.
    """
    directory = plan_files._plan_subdirectory(common, folder, policy)  # noqa: SLF001
    if directory is None:
        return False
    try:
        return plan_files._present_at(directory, "origin")  # noqa: SLF001
    finally:
        os.close(directory)


# The common config, the worktree's own config, and whether a legacy remote file names origin.
type _Configs = tuple[bytes | None, bytes | None, bool]


def _checkout_configs(
    gitdir: int, common: int, policy: plan_files.PlanPathPolicy
) -> _Configs | None:
    """A checkout's config files, or None when they could not be read."""
    try:
        config = plan_files._read_plan_leaf_at(common, "config", _GIT_CONFIG_BYTES)  # noqa: SLF001
        worktree = plan_files._read_plan_leaf_at(gitdir, "config.worktree", _GIT_CONFIG_BYTES)  # noqa: SLF001
        legacy = any(_legacy_remote(common, folder, policy) for folder in _LEGACY_REMOTES)
    except (plan_files.PlanReadError, held_directories.NotOwnedError, OSError):
        return None
    return config, worktree, legacy


def _checkout_origin(configs: _Configs | None) -> _Origin:
    # An unreadable config leaves the branch readable: a Linear key needs no repository.
    if configs is None or configs[0] is None or configs[2]:
        # A remote kept in a legacy file is as unknown here as one the config could not place.
        return _UNKNOWN_ORIGIN
    return _config_origin(configs[0], configs[1])
