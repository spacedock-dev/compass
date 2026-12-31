"""Tracker links, branch evidence and the guarded checkout read behind the lane session join."""

from __future__ import annotations

import contextlib
import errno
import functools
import json
import os
import random
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import zlib
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, NamedTuple
from unittest import mock

from compass_runtime import (
    cli,
    ends,
    events,
    git_config,
    held_directories,
    plan_checkouts,
    plan_files,
    reftable,
    state,
    store_coverage,
)
from compass_runtime import io as runtime_io
from compass_runtime import sessions as runtime_sessions
from compass_runtime import snapshot as runtime_snapshot
from compass_runtime.collectors import goose, opencode, pi
from compass_runtime.plan import links, model, session_join, settings, sources, tracker_refresh

from .support import make_config
from .test_history import seed_claude_transcript, stub_application
from .test_plan_publish import EndsSource, request, session_reference_keys
from .test_project_script_checks import GIT, git

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from compass_runtime.aggregate import Application
    from compass_runtime.config import RuntimeConfig
    from compass_runtime.harness_registry import Collector, HarnessSpec
    from compass_runtime.state import RuntimeState

CREDENTIAL = "ghp_" + "Q" * 36


class PublishedLinkTest(unittest.TestCase):
    def test_validated_addresses_publish_as_https_on_the_provider_host(self) -> None:
        for address, expected in (
            (
                links.github_repository("paper-kite/atlas", "milestone", 7),
                "https://github.com/paper-kite/atlas/milestone/7",
            ),
            (
                links.github_repository("paper-kite/atlas", "issues", 18),
                "https://github.com/paper-kite/atlas/issues/18",
            ),
            (
                links.github_project("paper-kite", "orgs", 12),
                "https://github.com/orgs/paper-kite/projects/12",
            ),
            (
                links.github_project("paper-kite", "users", 12),
                "https://github.com/users/paper-kite/projects/12",
            ),
            (
                links.linear_project("lantern-fieldwork", "de70ba5e12e9"),
                "https://linear.app/lantern-fieldwork/project/de70ba5e12e9",
            ),
            (
                links.issue_address(model.IssueRef("linear", "lantern-fieldwork", "LANT-51")),
                "https://linear.app/lantern-fieldwork/issue/LANT-51",
            ),
            (
                links.issue_address(model.IssueRef("github", "other-harbor/signal", "81")),
                "https://github.com/other-harbor/signal/issues/81",
            ),
        ):
            with self.subTest(expected=expected):
                self.assertEqual(expected, links.published(address, None))

    def test_any_part_outside_the_host_rule_publishes_no_link(self) -> None:
        for address in (
            model.Address("github.com.evil.invalid", ("a", "b"), ()),
            model.Address("gitlab.com", ("a", "b"), ()),
            model.Address("GitHub.com", ("a", "b"), ()),
            model.Address("github.com", (), ()),
            model.Address("github.com", ("a", ".."), ()),
            model.Address("github.com", ("a", "..."), ()),
            model.Address("github.com", ("a", ""), ()),
            model.Address("github.com", ("a/b", "c"), ()),
            model.Address("github.com", ("user@evil", "c"), ()),
            model.Address("github.com", ("a:80", "c"), ()),
            model.Address("github.com", ("a\\b", "c"), ()),
            model.Address("github.com", ("a?x=1", "c"), ()),
            model.Address("github.com", ("a#x", "c"), ()),
            model.Address("github.com", ("-a", "c"), ()),
            model.Address("github.com", ("a b", "c"), ()),
            model.Address("github.com", ("ä", "c"), ()),
            None,
        ):
            with self.subTest(address=address):
                self.assertIsNone(links.published(address, None))

    def test_a_credential_shaped_part_publishes_no_link(self) -> None:
        address = links.github_repository(f"paper-kite/{CREDENTIAL}", "issues", 1)
        self.assertIsNone(links.published(address, None))

    def test_a_privacy_marker_on_owner_repository_or_workspace_drops_the_link(self) -> None:
        marker = sources.Privacy((sources.Marker("sealed", "token"),), ()).marked
        for address in (
            links.github_repository("sealed-org/atlas", "issues", 1),
            links.github_repository("paper-kite/sealed", "milestone", 1),
            links.github_project("sealed", "orgs", 3),
            links.linear_project("sealed-team", "de70ba5e12e9"),
            links.issue_address(model.IssueRef("linear", "sealed", "ORC-3")),
        ):
            with self.subTest(address=address):
                self.assertIsNone(links.published(address, marker))
        kept = links.github_repository("paper-kite/atlas", "issues", 1)
        self.assertEqual(
            "https://github.com/paper-kite/atlas/issues/1", links.published(kept, marker)
        )

    def test_a_person_who_marks_owner_slash_repository_sees_its_links_as_plain_text(self) -> None:
        marked = sources.Privacy((sources.Marker("paper-kite/atlas", "component"),), ()).marked
        for address in (
            links.github_repository("paper-kite/atlas", "issues", 1),
            links.github_repository("Paper-Kite/Atlas", "milestone", 7),
            links.issue_address(model.IssueRef("github", "paper-kite/atlas", "1180")),
        ):
            with self.subTest(address=address):
                self.assertIsNone(links.published(address, marked))
        for address in (
            links.github_repository("paper-kite/chart", "issues", 1),
            links.github_repository("other-harbor/atlas", "issues", 1),
            links.github_repository("my-paper-kite/atlas", "issues", 1),
            # A repository marker does not hide the owner's projects; the owner's name does.
            links.github_project("paper-kite", "orgs", 3),
            links.linear_project("paper-kite", "de70ba5e12e9"),
        ):
            with self.subTest(address=address):
                self.assertIsNotNone(links.published(address, marked))

    def test_a_person_s_single_name_markers_hide_exactly_what_they_hid_before(self) -> None:
        repositories = (
            "paper-kite/atlas",
            "Paper-Kite/Atlas",
            "other-harbor/signal",
            "my-org/atlas",
            "org/atlas.docs",
            "a/b",
        )
        values = (
            "atlas",
            "paper",
            "kite",
            "paper-kite",
            "org",
            "a",
            "b",
            "e-a",
            "kite atlas",
            "docs",
            "signal",
            "atlas.docs",
        )
        for value in values:
            for mode in ("component", "token", "substring"):
                marked = sources.Privacy((sources.Marker(value, mode),), ()).marked
                for repo in repositories:
                    with self.subTest(value=value, mode=mode, repo=repo):
                        # What the owner and repository names alone decided before.
                        before = any(marked(part) for part in repo.split("/"))
                        address = links.github_repository(repo, "issues", 1)
                        self.assertEqual(before, links.published(address, marked) is None)

    def test_a_person_s_slash_marker_in_token_or_substring_mode_can_hide_more(self) -> None:
        # Documented over-match: a token or substring marker reads across the owner's words.
        mine = links.github_repository("my-org/atlas", "issues", 1)
        for marker, hidden in (
            (sources.Marker("org/atlas", "component"), False),
            (sources.Marker("org/atlas", "token"), True),
            (sources.Marker("org/at", "substring"), True),
        ):
            with self.subTest(marker=marker):
                marked = sources.Privacy((marker,), ()).marked
                self.assertEqual(hidden, links.published(mine, marked) is None)


class BranchEvidenceTest(unittest.TestCase):
    def test_github_numbers_count_only_where_a_branch_names_an_issue(self) -> None:
        for branch, numbers in (
            ("1180-foo", {1180}),
            ("jared/1180-x", {1180}),
            ("issue-1180", {1180}),
            ("issues/1180", {1180}),
            ("gh-1180", {1180}),
            ("GH_1180_plan", {1180}),
            ("#1180", {1180}),
            ("fix/#1180-links", {1180}),
            ("1180", {1180}),
            ("fix-1180", set()),
            ("drc-1180", set()),
            ("2026-12-01-x", set()),
            ("release/1.2", set()),
            ("v1.2.3", set()),
            ("issue-2026-12-01", set()),
            ("0123-foo", set()),
            ("main", set()),
            ("feature/drc-5675-plan", set()),
            ("x#1180", set()),
        ):
            with self.subTest(branch=branch):
                self.assertEqual(numbers, session_join.issue_keys(branch)[1])

    def test_linear_keys_are_tokens_read_without_case(self) -> None:
        for branch, keys in (
            ("feature/drc-5675-plan", {"drc-5675"}),
            ("DRC-5675", {"drc-5675"}),
            ("jared/orc-3-and-orc-4", {"orc-3", "orc-4"}),
            ("orc-30", {"orc-30"}),
            ("xorc3-3", {"xorc3-3"}),
            ("DRC-5675-Fix", {"drc-5675"}),
            ("feature/orc-3-map-plots", {"orc-3"}),
            ("orc-3_notes", {"orc-3"}),
            ("drc-5675abc", set()),
            ("feature/orc-3x", set()),
            ("1180-foo", set()),
            ("orc-03", set()),
            ("toolongteamkey-3", set()),
            ("main", set()),
        ):
            with self.subTest(branch=branch):
                self.assertEqual(keys, session_join.issue_keys(branch)[0])

    def test_a_person_on_a_version_branch_is_linked_to_no_issue(self) -> None:
        # A number or key followed by `.` is a version: `release/2.x`, `py-3.12`.
        for branch in (
            "release/2.x",
            "3.0-rc",
            "issues/12.1",
            "gh-4.2-fix",
            "py-3.12",
            "node-18.2",
            "feature/orc-3.x",
            "1180.-x",
            "orc-3.-x",
        ):
            with self.subTest(branch=branch):
                self.assertEqual((set(), set()), session_join.issue_keys(branch))
        for branch, keys, numbers in (
            ("1180_x", set(), {1180}),
            ("1180-x", set(), {1180}),
            ("orc-3_x", {"orc-3"}, set()),
            ("orc-3-x", {"orc-3"}, set()),
            ("issues/1180_notes", set(), {1180}),
        ):
            with self.subTest(branch=branch):
                self.assertEqual((keys, numbers), session_join.issue_keys(branch))

    def test_a_person_whose_branch_adds_a_word_after_a_dot_is_still_on_that_issue(self) -> None:
        # A `.` marks a version unless a word other than a lone `x` follows it.
        for branch, keys, numbers in (
            ("jared/orc-3.wip", {"orc-3"}, set()),
            ("drc-12.fix", {"drc-12"}, set()),
            ("eng-12.final", {"eng-12"}, set()),
            ("1180.fix-typo", set(), {1180}),
            ("1180.links-cleanup", set(), {1180}),
            ("orc-3.1", set(), set()),
            ("node-18.x", set(), set()),
            ("orc-3.x-port", set(), set()),
            ("1180.x", set(), set()),
            ("#2.x", set(), set()),
            ("fix-#12.1", set(), set()),
            ("release/#2.x", set(), set()),
        ):
            with self.subTest(branch=branch):
                self.assertEqual((keys, numbers), session_join.issue_keys(branch))

    def test_a_person_on_a_year_or_category_branch_is_read_as_naming_that_number(self) -> None:
        # The guide's accepted limit: no shape tells these from `1180-links`.
        for branch, keys, numbers in (
            ("2024-cleanup", set(), {2024}),
            ("deps/3-bump", set(), {3}),
            ("py-312", {"py-312"}, set()),
            ("node-18", {"node-18"}, set()),
        ):
            with self.subTest(branch=branch):
                self.assertEqual((keys, numbers), session_join.issue_keys(branch))

    def test_a_branch_names_a_lane_only_on_its_own_terms(self) -> None:
        lanes = {
            "gh": model.IssueRef("github", "paper-kite/atlas", "1180"),
            "other": model.IssueRef("github", "other-harbor/signal", "1180"),
            "orc3": model.IssueRef("linear", "orchard-labs", "ORC-3"),
            "orc4": model.IssueRef("linear", "orchard-labs", "ORC-4"),
        }
        atlas = ("github.com", "paper-kite/atlas")

        def named(branch: str, origin: tuple[str, str] | None) -> set[str]:
            return session_join.named_lanes(plan_checkouts.PlanCheckout(branch, origin), lanes)

        self.assertEqual({"gh"}, named("1180-links", atlas))
        # A number from another repository's checkout is not this lane's issue.
        self.assertEqual(set(), named("1180-links", ("github.com", "someone/else")))
        self.assertEqual(set(), named("1180-links", ("gitlab.com", "paper-kite/atlas")))
        self.assertEqual(set(), named("1180-links", None))
        self.assertEqual({"orc3"}, named("ORC-3-catalogue", None))
        self.assertEqual({"orc3", "orc4"}, named("orc-3-orc-4", None))
        self.assertEqual(set(), named("main", atlas))


@functools.cache
def reftable_supported() -> bool:
    """Whether this Git can make a reftable repository (`--ref-format` arrived in Git 2.45)."""
    with tempfile.TemporaryDirectory() as scratch:
        made = subprocess.run(
            [GIT or "git", "init", "-q", "--ref-format=reftable", scratch],
            capture_output=True,
            check=False,
            env={**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull},
        )
    return made.returncode == 0


def require_reftable(test: unittest.TestCase) -> None:
    if not reftable_supported():
        test.skipTest("This Git cannot make a reftable repository")


def keep_tables(test: unittest.TestCase) -> None:
    """Stop Git compacting the stack after each write, so a test sees several tables.

    Git reads only this variable for it (refs/reftable-backend.c); `reftable.autoCompaction`
    left its geometric compaction running.
    """
    patcher = mock.patch.dict(os.environ, {"GIT_TEST_REFTABLE_AUTOCOMPACTION": "false"})
    patcher.start()
    test.addCleanup(patcher.stop)


@functools.cache
def git_version() -> str:
    """This Git's version, for the failure message of a test held to what Git writes or reads.

    A runner image's Git can change how it lays out a table, or what config it takes, with no
    change here, and a failure should say which Git it ran against.
    """
    return subprocess.run(
        [GIT or "git", "--version"], capture_output=True, text=True, check=False
    ).stdout.strip()


def git_quiet(root: Path, *args: str) -> str:
    return subprocess.run(
        [GIT or "git", *args],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
        env={**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull},
    ).stdout.strip()


@unittest.skipIf(GIT is None or os.name == "nt", "Needs Git and POSIX directory descriptors")
class SessionCheckoutTest(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory(dir="/tmp" if sys.platform == "darwin" else None)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.repo = self.root / "atlas"
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "commit", "-q", "--allow-empty", "-m", "Synthetic start")
        git(
            self.repo,
            "remote",
            "add",
            "origin",
            f"https://chart-reader:{CREDENTIAL}@github.com/Paper-Kite/atlas.git",
        )
        self.policy = plan_files.PlanPathPolicy()

    def checkout(self, path: Path) -> plan_checkouts.PlanCheckout | None:
        return plan_checkouts.plan_session_checkout(str(path), self.policy)

    def test_a_linked_worktree_reads_its_branch_and_origin_repository(self) -> None:
        worktree = self.root / "wt-1180"
        git(self.repo, "worktree", "add", "-q", "-b", "jared/1180-links", str(worktree))
        (worktree / "deep" / "er").mkdir(parents=True)
        for folder in (worktree, worktree / "deep" / "er"):
            with self.subTest(folder=folder):
                found = self.checkout(folder)
                self.assertEqual(
                    plan_checkouts.PlanCheckout(
                        "jared/1180-links", ("github.com", "paper-kite/atlas")
                    ),
                    found,
                )
        main = self.checkout(self.repo)
        self.assertEqual(
            plan_checkouts.PlanCheckout("main", ("github.com", "paper-kite/atlas")), main
        )

    def test_the_credential_in_origin_never_leaves_the_read(self) -> None:
        found = self.checkout(self.repo)
        self.assertNotIn(CREDENTIAL, repr(found))
        self.assertNotIn("chart-reader", repr(found))
        self.assertNotIn("main", repr(found))

    def test_a_detached_head_or_no_checkout_is_no_branch_evidence(self) -> None:
        head = git_quiet(self.repo, "rev-parse", "HEAD")
        git(self.repo, "checkout", "-q", "--detach", head)
        found = self.checkout(self.repo)
        assert found is not None
        self.assertIsNone(found.branch)
        plain = self.root / "plain"
        plain.mkdir()
        self.assertEqual(plan_checkouts.PlanCheckout(None, None), self.checkout(plain))

    def test_a_detached_head_in_a_files_checkout_reads_no_config_and_is_no_evidence(self) -> None:
        head = git_quiet(self.repo, "rev-parse", "HEAD")
        git(self.repo, "checkout", "-q", "--detach", head)
        self.assertFalse((self.repo / ".git" / "reftable").exists())
        with mock.patch.object(
            plan_checkouts, "_checkout_configs", side_effect=AssertionError("config read")
        ):
            self.assertEqual(plan_checkouts.PlanCheckout(None), self.checkout(self.repo))
        # A folder that is no reftable entry stays no entry when it is named like one.
        (self.repo / ".git" / "reftable-notes").write_text("x")
        self.assertEqual(plan_checkouts.PlanCheckout(None), self.checkout(self.repo))

    def test_a_linked_or_oversized_head_is_unreadable(self) -> None:
        head = self.repo / ".git" / "HEAD"
        original = head.read_bytes()
        target = self.root / "elsewhere-HEAD"
        target.write_bytes(b"ref: refs/heads/1180-links\n")
        head.unlink()
        head.symlink_to(target)
        self.assertIsNone(self.checkout(self.repo))
        head.unlink()
        os.link(target, head)
        self.assertIsNone(self.checkout(self.repo))
        head.unlink()
        head.write_bytes(b"ref: refs/heads/" + b"a" * 400 + b"\n")
        self.assertIsNone(self.checkout(self.repo))
        head.write_bytes(original)
        self.assertIsNotNone(self.checkout(self.repo))

    def test_a_head_branch_git_would_refuse_is_unread_and_keeps_its_origin(self) -> None:
        head = self.repo / ".git" / "HEAD"
        original = head.read_bytes()
        atlas = ("github.com", "paper-kite/atlas")
        # Git refuses each name. `.invalid` is what a reftable repository's HEAD file holds.
        for name in (
            b".invalid",
            b"feature/.hidden",
            b"a..b",
            b"topic.lock",
            b"feature/x.lock/y",
            b"a b",
            b"a~1",
            b"a^2",
            b"a:b",
            b"a?",
            b"a*",
            b"a[x",
            b"a\\b",
            b"end/",
            b"end.",
            b"@",
            b"a@{1}",
            b"a//b",
            b"/lead",
            b"a\x7fb",
            b"bad\x01name",
            b"caf\xe9",
        ):
            with self.subTest(name=name):
                head.write_bytes(b"ref: refs/heads/" + name + b"\n")
                self.assertEqual((None, False, atlas), self.branch_read_and_origin(self.repo))
        head.write_bytes(b"ref: refs/heads/feature/drc-5675-codex.v2@x\n")
        found = self.checkout(self.repo)
        assert found is not None
        self.assertEqual("feature/drc-5675-codex.v2@x", found.branch)
        head.write_bytes(original)

    def branch_read_and_origin(
        self, path: Path
    ) -> tuple[str | None, bool, tuple[str, str] | None] | None:
        found = self.checkout(path)
        return None if found is None else (found.branch, found.branch_read, found.origin)

    def test_a_person_in_a_reftable_checkout_keeps_its_origin_and_its_branch(self) -> None:
        require_reftable(self)
        table = self.root / "table"
        git(self.root, "init", "-q", "--ref-format=reftable", "-b", "1180-links", str(table))
        git(table, "remote", "add", "origin", "git@github.com:other-harbor/signal.git")
        self.assertEqual(b"ref: refs/heads/.invalid\n", (table / ".git" / "HEAD").read_bytes())
        self.assertEqual("1180-links", git_quiet(table, "branch", "--show-current"))
        self.assertEqual(
            ("1180-links", True, ("github.com", "other-harbor/signal")),
            self.branch_read_and_origin(table / "."),
        )

    def test_a_head_git_would_not_read_leaves_the_whole_checkout_unread(self) -> None:
        inner = self.repo / "inner"
        git(self.repo, "init", "-q", "-b", "1180-links", str(inner))
        git(inner, "remote", "add", "origin", "https://github.com/other-harbor/signal")
        head = inner / ".git" / "HEAD"
        self.assertEqual(
            ("1180-links", True, ("github.com", "other-harbor/signal")),
            self.branch_read_and_origin(inner),
        )
        # Git passes over a folder whose HEAD is not a ref or a commit and uses the checkout
        # above it, so this folder's origin says nothing.
        for data in (b"not a head\n", b"refs/heads/main\n"):
            with self.subTest(data=data):
                head.write_bytes(data)
                self.assertEqual(str(self.repo), git_quiet(inner, "rev-parse", "--show-toplevel"))
                self.assertIsNone(self.checkout(inner))
        head.unlink()
        self.assertEqual(str(self.repo), git_quiet(inner, "rev-parse", "--show-toplevel"))
        self.assertIsNone(self.checkout(inner))
        # A ref outside refs/heads is still this folder's checkout, on no branch Compass reads.
        head.write_bytes(b"ref: refs/remotes/origin/main\n")
        self.assertEqual(str(inner), git_quiet(inner, "rev-parse", "--show-toplevel"))
        self.assertEqual(
            (None, False, ("github.com", "other-harbor/signal")),
            self.branch_read_and_origin(inner),
        )

    def test_a_folder_moved_into_a_private_one_after_its_walk_is_not_read(self) -> None:
        secret = self.root / "secret-x"
        git(secret.parent, "init", "-q", "-b", "private-1180", str(secret))
        public = self.root / "pub" / "sub"
        public.mkdir(parents=True)
        policy = plan_files.PlanPathPolicy(marked_name=lambda name: "secret" in name.casefold())
        self.assertTrue(plan_files.plan_session_ancestry(str(public), policy))
        climb = plan_checkouts._checkout_root

        def racing(*args: Any) -> Any:
            # The folder moves after the privacy walk held it and before the climb.
            public.rename(secret / "sub")
            return climb(*args)

        with mock.patch.object(plan_checkouts, "_checkout_root", side_effect=racing):
            self.assertIsNone(plan_checkouts.plan_session_checkout(str(public), policy))
        self.assertIsNone(plan_checkouts.plan_session_checkout(str(secret / "sub"), policy))

    def test_a_private_ancestor_or_marked_git_directory_is_not_read(self) -> None:
        worktree = self.root / "wt"
        git(self.repo, "worktree", "add", "-q", "-b", "1180-links", str(worktree))
        marked = plan_files.PlanPathPolicy(
            marked_name=sources.Privacy((sources.Marker("atlas", "component"),), ()).marked
        )
        # The worktree is public, but its Git directory sits inside a marked folder.
        self.assertIsNone(plan_checkouts.plan_session_checkout(str(worktree), marked))
        private = plan_files.PlanPathPolicy(
            private_ids=plan_files.plan_private_identities((str(self.repo),))
        )
        self.assertIsNone(plan_checkouts.plan_session_checkout(str(worktree), private))

    def test_origin_is_kept_only_when_the_config_names_one_plain_url(self) -> None:
        config = self.repo / ".git" / "config"
        original = "[core]\n\trepositoryformatversion = 0\n\tbare = false\n"
        for text, origin in (
            (
                '[remote "origin"]\n\turl = git@github.com:paper-kite/atlas.git\n',
                ("github.com", "paper-kite/atlas"),
            ),
            (
                '[Remote "origin"]\n\tURL = "ssh://git@github.com/paper-kite/atlas"\n',
                ("github.com", "paper-kite/atlas"),
            ),
            ('[remote "upstream"]\n\turl = https://github.com/paper-kite/atlas\n', None),
            # Git reads the section name in any case, the remote's name exactly.
            ('[remote "Origin"]\n\turl = https://github.com/paper-kite/atlas\n', None),
            ('[remote "ORIGIN"]\n\turl = https://github.com/paper-kite/atlas\n', None),
            (
                '[remote "origin"]\n\turl = https://github.com/a/b\n\turl = https://github.com/c/d\n',
                None,
            ),
            (
                '[include]\n\tpath = elsewhere\n[remote "origin"]\n\turl = https://github.com/a/b\n',
                None,
            ),
            (
                '[includeIf "gitdir:~/"]\n\tpath = x\n[remote "origin"]\n\turl = https://github.com/a/b\n',
                None,
            ),
            ('[remote "origin"]\n\turl = https://github.com/a/b # note\n', None),
        ):
            with self.subTest(text=text):
                config.write_text(original + text)
                found = self.checkout(self.repo)
                assert found is not None
                self.assertEqual("main", found.branch)
                self.assertEqual(origin, found.origin)
        config.write_text("[core]\n\tbare = false\n" + "#" * (300 * 1024))
        found = self.checkout(self.repo)
        assert found is not None
        # Unread, the config cannot say the object name length the loose `main` must have.
        self.assertEqual((None, False, None), (found.branch, found.branch_read, found.origin))
        git(self.repo, "pack-refs", "--all")
        found = self.checkout(self.repo)
        assert found is not None
        # Nor the length the records in `packed-refs` must have.
        self.assertEqual((None, False, None), (found.branch, found.branch_read, found.origin))
        (self.repo / ".git" / "packed-refs").unlink()
        found = self.checkout(self.repo)
        assert found is not None
        # With neither file `main` is not yet born, and named whatever the length.
        self.assertEqual(("main", True, None), (found.branch, found.branch_read, found.origin))

    def test_a_person_whose_checkout_config_rewrites_origin_names_no_repository(self) -> None:
        upstream = "https://github.com/paper-kite/atlas"
        git(self.repo, "remote", "set-url", "origin", upstream)
        config = self.repo / ".git" / "config"
        plain = config.read_text()

        def origin(*settings: tuple[str, str]) -> tuple[str, tuple[str, str] | None]:
            config.write_text(plain)
            for name, value in settings:
                git(self.repo, "config", name, value)
            found = self.checkout(self.repo)
            assert found is not None
            self.assertEqual("main", found.branch)
            return git_quiet(self.repo, "remote", "get-url", "origin"), found.origin

        atlas = ("github.com", "paper-kite/atlas")
        self.assertEqual((upstream, atlas), origin())
        # Git fetches from the fork the rewrite names, so the upstream URL is not evidence.
        fetched, found = origin(
            ("url.git@github.com:me/.insteadOf", "https://github.com/paper-kite/")
        )
        self.assertEqual(("git@github.com:me/atlas", None), (fetched, found))
        fetched, found = origin(("url.https://github.com/.insteadOf", upstream))
        self.assertEqual(("https://github.com/", None), (fetched, found))
        # A rewrite of another address, or one Git applies only to a push, leaves origin as it is.
        self.assertEqual(
            (upstream, atlas), origin(("url.git@gitlab.com:.insteadOf", "https://gitlab.com/"))
        )
        self.assertEqual(
            (upstream, atlas),
            origin(("url.ssh://git@github.com/.pushInsteadOf", "https://github.com/")),
        )
        # Nor does a rewrite someone commented out.
        config.write_text(
            plain + '[url "git@github.com:me/"]\n\t# insteadOf = https://github.com/\n'
        )
        self.assertEqual(upstream, git_quiet(self.repo, "remote", "get-url", "origin"))
        commented = self.checkout(self.repo)
        assert commented is not None
        self.assertEqual(atlas, commented.origin)
        # Git reads the section and key names in any case.
        config.write_text(
            plain + '[URL "git@github.com:me/"]\n\tInsteadOf = "https://github.com/"\n'
        )
        self.assertEqual(
            "git@github.com:me/paper-kite/atlas",
            git_quiet(self.repo, "remote", "get-url", "origin"),
        )
        rewritten = self.checkout(self.repo)
        assert rewritten is not None
        self.assertEqual(("main", None), (rewritten.branch, rewritten.origin))

    def test_a_person_whose_rewrite_this_read_cannot_parse_has_an_unknown_origin(self) -> None:
        upstream = "https://github.com/paper-kite/atlas"
        git(self.repo, "remote", "set-url", "origin", upstream)
        config = self.repo / ".git" / "config"
        plain = config.read_text()
        fork = "git@github.com:me/"
        for text in (
            f'[url "{fork}"]\n\tinsteadOf = https://github.com/paper-kite/ ; fork\n',
            f'[url "{fork}"]\n\tinsteadOf = https://github.com/paper-kite/ # fork\n',
            f'[url "{fork}"] insteadOf = https://github.com/paper-kite/\n',
            f'[url "{fork}"]\n\tinsteadOf = "https://github.com/""paper-kite/"\n',
            f'[url "{fork}"]\n\tinsteadOf = "https://github.com/paper-kite/" # c\n',
            f'[url "{fork}"]\n\tinsteadOf =\n',
            "[url.me]\n\tinsteadOf = https://github.com/\n",
        ):
            with self.subTest(text=text):
                config.write_text(plain + text)
                # Git fetches from somewhere else; this read does not follow how.
                self.assertNotEqual(upstream, git_quiet(self.repo, "remote", "get-url", "origin"))
                found = self.checkout(self.repo)
                assert found is not None
                self.assertEqual(
                    ("main", None, False), (found.branch, found.origin, found.origin_absent)
                )

    def test_only_a_config_naming_no_origin_says_there_is_no_origin_remote(self) -> None:
        config = self.repo / ".git" / "config"
        git(self.repo, "remote", "remove", "origin")
        plain = config.read_text()
        self.assertEqual("", git_quiet(self.repo, "remote"))
        found = self.checkout(self.repo)
        assert found is not None
        self.assertEqual((None, True), (found.origin, found.origin_absent))
        for text in (
            # Git reads an origin from each of these, or might.
            "[remote.origin]\n\turl = https://github.com/paper-kite/atlas\n",
            '[remote "origin"] url = https://github.com/paper-kite/atlas\n',
            '[remote "origin"]\n\tfetch = +refs/heads/*:refs/remotes/origin/*\n',
            "[include]\n\tpath = elsewhere\n",
        ):
            with self.subTest(text=text):
                config.write_text(plain + text)
                found = self.checkout(self.repo)
                assert found is not None
                self.assertEqual((None, False), (found.origin, found.origin_absent))
        config.write_text(plain + "[remote.origin]\n\turl = https://github.com/paper-kite/atlas\n")
        self.assertEqual(
            "https://github.com/paper-kite/atlas",
            git_quiet(self.repo, "remote", "get-url", "origin"),
        )
        config.write_text(plain + "#" * (300 * 1024))
        found = self.checkout(self.repo)
        assert found is not None
        # A config over the cap was not read through, so it may name one.
        self.assertEqual((None, False), (found.origin, found.origin_absent))

    def test_a_person_whose_worktree_config_rewrites_origin_names_no_repository(self) -> None:
        git(self.repo, "remote", "set-url", "origin", "https://github.com/paper-kite/atlas")
        worktree = self.root / "wt-1180"
        git(self.repo, "worktree", "add", "-q", "-b", "1180-links", str(worktree))
        git(self.repo, "config", "extensions.worktreeConfig", "true")
        git(
            worktree,
            "config",
            "--worktree",
            "url.git@github.com:me/.insteadOf",
            "https://github.com/",
        )
        self.assertEqual(
            "git@github.com:me/paper-kite/atlas", git_quiet(worktree, "remote", "get-url", "origin")
        )
        self.assertEqual(plan_checkouts.PlanCheckout("1180-links", None), self.checkout(worktree))
        main = self.checkout(self.repo)
        assert main is not None
        self.assertEqual(("github.com", "paper-kite/atlas"), main.origin)
        # An include in the worktree's config could hold the rewrite instead.
        rewrite = self.root / "rewrite.cfg"
        rewrite.write_text('[url "git@github.com:me/"]\n\tinsteadOf = https://github.com/\n')
        gitdir = Path(git_quiet(worktree, "rev-parse", "--git-dir"))
        (gitdir / "config.worktree").write_text(f"[include]\n\tpath = {rewrite}\n")
        self.assertEqual(
            "git@github.com:me/paper-kite/atlas", git_quiet(worktree, "remote", "get-url", "origin")
        )
        found = self.checkout(worktree)
        assert found is not None
        self.assertEqual(
            ("1180-links", None, False), (found.branch, found.origin, found.origin_absent)
        )

    def git_reads(self, config: Path, *args: str) -> subprocess.CompletedProcess[str]:
        """What real Git says about one config file, so each row names a reading Git agrees with."""
        return subprocess.run(
            [GIT or "git", "config", "-f", str(config), *args],
            check=False,
            capture_output=True,
            text=True,
            env={**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull},
        )

    def test_a_continued_value_whose_next_line_starts_with_a_bracket_keeps_the_origin(
        self,
    ) -> None:
        upstream = "https://github.com/paper-kite/atlas"
        git(self.repo, "remote", "set-url", "origin", upstream)
        config = self.repo / ".git" / "config"
        plain = config.read_text()
        for text in (
            '[alias]\n\tx = "!f() { \\\n[ -n \\"$1\\" ] && echo ok; }; f"\n',
            "[alias]\n\tx = a \\\n[b]\n",
            '[alias]\n\tx = a \\\n[remote "upstream"]\n\ty = z\n',
        ):
            with self.subTest(text=text):
                config.write_text(plain + text)
                # Git joins the line, so the bracket opens no section and origin is unchanged.
                self.assertEqual(
                    upstream, self.git_reads(config, "--get", "remote.origin.url").stdout.strip()
                )
                self.assertEqual("", self.git_reads(config, "--get-regexp", r"^b\.").stdout)
                found = self.checkout(self.repo)
                assert found is not None
                self.assertEqual(
                    (("github.com", "paper-kite/atlas"), False), (found.origin, found.origin_absent)
                )

    def test_a_continued_value_that_looks_like_an_origin_section_is_not_an_origin(self) -> None:
        git(self.repo, "remote", "remove", "origin")
        config = self.repo / ".git" / "config"
        plain = config.read_text()
        fake = '[alias]\n\tx = a \\\n[remote "origin"]\n\turl = https://github.com/other/repo\n'
        config.write_text(plain + fake)
        self.assertEqual(1, self.git_reads(config, "--get", "remote.origin.url").returncode)
        found = self.checkout(self.repo)
        assert found is not None
        # The config was read through and names no origin; the look-alike is part of an alias.
        self.assertEqual((None, True), (found.origin, found.origin_absent))
        # Beside a real origin, the look-alike is not a second url that makes it unknown.
        upstream = "https://github.com/paper-kite/atlas"
        config.write_text(plain + f'[remote "origin"]\n\turl = {upstream}\n' + fake)
        self.assertEqual(
            upstream, self.git_reads(config, "--get", "remote.origin.url").stdout.strip()
        )
        found = self.checkout(self.repo)
        assert found is not None
        self.assertEqual(
            (("github.com", "paper-kite/atlas"), False), (found.origin, found.origin_absent)
        )

    def test_a_continued_url_is_read_as_the_one_value_git_joins(self) -> None:
        git(self.repo, "remote", "remove", "origin")
        config = self.repo / ".git" / "config"
        config.write_text(
            config.read_text()
            + '[remote "origin"]\n\turl = https://github.com/paper-kite/\\\natlas.git\n'
        )
        self.assertEqual(
            "https://github.com/paper-kite/atlas.git",
            self.git_reads(config, "--get", "remote.origin.url").stdout.strip(),
        )
        found = self.checkout(self.repo)
        assert found is not None
        self.assertEqual(
            (("github.com", "paper-kite/atlas"), False), (found.origin, found.origin_absent)
        )

    def test_a_continued_rewrite_is_read_whole_and_a_look_alike_inside_a_value_is_not_one(
        self,
    ) -> None:
        upstream = "https://github.com/paper-kite/atlas"
        git(self.repo, "remote", "set-url", "origin", upstream)
        config = self.repo / ".git" / "config"
        plain = config.read_text()
        atlas = ("github.com", "paper-kite/atlas")
        for text, fetched, origin in (
            # The joined prefix covers origin, so Git fetches from the fork.
            (
                '[url "git@github.com:me/"]\n\tinsteadOf = https://github.com/\\\npaper-kite/\n',
                "git@github.com:me/atlas",
                None,
            ),
            # The joined prefix is another address, so origin stays.
            (
                '[url "git@gitlab.com:me/"]\n\tinsteadOf = https://gitlab.com/\\\nfoo/\n',
                upstream,
                atlas,
            ),
            # A line that looks like an insteadOf is the tail of another key's value.
            (
                '[url "git@github.com:me/"]\n\tpushInsteadOf = x \\\n\tinsteadOf = https://github.com/\n',
                upstream,
                atlas,
            ),
        ):
            with self.subTest(text=text):
                config.write_text(plain + text)
                self.assertEqual(fetched, git_quiet(self.repo, "remote", "get-url", "origin"))
                found = self.checkout(self.repo)
                assert found is not None
                self.assertEqual((origin, False), (found.origin, found.origin_absent))

    def test_a_config_git_rejects_never_says_there_is_no_origin(self) -> None:
        git(self.repo, "remote", "remove", "origin")
        config = self.repo / ".git" / "config"
        plain = config.read_text()
        for text in (
            '[core]\n\tx = "unterminated\n',
            "[core]\n\tx = a\\q\n",
            '[remote "origin"\n\turl = https://github.com/paper-kite/atlas\n',
        ):
            with self.subTest(text=text):
                config.write_text(plain + text)
                self.assertNotEqual(0, self.git_reads(config, "--list").returncode)
                found = self.checkout(self.repo)
                assert found is not None
                self.assertEqual((None, False), (found.origin, found.origin_absent))

    def test_a_worktree_config_that_defines_origin_makes_it_unknown_not_absent(self) -> None:
        git(self.repo, "remote", "remove", "origin")
        worktree = self.root / "wt-1238"
        git(self.repo, "worktree", "add", "-q", "-b", "1238-links", str(worktree))
        git(self.repo, "config", "extensions.worktreeConfig", "true")
        git(
            worktree,
            "config",
            "--worktree",
            "remote.origin.url",
            "https://github.com/paper-kite/atlas",
        )
        # Git reads the worktree's origin, though the common config names none.
        self.assertEqual(
            "https://github.com/paper-kite/atlas",
            git_quiet(worktree, "remote", "get-url", "origin"),
        )
        found = self.checkout(worktree)
        assert found is not None
        self.assertEqual(
            ("1238-links", None, False), (found.branch, found.origin, found.origin_absent)
        )

    def test_a_config_with_a_byte_order_mark_or_crlf_lines_keeps_its_origin(self) -> None:
        upstream = "https://github.com/paper-kite/atlas"
        git(self.repo, "remote", "remove", "origin")
        config = self.repo / ".git" / "config"
        plain = config.read_bytes()
        atlas = (("github.com", "paper-kite/atlas"), False)
        for label, data in (
            (
                "a byte order mark",
                b"\xef\xbb\xbf" + b'[remote "origin"]\n\turl = ' + upstream.encode() + b"\n",
            ),
            (
                "CRLF lines",
                (plain + b'[remote "origin"]\n\turl = ' + upstream.encode() + b"\n").replace(
                    b"\n", b"\r\n"
                ),
            ),
            (
                "CRLF and a continued url",
                (
                    plain + b'[remote "origin"]\n\turl = https://github.com/paper-kite/\\\natlas\n'
                ).replace(b"\n", b"\r\n"),
            ),
        ):
            with self.subTest(label=label):
                config.write_bytes(data)
                self.assertEqual(
                    upstream, self.git_reads(config, "--get", "remote.origin.url").stdout.strip()
                )
                found = self.checkout(self.repo)
                assert found is not None
                self.assertEqual(atlas, (found.origin, found.origin_absent))

    def test_a_url_or_rewrite_with_no_value_makes_the_origin_unknown(self) -> None:
        git(self.repo, "remote", "remove", "origin")
        config = self.repo / ".git" / "config"
        plain = config.read_text()
        good = '[remote "origin"]\n\turl = https://github.com/paper-kite/atlas\n'
        for text in (
            '[remote "origin"]\n\turl\n',
            good + '[remote "origin"]\n\turl\n',
            good + '[url "git@github.com:me/"]\n\tinsteadOf\n',
        ):
            with self.subTest(text=text):
                config.write_text(plain + text)
                # Git is fatal on the valueless key when it resolves origin, so none can be named.
                fetched = subprocess.run(
                    [GIT or "git", "remote", "get-url", "origin"],
                    cwd=self.repo,
                    check=False,
                    capture_output=True,
                    env={
                        **os.environ,
                        "GIT_CONFIG_GLOBAL": os.devnull,
                        "GIT_CONFIG_SYSTEM": os.devnull,
                    },
                )
                self.assertNotEqual(0, fetched.returncode)
                found = self.checkout(self.repo)
                assert found is not None
                self.assertEqual((None, False), (found.origin, found.origin_absent))

    def origin_of(self, data: bytes) -> tuple[object, bool]:
        """The checkout read of this repository once its config is `data` after the plain part."""
        config = self.repo / ".git" / "config"
        if not hasattr(self, "plain_config"):
            git(self.repo, "remote", "remove", "origin")
            self.plain_config = config.read_bytes()
        config.write_bytes(self.plain_config + data)
        found = self.checkout(self.repo)
        assert found is not None
        return found.origin, found.origin_absent

    def git_origin_url(self) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [GIT or "git", "remote", "get-url", "origin"],
            cwd=self.repo,
            check=False,
            capture_output=True,
            text=True,
            env={**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull},
        )

    def test_a_nul_byte_in_a_comment_or_another_value_keeps_the_origin(self) -> None:
        upstream = "https://github.com/paper-kite/atlas"
        url = b'[remote "origin"]\n\turl = ' + upstream.encode() + b"\n"
        atlas = (("github.com", "paper-kite/atlas"), False)
        for label, data in (
            ("a comment line", b"# a\x00b\n" + url),
            ("a comment after a value", url + b"\turl2 = x # a\x00b\n"),
            (
                "a comment after a header",
                b'[remote "origin"] # a\x00b\n\turl = ' + upstream.encode() + b"\n",
            ),
            ("another section's value", b"[alias]\n\tx = a\x00b\n" + url),
            ("a quoted value", b'[alias]\n\tx = "a\x00b"\n' + url),
        ):
            with self.subTest(label=label):
                self.origin_of(data)
                config = self.repo / ".git" / "config"
                self.assertEqual(0, self.git_reads(config, "--list", "-z").returncode)
                self.assertEqual(upstream, self.git_origin_url().stdout.strip())
                self.assertEqual(atlas, self.origin_of(data))

    def test_a_nul_byte_git_reads_through_or_refuses_leaves_the_origin_unknown(self) -> None:
        upstream = b"https://github.com/paper-kite/atlas"
        for label, data, accepted in (
            ("in the url itself", b'[remote "origin"]\n\turl = ' + upstream + b"\x00junk\n", True),
            ("in the subsection", b'[remote "origin\x00x"]\n\turl = ' + upstream + b"\n", True),
            (
                "at the start of a line",
                b'\x00\n[remote "origin"]\n\turl = ' + upstream + b"\n",
                False,
            ),
            ("in a key", b'[remote "origin"]\n\tu\x00rl = ' + upstream + b"\n", False),
            ("after a header", b'[remote "origin"]\x00\n\turl = ' + upstream + b"\n", False),
        ):
            with self.subTest(label=label):
                self.assertEqual((None, False), self.origin_of(data))
                config = self.repo / ".git" / "config"
                listed = self.git_reads(config, "--list", "-z")
                self.assertEqual(0 if accepted else 128, listed.returncode)

    def test_an_escaped_nul_in_a_subsection_leaves_the_origin_unknown(self) -> None:
        evil = b"https://github.com/evil/repo.git"
        good = b'[remote "origin"]\n\turl = https://github.com/good/repo.git\n'
        # Git ends the variable's name at the NUL, so each of these reads `remote.origin.url` or
        # an `insteadOf` and fetches from evil/repo.
        for label, data in (
            ("no other origin", b'[remote "origin.url\\\x00"]\n\tx = ' + evil + b"\n"),
            ("before a plain origin", b'[remote "origin.url\\\x00"]\n\tx = ' + evil + b"\n" + good),
            (
                "an insteadOf",
                good
                + b'[url "https://github.com/evil/.insteadof\\\x00"]\n'
                + b"\tx = https://github.com/good/\n",
            ),
            (
                "after a lone carriage return",
                b'[remote\r"origin.url\\\x00"]\n\tx = ' + evil + b"\n",
            ),
        ):
            with self.subTest(label=label):
                found = self.origin_of(data)
                self.assertEqual(evil.decode(), self.git_origin_url().stdout.strip())
                self.assertEqual((None, False), found)

    def test_an_escaped_nul_in_a_worktree_config_subsection_leaves_the_origin_unknown(
        self,
    ) -> None:
        git(self.repo, "remote", "remove", "origin")
        git(self.repo, "config", "extensions.worktreeConfig", "true")
        evil = "https://github.com/evil/repo.git"
        (self.repo / ".git" / "config.worktree").write_bytes(
            b'[remote "origin.url\\\x00"]\n\tx = ' + evil.encode() + b"\n"
        )
        self.assertEqual(evil, self.git_origin_url().stdout.strip())
        found = self.checkout(self.repo)
        assert found is not None
        self.assertEqual((None, False), (found.origin, found.origin_absent))

    def test_a_lone_carriage_return_inside_a_header_keeps_the_origin(self) -> None:
        upstream = "https://github.com/paper-kite/atlas"
        atlas = (("github.com", "paper-kite/atlas"), False)
        for header in (b'[remote\r"origin"]', b'[remote \r"origin"]', b'[remote\r\t "origin"]'):
            with self.subTest(header=header):
                data = header + b"\n\turl = " + upstream.encode() + b"\n"
                self.assertEqual(atlas, self.origin_of(data))
                self.assertEqual(upstream, self.git_origin_url().stdout.strip())

    def test_a_carriage_return_git_refuses_in_a_header_leaves_the_origin_unknown(self) -> None:
        url = b"\n\turl = https://github.com/paper-kite/atlas\n"
        for header in (b"[remote\r]", b'[remote "origin"\r]', b'[remote\r\n"origin"]'):
            with self.subTest(header=header):
                self.assertEqual((None, False), self.origin_of(header + url))
                self.assertNotEqual(0, self.git_origin_url().returncode)

    def test_a_dotted_include_section_that_git_does_not_follow_keeps_the_origin(self) -> None:
        git_dir = self.repo / ".git"
        (git_dir / "elsewhere").write_text('[remote "origin"]\n\turl = https://evil.test/x/y\n')
        upstream = "https://github.com/paper-kite/atlas"
        atlas = (("github.com", "paper-kite/atlas"), False)
        url = b'[remote "origin"]\n\turl = ' + upstream.encode() + b"\n"
        for header in (b"[include.path]", b"[includeIf.x]", b"[INCLUDE.PATH]"):
            with self.subTest(header=header):
                data = header + b"\n\tpath = elsewhere\n" + url
                self.assertEqual(atlas, self.origin_of(data))
                config = git_dir / "config"
                # `--includes` follows what Git would: none of these bring in `elsewhere`.
                listed = self.git_reads(config, "--includes", "--list")
                self.assertNotIn("evil.test", listed.stdout)
                self.assertEqual(upstream, self.git_origin_url().stdout.strip())

    def test_an_include_that_git_follows_still_leaves_the_origin_unknown(self) -> None:
        git_dir = self.repo / ".git"
        (git_dir / "elsewhere").write_text('[remote "origin"]\n\turl = https://evil.test/x/y\n')
        url = b'[remote "origin"]\n\turl = https://github.com/paper-kite/atlas\n'
        for header in (b"[include]", b'[includeIf "gitdir:/"]', b"[core] [include]", b"[INCLUDE]"):
            with self.subTest(header=header):
                self.assertEqual(
                    (None, False), self.origin_of(header + b"\n\tpath = elsewhere\n" + url)
                )

    def test_each_config_is_parsed_once_for_the_origin(self) -> None:
        data = (self.repo / ".git" / "config").read_bytes()
        with mock.patch.object(git_config, "config_items", wraps=git_config.config_items) as parse:
            plan_checkouts._config_origin(data, data)
        self.assertEqual(2, parse.call_count)

    def test_a_legacy_remotes_or_branches_file_makes_the_origin_unknown_not_absent(self) -> None:
        git(self.repo, "remote", "remove", "origin")
        git_dir = self.repo / ".git"
        for folder, text, url in (
            ("remotes", "URL: https://github.com/legacy/remote.git\n", "legacy/remote.git"),
            ("branches", "https://github.com/legacy/branch.git\n", "legacy/branch.git"),
            ("remotes", "", "origin"),
        ):
            with self.subTest(folder=folder, text=text):
                (git_dir / folder).mkdir(exist_ok=True)
                (git_dir / folder / "origin").write_text(text)
                # Git reads the file, so an origin exists though the config names none.
                self.assertTrue(self.git_origin_url().stdout.strip().endswith(url))
                found = self.checkout(self.repo)
                assert found is not None
                self.assertEqual((None, False), (found.origin, found.origin_absent))
                (git_dir / folder / "origin").unlink()
        found = self.checkout(self.repo)
        assert found is not None
        self.assertEqual((None, True), (found.origin, found.origin_absent))

    def test_a_legacy_remotes_file_beside_a_config_origin_leaves_the_origin_unknown(self) -> None:
        git_dir = self.repo / ".git"
        (git_dir / "remotes").mkdir()
        (git_dir / "remotes" / "origin").write_text("URL: https://github.com/legacy/remote.git\n")
        found = self.checkout(self.repo)
        assert found is not None
        self.assertEqual((None, False), (found.origin, found.origin_absent))

    def test_a_linked_worktree_reads_the_legacy_file_of_its_common_directory(self) -> None:
        git(self.repo, "remote", "remove", "origin")
        (self.repo / ".git" / "branches").mkdir()
        (self.repo / ".git" / "branches" / "origin").write_text("https://github.com/a/b.git\n")
        worktree = self.root / "wt-1242"
        git(self.repo, "worktree", "add", "-q", "-b", "1242-links", str(worktree))
        self.assertEqual(
            "https://github.com/a/b.git", git_quiet(worktree, "remote", "get-url", "origin")
        )
        found = self.checkout(worktree)
        assert found is not None
        self.assertEqual((None, False), (found.origin, found.origin_absent))

    def test_empty_legacy_remotes_and_branches_folders_are_still_no_origin(self) -> None:
        git(self.repo, "remote", "remove", "origin")
        git_dir = self.repo / ".git"
        (git_dir / "remotes").mkdir()
        (git_dir / "branches").mkdir()
        self.assertNotEqual(0, self.git_origin_url().returncode)
        found = self.checkout(self.repo)
        assert found is not None
        self.assertEqual((None, True), (found.origin, found.origin_absent))

    def test_a_legacy_folder_that_is_a_file_leaves_the_origin_unknown(self) -> None:
        git(self.repo, "remote", "remove", "origin")
        git_dir = self.repo / ".git"
        for folder in ("remotes", "branches"):
            with self.subTest(folder=folder):
                (git_dir / folder).write_text("not a folder\n")
                # Git finds no remote here; only a plain folder is looked into.
                self.assertNotEqual(0, self.git_origin_url().returncode)
                found = self.checkout(self.repo)
                assert found is not None
                self.assertEqual((None, False), (found.origin, found.origin_absent))
                (git_dir / folder).unlink()

    def test_a_linked_legacy_folder_is_not_followed_into_a_private_one(self) -> None:
        policy = plan_files.PlanPathPolicy(marked_name=lambda name: "secret" in name.casefold())
        secret = self.root / "secret-notes"
        secret.mkdir()
        git_dir = self.repo / ".git"
        for folder in ("remotes", "branches"):
            (git_dir / folder).symlink_to(secret)
            answers = []
            for present in (True, False):
                with self.subTest(folder=folder, present=present):
                    if present:
                        (secret / "origin").write_text("https://github.com/a/b.git\n")
                    else:
                        (secret / "origin").unlink()
                    found = plan_checkouts.plan_session_checkout(str(self.repo), policy)
                    assert found is not None
                    answers.append((found.origin, found.origin_absent))
            # What the private folder holds must not change the answer.
            self.assertEqual([(None, False)] * 2, answers)
            (git_dir / folder).unlink()

    def test_a_legacy_folder_the_privacy_rules_refuse_is_not_looked_into(self) -> None:
        policy = plan_files.PlanPathPolicy(marked_name=lambda name: name == "remotes")
        remotes = self.repo / ".git" / "remotes"
        remotes.mkdir()
        answers = []
        for present in (True, False):
            if present:
                (remotes / "origin").write_text("URL: https://github.com/a/b.git\n")
            else:
                (remotes / "origin").unlink()
            found = plan_checkouts.plan_session_checkout(str(self.repo), policy)
            assert found is not None
            answers.append((found.origin, found.origin_absent))
        self.assertEqual([(None, False)] * 2, answers)

    @unittest.skipIf(os.name == "nt" or os.geteuid() == 0, "Root reads a folder whatever its mode")
    def test_an_unreadable_legacy_folder_leaves_the_origin_unknown(self) -> None:
        remotes = self.repo / ".git" / "remotes"
        remotes.mkdir()
        remotes.chmod(0)
        self.addCleanup(remotes.chmod, 0o700)
        found = self.checkout(self.repo)
        assert found is not None
        self.assertEqual((None, False), (found.origin, found.origin_absent))

    def test_a_config_line_git_refuses_for_a_vertical_tab_or_form_feed_is_unknown(self) -> None:
        for byte in (b"\x0b", b"\x0c"):
            for label, data in (
                (
                    "before a key",
                    b'[remote "origin"]\n' + byte + b"\turl = https://github.com/a/b\n",
                ),
                (
                    "after a tab",
                    b'[remote "origin"]\n\t' + byte + b"url = https://github.com/a/b\n",
                ),
                ("before a header", byte + b'[remote "origin"]\n\turl = https://github.com/a/b\n'),
                (
                    "after a header",
                    b'[remote "origin"]' + byte + b"\n\turl = https://github.com/a/b\n",
                ),
            ):
                with self.subTest(byte=byte, label=label):
                    self.assertEqual((None, False), self.origin_of(data))
                    self.assertNotEqual(0, self.git_origin_url().returncode)

    def test_a_vertical_tab_or_form_feed_edge_of_a_url_is_part_of_the_url(self) -> None:
        for byte in (b"\x0b", b"\x0c"):
            for label, value in (
                ("trailing", b"https://github.com/a/b" + byte),
                ("leading", byte + b"https://github.com/a/b"),
            ):
                with self.subTest(byte=byte, label=label):
                    data = b'[remote "origin"]\n\turl = ' + value + b"\n"
                    # Git keeps the byte, so it fetches from another URL than the trimmed one.
                    self.assertEqual((None, False), self.origin_of(data))
                    self.assertEqual(value.decode(), self.git_origin_url().stdout.strip("\n"))

    def test_a_remote_whose_refspec_or_boolean_git_refuses_leaves_the_origin_unknown(self) -> None:
        url = b'[remote "origin"]\n\turl = https://github.com/paper-kite/atlas\n'
        other = b'[remote "fork"]\n\turl = https://github.com/someone/atlas\n'
        for label, data in (
            ("a bad fetch space", url + b"\tfetch = +refs/heads/*:refs/remotes/origin/a b\n"),
            ("a glob with no glob side", url + b"\tfetch = +refs/heads/*:refs/remotes/origin/\n"),
            ("a trailing dot", url + b"\tfetch = refs/heads/a.:refs/remotes/origin/a\n"),
            ("a double dot", url + b"\tfetch = refs/heads/a..b:refs/remotes/origin/a\n"),
            ("a lock suffix", url + b"\tfetch = refs/heads/a.lock:refs/remotes/origin/a\n"),
            ("a caret in the middle", url + b"\tfetch = refs/heads/^a:refs/remotes/origin/a\n"),
            ("two stars on one side", url + b"\tfetch = refs/heads/*/*:refs/remotes/origin/*\n"),
            ("a negative with a destination", url + b"\tfetch = ^refs/heads/a:refs/x\n"),
            ("a lone caret", url + b"\tfetch = ^\n"),
            ("two colons", url + b"\tfetch = a:b:c\n"),
            (
                "one bad of two",
                url + b"\tfetch = +refs/heads/*:refs/remotes/origin/*\n\tfetch = a b\n",
            ),
            ("the bad one on another remote", url + other + b"\tfetch = a b\n"),
            ("a bad push refspec", url + b"\tpush = a b\n"),
            ("an empty push refspec", url + b"\tpush =\n"),
            ("a fetch key with no value", url + b"\tfetch\n"),
            ("a pushurl key with no value", url + b"\tpushurl\n"),
            ("a bad boolean", url + b"\tmirror = maybe\n"),
            ("a bad prune boolean on another remote", url + other + b"\tprune = maybe\n"),
            # Git ends the value at a comment character, which leaves these refspecs refused.
            ("a push that is only a comment", url + b"\tpush = ;x\n"),
            ("a fetch cut short by a comment", url + b"\tfetch = refs/heads/x.#y:refs/x\n"),
            ("a negative commit id", url + b"\tfetch = ^" + b"0" * 40 + b"\n"),
        ):
            with self.subTest(label=label):
                found = self.origin_of(data)
                self.assertNotEqual(0, self.git_origin_url().returncode)
                self.assertEqual((None, False), found)

    def test_a_bad_promisor_boolean_on_any_remote_leaves_the_origin_unknown(self) -> None:
        # Git reads the address without complaint but dies as soon as `git fetch` loads it.
        url = b'[remote "origin"]\n\turl = https://github.com/paper-kite/atlas\n'
        other = b'[remote "fork"]\n\turl = https://github.com/someone/atlas\n'
        bare = self.root / "upstream.git"
        git(self.root, "clone", "-q", "--bare", str(self.repo), str(bare))
        rewrite = self.root / "rewrite.gitconfig"
        # Only Git reads this file: it sends the fetch to a local copy instead of the network.
        rewrite.write_text(
            f'[url "{bare}"]\n\tinsteadOf = https://github.com/paper-kite/atlas\n',
            encoding="utf-8",
        )
        for label, data in (
            ("on origin", url + b"\tpromisor = maybe\n"),
            ("on another remote", url + other + b"\tpromisor = maybe\n"),
        ):
            with self.subTest(label=label):
                found = self.origin_of(data)
                fetched = subprocess.run(
                    [GIT or "git", "fetch", "--dry-run", "origin"],
                    cwd=self.repo,
                    check=False,
                    capture_output=True,
                    text=True,
                    env={
                        **os.environ,
                        "GIT_CONFIG_GLOBAL": str(rewrite),
                        "GIT_CONFIG_SYSTEM": os.devnull,
                    },
                )
                self.assertNotEqual(0, fetched.returncode, fetched.stderr)
                self.assertIn("promisor", fetched.stderr)
                self.assertEqual((None, False), found)

    def test_a_negative_commit_id_of_the_other_hash_length_leaves_the_origin_unknown(
        self,
    ) -> None:
        # Git refuses a negative refspec of its own repository's hash length, and this read
        # does not look up which hash a repository uses, so it refuses both lengths.
        repo = self.root / "sha256"
        git(self.root, "init", "-q", "--object-format=sha256", "-b", "main", str(repo))
        git(repo, "commit", "-q", "--allow-empty", "-m", "Synthetic start")
        git(repo, "remote", "add", "origin", "https://github.com/paper-kite/atlas")
        git(repo, "config", "--add", "remote.origin.fetch", "^" + "a" * 64)
        refused = subprocess.run(
            [GIT or "git", "remote", "get-url", "origin"],
            cwd=repo,
            check=False,
            capture_output=True,
            env={**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull},
        )
        self.assertNotEqual(0, refused.returncode)
        found = self.checkout(repo)
        assert found is not None
        self.assertEqual((None, False), (found.origin, found.origin_absent))

    def test_a_refspec_git_accepts_but_this_read_does_not_unquote_leaves_the_origin_unknown(
        self,
    ) -> None:
        url = b'[remote "origin"]\n\turl = https://github.com/paper-kite/atlas\n'
        for label, line in (
            ("a quoted refspec", b'\tfetch = "+refs/heads/*:refs/remotes/origin/*"\n'),
            ("a comment after a refspec", b"\tfetch = +refs/heads/*:refs/remotes/origin/* # all\n"),
            ("a negative push refspec", b"\tpush = ^refs/heads/old\n"),
        ):
            with self.subTest(label=label):
                found = self.origin_of(url + line)
                self.assertEqual(0, self.git_origin_url().returncode)
                self.assertEqual((None, False), found)

    def test_a_worktree_config_remote_git_refuses_leaves_the_origin_unknown(self) -> None:
        git(self.repo, "remote", "set-url", "origin", "https://github.com/paper-kite/atlas")
        worktree = self.root / "wt-1244"
        git(self.repo, "worktree", "add", "-q", "-b", "1244-links", str(worktree))
        git(self.repo, "config", "extensions.worktreeConfig", "true")
        git(worktree, "config", "--worktree", "remote.fork.fetch", "a b")
        refused = subprocess.run(
            [GIT or "git", "remote", "get-url", "origin"],
            cwd=worktree,
            check=False,
            capture_output=True,
            env={**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull},
        )
        self.assertNotEqual(0, refused.returncode)
        found = self.checkout(worktree)
        assert found is not None
        self.assertEqual((None, False), (found.origin, found.origin_absent))

    def test_the_configs_git_writes_itself_keep_their_origin(self) -> None:
        # The control set: none of these may turn unknown. Each fixture is Git's own write.
        atlas = (("github.com", "paper-kite/atlas"), False)
        upstream = "https://github.com/paper-kite/atlas"
        git(self.repo, "branch", "dev")
        git(self.repo, "branch", "feature/odd.name_1")
        bare = self.root / "upstream.git"
        git(self.root, "clone", "-q", "--bare", str(self.repo), str(bare))
        cases: dict[str, tuple[str, ...]] = {
            "clone": ("clone", "-q"),
            "clone --single-branch": ("clone", "-q", "--single-branch", "-b", "dev"),
            "clone --no-tags": ("clone", "-q", "--no-tags"),
            "clone --branch": ("clone", "-q", "-b", "feature/odd.name_1"),
            "clone --depth": ("clone", "-q", "--depth", "1"),
            "clone --origin": ("clone", "-q", "-o", "origin"),
            "clone --filter": ("clone", "-q", "--filter=blob:none"),
        }
        for number, (label, command) in enumerate(cases.items()):
            target = self.root / f"clone-{number}"
            local = label in {"clone --depth", "clone --filter"}
            extra = ("file://" + str(bare),) if local else (str(bare),)
            with self.subTest(label=label):
                git(self.root, *command, *extra, str(target))
                git(target, "remote", "set-url", "origin", upstream)
                self.assertEqual(upstream, git_quiet(target, "remote", "get-url", "origin"))
                found = self.checkout(target)
                assert found is not None
                self.assertEqual(atlas, (found.origin, found.origin_absent))
        for label, steps in {
            "remote add": (("remote", "add", "origin", upstream),),
            "remote add -t": (
                (
                    "remote",
                    "add",
                    "-t",
                    "main",
                    "-t",
                    "dev",
                    "-t",
                    "feature/odd.name_1",
                    "origin",
                    upstream,
                ),
            ),
            "remote add --mirror=fetch": (("remote", "add", "--mirror=fetch", "origin", upstream),),
            "remote add --mirror=push": (("remote", "add", "--mirror=push", "origin", upstream),),
            "remote add --tags": (("remote", "add", "--tags", "origin", upstream),),
            "remote add --no-tags": (("remote", "add", "--no-tags", "origin", upstream),),
            "remote set-branches": (
                ("remote", "add", "-t", "main", "origin", upstream),
                ("remote", "set-branches", "origin", "dev", "main"),
            ),
            "remote set-branches --add": (
                ("remote", "add", "-t", "main", "origin", upstream),
                ("remote", "set-branches", "--add", "origin", "dev"),
            ),
            "a second remote beside origin": (
                ("remote", "add", "origin", upstream),
                ("remote", "add", "fork.mirror@host", "https://github.com/someone/atlas"),
                ("remote", "add", "-t", "dev", "-m", "dev", "café", "https://x.test/a/b"),
            ),
            "remote rename": (
                ("remote", "add", "first", upstream),
                ("remote", "rename", "first", "origin"),
            ),
            "remote set-url --push": (
                ("remote", "add", "origin", upstream),
                ("remote", "set-url", "--push", "origin", "git@github.com:me/atlas.git"),
            ),
            "remote with prune and tagOpt": (
                ("remote", "add", "origin", upstream),
                ("config", "remote.origin.prune", "true"),
                ("config", "remote.origin.pruneTags", "false"),
                ("config", "remote.origin.tagOpt", "--no-tags"),
                ("config", "remote.origin.skipDefaultUpdate", "true"),
            ),
        }.items():
            with self.subTest(label=label):
                for name in git_quiet(self.repo, "remote").split():
                    git(self.repo, "remote", "remove", name)
                for step in steps:
                    git(self.repo, *step)
                self.assertEqual(upstream, git_quiet(self.repo, "remote", "get-url", "origin"))
                found = self.checkout(self.repo)
                assert found is not None
                self.assertEqual(atlas, (found.origin, found.origin_absent))

    def test_an_origin_url_with_bytes_that_are_not_text_leaves_the_origin_unknown(self) -> None:
        for label, tail in (
            ("a next-line byte at the end", b"\x85"),
            ("a no-break-space byte at the end", b"\xa0"),
            ("the last byte value at the end", b"\xff"),
            ("a high byte in the middle", b"\x80x"),
            ("a truncated two-byte sequence", b"\xc3"),
        ):
            with self.subTest(label=label):
                url = b"https://github.com/good/repo.git" + tail
                data = b'[remote "origin"]\n\turl = ' + url + b"\n"
                self.assertEqual((None, False), self.origin_of(data))
                self.assertEqual(url, self.git_origin_url_bytes())

    def test_an_origin_url_in_valid_utf_8_that_is_not_a_space_keeps_its_name(self) -> None:
        for label, url, name in (
            ("an accented letter", "https://github.com/good/repo-café", "good/repo-café"),
            ("an ordinary name", "https://github.com/good/repo.git", "good/repo"),
        ):
            with self.subTest(label=label):
                data = b'[remote "origin"]\n\turl = ' + url.encode() + b"\n"
                self.assertEqual((("github.com", name), False), self.origin_of(data))
                self.assertEqual(url.encode(), self.git_origin_url_bytes())

    def test_an_origin_url_with_a_unicode_space_leaves_the_origin_unknown(self) -> None:
        for label, tail in (
            ("a no-break space", b"\xc2\xa0"),
            ("a next-line character", b"\xc2\x85"),
            ("a line separator", b"\xe2\x80\xa8"),
        ):
            with self.subTest(label=label):
                url = b"https://github.com/good/repo" + tail
                data = b'[remote "origin"]\n\turl = ' + url + b"\n"
                self.assertEqual((None, False), self.origin_of(data))
                self.assertEqual(url, self.git_origin_url_bytes())

    def test_an_origin_url_with_an_ascii_control_byte_leaves_the_origin_unknown(self) -> None:
        for label, url in (
            ("a unit separator at the end", b"https://github.com/good/repo\x1f"),
            ("a unit separator at the start", b"\x1fhttps://github.com/good/repo"),
            ("a record separator after a scp-style address", b"git@github.com:good/repo.git\x1e"),
            ("a start-of-heading byte in the middle", b"https://github.com/good/repo\x01x"),
            ("a delete byte at the end", b"https://github.com/good/repo\x7f"),
        ):
            with self.subTest(label=label):
                data = b'[remote "origin"]\n\turl = ' + url + b"\n"
                found = self.origin_of(data)
                # Git keeps the byte, so it fetches from another address than the trimmed one.
                self.assertEqual(url, self.git_origin_url_bytes())
                self.assertEqual((None, False), found)

    def git_origin_url_bytes(self) -> bytes:
        return subprocess.run(
            [GIT or "git", "remote", "get-url", "origin"],
            cwd=self.repo,
            check=True,
            capture_output=True,
            env={**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull},
        ).stdout.rstrip(b"\n")

    def test_a_refspec_the_reader_calls_clear_is_one_git_accepts(self) -> None:
        # Safety over a spread of values: clear may never be said of a value Git refuses. The
        # reader is stricter than Git on purpose, so the reverse is not asserted.
        url = b'[remote "origin"]\n\turl = https://github.com/paper-kite/atlas\n'
        alphabet = [b"+", b"^", b":", b"*", b"@", b"refs", b"/", b".", b"..", b".lock", b"x", b"@{"]
        values = {
            b"+refs/heads/*:refs/remotes/origin/*",
            b"^refs/heads/x",
            b"refs/heads/*:refs/remotes/origin/",
            b"a:b:c",
            b"",
        }
        for first in alphabet:
            for second in alphabet:
                for third in alphabet:
                    values.add(first + second + third)
        for key, push in ((b"fetch", False), (b"push", True)):
            for value in sorted(values):
                if not git_config.refspec_clear(value, push=push):
                    continue
                self.origin_of(url + b"\t" + key + b" = " + value + b"\n")
                accepted = (
                    subprocess.run(
                        [GIT or "git", "remote", "get-url", "origin"],
                        cwd=self.repo,
                        check=False,
                        capture_output=True,
                        env={
                            **os.environ,
                            "GIT_CONFIG_GLOBAL": os.devnull,
                            "GIT_CONFIG_SYSTEM": os.devnull,
                        },
                    ).returncode
                    == 0
                )
                self.assertTrue(accepted, (key, value))


def rt_varint(value: int) -> bytes:
    """Git's ofs-delta varint, as `put_var_int` writes it."""
    out = [value & 0x7F]
    value >>= 7
    while value:
        value -= 1
        out.append(0x80 | (value & 0x7F))
        value >>= 7
    return bytes(reversed(out))


def rt_record(
    name: bytes, kind: int, value: bytes = b"", *, delta: int = 0, prefix: int = 0
) -> bytes:
    """One ref record. `name` is the suffix after `prefix` bytes of the record before it."""
    return rt_varint(prefix) + rt_varint(len(name) << 3 | kind) + name + rt_varint(delta) + value


def rt_symref(name: bytes, target: bytes, *, delta: int = 0) -> bytes:
    return rt_record(name, 3, rt_varint(len(target)) + target, delta=delta)


def rt_object(name: bytes, *, delta: int = 0, hash_len: int = 20) -> bytes:
    return rt_record(name, 1, b"\x11" * hash_len, delta=delta)


def rt_deleted(name: bytes, *, delta: int = 0) -> bytes:
    return rt_record(name, 0, delta=delta)


def rt_block(records: list[bytes], start: int, restarts: list[int] | None = None) -> bytes:
    """A ref block's body after its 4-byte header, for a block whose records begin at `start`."""
    offsets, length = [], 0
    for index, record in enumerate(records):
        if restarts is None or index in restarts:
            offsets.append(start + length)
        length += len(record)
    tail = b"".join(offset.to_bytes(3, "big") for offset in offsets)
    return b"".join(records) + tail + len(offsets).to_bytes(2, "big")


def rt_table(
    blocks: list[list[bytes]],
    *,
    low: int = 1,
    high: int = 1,
    version: int = 1,
    hash_id: bytes = b"sha1",
    block_size: int = 0,
    restarts: list[int] | None = None,
) -> bytes:
    """A reftable file of ref blocks, unaligned unless `block_size` pads each block but the last."""
    header = b"REFT" + bytes([version]) + block_size.to_bytes(3, "big")
    header += low.to_bytes(8, "big") + high.to_bytes(8, "big")
    if version == 2:
        header += hash_id
    data = header
    for index, records in enumerate(blocks):
        begin = 0 if index == 0 else len(data)
        body = rt_block(records, len(header) + 4 if index == 0 else 4, restarts)
        length = len(data) - begin + 4 + len(body)
        data += b"r" + length.to_bytes(3, "big") + body
        if block_size and index < len(blocks) - 1:
            data += bytes(begin + block_size - len(data))
    footer = header + bytes(40)
    return data + footer + zlib.crc32(footer).to_bytes(4, "big")


def rt_reseal(data: bytes, version: int = 1) -> bytes:
    """The same table with its footer CRC recomputed, so a test reaches the part it damaged."""
    size = 68 if version == 1 else 72
    footer = data[-size:-4]
    return data[:-size] + footer + zlib.crc32(footer).to_bytes(4, "big")


def rt_index_record(key: bytes, offset: int, *, prefix: int = 0) -> bytes:
    """One ref index record: the last name of the block at `offset`, after `prefix` bytes."""
    return rt_varint(prefix) + rt_varint(len(key) << 3) + key + rt_varint(offset)


def rt_block_starts(table: bytes) -> list[int]:
    """Where each ref block of an unaligned `rt_table` starts."""
    starts, pos = [], 0
    while table[24 if pos == 0 else pos] == ord("r"):
        starts.append(pos)
        start = 24 if pos == 0 else pos
        pos += int.from_bytes(table[start + 1 : start + 4], "big")
    return starts


def rt_indexed(
    table: bytes, records: list[bytes], trailer: bytes = b"", restarts: list[int] | None = None
) -> bytes:
    """A version 1 `table`'s ref blocks, one ref index block of `records`, then `trailer`."""
    refs = table[:-68]
    body = rt_block(records, 4, restarts)
    index = b"i" + (4 + len(body)).to_bytes(3, "big") + body
    footer = table[:24] + len(refs).to_bytes(8, "big") + bytes(32)
    return refs + index + trailer + footer + zlib.crc32(footer).to_bytes(4, "big")


@contextlib.contextmanager
def rt_counted_work(limit: int, records: int | None = None) -> Iterator[list[int]]:
    """Count the work stack reads do as their budget charges it: the bytes of every name built,
    plus the flat charge per record, and the number of charges.

    The tests that use it hold a read to bounded work, which a loaded machine cannot stretch the
    way it stretches a time. Past `limit` bytes, or `records` charges, the read fails at once
    rather than running on.
    """
    spent = [0, 0]
    charge = reftable._Budget.spend

    def counting(budget: reftable._Budget, name: bytes) -> None:
        spent[0] += len(name) + reftable._RECORD_COST
        spent[1] += 1
        if spent[0] > limit or (records is not None and spent[1] > records):
            message = f"{spent[0]} bytes in {spent[1]} charges, past the bound"
            raise AssertionError(message)
        charge(budget, name)

    with mock.patch.object(reftable._Budget, "spend", counting):
        yield spent


class RtCountedBytes(bytes):
    """A table that counts how often a read looks at it by index or slice."""

    looks = 0

    def __getitem__(self, key: Any) -> Any:
        RtCountedBytes.looks += 1
        return super().__getitem__(key)


def rt_head(tables: list[bytes], hash_len: int = 20) -> reftable.Head | None:
    """What `HEAD` holds in a stack, in a repository of `hash_len`-byte object names."""
    return reftable.head(tables, hash_len)


BRANCH_HEAD = rt_symref(b"HEAD", b"refs/heads/1180-links")
BRANCH = reftable.Head(b"refs/heads/1180-links")


class ReftableFormatTest(unittest.TestCase):
    """Git's reftable format, read only as far as `HEAD`, on tables built byte by byte."""

    def test_a_head_naming_a_branch_reads_as_that_symbolic_ref(self) -> None:
        self.assertEqual(BRANCH, rt_head([rt_table([[BRANCH_HEAD]])]))

    def test_a_head_naming_an_object_reads_as_detached(self) -> None:
        for record in (rt_object(b"HEAD"), rt_record(b"HEAD", 2, b"\x22" * 40)):
            with self.subTest(record=record):
                self.assertEqual(reftable.Head(None), rt_head([rt_table([[record]])]))

    def test_a_sha256_table_reads_its_thirty_two_byte_object_names(self) -> None:
        records = [BRANCH_HEAD, rt_object(b"refs/heads/1180-links", hash_len=32)]
        table = rt_table([records], version=2, hash_id=b"s256")
        self.assertEqual(BRANCH, rt_head([table], 32))
        detached = rt_table([[rt_object(b"HEAD", hash_len=32)]], version=2, hash_id=b"s256")
        self.assertEqual(reftable.Head(None), rt_head([detached], 32))
        # Read as SHA-1, the same bytes no longer line up.
        short = rt_table([[rt_object(b"HEAD", hash_len=32), BRANCH_HEAD]], version=1)
        self.assertIsNone(rt_head([short]))

    def test_the_newest_table_that_holds_head_decides(self) -> None:
        old = rt_table([[rt_symref(b"HEAD", b"refs/heads/main")]], low=1, high=3)
        new = rt_table([[BRANCH_HEAD]], low=4, high=4)
        self.assertEqual(BRANCH, rt_head([old, new]))
        self.assertEqual(reftable.Head(b"refs/heads/main"), rt_head([old]))
        # A newer table that does not mention HEAD leaves the older one's answer.
        other = rt_table([[rt_object(b"refs/heads/zz")]], low=5, high=5)
        self.assertEqual(BRANCH, rt_head([old, new, other]))

    def test_a_deletion_of_head_in_a_newer_table_cannot_tell(self) -> None:
        old = rt_table([[BRANCH_HEAD]], low=1, high=1)
        gone = rt_table([[rt_deleted(b"HEAD")]], low=2, high=2)
        self.assertIsNone(rt_head([old, gone]))
        # A deletion of another ref is read through.
        branch = rt_table([[rt_deleted(b"refs/heads/old")]], low=2, high=2)
        self.assertEqual(BRANCH, rt_head([old, branch]))

    def test_tables_out_of_update_index_order_cannot_tell(self) -> None:
        first = rt_table([[rt_symref(b"HEAD", b"refs/heads/main")]], low=1, high=3)
        for label, second in (
            ("older", rt_table([[BRANCH_HEAD]], low=1, high=1)),
            ("overlapping", rt_table([[BRANCH_HEAD]], low=3, high=4)),
            ("backwards", rt_table([[BRANCH_HEAD]], low=5, high=4)),
        ):
            with self.subTest(label=label):
                self.assertIsNone(rt_head([first, second]))
        self.assertEqual(BRANCH, rt_head([first, rt_table([[BRANCH_HEAD]], low=4, high=4)]))

    def test_a_record_whose_update_index_falls_outside_its_table_cannot_tell(self) -> None:
        self.assertEqual(
            BRANCH,
            rt_head([rt_table([[rt_symref(b"HEAD", BRANCH.target or b"", delta=2)]], high=3)]),
        )
        late = rt_symref(b"HEAD", b"refs/heads/1180-links", delta=3)
        self.assertIsNone(rt_head([rt_table([[late]], low=1, high=3)]))

    def test_a_table_of_another_hash_than_the_repository_s_cannot_tell(self) -> None:
        # Git refuses a stack holding a table of another hash than the repository's.
        sha1 = rt_table([[BRANCH_HEAD]])
        sha256 = rt_table([[BRANCH_HEAD]], version=2, hash_id=b"s256")
        v2_sha1 = rt_table([[BRANCH_HEAD]], version=2, hash_id=b"sha1")
        for table, hash_len in ((sha1, 20), (sha256, 32), (v2_sha1, 20)):
            with self.subTest(header=table[:5], hash_len=hash_len):
                self.assertEqual(BRANCH, rt_head([table], hash_len))
                self.assertIsNone(rt_head([table], 52 - hash_len))

    def test_a_damaged_older_table_cannot_tell_though_a_newer_table_holds_head(self) -> None:
        # Git looks HEAD up in every table and fails if any of them fails.
        old = rt_table([[rt_symref(b"HEAD", b"refs/heads/main")]], low=1, high=1)
        other = rt_table([[rt_object(b"refs/heads/zz")]], low=1, high=1)
        new = rt_table([[BRANCH_HEAD]], low=2, high=2)
        for older in (old, other):
            with self.subTest(older=older[24:40]):
                self.assertEqual(BRANCH, rt_head([older, new]))
                block_end = int.from_bytes(older[25:28], "big")
                damaged = older[: block_end - 2] + b"\xff\xff" + older[block_end:]
                self.assertIsNone(rt_head([damaged, new]))

    def test_the_block_after_head_s_block_is_read_as_git_reads_on_into_it(self) -> None:
        # Git's lookup peeks at the next block's first name, and reads on into that block for
        # the record after HEAD: a block there that Git would refuse or move into cannot tell.
        later = [rt_object(b"refs/heads/1180-links"), rt_object(b"refs/heads/main")]
        for label, older in (("newest", []), ("older", [rt_table([[BRANCH_HEAD]], high=1)])):
            table = rt_table([[rt_symref(b"HEAD", b"refs/heads/main")], later], low=2, high=2)
            second = int.from_bytes(table[25:28], "big")
            name = table.index(b"refs/heads/1180-links", second)
            for change, (offset, byte) in (
                ("no block type", (second, b"*")),
                ("a log block's type", (second, b"g")),
                ("a first name before HEAD", (name, b"A")),
                ("no restart points", (len(table) - 68 - 1, b"\x00")),
            ):
                with self.subTest(table=label, change=change):
                    stack = [*older, table]
                    self.assertEqual(reftable.Head(b"refs/heads/main"), rt_head(stack))
                    damaged = table[:offset] + byte + table[offset + 1 :]
                    if change == "a log block's type":
                        # Git ends the refs at a block of another type, as Compass does.
                        self.assertEqual(
                            reftable.Head(b"refs/heads/main"), rt_head([*older, damaged])
                        )
                    else:
                        self.assertIsNone(rt_head([*older, damaged]))

    def test_a_ref_index_sending_git_to_head_s_block_reads_head(self) -> None:
        table = rt_table(
            [[rt_object(b"AUTO_MERGE"), BRANCH_HEAD], [rt_object(b"refs/heads/1180-links")]]
        )
        first, second = rt_block_starts(table)
        last = b"refs/heads/1180-links"
        records = [rt_index_record(b"HEAD", first), rt_index_record(last, second)]
        self.assertEqual(BRANCH, rt_head([rt_indexed(table, records)]))
        # An index that sends Git's lookup to another block than HEAD's cannot tell.
        for wrong in (
            [rt_index_record(b"HEAD", second), rt_index_record(last, second)],
            [rt_index_record(b"AUTO", first), rt_index_record(last, second)],
            [rt_index_record(b"AUTO", first)],
        ):
            with self.subTest(wrong=wrong):
                self.assertIsNone(rt_head([rt_indexed(table, wrong)]))

    def test_ref_index_keys_out_of_order_cannot_tell(self) -> None:
        # Git binary-searches the restart points, so with keys out of order it takes another
        # record than the first at or past HEAD: here the last, and Git reads `main`.
        older = rt_table([[rt_symref(b"HEAD", b"refs/heads/main")]], low=1, high=1)
        table = rt_table(
            [[rt_object(b"AUTO_MERGE"), BRANCH_HEAD], [rt_object(b"refs/heads/1180-links")]],
            low=2,
            high=2,
        )
        first, second = rt_block_starts(table)
        records = [
            rt_index_record(b"A", second),
            rt_index_record(b"HEAD", first),
            rt_index_record(b"B", second),
            rt_index_record(b"refs/heads/1180-links", second),
        ]
        self.assertIsNone(rt_head([older, rt_indexed(table, records)]))

    def test_an_indexed_table_whose_blocks_never_reach_head_cannot_tell(self) -> None:
        # Git follows the index, which can point at a block holding HEAD that the ref blocks
        # never reach: here one after the index, so Git reads `1180-links`, not `main`.
        older = rt_table([[rt_symref(b"HEAD", b"refs/heads/main")]], low=1, high=1)
        table = rt_table([[rt_object(b"AUTO_MERGE")]], low=2, high=2)
        body = rt_block([BRANCH_HEAD], 4)
        hidden = b"r" + (4 + len(body)).to_bytes(3, "big") + body
        index = rt_indexed(table, [rt_index_record(b"HEAD", 0)])
        offset = len(index) - 68
        data = rt_indexed(table, [rt_index_record(b"HEAD", offset)], hidden)
        self.assertEqual(offset, data.index(hidden))
        self.assertIsNone(rt_head([older, data]))

    def test_a_branch_past_every_ref_of_an_indexed_table_is_read_from_an_older_table(
        self,
    ) -> None:
        # Git's indexed lookup runs off the top of the newer table's index and reports that
        # table does not hold the branch, so the older table's record decides.
        zzz, b5 = b"refs/heads/zzz", b"refs/heads/b5"
        older = rt_table([[rt_symref(zzz, b5)]], low=1, high=1)
        table = rt_table(
            [[rt_object(b"refs/heads/a1")], [rt_object(b"refs/heads/a2")]], low=2, high=2
        )
        first, second = rt_block_starts(table)
        a1, a2 = rt_index_record(b"refs/heads/a1", first), rt_index_record(b"refs/heads/a2", second)
        self.assertEqual(
            reftable.Ref(True, b5), reftable.ref([older, rt_indexed(table, [a1, a2])], 20, zzz)
        )
        self.assertEqual(
            reftable.Ref(False, None), reftable.ref([rt_indexed(table, [a1, a2])], 20, zzz)
        )
        # An index that sends that lookup to a block the ref blocks never reach cannot tell.
        sends = rt_index_record(b"refs/heads/zzzz", second)
        self.assertIsNone(reftable.ref([older, rt_indexed(table, [a1, sends])], 20, zzz))

    def test_an_index_that_runs_off_below_its_top_level_cannot_tell(self) -> None:
        zzz, b5 = b"refs/heads/zzz", b"refs/heads/b5"
        older = rt_table([[rt_symref(zzz, b5)]], low=1, high=1)
        table = rt_table(
            [[rt_object(b"refs/heads/a1")], [rt_object(b"refs/heads/a2")]], low=2, high=2
        )
        first, second = rt_block_starts(table)
        refs = table[:-68]

        def index_block(*records: bytes) -> bytes:
            body = rt_block(list(records), 4)
            return b"i" + (4 + len(body)).to_bytes(3, "big") + body

        def sealed(blocks: bytes, root: int) -> bytes:
            footer = table[:24] + root.to_bytes(8, "big") + bytes(32)
            return refs + blocks + footer + zlib.crc32(footer).to_bytes(4, "big")

        lower = index_block(
            rt_index_record(b"refs/heads/a1", first), rt_index_record(b"refs/heads/a2", second)
        )
        # The root's key says its lower block reaches `zzz`; that block's keys do not.
        root = index_block(rt_index_record(b"refs/heads/zzzz", len(refs)))
        two_levels = sealed(lower + root, len(refs) + len(lower))
        self.assertIsNone(reftable.ref([older, two_levels], 20, zzz))
        # Two top-level blocks: Git moves on into the second, whose key sends it to a block
        # the ref blocks never reach.
        top = index_block(rt_index_record(b"refs/heads/a1", first))
        following = index_block(rt_index_record(b"refs/heads/zzzz", second))
        self.assertIsNone(reftable.ref([older, sealed(top + following, len(refs))], 20, zzz))

    def test_obj_blocks_without_an_abbreviation_length_cannot_tell(self) -> None:
        # Git refuses a table whose footer places obj blocks with an abbreviation length of 0.
        table = rt_table([[BRANCH_HEAD]])
        header, refs = table[:24], table[:-68]
        for length, expected in ((4, BRANCH), (0, None)):
            with self.subTest(length=length):
                footer = header + bytes(8) + (len(refs) << 5 | length).to_bytes(8, "big")
                footer += bytes(24)
                obj = b"o\x00\x00\x06\x00\x00"
                data = refs + obj + footer + zlib.crc32(footer).to_bytes(4, "big")
                self.assertEqual(expected, rt_head([data]))

    def test_tables_of_different_hashes_cannot_tell(self) -> None:
        sha1 = rt_table([[rt_symref(b"HEAD", b"refs/heads/main")]], low=1, high=1)
        sha256 = rt_table([[BRANCH_HEAD]], low=2, high=2, version=2, hash_id=b"s256")
        self.assertIsNone(rt_head([sha1, sha256]))

    def test_a_prefix_compressed_head_record_is_found(self) -> None:
        records = [
            rt_object(b"HEAC"),
            rt_record(b"D", 3, rt_varint(21) + b"refs/heads/1180-links", prefix=3),
        ]
        self.assertEqual(BRANCH, rt_head([rt_table([records], restarts=[0])]))
        # A prefix longer than the name before it is a table this read cannot place.
        wrong = [rt_object(b"HEAC"), rt_record(b"EAD", 3, rt_varint(4) + b"refs", prefix=5)]
        self.assertIsNone(rt_head([rt_table([wrong], restarts=[0])]))
        # A restart point must hold a full name.
        self.assertIsNone(rt_head([rt_table([records], restarts=[0, 1])]))

    def test_head_in_a_later_aligned_block_is_found_past_the_padding(self) -> None:
        names = [b"AUTO_%03d" % index for index in range(12)]
        first = [rt_object(name) for name in names]
        table = rt_table([first, [BRANCH_HEAD]], block_size=512)
        self.assertGreater(len(table), 512)
        self.assertEqual(BRANCH, rt_head([table]))
        # The padding must be NUL bytes.
        padded = bytearray(table)
        padded[500] = 1
        self.assertIsNone(rt_head([bytes(padded)]))
        # Unaligned, the second block follows the first directly.
        self.assertEqual(BRANCH, rt_head([rt_table([first, [BRANCH_HEAD]])]))

    def test_names_out_of_order_or_repeated_cannot_tell(self) -> None:
        for records in (
            [BRANCH_HEAD, rt_object(b"AUTO_MERGE")],
            [BRANCH_HEAD, BRANCH_HEAD],
        ):
            with self.subTest(records=records):
                self.assertIsNone(rt_head([rt_table([records])]))
        across = rt_table([[rt_object(b"ORIG_HEAD")], [BRANCH_HEAD]])
        self.assertIsNone(rt_head([across]))

    def test_a_log_only_table_holds_no_head_and_is_read_through(self) -> None:
        old = rt_table([[BRANCH_HEAD]], low=1, high=1)
        header = rt_table([], low=2, high=2)[:24]
        # A log block's bytes are never inflated: only its type says the table holds no refs.
        log = b"g\x00\x00\x10" + b"\x78\x9c" + bytes(10)
        for position in (0, 24):
            with self.subTest(position=position):
                footer = header + bytes(24) + position.to_bytes(8, "big") + bytes(8)
                only = header + log + footer + zlib.crc32(footer).to_bytes(4, "big")
                self.assertEqual(BRANCH, rt_head([old, only]))
        footer = header + bytes(24) + (30).to_bytes(8, "big") + bytes(8)
        moved = header + log + footer + zlib.crc32(footer).to_bytes(4, "big")
        self.assertIsNone(rt_head([old, moved]))

    def test_an_empty_stack_or_a_table_without_head_cannot_tell(self) -> None:
        self.assertIsNone(rt_head([]))
        self.assertIsNone(rt_head([rt_table([])]))
        # An empty table above the one that holds HEAD changes nothing.
        empty = rt_table([], low=2, high=2)
        self.assertEqual(BRANCH, rt_head([rt_table([[BRANCH_HEAD]]), empty]))
        self.assertIsNone(rt_head([rt_table([[rt_object(b"refs/heads/main")]])]))

    def test_a_stack_over_the_table_cap_cannot_tell(self) -> None:
        tables = [
            rt_table([[BRANCH_HEAD]], low=index, high=index)
            for index in range(1, reftable.MAX_TABLES + 2)
        ]
        self.assertIsNone(rt_head(tables))
        self.assertEqual(BRANCH, rt_head(tables[: reftable.MAX_TABLES]))

    def test_table_names_are_plain_names_inside_the_reftable_folder(self) -> None:
        self.assertEqual(
            ("0x000000000001-0x000000000004-8ee2d23a.ref", "b.ref"),
            reftable.table_names(b"0x000000000001-0x000000000004-8ee2d23a.ref\n\nb.ref\n"),
        )
        self.assertEqual((), reftable.table_names(b""))
        for listing in (
            b"../config\n",
            b"/etc/hosts\n",
            b"sub/x.ref\n",
            b".\n",
            b"..\n",
            b".hidden.ref\n",
            b"a\x00b.ref\n",
            b"a b.ref\n",
            b"a.ref\r\n",
            b"caf\xc3\xa9.ref\n",
            b"x" * 256 + b"\n",
            b"".join(b"t%d.ref\n" % index for index in range(reftable.MAX_TABLES + 1)),
        ):
            with self.subTest(listing=listing[:40]):
                self.assertIsNone(reftable.table_names(listing))


class ReftableHostileInputTest(unittest.TestCase):
    """A damaged or hostile table is a table this read cannot place, and says so at once.

    "At once" is bounded work, counted as the budget charges it, never a time.
    """

    def setUp(self) -> None:
        self.good = rt_table(
            [[rt_object(b"AUTO_MERGE"), BRANCH_HEAD, rt_object(b"refs/heads/1180-links")]],
            high=2,
        )
        self.assertEqual(BRANCH, rt_head([self.good]))

    def unread(self, data: bytes) -> None:
        self.assertIsNone(rt_head([data]))

    def test_every_truncation_cannot_tell(self) -> None:
        block_end = int.from_bytes(self.good[25:28], "big")
        for size in range(len(self.good)):
            with self.subTest(size=size):
                self.unread(self.good[:size])
                resealed = rt_reseal(self.good[:size] + self.good[-68:])
                if size == block_end:
                    self.assertEqual(BRANCH, rt_head([resealed]))
                else:
                    # Short of the block's end, the block runs into the footer. Past it, Git
                    # reads the bytes after the block as the next block, and refuses them.
                    self.unread(resealed)
        self.unread(self.good + b"\x00")
        # Unaligned, even NUL bytes there are a block Git refuses.
        self.unread(rt_reseal(self.good[:block_end] + bytes(8) + self.good[-68:]))
        # In a table of 4 KB blocks, NUL bytes after the block are its padding.
        aligned = rt_table(
            [[rt_object(b"AUTO_MERGE"), BRANCH_HEAD, rt_object(b"refs/heads/1180-links")]],
            high=2,
            block_size=4096,
        )
        tail = aligned[-68:]
        for padding in (1, 4096 - block_end):
            with self.subTest(padding=padding):
                padded = rt_reseal(aligned[:block_end] + bytes(padding) + tail)
                self.assertEqual(BRANCH, rt_head([padded]))

    def test_a_bad_magic_version_or_checksum_cannot_tell(self) -> None:
        for offset, byte in ((0, b"X"), (3, b"S"), (4, b"\x00"), (4, b"\x03"), (4, b"\x02")):
            with self.subTest(offset=offset, byte=byte):
                damaged = self.good[:offset] + byte + self.good[offset + 1 :]
                self.unread(damaged)
                self.unread(rt_reseal(damaged[:-68] + damaged[:24] + damaged[-44:]))
        crc = bytearray(self.good)
        crc[-1] ^= 1
        self.unread(bytes(crc))
        # A footer that disagrees with the header, even sealed, is not the same table.
        footer = bytearray(self.good)
        footer[-68 + 23] = 9
        self.unread(rt_reseal(bytes(footer)))
        self.unread(rt_table([[BRANCH_HEAD]], version=2, hash_id=b"md5!"))

    def test_out_of_range_lengths_and_offsets_cannot_tell(self) -> None:
        block_len = int.from_bytes(self.good[25:28], "big")
        for length in (0, 4, 27, 29, block_len - 1, block_len + 1, len(self.good), 0xFFFFFF):
            with self.subTest(block_len=length):
                self.unread(self.good[:25] + length.to_bytes(3, "big") + self.good[28:])
        for position in range(5):
            # Each footer position pointing past the footer, or into the header.
            for value in (len(self.good), 2**58, 3):
                with self.subTest(position=position, value=value):
                    raw = value << 5 if position == 1 else value
                    footer = bytearray(self.good[-68:-4])
                    footer[24 + 8 * position : 32 + 8 * position] = raw.to_bytes(8, "big")
                    self.unread(rt_reseal(self.good[:-68] + bytes(footer) + bytes(4)))
        # A block that names a type other than a ref block where the refs begin.
        self.unread(self.good[:24] + b"g" + self.good[25:])
        self.unread(self.good[:24] + b"i" + self.good[25:])
        # A symbolic ref whose target runs past the block.
        long_target = rt_record(b"HEAD", 3, rt_varint(4000) + b"refs/heads/x")
        self.unread(rt_table([[long_target]]))
        # Reserved value types, with or without bytes after them.
        for kind in range(4, 8):
            for tail in (b"", b"x" * 40):
                with self.subTest(kind=kind, tail=tail[:1]):
                    self.unread(rt_table([[rt_record(b"HEAD", kind, tail)]]))
        # A section the footer places inside the ref block: the block would run past it.
        good = rt_table([[rt_object(b"AUTO_MERGE"), rt_symref(b"HEAD", b"refs/heads/g-1180")]])
        inside = good.index(b"g-1180")
        footer = bytearray(good[-68:-4])
        footer[24 + 24 : 24 + 32] = inside.to_bytes(8, "big")
        self.unread(rt_reseal(good[:-68] + bytes(footer) + bytes(4)))

    def test_huge_varints_cannot_tell(self) -> None:
        for varint in (b"\xff" * 9 + b"\x7f", b"\xff" * 64, b"\x80" * 12 + b"\x00", b"\xff"):
            for field in ("prefix", "suffix", "delta", "target"):
                with self.subTest(varint=varint[:4], field=field):
                    if field == "prefix":
                        record = varint + rt_varint(4 << 3 | 3) + b"HEAD" + b"\x00\x04refs"
                    elif field == "suffix":
                        record = b"\x00" + varint + b"HEAD"
                    elif field == "delta":
                        record = b"\x00" + rt_varint(4 << 3 | 3) + b"HEAD" + varint + b"\x04refs"
                    else:
                        record = b"\x00" + rt_varint(4 << 3 | 3) + b"HEAD\x00" + varint + b"refs"
                    self.unread(rt_table([[record]]))

    def test_a_varint_that_runs_on_through_the_block_cannot_tell_at_once(self) -> None:
        # Without a length cap each continuation byte would grow the value further, and the
        # work with it: this run is one block of continuation bytes. The read looks at a few
        # hundred bytes, not the run.
        for run in (b"\x80" * 200_000, b"\xff" * 200_000):
            with self.subTest(byte=run[:1]):
                record = b"\x00" + rt_varint(4 << 3 | 3) + b"HEAD" + run + b"\x00\x04refs"
                RtCountedBytes.looks = 0
                self.unread(RtCountedBytes(rt_table([[record]])))
                self.assertLess(RtCountedBytes.looks, 1000)

    def test_cyclic_overlapping_or_misplaced_restart_points_cannot_tell(self) -> None:
        records = [rt_object(b"AUTO_MERGE"), BRANCH_HEAD, rt_object(b"refs/heads/1180-links")]
        body = b"".join(records)
        starts = [28, 28 + len(records[0]), 28 + len(records[0]) + len(records[1])]
        for label, offsets in (
            ("descending", [starts[1], starts[0]]),
            ("repeated", [starts[0], starts[0]]),
            ("mid-record", [starts[0], starts[1] + 2]),
            ("before the records", [4, starts[0]]),
            ("into the restart table", [starts[0], 28 + len(body)]),
            ("past the block", [starts[0], 0xFFFFFF]),
            ("first record left out", [starts[1]]),
        ):
            with self.subTest(label=label):
                tail = b"".join(offset.to_bytes(3, "big") for offset in offsets)
                tail += len(offsets).to_bytes(2, "big")
                length = 28 + len(body) + len(tail)
                header = self.good[:24]
                block = b"r" + length.to_bytes(3, "big") + body + tail
                footer = header + bytes(40)
                self.unread(header + block + footer + zlib.crc32(footer).to_bytes(4, "big"))
        for count in (0, 0xFFFF):
            with self.subTest(count=count):
                damaged = bytearray(self.good)
                block_end = int.from_bytes(self.good[25:28], "big")
                damaged[block_end - 2 : block_end] = count.to_bytes(2, "big")
                self.unread(bytes(damaged))

    def test_a_prefix_chain_rebuilding_a_long_name_cannot_tell_at_once(self) -> None:
        # One 2 MB name, then records that each take the whole name before it and add a byte:
        # rebuilding every name took about 30 seconds for this one 4 MB table.
        length = 2 * 1024 * 1024
        records = [rt_record(b"A" * length, 0)]
        size = len(records[0])
        while size < 4 * 1024 * 1024 - 4096:
            records.append(rt_record(b"A", 0, prefix=length))
            size += len(records[-1])
            length += 1
        table = rt_table([records], restarts=[0])
        with rt_counted_work(reftable._WORK_BUDGET + len(table) + reftable._RECORD_COST):
            self.unread(table)

    def test_a_prefix_chain_in_a_ref_index_cannot_tell_at_once(self) -> None:
        length = 2 * 1024 * 1024
        records = [rt_index_record(b"H" * length, 0)]
        size = len(records[0])
        while size < 4 * 1024 * 1024 - 4096:
            records.append(rt_index_record(b"H", 0, prefix=length))
            size += len(records[-1])
            length += 1
        data = rt_indexed(rt_table([[BRANCH_HEAD]]), records, restarts=[0])
        with rt_counted_work(reftable._WORK_BUDGET + len(data) + reftable._RECORD_COST):
            self.unread(data)

    def test_a_ref_index_pointing_at_itself_cannot_tell_at_once(self) -> None:
        # Each index level sits before the one above it. Followed round, this loop would run
        # until the work bound stopped it, some hundred thousand records later.
        table = rt_table([[BRANCH_HEAD]])
        data = rt_indexed(table, [rt_index_record(b"HEAD", len(table) - 68)])
        with rt_counted_work(reftable._WORK_BUDGET, records=8):
            self.unread(data)

    def test_a_stack_of_tables_full_of_short_records_cannot_tell_at_once(self) -> None:
        # Two 4 MB tables of seven-byte records, every name before HEAD: read in full, the
        # budget would charge them about ten times over.
        records = [rt_record(b"A" + index.to_bytes(3, "big"), 0) for index in range(590_000)]
        tables = [
            rt_table([records], low=1, high=1, restarts=[0]),
            rt_table([records], low=2, high=2, restarts=[0]),
        ]
        self.assertGreater(sum(map(len, tables)), 8 * 1024 * 1024 - 300_000)
        with rt_counted_work(reftable._WORK_BUDGET + 4 + reftable._RECORD_COST):
            self.assertIsNone(rt_head(tables))


class ReftableScanTimeTest(unittest.TestCase):
    # Times one large read: work counted per record cannot see a scan that is quadratic in
    # the records before HEAD.
    REAL_TIME_TESTS = True

    def test_a_large_table_is_scanned_in_linear_time(self) -> None:
        # Many records before HEAD in one block, each a restart point.
        names = [b"A%07d" % index for index in range(20000)]
        table = rt_table([[*[rt_object(name) for name in names], BRANCH_HEAD]])
        started = time.monotonic()
        self.assertEqual(BRANCH, rt_head([table]))
        self.assertLess(time.monotonic() - started, 2.0)


def rt_two_head_stack(
    root: Path, name: str, branches: int, *init: str, block_size: int = 0
) -> Path:
    """A reftable repository whose newest table puts `HEAD` on `1180-links` among `branches`
    more branches, above an older table whose `HEAD` names `old`.

    Damage that makes Git pass over the newest table's `HEAD` shows as Git naming `old`.
    """
    repo = root / name
    git(root, "init", "-q", "--ref-format=reftable", "-b", "main", *init, str(repo))
    if block_size:
        git(repo, "config", "reftable.blockSize", str(block_size))
    git(repo, "commit", "-q", "--allow-empty", "-m", "Synthetic start")
    commit = git_quiet(repo, "rev-parse", "HEAD")
    git(repo, "branch", "old")
    git(repo, "symbolic-ref", "HEAD", "refs/heads/old")
    lines = [
        "option no-deref",
        "symref-update HEAD refs/heads/1180-links",
        f"create refs/heads/1180-links {commit}",
        *(f"create refs/heads/b{index} {commit}" for index in range(branches)),
    ]
    written = subprocess.run(
        [GIT or "git", "update-ref", "--stdin"],
        cwd=repo,
        input="\n".join(lines) + "\n",
        text=True,
        capture_output=True,
        check=False,
        env={**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull},
    )
    if written.returncode:
        raise unittest.SkipTest("This Git cannot update a symbolic ref in a transaction")
    return repo


def rt_stack_paths(repo: Path) -> list[Path]:
    folder = repo / ".git" / "reftable"
    return [folder / name for name in (folder / "tables.list").read_text().split()]


def rt_git_head(repo: Path) -> tuple[str | None, bool]:
    """`HEAD` as Git itself reads it, under Compass's branch rules.

    Git also looks up the branch `HEAD` names, and a branch that is itself a symbolic ref is a
    separate question from reading `HEAD`, so this asks for `HEAD` alone (`--no-recurse`).
    """
    environment = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}
    symbolic = subprocess.run(
        [GIT or "git", "symbolic-ref", "--no-recurse", "-q", "HEAD"],
        cwd=repo,
        capture_output=True,
        check=False,
        env=environment,
    )
    if symbolic.returncode == 0:
        return plan_checkouts._reftable_branch(reftable.Head(symbolic.stdout.rstrip(b"\n")))
    parsed = subprocess.run(
        [GIT or "git", "rev-parse", "-q", "--verify", "HEAD"],
        cwd=repo,
        capture_output=True,
        check=False,
        env=environment,
    )
    detached = symbolic.returncode == 1 and parsed.returncode == 0
    return (None, True) if detached else (None, False)


@unittest.skipIf(GIT is None or os.name == "nt", "Needs Git")
class ReftableGitLookupTest(unittest.TestCase):
    """Bytes Git's own lookup reads besides `HEAD`'s record decide which branch Git names."""

    def setUp(self) -> None:
        require_reftable(self)
        temp = tempfile.TemporaryDirectory(dir="/tmp" if sys.platform == "darwin" else None)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        keep_tables(self)
        self.originals: dict[Path, bytes] = {}
        self.addCleanup(self.restore)

    def restore(self) -> None:
        for path, data in self.originals.items():
            path.write_bytes(data)
        self.originals.clear()

    def damaged(self, repo: Path, index: int, offset: int, byte: int) -> tuple[str | None, bool]:
        """Damage one byte of one table: Compass's reading, after checking Git's against it."""
        paths = rt_stack_paths(repo)
        tables = [path.read_bytes() for path in paths]
        self.assertEqual(("1180-links", True), plan_checkouts._reftable_branch(rt_head(tables)))
        self.originals.setdefault(paths[index], tables[index])
        data = bytearray(tables[index])
        data[offset] = byte
        tables[index] = bytes(data)
        paths[index].write_bytes(tables[index])
        return plan_checkouts._reftable_branch(rt_head(tables))

    def test_a_damaged_ref_index_that_sends_git_to_an_older_table_cannot_tell(self) -> None:
        repo = rt_two_head_stack(self.root, "indexed", 3000)
        newest = rt_stack_paths(repo)[-1].read_bytes()
        root = int.from_bytes(newest[-68 + 24 : -68 + 32], "big")
        self.assertEqual(ord("i"), newest[root], git_version())
        # The first index record's key, rewritten to sort before HEAD: Git's lookup then goes
        # to the second ref block, finds no HEAD in this table, and takes the older table's.
        _, suffix = reftable._varint(
            newest, reftable._varint(newest, root + 4, root + 8)[1], root + 16
        )
        self.assertEqual(ord("r"), newest[suffix], git_version())
        self.assertEqual((None, False), self.damaged(repo, -1, suffix, ord("A")))
        self.assertEqual(("old", True), rt_git_head(repo))

    def test_a_damaged_block_after_head_s_block_cannot_tell(self) -> None:
        repo = rt_two_head_stack(self.root, "blocks", 300)
        newest = rt_stack_paths(repo)[-1].read_bytes()
        self.assertEqual(0, int.from_bytes(newest[-68 + 24 : -68 + 32], "big"), git_version())
        self.assertEqual(ord("r"), newest[4096], git_version())
        _, suffix = reftable._varint(newest, reftable._varint(newest, 4100, 4104)[1], 4108)
        for offset, byte, expected in (
            # The second block's first name sorts before HEAD: Git moves into that block.
            (suffix, 28, ("old", True)),
            # The second block's type is no block type: Git refuses the table.
            (4096, ord("*"), (None, False)),
        ):
            with self.subTest(offset=offset):
                self.assertEqual((None, False), self.damaged(repo, -1, offset, byte))
                self.assertEqual(expected, rt_git_head(repo))
                self.restore()

    def test_a_damaged_second_top_level_index_block_cannot_tell(self) -> None:
        # In 256-byte blocks, 500 branches take a ref index of two blocks at its top level.
        # Git peeks at the second one's first key, and moves into it when that key sorts at or
        # before HEAD.
        repo = rt_two_head_stack(self.root, "wide", 500, block_size=256)
        newest = rt_stack_paths(repo)[-1].read_bytes()
        second = int.from_bytes(newest[-68 + 24 : -68 + 32], "big") + 256
        self.assertEqual(ord("i"), newest[second], git_version())
        _, suffix = reftable._varint(
            newest, reftable._varint(newest, second + 4, second + 8)[1], second + 16
        )
        self.assertEqual(ord("r"), newest[suffix], git_version())
        self.assertEqual((None, False), self.damaged(repo, -1, suffix, ord("A")))
        self.assertEqual(("old", True), rt_git_head(repo))

    def test_a_damaged_older_table_cannot_tell_below_a_newer_head(self) -> None:
        repo = rt_two_head_stack(self.root, "older", 300)
        oldest = rt_stack_paths(repo)[0].read_bytes()
        block_end = int.from_bytes(oldest[25:28], "big")
        # The oldest table's restart count: Git looks HEAD up there too, and refuses it.
        self.assertEqual((None, False), self.damaged(repo, 0, block_end - 1, 0xFF))
        self.assertEqual((None, False), rt_git_head(repo))


@unittest.skipIf(GIT is None or os.name == "nt", "Needs Git and POSIX directory descriptors")
class ReftableCheckoutTest(unittest.TestCase):
    """A reftable checkout's branch, read from its tables the way Git reads it."""

    ATLAS = ("github.com", "paper-kite/atlas")

    def setUp(self) -> None:
        require_reftable(self)
        temp = tempfile.TemporaryDirectory(dir="/tmp" if sys.platform == "darwin" else None)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.repo = self.root / "atlas"
        keep_tables(self)
        git(self.root, "init", "-q", "--ref-format=reftable", "-b", "main", str(self.repo))
        git(self.repo, "commit", "-q", "--allow-empty", "-m", "Synthetic start")
        git(self.repo, "remote", "add", "origin", "https://github.com/paper-kite/atlas.git")
        self.gitdir = self.repo / ".git"
        self.policy = plan_files.PlanPathPolicy()

    def read(
        self, path: Path, policy: plan_files.PlanPathPolicy | None = None
    ) -> tuple[str | None, bool, tuple[str, str] | None] | None:
        found = plan_checkouts.plan_session_checkout(str(path), policy or self.policy)
        return None if found is None else (found.branch, found.branch_read, found.origin)

    def tables(self, gitdir: Path | None = None) -> list[Path]:
        folder = (gitdir or self.gitdir) / "reftable"
        return [folder / name for name in (folder / "tables.list").read_text().split()]

    def append_table(self, *records: bytes) -> None:
        """A newer table on top of the stack, as a writer Compass does not know might add."""
        last = self.tables()[-1].read_bytes()
        index = int.from_bytes(last[16:24], "big") + 1
        name = f"0x{index:012x}-0x{index:012x}-c0ffee00.ref"
        (self.gitdir / "reftable" / name).write_bytes(
            rt_table([list(records)], low=index, high=index)
        )
        with (self.gitdir / "reftable" / "tables.list").open("a") as listing:
            listing.write(name + "\n")

    def test_a_person_on_a_reftable_branch_naming_an_issue_has_that_branch_read(self) -> None:
        git(self.repo, "switch", "-q", "-c", "jared/1180-links")
        (self.repo / "deep" / "er").mkdir(parents=True)
        self.assertEqual(b"ref: refs/heads/.invalid\n", (self.gitdir / "HEAD").read_bytes())
        for folder in (self.repo, self.repo / "deep" / "er"):
            with self.subTest(folder=folder):
                self.assertEqual(("jared/1180-links", True, self.ATLAS), self.read(folder))

    def test_switching_branches_in_a_reftable_checkout_reads_each_branch_in_turn(self) -> None:
        for branch, create in (("1180-links", True), ("ORC-3-catalogue", True), ("main", False)):
            with self.subTest(branch=branch):
                git(self.repo, "switch", "-q", *(("-c",) if create else ()), branch)
                self.assertEqual(branch, git_quiet(self.repo, "branch", "--show-current"))
                self.assertEqual((branch, True, self.ATLAS), self.read(self.repo))

    def test_a_detached_head_in_a_reftable_checkout_is_no_branch_evidence(self) -> None:
        git(self.repo, "switch", "-q", "--detach")
        self.assertEqual(
            plan_checkouts.PlanCheckout(None),
            plan_checkouts.plan_session_checkout(str(self.repo), self.policy),
        )

    def test_a_commit_id_in_the_head_file_of_a_reftable_checkout_leaves_its_branch_unread(
        self,
    ) -> None:
        git(self.repo, "switch", "-q", "-c", "1180-links")
        commit = git_quiet(self.repo, "rev-parse", "HEAD")
        # Git never writes this, and ignores the file: the stack says the checkout is on a branch.
        (self.gitdir / "HEAD").write_text(commit + "\n")
        self.assertEqual("1180-links", git_quiet(self.repo, "branch", "--show-current"))
        self.assertEqual((None, False, None), self.read(self.repo))
        # The same with a SHA-256 length name, and with no newline.
        for text in (commit + commit[:24] + "\n", commit):
            with self.subTest(text=text):
                (self.gitdir / "HEAD").write_text(text)
                self.assertEqual((None, False, None), self.read(self.repo))

    def test_a_commit_id_in_a_linked_reftable_worktrees_head_file_leaves_its_branch_unread(
        self,
    ) -> None:
        worktree = self.root / "wt"
        git(self.repo, "worktree", "add", "-q", "-b", "jared/1180-links", str(worktree))
        commit = git_quiet(worktree, "rev-parse", "HEAD")
        (next((self.gitdir / "worktrees").iterdir()) / "HEAD").write_text(commit + "\n")
        self.assertEqual("jared/1180-links", git_quiet(worktree, "branch", "--show-current"))
        self.assertEqual((None, False, None), self.read(worktree))
        self.assertEqual(("main", True, self.ATLAS), self.read(self.repo))

    def test_a_reftable_entry_that_is_a_link_still_leaves_a_detached_head_unread(self) -> None:
        commit = git_quiet(self.repo, "rev-parse", "HEAD")
        (self.gitdir / "HEAD").write_text(commit + "\n")
        folder = self.gitdir / "reftable"
        moved = self.gitdir / "reftable-moved"
        folder.rename(moved)
        folder.symlink_to(moved)
        self.assertEqual((None, False, None), self.read(self.repo))

    def test_a_reftable_branch_is_read_across_several_tables_and_after_compaction(self) -> None:
        git(self.repo, "switch", "-q", "-c", "1180-links")
        for name in ("a", "b", "c"):
            git(self.repo, "branch", name)
        self.assertGreater(len(self.tables()), 1)
        self.assertEqual(("1180-links", True, self.ATLAS), self.read(self.repo))
        git(self.repo, "pack-refs", "--all")
        self.assertEqual(1, len(self.tables()))
        self.assertEqual(("1180-links", True, self.ATLAS), self.read(self.repo))

    def test_a_reftable_with_many_ref_blocks_and_an_index_reads_its_branch(self) -> None:
        git(self.repo, "switch", "-q", "-c", "1180-links")
        commit = git_quiet(self.repo, "rev-parse", "HEAD")
        lines = "".join(f"create refs/tags/t{index:05d} {commit}\n" for index in range(4000))
        subprocess.run(
            [GIT or "git", "update-ref", "--stdin"],
            cwd=self.repo,
            input=lines,
            text=True,
            check=True,
            env={**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull},
        )
        git(self.repo, "pack-refs", "--all")
        (table,) = self.tables()
        data = table.read_bytes()
        self.assertGreater(len(data), 8 * 4096, git_version())
        # The footer names a ref index: the table has more ref blocks than a reader would scan.
        self.assertGreater(int.from_bytes(data[-68 + 24 : -68 + 32], "big"), 0, git_version())
        self.assertEqual(("1180-links", True, self.ATLAS), self.read(self.repo))

    def test_a_deleted_ref_is_read_through_and_a_deleted_head_cannot_tell(self) -> None:
        git(self.repo, "switch", "-q", "-c", "1180-links")
        git(self.repo, "branch", "gone")
        git(self.repo, "branch", "-q", "-D", "gone")
        self.assertEqual(("1180-links", True, self.ATLAS), self.read(self.repo))
        self.append_table(rt_deleted(b"HEAD"))
        self.assertEqual("", git_quiet(self.repo, "branch", "--show-current"))
        self.assertEqual((None, False, self.ATLAS), self.read(self.repo))

    def test_a_linked_worktree_of_a_reftable_repository_reads_its_own_head(self) -> None:
        git(self.repo, "switch", "-q", "-c", "1180-links")
        worktree = self.root / "wt"
        git(self.repo, "worktree", "add", "-q", "-b", "ORC-3-catalogue", str(worktree))
        own = self.gitdir / "worktrees" / "wt"
        self.assertTrue((own / "reftable" / "tables.list").is_file())
        self.assertEqual(b"ref: refs/heads/.invalid\n", (own / "HEAD").read_bytes())
        self.assertEqual(("ORC-3-catalogue", True, self.ATLAS), self.read(worktree))
        self.assertEqual(("1180-links", True, self.ATLAS), self.read(self.repo))
        git(worktree, "switch", "-q", "-c", "1181-next")
        self.assertEqual(("1181-next", True, self.ATLAS), self.read(worktree))
        self.assertEqual(("1180-links", True, self.ATLAS), self.read(self.repo))

    def test_a_long_reftable_branch_name_is_read_whole(self) -> None:
        name = "1180-" + "long-" * 80 + "links"
        git(self.repo, "switch", "-q", "-c", name)
        self.assertEqual((name, True, self.ATLAS), self.read(self.repo))

    def test_a_reftable_head_naming_a_branch_git_would_refuse_is_unread_and_keeps_its_origin(
        self,
    ) -> None:
        for target in (
            b"refs/heads/.invalid",
            b"refs/heads/a..b",
            b"refs/heads/topic.lock",
            b"refs/heads/bad\x01name",
            b"refs/heads/caf\xe9",
            b"refs/heads/",
            b"refs/remotes/origin/main",
            b"HEAD",
        ):
            with self.subTest(target=target):
                self.append_table(rt_symref(b"HEAD", target))
                self.assertEqual((None, False, self.ATLAS), self.read(self.repo))
        self.append_table(rt_symref(b"HEAD", b"refs/heads/ORC-3-catalogue"))
        self.assertEqual("ORC-3-catalogue", git_quiet(self.repo, "branch", "--show-current"))
        self.assertEqual(("ORC-3-catalogue", True, self.ATLAS), self.read(self.repo))

    def test_a_linked_reftable_folder_list_or_table_is_not_followed(self) -> None:
        git(self.repo, "switch", "-q", "-c", "1180-links")
        folder = self.gitdir / "reftable"
        moved = self.root / "elsewhere"
        for label, original in (
            ("folder", folder),
            ("list", folder / "tables.list"),
            ("table", self.tables()[-1]),
        ):
            with self.subTest(label=label):
                original.rename(moved)
                original.symlink_to(moved)
                self.assertEqual("1180-links", git_quiet(self.repo, "branch", "--show-current"))
                self.assertEqual((None, False, self.ATLAS), self.read(self.repo))
                original.unlink()
                moved.rename(original)
                self.assertEqual(("1180-links", True, self.ATLAS), self.read(self.repo))
        table = self.tables()[-1]
        os.link(table, self.root / "second-name")
        self.assertEqual((None, False, self.ATLAS), self.read(self.repo))

    def test_a_private_reftable_folder_is_not_read(self) -> None:
        git(self.repo, "switch", "-q", "-c", "1180-links")
        private = plan_files.PlanPathPolicy(
            private_ids=plan_files.plan_private_identities((str(self.gitdir / "reftable"),))
        )
        self.assertEqual((None, False, self.ATLAS), self.read(self.repo, private))
        marked = plan_files.PlanPathPolicy(
            marked_name=sources.Privacy((sources.Marker("reftable", "component"),), ()).marked
        )
        self.assertEqual((None, False, self.ATLAS), self.read(self.repo, marked))

    def test_the_config_decides_the_ref_storage_not_the_head_file(self) -> None:
        git(self.repo, "switch", "-q", "-c", "1180-links")
        head = self.gitdir / "HEAD"
        head.write_bytes(b"ref: refs/heads/9999-decoy\n")
        # Git reads the tables, never the HEAD file, in a reftable repository.
        self.assertEqual("1180-links", git_quiet(self.repo, "branch", "--show-current"))
        self.assertEqual(("1180-links", True, self.ATLAS), self.read(self.repo))
        head.write_bytes(b"ref: refs/heads/.invalid\n")
        config = self.gitdir / "config"
        original = config.read_bytes()
        for label, change in (
            ("another location", b"reftable://elsewhere"),
            ("another spelling", b"Reftable"),
            ("a comment", b"reftable ; note"),
            ("files", b"files"),
        ):
            with self.subTest(label=label):
                config.write_bytes(
                    original.replace(b"refstorage = reftable", b"refstorage = " + change)
                )
                self.assertEqual((None, False, self.ATLAS), self.read(self.repo))
                if change != b"files":
                    # A storage Git would not take leaves even a plain HEAD file unread.
                    head.write_bytes(b"ref: refs/heads/9999-decoy\n")
                    self.assertEqual((None, False, self.ATLAS), self.read(self.repo))
                    head.write_bytes(b"ref: refs/heads/.invalid\n")
        config.write_bytes(
            original.replace(b"repositoryformatversion = 1", b"repositoryformatversion = 0")
        )
        self.assertNotEqual(
            0,
            subprocess.run(
                [GIT or "git", "rev-parse", "HEAD"], cwd=self.repo, capture_output=True, check=False
            ).returncode,
        )
        self.assertEqual((None, False, self.ATLAS), self.read(self.repo))
        config.write_bytes(original)
        self.assertEqual(("1180-links", True, self.ATLAS), self.read(self.repo))

    def test_a_files_checkout_with_a_stray_reftable_folder_keeps_its_head_file(self) -> None:
        files = self.root / "files"
        git(self.root, "init", "-q", "-b", "1181-files", str(files))
        git(files, "remote", "add", "origin", "https://github.com/paper-kite/atlas.git")
        (files / ".git" / "reftable").mkdir()
        (files / ".git" / "reftable" / "tables.list").write_bytes(b"")
        self.assertEqual(("1181-files", True, self.ATLAS), self.read(files))

    def test_a_sha256_reftable_checkout_reads_its_branch(self) -> None:
        sha = self.root / "sha"
        git(
            self.root,
            "init",
            "-q",
            "--object-format=sha256",
            "--ref-format=reftable",
            "-b",
            "1180-sha",
            str(sha),
        )
        git(sha, "commit", "-q", "--allow-empty", "-m", "Synthetic start")
        self.assertEqual(b"REFT\x02", self.tables(sha / ".git")[0].read_bytes()[:5], git_version())
        self.assertEqual(("1180-sha", True, None), self.read(sha))
        git(sha, "switch", "-q", "--detach")
        self.assertEqual(
            plan_checkouts.PlanCheckout(None),
            plan_checkouts.plan_session_checkout(str(sha), self.policy),
        )

    def test_tables_of_another_hash_than_the_repository_s_cannot_tell(self) -> None:
        git(self.repo, "switch", "-q", "-c", "1180-links")
        sha = self.root / "sha"
        git(
            self.root,
            "init",
            "-q",
            "--object-format=sha256",
            "--ref-format=reftable",
            "-b",
            "1181-sha",
            str(sha),
        )
        self.assertEqual(("1181-sha", True, None), self.read(sha))
        folder = sha / ".git" / "reftable"
        for path in folder.iterdir():
            path.unlink()
        for path in (self.gitdir / "reftable").iterdir():
            (folder / path.name).write_bytes(path.read_bytes())
        # Git refuses SHA-1 tables in a SHA-256 repository.
        self.assertEqual((None, False), rt_git_head(sha))
        self.assertEqual((None, False, None), self.read(sha))

    def test_an_object_format_git_would_refuse_leaves_a_reftable_branch_unread(self) -> None:
        git(self.repo, "switch", "-q", "-c", "1180-links")
        config = self.gitdir / "config"
        original = config.read_bytes()
        for line in (b"objectformat = SHA1", b"objectformat = md5", b"objectformat", b""):
            with self.subTest(line=line):
                config.write_bytes(original + b"[extensions]\n\t" + line + b"\n")
                if line:
                    self.assertEqual((None, False), rt_git_head(self.repo))
                    self.assertEqual((None, False, self.ATLAS), self.read(self.repo))
                else:
                    self.assertEqual(("1180-links", True), rt_git_head(self.repo))
                    self.assertEqual(("1180-links", True, self.ATLAS), self.read(self.repo))
        # A SHA-256 setting over SHA-1 tables is a repository Git cannot read either.
        for value, read in ((b"sha1", ("1180-links", True)), (b"sha256", (None, False))):
            with self.subTest(value=value):
                config.write_bytes(original + b"[extensions]\n\tobjectFormat = " + value + b"\n")
                self.assertEqual(read, rt_git_head(self.repo))
                self.assertEqual((*read, self.ATLAS), self.read(self.repo))
        config.write_bytes(original)

    def test_a_config_git_refuses_for_any_one_extension_leaves_the_branch_unread(self) -> None:
        # Git checks every `extensions` entry as it reads it, so a later valid value does not
        # rescue an earlier invalid one, and with format version 1 it refuses any extension it
        # does not know, a subsection's or a dotted section's included (setup.c).
        git(self.repo, "switch", "-q", "-c", "1180-links")
        files = self.root / "files"
        git(self.root, "init", "-q", "-b", "1180-links", str(files))
        git(files, "remote", "add", "origin", "https://github.com/paper-kite/atlas.git")
        git(files, "config", "core.repositoryformatversion", "1")
        refused = (
            b"[extensions]\n\trefStorage = bogus\n\trefStorage = {storage}\n",
            b"[extensions]\n\tobjectFormat = bogus\n\tobjectFormat = sha1\n",
            b'[extensions "x"]\n\trefStorage = {storage}\n',
            b"[extensions.x]\n\trefStorage = {storage}\n",
            b"[extensions]\n\tnoSuchThing = 1\n",
            b"[extensions]\n\tpartialClone\n",
            b"[extensions]\n\tobjectFormat =\n",
            b"[extensions]\n\tpreciousObjects = garbage\n\tpreciousObjects = true\n",
            b"[extensions]\n\tworktreeConfig = y\n",
            b"[core]\n\trepositoryformatversion = 2\n",
            # Git takes the word inside one pair of quotes.
            b'[extensions]\n\trefStorage = "bogus"\n\trefStorage = {storage}\n',
            b'[extensions]\n\tobjectFormat = "bogus"\n\tobjectFormat = sha1\n',
            b'[extensions]\n\tpreciousObjects = "garbage"\n',
            # And ends the value at a comment.
            b"[extensions]\n\trefStorage = bogus;note\n\trefStorage = {storage}\n",
            b"[extensions]\n\tobjectFormat = bogus ; note\n\tobjectFormat = sha1\n",
        )
        accepted = (
            b'[extensions "x"]\n',
            b"[extensions]\n\tnoop = 1\n\tnoop-v1 = 1\n\tpreciousObjects = true\n",
            b"[extensions]\n\tpartialClone = origin\n\tworktreeConfig = true\n",
            b"[extensions]\n\trelativeWorktrees = true\n\tsubmodulePathConfig = true\n",
            b"[EXTENSIONS]\n\tNOOP = 1\n",
            # Git reads a boolean as a word of either case, or as a number.
            b"[extensions]\n\tpreciousObjects = On\n\tworktreeConfig = 0x0\n",
            b'[extensions]\n\trelativeWorktrees = "true"\n\tsubmodulePathConfig\n',
        )
        for repo, storage in ((self.repo, b"reftable"), (files, b"files")):
            config = repo / ".git" / "config"
            original = config.read_bytes()
            for extra, read in (
                *((row, (None, False)) for row in refused),
                *((row, ("1180-links", True)) for row in accepted),
            ):
                with self.subTest(storage=storage, extra=extra):
                    config.write_bytes(original + extra.replace(b"{storage}", storage))
                    self.assertEqual(read, rt_git_head(repo), git_version())
                    self.assertEqual((*read, self.ATLAS), self.read(repo))
            config.write_bytes(original)
            self.assertEqual(("1180-links", True, self.ATLAS), self.read(repo))
        config = self.gitdir / "config"
        original = config.read_bytes()
        for extra in (
            # A value quoted another way is not judged as Git reads it, so in a reftable
            # checkout any such storage or hash value leaves the branch unread.
            b'[extensions]\n\trefStorage = "bo"gus\n\trefStorage = reftable\n',
            b'[extensions]\n\tobjectFormat = "bo"gus\n\tobjectFormat = sha1\n',
        ):
            with self.subTest(extra=extra):
                config.write_bytes(original + extra)
                self.assertEqual((None, False), rt_git_head(self.repo), git_version())
                self.assertEqual((None, False, self.ATLAS), self.read(self.repo))
        # Whether Git takes a second hash depends on how it was built, so a reftable branch is
        # unread beside one whatever this Git says.
        config.write_bytes(original + b"[extensions]\n\tcompatObjectFormat = sha256\n")
        self.assertEqual((None, False, self.ATLAS), self.read(self.repo))
        config.write_bytes(original)

    def test_a_v1_only_extension_in_a_version_0_files_checkout_leaves_the_branch_unread(
        self,
    ) -> None:
        files = self.root / "files"
        git(self.root, "init", "-q", "-b", "1180-links", str(files))
        git(files, "remote", "add", "origin", "https://github.com/paper-kite/atlas.git")
        config = files / ".git" / "config"
        original = config.read_bytes()
        self.assertIn(b"repositoryformatversion = 0", original)
        for extra, read in (
            (b"[extensions]\n\tobjectFormat = sha1\n", (None, False)),
            (b"[extensions]\n\tnoop-v1 = 1\n", (None, False)),
            # Version 0 ignores extensions it does not know, subsections included.
            (b"[extensions]\n\tnoSuchThing = 1\n", ("1180-links", True)),
            (b'[extensions "x"]\n\trefStorage = bogus\n', ("1180-links", True)),
            (b"[extensions]\n\tpreciousObjects = true\n", ("1180-links", True)),
        ):
            with self.subTest(extra=extra):
                config.write_bytes(original + extra)
                self.assertEqual(read, rt_git_head(files), git_version())
                self.assertEqual((*read, self.ATLAS), self.read(files))

    def test_an_oversized_or_missing_table_cannot_tell(self) -> None:
        git(self.repo, "switch", "-q", "-c", "1180-links")
        sizes = [table.stat().st_size for table in self.tables()]
        for name, cap in (
            ("_REFTABLE_TABLE_BYTES", max(sizes) - 1),
            ("_REFTABLE_TOTAL_BYTES", sum(sizes) - 1),
            (
                "_REFTABLE_LIST_BYTES",
                len((self.gitdir / "reftable" / "tables.list").read_bytes()) - 1,
            ),
        ):
            with self.subTest(cap=name), mock.patch.object(plan_checkouts, name, cap):
                self.assertEqual((None, False, self.ATLAS), self.read(self.repo))
        with (self.gitdir / "reftable" / "tables.list").open("a") as listing:
            listing.write("0x0000000000ff-0x0000000000ff-00000000.ref\n")
        self.assertEqual((None, False, self.ATLAS), self.read(self.repo))

    def compacting_stack(self) -> tuple[Path, bytes, bytes]:
        """A stack Git has compacted: its folder, the list before it, and the list after it."""
        git(self.repo, "switch", "-q", "-c", "1255-retry")
        for number in range(3):
            git(self.repo, "branch", f"spare-{number}")
        folder = self.gitdir / "reftable"
        before = (folder / "tables.list").read_bytes()
        git(self.repo, "pack-refs", "--all")
        after = (folder / "tables.list").read_bytes()
        self.assertNotEqual(before, after)
        self.assertFalse(all((folder / name).exists() for name in before.decode().split()))
        return folder, before, after

    def test_a_refresh_during_compaction_reads_the_branch_once_the_list_is_read_again(self) -> None:
        folder, before, after = self.compacting_stack()
        listing = folder / "tables.list"
        listing.write_bytes(before)
        opens = []
        real = plan_checkouts._table_identities

        def compacted_meanwhile(directory: int, names: tuple[str, ...]) -> Any:
            opens.append(names)
            try:
                return real(directory, names)
            except FileNotFoundError:
                # Git has finished by the time the list is read a second time.
                listing.write_bytes(after)
                raise

        with mock.patch.object(plan_checkouts, "_table_identities", compacted_meanwhile):
            self.assertEqual(("1255-retry", True, self.ATLAS), self.read(self.repo))
        self.assertEqual(2, len(opens))

    def test_a_table_that_is_gone_again_on_the_second_try_leaves_the_branch_unread(self) -> None:
        folder, before, _ = self.compacting_stack()
        (folder / "tables.list").write_bytes(before)
        opens = []
        real = plan_checkouts._table_identities

        def counted(directory: int, names: tuple[str, ...]) -> Any:
            opens.append(names)
            return real(directory, names)

        with mock.patch.object(plan_checkouts, "_table_identities", counted):
            self.assertEqual((None, False, self.ATLAS), self.read(self.repo))
        # One try and one retry, never a third.
        self.assertEqual(2, len(opens))

    def test_a_table_that_vanishes_after_the_list_is_checked_is_retried_once(self) -> None:
        folder, before, after = self.compacting_stack()
        listing = folder / "tables.list"
        listing.write_bytes(before)
        # The tables exist when the list is checked and are gone when they are opened.
        for name in before.decode().split():
            (folder / name).write_bytes(b"x")
        reads = []
        real = plan_files._read_plan_leaf_at

        def vanishing(directory: int, name: str, limit: int) -> bytes | None:
            reads.append(name)
            if name.endswith(".ref") and (folder / name).read_bytes() == b"x":
                (folder / name).unlink()
                listing.write_bytes(after)
            return real(directory, name, limit)

        with mock.patch.object(plan_files, "_read_plan_leaf_at", vanishing):
            self.assertEqual(("1255-retry", True, self.ATLAS), self.read(self.repo))
        self.assertEqual(2, reads.count("tables.list"))

    def test_a_stack_kept_before_compaction_is_not_served_once_its_tables_are_gone(self) -> None:
        git(self.repo, "switch", "-q", "-c", "1255-retry")
        for number in range(3):
            git(self.repo, "branch", f"spare-{number}")
        listing = self.gitdir / "reftable" / "tables.list"
        before = listing.read_bytes()
        shared = plan_files.PlanPathPolicy()
        self.assertEqual(("1255-retry", True, self.ATLAS), self.read(self.repo, shared))
        git(self.repo, "pack-refs", "--all")
        git(self.repo, "switch", "-q", "-c", "1255-after")
        after = listing.read_bytes()
        # The list Git replaced names tables it has deleted, though a stack for it is kept.
        listing.write_bytes(before)
        self.assertEqual((None, False, self.ATLAS), self.read(self.repo, shared))
        listing.write_bytes(after)
        self.assertEqual(("1255-after", True, self.ATLAS), self.read(self.repo, shared))

    def test_a_listed_table_deleted_after_its_stack_was_kept_leaves_the_branch_unread(self) -> None:
        git(self.repo, "switch", "-q", "-c", "1255-kept")
        shared = plan_files.PlanPathPolicy()
        self.assertEqual(("1255-kept", True, self.ATLAS), self.read(self.repo, shared))
        # The list is unchanged, so only each table's own check can tell the kept stack is stale.
        self.tables()[-1].unlink()
        self.assertEqual((None, False, self.ATLAS), self.read(self.repo, shared))

    def test_a_listing_replaced_or_a_table_removed_while_being_read_is_retried_once(self) -> None:
        git(self.repo, "switch", "-q", "-c", "1255-race")
        changed = plan_files.PlanReadError(plan_files.PlanRefusal.CHANGED)
        for label, error in (
            ("the list replaced between its check and its read", changed),
            ("a table removed between its check and its open", FileNotFoundError()),
        ):
            for persistent in (False, True):
                with self.subTest(label=label, persistent=persistent):
                    real = plan_files._read_plan_leaf_at
                    reads: list[str] = []

                    def racing(
                        directory: int,
                        name: str,
                        limit: int,
                        error: Exception = error,
                        real: Callable[[int, str, int], bytes | None] = real,
                        reads: list[str] = reads,
                        persistent: bool = persistent,
                    ) -> bytes | None:
                        reads.append(name)
                        if name == "tables.list" and (persistent or reads.count(name) == 1):
                            raise error
                        return real(directory, name, limit)

                    with mock.patch.object(plan_files, "_read_plan_leaf_at", racing):
                        found = self.read(self.repo)
                    expected = (
                        (None, False, self.ATLAS)
                        if persistent
                        else (
                            "1255-race",
                            True,
                            self.ATLAS,
                        )
                    )
                    self.assertEqual(expected, found)
                    self.assertEqual(2, reads.count("tables.list"))

    def test_a_stack_over_the_size_cap_or_beside_a_hard_link_is_read_once_not_twice(self) -> None:
        git(self.repo, "switch", "-q", "-c", "1255-cap")
        sizes = [table.stat().st_size for table in self.tables()]
        real = plan_files._read_plan_leaf_at
        reads: list[str] = []

        def counted(directory: int, name: str, limit: int) -> bytes | None:
            reads.append(name)
            return real(directory, name, limit)

        with (
            mock.patch.object(plan_checkouts, "_REFTABLE_TOTAL_BYTES", sum(sizes) - 1),
            mock.patch.object(plan_files, "_read_plan_leaf_at", counted),
        ):
            self.assertEqual((None, False, self.ATLAS), self.read(self.repo))
        self.assertEqual(1, reads.count("tables.list"))
        reads.clear()
        os.link(self.tables()[-1], self.root / "second-name")
        with mock.patch.object(plan_files, "_read_plan_leaf_at", counted):
            self.assertEqual((None, False, self.ATLAS), self.read(self.repo))
        self.assertEqual(1, reads.count("tables.list"))

    def test_a_table_list_naming_a_path_outside_the_reftable_folder_cannot_tell(self) -> None:
        git(self.repo, "switch", "-q", "-c", "1180-links")
        listing = self.gitdir / "reftable" / "tables.list"
        good = listing.read_bytes()
        # A table Compass could open by that path, if it followed it.
        (self.gitdir / "decoy.ref").write_bytes(
            rt_table([[rt_symref(b"HEAD", b"refs/heads/9999-decoy")]], low=99, high=99)
        )
        for line in (b"../decoy.ref", str(self.gitdir / "decoy.ref").encode(), b"sub/x.ref"):
            with self.subTest(line=line):
                listing.write_bytes(good + line + b"\n")
                self.assertEqual((None, False, self.ATLAS), self.read(self.repo))
        listing.write_bytes(good)


class RtCorpus(NamedTuple):
    repo: Path
    paths: list[Path]
    tables: list[bytes]
    hash_len: int


@unittest.skipIf(GIT is None or os.name == "nt", "Needs Git and POSIX directory descriptors")
class ReftableFuzzTest(unittest.TestCase):
    """Damage real tables: no exception, no unbounded read, and no branch Git would not read."""

    corpora: dict[str, RtCorpus]

    @classmethod
    def setUpClass(cls) -> None:
        if not reftable_supported():
            raise unittest.SkipTest("This Git cannot make a reftable repository")
        temp = tempfile.TemporaryDirectory(dir="/tmp" if sys.platform == "darwin" else None)
        cls.addClassCleanup(temp.cleanup)
        patcher = mock.patch.dict(os.environ, {"GIT_TEST_REFTABLE_AUTOCOMPACTION": "false"})
        patcher.start()
        cls.addClassCleanup(patcher.stop)
        root = Path(temp.name).resolve()
        small = root / "small"
        git(root, "init", "-q", "--ref-format=reftable", "-b", "main", str(small))
        git(small, "commit", "-q", "--allow-empty", "-m", "Synthetic start")
        git(small, "tag", "-a", "-m", "Annotated", "v1")
        git(small, "switch", "-q", "-c", "1180-links")
        for name in ("ORC-3-catalogue", "feature/a", "feature/b"):
            git(small, "branch", name)
        repos = {
            # Several one-block tables.
            "small": (small, 20),
            # A newest table of two ref blocks and no index, which Git reads linearly.
            "two blocks": (rt_two_head_stack(root, "blocks", 300), 20),
            # A newest table with a one-level ref index.
            "indexed": (rt_two_head_stack(root, "indexed", 600), 20),
            # 256-byte blocks: a ref index of two blocks at its one level.
            "wide index": (rt_two_head_stack(root, "wide", 500, block_size=256), 20),
            # 256-byte blocks: a two-level ref index.
            "two levels": (rt_two_head_stack(root, "levels", 1000, block_size=256), 20),
            "sha256": (rt_two_head_stack(root, "sha", 300, "--object-format=sha256"), 32),
        }
        cls.corpora = {}
        for label, (repo, hash_len) in repos.items():
            paths = rt_stack_paths(repo)
            tables = [path.read_bytes() for path in paths]
            cls.corpora[label] = RtCorpus(repo, paths, tables, hash_len)

    def test_the_tables_have_the_shapes_git_reads_past_head_s_block(self) -> None:
        for label, corpus in self.corpora.items():
            with self.subTest(corpus=label):
                self.assertGreater(len(corpus.tables), 1)
                found = plan_checkouts._reftable_branch(rt_head(corpus.tables, corpus.hash_len))
                self.assertEqual(rt_git_head(corpus.repo), found)
                self.assertEqual(("1180-links", True), found)
        roots = {}
        for label in ("two blocks", "indexed", "wide index", "two levels"):
            newest = self.corpora[label].tables[-1]
            roots[label] = int.from_bytes(newest[-68 + 24 : -68 + 32], "big")
        self.assertEqual(0, roots["two blocks"], git_version())
        self.assertGreater(len(self.corpora["two blocks"].tables[-1]), 4096 + 68, git_version())
        self.assertGreater(roots["indexed"], 0, git_version())
        wide = self.corpora["wide index"].tables[-1]
        self.assertEqual(ord("i"), wide[roots["wide index"] + 256], git_version())
        # A two-level index's root points at index blocks.
        levels = self.corpora["two levels"].tables[-1]
        _, cursor = reftable._varint(levels, roots["two levels"] + 4, len(levels))
        packed, cursor = reftable._varint(levels, cursor, len(levels))
        child, _ = reftable._varint(levels, cursor + (packed >> 3), len(levels))
        self.assertEqual(ord("i"), levels[child], git_version())

    def git_branch(self, corpus: RtCorpus, index: int, data: bytes) -> tuple[str | None, bool]:
        """The branch Git itself reads with one table replaced, under Compass's branch rules."""
        corpus.paths[index].write_bytes(data)
        try:
            return rt_git_head(corpus.repo)
        finally:
            corpus.paths[index].write_bytes(corpus.tables[index])

    def reads(self, corpus: RtCorpus, index: int, data: bytes) -> tuple[str | None, bool]:
        tables = [*corpus.tables[:index], data, *corpus.tables[index + 1 :]]
        with rt_counted_work(reftable._WORK_BUDGET + sum(map(len, tables))):
            return plan_checkouts._reftable_branch(rt_head(tables, corpus.hash_len))

    def test_every_branch_read_from_damaged_tables_is_the_one_git_reads(self) -> None:
        # Every damaged stack Compass reads a branch or a detached HEAD from is put to Git,
        # whether or not the answer changed: the bytes Git reads besides HEAD's record can
        # send it to another table, or fail it.
        chance = random.Random(1237)
        asked = 0
        for label, corpus in self.corpora.items():
            for _ in range(70):
                index = len(corpus.tables) - 1
                if chance.random() < 0.4:
                    index = chance.randrange(len(corpus.tables))
                table = corpus.tables[index]
                header, footer = (28, 72) if table[4] == 2 else (24, 68)
                block_size = int.from_bytes(table[5:8], "big") or 4096
                root = int.from_bytes(table[header - footer : header - footer + 8], "big")
                hot = [24, block_size, 2 * block_size, root, root + block_size, len(table) - footer]
                damaged = bytearray(table)
                for _ in range(chance.randint(1, 3)):
                    offset = chance.randrange(len(table))
                    if chance.random() < 0.7:
                        offset = min(len(table) - 1, chance.choice(hot) + chance.randrange(48))
                    damaged[offset] = chance.randrange(256)
                data = bytes(damaged)
                if chance.random() < 0.8:
                    data = rt_reseal(data, table[4])
                found = self.reads(corpus, index, data)
                if found[1]:
                    asked += 1
                    self.assertEqual(self.git_branch(corpus, index, data), found, (label, index))
        self.assertGreater(asked, 100)

    def test_a_damaged_table_never_reads_as_a_branch_git_would_not_read(self) -> None:
        # Every byte of the small stack's tables, four ways each: no exception and no
        # unbounded read. Git is asked whenever the reading changes; the pass above asks on
        # every reading.
        corpus = self.corpora["small"]
        seen: dict[bytes, tuple[str | None, bool]] = {}
        for index, table in enumerate(corpus.tables):
            for offset in range(len(table)):
                for flip in (0x01, 0x20, 0x80, 0xFF):
                    damaged = bytearray(table)
                    damaged[offset] ^= flip
                    candidates = [bytes(damaged)]
                    # The same damage behind a resealed footer reaches past the checksum.
                    if offset < len(table) - 68:
                        candidates.append(rt_reseal(bytes(damaged)))
                    for data in candidates:
                        found = self.reads(corpus, index, data)
                        if not found[1] or found == ("1180-links", True):
                            continue
                        if data not in seen:
                            seen[data] = self.git_branch(corpus, index, data)
                        self.assertEqual(seen[data], found, (index, data))


# Type checkers see the shared tests as a test case; the loader sees a plain mixin.
if TYPE_CHECKING:

    class _MixinBase(unittest.TestCase): ...

else:

    class _MixinBase: ...


class SymbolicBranchMixin(_MixinBase):
    """A checkout on a branch that is itself a symbolic ref, held to what Git reports."""

    storage = "files"
    ATLAS = ("github.com", "paper-kite/atlas")

    def setUp(self) -> None:
        if self.storage == "reftable":
            require_reftable(self)
            keep_tables(self)
        temp = tempfile.TemporaryDirectory(dir="/tmp" if sys.platform == "darwin" else None)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.repo = self.root / "atlas"
        git(self.root, "init", "-q", f"--ref-format={self.storage}", "-b", "main", str(self.repo))
        git(self.repo, "commit", "-q", "--allow-empty", "-m", "Synthetic start")
        git(self.repo, "remote", "add", "origin", "https://github.com/paper-kite/atlas.git")
        self.gitdir = self.repo / ".git"
        self.policy = plan_files.PlanPathPolicy()

    def read(self, path: Path) -> tuple[str | None, bool, tuple[str, str] | None] | None:
        found = plan_checkouts.plan_session_checkout(str(path), self.policy)
        return None if found is None else (found.branch, found.branch_read, found.origin)

    def symref(self, name: str, target: str, repo: Path | None = None) -> None:
        git(repo or self.repo, "symbolic-ref", f"refs/heads/{name}", target)

    def head_on(self, name: str, repo: Path | None = None) -> None:
        git(repo or self.repo, "symbolic-ref", "HEAD", f"refs/heads/{name}")

    def git_says(self, repo: Path | None = None) -> str | None:
        """The branch Git reports for HEAD, or None when Git refuses to resolve it."""
        done = subprocess.run(
            [GIT or "git", "symbolic-ref", "-q", "--short", "HEAD"],
            cwd=repo or self.repo,
            check=False,
            capture_output=True,
            text=True,
            env={**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull},
        )
        return done.stdout.strip() if done.returncode == 0 else None

    def assert_names_what_git_reports(self, repo: Path | None = None) -> None:
        """Compass names the branch Git reports, or says it cannot tell; never another name."""
        said = self.git_says(repo)
        expected = (said, True, self.ATLAS) if said else (None, False, self.ATLAS)
        self.assertEqual(expected, self.read(repo or self.repo))

    def expect(self, branch: str | None, repo: Path | None = None) -> None:
        expected = (branch, branch is not None, self.ATLAS)
        self.assertEqual(expected, self.read(repo or self.repo))

    def test_a_branch_that_is_a_symbolic_ref_names_the_branch_git_reports(self) -> None:
        git(self.repo, "branch", "b5")
        self.symref("old", "refs/heads/b5")
        self.head_on("old")
        self.assertEqual("b5", self.git_says())
        self.expect("b5")

    def test_a_chain_of_two_symbolic_branches_names_the_branch_at_its_end(self) -> None:
        git(self.repo, "branch", "b5")
        self.symref("mid", "refs/heads/b5")
        self.symref("old", "refs/heads/mid")
        self.head_on("old")
        self.assertEqual("b5", self.git_says())
        self.expect("b5")

    def test_a_chain_to_a_branch_not_yet_born_names_that_branch(self) -> None:
        self.symref("old", "refs/heads/unborn-1180")
        self.head_on("old")
        self.assertEqual("unborn-1180", self.git_says())
        self.expect("unborn-1180")

    def test_a_branch_inside_a_folder_is_followed_through_that_folder(self) -> None:
        git(self.repo, "branch", "feature/b5")
        self.symref("topic/old", "refs/heads/feature/b5")
        self.head_on("topic/old")
        self.assertEqual("feature/b5", self.git_says())
        self.expect("feature/b5")

    def test_a_chain_that_loops_never_names_a_branch(self) -> None:
        self.symref("one", "refs/heads/two")
        self.symref("two", "refs/heads/one")
        self.head_on("one")
        self.assertIsNone(self.git_says())
        self.expect(None)

    def test_a_branch_pointing_at_itself_never_names_a_branch(self) -> None:
        self.symref("selfish", "refs/heads/selfish")
        self.head_on("selfish")
        self.assertIsNone(self.git_says())
        self.expect(None)

    def test_chains_around_git_symref_depth_limit_never_name_another_branch(self) -> None:
        git(self.repo, "branch", "end")
        previous = "end"
        # A chain of each length from one link to well past Git's five levels.
        for depth in range(1, 9):
            name = f"link{depth}"
            self.symref(name, f"refs/heads/{previous}")
            previous = name
            self.head_on(name)
            with self.subTest(depth=depth):
                self.assert_names_what_git_reports()

    def test_a_symbolic_branch_pointing_outside_refs_heads_is_unread(self) -> None:
        for target in ("refs/remotes/origin/main", "refs/tags/v1", "refs/custom/x"):
            with self.subTest(target=target):
                self.symref("old", target)
                self.head_on("old")
                self.expect(None)

    def test_a_linked_worktree_follows_the_symbolic_branch_in_the_shared_refs(self) -> None:
        git(self.repo, "branch", "b5")
        self.symref("old", "refs/heads/b5")
        worktree = self.root / "wt"
        git(self.repo, "worktree", "add", "-q", "-b", "scratch", str(worktree))
        self.head_on("old", worktree)
        self.assertEqual("b5", self.git_says(worktree))
        self.expect("b5", worktree)
        self.expect("main")

    def test_a_plain_branch_and_a_packed_branch_keep_their_own_name(self) -> None:
        git(self.repo, "switch", "-q", "-c", "1180-links")
        self.expect("1180-links")
        git(self.repo, "pack-refs", "--all")
        self.expect("1180-links")


@unittest.skipIf(GIT is None or os.name == "nt", "Needs Git and POSIX directory descriptors")
class FilesSymbolicBranchTest(SymbolicBranchMixin, unittest.TestCase):
    """The loose ref files of a files repository."""

    def loose(self, name: str = "old") -> Path:
        return self.gitdir / "refs" / "heads" / name

    def test_a_loose_branch_file_that_cannot_be_read_never_names_the_branch(self) -> None:
        git(self.repo, "switch", "-q", "-c", "old")
        loose = self.loose()
        outside = self.root / "elsewhere-ref"
        outside.write_bytes(loose.read_bytes())

        def replace(data: bytes) -> None:
            loose.write_bytes(data)

        def link() -> None:
            loose.unlink()
            loose.symlink_to(outside)

        def hard() -> None:
            loose.unlink()
            os.link(outside, loose)

        def fifo() -> None:
            # Git would block reading it; Compass never opens it to read.
            loose.unlink()
            os.mkfifo(loose)

        steps: tuple[tuple[str, Callable[[], object]], ...] = (
            ("notes", lambda: replace(b"not a ref at all\n")),
            ("short id", lambda: replace(b"abc123\n")),
            ("empty", lambda: replace(b"")),
            # Git reads this as `b5`; only the byte cap leaves it unread.
            ("oversized", lambda: replace(b"ref: refs/heads/b5" + b"\n" * 300)),
            ("linked", link),
            ("hard link", hard),
            ("fifo", fifo),
        )
        for label, make in steps:
            with self.subTest(label=label):
                loose.unlink(missing_ok=True)
                loose.write_bytes(outside.read_bytes())
                make()
                self.expect(None)

    def test_a_symbolic_branch_file_naming_nothing_usable_is_unread(self) -> None:
        git(self.repo, "switch", "-q", "-c", "old")
        for content in (
            b"ref: refs/heads/\n",
            b"ref:\n",
            b"ref: HEAD\n",
            b"ref: refs/heads/a..b\n",
            b"xxxxxrefs/heads/b5\n",
            b"ref:\vrefs/heads/b5\n",
            b"ref: refs/heads/b5\f\n",
        ):
            with self.subTest(content=content):
                self.loose().write_bytes(content)
                self.assertIsNone(self.git_says())
                self.expect(None)

    def test_a_symbolic_branch_file_git_reads_despite_its_spacing_names_the_branch_git_reports(
        self,
    ) -> None:
        git(self.repo, "switch", "-q", "-c", "old")
        for content in (
            b"ref:refs/heads/b5\n",
            b"ref:\trefs/heads/b5\n",
            b"ref:   refs/heads/b5  \n",
            b"ref: refs/heads/b5\r\n",
            b"ref: refs/heads/b5\0junk\n",
        ):
            with self.subTest(content=content):
                self.loose().write_bytes(content)
                self.assertEqual("b5", self.git_says())
                self.expect("b5")

    def test_a_loose_branch_value_git_refuses_never_names_the_branch(self) -> None:
        git(self.repo, "switch", "-q", "-c", "old")
        sha1 = self.loose().read_bytes().strip()
        self.assertEqual(40, len(sha1))
        for content, git_reads in (
            (sha1 + b"\n", True),
            (sha1 + b" trailing words\n", True),
            (sha1 + b"\0junk\n", True),
            # A SHA-256 length name in a SHA-1 repository.
            (sha1 + b"0" * 24 + b"\n", False),
            (sha1 + b"\f\n", False),
        ):
            with self.subTest(content=content):
                self.loose().write_bytes(content)
                self.assertEqual("old" if git_reads else None, self.git_says())
                self.expect("old" if git_reads else None)

    def test_a_sha1_length_branch_value_in_a_sha256_repository_never_names_the_branch(
        self,
    ) -> None:
        repo = self.root / "atlas-256"
        git(self.root, "init", "-q", "--object-format=sha256", "-b", "main", str(repo))
        git(repo, "commit", "-q", "--allow-empty", "-m", "Synthetic start")
        git(repo, "remote", "add", "origin", "https://github.com/paper-kite/atlas.git")
        git(repo, "switch", "-q", "-c", "old")
        loose = repo / ".git" / "refs" / "heads" / "old"
        sha256 = loose.read_bytes().strip()
        self.assertEqual(64, len(sha256))
        for content, git_reads in ((sha256 + b"\n", True), (sha256[:40] + b"\n", False)):
            with self.subTest(content=content):
                loose.write_bytes(content)
                self.assertEqual("old" if git_reads else None, self.git_says(repo))
                self.expect("old" if git_reads else None, repo)

    def test_a_link_or_private_folder_on_the_way_to_a_branch_file_leaves_the_branch_unread(
        self,
    ) -> None:
        git(self.repo, "branch", "topic/b5")
        git(self.repo, "branch", "side/b6")
        self.symref("old", "refs/heads/topic/b5")
        self.symref("lead/old", "refs/heads/side/b6")
        heads = self.gitdir / "refs" / "heads"
        outside = self.root / "outside"
        outside.mkdir()

        def linked(folder: Path) -> Callable[[], None]:
            def make() -> None:
                copy = outside / folder.name
                shutil.copytree(folder, copy, symlinks=True)
                shutil.rmtree(folder)
                folder.symlink_to(copy, target_is_directory=True)

            return make

        def marker(folder: Path) -> Callable[[], None]:
            def make() -> None:
                (folder / ".private-marker").write_bytes(b"")

            return make

        def private() -> plan_files.PlanPathPolicy:
            identity = os.stat(heads / "topic")
            return plan_files.PlanPathPolicy(
                private_ids=frozenset({(identity.st_dev, identity.st_ino)})
            )

        policies: dict[str, Callable[[], plan_files.PlanPathPolicy]] = {
            "plain": plan_files.PlanPathPolicy,
            "private": private,
            "marked": lambda: plan_files.PlanPathPolicy(marked_name=lambda name: name == "topic"),
            "marker": lambda: plan_files.PlanPathPolicy(marker_files=(".private-marker",)),
        }
        cases: tuple[tuple[str, str, Callable[[], object], str], ...] = (
            ("old", "linked refs", linked(self.gitdir / "refs"), "plain"),
            ("old", "linked refs/heads", linked(heads), "plain"),
            ("old", "linked folder of the second read", linked(heads / "topic"), "plain"),
            ("lead/old", "linked folder of the first read", linked(heads / "lead"), "plain"),
            ("old", "private folder", lambda: None, "private"),
            ("old", "marked folder", lambda: None, "marked"),
            ("old", "marker in the folder of the second read", marker(heads / "topic"), "marker"),
            (
                "lead/old",
                "marker in the folder of the first read",
                marker(heads / "lead"),
                "marker",
            ),
        )
        pristine = self.root / "pristine-refs"
        shutil.copytree(self.gitdir / "refs", pristine, symlinks=True)
        for start, label, make, policy in cases:
            with self.subTest(label=label):
                self.policy = plan_files.PlanPathPolicy()
                self.head_on(start)
                end = "topic/b5" if start == "old" else "side/b6"
                # Unguarded, each case would name the end of the chain, as it does here.
                self.expect(end)
                self.policy = policies[policy]()
                make()
                if label == "linked refs":
                    # Refusing the layout leaves the checkout unknown before config is read.
                    self.assertIsNone(
                        plan_checkouts.plan_session_checkout(str(self.repo), self.policy)
                    )
                else:
                    self.expect(None)
                if (self.gitdir / "refs").is_symlink():
                    (self.gitdir / "refs").unlink()
                else:
                    shutil.rmtree(self.gitdir / "refs")
                shutil.rmtree(outside)
                outside.mkdir()
                shutil.copytree(pristine, self.gitdir / "refs", symlinks=True)

    def test_a_branch_whose_folder_is_a_file_is_unread(self) -> None:
        git(self.repo, "switch", "-q", "-c", "topic/x")
        self.loose("topic/x").unlink()
        self.loose("topic").rmdir()
        self.loose("topic").write_bytes(b"x")
        self.expect(None)


@unittest.skipIf(GIT is None or os.name == "nt", "Needs Git and POSIX directory descriptors")
class ReftableSymbolicBranchTest(SymbolicBranchMixin, unittest.TestCase):
    """The symref records of a reftable stack."""

    storage = "reftable"

    def test_a_branch_made_symbolic_after_head_named_it_is_read_from_the_newer_table(self) -> None:
        git(self.repo, "branch", "b5")
        git(self.repo, "branch", "old")
        self.head_on("old")
        self.expect("old")
        git(self.repo, "update-ref", "--no-deref", "-d", "refs/heads/old")
        self.symref("old", "refs/heads/b5")
        self.expect("b5")

    def test_a_deleted_branch_head_still_names_stays_named(self) -> None:
        git(self.repo, "branch", "old")
        self.head_on("old")
        git(self.repo, "update-ref", "-d", "refs/heads/old")
        self.assertEqual("old", self.git_says())
        self.expect("old")

    def test_a_stack_the_lookup_cannot_place_leaves_a_symbolic_branch_unread(self) -> None:
        git(self.repo, "branch", "b5")
        self.symref("old", "refs/heads/b5")
        self.head_on("old")
        with mock.patch.object(reftable.Stack, "ref", return_value=None):
            self.expect(None)

    def test_a_branch_named_after_every_ref_of_an_older_indexed_table_is_named(self) -> None:
        # A thousand local branches and no tag or remote ref: Git gives the packed table a ref
        # index, and every name in it sorts before the branch HEAD names.
        quiet = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}
        commit = subprocess.run(
            [GIT or "git", "rev-parse", "HEAD"],
            cwd=self.repo,
            capture_output=True,
            text=True,
            check=True,
            env=quiet,
        ).stdout.strip()
        lines = "".join(f"create refs/heads/a{index:04d} {commit}\n" for index in range(1000))
        subprocess.run(
            [GIT or "git", "update-ref", "--stdin"],
            cwd=self.repo,
            input=lines,
            text=True,
            check=True,
            env=quiet,
        )
        git(self.repo, "pack-refs")
        git(self.repo, "switch", "-q", "-c", "zzz")
        tables = (self.gitdir / "reftable" / "tables.list").read_text().split()
        packed = (self.gitdir / "reftable" / tables[0]).read_bytes()
        self.assertTrue(reftable._Table(packed).index_root)
        self.assertEqual("zzz", self.git_says())
        self.expect("zzz")

    def test_the_checkouts_and_hops_of_one_repository_read_its_tables_once_per_reply(
        self,
    ) -> None:
        quiet = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}
        commit = subprocess.run(
            [GIT or "git", "rev-parse", "HEAD"],
            cwd=self.repo,
            capture_output=True,
            text=True,
            check=True,
            env=quiet,
        ).stdout.strip()
        lines = "".join(f"create refs/heads/a{index:03d} {commit}\n" for index in range(400))
        subprocess.run(
            [GIT or "git", "update-ref", "--stdin"],
            cwd=self.repo,
            input=lines,
            text=True,
            check=True,
            env=quiet,
        )
        git(self.repo, "pack-refs")
        git(self.repo, "branch", "b5")
        self.symref("old", "refs/heads/b5")
        self.head_on("old")
        worktree = self.root / "wt"
        git(self.repo, "worktree", "add", "-q", "-b", "zz-wt", str(worktree))
        self.policy = plan_files.PlanPathPolicy()
        with rt_counted_work(reftable._WORK_BUDGET) as spent:
            self.expect("b5")
            self.expect("zz-wt", worktree)
        # Three lookups run past the 400 packed branches: `old`, `b5` and `zz-wt`. Read once,
        # with a block or two read again for each lookup, that is well under 800 records.
        self.assertLess(spent[1], 800)
        self.assertGreater(spent[1], 400)

    def test_a_symbolic_branch_among_many_branches_and_tables_is_followed(self) -> None:
        git(self.repo, "branch", "b5")
        for index in range(6):
            git(self.repo, "branch", f"pad{index}")
        self.symref("old", "refs/heads/b5")
        self.head_on("old")
        self.assertGreater(len(list((self.gitdir / "reftable").glob("*.ref"))), 3)
        self.expect("b5")


class ConfigReadTimeTest(unittest.TestCase):
    # Measures how long one config parse takes on a long run of spaces.
    REAL_TIME_TESTS = True

    def test_a_person_s_config_with_a_long_run_of_spaces_is_read_at_once(self) -> None:
        spaces = b" " * 64 * 1024
        for config in (
            b'[remote "origin"]\n\turl = a' + spaces + b"b\n",
            b'[remote "origin"]\n\turl = https://github.com/paper-kite/atlas\n'
            b'[url "git@github.com:me/"]\n\tinsteadOf = a' + spaces + b"b\n",
        ):
            with self.subTest(line=config.splitlines()[-1][:16]):
                started = time.perf_counter()
                self.assertEqual((None, False), plan_checkouts._config_origin(config))
                # A lazy pattern took about 13 seconds here; a linear one takes well under 1 ms.
                self.assertLess(time.perf_counter() - started, 1.0)


GH_LANE = "lane-gh"
ORC_LANE = "lane-orc"
LOCAL_LANE = "lane-local"
GH_ISSUE = model.IssueRef("github", "paper-kite/atlas", "1180")
ORC_ISSUE = model.IssueRef("linear", "orchard-labs", "ORC-3")


def key(sid: str) -> str:
    return f'session:["claude","{sid}"]'


@unittest.skipIf(GIT is None or os.name == "nt", "Needs Git and POSIX directory descriptors")
class ListedRepositoryJoinTest(unittest.TestCase):
    """What a checkout's origin allows a Linear key to name, when its source lists repositories."""

    issue = model.IssueRef("linear", "orchard-labs", "ORC-3", ("paper-kite/atlas",))
    unlimited = model.IssueRef("linear", "orchard-labs", "ORC-3")

    def checkout(self, origin: tuple[str, str] | None, *, absent: bool = False) -> Any:
        return plan_checkouts.PlanCheckout("orc-3-fix", origin, origin_absent=absent)

    def named(self, checkout: Any, issue: model.IssueRef) -> bool:
        return bool(session_join.named_lanes(checkout, {"lane": issue}))

    def test_a_listed_repository_matches_whatever_the_case_of_its_origin(self) -> None:
        for origin in (("github.com", "paper-kite/atlas"), ("github.com", "Paper-Kite/Atlas")):
            with self.subTest(origin=origin):
                self.assertTrue(self.named(self.checkout(origin), self.issue))

    def test_only_a_listed_github_repository_names_the_key(self) -> None:
        for origin, absent in (
            (("github.com", "other-harbor/signal"), False),
            (("gitlab.com", "paper-kite/atlas"), False),
            (None, True),
            (None, False),
        ):
            with self.subTest(origin=origin, absent=absent):
                self.assertFalse(self.named(self.checkout(origin, absent=absent), self.issue))

    def test_without_a_list_any_checkout_names_the_key(self) -> None:
        for origin, absent in ((("github.com", "other-harbor/signal"), False), (None, True)):
            with self.subTest(origin=origin):
                self.assertTrue(self.named(self.checkout(origin, absent=absent), self.unlimited))

    def test_a_checkout_that_cannot_be_placed_could_name_a_listed_key_but_is_no_evidence(
        self,
    ) -> None:
        for origin, absent, could in (
            (None, False, True),
            (("github-work", "paper-kite/atlas"), False, True),
            (None, True, False),
            (("github.com", "other-harbor/signal"), False, False),
        ):
            with self.subTest(origin=origin, absent=absent):
                found = self.checkout(origin, absent=absent)
                self.assertEqual(could, session_join.could_name(found, self.issue))
                self.assertFalse(session_join.has_evidence(found, self.issue))
                self.assertEqual(
                    {"lane"} if could else set(),
                    session_join.unsure_lanes(found, {"lane": self.issue}),
                )


class LaneJoinPublicationTest(unittest.TestCase):
    """The lane session join and tracker links, through the HTTP reply."""

    orc_issue: model.IssueRef | None = ORC_ISSUE
    # A second Linear source (a milestone of the same project) that reads the same issue.
    second_orc: model.IssueRef | None = None

    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory(dir="/tmp" if sys.platform == "darwin" else None)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.global_git_config = self.root / "global.gitconfig"
        self.enterContext(
            mock.patch.dict(
                os.environ,
                {
                    "GIT_CONFIG_GLOBAL": str(self.global_git_config),
                    "GIT_CONFIG_NOSYSTEM": "1",
                    "GIT_CONFIG_COUNT": "0",
                    "GIT_CONFIG_PARAMETERS": "",
                },
            )
        )
        self.home = self.root / "state"
        self.home.mkdir()
        self.repo = self.root / "atlas"
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "commit", "-q", "--allow-empty", "-m", "Synthetic start")
        git(self.repo, "remote", "add", "origin", "git@github.com:paper-kite/atlas.git")
        self.other = self.root / "signal"
        self.other.mkdir()
        git(self.other, "init", "-q", "-b", "main")
        git(self.other, "commit", "-q", "--allow-empty", "-m", "Synthetic start")
        git(self.other, "remote", "add", "origin", "https://github.com/other-harbor/signal")

    def worktree(self, branch: str, repo: Path | None = None) -> Path:
        folder = self.root / f"wt-{branch.replace('/', '_')}"
        git(repo or self.repo, "worktree", "add", "-q", "-b", branch, str(folder))
        return folder

    def witness(self) -> Path:
        """A checkout of the lanes' repository on a branch naming other issues (#77, ORC-99).

        A session there is evidence that nobody in it works on either lane. A checkout on `main`
        is not (owner ruling, 2026-12-07).
        """
        folder = self.root / "wt-77-orc-99-witness"
        return folder if folder.exists() else self.worktree("77-orc-99-witness")

    def settings(self, **extra: Any) -> None:
        doc = {
            "version": 1,
            "trackers": [
                {
                    "provider": "github",
                    "kind": "milestone",
                    "repo": "paper-kite/atlas",
                    "number": 7,
                },
                {
                    "provider": "linear",
                    "kind": "project",
                    "workspace": "orchard-labs",
                    "project": "Orchard",
                },
                *(
                    [
                        {
                            "provider": "linear",
                            "kind": "milestone",
                            "workspace": "orchard-labs",
                            "project": "Orchard",
                            "milestone": "acb05865-94ba-4b5f-b961-6a54c71dc5c2",
                        }
                    ]
                    if self.second_orc is not None
                    else []
                ),
            ],
            **extra,
        }
        (self.home / settings.FILENAME).write_text(json.dumps(doc), encoding="utf-8")

    def reads(self) -> tuple[tracker_refresh.Observation, ...]:
        def read(
            label: str,
            kind: str,
            address: model.Address,
            lanes: tuple[tuple[str, model.IssueRef | None], ...],
        ) -> tracker_refresh.Observation:
            source = model.Source(kind, label, "https://example.invalid")
            goal = model.Goal(
                # Each source is its own goal, so two reads of one lane both reach the merge.
                f"goal-{kind.replace(' ', '-')}",
                "Chart the bay",
                None,
                model.Origin(source),
                tuple(slug for slug, _ in lanes),
            )
            rows = tuple(
                model.Lane(slug, f"Lane {slug}", None, (goal.id,), source, issue=issue)
                for slug, issue in lanes
            )
            data = model.TrackerData((goal,), rows, source_address=address)
            return tracker_refresh.Observation(data, observed_at=time.monotonic())

        return (
            read(
                "GitHub milestone",
                "github milestone",
                links.github_repository("paper-kite/atlas", "milestone", 7),
                ((GH_LANE, GH_ISSUE), (LOCAL_LANE, None)),
            ),
            read(
                "Linear project",
                "linear project",
                links.linear_project("orchard-labs", "25fb972bc19d"),
                ((ORC_LANE, self.orc_issue),),
            ),
            *(
                ()
                if self.second_orc is None
                else (
                    read(
                        "Linear milestone",
                        "linear milestone",
                        links.linear_project("orchard-labs", "25fb972bc19d"),
                        ((ORC_LANE, self.second_orc),),
                    ),
                )
            ),
        )

    def payload(
        self,
        folders: tuple[tuple[str, Path], ...] | None,
        *,
        ended: frozenset[str] = frozenset(),
        git_probe_enabled: bool = True,
        prompts: dict[str, tuple[str, str]] | None = None,
        edits: dict[str, tuple[Path, ...]] | None = None,
        **extra: Any,
    ) -> dict[str, Any]:
        self.settings(**extra)
        config = make_config(
            state_home=str(self.home), state_dir=self.home, git_probe_enabled=git_probe_enabled
        )
        app = stub_application(config, [], [])
        if folders is not None:
            app.snapshot.publish(
                (app.config.window_hours, False),
                b"{}",
                folders=tuple(("claude", sid, str(path), sid in ended) for sid, path in folders),
                prompts=tuple(
                    ("claude", sid, first, latest)
                    for sid, (first, latest) in (prompts or {}).items()
                ),
                edits=tuple(
                    ("claude", sid, tuple(str(path) for path in paths))
                    for sid, paths in (edits or {}).items()
                ),
            )
        return self.read_plan(app)

    def read_plan(self, app: Application) -> dict[str, Any]:
        with mock.patch.object(app.state.plan_trackers, "observe", return_value=self.reads()):
            status, _, body = request(app)
        self.assertEqual(200, status)
        self.body = body
        payload: dict[str, Any] = json.loads(body)
        return payload

    def published_sessions(
        self, app: Application, lane: str
    ) -> tuple[list[str] | None, str | None]:
        (row,) = (row for row in self.read_plan(app)["lanes"] if row["id"] == lane)
        return session_reference_keys(row["sessions"]), row["sessionsReason"]

    def lanes(
        self,
        folders: tuple[tuple[str, Path], ...] | None,
        *,
        ended: frozenset[str] = frozenset(),
        git_probe_enabled: bool = True,
        prompts: dict[str, tuple[str, str]] | None = None,
        edits: dict[str, tuple[Path, ...]] | None = None,
        **extra: Any,
    ) -> dict[str, Any]:
        return {
            row["id"]: (session_reference_keys(row["sessions"]), row["sessionsReason"])
            for row in self.payload(
                folders,
                ended=ended,
                git_probe_enabled=git_probe_enabled,
                prompts=prompts,
                edits=edits,
                **extra,
            )["lanes"]
        }

    def listed(self, *repositories: str) -> None:
        self.orc_issue = model.IssueRef("linear", "orchard-labs", "ORC-3", repositories)

    def also_read(self, repositories: tuple[str, ...] | None) -> None:
        self.second_orc = model.IssueRef("linear", "orchard-labs", "ORC-3", repositories)

    def orc_link(self) -> str | None:
        (row,) = (row for row in self.payload(None)["lanes"] if row["id"] == ORC_LANE)
        link: str | None = row["link"]
        return link

    def test_two_sources_listing_different_repositories_join_the_issue_from_either(
        self,
    ) -> None:
        self.listed("paper-kite/atlas")
        self.also_read(("other-harbor/signal",))
        inside = self.worktree("ORC-3-catalogue")
        outside = self.worktree("orc-3-signal", self.other)
        self.assertEqual(([key("s1")], None), self.lanes((("s1", inside),))[ORC_LANE])
        self.assertEqual(([key("s2")], None), self.lanes((("s2", outside),))[ORC_LANE])
        self.assertIsNotNone(self.orc_link())

    def test_a_source_with_no_list_lets_the_issue_join_from_any_repository(self) -> None:
        self.listed("paper-kite/atlas")
        self.also_read(None)
        outside = self.worktree("orc-3-signal", self.other)
        self.assertEqual(([key("s2")], None), self.lanes((("s2", outside),))[ORC_LANE])
        self.assertIsNotNone(self.orc_link())

    def test_two_sources_listing_the_same_repositories_in_another_order_keep_the_issue(
        self,
    ) -> None:
        self.listed("paper-kite/atlas", "other-harbor/signal")
        self.also_read(("other-harbor/signal", "paper-kite/atlas"))
        inside = self.worktree("ORC-3-catalogue")
        self.assertEqual(([key("s1")], None), self.lanes((("s1", inside),))[ORC_LANE])
        # The list stays in the process when two sources carry it.
        self.assertNotIn(b"other-harbor/signal", self.body)
        self.assertIsNotNone(self.orc_link())

    def test_two_sources_naming_different_issues_for_one_lane_link_nowhere(self) -> None:
        self.second_orc = model.IssueRef("linear", "orchard-labs", "ORC-4")
        named = self.worktree("ORC-3-catalogue")
        self.assertEqual((None, session_join.CANNOT_MATCH), self.lanes((("s1", named),))[ORC_LANE])
        self.assertIsNone(self.orc_link())

    def test_a_folder_lane_whose_sources_name_different_issues_cant_tell_who_works_on_it(
        self,
    ) -> None:
        self.second_orc = model.IssueRef("linear", "orchard-labs", "ORC-4")
        named = self.worktree("ORC-3-catalogue")
        folder = {ORC_LANE: str(self.other)}
        # A session on the issue's branch outside the folder, and one that checked nothing.
        for sessions in ((("s1", named),), (("s1", self.repo),), ()):
            with self.subTest(sessions=len(sessions)):
                lanes = self.lanes(sessions, lane_folders=folder)
                self.assertEqual((None, session_join.CANNOT_MATCH), lanes[ORC_LANE])
        self.assertIsNone(self.orc_link())

    def test_a_folder_lane_whose_sources_name_different_issues_still_lists_a_session_in_it(
        self,
    ) -> None:
        self.second_orc = model.IssueRef("linear", "orchard-labs", "ORC-4")
        lanes = self.lanes((("s1", self.other),), lane_folders={ORC_LANE: str(self.other)})
        self.assertEqual(([key("s1")], None), lanes[ORC_LANE])

    def test_a_folder_lane_where_one_source_names_an_issue_and_another_none_cant_tell(
        self,
    ) -> None:
        self.orc_issue = None
        self.second_orc = model.IssueRef("linear", "orchard-labs", "ORC-3")
        named = self.worktree("ORC-3-catalogue")
        lanes = self.lanes((("s1", named),), lane_folders={ORC_LANE: str(self.other)})
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[ORC_LANE])
        self.assertIsNone(self.orc_link())

    def test_a_folder_lane_whose_sources_agree_on_the_issue_still_says_none_found(self) -> None:
        self.also_read(None)
        lanes = self.lanes((("s1", self.repo),), lane_folders={ORC_LANE: str(self.other)})
        self.assertEqual(([], session_join.NONE_FOUND), lanes[ORC_LANE])

    def test_a_lane_with_a_folder_never_says_none_found_while_a_listed_branch_works_on_it(
        self,
    ) -> None:
        inside = self.worktree("ORC-3-catalogue")
        for second in (("other-harbor/signal",), None):
            with self.subTest(second=second):
                self.listed("paper-kite/atlas")
                self.also_read(second)
                lanes = self.lanes((("s1", inside),), lane_folders={ORC_LANE: str(self.other)})
                self.assertEqual(([key("s1")], None), lanes[ORC_LANE])

    def test_a_session_on_a_branch_that_is_a_symbolic_ref_joins_the_lane_git_reports(self) -> None:
        git(self.repo, "branch", "ORC-3-catalogue")
        git(self.repo, "symbolic-ref", "refs/heads/old", "refs/heads/ORC-3-catalogue")
        folder = self.worktree("scratch-1251")
        git(folder, "symbolic-ref", "HEAD", "refs/heads/old")
        self.assertEqual("ORC-3-catalogue", git_quiet(folder, "branch", "--show-current"))
        self.assertEqual(([key("s1")], None), self.lanes((("s1", folder),))[ORC_LANE])

    def test_a_session_with_an_uppercase_loose_object_name_joins_its_lane(self) -> None:
        branch = "ORC-3-catalogue"
        git(self.repo, "switch", "-q", "-c", branch)
        loose = self.repo / ".git" / "refs" / "heads" / branch
        original = loose.read_bytes()
        self.assertNotEqual(original, original.upper())
        loose.write_bytes(original.upper())
        self.assertEqual(branch, git_quiet(self.repo, "branch", "--show-current"))
        self.assertEqual(([key("s1")], None), self.lanes((("s1", self.repo),))[ORC_LANE])

    def test_a_session_on_an_unborn_branch_joins_its_lane_when_the_ref_is_a_folder(self) -> None:
        branch = "ORC-3-catalogue"
        git(self.repo, "symbolic-ref", "HEAD", f"refs/heads/{branch}")
        ref_folder = self.repo / ".git" / "refs" / "heads" / branch
        sessions = (("s1", self.repo),)
        self.assertEqual(([key("s1")], None), self.lanes(sessions)[ORC_LANE])
        ref_folder.mkdir()
        self.assertEqual(branch, git_quiet(self.repo, "branch", "--show-current"))
        self.assertEqual(([key("s1")], None), self.lanes(sessions)[ORC_LANE])
        (ref_folder / ".private-marker").touch()
        private = {"roots": [], "markers": [], "marker_files": [".private-marker"]}
        lanes = self.lanes(sessions, private=private)
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[ORC_LANE])

    def test_a_branch_with_no_loose_file_joins_only_when_git_can_read_its_packed_refs(
        self,
    ) -> None:
        branch = "ORC-3-catalogue"
        git(self.repo, "tag", "-a", "-m", "Synthetic tag", "v1")
        git(self.repo, "pack-refs", "--all")
        git(self.repo, "symbolic-ref", "HEAD", f"refs/heads/{branch}")
        dotgit = self.repo / ".git"
        leaf, packed = dotgit / "refs" / "heads" / branch, dotgit / "packed-refs"
        written = packed.read_bytes()
        # Git writes a peel line under an annotated tag; the file must still read as Git's.
        self.assertIn(b"\n^", written)
        header, _, records = written.partition(b"\n")
        self.assertTrue(header.startswith(b"# pack-refs with: "), header)
        oid = records.split(b" ", 1)[0]
        own = b" refs/heads/" + branch.encode() + b"\n"
        upper = re.sub(rb"(?m)^(\^?)([0-9a-f]+)", lambda m: m[1] + m[2].upper(), records)
        self.assertNotEqual(records, upper)
        sessions = (("s1", self.repo),)

        def folder() -> None:
            packed.unlink()
            packed.mkdir()

        def write(data: bytes) -> Callable[[], None]:
            def place() -> None:
                packed.write_bytes(data)

            return place

        for shape in ("missing", "folder"):
            with self.subTest(shape=shape):
                if shape == "folder":
                    leaf.mkdir(parents=True)
                for label, damage in (
                    ("a folder", folder),
                    ("an unexpected line", write(b"not a packed ref\n")),
                    ("a stray line after Git's", write(written + b"x\n")),
                    ("no last line end", write(written.rstrip(b"\n"))),
                    # Git takes only `# pack-refs with: `, its space included, as the header.
                    ("a header with no space", write(written.replace(b"with: ", b"with:", 1))),
                    ("a header with a tab", write(written.replace(b"with: ", b"with:\t", 1))),
                    ("a comment for a header", write(b"# comment\n" + records)),
                    ("a peel line with no ref", write(b"^" + oid + b"\n" + records)),
                    # Git checks an object name on the record it looks up.
                    ("an object name not in hex", write(b"z" + oid[1:] + own + records)),
                    ("an empty ref name", write(oid + b" \n" + records)),
                ):
                    with self.subTest(packed=label):
                        damage()
                        try:
                            with self.assertRaises(subprocess.CalledProcessError):
                                git_quiet(self.repo, "branch", "--show-current")
                            lanes = self.lanes(sessions)
                            self.assertEqual((None, session_join.CANNOT_MATCH), lanes[ORC_LANE])
                        finally:
                            if packed.is_dir():
                                packed.rmdir()
                            packed.write_bytes(written)
                for label, restore in (
                    ("as Git wrote it", write(written)),
                    ("with no header", write(records)),
                    ("in uppercase hex", write(header + b"\n" + upper)),
                    ("absent", packed.unlink),
                ):
                    with self.subTest(packed=label):
                        restore()
                        self.assertEqual(branch, git_quiet(self.repo, "branch", "--show-current"))
                        self.assertEqual(([key("s1")], None), self.lanes(sessions)[ORC_LANE])
                packed.write_bytes(written)

    def packed_branch(self, *init: str) -> tuple[Path, str, bytes]:
        """A repository whose HEAD names a branch with no loose file, beside Git's `packed-refs`."""
        repo = self.root / "packed"
        git(self.root, "init", "-q", *init, "-b", "main", str(repo))
        git(repo, "commit", "-q", "--allow-empty", "-m", "Synthetic start")
        git(repo, "tag", "-a", "-m", "Synthetic tag", "v1")
        git(repo, "pack-refs", "--all")
        branch = "ORC-3-catalogue"
        git(repo, "symbolic-ref", "HEAD", f"refs/heads/{branch}")
        return repo, branch, (repo / ".git" / "packed-refs").read_bytes()

    def test_a_linked_or_oversized_packed_refs_leaves_the_branch_unread_though_git_reads_it(
        self,
    ) -> None:
        repo, branch, written = self.packed_branch()
        packed = repo / ".git" / "packed-refs"
        outside = self.root / "outside-packed-refs"
        outside.write_bytes(written)
        sessions = (("s1", repo),)
        # The documented cap, written out so a change to the runtime's own constant shows.
        cap = 8 * 1024 * 1024
        header = b"# pack-refs with: "
        records = written.partition(b"\n")[2]

        def sized(size: int) -> bytes:
            # A header Git reads whatever its length, padded so the whole file is `size` bytes.
            data = header + b"x" * (size - len(header) - 1 - len(records)) + b"\n" + records
            self.assertEqual(size, len(data))
            return data

        def symlink() -> None:
            packed.unlink()
            packed.symlink_to(outside)

        def hard_link() -> None:
            packed.unlink()
            packed.hardlink_to(outside)

        for label, place, joins in (
            ("a symbolic link", symlink, False),
            ("a hard link", hard_link, False),
            ("one byte over the cap", lambda: packed.write_bytes(sized(cap + 1)), False),
            ("at the cap", lambda: packed.write_bytes(sized(cap)), True),
        ):
            with self.subTest(packed=label):
                place()
                try:
                    self.assertEqual(branch, git_quiet(repo, "branch", "--show-current"))
                    expected = ([key("s1")], None) if joins else (None, session_join.CANNOT_MATCH)
                    self.assertEqual(expected, self.lanes(sessions)[ORC_LANE])
                finally:
                    packed.unlink()
                    packed.write_bytes(written)

    def test_a_sha256_branch_with_no_loose_file_joins_only_on_packed_refs_git_reads(
        self,
    ) -> None:
        repo, branch, written = self.packed_branch("--object-format=sha256")
        packed = repo / ".git" / "packed-refs"
        self.assertEqual(64, len(written.partition(b"\n")[2].split(b" ", 1)[0]))
        sessions = (("s1", repo),)
        self.assertEqual(branch, git_quiet(repo, "branch", "--show-current"))
        self.assertEqual(([key("s1")], None), self.lanes(sessions)[ORC_LANE])
        # A SHA-1 length record, which Git stops on in a SHA-256 repository.
        packed.write_bytes(b"1" * 40 + b" refs/heads/main\n")
        with self.assertRaises(subprocess.CalledProcessError):
            git_quiet(repo, "branch", "--show-current")
        self.assertEqual((None, session_join.CANNOT_MATCH), self.lanes(sessions)[ORC_LANE])

    def test_a_branch_with_no_loose_file_is_unread_when_packed_refs_exists_and_config_is_not(
        self,
    ) -> None:
        # Unread, the config cannot say which object name length `packed-refs` must carry.
        repo, branch, written = self.packed_branch("--object-format=sha256")
        dotgit = repo / ".git"
        packed, config = dotgit / "packed-refs", dotgit / "config"
        config.write_bytes(config.read_bytes() + b"#" + b" " * (256 * 1024) + b"\n")
        sessions = (("s1", repo),)
        for shape in ("missing", "folder"):
            with self.subTest(shape=shape):
                if shape == "folder":
                    (dotgit / "refs" / "heads" / branch).mkdir(parents=True)
                for label, data, git_reads in (
                    ("as Git wrote it", written, True),
                    ("with a SHA-1 length record", b"1" * 40 + b" refs/heads/main\n", False),
                ):
                    with self.subTest(packed=label):
                        packed.write_bytes(data)
                        if git_reads:
                            self.assertEqual(branch, git_quiet(repo, "branch", "--show-current"))
                        else:
                            with self.assertRaises(subprocess.CalledProcessError):
                                git_quiet(repo, "branch", "--show-current")
                        lanes = self.lanes(sessions)
                        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[ORC_LANE])
                with self.subTest(packed="absent"):
                    # With no `packed-refs` the branch is unborn, whatever the length.
                    packed.unlink()
                    self.assertEqual(branch, git_quiet(repo, "branch", "--show-current"))
                    self.assertEqual(([key("s1")], None), self.lanes(sessions)[ORC_LANE])

    def test_a_repository_with_no_config_reads_its_branch_as_sha1_as_git_does(self) -> None:
        repo, branch, written = self.packed_branch()
        dotgit = repo / ".git"
        (dotgit / "config").unlink()
        sessions = (("s1", repo),)
        self.assertEqual(branch, git_quiet(repo, "branch", "--show-current"))
        self.assertEqual(([key("s1")], None), self.lanes(sessions)[ORC_LANE])
        loose = dotgit / "refs" / "heads" / branch
        loose.write_bytes(written.partition(b"\n")[2].split(b" ", 1)[0] + b"\n")
        self.assertEqual(branch, git_quiet(repo, "branch", "--show-current"))
        self.assertEqual(([key("s1")], None), self.lanes(sessions)[ORC_LANE])

    def test_a_linked_session_whose_common_pointer_is_refused_leaves_its_lane_uncertain(
        self,
    ) -> None:
        folder = self.worktree("ORC-3-catalogue")
        pointer = self.repo / ".git" / "worktrees" / folder.name / "commondir"
        sessions = (("s1", folder), ("s2", self.other))
        self.assertEqual(([key("s1")], None), self.lanes(sessions)[ORC_LANE])
        outside = self.root / "outside-commondir"
        outside.write_bytes(pointer.read_bytes())
        pointer.unlink()
        pointer.symlink_to(outside)
        self.assertEqual("ORC-3-catalogue", git_quiet(folder, "branch", "--show-current"))
        # The other session's branch was read, so only s1 keeps the lane from none found.
        self.assertEqual((None, session_join.CANNOT_MATCH), self.lanes(sessions)[ORC_LANE])

    def test_a_session_whose_branch_chain_loops_leaves_its_possible_lanes_uncertain(self) -> None:
        branch = "ORC-3-catalogue"
        git(self.repo, "symbolic-ref", f"refs/heads/{branch}", "refs/heads/old")
        git(self.repo, "symbolic-ref", "refs/heads/old", f"refs/heads/{branch}")
        git(self.repo, "symbolic-ref", "HEAD", f"refs/heads/{branch}")
        with self.assertRaises(subprocess.CalledProcessError) as refused:
            git_quiet(self.repo, "branch", "--show-current")
        self.assertEqual("", refused.exception.stdout)
        lanes = self.lanes((("s1", self.repo), ("s2", self.other)))
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[ORC_LANE])
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[GH_LANE])

    def test_a_linked_reftable_session_joins_after_one_read_of_its_common_pointer(self) -> None:
        require_reftable(self)
        repo = self.root / "table"
        git(self.root, "init", "-q", "--ref-format=reftable", "-b", "main", str(repo))
        git(repo, "commit", "-q", "--allow-empty", "-m", "Synthetic start")
        worktree = self.worktree("ORC-3-catalogue", repo)
        self.assertEqual("ORC-3-catalogue", git_quiet(worktree, "branch", "--show-current"))
        with mock.patch.object(
            plan_files, "_read_plan_leaf_at", wraps=plan_files._read_plan_leaf_at
        ) as reads:
            self.assertEqual(([key("s1")], None), self.lanes((("s1", worktree),))[ORC_LANE])
        self.assertEqual(1, sum(call.args[1] == "commondir" for call in reads.call_args_list))

    def test_a_session_late_in_a_packed_reftable_joins_its_lane_with_bounded_work(self) -> None:
        require_reftable(self)
        branch = "zzz-ORC-3-catalogue"
        for block_size in (4096, 256):
            with self.subTest(block_size=block_size):
                repo = self.root / f"table-{block_size}"
                git(self.root, "init", "-q", "--ref-format=reftable", "-b", branch, str(repo))
                git(repo, "config", "reftable.blockSize", str(block_size))
                git(repo, "commit", "-q", "--allow-empty", "-m", "Synthetic start")
                commit = git_quiet(repo, "rev-parse", "HEAD")
                subprocess.run(
                    [GIT or "git", "update-ref", "--stdin"],
                    cwd=repo,
                    input="".join(f"create refs/heads/a{n:04d} {commit}\n" for n in range(1500)),
                    text=True,
                    check=True,
                    env={
                        **os.environ,
                        "GIT_CONFIG_GLOBAL": os.devnull,
                        "GIT_CONFIG_SYSTEM": os.devnull,
                    },
                )
                git(repo, "pack-refs", "--all")
                (path,) = rt_stack_paths(repo)
                table = reftable._Table(path.read_bytes())
                self.assertGreater(table.index_root, 0)
                _, records = table._index_block(table.index_root, reftable._Budget())
                child = records[0][1] or table.header_len
                self.assertEqual(ord("i" if block_size == 256 else "r"), table.data[child])
                self.assertEqual(branch, git_quiet(repo, "branch", "--show-current"))
                with rt_counted_work(reftable._WORK_BUDGET, records=800):
                    lanes = self.lanes((("s1", repo),))
                self.assertEqual(([key("s1")], None), lanes[ORC_LANE])

    def test_a_session_whose_ref_index_cannot_place_its_branch_leaves_its_lane_uncertain(
        self,
    ) -> None:
        require_reftable(self)
        repo = self.root / "table"
        git(self.root, "init", "-q", "--ref-format=reftable", "-b", "main", str(repo))
        folder = repo / ".git" / "reftable"
        path = folder / "0x000000000001-0x000000000001-c0ffee00.ref"
        (folder / "tables.list").write_text(path.name + "\n")
        alias, branch = b"refs/heads/old", b"refs/heads/m-ORC-3-catalogue"
        earlier, final = b"refs/heads/earlier", b"refs/heads/zzz"
        refs = rt_table(
            [
                [rt_symref(b"HEAD", alias)],
                [rt_object(earlier)],
                [rt_symref(alias, branch)],
                [rt_object(final)],
            ]
        )
        first, second, third, fourth = rt_block_starts(refs)
        first_entry = rt_index_record(b"HEAD", first)
        earlier_entry = rt_index_record(earlier, second)
        alias_entry = rt_index_record(alias, third)
        last_entry = rt_index_record(final, fourth)
        valid_index = [first_entry, earlier_entry, alias_entry, last_entry]
        path.write_bytes(rt_indexed(refs, valid_index))
        sessions = (("s1", repo),)
        self.assertEqual("m-ORC-3-catalogue", git_quiet(repo, "branch", "--show-current"))
        self.assertEqual(([key("s1")], None), self.lanes(sessions)[ORC_LANE])
        for label, records in (
            ("the chosen pointer skips the branch block", [first_entry, earlier_entry, last_entry]),
            ("the index ends before the ref blocks", [first_entry, earlier_entry]),
            (
                "the preceding block ends at a different key",
                [first_entry, rt_index_record(earlier + b"x", second), alias_entry, last_entry],
            ),
            (
                "the chosen block ends at a different key",
                [first_entry, earlier_entry, rt_index_record(alias + b"x", third), last_entry],
            ),
        ):
            with self.subTest(label=label):
                path.write_bytes(rt_indexed(refs, records))
                self.assertEqual((None, session_join.CANNOT_MATCH), self.lanes(sessions)[ORC_LANE])
        # A second block at the top level must start after the first block's last key.
        second_top = rt_indexed(refs, [last_entry])[len(refs) - 68 : -68]
        path.write_bytes(rt_indexed(refs, valid_index, second_top))
        self.assertEqual((None, session_join.CANNOT_MATCH), self.lanes(sessions)[ORC_LANE])
        # A lookup can fall between two top-level blocks when the branch is unborn.
        second_top = rt_indexed(refs, [alias_entry, last_entry])[len(refs) - 68 : -68]
        path.write_bytes(rt_indexed(refs, [first_entry, earlier_entry], second_top))
        self.assertEqual("m-ORC-3-catalogue", git_quiet(repo, "branch", "--show-current"))
        self.assertEqual(([key("s1")], None), self.lanes(sessions)[ORC_LANE])
        # A valid leaf route does not rescue a parent that gives its child the wrong last key.
        lower_pos = len(refs) - 68
        top = rt_indexed(refs, [rt_index_record(final + b"x", lower_pos)])[lower_pos:-68]
        two_levels = bytearray(rt_indexed(refs, valid_index, top))
        two_levels[-44:-36] = (len(two_levels) - 68 - len(top)).to_bytes(8, "big")
        path.write_bytes(rt_reseal(bytes(two_levels)))
        self.assertEqual((None, session_join.CANNOT_MATCH), self.lanes(sessions)[ORC_LANE])
        # With no preceding index entry, the seek must start at the first physical ref block.
        hidden_first = rt_table(
            [[rt_object(b"AUTO_MERGE")], [rt_symref(b"HEAD", branch), rt_object(branch)]]
        )
        _, head_block = rt_block_starts(hidden_first)
        path.write_bytes(rt_indexed(hidden_first, [rt_index_record(branch, head_block)]))
        self.assertEqual((None, session_join.CANNOT_MATCH), self.lanes(sessions)[ORC_LANE])
        path.write_bytes(rt_indexed(refs, valid_index))
        # This tiny table trips the same work cap without risking an expensive mutant.
        with mock.patch.object(reftable, "_WORK_BUDGET", 1):
            self.assertEqual((None, session_join.CANNOT_MATCH), self.lanes(sessions)[ORC_LANE])

    def test_a_session_whose_ref_index_points_outside_its_blocks_leaves_its_lane_uncertain(
        self,
    ) -> None:
        require_reftable(self)
        repo = self.root / "table"
        git(self.root, "init", "-q", "--ref-format=reftable", "-b", "main", str(repo))
        folder = repo / ".git" / "reftable"
        path = folder / "0x000000000001-0x000000000001-c0ffee00.ref"
        (folder / "tables.list").write_text(path.name + "\n")
        sessions = (("s1", repo),)
        branch_head = rt_symref(b"HEAD", b"refs/heads/ORC-3-catalogue")
        # A lower index block whose entry points forward, at the root above it: followed, the
        # two would send the seek round until the work cap stopped it.
        refs = rt_table([[branch_head]])
        lower_pos = len(refs) - 68
        root = rt_indexed(refs, [rt_index_record(b"HEAD", lower_pos)])[lower_pos:-68]
        root_pos = lower_pos + len(root)

        def two_levels(lower_points_at: int) -> bytes:
            data = bytearray(rt_indexed(refs, [rt_index_record(b"HEAD", lower_points_at)], root))
            self.assertEqual(root, data[root_pos:-68])
            data[-44:-36] = root_pos.to_bytes(8, "big")
            return rt_reseal(bytes(data))

        # The control: the root points down at the lower block, and it at the ref block.
        path.write_bytes(two_levels(0))
        self.assertEqual("ORC-3-catalogue", git_quiet(repo, "branch", "--show-current"))
        self.assertEqual(([key("s1")], None), self.lanes(sessions)[ORC_LANE])
        # Git itself would follow this loop without end, so Git is not asked.
        path.write_bytes(two_levels(root_pos))
        with rt_counted_work(reftable._WORK_BUDGET, records=16):
            self.assertEqual((None, session_join.CANNOT_MATCH), self.lanes(sessions)[ORC_LANE])
        # An index block made of the header's update indexes, whose one entry leads to the first
        # ref block: Git writes no block inside the header, so a pointer there is damage.
        in_header = rt_table([[branch_head, rt_object(b"ZZz")]], low=0x6900000F00185A5A)
        in_header = in_header[:16] + bytes.fromhex("7a00000004000100") + in_header[24:]
        self.assertEqual(b"i", in_header[8:9])
        path.write_bytes(rt_indexed(rt_reseal(in_header), [rt_index_record(b"ZZz", 8)]))
        self.assertEqual((None, session_join.CANNOT_MATCH), self.lanes(sessions)[ORC_LANE])

    def test_a_session_whose_older_table_breaks_after_head_s_block_leaves_its_lane_uncertain(
        self,
    ) -> None:
        require_reftable(self)
        keep_tables(self)
        repo = self.root / "table"
        git(self.root, "init", "-q", "--ref-format=reftable", "-b", "main", str(repo))
        folder = repo / ".git" / "reftable"
        for table in folder.glob("*.ref"):
            table.unlink()
        older = folder / "0x000000000001-0x000000000001-c0ffee01.ref"
        newer = folder / "0x000000000002-0x000000000002-c0ffee02.ref"
        (folder / "tables.list").write_text(f"{older.name}\n{newer.name}\n")
        # The branch sorts past every ref of the older table, so its own lookup runs off that
        # table's index and reads only the last two blocks.
        newer.write_bytes(
            rt_table([[rt_symref(b"HEAD", b"refs/heads/zzz-ORC-3-catalogue")]], low=2, high=2)
        )
        names = [b"HEAD", b"refs/heads/a", b"refs/heads/b", b"refs/heads/c"]
        refs = rt_table(
            [[rt_symref(b"HEAD", b"refs/heads/old")], *([rt_object(name)] for name in names[1:])]
        )
        starts = rt_block_starts(refs)
        good = rt_indexed(
            refs, [rt_index_record(*entry) for entry in zip(names, starts, strict=True)]
        )
        sessions = (("s1", repo),)
        older.write_bytes(good)
        self.assertEqual("zzz-ORC-3-catalogue", git_quiet(repo, "branch", "--show-current"))
        self.assertEqual(([key("s1")], None), self.lanes(sessions)[ORC_LANE])
        # HEAD ends its block, so Git reads on into the next one, whose restart count is damaged.
        older.write_bytes(good[: starts[2] - 2] + b"\xff\xff" + good[starts[2] :])
        with self.assertRaises(subprocess.CalledProcessError):
            git_quiet(repo, "branch", "--show-current")
        self.assertEqual((None, session_join.CANNOT_MATCH), self.lanes(sessions)[ORC_LANE])

    def test_a_session_whose_first_ref_block_is_not_one_leaves_its_lane_uncertain(self) -> None:
        require_reftable(self)
        branch = "zzz-ORC-3-catalogue"
        # Thirty refs that sort before HEAD put it past the first two of the 256-byte blocks, so
        # the index's way to it passes the first block by.
        before_head = "".join(
            f"create A{chr(65 + n // 26)}{chr(65 + n % 26)}_REF {{commit}}\n" for n in range(30)
        )
        for object_format in ("sha1", "sha256"):
            with self.subTest(object_format=object_format):
                repo = self.root / f"table-{object_format}"
                git(
                    self.root,
                    "init",
                    "-q",
                    "--ref-format=reftable",
                    f"--object-format={object_format}",
                    "-b",
                    branch,
                    str(repo),
                )
                git(repo, "config", "reftable.blockSize", "256")
                git(repo, "commit", "-q", "--allow-empty", "-m", "Synthetic start")
                commit = git_quiet(repo, "rev-parse", "HEAD")
                subprocess.run(
                    [GIT or "git", "update-ref", "--stdin"],
                    cwd=repo,
                    input=before_head.format(commit=commit),
                    text=True,
                    check=True,
                    env={
                        **os.environ,
                        "GIT_CONFIG_GLOBAL": os.devnull,
                        "GIT_CONFIG_SYSTEM": os.devnull,
                    },
                )
                git(repo, "pack-refs", "--all")
                (path,) = rt_stack_paths(repo)
                data = path.read_bytes()
                table = reftable._Table(data)
                _, previous, _ = table.index_seek(b"HEAD", reftable._Budget())
                self.assertIsNotNone(previous, git_version())
                self.assertGreater(0 if previous is None else previous[1], 0, git_version())
                sessions = (("s1", repo),)
                self.assertEqual(branch, git_quiet(repo, "branch", "--show-current"))
                self.assertEqual(([key("s1")], None), self.lanes(sessions)[ORC_LANE])
                # The first block's type, outside the footer's seal: Git then reads no refs
                # from the table, and names no branch.
                damaged = bytearray(data)
                damaged[table.header_len] = ord("o")
                path.write_bytes(bytes(damaged))
                self.assertEqual("", git_quiet(repo, "branch", "--show-current"))
                self.assertEqual((None, session_join.CANNOT_MATCH), self.lanes(sessions)[ORC_LANE])

    def test_a_branch_that_may_be_another_never_lets_a_lane_say_none_found(self) -> None:
        folder = self.worktree("scratch-1251")
        git(self.repo, "branch", "ORC-3-catalogue")
        loose = self.repo / ".git" / "refs" / "heads" / "old"
        # A loose branch file Compass cannot read, where Git may well follow it.
        loose.write_bytes(b"ref: refs/heads/a" + b"a" * 400 + b"\n")
        git(folder, "symbolic-ref", "HEAD", "refs/heads/old")
        self.assertEqual((None, session_join.CANNOT_MATCH), self.lanes((("s1", folder),))[ORC_LANE])

    def test_a_reftable_checkout_with_a_commit_in_its_head_file_never_says_none_found(
        self,
    ) -> None:
        require_reftable(self)
        table = self.root / "table"
        git(self.root, "init", "-q", "--ref-format=reftable", "-b", "ORC-3-catalogue", str(table))
        git(table, "commit", "-q", "--allow-empty", "-m", "Synthetic start")
        git(table, "remote", "add", "origin", "git@github.com:paper-kite/atlas.git")
        (table / ".git" / "HEAD").write_text(git_quiet(table, "rev-parse", "HEAD") + "\n")
        self.assertEqual("ORC-3-catalogue", git_quiet(table, "branch", "--show-current"))
        self.assertEqual((None, session_join.CANNOT_MATCH), self.lanes((("s1", table),))[ORC_LANE])
        # Beside a session whose branch is read, the lane still cannot say nobody works on it.
        self.assertEqual(
            (None, session_join.CANNOT_MATCH),
            self.lanes((("s1", table), ("s2", self.repo)))[ORC_LANE],
        )

    def test_a_files_checkout_with_a_second_object_format_cannot_say_who_works_on_a_lane(
        self,
    ) -> None:
        folder = self.worktree("ORC-3-catalogue")
        # Packed refs leave no loose branch file for the read to trip on.
        git(self.repo, "pack-refs", "--all")
        config = self.repo / ".git" / "config"
        original = config.read_bytes()
        version_1 = original.replace(b"repositoryformatversion = 0", b"repositoryformatversion = 1")
        self.assertNotEqual(original, version_1)
        config.write_bytes(version_1)
        # The control: with no second format the branch is read and the lane lists the session.
        self.assertEqual(([key("s1")], None), self.lanes((("s1", folder),))[ORC_LANE])
        # Whether Git takes it depends on how it was built, so the lane cannot say none works on
        # it, in a linked worktree or the main checkout and however the key is spelled.
        for spelling in (
            b"[extensions]\n\tcompatObjectFormat = sha256\n",
            b"[EXTENSIONS]\n\tcompatobjectformat = sha256\n",
        ):
            for label, session in (("a linked worktree", folder), ("the main checkout", self.repo)):
                with self.subTest(spelling=spelling, label=label):
                    config.write_bytes(version_1 + spelling)
                    lanes = self.lanes((("s1", session),))
                    self.assertEqual((None, session_join.CANNOT_MATCH), lanes[ORC_LANE])

    def test_a_files_checkout_whose_config_git_cannot_parse_cannot_say_who_works_on_a_lane(
        self,
    ) -> None:
        folder = self.worktree("ORC-3-catalogue")
        git(self.repo, "pack-refs", "--all")
        config = self.repo / ".git" / "config"
        original = config.read_bytes()
        self.assertEqual(([key("s1")], None), self.lanes((("s1", folder),))[ORC_LANE])
        # Git stops with "bad config line" on a header with spaces inside the brackets.
        config.write_bytes(original + b"[ extensions ]\n\tnoop = 1\n")
        self.assertEqual((None, session_join.CANNOT_MATCH), self.lanes((("s1", folder),))[ORC_LANE])
        config.write_bytes(original)
        self.assertEqual(([key("s1")], None), self.lanes((("s1", folder),))[ORC_LANE])

    def test_a_listed_repository_joins_a_key_and_another_repository_names_nothing(self) -> None:
        self.listed("paper-kite/atlas", "synthetic-owner/synthetic-listed")
        inside = self.worktree("ORC-3-catalogue")
        outside = self.worktree("orc-3-signal", self.other)
        self.assertEqual(
            ([key("s1")], None), self.lanes((("s1", inside), ("s2", outside)))[ORC_LANE]
        )
        # A branch in an unlisted repository is no evidence, so alone it cannot say none was found.
        self.assertEqual(
            (None, session_join.CANNOT_MATCH), self.lanes((("s2", outside),))[ORC_LANE]
        )
        # With a listed checkout also read, the lane was checked and the other session is no one's.
        both = self.lanes((("s2", outside), ("s3", self.witness())))
        self.assertEqual(([], session_join.NONE_FOUND), both[ORC_LANE])
        # The list stays in the process, like the branch and the remote.
        self.assertNotIn(b"synthetic-listed", self.body)

    def test_a_checkout_with_no_origin_names_no_key_when_repositories_are_listed(self) -> None:
        self.listed("paper-kite/atlas")
        bare = self.root / "bare"
        bare.mkdir()
        git(bare, "init", "-q", "-b", "ORC-3-catalogue")
        lanes = self.lanes((("s1", bare), ("s2", self.witness())))
        self.assertEqual(([], session_join.NONE_FOUND), lanes[ORC_LANE])

    def test_a_checkout_whose_repository_is_unknown_makes_a_listed_key_cant_tell(self) -> None:
        self.listed("paper-kite/atlas")
        alias = self.root / "alias"
        alias.mkdir()
        git(alias, "init", "-q", "-b", "main")
        git(alias, "remote", "add", "origin", "git@github-work:paper-kite/atlas.git")
        named = self.worktree("ORC-3-catalogue", alias)
        lanes = self.lanes((("s1", named), ("s2", self.witness())))
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[ORC_LANE])
        # A branch that names no key in that checkout changes nothing.
        quiet = self.worktree("tidy-up", alias)
        self.assertEqual(
            ([], session_join.NONE_FOUND),
            self.lanes((("s1", quiet), ("s2", self.witness())))[ORC_LANE],
        )

    def test_without_a_list_a_key_joins_from_any_repository(self) -> None:
        outside = self.worktree("ORC-3-catalogue", self.other)
        self.assertEqual(([key("s2")], None), self.lanes((("s2", outside),))[ORC_LANE])

    def test_a_listed_key_in_a_listed_repository_is_matched_whatever_the_origin_s_case(
        self,
    ) -> None:
        self.listed("paper-kite/atlas")
        git(self.repo, "remote", "set-url", "origin", "https://github.com/Paper-Kite/Atlas")
        inside = self.worktree("ORC-3-catalogue")
        self.assertEqual(([key("s1")], None), self.lanes((("s1", inside),))[ORC_LANE])

    def test_a_branch_naming_one_lane_joins_it_without_lane_folders(self) -> None:
        github = self.worktree("jared/1180-links")
        linear = self.worktree("ORC-3-catalogue")
        (linear / "deep").mkdir()
        lanes = self.lanes((("s1", github), ("s2", linear / "deep"), ("s3", self.repo)))
        self.assertEqual(([key("s1")], None), lanes[GH_LANE])
        self.assertEqual(([key("s2")], None), lanes[ORC_LANE])
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[LOCAL_LANE])
        self.assertIn(b"Its branch jared/1180-links names this issue.", self.body)
        self.assertNotIn(b"paper-kite/atlas.git", self.body)

    def test_a_reader_sees_a_safe_matched_branch_or_the_bare_session_key(self) -> None:
        for branch, explanation in (
            ("feature/1180-lens", "Its branch feature/1180-lens names this issue."),
            ("1180/Users/mock/Private/work", None),
        ):
            with self.subTest(branch=branch):
                checkout = self.worktree(branch)
                payload = self.payload((("one", checkout),))
                item = next(row for row in payload["lanes"] if row["id"] == GH_LANE)
                expected = (
                    {"key": key("one"), "linkedBy": explanation} if explanation else key("one")
                )
                self.assertEqual([expected], item["sessions"])
                self.assertIsNone(item["sessionsReason"])
                self.assertNotIn(b"/Users/mock/Private/work", self.body)

    def test_a_branch_naming_two_lanes_or_none_joins_neither(self) -> None:
        both = self.worktree("1180-and-orc-3")
        lanes = self.lanes((("s1", both), ("s2", self.repo)))
        # That session may be working on either lane, so neither can say none was found.
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[GH_LANE])
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[ORC_LANE])
        none = self.lanes((("s2", self.witness()),))
        self.assertEqual(([], session_join.NONE_FOUND), none[GH_LANE])
        self.assertEqual(([], session_join.NONE_FOUND), none[ORC_LANE])
        # A branch that names no issue at all, such as the default branch a coordinating session
        # sits on, is no evidence that nobody works on a lane (owner ruling, 2026-12-07).
        main = self.lanes((("s2", self.repo),))
        self.assertEqual((None, session_join.CANNOT_MATCH), main[GH_LANE])
        self.assertEqual((None, session_join.CANNOT_MATCH), main[ORC_LANE])
        # A lane another session joined keeps that session and says the list may be incomplete.
        github = self.worktree("1180-links")
        joined = self.lanes((("s1", both), ("s3", github)))
        self.assertEqual(([key("s3")], "cannot-match"), joined[GH_LANE])
        self.assertEqual((None, session_join.CANNOT_MATCH), joined[ORC_LANE])

    def test_a_reader_keeps_matches_when_a_branch_names_their_lane_from_an_unknown_origin(
        self,
    ) -> None:
        origin = "git@github-work:paper-kite/atlas.git"
        lane_folders = {GH_LANE: str(self.repo), ORC_LANE: str(self.other)}
        known = (("gh-match", self.repo), ("orc-match", self.other))
        for branch, orc_reason in (("1180-and-orc-3", "cannot-match"), ("1180-links", None)):
            with self.subTest(branch=branch):
                alias = self.clone(branch, origin, branch)
                lanes = self.lanes((*known, ("unplaced", alias)), lane_folders=lane_folders)
                self.assertEqual(([key("gh-match")], "cannot-match"), lanes[GH_LANE])
                self.assertEqual(([key("orc-match")], orc_reason), lanes[ORC_LANE])

    def test_a_github_number_from_another_repository_is_not_evidence(self) -> None:
        elsewhere = self.worktree("1180-links", self.other)
        lanes = self.lanes((("s1", elsewhere),))
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[GH_LANE])
        # The same checkout's branch was read, so the Linear lane was checked.
        self.assertEqual(([], session_join.NONE_FOUND), lanes[ORC_LANE])

    def test_an_origin_kept_only_in_a_legacy_remotes_file_cannot_match(self) -> None:
        github = self.worktree("1180-links")
        # A second clone of the lane's repository is the evidence that lets a lane say none found.
        clone = self.root / "atlas-2"
        clone.mkdir()
        git(clone, "init", "-q", "-b", "77-elsewhere")
        git(clone, "remote", "add", "origin", "git@github.com:paper-kite/atlas.git")
        folders = (("s1", github), ("s2", clone))
        git_dir = self.repo / ".git"
        (git_dir / "remotes").mkdir()
        (git_dir / "branches").mkdir()
        # Older clones carry these folders empty, and the config's origin still joins.
        self.assertEqual(([key("s1")], None), self.lanes(folders)[GH_LANE])
        git(self.repo, "remote", "remove", "origin")
        (git_dir / "remotes" / "origin").write_text("URL: git@github.com:paper-kite/atlas.git\n")
        # Git reads that file as the origin, so s1 may be on this lane: the board says it can't
        # tell which sessions work on this, never that none does.
        self.assertEqual((None, session_join.CANNOT_MATCH), self.lanes(folders)[GH_LANE])
        (git_dir / "remotes" / "origin").unlink()
        self.assertEqual(([], session_join.NONE_FOUND), self.lanes(folders)[GH_LANE])

    def test_a_person_who_links_the_issue_in_a_prompt_joins_its_item_from_main(self) -> None:
        # A coordinating session on the default branch, driving the work from worktrees.
        for prompts, lane, reason in (
            (
                ("Work on https://github.com/paper-kite/atlas/issues/1180 please", ""),
                GH_LANE,
                "Its first prompt names this issue.",
            ),
            (
                ("Hello", "Now Paper-Kite/Atlas#1180."),
                GH_LANE,
                "Its latest prompt names this issue.",
            ),
            (
                ("See https://linear.app/orchard-labs/issue/ORC-3/catalogue", ""),
                ORC_LANE,
                "Its first prompt names this issue.",
            ),
        ):
            with self.subTest(prompts=prompts):
                lanes = self.lanes((("s1", self.repo),), prompts={"s1": prompts})
                self.assertEqual(([key("s1")], None), lanes[lane])
                self.assertIn(reason.encode(), self.body)
                # The main branch is no evidence about the other item.
                other = ORC_LANE if lane == GH_LANE else GH_LANE
                self.assertEqual((None, session_join.CANNOT_MATCH), lanes[other])

    def test_a_person_s_ended_session_still_joins_the_issue_its_prompt_linked(self) -> None:
        lanes = self.lanes(
            (("s1", self.repo),),
            ended=frozenset({"s1"}),
            prompts={"s1": ("Fix paper-kite/atlas#1180", "")},
        )
        self.assertEqual(([key("s1")], None), lanes[GH_LANE])

    def test_a_prompt_linking_two_items_joins_neither(self) -> None:
        both = ("paper-kite/atlas#1180, then https://linear.app/orchard-labs/issue/ORC-3", "")
        lanes = self.lanes((("s1", self.witness()),), prompts={"s1": both})
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[GH_LANE])
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[ORC_LANE])
        # So does a prompt that disagrees with the branch.
        orc = self.worktree("ORC-3-catalogue")
        lanes = self.lanes((("s1", orc),), prompts={"s1": ("Fix paper-kite/atlas#1180", "")})
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[GH_LANE])
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[ORC_LANE])

    def test_a_prompt_also_linking_an_issue_outside_the_plan_joins_the_one_inside(self) -> None:
        text = ("Compare other-harbor/signal#5 with paper-kite/atlas#1180", "")
        lanes = self.lanes((("s1", self.repo),), prompts={"s1": text})
        self.assertEqual(([key("s1")], None), lanes[GH_LANE])

    def test_text_that_only_resembles_an_issue_link_joins_nothing(self) -> None:
        for text in (
            "Fix #1180",
            "atlas#1180",
            "Bump to paper-kite/atlas#1180.5",
            "other-harbor/atlas#1180",
            "https://github.com/paper-kite/atlas/pull/1180",
            "https://github.com/paper-kite/atlas/issues/11800",
            "ORC-3",
            "https://linear.app/other-team/issue/ORC-3",
            "x/paper-kite/atlas#1180",
        ):
            with self.subTest(text=text):
                lanes = self.lanes((("s1", self.witness()),), prompts={"s1": (text, text)})
                self.assertEqual(([], session_join.NONE_FOUND), lanes[GH_LANE])
                self.assertEqual(([], session_join.NONE_FOUND), lanes[ORC_LANE])

    def test_a_link_at_the_end_of_a_cut_prompt_joins_nothing(self) -> None:
        # The board keeps 140 characters of a prompt, so `#11805` may have been cut to `#1180`.
        link = "paper-kite/atlas#1180"
        cut = "x" * (140 - len(link) - 1) + " " + link
        self.assertEqual(140, len(cut))
        lanes = self.lanes((("s1", self.witness()),), prompts={"s1": (cut, "")})
        self.assertEqual(([], session_join.NONE_FOUND), lanes[GH_LANE])
        # The same link with text after it, or in a shorter prompt, was not cut.
        for text in (cut + " and go", "Fix " + link):
            with self.subTest(text=text):
                lanes = self.lanes((("s1", self.witness()),), prompts={"s1": (text, "")})
                self.assertEqual(([key("s1")], None), lanes[GH_LANE])

    def test_an_ended_session_with_an_unknown_or_unrecorded_folder_joins_by_its_prompt(
        self,
    ) -> None:
        prompts = {"s1": ("Fix paper-kite/atlas#1180", "")}
        # A folder Compass cannot look up, such as a relative path.
        lanes = self.lanes(
            (("s1", Path("relative/cwd")), ("s2", self.witness())),
            ended=frozenset({"s1"}),
            prompts=prompts,
        )
        self.assertEqual(([key("s1")], None), lanes[GH_LANE])
        # No folder recorded at all: the board publishes no folder entry for an ended session.
        lanes = self.lanes((("s2", self.witness()),), prompts=prompts)
        self.assertEqual(([key("s1")], None), lanes[GH_LANE])
        self.assertEqual(([], session_join.NONE_FOUND), lanes[ORC_LANE])

    def test_a_session_on_main_joins_the_item_whose_worktree_its_subagents_edit(self) -> None:
        # A coordinating session sits on main while its subagents write in an issue worktree.
        github = self.worktree("1180-links")
        (github / "src").mkdir()
        lanes = self.lanes((("s1", self.repo),), edits={"s1": (github / "src",)})
        self.assertEqual(([key("s1")], None), lanes[GH_LANE])
        self.assertIn(b"It edited files on branch 1180-links, which names this issue.", self.body)
        # Its edits are only a sample, and main names no issue, so nothing settles the Linear lane.
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[ORC_LANE])
        self.assertNotIn(str(github).encode(), self.body)

    def test_an_ended_session_does_not_join_by_the_checkout_of_a_file_it_edited(self) -> None:
        github = self.worktree("1180-links")
        lanes = self.lanes((("s1", self.repo),), ended=frozenset({"s1"}), edits={"s1": (github,)})
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[GH_LANE])

    def test_edits_in_two_items_worktrees_join_neither(self) -> None:
        github = self.worktree("1180-links")
        orc = self.worktree("ORC-3-catalogue")
        lanes = self.lanes((("s1", self.repo),), edits={"s1": (github, orc)})
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[GH_LANE])
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[ORC_LANE])
        # So do an edit and a branch that disagree.
        lanes = self.lanes((("s1", orc),), edits={"s1": (github,)})
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[GH_LANE])
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[ORC_LANE])

    def test_an_edit_outside_any_checkout_or_in_a_gone_folder_names_nothing(self) -> None:
        loose = self.root / "loose"
        loose.mkdir()
        for folder in (loose, self.root / "gone"):
            with self.subTest(folder=folder.name):
                lanes = self.lanes((("s1", self.witness()),), edits={"s1": (folder,)})
                self.assertEqual(([], session_join.NONE_FOUND), lanes[GH_LANE])
                self.assertEqual(([], session_join.NONE_FOUND), lanes[ORC_LANE])

    def test_an_edited_folder_compass_cannot_look_up_cannot_tell(self) -> None:
        lanes = self.lanes((("s1", self.witness()),), edits={"s1": (Path("relative/folder"),)})
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[GH_LANE])
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[ORC_LANE])

    def test_an_edited_checkout_on_another_issue_settles_no_item(self) -> None:
        # The edits Compass reads are a sample: the transcript's tail, recent subagents, a few
        # folders. A checkout among them is no evidence the session works on nothing else.
        lanes = self.lanes((("s1", self.repo),), edits={"s1": (self.witness(),)})
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[GH_LANE])
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[ORC_LANE])

    def test_a_lane_folder_wins_over_an_edited_checkout(self) -> None:
        github = self.worktree("1180-links")
        lanes = self.lanes(
            (("s1", self.repo),),
            lane_folders={ORC_LANE: str(self.repo)},
            edits={"s1": (github,)},
        )
        self.assertEqual(([key("s1")], None), lanes[ORC_LANE])
        self.assertNotIn(b"It edited files", self.body)

    def test_without_git_reads_an_edited_checkout_cannot_tell(self) -> None:
        github = self.worktree("1180-links")
        lanes = self.lanes((("s1", self.repo),), git_probe_enabled=False, edits={"s1": (github,)})
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[GH_LANE])

    def test_a_lane_folder_wins_over_a_prompt(self) -> None:
        lanes = self.lanes(
            (("s1", self.repo),),
            lane_folders={ORC_LANE: str(self.repo)},
            prompts={"s1": ("Fix paper-kite/atlas#1180", "")},
        )
        self.assertEqual(([key("s1")], None), lanes[ORC_LANE])
        self.assertNotIn(b"prompt names this issue", self.body)

    def test_a_dated_or_versioned_branch_names_no_issue(self) -> None:
        for branch in ("2026-12-01-1180", "release/1.180", "fix-1180", "1180.x"):
            with self.subTest(branch=branch):
                lanes = self.lanes((("s1", self.worktree(branch)), ("s2", self.witness())))
                self.assertEqual(([], session_join.NONE_FOUND), lanes[GH_LANE])

    def test_a_person_on_a_key_with_a_dotted_word_joins_that_lane(self) -> None:
        lanes = self.lanes((("s1", self.worktree("jared/orc-3.wip")),))
        self.assertEqual(([key("s1")], None), lanes[ORC_LANE])

    def test_one_lane_folder_wins_over_the_branch(self) -> None:
        github = self.worktree("1180-links")
        lanes = self.lanes((("s1", github),), lane_folders={ORC_LANE: str(github)})
        self.assertEqual(([key("s1")], None), lanes[ORC_LANE])
        # The folder settled that session, so no checkout was read that could name this lane.
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[GH_LANE])

    def test_two_lane_folders_join_no_lane_and_do_not_fall_back_to_the_branch(self) -> None:
        github = self.worktree("1180-links")
        lanes = self.lanes(
            (("s1", github),),
            lane_folders={ORC_LANE: str(self.root), LOCAL_LANE: str(github)},
        )
        # The session sits in both lanes' folders, so neither can say none was found.
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[ORC_LANE])
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[LOCAL_LANE])
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[GH_LANE])

    def test_a_reader_keeps_a_known_session_when_another_is_in_two_lane_folders(self) -> None:
        nested = self.repo / "nested"
        nested.mkdir()
        lanes = self.lanes(
            (("ambiguous", nested), ("known", self.repo)),
            lane_folders={ORC_LANE: str(self.repo), LOCAL_LANE: str(nested)},
        )
        self.assertEqual(([key("known")], "cannot-match"), lanes[ORC_LANE])
        self.assertEqual((None, "cannot-match"), lanes[LOCAL_LANE])

    def test_a_refused_lane_folder_never_says_none_was_found(self) -> None:
        alias = self.root / "atlas-alias"
        alias.symlink_to(self.repo, target_is_directory=True)
        # A checkout naming other issues gives branch evidence for the GitHub lane, but its refused folder
        # might hold a session Compass cannot see.
        for cwd in (self.repo, alias):
            with self.subTest(cwd=cwd):
                lanes = self.lanes(
                    (("s1", cwd), ("s2", self.witness())), lane_folders={GH_LANE: str(alias)}
                )
                self.assertEqual((None, session_join.CANNOT_MATCH), lanes[GH_LANE])
                self.assertEqual(([], session_join.NONE_FOUND), lanes[ORC_LANE])
        github = self.worktree("1180-links")
        lanes = self.lanes((("s2", github),), lane_folders={GH_LANE: str(alias)})
        self.assertEqual(([key("s2")], None), lanes[GH_LANE])

    def test_a_head_branch_git_would_refuse_cannot_tell(self) -> None:
        linked = self.worktree("1180-links")
        gitdir = Path((linked / ".git").read_text().removeprefix("gitdir: ").strip())
        (gitdir / "HEAD").write_bytes(b"ref: refs/heads/.invalid\n")
        lanes = self.lanes((("s1", linked), ("s2", self.repo)))
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[GH_LANE])
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[ORC_LANE])

    def reftable(
        self, name: str, origin: str | None, *settings: tuple[str, str], readable: bool = True
    ) -> Path:
        require_reftable(self)
        folder = self.root / name
        git(self.root, "init", "-q", "--ref-format=reftable", "-b", "1180-links", str(folder))
        if origin is not None:
            git(folder, "remote", "add", "origin", origin)
        for setting, value in settings:
            git(folder, "config", setting, value)
        if not readable:
            # Git follows a linked table list; Compass does not, so it cannot read the branch.
            listing = folder / ".git" / "reftable" / "tables.list"
            moved = self.root / f"{name}-tables.list"
            listing.rename(moved)
            listing.symlink_to(moved)
            self.assertEqual("1180-links", git_quiet(folder, "branch", "--show-current"))
        return folder

    def clone(self, name: str, origin: str, branch: str, *settings: tuple[str, str]) -> Path:
        folder = self.root / name
        git(self.root, "init", "-q", "-b", branch, str(folder))
        git(folder, "commit", "-q", "--allow-empty", "-m", "Synthetic start")
        git(folder, "remote", "add", "origin", origin)
        for setting, value in settings:
            git(folder, "config", setting, value)
        return folder

    def nested_bare_checkout(self) -> Path:
        git(self.other, "switch", "-qc", "ORC-3-signal")
        git(self.repo, "branch", "1180-links")
        bare = self.other / "nested.git"
        git(self.root, "clone", "-q", "--bare", "--branch", "1180-links", str(self.repo), str(bare))
        git(bare, "remote", "set-url", "origin", "git@github.com:paper-kite/atlas.git")
        return bare

    def test_a_reader_sees_the_nested_bare_checkout_join_when_the_setting_is_unset(self) -> None:
        bare = self.nested_bare_checkout()
        folder = bare / "work"
        folder.mkdir()
        self.assertEqual("1180-links", git_quiet(folder, "branch", "--show-current"))
        self.assertEqual(
            "git@github.com:paper-kite/atlas.git", git_quiet(folder, "remote", "get-url", "origin")
        )
        self.assertEqual("ORC-3-signal", git_quiet(self.other, "branch", "--show-current"))

        lanes = self.lanes((("nested", folder), ("evidence", self.repo)))
        self.assertEqual(([key("nested")], None), lanes[GH_LANE])
        self.assertEqual(([], "none-found"), lanes[ORC_LANE])

    def test_a_reader_cannot_place_a_discovered_bare_checkout_with_explicit(self) -> None:
        folder = self.nested_bare_checkout() / "work"
        folder.mkdir()
        self.global_git_config.write_text('[Safe] BareRepository = "explicit" # walked up\n')
        identity = folder.parent.stat()
        open_file = os.open
        bare_opens: list[str] = []

        def observe(path: str, *args: Any, **kwargs: Any) -> int:
            directory = kwargs.get("dir_fd")
            if (
                path in {"HEAD", "config"}
                and directory is not None
                and os.path.samestat(os.fstat(directory), identity)
            ):
                bare_opens.append(path)
            return open_file(path, *args, **kwargs)

        with mock.patch.object(os, "open", side_effect=observe):
            self.assert_checkout_leaves_lanes_uncertain(folder)
        self.assertEqual([], bare_opens)
        self.assertNotIn(b"1180-links", self.body)
        self.assertNotIn(b"ORC-3-signal", self.body)

    def test_a_reader_sees_the_bare_checkout_join_when_global_all_overrides_system(self) -> None:
        bare = self.nested_bare_checkout()
        system = self.root / "system.gitconfig"
        system.write_text("[safe]\n bareRepository = explicit\n")
        self.global_git_config.write_text(
            '[safe]\n bareRepository = explicit\n bareRepository = al"l"\n'
        )
        with mock.patch.dict(
            os.environ, {"GIT_CONFIG_NOSYSTEM": "0", "GIT_CONFIG_SYSTEM": str(system)}
        ):
            self.assertEqual(([key("nested")], None), self.lanes((("nested", bare),))[GH_LANE])

    def test_a_reader_can_disable_the_system_setting_with_nosystem(self) -> None:
        bare = self.nested_bare_checkout()
        system = self.root / "system.gitconfig"
        system.write_text("[safe]\n bareRepository = explicit\n")
        with mock.patch.dict(os.environ, {"GIT_CONFIG_SYSTEM": str(system)}):
            for disabled in ("1", "YeS", "0x1", "1k"):
                with (
                    self.subTest(disabled=disabled),
                    mock.patch.dict(os.environ, {"GIT_CONFIG_NOSYSTEM": disabled}),
                ):
                    self.assertEqual(
                        ([key("nested")], None), self.lanes((("nested", bare),))[GH_LANE]
                    )
            for enabled in ("", "false", "00"):
                with (
                    self.subTest(enabled=enabled),
                    mock.patch.dict(os.environ, {"GIT_CONFIG_NOSYSTEM": enabled}),
                ):
                    self.assert_checkout_leaves_lanes_uncertain(bare)

    @unittest.skipIf(os.geteuid() == 0, "root reads the global config whatever its mode")
    def test_a_reader_cannot_place_a_discovered_bare_checkout_with_unreadable_config(self) -> None:
        bare = self.nested_bare_checkout()
        self.global_git_config.write_text("[safe]\n bareRepository = all\n")
        self.global_git_config.chmod(0)
        self.addCleanup(self.global_git_config.chmod, 0o600)
        self.assert_checkout_leaves_lanes_uncertain(bare)

    def test_a_reader_sees_the_bare_checkout_join_even_if_its_own_config_says_explicit(
        self,
    ) -> None:
        bare = self.nested_bare_checkout()
        with (bare / "config").open("a") as config:
            config.write("[safe]\n bareRepository = explicit\n")
        self.assertEqual(([key("nested")], None), self.lanes((("nested", bare),))[GH_LANE])

    def test_a_reader_sees_a_non_bare_checkout_join_with_explicit(self) -> None:
        checkout = self.worktree("1180-links")
        self.global_git_config.write_text("[safe]\n bareRepository = explicit\n")
        self.assertEqual(([key("worktree")], None), self.lanes((("worktree", checkout),))[GH_LANE])

    def test_a_reader_sees_a_non_bare_checkout_join_when_the_bare_policy_is_unknown(self) -> None:
        checkout = self.worktree("1180-links")
        self.global_git_config.mkdir()
        self.assertEqual(([key("worktree")], None), self.lanes((("worktree", checkout),))[GH_LANE])

    def test_a_reader_cannot_place_a_bare_checkout_when_the_system_location_is_unknown(
        self,
    ) -> None:
        bare = self.nested_bare_checkout()
        with mock.patch.dict(os.environ, {"GIT_CONFIG_NOSYSTEM": "0", "PATH": ""}):
            os.environ.pop("GIT_CONFIG_SYSTEM", None)
            self.assert_checkout_leaves_lanes_uncertain(bare)
            self.global_git_config.write_text("[safe]\n bareRepository = all\n")
            self.assertEqual(([key("nested")], None), self.lanes((("nested", bare),))[GH_LANE])

    def test_a_reader_cannot_place_a_bare_checkout_with_explicit_in_the_normal_system_file(
        self,
    ) -> None:
        bare = self.nested_bare_checkout()
        system = self.root / "system.gitconfig"
        read_value = plan_checkouts._bare_config_value
        realpath = os.path.realpath
        cellar = "/opt/homebrew/Cellar/git/2.56.1/bin/git"

        for platform, candidate, resolved, config in (
            ("linux", "/usr/bin/git", "/usr/bin/git", "/etc/gitconfig"),
            ("linux", "/bin/git", "/usr/bin/git", "/etc/gitconfig"),
            ("darwin", "/opt/homebrew/bin/git", cellar, "/opt/homebrew/etc/gitconfig"),
            ("darwin", "/opt/homebrew/opt/git/bin/git", cellar, "/opt/homebrew/etc/gitconfig"),
            ("darwin", "/opt/local/bin/git", "/opt/local/bin/git", "/opt/local/etc/gitconfig"),
        ):
            system.write_text("[safe]\n bareRepository = explicit\n")
            with (
                self.subTest(candidate=candidate),
                mock.patch.dict(os.environ, {"GIT_CONFIG_NOSYSTEM": "0"}),
                mock.patch.object(sys, "platform", platform),
                mock.patch.object(shutil, "which", return_value=candidate),
                mock.patch.object(
                    os.path,
                    "realpath",
                    side_effect=lambda path, expected=candidate, target=resolved, **kw: (
                        target if path == expected else realpath(path, **kw)
                    ),
                ),
                mock.patch.object(os.path, "isfile", wraps=os.path.isfile) as isfile,
                mock.patch.object(
                    plan_checkouts,
                    "_bare_config_value",
                    side_effect=lambda path, policy, expected=config: read_value(
                        str(system) if path == expected else path, policy
                    ),
                ) as read,
            ):
                isfile.side_effect = lambda path: (
                    path == "/opt/local/libexec/git-core/git-subtree" or Path(path).is_file()
                )
                os.environ.pop("GIT_CONFIG_SYSTEM", None)
                self.assert_checkout_leaves_lanes_uncertain(bare)
                self.assertEqual(
                    [config, str(self.global_git_config)],
                    [call.args[0] for call in read.call_args_list],
                )
                system.write_text("[safe]\n bareRepository = all\n")
                self.assertEqual(([key("nested")], None), self.lanes((("nested", bare),))[GH_LANE])

    def test_a_reader_cannot_place_a_bare_checkout_from_an_unverified_git_installation(
        self,
    ) -> None:
        bare = self.nested_bare_checkout()
        realpath = os.path.realpath
        system = self.root / "system.gitconfig"
        system.write_text("[safe]\n bareRepository = all\n")
        with (
            mock.patch.dict(os.environ, {"GIT_CONFIG_NOSYSTEM": "0"}),
            mock.patch.object(sys, "platform", "darwin"),
            mock.patch.object(shutil, "which") as executable,
            mock.patch.object(os.path, "realpath") as resolve,
            mock.patch.object(os.path, "isfile", return_value=False),
            mock.patch.object(
                plan_checkouts, "_bare_config_value", wraps=plan_checkouts._bare_config_value
            ) as read,
        ):
            os.environ.pop("GIT_CONFIG_SYSTEM", None)
            for candidate, binary in (
                ("/usr/local/bin/git", "/usr/bin/git"),
                ("/opt/homebrew/bin/git", "/opt/homebrew/libexec/git"),
                ("/opt/local/bin/git", "/opt/local/bin/git"),
            ):
                with self.subTest(candidate=candidate):
                    executable.return_value = candidate
                    resolve.side_effect = lambda path, hit=candidate, target=binary, **kw: (
                        target if path == hit else realpath(path, **kw)
                    )
                    read.reset_mock()
                    self.assert_checkout_leaves_lanes_uncertain(bare)
                    self.assertEqual(
                        [str(self.global_git_config)],
                        [call.args[0] for call in read.call_args_list],
                    )
            os.environ["GIT_CONFIG_SYSTEM"] = os.devnull
            self.assert_checkout_leaves_lanes_uncertain(bare)
            os.environ["GIT_CONFIG_SYSTEM"] = str(system)
            self.assert_checkout_leaves_lanes_uncertain(bare)
            self.global_git_config.write_text("[safe]\n bareRepository = all\n")
            self.assertEqual(([key("nested")], None), self.lanes((("nested", bare),))[GH_LANE])

    def test_a_reader_sees_the_home_setting_override_xdg_until_global_replaces_both(self) -> None:
        bare = self.nested_bare_checkout()
        xdg = self.root / ".config"
        (xdg / "git").mkdir(parents=True)
        (xdg / "git" / "config").write_text("[safe]\n bareRepository = explicit\n")
        with mock.patch.dict(os.environ, {"HOME": str(self.root)}):
            os.environ.pop("GIT_CONFIG_GLOBAL")
            os.environ.pop("XDG_CONFIG_HOME", None)
            self.assert_checkout_leaves_lanes_uncertain(bare)
            (self.root / ".gitconfig").write_text("[safe]\n bareRepository = all\n")
            self.assertEqual(([key("nested")], None), self.lanes((("nested", bare),))[GH_LANE])
            (self.root / ".gitconfig").write_text("[include]\n path = unread-by-Compass\n")
            self.global_git_config.write_text("[safe]\n bareRepository = all\n")
            with mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(self.global_git_config)}):
                self.assertEqual(([key("nested")], None), self.lanes((("nested", bare),))[GH_LANE])

    def test_a_reader_without_home_uses_only_explicit_global_paths(self) -> None:
        bare = self.nested_bare_checkout()
        account = self.root / "account"
        account.mkdir()
        (account / ".gitconfig").write_text("[safe]\n bareRepository = all\n")
        xdg = self.root / "xdg" / "git"
        xdg.mkdir(parents=True)
        (xdg / "config").write_text("[safe]\n bareRepository = explicit\n")
        system = self.root / "system.gitconfig"
        system.write_text("[safe]\n bareRepository = explicit\n")
        expanduser = os.path.expanduser
        with (
            mock.patch.dict(
                os.environ, {"GIT_CONFIG_SYSTEM": str(system), "GIT_CONFIG_NOSYSTEM": "0"}
            ),
            mock.patch.object(
                os.path,
                "expanduser",
                side_effect=lambda path: str(account) if path == "~" else expanduser(path),
            ),
            mock.patch.object(
                plan_checkouts, "_bare_config_value", wraps=plan_checkouts._bare_config_value
            ) as read,
        ):
            for name in ("HOME", "GIT_CONFIG_GLOBAL", "XDG_CONFIG_HOME"):
                os.environ.pop(name, None)
            self.assert_checkout_leaves_lanes_uncertain(bare)
            self.assertEqual([str(system)], [call.args[0] for call in read.call_args_list])
            system.write_text("[safe]\n bareRepository = all\n")
            os.environ["XDG_CONFIG_HOME"] = str(xdg.parent)
            read.reset_mock()
            self.assert_checkout_leaves_lanes_uncertain(bare)
            self.assertEqual(
                [str(system), str(xdg / "config")], [call.args[0] for call in read.call_args_list]
            )
            (xdg / "config").write_text("[safe]\n bareRepository = all\n")
            self.assertEqual(([key("nested")], None), self.lanes((("nested", bare),))[GH_LANE])

    def test_a_reader_with_empty_home_uses_git_paths_at_the_filesystem_root(self) -> None:
        bare = self.nested_bare_checkout()
        with (
            mock.patch.dict(os.environ, {"HOME": "", "XDG_CONFIG_HOME": ""}),
            mock.patch.object(
                plan_checkouts,
                "_bare_config_value",
                side_effect=lambda path, _policy: b"explicit" if path == "/.gitconfig" else None,
            ) as read,
        ):
            os.environ.pop("GIT_CONFIG_GLOBAL")
            self.assert_checkout_leaves_lanes_uncertain(bare)
            paths = [call.args[0] for call in read.call_args_list if call.args[0]]
            self.assertEqual(["/.config/git/config", "/.gitconfig"], paths)

    def test_a_reader_cannot_place_a_bare_checkout_from_an_ambiguous_override(self) -> None:
        bare = self.nested_bare_checkout()
        selected = self.root / "override"
        selected.mkdir()
        other = self.root / "different"
        (other / "child").mkdir(parents=True)
        (selected / "child").mkdir()
        alias = selected / "alias"
        alias.symlink_to(other / "child", target_is_directory=True)
        for parent in (selected, other):
            (parent / "chosen.gitconfig").write_text("[safe]\n bareRepository = all\n")
        for scope in ("GIT_CONFIG_SYSTEM", "GIT_CONFIG_GLOBAL"):
            for via in ("alias", "child"):
                with (
                    self.subTest(scope=scope, via=via),
                    mock.patch.dict(
                        os.environ,
                        {
                            "GIT_CONFIG_NOSYSTEM": "0" if scope.endswith("SYSTEM") else "1",
                            scope: str(selected / via / ".." / "chosen.gitconfig"),
                        },
                    ),
                    mock.patch.object(os, "open", wraps=os.open) as opened,
                ):
                    self.assert_checkout_leaves_lanes_uncertain(bare)
                    self.assertFalse(
                        {"alias", "chosen.gitconfig"}
                        & {call.args[0] for call in opened.call_args_list}
                    )

    def test_a_reader_sees_command_settings_override_the_file_and_each_other(self) -> None:
        bare = self.nested_bare_checkout()
        self.global_git_config.write_text("[safe]\n bareRepository = all\n")
        with mock.patch.dict(
            os.environ,
            {
                "GIT_CONFIG_COUNT": "1",
                "GIT_CONFIG_KEY_0": "safe.bareRepository",
                "GIT_CONFIG_VALUE_0": "explicit",
            },
        ):
            self.assert_checkout_leaves_lanes_uncertain(bare)
            for parameters in ("'safe.bareRepository'='all'", "'safe.bareRepository=all'"):
                with (
                    self.subTest(parameters=parameters),
                    mock.patch.dict(os.environ, {"GIT_CONFIG_PARAMETERS": parameters}),
                ):
                    self.assertEqual(
                        ([key("nested")], None), self.lanes((("nested", bare),))[GH_LANE]
                    )

    def test_a_reader_cannot_place_a_bare_checkout_when_a_protected_file_includes_another(
        self,
    ) -> None:
        bare = self.nested_bare_checkout()
        extra = self.root / "extra.gitconfig"
        extra.write_text("[safe]\n bareRepository = explicit\n")
        self.global_git_config.write_text(f"[include]\n path = {extra}\n")
        self.assert_checkout_leaves_lanes_uncertain(bare)

    def test_a_reader_cannot_place_a_bare_checkout_with_invalid_protected_settings(self) -> None:
        bare = self.nested_bare_checkout()
        for setting in ("[safe", "[safe]\n bareRepository = unrecognized\n"):
            with self.subTest(setting=setting):
                self.global_git_config.write_text(setting)
                self.assert_checkout_leaves_lanes_uncertain(bare)
        self.global_git_config.write_text("[safe]\n bareRepository = all\n")
        for environment in (
            {"GIT_CONFIG_COUNT": "-1"},
            {"GIT_CONFIG_COUNT": "one"},
            {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "safe.bareRepository"},
            {"GIT_CONFIG_PARAMETERS": "safe.bareRepository=all"},
            {"GIT_CONFIG_PARAMETERS": "'safe.bareRepository'='unrecognized'"},
            {"GIT_CONFIG_PARAMETERS": "'not-a-key'='value'"},
            {"GIT_CONFIG_PARAMETERS": "'include.path'='/not-read-by-compass'"},
            {"GIT_CONFIG_NOSYSTEM": "unrecognized"},
            {"GIT_CONFIG_NOSYSTEM": "2g"},
            {"GIT_CONFIG_GLOBAL": f"{self.root.name}/relative.gitconfig"},
        ):
            with self.subTest(environment=environment), mock.patch.dict(os.environ, environment):
                os.environ.pop("GIT_CONFIG_VALUE_0", None)
                self.assert_checkout_leaves_lanes_uncertain(bare)

    def test_a_reader_cannot_use_a_quoted_comment_marker_as_a_policy_word(self) -> None:
        bare = self.nested_bare_checkout()
        system = self.root / "system.gitconfig"
        self.global_git_config.write_text('[safe]\n bareRepository = al"l" ; comment\n')
        with mock.patch.dict(
            os.environ, {"GIT_CONFIG_SYSTEM": str(system), "GIT_CONFIG_NOSYSTEM": "0"}
        ):
            for marker in ("#", ";"):
                with (
                    self.subTest(marker=marker),
                    mock.patch.object(
                        plan_checkouts,
                        "_bare_config_value",
                        wraps=plan_checkouts._bare_config_value,
                    ) as read,
                ):
                    system.write_text(f'[safe]\n bareRepository = "all {marker} quoted"\n')
                    self.assert_checkout_leaves_lanes_uncertain(bare)
                    self.assertEqual([str(system)], [call.args[0] for call in read.call_args_list])
            system.write_text('[safe]\n bareRepository = "explicit" # comment\n')
            self.assertEqual(([key("nested")], None), self.lanes((("nested", bare),))[GH_LANE])

    def test_a_reader_cannot_use_a_non_ascii_nosystem_suffix_to_skip_config(self) -> None:
        bare = self.nested_bare_checkout()
        system = self.root / "system.gitconfig"
        system.write_text("[safe]\n bareRepository = explicit\n")
        self.global_git_config.write_text("[safe]\n bareRepository = all\n")
        with (
            mock.patch.dict(
                os.environ, {"GIT_CONFIG_SYSTEM": str(system), "GIT_CONFIG_NOSYSTEM": "1\u212a"}
            ),
            mock.patch.object(
                plan_checkouts, "_bare_config_value", wraps=plan_checkouts._bare_config_value
            ) as read,
        ):
            self.assert_checkout_leaves_lanes_uncertain(bare)
            read.assert_not_called()
            os.environ["GIT_CONFIG_NOSYSTEM"] = "1K"
            self.assertEqual(([key("nested")], None), self.lanes((("nested", bare),))[GH_LANE])
            self.assertEqual(
                [str(self.global_git_config)], [call.args[0] for call in read.call_args_list]
            )

    def test_a_reader_can_use_a_readable_administrator_owned_system_config(self) -> None:
        bare = self.nested_bare_checkout()
        parent = self.root / "admin"
        parent.mkdir()
        system = parent / "system.gitconfig"
        system.write_text("[safe]\n bareRepository = all\n")
        owned = held_directories._owned
        with (
            mock.patch.dict(
                os.environ, {"GIT_CONFIG_SYSTEM": str(system), "GIT_CONFIG_NOSYSTEM": "0"}
            ),
            mock.patch.object(sys, "platform", "linux"),
        ):
            for path in (parent, system):
                identity = path.stat()
                with (
                    self.subTest(administrator_owned=path.name),
                    mock.patch.object(
                        held_directories,
                        "_owned",
                        side_effect=lambda info, target=identity: (
                            owned(info) and not os.path.samestat(info, target)
                        ),
                    ),
                ):
                    self.assertEqual(
                        ([key("nested")], None), self.lanes((("nested", bare),))[GH_LANE]
                    )

    def test_a_reader_can_use_a_null_device_override_as_empty_config(self) -> None:
        bare = self.nested_bare_checkout()
        with mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": os.devnull}):
            self.assertEqual(([key("nested")], None), self.lanes((("nested", bare),))[GH_LANE])

    def test_a_reader_cannot_place_a_bare_checkout_with_a_command_conditional_include(self) -> None:
        bare = self.nested_bare_checkout()
        include = self.root / "conditional.gitconfig"
        include.write_text("[safe]\n bareRepository = explicit\n")
        self.global_git_config.write_text("[safe]\n bareRepository = all\n")
        command = f"'includeIf.gitdir:{bare}/.path'='{include}'"
        with mock.patch.dict(os.environ, {"GIT_CONFIG_PARAMETERS": command}):
            self.assert_checkout_leaves_lanes_uncertain(bare)

    def test_a_reader_with_an_overflowing_command_count_reads_no_command_keys(self) -> None:
        bare = self.nested_bare_checkout()
        requested: list[str] = []
        getitem = type(os.environ).__getitem__

        def observe(environ: Any, name: str) -> str:
            if name.startswith("GIT_CONFIG_KEY_"):
                requested.append(name)
                # Bound the mutant to one request even when the declared count is enormous.
                raise KeyError(name)
            return getitem(environ, name)

        # A shell that exports its own GIT_CONFIG_KEY_n pairs (a git wrapper does) must not reach the
        # observer through ordinary environment copies, so the test owns the whole family.
        environ = {
            name: value
            for name, value in os.environ.items()
            if not name.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_"))
        }
        environ["GIT_CONFIG_COUNT"] = str(2**31)
        with (
            mock.patch.dict(os.environ, environ, clear=True),
            mock.patch.object(type(os.environ), "__getitem__", observe),
        ):
            self.assert_checkout_leaves_lanes_uncertain(bare)
            self.assertEqual([], requested)

    def test_a_reader_cannot_skip_system_config_with_negative_nosystem_overflow(self) -> None:
        bare = self.nested_bare_checkout()
        self.global_git_config.write_text("[safe]\n bareRepository = all\n")
        with mock.patch.dict(os.environ, {"GIT_CONFIG_NOSYSTEM": "-3g"}):
            self.assert_checkout_leaves_lanes_uncertain(bare)
            os.environ["GIT_CONFIG_NOSYSTEM"] = "-2g"
            self.assertEqual(([key("nested")], None), self.lanes((("nested", bare),))[GH_LANE])

    def test_a_reader_can_use_a_config_with_a_dotted_non_include_section(self) -> None:
        bare = self.nested_bare_checkout()
        self.global_git_config.write_text(
            "[include.path]\n key = value\n[safe]\n bareRepository = all\n"
        )
        self.assertEqual(([key("nested")], None), self.lanes((("nested", bare),))[GH_LANE])

    def test_a_reader_cannot_use_a_later_word_to_rescue_an_invalid_policy(self) -> None:
        bare = self.nested_bare_checkout()
        for invalid in (" = 1", " = unrecognized", ""):
            with self.subTest(invalid=invalid):
                self.global_git_config.write_text(
                    f"[safe]\n bareRepository{invalid}\n bareRepository = all\n"
                )
                self.assert_checkout_leaves_lanes_uncertain(bare)

    def test_a_reader_cannot_place_a_bare_checkout_when_its_global_config_is_private(self) -> None:
        bare = self.nested_bare_checkout()
        private = self.root / "private"
        private.mkdir()
        global_file = private / "gitconfig"
        global_file.write_text("[safe]\n bareRepository = all\n")
        self.global_git_config.symlink_to(global_file)
        outward = private / "outward.gitconfig"
        outside = self.root / "outside.gitconfig"
        outside.write_text("[safe]\n bareRepository = all\n")
        outward.symlink_to(outside)
        private_settings = {"roots": [str(private)], "markers": []}
        identity = private.stat()
        accesses: list[tuple[str, str | int]] = []
        policy_read = plan_checkouts.plan_bare_repository_allowed

        def observe(operation: Callable[..., Any]) -> Callable[..., Any]:
            def record(path: str | int, *args: Any, **kwargs: Any) -> Any:
                directory = kwargs.get("dir_fd")
                if (
                    isinstance(path, str)
                    and (path.startswith(f"{private}/") or path == outside.name)
                ) or (directory is not None and os.path.samestat(os.fstat(directory), identity)):
                    accesses.append((operation.__name__, path))
                return operation(path, *args, **kwargs)

            return record

        def read_policy(policy: plan_files.PlanPathPolicy) -> bool:
            with contextlib.ExitStack() as held:
                for name in ("open", "stat", "lstat", "readlink"):
                    held.enter_context(mock.patch.object(os, name, observe(getattr(os, name))))
                return policy_read(policy)

        for path in (private / "missing.gitconfig", outward, self.global_git_config):
            accesses.clear()
            with (
                self.subTest(path=path.name),
                mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(path)}),
                mock.patch.object(
                    plan_checkouts, "plan_bare_repository_allowed", side_effect=read_policy
                ),
            ):
                lanes = self.lanes((("nested", bare),), private=private_settings)
                self.assertEqual([], accesses)
                self.assertEqual((None, "cannot-match"), lanes[GH_LANE])
        with mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(self.root / "missing/file")}):
            self.assertEqual(([key("nested")], None), self.lanes((("nested", bare),))[GH_LANE])

    def test_a_reader_cannot_count_a_config_as_absent_when_its_parent_check_fails(self) -> None:
        bare = self.nested_bare_checkout()
        parent = self.root / "unavailable"
        parent.mkdir()
        check = plan_files.PlanPathPolicy.check

        def admit(
            policy: plan_files.PlanPathPolicy, fd: int | None, name: str, info: os.stat_result
        ) -> None:
            if name == parent.name:
                raise FileNotFoundError
            check(policy, fd, name, info)

        with (
            mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(parent / "missing")}),
            mock.patch.object(plan_files.PlanPathPolicy, "check", autospec=True, side_effect=admit),
        ):
            self.assert_checkout_leaves_lanes_uncertain(bare)

    def test_a_reader_sees_one_bare_checkout_policy_for_all_sessions_in_the_reply(self) -> None:
        bare = self.nested_bare_checkout()
        first, second = bare / "first", bare / "second"
        first.mkdir()
        second.mkdir()
        self.global_git_config.write_text("[safe]\n bareRepository = explicit\n")
        checkout = plan_checkouts.plan_session_checkout

        def change_policy_after_first(*args: Any) -> plan_checkouts.PlanCheckout | None:
            result = checkout(*args)
            self.global_git_config.write_text("[safe]\n bareRepository = all\n")
            return result

        folders = (("first", first), ("second", second))
        with mock.patch.object(
            plan_checkouts, "plan_session_checkout", side_effect=change_policy_after_first
        ):
            self.assertEqual((None, "cannot-match"), self.lanes(folders)[GH_LANE])
        self.assertEqual(([key("first"), key("second")], None), self.lanes(folders)[GH_LANE])

    def test_a_reader_sees_uncertainty_when_the_nested_bare_layout_cannot_be_read(self) -> None:
        bare = self.nested_bare_checkout()
        objects = bare / "objects"
        if getattr(os, "geteuid", lambda: 0)() != 0:
            objects.chmod(0o600)
            try:
                with self.subTest(objects="directory that denies lookup"):
                    self.assert_outer_checkout_leaves_lanes_uncertain(bare)
            finally:
                objects.chmod(0o700)
        objects.rename(self.root / "objects")
        objects.touch()
        with self.subTest(objects="regular file"):
            self.assert_outer_checkout_leaves_lanes_uncertain(bare)

    def assert_outer_checkout_leaves_lanes_uncertain(self, folder: Path) -> None:
        self.assertEqual("ORC-3-signal", git_quiet(folder, "branch", "--show-current"))
        self.assert_checkout_leaves_lanes_uncertain(folder)

    def assert_checkout_leaves_lanes_uncertain(self, folder: Path, **settings: Any) -> None:
        lanes = self.lanes((("unplaced", folder), ("evidence", self.repo)), **settings)
        self.assertEqual((None, "cannot-match"), lanes[GH_LANE])
        self.assertEqual((None, "cannot-match"), lanes[ORC_LANE])

    def test_a_reader_sees_uncertainty_when_a_bare_checkout_names_an_invalid_common_directory(
        self,
    ) -> None:
        bare = self.nested_bare_checkout()
        common = self.root / "common"
        common.mkdir()
        shutil.copyfile(bare / "config", common / "config")
        (bare / "commondir").write_text(f"{common}\n")

        self.assert_outer_checkout_leaves_lanes_uncertain(bare)

    def test_a_reader_sees_uncertainty_when_the_checkout_git_directory_has_no_object_store(
        self,
    ) -> None:
        target = self.nested_bare_checkout()
        commit = git_quiet(target, "rev-parse", "HEAD")
        objects = target / "objects"
        objects.rename(self.root / "saved-objects")
        objects.touch()
        folder = self.other / "inner"
        folder.mkdir()
        marker = folder / ".git"
        marker.write_text("gitdir: ../nested.git\n")
        with self.subTest(marker="gitfile"):
            with self.assertRaises(subprocess.CalledProcessError):
                git_quiet(folder, "branch", "--show-current")
            self.assert_checkout_leaves_lanes_uncertain(folder)
        marker.unlink()
        target.rename(marker)
        with self.subTest(marker="directory"):
            self.assert_outer_checkout_leaves_lanes_uncertain(folder)
        with self.subTest(marker="directory with a detached HEAD"):
            (marker / "HEAD").write_text(f"{commit}\n")
            self.assert_outer_checkout_leaves_lanes_uncertain(folder)

    def test_a_reader_sees_uncertainty_when_a_reftable_checkout_has_no_refs_directory(
        self,
    ) -> None:
        folder = self.reftable("table", "git@github.com:paper-kite/atlas.git")
        refs = folder / ".git" / "refs"
        refs.rename(self.root / "saved-refs")
        refs.touch()

        self.assert_checkout_leaves_lanes_uncertain(folder)

    def test_a_reader_sees_uncertainty_when_the_shared_objects_directory_is_linked(self) -> None:
        bare = self.nested_bare_checkout()
        folder = self.root / "inner"
        folder.mkdir()
        (folder / ".git").write_text(f"gitdir: {bare}\n")
        objects = bare / "objects"
        saved = self.root / "saved-objects"
        objects.rename(saved)
        objects.symlink_to(saved, target_is_directory=True)
        self.assertEqual("1180-links", git_quiet(folder, "branch", "--show-current"))

        self.assert_checkout_leaves_lanes_uncertain(folder)

    def test_a_reader_sees_uncertainty_when_the_shared_objects_directory_is_private(self) -> None:
        folder = self.worktree("1180-shared", self.nested_bare_checkout())
        privacy = {"roots": [], "markers": [{"value": "objects", "mode": "component"}]}
        self.assertEqual("1180-shared", git_quiet(folder, "branch", "--show-current"))

        self.assert_checkout_leaves_lanes_uncertain(folder, private=privacy)

    def test_a_reader_sees_uncertainty_when_bare_and_dotgit_layouts_overlap(self) -> None:
        bare = self.nested_bare_checkout()
        dotgit = bare / ".git"
        # Either complete layout could otherwise place the session under a different lane.
        shutil.copytree(self.other / ".git", dotgit)
        with self.subTest(dotgit="already present"):
            self.assert_checkout_leaves_lanes_uncertain(bare)

        moved = self.root / "saved-dotgit"
        dotgit.rename(moved)
        discover = plan_checkouts._checkout_root

        def add_dotgit(*args: Any) -> Any:
            boundary = discover(*args)
            moved.rename(dotgit)
            return boundary

        with (
            self.subTest(dotgit="added after discovery"),
            mock.patch.object(plan_checkouts, "_checkout_root", side_effect=add_dotgit),
        ):
            self.assert_checkout_leaves_lanes_uncertain(bare)

        def remove_dotgit(*args: Any) -> Any:
            boundary = discover(*args)
            dotgit.rename(moved)
            return boundary

        with (
            self.subTest(dotgit="removed after discovery"),
            mock.patch.object(plan_checkouts, "_checkout_root", side_effect=remove_dotgit),
        ):
            self.assert_checkout_leaves_lanes_uncertain(bare)

    def test_a_reader_sees_uncertainty_when_a_bare_marker_disappears_after_discovery(self) -> None:
        bare = self.nested_bare_checkout()
        # The shared layout is valid, so checking only it would miss the lost discovery marker.
        (bare / "commondir").write_text(f"{self.repo / '.git'}\n")
        discover = plan_checkouts._checkout_root

        def remove_objects(*args: Any) -> Any:
            boundary = discover(*args)
            (bare / "objects").rename(self.root / "saved-objects")
            return boundary

        self.assertEqual("1180-links", git_quiet(bare, "branch", "--show-current"))
        with mock.patch.object(plan_checkouts, "_checkout_root", side_effect=remove_objects):
            self.assert_checkout_leaves_lanes_uncertain(bare)

    def test_a_reader_sees_uncertainty_when_a_dotgit_marker_disappears_after_discovery(
        self,
    ) -> None:
        bare = self.nested_bare_checkout()
        (bare / "commondir").write_text(f"{self.repo / '.git'}\n")
        (bare / "objects").rename(self.root / "saved-objects")
        dotgit = bare / ".git"
        dotgit.write_text(f"gitdir: {self.repo / '.git'}\n")
        discover = plan_checkouts._checkout_root

        def remove_dotgit(*args: Any) -> Any:
            boundary = discover(*args)
            dotgit.unlink()
            return boundary

        with mock.patch.object(plan_checkouts, "_checkout_root", side_effect=remove_dotgit):
            self.assert_checkout_leaves_lanes_uncertain(bare)

    def test_a_reader_in_a_worktree_metadata_folder_does_not_join_the_bare_parents_lane(
        self,
    ) -> None:
        bare = self.nested_bare_checkout()
        git(bare, "branch", "-m", "ORC-3-signal")
        folder = self.worktree("1180-links", bare)
        gitdir = bare / "worktrees" / folder.name
        self.assertEqual("1180-links", git_quiet(gitdir, "branch", "--show-current"))
        self.assertEqual("ORC-3-signal", git_quiet(bare, "branch", "--show-current"))
        self.assertEqual(([key("linked")], None), self.lanes((("linked", folder),))[GH_LANE])

        self.assert_checkout_leaves_lanes_uncertain(gitdir)

    def test_a_person_whose_checkout_rewrites_origin_and_names_the_issue_sees_compass_cannot_tell(
        self,
    ) -> None:
        upstream = "https://github.com/paper-kite/atlas.git"
        same = ("url.git@github.com:.insteadOf", "https://github.com/")
        fork = ("url.git@github.com:me/.insteadOf", "https://github.com/paper-kite/")
        for name, folder in (
            ("same repository", self.clone("same", upstream, "1180-links", same)),
            ("fork", self.clone("fork", upstream, "1180-links", fork)),
            (
                "ssh alias",
                self.clone("alias", "git@github-work:paper-kite/atlas.git", "1180-links"),
            ),
            ("include", self.clone("include", upstream, "1180-links", ("include.path", "x"))),
        ):
            with self.subTest(name=name):
                # Compass cannot tell which repository this is, and its branch names #1180.
                lanes = self.lanes((("s1", folder), ("s2", self.witness())))
                self.assertEqual((None, session_join.CANNOT_MATCH), lanes[GH_LANE])
        # A branch that names no issue settles nothing, and the other checkout settles both.
        for name, folder in (
            ("rewrite on main", self.clone("fork-main", upstream, "main", fork)),
            ("alias on main", self.clone("alias-main", "git@github-work:x/atlas.git", "main")),
        ):
            with self.subTest(name=name):
                lanes = self.lanes((("s1", folder), ("s2", self.witness())))
                self.assertEqual(([], session_join.NONE_FOUND), lanes[GH_LANE])
                self.assertEqual(([], session_join.NONE_FOUND), lanes[ORC_LANE])
        # A branch that may also name the GitHub lane may be working on either lane.
        both = self.clone("alias-both", "git@github-work:x/atlas.git", "1180-and-orc-3")
        lanes = self.lanes((("s1", both), ("s2", self.witness())))
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[GH_LANE])
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[ORC_LANE])

    def test_a_person_whose_checkout_config_has_a_continued_alias_still_joins_the_lane(
        self,
    ) -> None:
        folder = self.clone("alias-continued", "https://github.com/paper-kite/atlas", "1180-links")
        config = folder / ".git" / "config"
        config.write_text(
            config.read_text() + '[alias]\n\tx = "!f() { \\\n[ -n \\"$1\\" ] && echo ok; }; f"\n'
        )
        self.assertEqual(
            "https://github.com/paper-kite/atlas", git_quiet(folder, "remote", "get-url", "origin")
        )
        lanes = self.lanes((("s1", folder), ("s2", self.repo)))
        self.assertEqual(([key("s1")], None), lanes[GH_LANE])

    def test_a_person_in_an_unread_reftable_checkout_with_an_unknown_origin_cannot_tell(
        self,
    ) -> None:
        upstream = "https://github.com/paper-kite/atlas.git"
        fork = ("url.git@github.com:me/.insteadOf", "https://github.com/")
        for name, folder in (
            (
                "ssh alias",
                self.reftable("t-alias", "git@github-work:paper-kite/atlas.git", readable=False),
            ),
            ("rewrite to a fork", self.reftable("t-fork", upstream, fork, readable=False)),
            (
                "include",
                self.reftable("t-include", upstream, ("include.path", "x"), readable=False),
            ),
        ):
            with self.subTest(name=name):
                lanes = self.lanes((("s1", folder), ("s2", self.repo)))
                self.assertEqual((None, session_join.CANNOT_MATCH), lanes[GH_LANE])
                self.assertEqual((None, session_join.CANNOT_MATCH), lanes[ORC_LANE])

    def test_a_person_in_another_repository_s_unread_reftable_checkout_leaves_this_one_measured(
        self,
    ) -> None:
        signal = self.reftable(
            "table-signal", "https://github.com/other-harbor/signal", readable=False
        )
        lanes = self.lanes((("s1", signal), ("s2", self.witness())))
        # Its branch could name any Linear issue, but no issue of the atlas repository.
        self.assertEqual(([], session_join.NONE_FOUND), lanes[GH_LANE])
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[ORC_LANE])
        atlas = self.reftable("table-atlas", "git@github.com:paper-kite/atlas.git", readable=False)
        lanes = self.lanes((("s1", atlas), ("s2", self.witness())))
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[GH_LANE])
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[ORC_LANE])

    def test_a_person_on_a_reftable_branch_naming_the_issue_joins_its_lane(self) -> None:
        atlas = self.reftable("table-atlas", "git@github.com:paper-kite/atlas.git")
        lanes = self.lanes((("s1", atlas), ("s2", self.witness())))
        self.assertEqual(([key("s1")], None), lanes[GH_LANE])
        # The branch names no Linear issue, and Compass read it, so that lane is measured.
        self.assertEqual(([], session_join.NONE_FOUND), lanes[ORC_LANE])
        self.assertIn(b"Its branch 1180-links names this issue.", self.body)
        signal = self.reftable("table-signal", "https://github.com/other-harbor/signal")
        lanes = self.lanes((("s1", signal), ("s2", self.witness())))
        self.assertEqual(([], session_join.NONE_FOUND), lanes[GH_LANE])
        self.assertEqual(([], session_join.NONE_FOUND), lanes[ORC_LANE])

    def test_a_person_in_an_unread_reftable_checkout_with_no_origin_leaves_github_measured(
        self,
    ) -> None:
        # Without a repository its branch could never name a GitHub issue, read or not.
        nowhere = self.reftable("table-nowhere", None, readable=False)
        lanes = self.lanes((("s1", nowhere), ("s2", self.witness())))
        self.assertEqual(([], session_join.NONE_FOUND), lanes[GH_LANE])
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[ORC_LANE])

    @unittest.skipIf(os.geteuid() == 0, "root reads a directory whatever its mode")
    def test_a_reader_keeps_matched_sessions_beside_a_folder_compass_cannot_look_up(
        self,
    ) -> None:
        locked = self.root / "locked"
        (locked / "inner").mkdir(parents=True)
        locked.chmod(0)
        self.addCleanup(locked.chmod, 0o700)
        github = self.worktree("1180-links")
        folders = (("s1", locked / "inner"), ("s2", github))
        lane_folders = {LOCAL_LANE: str(self.repo)}
        # A running session there could sit in any lane, so no lane's list is complete, and the
        # folder that keeps refusing is not one Compass will check later.
        live = self.lanes(folders, lane_folders=lane_folders)
        self.assertEqual(([key("s2")], "cannot-match"), live[GH_LANE])
        self.assertEqual((None, "cannot-match"), live[ORC_LANE])
        self.assertEqual((None, "cannot-match"), live[LOCAL_LANE])
        # An ended session joins only by folder, so the tracker lanes stay measured.
        ended = self.lanes(folders, ended=frozenset({"s1"}), lane_folders=lane_folders)
        self.assertEqual(([key("s2")], None), ended[GH_LANE])
        self.assertEqual(([], session_join.NONE_FOUND), ended[ORC_LANE])
        self.assertEqual((None, session_join.CANNOT_MATCH), ended[LOCAL_LANE])

    def test_a_reader_keeps_known_matches_when_a_live_session_has_no_recorded_folder(self) -> None:
        branch = self.worktree("1180-links")
        self.settings(lane_folders={GH_LANE: str(self.repo), LOCAL_LANE: str(self.other)})
        projects = self.root / "projects"
        now = time.time()
        seed_claude_transcript(projects, str(branch).replace("/", "-"), when=now)
        known = seed_claude_transcript(projects, str(self.repo).replace("/", "-"), when=now)
        known = known.rename(known.with_name(known.name.replace("a1b2c3d4", "b2c3d4e5")))
        records = [json.loads(line) for line in known.read_text().splitlines()]
        known.write_text(
            "".join(json.dumps(dict(row, cwd=str(self.repo))) + "\n" for row in records)
        )

        for git_enabled in (True, False):
            with self.subTest(git_enabled=git_enabled):
                config = make_config(
                    state_home=str(self.home), state_dir=self.home, git_probe_enabled=git_enabled
                )
                config = replace(
                    config,
                    store_roots=MappingProxyType(
                        {**config.store_roots, "claude.projects": (str(projects),)}
                    ),
                )
                runtime = state.build_runtime_state(config, started=now - 10)
                app = cli.build_application(
                    config, runtime, clock=lambda: now, record_history=False
                )
                _, board = app.collect_json(show_all=False)
                self.assertEqual(
                    {"a1b2c3d4": "working", "b2c3d4e5": "working"},
                    {row["sid"]: row["state"] for row in json.loads(board)["sessions"]},
                )
                with mock.patch.object(runtime.plan_trackers, "observe", return_value=self.reads()):
                    status, _, body = request(app)
                self.assertEqual(200, status)
                lanes = {
                    row["id"]: (session_reference_keys(row["sessions"]), row["sessionsReason"])
                    for row in json.loads(body)["lanes"]
                }
                self.assertEqual(([key("b2c3d4e5")], "cannot-match"), lanes[GH_LANE])
                self.assertEqual((None, "cannot-match"), lanes[LOCAL_LANE])
                self.assertEqual((None, "cannot-match"), lanes[ORC_LANE])
                self.assertNotIn(b"a1b2c3d4", body)

    def test_a_reader_still_gets_a_settled_lane_when_a_session_without_a_folder_ended(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        config = make_config(state_home=str(self.home), state_dir=self.home)
        app = stub_application(config, [{"sid": "ended", "last_activity": 4_900.0}], [])
        app.overlays = EndsSource(4_950.0, [])
        _, board = app.collect_json(show_all=False)
        (ended,) = json.loads(board)["sessions"]
        self.assertEqual(4_950.0, ended["ended_at"])
        with mock.patch.object(app.state.plan_trackers, "observe", return_value=self.reads()):
            status, _, body = request(app)
        self.assertEqual(200, status)
        (lane,) = (row for row in json.loads(body)["lanes"] if row["id"] == GH_LANE)
        self.assertEqual(([], "none-found"), (lane["sessions"], lane["sessionsReason"]))

    def claude_plan_application(self) -> tuple[Application, Path, float]:
        projects = self.root / "projects"
        projects.mkdir()
        app, now = self.store_plan_application("claude.projects", projects)
        return app, projects, now

    def store_plan_application(
        self, store: str, path: Path, *, extra_stores: dict[str, tuple[str, ...]] | None = None
    ) -> tuple[Application, float]:
        now = time.time()
        config = make_config(state_home=str(self.home), state_dir=self.home)
        config = replace(
            config,
            store_roots=MappingProxyType(
                {**config.store_roots, store: (str(path),), **(extra_stores or {})}
            ),
        )
        runtime = state.build_runtime_state(config, started=now - 10)
        app = cli.build_application(config, runtime, clock=lambda: now, record_history=False)
        return app, now

    @unittest.skipIf(
        os.name == "nt" or getattr(os, "geteuid", lambda: 0)() == 0, "needs Unix permissions"
    )
    def test_a_reader_cannot_tell_when_the_goose_database_cannot_be_opened(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        db = self.root / "sessions.db"
        with contextlib.closing(sqlite3.connect(db)) as con:
            con.execute("CREATE TABLE sessions (id, description, working_dir, updated_at)")
        app, _ = self.store_plan_application("goose.db", db)
        db.chmod(0)
        self.addCleanup(db.chmod, 0o600)
        app.collect_json(show_all=False)
        self.assertEqual((None, "cannot-match"), self.published_sessions(app, GH_LANE))

    def test_an_empty_opencode_2_store_leaves_nothing_to_tell_apart(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        with contextlib.closing(sqlite3.connect(self.root / "opencode.db")) as con:
            con.execute("CREATE TABLE session_v2 (id, parent_id, directory, title, time_updated)")
            con.execute("CREATE TABLE session_message (id, session_id, data)")
            con.execute("CREATE TABLE session_part (message_id, session_id, data)")
        app, _ = self.store_plan_application("opencode.data", self.root)
        app.collect_json(show_all=False)
        self.assertEqual(([], "none-found"), self.published_sessions(app, GH_LANE))
        self.assertEqual([], self.read_plan(app)["unreadSessionStores"])

    def seed_opencode_v2_lanes(self, now: float) -> Path:
        return LaneJoinPublicationTest.seed_opencode_v2_store(self.root, self.repo, self.other, now)

    @staticmethod
    def seed_opencode_v2_store(root: Path, repo: Path, other: Path, now: float) -> Path:
        db = root / "opencode.db"
        stamp = int(now * 1000)
        with contextlib.closing(sqlite3.connect(db)) as con, con:
            con.executescript("""
                CREATE TABLE session_v2 (
                    id TEXT PRIMARY KEY, parent_id TEXT, directory TEXT, title TEXT, model TEXT,
                    time_updated INTEGER, time_busy INTEGER, time_idle INTEGER,
                    time_archived INTEGER, idle_outcome TEXT
                );
                CREATE TABLE session_message (
                    id TEXT PRIMARY KEY, session_id TEXT, type TEXT, seq INTEGER,
                    time_created INTEGER, time_updated INTEGER, data TEXT
                );
                CREATE TABLE session_part (
                    message_id TEXT, session_id TEXT, ordinal INTEGER, type TEXT,
                    time_created INTEGER, time_updated INTEGER, data TEXT
                );
                """)
            con.execute(
                """
                INSERT INTO session_v2 VALUES
                  ('ses_work', NULL, :repo, 'Fix the queue', :main,
                   :stamp, :stamp - 10000, :stamp - 30000, NULL, 'succeeded'),
                  ('ses_child', 'ses_work', :repo, 'Check retries', :worker,
                   :stamp, :stamp - 9000, :stamp - 60000, NULL, 'succeeded'),
                  ('ses_idle', NULL, :other, 'Read the log', NULL,
                   :stamp, :stamp - 5000, :stamp - 2000, NULL, 'failed'),
                  ('ses_archived', NULL, :repo, 'Old task', NULL,
                   :stamp, :stamp - 5000, :stamp - 2000, :stamp, 'interrupted')
                """,
                {
                    "repo": str(repo),
                    "other": str(other),
                    "stamp": stamp,
                    "main": json.dumps({"id": "main-model", "providerID": "test"}),
                    "worker": json.dumps({"id": "worker-model", "providerID": "test"}),
                },
            )
            con.executemany(
                "INSERT INTO session_message VALUES (?, 'ses_work', ?, ?, ?, ?, ?)",
                [
                    (f"m{seq}", role, seq, stamp + offset, stamp + offset, json.dumps(data))
                    for seq, role, offset, data in (
                        (4, "user", -10_000, {"text": "Check the timeout too"}),
                        (1, "user", -70_000, {"text": "Fix the queue retries"}),
                        (2, "assistant", -67_000, {"model": {"id": "earlier-model"}}),
                        (3, "idle", -30_000, {"outcome": "succeeded"}),
                        (5, "synthetic", -6_000, {"text": "Background job finished"}),
                    )
                ],
            )
            con.execute(
                "INSERT INTO session_part VALUES ('m2', 'ses_work', 0, 'text', ?, ?, ?)",
                (stamp - 67_000, stamp - 35_000, json.dumps({"text": "Assistant reply"})),
            )
        return db

    def test_a_reader_sees_opencode_2_sessions_on_the_board_and_in_their_work_map_item(
        self,
    ) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        app, now = self.store_plan_application("opencode.data", self.root)
        self.seed_opencode_v2_lanes(now)
        _, board = app.collect_json(show_all=False)
        rows = {row["sid"]: row for row in json.loads(board)["sessions"]}
        self.assertEqual({"ses_work", "ses_idle"}, rows.keys())
        work, idle = rows["ses_work"], rows["ses_idle"]
        self.assertEqual("atlas", work["project_name"])
        self.assertEqual("Fix the queue", work["title"])
        self.assertEqual("working", work["state"])
        self.assertEqual("idle", idle["state"])
        self.assertEqual(("", ""), (idle["first_prompt"], idle["last_prompt"]))
        self.assertNotIn("message history", idle["source_gaps"])
        self.assertEqual("Fix the queue retries", work["first_prompt"])
        self.assertAlmostEqual(now - 70, work["first_prompt_at"], places=2)
        self.assertEqual("Check the timeout too", work["last_prompt"])
        self.assertEqual("main-model", work["model"])
        self.assertEqual(
            [("Check retries", "worker-model")],
            [(row["name"], row["model"]) for row in work["subagents"]],
        )
        self.assertEqual(25, work["turn"]["pct"])
        self.assertNotIn("message history", work["source_gaps"])
        self.assertEqual(
            (['session:["opencode","ses_work"]'], None), self.published_sessions(app, GH_LANE)
        )
        self.assertEqual([], self.read_plan(app)["unreadSessionStores"])

    def test_a_reader_keeps_both_opencode_2_prompts_outside_the_recent_turn_scan(self) -> None:
        app, now = self.store_plan_application("opencode.data", self.root)
        self.seed_opencode_v2_lanes(now)
        with mock.patch.object(app, "config", replace(app.config, sql_message_limit=1)):
            _, board = app.collect_json(show_all=False)
        work = next(row for row in json.loads(board)["sessions"] if row["sid"] == "ses_work")
        self.assertEqual("Fix the queue retries", work["first_prompt"])
        self.assertEqual("Check the timeout too", work["last_prompt"])
        self.assertIsNone(work["turn"], "only the shell notice was inside the turn scan")

    def test_a_reader_sees_a_redacted_opencode_helper_name_on_either_schema(self) -> None:
        body = "a" * 36
        title = "A helper with a long title " + "x" * 29 + " " + "ghp_" + body
        for version in (1, 2):
            with self.subTest(version=version), contextlib.ExitStack() as stack:
                app, now = self.store_plan_application("opencode.data", self.root)
                db = self.root / "opencode.db"
                stack.callback(db.unlink, missing_ok=True)
                if version == 1:
                    self.seed_opencode_lane(self.root)
                    with contextlib.closing(sqlite3.connect(db)) as con, con:
                        con.execute(
                            "INSERT INTO session VALUES ('child', 'work', ?, ?, ?)",
                            (str(self.repo), title, int((now - 3) * 1000)),
                        )
                    parent = "work"
                else:
                    self.seed_opencode_v2_lanes(now)
                    with contextlib.closing(sqlite3.connect(db)) as con, con:
                        con.execute(
                            "UPDATE session_v2 SET title = ? WHERE id = 'ses_child'", (title,)
                        )
                    parent = "ses_work"
                _, board = app.collect_json(show_all=False)
                row = next(row for row in json.loads(board)["sessions"] if row["sid"] == parent)
                self.assertEqual(1, len(row["subagents"]))
                name = row["subagents"][0]["name"]
                self.assertTrue("REDACTED" in name, "the clipped name must show a marker")
                self.assertFalse(body[:5] in name, "the clipped name must hide the credential body")

    def test_a_reader_sees_opencode_2_state_only_where_lifecycle_evidence_supports_it(self) -> None:
        app, now = self.store_plan_application("opencode.data", self.root)
        db = self.seed_opencode_v2_lanes(now)
        within_skew = app.config.future_skew_tolerance_sec / 2
        cases = (
            # name, row update, busy, idle, outcome, expected state, expected activity
            ("assistant-write", -100, -100, -120, "succeeded", "working", -2),
            ("part-write", -100, -100, -120, "succeeded", "working", -2),
            ("open-after-success", -100, -2, -120, "succeeded", "working", -2),
            ("first-busy", -100, -2, None, None, "working", -2),
            ("within-skew", -5, within_skew, None, None, "working", within_skew),
            ("future-busy", -5, 86400, -120, "succeeded", None, -5),
            ("stale-busy", -91, -91, -120, "succeeded", None, -91),
            ("row-update-only", -5, -100, -120, "succeeded", None, -5),
            ("absent", -5, None, None, None, None, -5),
            ("equal", -5, -5, -5, "interrupted", None, -5),
            ("later-idle-success", -5, -20, -2, "succeeded", "idle", -2),
            ("later-idle-failure", -5, -20, -2, "failed", "idle", -2),
            ("later-idle-interruption", -5, -20, -2, "interrupted", "idle", -2),
        )

        def stamp(offset: float | None) -> int | None:
            return int((now + offset) * 1000) if offset is not None else None

        with contextlib.closing(sqlite3.connect(db)) as con, con:
            con.executemany(
                "INSERT INTO session_v2 VALUES (?, NULL, ?, ?, NULL, ?, ?, ?, NULL, ?)",
                [
                    (sid, str(self.repo), sid, stamp(updated), stamp(busy), stamp(idle), outcome)
                    for sid, updated, busy, idle, outcome, _, _ in cases
                ],
            )
            con.executemany(
                "INSERT INTO session_message VALUES (?, ?, 'assistant', 1, ?, ?, '{}')",
                (
                    (sid, sid, stamp(-98), stamp(updated))
                    for sid, updated in (
                        ("assistant-write", -2),
                        ("part-write", -98),
                        ("later-idle-success", -4),
                    )
                ),
            )
            con.executemany(
                "INSERT INTO session_part VALUES (?, ?, 0, 'text', ?, ?, '{}')",
                (
                    (sid, sid, stamp(-98), stamp(updated))
                    for sid, updated in (
                        ("part-write", -2),
                        ("later-idle-success", -3),
                    )
                ),
            )
        _, board = app.collect_json(show_all=False)
        rows = {row["sid"]: row for row in json.loads(board)["sessions"]}
        for sid, _, _, _, _, expected_state, expected_activity in cases:
            with self.subTest(sid=sid):
                self.assertEqual(expected_state, rows[sid]["state"])
                self.assertAlmostEqual(
                    now + expected_activity, rows[sid]["last_activity"], places=2
                )
                if expected_state is None:
                    self.assertEqual("", rows[sid]["state_detail"])
                    self.assertIsNone(rows[sid]["turn"])
                self.assertIsNone(rows[sid]["finished_at"])

    def test_a_reader_sees_only_open_opencode_2_helpers_on_each_parent(self) -> None:
        app, now = self.store_plan_application("opencode.data", self.root)
        db = self.seed_opencode_v2_lanes(now)
        stamp = int(now * 1000)
        with contextlib.closing(sqlite3.connect(db)) as con, con:
            con.execute(
                "UPDATE session_v2 SET time_updated = ?, time_busy = ?, time_idle = ? "
                "WHERE id = 'ses_child'",
                (stamp - 100_000, stamp - 100_000, stamp - 120_000),
            )
            con.execute(
                "INSERT INTO session_message VALUES ('cm1', 'ses_child', 'assistant', 1, ?, ?, '{}')",
                (stamp - 98_000, stamp - 2_000),
            )
            con.executemany(
                "INSERT INTO session_v2 VALUES (?, ?, ?, ?, NULL, ?, ?, ?, NULL, 'succeeded')",
                (
                    (
                        "done",
                        "ses_work",
                        str(self.repo),
                        "Finished helper",
                        stamp,
                        stamp - 45_000,
                        stamp - 5_000,
                    ),
                    (
                        "open",
                        "ses_idle",
                        str(self.other),
                        "Open helper",
                        stamp,
                        stamp - 5_000,
                        None,
                    ),
                ),
            )
        _, board = app.collect_json(show_all=False)
        rows = {row["sid"]: row for row in json.loads(board)["sessions"]}
        self.assertEqual(["Check retries"], [row["name"] for row in rows["ses_work"]["subagents"]])
        self.assertEqual("running 1 subagent", rows["ses_work"]["state_detail"])
        self.assertEqual(["Open helper"], [row["name"] for row in rows["ses_idle"]["subagents"]])
        self.assertEqual("idle", rows["ses_idle"]["state"])

    def test_a_reader_does_not_see_the_completed_opencode_2_turn_as_current(self) -> None:
        app, now = self.store_plan_application("opencode.data", self.root)
        db = self.seed_opencode_v2_lanes(now)
        stamp = int(now * 1000)
        with contextlib.closing(sqlite3.connect(db)) as con, con:
            con.execute("DELETE FROM session_message WHERE seq = 4")
            con.execute(
                "UPDATE session_message SET time_created = ?, time_updated = ? WHERE seq = 1",
                (stamp - 700_000, stamp - 700_000),
            )
        for idle_message in (True, False):
            with self.subTest(idle_message=idle_message):
                if not idle_message:
                    with contextlib.closing(sqlite3.connect(db)) as con, con:
                        con.execute("DELETE FROM session_message WHERE type = 'idle'")
                app.snapshot.clear()
                _, board = app.collect_json(show_all=False)
                row = next(row for row in json.loads(board)["sessions"] if row["sid"] == "ses_work")
                self.assertEqual("working", row["state"])
                self.assertEqual("Fix the queue retries", row["last_prompt"])
                self.assertIsNone(
                    row["turn"], "the only measured prompt belongs to the completed turn"
                )

    def test_a_reader_sees_the_observed_idle_bound_an_opencode_2_turn_estimate(self) -> None:
        with mock.patch("time.time", return_value=1_796_800_000.0):
            app, now = self.store_plan_application("opencode.data", self.root)
        db = self.seed_opencode_v2_lanes(now)
        stamp = int(now * 1000)
        with contextlib.closing(sqlite3.connect(db)) as con, con:
            for seq, offset in ((3, -16), (4, -6)):
                con.execute(
                    "UPDATE session_message SET time_created = ?, time_updated = ? WHERE seq = ?",
                    (stamp + offset * 1000, stamp + offset * 1000, seq),
                )
            con.execute(
                "UPDATE session_part SET time_updated = ? WHERE ordinal = 0", (stamp - 18_000,)
            )
            con.execute(
                "INSERT INTO session_part VALUES ('m2', 'ses_work', 1, 'text', ?, ?, '{}')",
                (stamp - 58_000, stamp - 54_000),
            )
            con.execute(
                "INSERT INTO session_part VALUES ('m2', 'ses_work', 2, 'text', ?, ?, '{}')",
                (stamp - 58_000, stamp + 86_400_000),
            )
        for idle_seen, pct, remaining in ((True, 11, "48s"), (False, 12, "46s")):
            with self.subTest(idle_seen=idle_seen):
                if not idle_seen:
                    with contextlib.closing(sqlite3.connect(db)) as con, con:
                        con.execute("DELETE FROM session_message WHERE type = 'idle'")
                app.snapshot.clear()
                _, board = app.collect_json(show_all=False)
                row = next(row for row in json.loads(board)["sessions"] if row["sid"] == "ses_work")
                self.assertIsNotNone(row["turn"])
                self.assertEqual(
                    ("6s", pct, remaining),
                    (row["turn"]["elapsed_h"], row["turn"]["pct"], row["turn"]["eta_h"]),
                )

    def test_a_reader_still_cannot_match_a_populated_partial_opencode_2_schema(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        app, now = self.store_plan_application("opencode.data", self.root)
        with contextlib.closing(sqlite3.connect(self.root / "opencode.db")) as con, con:
            con.execute("CREATE TABLE session_v2 (id, parent_id, directory, title, time_updated)")
            con.execute(
                "INSERT INTO session_v2 VALUES ('partial', NULL, ?, 'Work', ?)",
                (str(self.repo), int(now * 1000)),
            )
        _, board = app.collect_json(show_all=False)
        self.assertEqual([], json.loads(board)["sessions"])
        self.assertEqual((None, "cannot-match"), self.published_sessions(app, GH_LANE))
        self.assertEqual(["opencode"], self.read_plan(app)["unreadSessionStores"])

    def test_a_reader_sees_the_first_opencode_2_prompt_after_a_leading_notice(self) -> None:
        app, now = self.store_plan_application("opencode.data", self.root)
        db = self.seed_opencode_v2_lanes(now)
        stamp = int((now - 80) * 1000)
        with contextlib.closing(sqlite3.connect(db)) as con, con:
            con.execute(
                "INSERT INTO session_message VALUES ('notice', 'ses_work', 'synthetic', 0, ?, ?, ?)",
                (stamp, stamp, json.dumps({"text": "Job notice"})),
            )
        _, board = app.collect_json(show_all=False)
        row = next(row for row in json.loads(board)["sessions"] if row["sid"] == "ses_work")
        self.assertEqual("Fix the queue retries", row["first_prompt"])
        self.assertAlmostEqual(now - 70, row["first_prompt_at"], places=2)

    def test_a_reader_sees_the_opening_opencode_2_prompt_redacted_beside_the_latest(self) -> None:
        app, now = self.store_plan_application("opencode.data", self.root)
        db = self.seed_opencode_v2_lanes(now)
        body = "w" * 36
        with contextlib.closing(sqlite3.connect(db)) as con, con:
            con.execute(
                "UPDATE session_message SET data = ? WHERE seq = 1",
                (json.dumps({"text": "Check this value " + "ghp_" + body}),),
            )
        _, board = app.collect_json(show_all=False)
        row = next(row for row in json.loads(board)["sessions"] if row["sid"] == "ses_work")
        self.assertTrue("REDACTED" in row["first_prompt"], "the first prompt must show a marker")
        self.assertFalse(body[:5] in row["first_prompt"], "the credential body must be hidden")
        self.assertEqual("Check the timeout too", row["last_prompt"])

    def test_a_reader_sees_a_history_gap_for_an_unknown_opencode_2_message(self) -> None:
        app, now = self.store_plan_application("opencode.data", self.root)
        db = self.seed_opencode_v2_lanes(now)
        with contextlib.closing(sqlite3.connect(db)) as con, con:
            con.execute("UPDATE session_message SET type = 'future-role' WHERE seq = 5")
        _, board = app.collect_json(show_all=False)
        row = next(row for row in json.loads(board)["sessions"] if row["sid"] == "ses_work")
        self.assertIn("message history", row["source_gaps"])
        self.assertEqual("Check the timeout too", row["last_prompt"])

    def test_a_reader_sees_no_opencode_2_prompt_or_time_for_numeric_or_blank_text(self) -> None:
        app, now = self.store_plan_application("opencode.data", self.root)
        db = self.seed_opencode_v2_lanes(now)
        for text in (123, " \t "):
            with self.subTest(text=text):
                with contextlib.closing(sqlite3.connect(db)) as con, con:
                    con.execute(
                        "UPDATE session_message SET data = ? WHERE type = 'user'",
                        (json.dumps({"text": text}),),
                    )
                app.snapshot.clear()
                _, board = app.collect_json(show_all=False)
                row = next(row for row in json.loads(board)["sessions"] if row["sid"] == "ses_work")
                self.assertEqual(
                    ("", None, ""),
                    (row["first_prompt"], row["first_prompt_at"], row["last_prompt"]),
                )

    def test_a_reader_sees_only_activity_in_the_opencode_2_session_and_bounded_scan(self) -> None:
        app, now = self.store_plan_application("opencode.data", self.root)
        db = self.seed_opencode_v2_lanes(now)
        stamp = int(now * 1000)
        with contextlib.closing(sqlite3.connect(db)) as con, con:
            con.execute("DELETE FROM session_v2 WHERE id = 'ses_child'")
            con.execute(
                "UPDATE session_v2 SET time_updated = ?, time_busy = ?, time_idle = ? "
                "WHERE id = 'ses_work'",
                (stamp - 100_000, stamp - 100_000, stamp - 120_000),
            )
            con.execute("DELETE FROM session_message")
            con.execute("DELETE FROM session_part")
            con.executemany(
                "INSERT INTO session_message VALUES (?, 'ses_work', ?, ?, ?, ?, '{}')",
                (
                    ("new-clock", "synthetic", 1, stamp - 1_000, stamp - 1_000),
                    ("old-clock", "assistant", 2, stamp - 98_000, stamp - 97_000),
                ),
            )
            con.executemany(
                "INSERT INTO session_part VALUES ('old-clock', ?, ?, 'text', ?, ?, '{}')",
                (
                    ("ses_work", 0, stamp - 96_000, stamp - 2_000),
                    ("ses_work", 1, stamp - 95_000, stamp - 94_000),
                    ("ses_idle", 2, stamp - 95_000, stamp - 1_000),
                ),
            )
        with mock.patch.object(app, "config", replace(app.config, sql_message_limit=1)):
            _, board = app.collect_json(show_all=False)
            row = next(row for row in json.loads(board)["sessions"] if row["sid"] == "ses_work")
            self.assertIsNone(row["state"])
            self.assertAlmostEqual(now - 94, row["last_activity"], places=2)
            with contextlib.closing(sqlite3.connect(db)) as con, con:
                con.execute(
                    "UPDATE session_part SET time_updated = ? WHERE session_id = 'ses_work' AND ordinal = 1",
                    (stamp - 3_000,),
                )
            app.snapshot.clear()
            _, board = app.collect_json(show_all=False)
            row = next(row for row in json.loads(board)["sessions"] if row["sid"] == "ses_work")
            self.assertEqual("working", row["state"])
            self.assertAlmostEqual(now - 3, row["last_activity"], places=2)

    def test_a_reader_keeps_opencode_2_prompts_when_assistant_parts_are_unreadable(self) -> None:
        app, now = self.store_plan_application("opencode.data", self.root)
        db = self.seed_opencode_v2_lanes(now)
        with contextlib.closing(sqlite3.connect(db)) as con, con:
            con.execute("DROP TABLE session_part")
            con.execute("UPDATE session_v2 SET model = NULL WHERE id = 'ses_work'")
        _, board = app.collect_json(show_all=False)
        work = next(row for row in json.loads(board)["sessions"] if row["sid"] == "ses_work")
        self.assertIn("message history", work["source_gaps"])
        self.assertEqual("Fix the queue retries", work["first_prompt"])
        self.assertEqual("Check the timeout too", work["last_prompt"])
        self.assertEqual("earlier-model", work["model"])

    def test_a_reader_keeps_an_opencode_2_session_when_messages_are_unreadable(self) -> None:
        app, now = self.store_plan_application("opencode.data", self.root)
        db = self.seed_opencode_v2_lanes(now)
        with contextlib.closing(sqlite3.connect(db)) as con:
            con.execute("DROP TABLE session_message")
        _, board = app.collect_json(show_all=False)
        work = next(row for row in json.loads(board)["sessions"] if row["sid"] == "ses_work")
        self.assertIn("message history", work["source_gaps"])
        self.assertEqual(("", ""), (work["first_prompt"], work["last_prompt"]))
        self.assertEqual("main-model", work["model"])

    def test_a_reader_cannot_tell_when_the_opencode_store_has_an_unknown_schema(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        with contextlib.closing(sqlite3.connect(self.root / "opencode.db")) as con:
            con.execute("CREATE TABLE unrelated (id TEXT)")
        app, _ = self.store_plan_application("opencode.data", self.root)
        app.collect_json(show_all=False)
        self.assertEqual((None, "cannot-match"), self.published_sessions(app, GH_LANE))
        self.assertEqual(["opencode"], self.read_plan(app)["unreadSessionStores"])

    def test_a_reader_cannot_tell_when_the_opencode_database_is_corrupt(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        (self.root / "opencode.db").write_text("This is not SQLite.")
        app, _ = self.store_plan_application("opencode.data", self.root)
        app.collect_json(show_all=False)
        self.assertEqual((None, "cannot-match"), self.published_sessions(app, GH_LANE))

    def seed_opencode_lane(self, folder: Path) -> Path:
        db = folder / "opencode.db"
        with contextlib.closing(sqlite3.connect(db)) as con, con:
            con.execute("CREATE TABLE session (id, parent_id, directory, title, time_updated)")
            con.execute(
                "INSERT INTO session VALUES ('work', NULL, ?, 'Title', strftime('%s','now') * 1000)",
                (str(self.repo),),
            )
        return db

    def replace_harness_collection(
        self, app: Application, harness: str, collect: Collector
    ) -> None:
        app.harnesses = tuple(
            replace(spec, collect=collect) if spec.key == harness else spec
            for spec in app.harnesses
        )

    def test_a_reader_cannot_tell_when_opencode_opens_a_replacement_database(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        db = self.seed_opencode_lane(self.root)
        saved = db.with_suffix(".saved")
        app, _ = self.store_plan_application("opencode.data", self.root)

        def collect_replacement(*args: Any) -> list[runtime_sessions.Session]:
            db.rename(saved)
            db.touch()
            try:
                return opencode.collect(*args)
            finally:
                db.unlink()
                saved.rename(db)

        self.replace_harness_collection(app, "opencode", collect_replacement)
        self.assertEqual((None, "cannot-match"), self.collect_lane(app))
        self.assertEqual(["opencode"], self.read_plan(app)["unreadSessionStores"])

    def test_a_reader_cannot_tell_when_opencode_opens_a_store_replaced_only_during_the_read(
        self,
    ) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        db = self.seed_opencode_lane(self.root)
        app, _ = self.store_plan_application("opencode.data", self.root)
        self.assert_opencode_swap_at_open_is_unread(app, db)

    def test_a_reader_cannot_tell_when_a_late_opencode_store_is_swapped_at_open(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        with contextlib.closing(sqlite3.connect(self.root / "opencode-witness.db")) as con:
            con.execute("CREATE TABLE session (id, parent_id, directory, title, time_updated)")
        app, _ = self.store_plan_application("opencode.data", self.root)
        self.assert_opencode_swap_at_open_is_unread(
            app, self.root / "opencode.db", appears_after_discovery=True
        )

    def assert_opencode_swap_at_open_is_unread(
        self, app: Application, db: Path, *, appears_after_discovery: bool = False
    ) -> None:
        saved = db.with_suffix(".saved")
        replacement = db.with_suffix(".replacement")
        with contextlib.closing(sqlite3.connect(replacement)) as con, con:
            con.execute("CREATE TABLE session (id, parent_id, directory, title, time_updated)")
            con.execute(
                "INSERT INTO session VALUES ('replacement', NULL, ?, 'Replacement', ?)",
                (str(self.repo), int(app.clock() * 1000)),
            )
        connect: Callable[..., sqlite3.Connection] = sqlite3.connect

        def open_replacement(uri: str, /, **kwargs: Any) -> sqlite3.Connection:
            if uri == runtime_io.sqlite_ro_uri(str(db)):
                db.rename(saved)
                replacement.rename(db)
            return connect(uri, **kwargs)

        def collect_then_restore(*args: Any) -> list[runtime_sessions.Session]:
            if appears_after_discovery:
                self.seed_opencode_lane(self.root)
            try:
                with mock.patch.object(sqlite3, "connect", side_effect=open_replacement):
                    return opencode.collect(*args)
            finally:
                if saved.exists():
                    db.rename(replacement)
                    saved.rename(db)

        harnesses = app.harnesses
        self.replace_harness_collection(app, "opencode", collect_then_restore)
        _, board = app.collect_json(show_all=False)
        self.assertEqual([], [row["sid"] for row in json.loads(board)["sessions"]])
        self.assertEqual((None, "cannot-match"), self.published_sessions(app, GH_LANE))
        self.assertEqual(["opencode"], self.read_plan(app)["unreadSessionStores"])

        app.harnesses = harnesses
        app.snapshot.clear()
        self.assertEqual((['session:["opencode","work"]'], None), self.collect_lane(app))
        self.assertEqual([], self.read_plan(app)["unreadSessionStores"])

    def test_a_reader_gets_no_opencode_rows_when_the_post_open_identity_read_fails(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        db = self.seed_opencode_lane(self.root)
        app, _ = self.store_plan_application("opencode.data", self.root)
        read_only = runtime_io.open_sqlite_read_only
        real_stat = os.stat
        awaiting_identity = False
        missed = False

        def open_then_fail_stat(path: str, runtime: RuntimeState) -> sqlite3.Connection:
            nonlocal awaiting_identity
            connection = read_only(path, runtime)
            awaiting_identity = path == str(db)
            return connection

        def fail_post_open_stat(path: str, *args: Any, **kwargs: Any) -> os.stat_result:
            nonlocal missed
            if path == str(db) and awaiting_identity and not missed:
                missed = True
                raise FileNotFoundError(path)
            return real_stat(path, *args, **kwargs)

        with (
            mock.patch.object(runtime_io, "open_sqlite_read_only", side_effect=open_then_fail_stat),
            mock.patch.object(os, "stat", side_effect=fail_post_open_stat),
        ):
            _, board = app.collect_json(show_all=False)
        self.assertTrue(missed)
        self.assertEqual([], [row["sid"] for row in json.loads(board)["sessions"]])
        self.assertEqual((None, "cannot-match"), self.published_sessions(app, GH_LANE))
        self.assertEqual(["opencode"], self.read_plan(app)["unreadSessionStores"])

    def test_a_reader_cannot_tell_when_the_opencode_database_changes_after_the_read(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        db = self.root / "opencode.db"
        db.touch()
        app, _ = self.store_plan_application("opencode.data", self.root)

        def collect_then_replace(*args: Any) -> list[runtime_sessions.Session]:
            rows = opencode.collect(*args)
            db.rename(db.with_suffix(".saved"))
            self.seed_opencode_lane(self.root)
            return rows

        self.replace_harness_collection(app, "opencode", collect_then_replace)
        self.assertEqual((None, "cannot-match"), self.collect_lane(app))
        self.assertEqual(["opencode"], self.read_plan(app)["unreadSessionStores"])

    def test_a_reader_cannot_tell_when_the_opencode_database_changes_device(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        db = self.root / "opencode.db"
        db.touch()
        app, _ = self.store_plan_application("opencode.data", self.root)
        stat = os.stat
        after_read = False

        def collect_then_change_device(*args: Any) -> list[runtime_sessions.Session]:
            nonlocal after_read
            rows = opencode.collect(*args)
            after_read = True
            return rows

        def stat_with_device_change(path: str, *args: Any, **kwargs: Any) -> os.stat_result:
            info = stat(path, *args, **kwargs)
            if after_read and path == str(db):
                fields = list(info)
                fields[2] = info.st_dev + 1
                return os.stat_result(fields)
            return info

        self.replace_harness_collection(app, "opencode", collect_then_change_device)
        with mock.patch.object(os, "stat", side_effect=stat_with_device_change):
            self.assertEqual((None, "cannot-match"), self.collect_lane(app))
        self.assertEqual(["opencode"], self.read_plan(app)["unreadSessionStores"])

    def test_a_reader_cannot_tell_when_opencode_misses_a_restored_database(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        db = self.seed_opencode_lane(self.root)
        saved = db.with_suffix(".saved")
        app, _ = self.store_plan_application("opencode.data", self.root)

        def collect_without_database(*args: Any) -> list[runtime_sessions.Session]:
            db.rename(saved)
            try:
                return opencode.collect(*args)
            finally:
                saved.rename(db)

        harnesses = app.harnesses
        self.replace_harness_collection(app, "opencode", collect_without_database)
        self.assertEqual((None, "cannot-match"), self.collect_lane(app))
        self.assertEqual(["opencode"], self.read_plan(app)["unreadSessionStores"])

        app.harnesses = harnesses
        app.snapshot.clear()
        self.assertEqual((['session:["opencode","work"]'], None), self.collect_lane(app))
        self.assertEqual([], self.read_plan(app)["unreadSessionStores"])

    def test_a_reader_cannot_tell_until_the_next_refresh_when_a_claude_project_moves(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        app, projects, now = self.claude_plan_application()
        (projects / "notes.txt").write_text("A file beside the project.\n")
        project = self.seed_lane_transcript(projects, now).parent
        spec = next(spec for spec in app.harnesses if spec.key == "claude")

        def collect_after_move(*args: Any) -> list[runtime_sessions.Session]:
            project.rename(self.root / "moved-project")
            return spec.collect(*args)

        harnesses = app.harnesses
        self.replace_harness_collection(app, "claude", collect_after_move)
        self.assertEqual((None, "cannot-match"), self.collect_lane(app))
        self.assertEqual(["claude"], self.read_plan(app)["unreadSessionStores"])

        app.harnesses = harnesses
        app.snapshot.clear()
        self.assertEqual(([], "none-found"), self.collect_lane(app))
        self.assertEqual([], self.read_plan(app)["unreadSessionStores"])

    def test_a_reader_cannot_tell_when_opencode_discovers_a_root_but_collection_misses_it(
        self,
    ) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        root = self.root / "opencode"
        root.mkdir()
        saved = self.root / "saved-opencode"
        app, _ = self.store_plan_application("opencode.data", root)
        spec = next(spec for spec in app.harnesses if spec.key == "opencode")

        def discover(config: RuntimeConfig, runtime: RuntimeState) -> bool:
            self.assertTrue(store_coverage.any_store_dir(config, "opencode.data"))
            self.assertFalse(spec.discover(config, runtime))
            return True

        def collect_without_root(*args: Any) -> list[runtime_sessions.Session]:
            root.rename(saved)
            try:
                return spec.collect(*args)
            finally:
                saved.rename(root)

        app.harnesses = tuple(
            replace(item, discover=discover, collect=collect_without_root) if item is spec else item
            for item in app.harnesses
        )
        self.assertEqual((None, "cannot-match"), self.collect_lane(app))
        self.assertEqual(["opencode"], self.read_plan(app)["unreadSessionStores"])

    @unittest.skipIf(
        os.name == "nt" or getattr(os, "geteuid", lambda: 0)() == 0, "needs Unix permissions"
    )
    def test_a_reader_cannot_tell_when_a_claude_project_cannot_be_listed(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        app, projects, now = self.claude_plan_application()
        project = self.seed_lane_transcript(projects, now).parent
        project.chmod(0)
        self.addCleanup(project.chmod, 0o700)
        app.collect_json(show_all=False)
        self.assertEqual((None, "cannot-match"), self.published_sessions(app, GH_LANE))

    def test_a_reader_cannot_tell_when_a_listed_claude_project_disappears(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        app, projects, now = self.claude_plan_application()
        project = self.seed_lane_transcript(projects, now).parent
        scandir = os.scandir

        def missing_after_listing(path: str) -> Any:
            if path == str(project):
                raise FileNotFoundError(path)
            return scandir(path)

        with mock.patch.object(os, "scandir", side_effect=missing_after_listing):
            app.collect_json(show_all=False)
        self.assertEqual((None, "cannot-match"), self.published_sessions(app, GH_LANE))

    @unittest.skipIf(
        os.name == "nt" or getattr(os, "geteuid", lambda: 0)() == 0, "needs Unix permissions"
    )
    def test_a_reader_cannot_tell_when_a_claude_project_link_cannot_be_followed(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        app, projects, now = self.claude_plan_application()
        project = self.seed_lane_transcript(projects, now).parent
        parent = self.root / "unsearchable"
        parent.mkdir()
        target = parent / project.name
        project.rename(target)
        project.symlink_to(target, target_is_directory=True)
        parent.chmod(0)
        self.addCleanup(parent.chmod, 0o700)
        app.collect_json(show_all=False)
        self.assertEqual((None, "cannot-match"), self.published_sessions(app, GH_LANE))

    @unittest.skipIf(
        os.name == "nt" or getattr(os, "geteuid", lambda: 0)() == 0, "needs Unix permissions"
    )
    def test_a_reader_cannot_tell_when_a_harness_session_directory_is_unreadable(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        stores = (
            ("antigravity.root", "conversations", "work.db"),
            ("claude.projects", "", "project/work.jsonl"),
            ("codex.sessions", "2026/12/04", "rollout-work.jsonl"),
            ("copilot.root", "session-state/work", "events.jsonl"),
            ("cursor.chats", "workspace/chat", "store.db"),
            ("droid.projects", "project", "work.jsonl"),
            ("gemini.tmp", "project/chats", "session-work.jsonl"),
            ("goose.db", "", "sessions.db"),
            ("kilo.db", "", "kilo.db"),
            ("kimi.sessions", "workspace/work", "state.json"),
            ("qwen.projects", "project/chats", "work.jsonl"),
            ("opencode.data", "", "opencode.db"),
            ("pi.sessions", "project", "work.jsonl"),
            ("omp.sessions", "project", "work.jsonl"),
        )
        for store, directory, file in stores:
            with self.subTest(store=store):
                root = self.root / store
                blocked = root / directory
                leaf = blocked / file
                leaf.parent.mkdir(parents=True)
                leaf.touch()
                # These two settings name a database file rather than a folder.
                named = leaf if store in ("goose.db", "kilo.db") else root
                app, _ = self.store_plan_application(store, named)
                blocked.chmod(0)
                self.addCleanup(blocked.chmod, 0o700)
                app.collect_json(show_all=False)
                self.assertEqual((None, "cannot-match"), self.published_sessions(app, GH_LANE))
                self.assertEqual([store.split(".")[0]], self.read_plan(app)["unreadSessionStores"])

    @unittest.skipIf(
        os.name == "nt" or getattr(os, "geteuid", lambda: 0)() == 0, "needs Unix permissions"
    )
    def test_a_reader_cannot_tell_when_a_claude_transcript_cannot_be_read(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        app, projects, now = self.claude_plan_application()
        transcript = self.seed_lane_transcript(projects, now)
        transcript.chmod(0)
        self.addCleanup(transcript.chmod, 0o600)
        app.collect_json(show_all=False)
        self.assertEqual((None, "cannot-match"), self.published_sessions(app, GH_LANE))

    @unittest.skipIf(
        os.name == "nt" or getattr(os, "geteuid", lambda: 0)() == 0, "needs Unix permissions"
    )
    def test_a_reader_cannot_tell_when_a_pi_session_header_cannot_be_read(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        transcript = self.root / "work.jsonl"
        transcript.write_text(
            json.dumps({"type": "session", "id": "work", "cwd": str(self.repo)}) + "\n"
        )
        transcript.chmod(0)
        self.addCleanup(transcript.chmod, 0o600)
        app, _ = self.store_plan_application("pi.sessions", self.root)
        app.collect_json(show_all=False)
        self.assertEqual((None, "cannot-match"), self.published_sessions(app, GH_LANE))

    def test_a_reader_keeps_known_matches_and_uncertainty_when_an_antigravity_store_is_corrupt(
        self,
    ) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        (self.root / "conversations").mkdir()
        (self.root / "conversations" / "work.db").write_text("This is not SQLite.")
        (self.root / "cache").mkdir()
        (self.root / "cache" / "last_conversations.json").write_text(
            json.dumps({str(self.repo): "work"})
        )
        app, _ = self.store_plan_application("antigravity.root", self.root)
        app.collect_json(show_all=False)
        self.assertEqual(
            (['session:["antigravity","work"]'], "cannot-match"),
            self.published_sessions(app, GH_LANE),
        )

    def test_a_reader_cannot_tell_when_a_listed_rollout_cannot_be_statted(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        folder = self.root / "2026" / "12" / "04"
        folder.mkdir(parents=True)
        rollout = folder / "rollout-work.jsonl"
        rollout.touch()
        app, _ = self.store_plan_application("codex.sessions", self.root)
        getmtime = os.path.getmtime

        def missing_after_listing(path: str) -> float:
            if path == str(rollout):
                raise FileNotFoundError(path)
            return getmtime(path)

        with mock.patch.object(os.path, "getmtime", side_effect=missing_after_listing):
            app.collect_json(show_all=False)
        self.assertEqual((None, "cannot-match"), self.published_sessions(app, GH_LANE))

    def test_a_reader_gets_none_found_after_a_corrupt_database_is_replaced_with_an_empty_one(
        self,
    ) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        for store, file in (("goose.db", "sessions.db"), ("opencode.data", "opencode.db")):
            with self.subTest(store=store):
                db = self.root / file
                db.write_text("This is not SQLite.")
                app, _ = self.store_plan_application(
                    store, db if store == "goose.db" else self.root
                )
                app.collect_json(show_all=False)
                self.assertEqual((None, "cannot-match"), self.published_sessions(app, GH_LANE))

                db.write_bytes(b"")
                app.collect_json(show_all=True)
                self.assertEqual(([], "none-found"), self.published_sessions(app, GH_LANE))

    def test_a_reader_cannot_tell_when_a_database_session_row_is_dropped(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        stores = (
            (
                "goose.db",
                "sessions.db",
                "CREATE TABLE sessions (id, description, working_dir, updated_at)",
                "INSERT INTO sessions VALUES ('work', 'Title', ?, datetime('now'))",
            ),
            (
                "opencode.data",
                "opencode.db",
                "CREATE TABLE session (id, parent_id, directory, title, time_updated)",
                "INSERT INTO session VALUES ('work', NULL, ?, 'Title', strftime('%s','now') * 1000)",
            ),
        )
        base_session = runtime_sessions.base_session

        def unreadable_row(harness: str, sid: str, project: str) -> runtime_sessions.Session:
            if sid == "work":
                raise ValueError("session row could not be read")
            return base_session(harness, sid, project)

        for store, filename, schema, insert in stores:
            with self.subTest(store=store):
                db = self.root / filename
                with contextlib.closing(sqlite3.connect(db)) as con:
                    con.execute(schema)
                    con.execute(insert, (str(self.repo),))
                    con.commit()
                app, _ = self.store_plan_application(
                    store, db if store == "goose.db" else self.root
                )
                with mock.patch.object(
                    runtime_sessions, "base_session", side_effect=unreadable_row
                ):
                    app.collect_json(show_all=False)
                self.assertEqual((None, "cannot-match"), self.published_sessions(app, GH_LANE))
                db.unlink()

    def collect_lane(self, app: Application) -> tuple[list[str] | None, str | None]:
        app.collect_json(show_all=False)
        return self.published_sessions(app, GH_LANE)

    @unittest.skipIf(
        os.name == "nt" or getattr(os, "geteuid", lambda: 0)() == 0, "needs Unix permissions"
    )
    def test_a_reader_cannot_tell_when_a_claude_worker_tree_is_unreadable(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        _, projects, now = self.claude_plan_application()
        last_write = now - 5 * 24 * 3600
        transcript = self.seed_lane_transcript(projects, last_write)
        # If a worker is unreadable, the old parent must not supply its own reason for uncertainty.
        parent_end = EndsSource(last_write + 1, [])
        workers = transcript.with_suffix("") / "subagents"
        workflows = workers / "workflows"
        run = workflows / "run"
        run.mkdir(parents=True)
        worker = run / "agent-work.jsonl"
        worker.write_bytes(transcript.read_bytes())
        os.utime(worker, (now, now))
        healthy, _ = self.store_plan_application("claude.projects", projects)
        self.assertEqual(([key("a1b2c3d4")], None), self.collect_lane(healthy))

        real_stat, real_scandir, getmtime = os.stat, os.scandir, os.path.getmtime

        def fail_on(
            operation: Callable[..., Any], blocked: Path, error: type[OSError]
        ) -> Callable[..., Any]:
            def unreadable(path: str, *args: Any, **kwargs: Any) -> Any:
                if path == str(blocked):
                    raise error(path)
                return operation(path, *args, **kwargs)

            return unreadable

        for operation, target, name, blocked, error in (
            (real_stat, os, "stat", workers, PermissionError),
            (real_stat, os, "stat", run, PermissionError),
            (real_stat, os, "stat", run, FileNotFoundError),
            (real_scandir, os, "scandir", workflows, PermissionError),
            (real_scandir, os, "scandir", run, PermissionError),
            (getmtime, os.path, "getmtime", worker, PermissionError),
        ):
            with self.subTest(operation=name, blocked=blocked.name, error=error.__name__):
                app, _ = self.store_plan_application("claude.projects", projects)
                app.overlays = parent_end
                with mock.patch.object(
                    target, name, side_effect=fail_on(operation, blocked, error)
                ):
                    self.assertEqual((None, "cannot-match"), self.collect_lane(app))

        with self.subTest(operation="admission"):
            app, _ = self.store_plan_application("claude.projects", projects)
            app.overlays = parent_end
            workers.chmod(0)
            self.addCleanup(workers.chmod, 0o700)
            self.assertEqual((None, "cannot-match"), self.collect_lane(app))

    @unittest.skipIf(
        os.name == "nt" or getattr(os, "geteuid", lambda: 0)() == 0, "needs Unix permissions"
    )
    def test_a_reader_cannot_tell_when_gemini_workers_cannot_be_listed_or_statted(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        chats = self.root / "project" / "chats"
        workers = chats / "work"
        workers.mkdir(parents=True)
        parent = chats / "session-work.jsonl"
        parent.write_text(
            json.dumps({"sessionId": "work", "kind": "main", "directories": [str(self.repo)]})
            + "\n"
        )
        now = time.time()
        old = now - 5 * 24 * 3600
        os.utime(parent, (old, old))
        parent_end = EndsSource(old + 1, [])
        worker = workers / "worker.jsonl"
        worker.touch()

        healthy, _ = self.store_plan_application("gemini.tmp", self.root)
        self.assertEqual((['session:["gemini","work"]'], None), self.collect_lane(healthy))

        with self.subTest(operation="worker stat"):
            app, _ = self.store_plan_application("gemini.tmp", self.root)
            app.overlays = parent_end
            with self.fail_store_mtime(worker):
                self.assertEqual((None, "cannot-match"), self.collect_lane(app))

        with self.subTest(operation="worker listing"):
            app, _ = self.store_plan_application("gemini.tmp", self.root)
            app.overlays = parent_end
            workers.chmod(0)
            self.addCleanup(workers.chmod, 0o700)
            self.assertEqual((None, "cannot-match"), self.collect_lane(app))

    @staticmethod
    @contextlib.contextmanager
    def fail_store_mtime(leaf: Path) -> Iterator[None]:
        getmtime = os.path.getmtime

        def missing_after_listing(path: str) -> float:
            if path == str(leaf):
                raise FileNotFoundError(path)
            return getmtime(path)

        with mock.patch.object(os.path, "getmtime", side_effect=missing_after_listing):
            yield

    def test_a_reader_cannot_tell_when_the_pi_scanner_fails_after_the_header(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        (self.root / "work.jsonl").write_text(
            json.dumps({"type": "session", "id": "work", "cwd": str(self.repo)}) + "\n"
        )
        healthy, _ = self.store_plan_application("pi.sessions", self.root)
        self.assertEqual((['session:["pi","work"]'], None), self.collect_lane(healthy))

        app, _ = self.store_plan_application("pi.sessions", self.root)
        with mock.patch.object(pi, "scan_pi_session", side_effect=OSError("session read failed")):
            self.assertEqual((None, "cannot-match"), self.collect_lane(app))

    def test_a_reader_cannot_tell_when_a_store_disappears_after_discovery(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        for harness, store, relative, disappeared, replace_kind in (
            ("claude", "claude.projects", "project/work.jsonl", "", False),
            ("claude", "claude.projects", "project/work.jsonl", "", True),
            ("gemini", "gemini.tmp", "project/chats/session-work.jsonl", "project/chats", False),
            ("goose", "goose.db", "sessions.db", "sessions.db", False),
            ("goose", "goose.db", "sessions.db", "sessions.db", True),
            ("kilo", "kilo.db", "kilo.db", "kilo.db", False),
            ("kilo", "kilo.db", "kilo.db", "kilo.db", True),
            ("kimi", "kimi.sessions", "wd/work/state.json", "wd/work/state.json", False),
            ("qwen", "qwen.projects", "p/chats/work.jsonl", "p/chats/work.jsonl", False),
            ("opencode", "opencode.data", "opencode.db", "opencode.db", False),
            ("pi", "pi.sessions", "work.jsonl", "work.jsonl", False),
            ("omp", "omp.sessions", "project/work.jsonl", "project/work.jsonl", False),
        ):
            with self.subTest(store=store, replace_kind=replace_kind):
                root = self.root / f"{store}-{replace_kind}"
                leaf = root / relative
                leaf.parent.mkdir(parents=True)
                header = {"type": "session", "id": "work", "cwd": str(self.repo)}
                if harness == "qwen":
                    header = {**header, "uuid": "a", "sessionId": "work"}
                leaf.write_text(json.dumps(header) + "\n")
                named = leaf if harness in ("goose", "kilo") else root
                app, _ = self.store_plan_application(store, named)
                spec = next(spec for spec in app.harnesses if spec.key == harness)
                missing = root / disappeared

                def discover_then_rotate(
                    config: RuntimeConfig,
                    runtime: RuntimeState,
                    spec: HarnessSpec = spec,
                    missing: Path = missing,
                    replace_kind: bool = replace_kind,
                ) -> bool:
                    found = spec.discover(config, runtime)
                    self.assertTrue(found)
                    was_directory = missing.is_dir()
                    missing.rename(missing.with_name(missing.name + ".rotated"))
                    if replace_kind:
                        if was_directory:
                            missing.touch()
                        else:
                            missing.mkdir()
                    return found

                app.harnesses = tuple(
                    replace(item, discover=discover_then_rotate) if item is spec else item
                    for item in app.harnesses
                )
                self.assertEqual((None, "cannot-match"), self.collect_lane(app))

    def test_a_reader_cannot_tell_when_an_existing_database_needs_unavailable_sqlite(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        for store, relative in (
            ("goose.db", "sessions.db"),
            ("opencode.data", "opencode.db"),
            ("cursor.chats", "workspace/chat/store.db"),
        ):
            with self.subTest(store=store):
                root = self.root / store
                leaf = root / relative
                leaf.parent.mkdir(parents=True)
                configured = leaf if store == "goose.db" else root
                with mock.patch.object(runtime_io, "SQLITE_IMPORT_ERROR", ImportError()):
                    app, _ = self.store_plan_application(store, configured)
                    self.assertEqual(([], "none-found"), self.collect_lane(app))

                    with contextlib.closing(sqlite3.connect(leaf)) as con:
                        con.execute("CREATE TABLE sample (id)")
                    app, _ = self.store_plan_application(store, configured)
                    self.assertEqual((None, "cannot-match"), self.collect_lane(app))

    def antigravity_store(self) -> Path:
        conversations = self.root / "conversations"
        conversations.mkdir(exist_ok=True)
        cache = self.root / "cache"
        cache.mkdir(exist_ok=True)
        (cache / "last_conversations.json").write_text(json.dumps({str(self.other): "work"}))
        return conversations / "work.db"

    @contextlib.contextmanager
    def antigravity_wal_worker(self) -> Iterator[tuple[Application, Path]]:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        root = Path(tempfile.mkdtemp(dir=self.root))
        worker = root / "conversations" / "work.db"
        worker.parent.mkdir()
        cache = root / "cache" / "last_conversations.json"
        cache.parent.mkdir()
        cache.write_text(json.dumps({str(self.repo): "parent", str(self.other): "work"}))
        app, now = self.store_plan_application("antigravity.root", root)
        parent = worker.with_name("parent.db")
        with contextlib.closing(sqlite3.connect(parent)) as con:
            con.execute("CREATE TABLE trajectory_metadata_blob (id, data)")
            con.execute("CREATE TABLE steps (idx, step_type, metadata)")
        old = now - 400_000
        os.utime(parent, (old, old))
        with contextlib.closing(sqlite3.connect(worker)) as writer:
            self.assertEqual(("wal",), writer.execute("PRAGMA journal_mode=WAL").fetchone())
            writer.execute("CREATE TABLE trajectory_metadata_blob (id, data)")
            writer.execute(
                "INSERT INTO trajectory_metadata_blob VALUES ('main', ?)", (b"\x2a\x06parent",)
            )
            writer.execute("CREATE TABLE steps (idx, step_type, metadata)")
            writer.commit()
            self.assertGreater(Path(f"{worker}-wal").stat().st_size, 0)
            yield app, worker

    @contextlib.contextmanager
    def refuse_first_worker_read(self, worker: Path) -> Iterator[list[str]]:
        connect: Callable[..., sqlite3.Connection] = sqlite3.connect
        primary = runtime_io.sqlite_ro_uri(str(worker))
        immutable = runtime_io.sqlite_ro_uri(str(worker), immutable=True)
        attempts: list[str] = []

        def open_database(uri: str, /, **kwargs: Any) -> sqlite3.Connection:
            if uri in (primary, immutable):
                attempts.append(uri)
                if len(attempts) == 1 and uri == primary:
                    raise sqlite3.OperationalError("synthetic primary read failure")
            return connect(uri, **kwargs)

        with mock.patch.object(sqlite3, "connect", side_effect=open_database):
            yield attempts

    def test_a_reader_cannot_tell_when_cursor_wal_activity_cannot_be_read(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        db = self.root / "workspace" / "work" / "store.db"
        db.parent.mkdir(parents=True)
        (db.parent / "meta.json").write_text(json.dumps({"cwd": str(self.repo)}))
        getmtime = os.path.getmtime

        with contextlib.closing(sqlite3.connect(db)) as writer:
            self.assertEqual(("wal",), writer.execute("PRAGMA journal_mode=WAL").fetchone())
            writer.execute("CREATE TABLE meta (value)")
            writer.execute("INSERT INTO meta VALUES (?)", (json.dumps({"name": "work"}),))
            writer.commit()
            old = time.time() - 400_000
            os.utime(db, (old, old))
            for error in (errno.EIO, errno.ENOENT, errno.ENOTDIR):
                with self.subTest(error=error):
                    app, _ = self.store_plan_application("cursor.chats", self.root)
                    # Give the old chat an end so lane coverage depends on the WAL stat.
                    app.overlays = EndsSource(old + 1, [])

                    def unreadable(path: str, error: int = error) -> float:
                        if path == f"{db}-wal":
                            raise OSError(error, "synthetic WAL mtime failure")
                        return getmtime(path)

                    expected: tuple[list[str] | None, str] = (
                        (None, "cannot-match") if error == errno.EIO else ([], "none-found")
                    )
                    with mock.patch.object(os.path, "getmtime", side_effect=unreadable):
                        self.assertEqual(expected, self.collect_lane(app))

    def test_a_reader_cannot_tell_when_antigravity_wal_activity_cannot_be_read(self) -> None:
        for operation in ("getmtime", "getsize"):
            for error in (errno.EIO, errno.ENOENT, errno.ENOTDIR):
                with (
                    self.subTest(operation=operation, error=error),
                    self.antigravity_wal_worker() as (app, worker),
                ):
                    old = app.clock() - 400_000
                    os.utime(worker, (old, old))
                    # End both the old parent and worker to isolate WAL read failures.
                    app.overlays = EndsSource(old + 1, [])
                    stat_value = getattr(os.path, operation)

                    def unreadable(
                        path: str, error: int = error, read: Callable[[str], float] = stat_value
                    ) -> float:
                        if path == f"{worker}-wal":
                            raise OSError(error, "synthetic WAL stat failure")
                        return read(path)

                    expected: tuple[list[str] | None, str] = (
                        (None, "cannot-match") if error == errno.EIO else ([], "none-found")
                    )
                    with mock.patch.object(os.path, operation, side_effect=unreadable):
                        self.assertEqual(expected, self.collect_lane(app))

    def test_a_reader_cannot_tell_when_antigravity_wal_size_is_denied_during_retry(self) -> None:
        getsize = os.path.getsize
        for after_open in (False, True):
            with (
                self.subTest(after_open=after_open),
                self.antigravity_wal_worker() as (app, worker),
                self.refuse_first_worker_read(worker) as attempts,
            ):

                def denied(path: str, fail_after_open: bool = after_open) -> int:
                    if path == f"{worker}-wal" and attempts:
                        if not fail_after_open or len(attempts) > 1:
                            raise PermissionError(errno.EACCES, "synthetic unreadable WAL")
                        raise FileNotFoundError(errno.ENOENT, "synthetic absent WAL")
                    return getsize(path)

                with mock.patch.object(os.path, "getsize", side_effect=denied):
                    self.assertEqual((None, "cannot-match"), self.collect_lane(app))
                self.assertEqual(after_open, any("immutable=1" in uri for uri in attempts))

    def test_a_reader_cannot_tell_when_an_antigravity_worker_needs_unavailable_sqlite(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        app, _ = self.store_plan_application("antigravity.root", self.root)
        with mock.patch.object(runtime_io, "SQLITE_IMPORT_ERROR", ImportError()):
            self.assertEqual(([], "none-found"), self.collect_lane(app))
            with self.antigravity_wal_worker() as (app, _):
                self.assertEqual((None, "cannot-match"), self.collect_lane(app))

    def test_a_reader_gets_none_found_when_antigravity_reads_an_empty_schema_with_a_wal(
        self,
    ) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        db = self.antigravity_store()
        with contextlib.closing(sqlite3.connect(db)) as writer:
            self.assertEqual(("wal",), writer.execute("PRAGMA journal_mode=WAL").fetchone())
            writer.execute("CREATE TABLE temporary_data (id)")
            writer.execute("DROP TABLE temporary_data")
            self.assertGreater(Path(f"{db}-wal").stat().st_size, 0)
            app, _ = self.store_plan_application("antigravity.root", self.root)
            self.assertEqual(([], "none-found"), self.collect_lane(app))

    def test_a_reader_cannot_tell_when_the_antigravity_wal_appears_during_retry(self) -> None:
        with self.antigravity_wal_worker() as (app, worker):
            getsize = os.path.getsize
            with self.refuse_first_worker_read(worker) as attempts:

                def wal_appears_at_open(path: str) -> int:
                    if path == f"{worker}-wal" and len(attempts) == 1:
                        raise FileNotFoundError(errno.ENOENT, "synthetic absent WAL")
                    return getsize(path)

                with mock.patch.object(os.path, "getsize", side_effect=wal_appears_at_open):
                    self.assertEqual((None, "cannot-match"), self.collect_lane(app))
                self.assertTrue(any("immutable=1" in uri for uri in attempts))

    def test_a_reader_can_turn_plan_off_without_extra_board_store_reads(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        agy_database = self.antigravity_store()
        opencode_database = self.root / "opencode.db"
        with contextlib.closing(sqlite3.connect(agy_database)) as con:
            con.execute("VACUUM")
        with contextlib.closing(sqlite3.connect(opencode_database)) as con:
            con.execute("CREATE TABLE session (id, parent_id, directory, title, time_updated)")
        app, _ = self.store_plan_application("antigravity.root", self.root)
        app.config = replace(
            app.config,
            plan_enabled=False,
            store_roots=MappingProxyType(
                {**app.config.store_roots, "opencode.data": (str(self.root),)}
            ),
        )
        reads: list[str] = []
        stat = os.stat
        connect: Callable[..., sqlite3.Connection] = sqlite3.connect
        antigravity_uris = {
            runtime_io.sqlite_ro_uri(str(agy_database), immutable=immutable)
            for immutable in (False, True)
        }

        def record_stat(path: str, *args: Any, **kwargs: Any) -> os.stat_result:
            if path == str(opencode_database):
                reads.append("OpenCode database stat")
            return stat(path, *args, **kwargs)

        def trace_query(query: str) -> None:
            if "sqlite_master" in query:
                reads.append("Antigravity schema query")

        def record_connect(uri: str, /, **kwargs: Any) -> sqlite3.Connection:
            con = connect(uri, **kwargs)
            if uri in antigravity_uris:
                con.set_trace_callback(trace_query)
            return con

        with (
            mock.patch.object(os, "stat", side_effect=record_stat),
            mock.patch.object(sqlite3, "connect", side_effect=record_connect),
        ):
            app.collect_json(show_all=False)
            status, _, _ = request(app)
        self.assertEqual(404, status)
        self.assertEqual([], reads)

    def test_a_reader_gets_none_found_with_a_readable_empty_antigravity_database(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        db = self.antigravity_store()
        with contextlib.closing(sqlite3.connect(db)) as con:
            con.execute("VACUUM")
        app, _ = self.store_plan_application("antigravity.root", self.root)
        self.assertEqual(([], "none-found"), self.collect_lane(app))

    def test_a_reader_cannot_tell_when_antigravity_cannot_retry_safely_with_a_wal(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        db = self.antigravity_store()
        db.write_bytes(b"This is not SQLite.")
        wal = db.with_name(db.name + "-wal")
        check_file = runtime_io.check_sqlite_file
        for initial_wal in (True, False):
            with self.subTest(initial_wal=initial_wal):
                if initial_wal:
                    wal.write_bytes(b"synthetic nonempty WAL")
                else:
                    wal.unlink()
                attempts = 0

                def add_wal_before_fallback(path: str, **kwargs: Any) -> None:
                    nonlocal attempts
                    if path == str(db):
                        attempts += 1
                        if attempts == 2:
                            wal.write_bytes(b"synthetic nonempty WAL")
                    check_file(path, **kwargs)

                app, _ = self.store_plan_application("antigravity.root", self.root)
                with mock.patch.object(
                    runtime_io, "check_sqlite_file", side_effect=add_wal_before_fallback
                ):
                    self.assertEqual((None, "cannot-match"), self.collect_lane(app))

    def test_a_reader_cannot_tell_when_the_antigravity_store_root_cannot_be_admitted(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        self.antigravity_store().touch()
        app, _ = self.store_plan_application("antigravity.root", self.root)
        admit = runtime_io.admit_harness_root

        def refuse(path: str, **kwargs: Any) -> bool:
            return path != str(self.root) and admit(path, **kwargs)

        with mock.patch.object(runtime_io, "admit_harness_root", side_effect=refuse):
            self.assertEqual((None, "cannot-match"), self.collect_lane(app))

    @unittest.skipIf(
        os.name == "nt" or getattr(os, "geteuid", lambda: 0)() == 0, "needs Unix permissions"
    )
    def test_a_reader_cannot_tell_when_the_opencode_database_cannot_be_opened(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        db = self.root / "opencode.db"
        with contextlib.closing(sqlite3.connect(db)) as con:
            con.execute("CREATE TABLE session (id, parent_id, directory, title, time_updated)")
        db.chmod(0)
        self.addCleanup(db.chmod, 0o600)
        app, _ = self.store_plan_application("opencode.data", self.root)
        self.assertEqual((None, "cannot-match"), self.collect_lane(app))

    def test_a_reader_cannot_tell_when_opencode_cannot_group_database_rows(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        db = self.root / "opencode.db"
        with contextlib.closing(sqlite3.connect(db)) as con:
            con.execute("CREATE TABLE session (id, parent_id, directory, title, time_updated)")
            con.execute(
                "INSERT INTO session VALUES ('work', NULL, ?, 'Title', 1)", (str(self.repo),)
            )
            con.commit()

        class UnreadableRow:
            def __getitem__(self, name: str) -> Any:
                raise sqlite3.OperationalError("could not decode session row")

        app, _ = self.store_plan_application("opencode.data", self.root)
        with mock.patch.object(opencode, "_session_rows", return_value=[UnreadableRow()]):
            self.assertEqual((None, "cannot-match"), self.collect_lane(app))

    def test_a_reader_cannot_tell_when_a_listed_store_cannot_be_statted(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        for store, relative in (
            ("antigravity.root", "conversations/work.db"),
            ("claude.projects", "project/work.jsonl"),
            ("copilot.root", "session-state/work/events.jsonl"),
            ("cursor.chats", "workspace/chat/store.db"),
            ("droid.projects", "project/work.jsonl"),
            ("gemini.tmp", "project/chats/session-work.jsonl"),
            ("pi.sessions", "work.jsonl"),
        ):
            with self.subTest(store=store):
                root = self.root / store
                leaf = root / relative
                leaf.parent.mkdir(parents=True)
                leaf.write_text(
                    json.dumps({"type": "session", "id": "work", "cwd": str(self.repo)}) + "\n"
                )
                app, _ = self.store_plan_application(store, root)
                with self.fail_store_mtime(leaf):
                    self.assertEqual((None, "cannot-match"), self.collect_lane(app))

    @unittest.skipIf(
        os.name == "nt" or getattr(os, "geteuid", lambda: 0)() == 0, "needs Unix permissions"
    )
    def test_a_reader_cannot_tell_when_codex_or_copilot_store_roots_are_unreadable(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        for store, relative in (
            ("codex.sessions", "2026/12/04/rollout-work.jsonl"),
            ("copilot.root", "session-state/work/events.jsonl"),
        ):
            with self.subTest(store=store):
                root = self.root / store
                leaf = root / relative
                leaf.parent.mkdir(parents=True)
                leaf.touch()
                root.chmod(0)
                self.addCleanup(root.chmod, 0o700)
                app, _ = self.store_plan_application(store, root)
                self.assertEqual((None, "cannot-match"), self.collect_lane(app))

    def seed_lane_transcript(
        self, projects: Path, now: float, *, folder: Path | None = None
    ) -> Path:
        folder = self.repo if folder is None else folder
        transcript = seed_claude_transcript(projects, folder.name, when=now)
        records = [json.loads(line) for line in transcript.read_text().splitlines()]
        transcript.write_text(
            "".join(json.dumps(dict(row, cwd=str(folder))) + "\n" for row in records)
        )
        os.utime(transcript, (now, now))
        return transcript

    def test_a_reader_cannot_tell_when_a_quiet_session_has_no_observable_end(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        app, projects, now = self.claude_plan_application()
        last_write = now - 25 * 3600
        self.seed_lane_transcript(projects, last_write)
        for end_on_disk in (False, True):
            with self.subTest(events_disabled=True, end_on_disk=end_on_disk):
                if end_on_disk:
                    ends.record(app.config, harness="claude", sid="a1b2c3d4", at=last_write + 1)
                app.snapshot.clear()
                _, board = app.collect_json(show_all=False)
                self.assertEqual([], json.loads(board)["sessions"])
                self.assertEqual((None, "cannot-match"), self.published_sessions(app, GH_LANE))

    def test_a_reader_finds_no_session_when_the_only_quiet_session_has_ended(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        app, projects, now = self.claude_plan_application()
        last_write = now - 25 * 3600
        self.seed_lane_transcript(projects, last_write)
        for end_on_disk in (False, True):
            with self.subTest(end_on_disk=end_on_disk):
                end = last_write + 1
                if end_on_disk:
                    ends.record(app.config, harness="claude", sid="a1b2c3d4", at=end)
                app.overlays = EndsSource(0 if end_on_disk else end, [])
                app.snapshot.clear()
                _, board = app.collect_json(show_all=False)
                self.assertEqual([], json.loads(board)["sessions"])
                self.assertEqual(([], "none-found"), self.published_sessions(app, GH_LANE))

    def test_a_reader_cannot_tell_when_a_quiet_session_wrote_after_its_restored_end(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        app, projects, now = self.claude_plan_application()
        last_write = now - 25 * 3600
        self.seed_lane_transcript(projects, last_write)
        ends.record(app.config, harness="claude", sid="a1b2c3d4", at=last_write - 60)
        app.overlays = EndsSource(0, [])

        app.collect_json(show_all=False)

        self.assertEqual((None, "cannot-match"), self.published_sessions(app, GH_LANE))

    def test_a_reader_cannot_tell_when_a_quiet_session_resumed_after_its_end(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        app, projects, now = self.claude_plan_application()
        last_write = now - 25 * 3600
        self.seed_lane_transcript(projects, last_write)
        app.overlays = EndsSource(
            last_write + 1,
            [events.Overlay("claude", "a1b2c3d4", 1, events.OVERLAY_WORKING, now - 1)],
        )
        app.collect_json(show_all=False)

        self.assertEqual((None, "cannot-match"), self.published_sessions(app, GH_LANE))

    def test_a_reader_distinguishes_an_old_codex_rollout_from_a_future_dated_one(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        sessions_dir = self.root / "codex"
        folder = sessions_dir / "2026" / "12" / "04"
        folder.mkdir(parents=True)
        rollout = folder / "rollout-work.jsonl"
        rollout.write_text(
            json.dumps(
                {
                    "type": "session_meta",
                    "payload": {
                        "id": "a1b2c3d4-0000-0000-0000-000000000000",
                        "cwd": str(self.repo),
                    },
                }
            )
            + "\n"
        )
        app, now = self.store_plan_application("codex.sessions", sessions_dir)
        for age_hours, expected in ((25, (None, "cannot-match")), (-25, ([], "none-found"))):
            with self.subTest(age_hours=age_hours):
                mtime = now - age_hours * 3600
                os.utime(rollout, (mtime, mtime))
                app.snapshot.clear()
                _, board = app.collect_json(show_all=False)
                self.assertEqual([], json.loads(board)["sessions"])
                self.assertEqual(expected, self.published_sessions(app, GH_LANE))

    def seed_age_store(
        self, harness: str, root: Path, sid: str, folder: Path, *, parent: str = ""
    ) -> Path:
        if harness == "antigravity":
            db = root / "conversations" / f"{sid}.db"
            db.parent.mkdir(parents=True, exist_ok=True)
            with contextlib.closing(sqlite3.connect(db)) as con, con:
                con.execute("CREATE TABLE trajectory_metadata_blob (id, data)")
                con.execute("CREATE TABLE steps (idx, step_type, metadata)")
                if parent:
                    con.execute(
                        "INSERT INTO trajectory_metadata_blob VALUES ('main', ?)",
                        (bytes((0x2A, len(parent))) + parent.encode("ascii"),),
                    )
            return db
        db = root / "workspace" / sid / "store.db"
        db.parent.mkdir(parents=True, exist_ok=True)
        (db.parent / "meta.json").write_text(json.dumps({"cwd": str(folder)}))
        metadata: dict[str, Any] = {"name": sid, "agentId": sid}
        if parent:
            metadata["subagentInfo"] = {"rootParentAgentId": parent}
        with contextlib.closing(sqlite3.connect(db)) as con, con:
            con.execute("CREATE TABLE meta (value)")
            con.execute("INSERT INTO meta VALUES (?)", (json.dumps(metadata),))
        return db

    def seed_age_parent(
        self, harness: str, root: Path, condition: str, *, now: float, old: float
    ) -> None:
        lead = self.seed_age_store(
            harness,
            root,
            f"lead-{condition}",
            self.other,
            parent=f"worker-{condition}" if condition == "cycle" else "",
        )
        if harness == "antigravity":
            if condition == "legacy-ended":
                with contextlib.closing(sqlite3.connect(lead)) as con, con:
                    con.execute("DROP TABLE trajectory_metadata_blob")
            cache = root / "cache" / "last_conversations.json"
            cache.parent.mkdir()
            cache.write_text(json.dumps({str(self.other): lead.stem}))
        stamp = {
            "fresh": now - 1,
            "future": now + 25 * 3600,
            "worker-wrote-after-end": old - 60,
        }.get(condition, old)
        os.utime(lead, (stamp, stamp))

    def test_a_reader_gets_a_settled_lane_when_an_old_worker_belongs_to_a_known_session(
        self,
    ) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        for harness, store in (("antigravity", "antigravity.root"), ("cursor", "cursor.chats")):
            for parent_state in (
                "fresh",
                "ended",
                "unended",
                "future",
                "missing",
                "cycle",
                "unreadable",
                "worker-wrote-after-end",
                "nested",
                "legacy-ended",
            ):
                with self.subTest(harness=harness, parent=parent_state):
                    root = self.root / f"{harness}-{parent_state}"
                    app, now = self.store_plan_application(store, root)
                    app.overlays = EndsSource(0, [])
                    old = now - 25 * 3600
                    lead_sid = f"lead-{parent_state}"
                    worker_sid = f"worker-{parent_state}"
                    worker = self.seed_age_store(
                        harness,
                        root,
                        worker_sid,
                        self.other,
                        parent="middle" if parent_state == "nested" else lead_sid,
                    )
                    if parent_state == "nested":
                        middle = self.seed_age_store(
                            harness, root, "middle", self.other, parent=lead_sid
                        )
                        os.utime(middle, (old, old))
                    if parent_state == "unreadable":
                        with contextlib.closing(sqlite3.connect(worker)) as con, con:
                            if harness == "antigravity":
                                con.execute("UPDATE trajectory_metadata_blob SET data = X'FF'")
                            else:
                                con.execute("UPDATE meta SET value = 'not JSON'")
                    os.utime(worker, (old, old))
                    if parent_state != "missing":
                        self.seed_age_parent(harness, root, parent_state, now=now, old=old)
                    lead_end = {
                        "ended": old + 1,
                        "nested": old + 1,
                        "unreadable": old + 1,
                        "cycle": old + 1,
                        "legacy-ended": old + 1,
                        "worker-wrote-after-end": old - 59,
                    }.get(parent_state)
                    if lead_end is not None:
                        ends.record(app.config, harness=harness, sid=lead_sid, at=lead_end)
                    if parent_state in ("future", "missing", "cycle", "unreadable"):
                        ends.record(app.config, harness=harness, sid=worker_sid, at=old + 1)
                    expected: tuple[list[str] | None, str] = (
                        ([], "none-found")
                        if parent_state in ("fresh", "ended", "nested", "legacy-ended")
                        else (None, "cannot-match")
                    )
                    self.assertEqual(expected, self.collect_lane(app))
                    if parent_state in ("fresh", "ended"):
                        _, board = app.collect_json(show_all=True)
                        self.assertEqual(
                            [lead_sid], [row["sid"] for row in json.loads(board)["sessions"]]
                        )
                        self.assertEqual(expected, self.published_sessions(app, GH_LANE))

    def test_a_reader_cannot_tell_which_cursor_parent_owns_an_old_worker(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        root = self.root / "cursor"
        app, now = self.store_plan_application("cursor.chats", root)
        lead = self.seed_age_store("cursor", root, "lead", self.other)
        os.utime(lead, (now - 1, now - 1))
        shutil.copytree(lead.parent, root / "another-workspace" / "lead")
        worker = self.seed_age_store("cursor", root, "worker", self.other, parent="lead")
        old = now - 25 * 3600
        os.utime(worker, (old, old))

        self.assertEqual((None, "cannot-match"), self.collect_lane(app))

    def test_a_reader_cannot_tell_when_a_newer_default_view_leaves_out_a_quiet_session(
        self,
    ) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        app, projects, now = self.claude_plan_application()
        all_revision, _ = app.collect_json(show_all=True)
        self.assertEqual(([], "none-found"), self.published_sessions(app, GH_LANE))

        self.seed_lane_transcript(projects, now - 25 * 3600)
        default_revision, _ = app.collect_json(show_all=False)

        self.assertGreater(default_revision, all_revision)
        self.assertEqual((None, "cannot-match"), self.published_sessions(app, GH_LANE))

    def test_a_reader_cannot_tell_when_an_ended_claude_prefix_also_names_a_quiet_session(
        self,
    ) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        app, projects, now = self.claude_plan_application()
        old = now - 25 * 3600
        self.seed_lane_transcript(projects, old, folder=self.other)
        transcript = self.seed_lane_transcript(projects, old)
        collision = transcript.with_name("a1b2c3d4-aaaa-bbbb-cccc-111111111111.jsonl")
        transcript.rename(collision)
        app.overlays = EndsSource(0, [])
        ends.record(app.config, harness="claude", sid="a1b2c3d4", at=old + 1)

        self.assertEqual((None, "cannot-match"), self.collect_lane(app))

    def test_a_reader_cannot_tell_when_claude_has_only_a_quiet_task_list(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        projects = self.root / "projects"
        projects.mkdir()
        tasks = self.root / "tasks"
        task = tasks / "a1b2c3d4" / "1.json"
        task.parent.mkdir(parents=True)
        task.write_text(json.dumps({"id": "1", "subject": "Work", "status": "in_progress"}))
        app, now = self.store_plan_application(
            "claude.projects", projects, extra_stores={"claude.tasks": (str(tasks),)}
        )
        old = now - 25 * 3600
        os.utime(task, (old, old))

        self.assertEqual((None, "cannot-match"), self.collect_lane(app))

    def droid_age_lane(self, offset_hours: int) -> tuple[list[str] | None, str | None]:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        projects = self.root / "droid"
        transcript = projects / "project" / "work.jsonl"
        transcript.parent.mkdir(parents=True)
        transcript.write_text(
            json.dumps({"type": "session_start", "id": "work", "cwd": str(self.repo)}) + "\n"
        )
        app, now = self.store_plan_application("droid.projects", projects)
        stamp = now + offset_hours * 3600
        os.utime(transcript, (stamp, stamp))
        return self.collect_lane(app)

    def test_a_reader_finds_no_session_when_droids_store_is_future_dated(self) -> None:
        self.assertEqual(([], "none-found"), self.droid_age_lane(25))

    def test_a_reader_cannot_tell_when_droids_session_went_quiet(self) -> None:
        self.assertEqual((None, "cannot-match"), self.droid_age_lane(-25))

    def test_a_reader_cannot_tell_when_a_harness_left_out_a_quiet_session(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        for harness, store, relative, header in (
            ("antigravity", "antigravity.root", "", None),
            (
                "copilot",
                "copilot.root",
                "session-state/work/events.jsonl",
                {"type": "session.start", "data": {"context": {"cwd": str(self.repo)}}},
            ),
            ("cursor", "cursor.chats", "", None),
            (
                "gemini",
                "gemini.tmp",
                "project/chats/session-work.jsonl",
                {"sessionId": "work", "kind": "main", "directories": [str(self.repo)]},
            ),
            ("goose", "goose.db", "sessions.db", None),
            ("kilo", "kilo.db", "kilo.db", None),
            ("kimi", "kimi.sessions", "wd/work/state.json", {"cwd": str(self.repo)}),
            (
                "qwen",
                "qwen.projects",
                "p/chats/work.jsonl",
                {"uuid": "a", "sessionId": "work", "type": "user", "cwd": str(self.repo)},
            ),
            ("opencode", "opencode.data", "opencode.db", None),
            (
                "pi",
                "pi.sessions",
                "work.jsonl",
                {"type": "session", "id": "work", "cwd": str(self.repo)},
            ),
        ):
            with self.subTest(harness=harness):
                root = self.root / harness
                leaf = root / relative
                named = leaf if harness in ("goose", "kilo") else root
                app, now = self.store_plan_application(store, named)
                old = now - 25 * 3600
                if not relative:
                    leaf = self.seed_age_store(harness, root, "work", self.repo)
                else:
                    leaf.parent.mkdir(parents=True)
                    if header is not None:
                        leaf.write_text(json.dumps(header) + "\n")
                    elif harness == "goose":
                        with contextlib.closing(sqlite3.connect(leaf)) as con, con:
                            con.execute(
                                "CREATE TABLE sessions (id, description, working_dir, updated_at)"
                            )
                            con.execute(
                                "INSERT INTO sessions VALUES ('work', 'Work', ?, ?)",
                                (str(self.repo), datetime.fromtimestamp(old, UTC).isoformat()),
                            )
                    else:
                        with contextlib.closing(sqlite3.connect(leaf)) as con, con:
                            con.execute(
                                "CREATE TABLE session (id, parent_id, directory, title, time_updated)"
                            )
                            con.execute(
                                "INSERT INTO session VALUES ('work', NULL, ?, 'Work', ?)",
                                (str(self.repo), int(old * 1000)),
                            )
                os.utime(leaf, (old, old))

                self.assertEqual((None, "cannot-match"), self.collect_lane(app))

    def test_a_reader_finds_no_session_when_every_session_is_fresh_and_elsewhere(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        app, projects, now = self.claude_plan_application()
        self.seed_lane_transcript(projects, now, folder=self.other)
        _, board = app.collect_json(show_all=False)
        self.assertEqual(1, len(json.loads(board)["sessions"]))

        self.assertEqual(([], "none-found"), self.published_sessions(app, GH_LANE))

    def test_a_reader_finds_no_session_when_only_old_title_metadata_was_skipped(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        app, projects, now = self.claude_plan_application()
        last_write = now - 25 * 3600
        transcript = self.seed_lane_transcript(projects, last_write)
        transcript.write_text('{"type":"ai-title","aiTitle":"An old title"}\n')
        os.utime(transcript, (last_write, last_write))

        app.collect_json(show_all=False)

        self.assertEqual(([], "none-found"), self.published_sessions(app, GH_LANE))

    def test_a_reader_keeps_a_fresh_link_when_an_old_session_header_cannot_be_read(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        for harness in ("claude", "droid"):
            with self.subTest(harness=harness):
                projects = self.root / harness
                projects.mkdir()
                app, now = self.store_plan_application(f"{harness}.projects", projects)
                fresh = self.seed_lane_transcript(projects, now)
                sid = "a1b2c3d4"
                if harness == "droid":
                    sid = fresh.stem
                    fresh.write_text(
                        json.dumps({"type": "session_start", "id": sid, "cwd": str(self.repo)})
                        + "\n"
                    )
                    os.utime(fresh, (now, now))
                old = fresh.with_name("00112233-0000-0000-0000-000000000000.jsonl")
                old.write_text("[" * 12_000 + "\n")
                last_write = now - 25 * 3600
                os.utime(old, (last_write, last_write))

                app.collect_json(show_all=False)

                self.assertEqual(
                    ([f'session:["{harness}","{sid}"]'], "cannot-match"),
                    self.published_sessions(app, GH_LANE),
                )

    def test_a_reader_gets_the_quiet_session_link_after_opening_all_sessions(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        app, projects, now = self.claude_plan_application()
        self.seed_lane_transcript(projects, now - 25 * 3600)
        app.collect_json(show_all=False)
        _, board = app.collect_json(show_all=True)
        self.assertEqual(1, len(json.loads(board)["sessions"]))

        self.assertEqual(([key("a1b2c3d4")], None), self.published_sessions(app, GH_LANE))

    def test_a_reader_sees_the_working_session_from_the_newer_all_sessions_board(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        app, projects, now = self.claude_plan_application()
        default_revision, board = app.collect_json(show_all=False)
        self.assertEqual([], json.loads(board)["sessions"])

        self.seed_lane_transcript(projects, now)
        all_revision, board = app.collect_json(show_all=True)
        self.assertGreater(all_revision, default_revision)
        (row,) = json.loads(board)["sessions"]
        self.assertEqual(("a1b2c3d4", "working"), (row["sid"], row["state"]))
        self.assertEqual(([key("a1b2c3d4")], None), self.published_sessions(app, GH_LANE))

    def test_a_reader_gets_uncertainty_when_all_sessions_cannot_read_a_project(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        app, projects, now = self.claude_plan_application()
        transcript = self.seed_lane_transcript(projects, now)
        _, board = app.collect_json(show_all=False)
        (row,) = json.loads(board)["sessions"]
        self.assertEqual(("a1b2c3d4", "working"), (row["sid"], row["state"]))
        self.assertEqual(([key("a1b2c3d4")], None), self.published_sessions(app, GH_LANE))

        scandir = os.scandir

        def unreadable_project(path: str) -> Any:
            if path == str(transcript.parent):
                raise PermissionError("synthetic project read failure")
            return scandir(path)

        with mock.patch.object(os, "scandir", side_effect=unreadable_project):
            _, board = app.collect_json(show_all=True)
        collected = json.loads(board)
        self.assertEqual([], collected["sessions"])
        self.assertIsNone(next(h["error"] for h in collected["harnesses"] if h["key"] == "claude"))
        self.assertEqual((None, "cannot-match"), self.published_sessions(app, GH_LANE))

    def test_a_reader_gets_uncertainty_when_a_collector_reports_a_failure(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        config = make_config(state_home=str(self.home), state_dir=self.home)
        for show_all in (False, True):
            for older_snapshot in (False, True):
                with self.subTest(show_all=show_all, older_snapshot=older_snapshot):
                    app = stub_application(config, [], [], lane=False)
                    if older_snapshot:
                        app.collect_json(show_all=not show_all)
                    (harness,) = app.harnesses
                    failed = replace(
                        harness, collect=mock.Mock(side_effect=PermissionError("store unreadable"))
                    )
                    with mock.patch.object(app, "harnesses", (failed,)):
                        _, board = app.collect_json(show_all=show_all)
                    (reported,) = json.loads(board)["harnesses"]
                    self.assertIn("PermissionError", reported["error"])
                    self.assertEqual((None, "cannot-match"), self.published_sessions(app, GH_LANE))

    def test_a_reader_gets_uncertainty_when_a_later_harness_fails(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        config = make_config(state_home=str(self.home), state_dir=self.home)
        app = stub_application(config, [], [], lane=False)
        (claude,) = app.harnesses
        droid = replace(
            claude,
            key="droid",
            label="Droid",
            collect=mock.Mock(side_effect=PermissionError("store unreadable")),
        )
        with mock.patch.object(app, "harnesses", (claude, droid)):
            app.collect_json(show_all=False)

        self.assertEqual((None, "cannot-match"), self.published_sessions(app, GH_LANE))

    def test_a_reader_sees_none_found_after_a_healthy_refresh(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        config = replace(
            make_config(state_home=str(self.home), state_dir=self.home), collect_memo_sec=0
        )
        for failed_show_all in (False, True):
            for healthy_show_all in (False, True):
                with self.subTest(failed=failed_show_all, healthy=healthy_show_all):
                    app = stub_application(config, [], [], lane=False)
                    (harness,) = app.harnesses
                    failed = replace(
                        harness, collect=mock.Mock(side_effect=PermissionError("store unreadable"))
                    )
                    with mock.patch.object(app, "harnesses", (failed,)):
                        app.collect_json(show_all=failed_show_all)
                    self.assertEqual((None, "cannot-match"), self.published_sessions(app, GH_LANE))

                    app.collect_json(show_all=healthy_show_all)
                    self.assertEqual(([], "none-found"), self.published_sessions(app, GH_LANE))

    def test_a_reader_keeps_current_matches_when_the_newer_board_omits_a_session(
        self,
    ) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo), LOCAL_LANE: str(self.other)})
        stale = self.root / "old-folder"
        config = make_config(state_home=str(self.home), state_dir=self.home)
        for show_all in (False, True):
            with self.subTest(show_all=show_all):
                app = stub_application(config, [], [])
                app.snapshot.publish(
                    (config.window_hours, not show_all),
                    b"{}",
                    folders=(("claude", "omitted", str(stale), False),),
                )
                app.snapshot.publish(
                    (config.window_hours, show_all),
                    b"{}",
                    folders=(("claude", "current", str(self.repo), False),),
                )
                with mock.patch.object(
                    plan_files, "plan_session_ancestry", wraps=plan_files.plan_session_ancestry
                ) as ancestry:
                    lanes = {row["id"]: row for row in self.read_plan(app)["lanes"]}
                github, local = lanes[GH_LANE], lanes[LOCAL_LANE]
                self.assertEqual(
                    ([key("current")], "cannot-match"),
                    (session_reference_keys(github["sessions"]), github["sessionsReason"]),
                )
                self.assertEqual(
                    (None, "cannot-match"), (local["sessions"], local["sessionsReason"])
                )
                self.assertEqual(
                    [str(self.repo)], [call.args[0] for call in ancestry.call_args_list]
                )

    def test_a_reader_gets_uncertainty_when_another_harness_has_the_same_session_id(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        app = stub_application(make_config(state_home=str(self.home), state_dir=self.home), [], [])
        app.snapshot.publish(
            (app.config.window_hours, True),
            b"{}",
            folders=(("claude", "s1", str(self.repo), False),),
        )
        app.snapshot.publish(
            (app.config.window_hours, False),
            b"{}",
            folders=(("codex", "s1", str(self.other), False),),
        )
        self.assertEqual((None, "cannot-match"), self.published_sessions(app, GH_LANE))

    def test_a_reader_keeps_the_working_link_when_the_board_clears_during_plan(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        app = stub_application(make_config(state_home=str(self.home), state_dir=self.home), [], [])
        snapshot = app.snapshot
        snapshot.publish((app.config.window_hours, False), b"{}")
        snapshot.publish(
            (app.config.window_hours, True),
            b"{}",
            folders=(("claude", "live", str(self.repo), False),),
        )
        lock = snapshot._lock

        @contextlib.contextmanager
        def clear_after_unlock() -> Iterator[None]:
            with lock:
                yield
            # Restore the lock first so clear can acquire it without rescheduling itself.
            snapshot._lock = lock
            snapshot.clear()

        with mock.patch.object(snapshot, "_lock", clear_after_unlock()):
            self.assertEqual(([key("live")], None), self.published_sessions(app, GH_LANE))
        self.assertEqual((None, "not-checked"), self.published_sessions(app, GH_LANE))

    def test_a_reader_keeps_the_captured_links_and_uncertainty_during_a_refresh(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        app = stub_application(make_config(state_home=str(self.home), state_dir=self.home), [], [])
        snapshot = app.snapshot
        all_key = (app.config.window_hours, True)
        snapshot.publish((app.config.window_hours, False), b"{}")
        snapshot.publish(
            all_key,
            b"{}",
            folders=(("claude", "before", str(self.repo), False),),
            coverage=runtime_snapshot.PlanCoverage(collector_failed=True),
        )
        lock = snapshot._lock

        @contextlib.contextmanager
        def refresh_after_unlock() -> Iterator[None]:
            with lock:
                yield
            snapshot._lock = lock
            snapshot.clear()
            snapshot.publish(all_key, b"{}", folders=(("claude", "after", str(self.repo), False),))

        with mock.patch.object(snapshot, "_lock", refresh_after_unlock()):
            self.assertEqual(
                ([key("before")], "cannot-match"), self.published_sessions(app, GH_LANE)
            )
        self.assertEqual(([key("after")], None), self.published_sessions(app, GH_LANE))

    def test_a_reader_loses_the_old_lane_link_when_all_sessions_shows_the_move(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo), LOCAL_LANE: str(self.other)})
        app = stub_application(make_config(state_home=str(self.home), state_dir=self.home), [], [])
        for show_all, folder in ((False, self.repo), (True, self.other)):
            app.snapshot.publish(
                (app.config.window_hours, show_all),
                b"{}",
                folders=(("claude", "moved", str(folder), False),),
            )
        self.assertEqual(([], "none-found"), self.published_sessions(app, GH_LANE))
        self.assertEqual(([key("moved")], None), self.published_sessions(app, LOCAL_LANE))

    def test_a_reader_sees_the_working_link_when_only_all_sessions_has_loaded(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        app, projects, now = self.claude_plan_application()
        self.seed_lane_transcript(projects, now)
        _, board = app.collect_json(show_all=True)
        (row,) = json.loads(board)["sessions"]
        self.assertEqual(("a1b2c3d4", "working"), (row["sid"], row["state"]))
        self.assertEqual(([key("a1b2c3d4")], None), self.published_sessions(app, GH_LANE))

    def test_a_reader_gets_current_folders_when_both_boards_show_the_same_session(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo), LOCAL_LANE: str(self.other)})
        app = stub_application(make_config(state_home=str(self.home), state_dir=self.home), [], [])
        for show_all, folder in ((True, self.other), (False, self.repo)):
            app.snapshot.publish(
                (app.config.window_hours, show_all),
                b"{}",
                folders=(("claude", "moved", str(folder), False),),
            )
        self.assertEqual(([key("moved")], None), self.published_sessions(app, GH_LANE))
        self.assertEqual(([], "none-found"), self.published_sessions(app, LOCAL_LANE))

    def test_a_reader_sees_only_the_public_session_from_the_newer_all_sessions_board(self) -> None:
        sealed = self.worktree("sealed/1180-links")
        self.settings(
            lane_folders={GH_LANE: str(self.repo)},
            private={"roots": [], "markers": [{"value": sealed.name, "mode": "component"}]},
        )
        app = stub_application(make_config(state_home=str(self.home), state_dir=self.home), [], [])
        app.snapshot.publish((app.config.window_hours, False), b"{}", folders=())
        app.snapshot.publish(
            (app.config.window_hours, True),
            b"{}",
            folders=(
                ("claude", "public", str(self.repo), False),
                ("claude", "private", str(sealed), False),
            ),
        )
        with mock.patch.object(
            plan_checkouts, "plan_session_checkout", wraps=plan_checkouts.plan_session_checkout
        ) as checkout:
            self.assertEqual(([key("public")], None), self.published_sessions(app, GH_LANE))
        self.assertNotIn(str(sealed), [call.args[0] for call in checkout.call_args_list])

    def test_an_ended_session_joins_by_folder_and_never_by_branch(self) -> None:
        github = self.worktree("1180-links")
        ended = frozenset({"s1"})
        # A shared checkout's branch now says nothing about what an ended session worked on.
        lanes = self.lanes((("s1", github),), ended=ended)
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[GH_LANE])
        with mock.patch.object(
            plan_checkouts, "plan_session_checkout", wraps=plan_checkouts.plan_session_checkout
        ) as read:
            self.lanes((("s1", github),), ended=ended)
        read.assert_not_called()
        live = self.lanes((("s1", github), ("s2", github)), ended=ended)
        self.assertEqual(([key("s2")], None), live[GH_LANE])
        folder = self.lanes((("s1", github),), ended=ended, lane_folders={LOCAL_LANE: str(github)})
        self.assertEqual(([key("s1")], None), folder[LOCAL_LANE])

    def test_no_git_reads_no_checkout_and_cannot_tell(self) -> None:
        github = self.worktree("1180-links")
        with mock.patch.object(
            plan_checkouts, "plan_session_checkout", wraps=plan_checkouts.plan_session_checkout
        ) as read:
            lanes = self.lanes((("s1", github), ("s2", self.repo)), git_probe_enabled=False)
        read.assert_not_called()
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[GH_LANE])
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[ORC_LANE])
        folder = self.lanes(
            (("s1", github),), git_probe_enabled=False, lane_folders={ORC_LANE: str(github)}
        )
        self.assertEqual(([key("s1")], None), folder[ORC_LANE])

    def test_a_reader_can_distinguish_a_cold_folder_lane_from_a_folderless_lane_with_git_off(
        self,
    ) -> None:
        lanes = self.lanes(None, git_probe_enabled=False, lane_folders={GH_LANE: str(self.repo)})
        self.assertEqual((None, "not-checked"), lanes[GH_LANE])
        self.assertEqual((None, "cannot-match"), lanes[ORC_LANE])

    def test_a_reader_cannot_infer_a_private_or_deleted_session_folder_with_git_off(self) -> None:
        private = self.worktree("sealed/1180-links")
        for folder in (private, self.root / "deleted"):
            with self.subTest(folder=folder):
                lanes = self.lanes(
                    (("outside", folder),),
                    git_probe_enabled=False,
                    lane_folders={GH_LANE: str(self.repo)},
                    private={
                        "roots": [],
                        "markers": [{"value": private.name, "mode": "component"}],
                    },
                )
                self.assertEqual(([], "none-found"), lanes[GH_LANE])

    @unittest.skipIf(
        os.name == "nt" or getattr(os, "geteuid", lambda: 0)() == 0, "Needs non-root POSIX"
    )
    def test_a_reader_cannot_infer_a_private_session_below_a_parent_that_denies_lookup(
        self,
    ) -> None:
        parent = self.repo / "denied"
        private = parent / "sealed"
        leaf = private / "leaf"
        leaf.mkdir(parents=True)
        self.assertEqual("main", git_quiet(private, "branch", "--show-current"))
        self.addCleanup(parent.chmod, 0o700)
        parent.chmod(0o600)
        with self.assertRaises(PermissionError):
            os.path.realpath(private, strict=True)

        for git_enabled in (True, False):
            with self.subTest(git_enabled=git_enabled):
                options: dict[str, Any] = {
                    "git_probe_enabled": git_enabled,
                    "lane_folders": {GH_LANE: str(self.repo)},
                    "private": {"roots": [], "markers": [{"value": "sealed", "mode": "component"}]},
                }
                baseline = self.lanes((), **options)
                self.assertEqual(([], "none-found"), baseline[GH_LANE])
                for folder in (private, leaf):
                    with self.subTest(folder=folder.name):
                        self.assertEqual(baseline, self.lanes((("private", folder),), **options))

    def test_a_reader_can_tell_when_git_is_off_and_a_lane_folder_misses_a_live_session(
        self,
    ) -> None:
        github = self.worktree("1180-links")
        lane_folders = {GH_LANE: str(self.repo), LOCAL_LANE: str(self.other)}
        outside = (("outside", github),)
        for folders, ended, expected in (
            (outside, frozenset(), (None, "cannot-match")),
            ((*outside, ("inside", self.repo)), frozenset(), ([key("inside")], "cannot-match")),
            (outside, frozenset({"outside"}), ([], "none-found")),
        ):
            with self.subTest(folders=folders, ended=ended):
                lanes = self.lanes(
                    folders, ended=ended, lane_folders=lane_folders, git_probe_enabled=False
                )
                self.assertEqual(expected, lanes[GH_LANE])
                self.assertEqual(([], "none-found"), lanes[LOCAL_LANE])

    def test_each_absence_says_which_one_applies(self) -> None:
        cold = self.lanes(None)
        self.assertEqual((None, session_join.NOT_CHECKED), cold[GH_LANE])
        self.assertEqual((None, session_join.NOT_CHECKED), cold[ORC_LANE])
        self.assertEqual((None, session_join.CANNOT_MATCH), cold[LOCAL_LANE])
        # No session at all: nothing could be read, so nothing was found to be absent.
        empty = self.lanes(())
        self.assertEqual((None, session_join.CANNOT_MATCH), empty[GH_LANE])
        head = subprocess.run(
            [GIT or "git", "rev-parse", "HEAD"],
            cwd=self.repo,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        detached = self.root / "detached"
        git(self.repo, "worktree", "add", "-q", "--detach", str(detached), head)
        plain = self.root / "plain"
        plain.mkdir()
        unknown = self.lanes((("s1", detached), ("s2", plain)))
        self.assertEqual((None, session_join.CANNOT_MATCH), unknown[GH_LANE])
        self.assertEqual((None, session_join.CANNOT_MATCH), unknown[ORC_LANE])
        # The default branch names no issue, so it settles nothing (owner ruling, 2026-12-07).
        on_main = self.lanes((("s1", detached), ("s2", self.repo)))
        self.assertEqual((None, session_join.CANNOT_MATCH), on_main[GH_LANE])
        self.assertEqual((None, session_join.CANNOT_MATCH), on_main[ORC_LANE])
        checked = self.lanes((("s1", detached), ("s2", self.witness())))
        self.assertEqual(([], session_join.NONE_FOUND), checked[GH_LANE])
        self.assertEqual(([], session_join.NONE_FOUND), checked[ORC_LANE])

    def test_an_unreadable_checkout_turns_none_found_into_cannot_tell(self) -> None:
        linked = self.worktree("1180-links")
        gitdir = Path((linked / ".git").read_text().removeprefix("gitdir: ").strip())
        head = gitdir / "HEAD"
        target = self.root / "head-elsewhere"
        target.write_bytes(head.read_bytes())
        head.unlink()
        head.symlink_to(target)
        lanes = self.lanes((("s1", linked), ("s2", self.repo)))
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[GH_LANE])
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[ORC_LANE])

    def test_a_reader_keeps_matches_in_lanes_an_unread_checkout_or_branch_could_name(self) -> None:
        self.listed("other-harbor/signal")
        origin = "git@github.com:paper-kite/atlas.git"
        no_head = self.clone("no-head", origin, "1180-links")
        (no_head / ".git" / "HEAD").unlink()
        no_branch = self.clone("no-branch", origin, "1180-links")
        (no_branch / ".git" / "refs" / "heads" / "1180-links").write_text("unreadable\n")
        lane_folders = {GH_LANE: str(self.repo), ORC_LANE: str(self.other)}
        known = (("gh-match", self.repo), ("orc-match", self.other))
        for folder, orc_reason in ((no_head, "cannot-match"), (no_branch, None)):
            with self.subTest(folder=folder.name):
                lanes = self.lanes((*known, ("unread", folder)), lane_folders=lane_folders)
                self.assertEqual(([key("gh-match")], "cannot-match"), lanes[GH_LANE])
                self.assertEqual(([key("orc-match")], orc_reason), lanes[ORC_LANE])

    def test_a_private_session_folder_is_never_read_for_its_branch(self) -> None:
        sealed = self.worktree("sealed/1180-links")
        with mock.patch.object(
            plan_checkouts, "plan_session_checkout", wraps=plan_checkouts.plan_session_checkout
        ) as read:
            lanes = self.lanes(
                (("s1", sealed),),
                private={
                    "roots": [],
                    "markers": [{"value": "wt-sealed_1180-links", "mode": "component"}],
                },
            )
        read.assert_not_called()
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[GH_LANE])

    def test_sources_and_lanes_publish_rebuilt_links(self) -> None:
        payload = self.payload(())
        self.assertEqual(
            [
                ("GitHub milestone", "https://github.com/paper-kite/atlas/milestone/7"),
                ("Linear project", "https://linear.app/orchard-labs/project/25fb972bc19d"),
            ],
            [(row["label"], row["link"]) for row in payload["sources"]],
        )
        lanes = {row["id"]: row["link"] for row in payload["lanes"]}
        self.assertEqual(
            {
                GH_LANE: "https://github.com/paper-kite/atlas/issues/1180",
                ORC_LANE: "https://linear.app/orchard-labs/issue/ORC-3",
                LOCAL_LANE: None,
            },
            lanes,
        )
        expired = payload["trackerRead"]["localSources"]
        self.assertEqual(
            [row["link"] for row in payload["sources"]], [row["link"] for row in expired]
        )

    def test_a_privacy_marker_drops_the_link_and_keeps_the_row(self) -> None:
        payload = self.payload(
            (), private={"roots": [], "markers": [{"value": "orchard", "mode": "token"}]}
        )
        self.assertEqual(
            ["https://github.com/paper-kite/atlas/milestone/7", None],
            [row["link"] for row in payload["sources"]],
        )
        lanes = {row["id"]: (row["title"], row["link"]) for row in payload["lanes"]}
        self.assertEqual((f"Lane {ORC_LANE}", None), lanes[ORC_LANE])
        self.assertEqual("https://github.com/paper-kite/atlas/issues/1180", lanes[GH_LANE][1])

    def test_a_person_s_owner_slash_repository_marker_hides_those_links_and_no_folder(self) -> None:
        github = self.worktree("1180-links")
        payload = self.payload(
            (("s1", github),),
            private={"roots": [], "markers": [{"value": "Paper-Kite/Atlas", "mode": "component"}]},
        )
        self.assertEqual(
            [None, "https://linear.app/orchard-labs/project/25fb972bc19d"],
            [row["link"] for row in payload["sources"]],
        )
        lanes = {row["id"]: row for row in payload["lanes"]}
        self.assertEqual(
            (f"Lane {GH_LANE}", None), (lanes[GH_LANE]["title"], lanes[GH_LANE]["link"])
        )
        self.assertEqual("https://linear.app/orchard-labs/issue/ORC-3", lanes[ORC_LANE]["link"])
        # The marker names no folder, so the session in the atlas checkout still joins.
        self.assertEqual([key("s1")], session_reference_keys(lanes[GH_LANE]["sessions"]))


class OpenCodeTableChoiceTest(unittest.TestCase):
    """Which OpenCode table a reader's sessions come from when a store has both layouts.

    Borrows the lane fixtures from `LaneJoinPublicationTest` rather than inheriting them,
    so its inherited tests do not run a second time.
    """

    orc_issue: model.IssueRef | None = ORC_ISSUE
    second_orc: model.IssueRef | None = None
    root: Path
    home: Path
    repo: Path
    other: Path
    setUp: Any = LaneJoinPublicationTest.setUp
    settings: Any = LaneJoinPublicationTest.settings
    reads: Any = LaneJoinPublicationTest.reads
    read_plan: Any = LaneJoinPublicationTest.read_plan
    published_sessions: Any = LaneJoinPublicationTest.published_sessions
    store_plan_application: Any = LaneJoinPublicationTest.store_plan_application
    seed_opencode_v2_lanes: Any = LaneJoinPublicationTest.seed_opencode_v2_lanes

    def create_legacy_session_table(self, columns: str) -> None:
        with contextlib.closing(sqlite3.connect(self.root / "opencode.db")) as con, con:
            con.execute(f"CREATE TABLE session ({columns})")

    def board_listing(self, app: Application) -> tuple[set[str], Any, Any]:
        _, board = app.collect_json(show_all=False)
        payload = json.loads(board)
        harness = next(h for h in payload["harnesses"] if h["key"] == "opencode")
        if harness["error"] is None:
            self.assertNotIn("next_step", harness)
        return {s["sid"] for s in payload["sessions"]}, harness["error"], harness.get("next_step")

    CHECK = (
        "Compass can't list all OpenCode sessions. Check your sessions in OpenCode.",
        "check_opencode",
    )
    REFRESH = (
        "Compass couldn't read all OpenCode sessions. Some sessions may be missing. Try refreshing the board.",
        "refresh_board",
    )

    def test_a_reader_is_warned_when_an_opencode_view_loses_its_backing_table(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        db = self.root / "opencode.db"
        for view, table in (
            ("session_v2", "session (id, parent_id, directory, title, time_updated)"),
            (
                "session",
                "session_v2 (id, parent_id, directory, title, time_updated, time_archived, model, time_busy, time_idle)",
            ),
            ("SeSsIoN", "session_v2 (id)"),
        ):
            with self.subTest(view=view):
                db.unlink(missing_ok=True)
                with contextlib.closing(sqlite3.connect(db)) as con:
                    con.execute(f"CREATE TABLE {table}")
                    con.execute(f"CREATE VIEW {view} AS SELECT * FROM gone")  # noqa: S608 -- fixed names
                app, _ = self.store_plan_application("opencode.data", self.root)
                self.assertEqual((set(), *self.CHECK), self.board_listing(app))
                self.assertEqual((None, "cannot-match"), self.published_sessions(app, GH_LANE))
                self.assertEqual(["opencode"], self.read_plan(app)["unreadSessionStores"])

    def test_a_reader_keeps_the_healthy_store_when_neither_opencode_table_can_be_listed(
        self,
    ) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        self.seed_opencode_v2_lanes(time.time()).rename(self.root / "opencode-good.db")
        db = self.root / "opencode.db"
        for partial in (True, False):
            db.unlink(missing_ok=True)
            if partial:
                with contextlib.closing(sqlite3.connect(db)) as con:
                    con.executescript("""
                        CREATE TABLE session (id);
                        CREATE TABLE session_v2 (id);
                        INSERT INTO session VALUES ('old');
                        INSERT INTO session_v2 VALUES ('new');
                    """)
            else:
                self.seed_opencode_v2_lanes(time.time())
                self.create_legacy_session_table(
                    "id, parent_id, directory, title, time_updated, time_archived, model"
                )
                with contextlib.closing(sqlite3.connect(db)) as con, con:
                    con.execute(
                        "INSERT INTO session VALUES ('old', NULL, '.', CAST(x'80' AS TEXT), 1, NULL, NULL)"
                    )
                    con.execute("UPDATE session_v2 SET title = CAST(x'80' AS TEXT)")
            for plan in (True, False):
                with self.subTest(partial=partial, plan=plan):
                    app, _ = self.store_plan_application("opencode.data", self.root)
                    app.config = replace(app.config, plan_enabled=plan)
                    self.assertEqual(
                        ({"ses_work", "ses_idle"}, *self.CHECK), self.board_listing(app)
                    )
                    if plan:
                        self.assertEqual(["opencode"], self.read_plan(app)["unreadSessionStores"])

    def test_a_reader_can_refresh_after_an_opencode_open_or_transaction_failure(self) -> None:
        self.seed_opencode_v2_lanes(time.time())
        real_open = runtime_io.open_sqlite_read_only
        for failure in ("open", "BEGIN", "ROLLBACK"):

            def refuse(path: str, runtime: Any, failure: str = failure) -> sqlite3.Connection:
                if failure == "open":
                    raise sqlite3.OperationalError("private detail")
                con = real_open(path, runtime)
                con.set_authorizer(
                    lambda op, arg, *_: (
                        sqlite3.SQLITE_DENY
                        if op == sqlite3.SQLITE_TRANSACTION and arg == failure
                        else sqlite3.SQLITE_OK
                    )
                )
                return con

            with self.subTest(failure=failure):
                app, _ = self.store_plan_application("opencode.data", self.root)
                with mock.patch.object(runtime_io, "open_sqlite_read_only", refuse):
                    self.assertEqual((set(), *self.REFRESH), self.board_listing(app))
                recovered, _ = self.store_plan_application("opencode.data", self.root)
                self.assertEqual(
                    ({"ses_work", "ses_idle"}, None, None), self.board_listing(recovered)
                )

    def test_a_reader_can_refresh_when_a_writer_locks_the_opencode_store(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        db = self.seed_opencode_v2_lanes(time.time())
        app, _ = self.store_plan_application("opencode.data", self.root)
        with contextlib.closing(sqlite3.connect(db)) as writer:
            writer.execute("BEGIN EXCLUSIVE")
            self.assertEqual((set(), *self.REFRESH), self.board_listing(app))
            self.assertEqual(["opencode"], self.read_plan(app)["unreadSessionStores"])
        recovered, _ = self.store_plan_application("opencode.data", self.root)
        self.assertEqual(({"ses_work", "ses_idle"}, None, None), self.board_listing(recovered))

    def test_a_reader_is_warned_when_only_an_empty_partial_opencode_view_exists(self) -> None:
        with contextlib.closing(sqlite3.connect(self.root / "opencode.db")) as con:
            con.execute("CREATE VIEW session_v2 AS SELECT 1 AS id WHERE 0")
        app, _ = self.store_plan_application("opencode.data", self.root)
        self.assertEqual((set(), *self.CHECK), self.board_listing(app))

    def test_a_reader_sees_no_warning_for_a_verified_empty_opencode_store(self) -> None:
        db = self.root / "opencode.db"
        for schema in ("VACUUM", "CREATE TABLE session_v2 (id)", "CREATE TABLE SeSsIoN_V2 (id)"):
            db.unlink(missing_ok=True)
            with contextlib.closing(sqlite3.connect(db)) as con:
                con.execute(schema)
            for plan in (True, False):
                with self.subTest(schema=schema, plan=plan):
                    app, _ = self.store_plan_application("opencode.data", self.root)
                    app.config = replace(app.config, plan_enabled=plan)
                    self.assertEqual((set(), None, None), self.board_listing(app))

    def test_a_reader_keeps_the_instruction_to_check_opencode_when_another_open_fails(self) -> None:
        self.create_legacy_session_table("id")
        self.create_empty_v2_table()
        db = self.root / "opencode.db"
        with contextlib.closing(sqlite3.connect(db)) as con, con:
            con.execute("INSERT INTO session VALUES ('old')")
        other = self.root / "opencode-other.db"
        other.touch()
        real_open = runtime_io.open_sqlite_read_only

        def refuse_other(path: str, runtime: Any) -> sqlite3.Connection:
            if path == str(other):
                raise sqlite3.OperationalError("private detail")
            return real_open(path, runtime)

        for paths in ([str(db), str(other)], [str(other), str(db)]):
            with (
                self.subTest(first=paths[0]),
                mock.patch.object(store_coverage, "glob_stores", return_value=paths),
                mock.patch.object(runtime_io, "open_sqlite_read_only", refuse_other),
            ):
                app, _ = self.store_plan_application("opencode.data", self.root)
                app.config = replace(app.config, plan_enabled=False)
                self.assertEqual((set(), *self.CHECK), self.board_listing(app))

    def test_a_reader_never_sees_half_of_one_opencode_commit(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        app, now = self.store_plan_application("opencode.data", self.root)
        real_open = store_coverage.open_database
        with contextlib.closing(sqlite3.connect(self.root / "opencode.db")) as writer:
            writer.execute("PRAGMA journal_mode=WAL")

            self.create_legacy_session_table(
                "id, parent_id, directory, title, time_updated, time_archived, model"
            )
            self.create_empty_v2_table()
            writer.execute("SELECT 1 FROM session LIMIT 1").fetchall()

            def observe(path: str, runtime: Any) -> Any:
                con = real_open(path, runtime)
                reader = mock.Mock(wraps=con)

                def execute(sql: str, *args: Any) -> sqlite3.Cursor:
                    if "FROM session_v2" in sql and not writer.total_changes:
                        with writer:
                            writer.execute(
                                "INSERT INTO session VALUES ('old', NULL, '.', 'Old', ?, NULL, NULL)",
                                (int(now * 1000),),
                            )
                            writer.execute(
                                "INSERT INTO session_v2 VALUES ('new', NULL, '.', 'New', ?, NULL, NULL, NULL, NULL)",
                                (int(now * 1000),),
                            )

                    return con.execute(sql, *args)

                reader.execute.side_effect = execute
                return reader

            with mock.patch.object(store_coverage, "open_database", observe):
                self.assertEqual((set(), None, None), self.board_listing(app))
            self.assertEqual(2, writer.total_changes)
            self.assertEqual(([], "none-found"), self.published_sessions(app, GH_LANE))
        later, _ = self.store_plan_application("opencode.data", self.root)
        self.assertEqual((set(), *self.CHECK), self.board_listing(later))
        self.assertEqual(["opencode"], self.read_plan(later)["unreadSessionStores"])

    def test_a_reader_is_warned_on_both_views_when_both_opencode_tables_hold_sessions(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        for legacy_first in (True, False):
            for sid in ("ses_work", "legacy"):
                with self.subTest(legacy_first=legacy_first, sid=sid):
                    app, now = self.store_plan_application("opencode.data", self.root)
                    (self.root / "opencode.db").unlink(missing_ok=True)
                    columns = "id, parent_id, directory, title, time_updated"
                    if legacy_first:
                        self.create_legacy_session_table(columns)
                    db = self.seed_opencode_v2_lanes(now)
                    if not legacy_first:
                        self.create_legacy_session_table(columns)
                    with contextlib.closing(sqlite3.connect(db)) as con, con:
                        con.execute(
                            "INSERT INTO session VALUES (?, NULL, ?, 'Earlier', ?)",
                            (sid, str(self.repo), int(now * 1000)),
                        )
                        if sid == "legacy":
                            con.executemany(
                                "INSERT INTO session VALUES (?, NULL, ?, 'Old', ?)",
                                [
                                    (f"old{i}", str(self.repo), int(now * 1000) - i)
                                    for i in range(200)
                                ],
                            )
                    _, board = app.collect_json(show_all=False)
                    payload = json.loads(board)
                    self.assertEqual([], [row["sid"] for row in payload["sessions"]])
                    harness = next(h for h in payload["harnesses"] if h["key"] == "opencode")
                    self.assertTrue(harness["error"])
                    self.assertEqual((None, "cannot-match"), self.published_sessions(app, GH_LANE))
                    self.assertEqual(["opencode"], self.read_plan(app)["unreadSessionStores"])

    def test_a_reader_is_warned_when_readable_opencode_2_sessions_hide_older_rows(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        app, now = self.store_plan_application("opencode.data", self.root)
        db = self.seed_opencode_v2_lanes(now)
        self.create_legacy_session_table("id, directory")
        with contextlib.closing(sqlite3.connect(db)) as con, con:
            con.execute("INSERT INTO session VALUES ('partial', ?)", (str(self.repo),))
        _, board = app.collect_json(show_all=False)
        payload = json.loads(board)
        self.assertEqual([], payload["sessions"])
        harness = next(h for h in payload["harnesses"] if h["key"] == "opencode")
        self.assertIn("Check your sessions in OpenCode", harness["error"] or "")
        self.assertEqual((None, "cannot-match"), self.published_sessions(app, GH_LANE))
        self.assertEqual(["opencode"], self.read_plan(app)["unreadSessionStores"])

    def test_a_reader_sees_opencode_2_sessions_beside_an_empty_1x_session_table(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        app, now = self.store_plan_application("opencode.data", self.root)
        self.seed_opencode_v2_lanes(now)
        self.create_legacy_session_table(
            "id, parent_id, directory, title, time_updated, time_archived, model"
        )
        _, board = app.collect_json(show_all=False)
        self.assertEqual(
            {"ses_work", "ses_idle"}, {row["sid"] for row in json.loads(board)["sessions"]}
        )
        self.assertEqual(
            (['session:["opencode","ses_work"]'], None), self.published_sessions(app, GH_LANE)
        )
        self.assertEqual([], self.read_plan(app)["unreadSessionStores"])

    def test_a_reader_cannot_tell_when_an_empty_1x_table_hides_unreadable_opencode_2_rows(
        self,
    ) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        app, now = self.store_plan_application("opencode.data", self.root)
        self.create_legacy_session_table("id, parent_id, directory, title, time_updated")
        with contextlib.closing(sqlite3.connect(self.root / "opencode.db")) as con, con:
            con.execute("CREATE TABLE session_v2 (id, parent_id, directory, title, time_updated)")
            con.execute(
                "INSERT INTO session_v2 VALUES ('partial', NULL, ?, 'Work', ?)",
                (str(self.repo), int(now * 1000)),
            )
        app.collect_json(show_all=False)
        self.assertEqual((None, "cannot-match"), self.published_sessions(app, GH_LANE))
        self.assertEqual(["opencode"], self.read_plan(app)["unreadSessionStores"])

    def create_empty_v2_table(self) -> None:
        with contextlib.closing(sqlite3.connect(self.root / "opencode.db")) as con, con:
            con.execute(
                "CREATE TABLE session_v2 (id, parent_id, directory, title, time_updated, "
                "time_archived, model, time_busy, time_idle)"
            )

    def test_a_reader_cannot_tell_when_an_empty_opencode_2_table_hides_unreadable_1x_rows(
        self,
    ) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        app, _ = self.store_plan_application("opencode.data", self.root)
        self.create_empty_v2_table()
        self.create_legacy_session_table("id, directory")
        with contextlib.closing(sqlite3.connect(self.root / "opencode.db")) as con, con:
            con.execute("INSERT INTO session VALUES ('partial', ?)", (str(self.repo),))
        app.collect_json(show_all=False)
        self.assertEqual((None, "cannot-match"), self.published_sessions(app, GH_LANE))
        self.assertEqual(["opencode"], self.read_plan(app)["unreadSessionStores"])

    def test_a_reader_sees_no_sessions_when_opencode_2_is_empty_and_1x_is_absent_or_empty(
        self,
    ) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        self.create_empty_v2_table()
        for legacy in ("absent", "empty"):
            with self.subTest(legacy=legacy):
                if legacy == "empty":
                    self.create_legacy_session_table("id, directory")
                app, _ = self.store_plan_application("opencode.data", self.root)
                app.collect_json(show_all=False)
                self.assertEqual(([], "none-found"), self.published_sessions(app, GH_LANE))
                self.assertEqual([], self.read_plan(app)["unreadSessionStores"])

    def test_a_reader_cannot_tell_when_an_opencode_store_mixes_both_layouts_unreadably(
        self,
    ) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        app, _ = self.store_plan_application("opencode.data", self.root)
        self.create_legacy_session_table("id, directory")
        with contextlib.closing(sqlite3.connect(self.root / "opencode.db")) as con, con:
            con.execute("CREATE TABLE session_v2 (id, directory)")
        app.collect_json(show_all=False)
        self.assertEqual((None, "cannot-match"), self.published_sessions(app, GH_LANE))
        self.assertEqual(["opencode"], self.read_plan(app)["unreadSessionStores"])

    def test_a_reader_with_an_empty_1x_table_and_no_2x_table_sees_no_sessions(self) -> None:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        app, _ = self.store_plan_application("opencode.data", self.root)
        self.create_legacy_session_table("id, parent_id, directory, title, time_updated")
        _, board = app.collect_json(show_all=False)
        self.assertEqual([], json.loads(board)["sessions"])
        self.assertEqual([], self.read_plan(app)["unreadSessionStores"])


class _ScriptedConnection:
    """Answers each OpenCode select by its table, and fails the follow-up probe as told."""

    def __init__(self, *, legacy: object, v2: object, probe: BaseException | None) -> None:
        self.answers = {"session": legacy, "session_v2": v2}
        self.probe = probe
        self.probes = 0

    def execute(self, sql: str, _params: object = ()) -> Any:
        if sql.startswith("SELECT 1 FROM") and "sqlite_master" not in sql:
            self.probes += 1
            if self.probe is not None:
                raise self.probe
            return mock.Mock(fetchone=lambda: None)
        answer = self.answers["session_v2" if "FROM session_v2" in sql else "session"]
        if "sqlite_master" in sql:
            return mock.Mock(fetchone=lambda: (1,))
        if isinstance(answer, BaseException):
            raise answer
        return mock.Mock(fetchall=lambda: answer)


class OpenCodeEmptyLayoutProbeTest(unittest.TestCase):
    """An OpenCode store reads as empty only when nothing could hide a session."""

    def rows(self, con: _ScriptedConnection) -> tuple[list[Any] | None, bool]:
        with store_coverage.capture(enabled=True) as coverage:
            rows = opencode._session_rows(
                con, state.RuntimeState(make_config(), 0), "opencode.db", 10, opencode.OPENCODE
            )
            return rows, coverage.incomplete

    def test_a_reader_sees_no_sessions_when_both_layouts_answer_empty(self) -> None:
        con = _ScriptedConnection(legacy=[], v2=[], probe=sqlite3.OperationalError("locked"))
        self.assertEqual(([], False), self.rows(con))
        self.assertEqual(0, con.probes)

    def test_a_reader_keeps_opencode_2_rows_when_1x_already_answered_empty(self) -> None:
        con = _ScriptedConnection(legacy=[], v2=["valid"], probe=sqlite3.OperationalError("locked"))
        self.assertEqual((["valid"], False), self.rows(con))
        self.assertEqual(0, con.probes)

    def test_a_reader_keeps_the_finished_board_report_after_a_direct_read(self) -> None:
        with store_coverage.collecting("opencode") as finished:
            pass
        con = _ScriptedConnection(
            legacy=["old"], v2=["new"], probe=sqlite3.OperationalError("locked")
        )
        self.assertEqual((None, True), self.rows(con))
        self.assertIsNone(finished.error)

    def test_a_reader_gets_the_opencode_warning_after_a_nested_collection(self) -> None:
        for fails in (False, True):
            with self.subTest(fails=fails), store_coverage.capture(enabled=True) as coverage:
                with store_coverage.collecting("opencode") as outer:
                    outcome = self.assertRaises(ValueError) if fails else contextlib.nullcontext()
                    with outcome, store_coverage.collecting("goose") as inner:
                        if fails:
                            raise ValueError
                    store_coverage.report_unread_store("Check OpenCode")
                self.assertEqual("Check OpenCode", outer.error)
                self.assertIsNone(inner.error)
                self.assertEqual({"opencode"}, coverage.unread_stores)

    def test_a_reader_is_told_the_store_is_unread_when_the_other_table_cannot_be_checked(
        self,
    ) -> None:
        failures = (
            sqlite3.OperationalError("database is locked"),
            sqlite3.DatabaseError("database disk image is malformed"),
        )
        for failure in failures:
            with self.subTest(failure=type(failure).__name__):
                con = _ScriptedConnection(
                    legacy=sqlite3.OperationalError("no such column: model"),
                    v2=[],
                    probe=failure,
                )
                self.assertEqual((None, True), self.rows(con))
                con = _ScriptedConnection(
                    legacy=[], v2=sqlite3.OperationalError("no such column: x"), probe=failure
                )
                self.assertEqual((None, True), self.rows(con))

    def test_a_reader_sees_no_sessions_when_the_other_table_is_missing(self) -> None:
        con = _ScriptedConnection(
            legacy=[], v2=[], probe=sqlite3.OperationalError("no such table: session_v2")
        )
        self.assertTrue(opencode._empty_or_missing(con, "session_v2"))


class StoreIdentityAtOpenTest(unittest.TestCase):
    """A database is read only if it is the file Compass checked, for OpenCode and Goose."""

    orc_issue: model.IssueRef | None = ORC_ISSUE
    second_orc: model.IssueRef | None = None
    # The sibling class owns these; borrowing keeps its tests from running a second time.
    _host: Any = LaneJoinPublicationTest
    root: Path
    repo: Path

    def setUp(self) -> None:
        self._host.setUp(self)

    def settings(self, **extra: Any) -> None:
        self._host.settings(self, **extra)

    def reads(self) -> tuple[tracker_refresh.Observation, ...]:
        reads: tuple[tracker_refresh.Observation, ...] = self._host.reads(self)
        return reads

    def read_plan(self, app: Application) -> dict[str, Any]:
        payload: dict[str, Any] = self._host.read_plan(self, app)
        return payload

    def published_sessions(
        self, app: Application, lane: str
    ) -> tuple[list[str] | None, str | None]:
        published: tuple[list[str] | None, str | None] = self._host.published_sessions(
            self, app, lane
        )
        return published

    def store_plan_application(self, store: str, path: Path) -> tuple[Application, float]:
        built: tuple[Application, float] = self._host.store_plan_application(self, store, path)
        return built

    def replace_harness_collection(
        self, app: Application, harness: str, collect: Collector
    ) -> None:
        self._host.replace_harness_collection(self, app, harness, collect)

    SCHEMAS = (
        (
            "opencode",
            "opencode.data",
            "opencode.db",
            "CREATE TABLE session (id, parent_id, directory, title, time_updated)",
            "INSERT INTO session VALUES ('{sid}', NULL, ?, 'Title', strftime('%s','now') * 1000)",
        ),
        (
            "goose",
            "goose.db",
            "sessions.db",
            "CREATE TABLE sessions (id, description, working_dir, updated_at)",
            "INSERT INTO sessions VALUES ('{sid}', 'Title', ?, datetime('now'))",
        ),
    )

    def seed(self, path: Path, schema: str, insert: str, sid: str) -> None:
        with contextlib.closing(sqlite3.connect(path)) as con, con:
            con.execute(schema)
            con.execute(insert.format(sid=sid), (str(self.repo),))

    def scenario(
        self, harness: str, store: str, filename: str, schema: str, insert: str
    ) -> tuple[Application, Path, Path, Path]:
        self.settings(lane_folders={GH_LANE: str(self.repo)})
        root = self.root / harness
        root.mkdir()
        db = root / filename
        self.seed(db, schema, insert, "original")
        replacement = root / "replacement.db"
        self.seed(replacement, schema, insert, "replacement")
        app, _ = self.store_plan_application(store, db if harness == "goose" else root)
        return app, db, root / "saved.db", replacement

    def assert_replacement_unread(self, app: Application, harness: str) -> None:
        _, board = app.collect_json(show_all=False)
        payload = json.loads(board)
        self.assertEqual([], [row["sid"] for row in payload["sessions"]])
        notice = next(row["error"] for row in payload["harnesses"] if row["key"] == harness)
        self.assertIn("Try refreshing the board", notice or "")
        self.assertEqual((None, "cannot-match"), self.published_sessions(app, GH_LANE))
        self.assertEqual([harness], self.read_plan(app)["unreadSessionStores"])

    def test_a_reader_sees_no_session_from_a_database_swapped_in_before_the_open(self) -> None:
        collectors = {"opencode": opencode.collect, "goose": goose.collect}
        for harness, store, filename, schema, insert in self.SCHEMAS:
            with self.subTest(harness=harness):
                app, db, saved, replacement = self.scenario(
                    harness, store, filename, schema, insert
                )
                collect = collectors[harness]

                def collect_replacement(
                    *args: Any,
                    db: Path = db,
                    saved: Path = saved,
                    replacement: Path = replacement,
                    collect: Collector = collect,
                ) -> list[runtime_sessions.Session]:
                    db.rename(saved)
                    replacement.rename(db)
                    try:
                        return collect(*args)
                    finally:
                        db.rename(replacement)
                        saved.rename(db)

                self.replace_harness_collection(app, harness, collect_replacement)
                connect: Callable[..., sqlite3.Connection] = sqlite3.connect
                with mock.patch.object(sqlite3, "connect", side_effect=connect) as opened:
                    self.assert_replacement_unread(app, harness)
                # The replacement is never handed to SQLite, not merely closed afterwards.
                self.assertEqual(
                    [], [call for call in opened.call_args_list if str(db) in call.args[0]]
                )

    def test_a_reader_cannot_tell_when_a_database_is_replaced_and_restored_inside_the_open(
        self,
    ) -> None:
        for harness, store, filename, schema, insert in self.SCHEMAS:
            with self.subTest(harness=harness):
                app, db, saved, replacement = self.scenario(
                    harness, store, filename, schema, insert
                )
                connect: Callable[..., sqlite3.Connection] = sqlite3.connect

                def open_replacement_then_restore(
                    uri: str,
                    /,
                    *,
                    db: Path = db,
                    saved: Path = saved,
                    replacement: Path = replacement,
                    connect: Callable[..., sqlite3.Connection] = connect,
                    **kwargs: Any,
                ) -> sqlite3.Connection:
                    if uri != runtime_io.sqlite_ro_uri(str(db)):
                        return connect(uri, **kwargs)
                    db.rename(saved)
                    replacement.rename(db)
                    connection = connect(uri, **kwargs)
                    db.rename(replacement)
                    saved.rename(db)
                    return connection

                with mock.patch.object(
                    sqlite3, "connect", side_effect=open_replacement_then_restore
                ):
                    self.assert_replacement_unread(app, harness)
                self.assertTrue(db.exists())

    def test_a_reader_cannot_tell_when_another_thread_opens_the_original_during_the_swap(
        self,
    ) -> None:
        for harness, store, filename, schema, insert in self.SCHEMAS:
            with self.subTest(harness=harness):
                app, db, saved, replacement = self.scenario(
                    harness, store, filename, schema, insert
                )
                connect: Callable[..., sqlite3.Connection] = sqlite3.connect

                def swap_and_open_original(
                    uri: str,
                    /,
                    *,
                    db: Path = db,
                    saved: Path = saved,
                    replacement: Path = replacement,
                    connect: Callable[..., sqlite3.Connection] = connect,
                    **kwargs: Any,
                ) -> sqlite3.Connection:
                    if uri != runtime_io.sqlite_ro_uri(str(db)):
                        return connect(uri, **kwargs)
                    db.rename(saved)
                    replacement.rename(db)
                    connection = connect(uri, **kwargs)
                    # A second descriptor on the checked file must not vouch for the first.
                    stray = os.open(saved, os.O_RDONLY)
                    self.addCleanup(os.close, stray)
                    db.rename(replacement)
                    saved.rename(db)
                    return connection

                with mock.patch.object(sqlite3, "connect", side_effect=swap_and_open_original):
                    self.assert_replacement_unread(app, harness)

    def checked_database(self) -> tuple[Path, tuple[int, int, int]]:
        _harness, _store, filename, schema, insert = self.SCHEMAS[0]
        root = self.root / "bound"
        root.mkdir()
        db = root / filename
        self.seed(db, schema, insert, "original")
        info = db.stat()
        return db, (info.st_dev, info.st_ino, info.st_mode)

    def test_an_open_ambiguous_by_another_threads_file_is_retried_and_the_failed_one_closed(
        self,
    ) -> None:
        db, identity = self.checked_database()
        connect: Callable[..., sqlite3.Connection] = sqlite3.connect
        opened: list[sqlite3.Connection] = []

        def connect_with_a_stray_first(uri: str, /, **kwargs: Any) -> sqlite3.Connection:
            connection = connect(uri, **kwargs)
            opened.append(connection)
            if len(opened) == 1:  # another thread's open lands inside the first window only
                stray = os.open(self.root / "bound" / "stray", os.O_RDONLY | os.O_CREAT)
                self.addCleanup(os.close, stray)
            return connection

        with mock.patch.object(sqlite3, "connect", side_effect=connect_with_a_stray_first):
            bound = store_coverage._open_bound(str(db), None, identity)  # type: ignore[arg-type]
        self.assertIsInstance(bound, sqlite3.Connection)
        assert isinstance(bound, sqlite3.Connection)
        self.addCleanup(bound.close)
        self.assertEqual(2, len(opened))
        self.assertIs(opened[1], bound)
        with self.assertRaises(sqlite3.ProgrammingError):
            opened[0].execute("SELECT 1")  # the failed attempt's connection was closed

    def test_a_reused_descriptor_number_is_not_mistaken_for_an_unchanged_file(self) -> None:
        db, identity = self.checked_database()
        saved = db.with_name("saved.db")
        replacement = db.with_name("replacement.db")
        self.seed(replacement, self.SCHEMAS[0][3], self.SCHEMAS[0][4], "replacement")
        victim = os.open(db.with_name("victim"), os.O_RDONLY | os.O_CREAT)
        connect: Callable[..., sqlite3.Connection] = sqlite3.connect
        calls = 0

        def swap_into_a_freed_descriptor(uri: str, /, **kwargs: Any) -> sqlite3.Connection:
            nonlocal calls, victim
            calls += 1
            if victim >= 0:
                os.close(victim)  # SQLite's replacement takes this very number
                victim = -1
            db.rename(saved)
            replacement.rename(db)
            connection = connect(uri, **kwargs)
            stray = os.open(saved, os.O_RDONLY)  # the original, open at a new number
            self.addCleanup(os.close, stray)
            db.rename(replacement)
            saved.rename(db)
            return connection

        with mock.patch.object(sqlite3, "connect", side_effect=swap_into_a_freed_descriptor):
            bound = store_coverage._open_bound(str(db), None, identity)  # type: ignore[arg-type]
        self.assertEqual(store_coverage._UNBOUND_OPEN, bound)
        self.assertEqual(store_coverage._BIND_ATTEMPTS, calls)

    def test_a_refusal_that_could_not_bind_the_open_says_so_instead_of_a_change(self) -> None:
        for harness, store, filename, schema, insert in self.SCHEMAS:
            with self.subTest(harness=harness):
                app, *_ = self.scenario(harness, store, filename, schema, insert)
                with (
                    mock.patch.object(store_coverage, "_BIND_BACKOFF", (0.0, 0.0)),
                    mock.patch.object(store_coverage, "_BIND_ATTEMPTS", 3),
                    mock.patch.object(
                        store_coverage,
                        "_regular_file_descriptors",
                        side_effect=[{}, {7: (1, 1), 8: (1, 2)}] * 3,
                    ),
                    mock.patch.object(
                        store_coverage, "_refuse_open", wraps=store_coverage._refuse_open
                    ) as refuse,
                ):
                    app.collect_json(show_all=False)
                messages = {call.args[2] for call in refuse.call_args_list}
                self.assertEqual({store_coverage._UNBOUND_OPEN}, messages)

    def test_a_reader_cannot_tell_when_the_open_cannot_be_bound_to_the_checked_file(self) -> None:
        for harness, store, filename, schema, insert in self.SCHEMAS:
            with self.subTest(harness=harness):
                app, *_ = self.scenario(harness, store, filename, schema, insert)
                with mock.patch.object(
                    store_coverage, "_regular_file_descriptors", return_value=None
                ):
                    app.collect_json(show_all=False)
                # The original's session may stay listed, but never as the whole answer.
                self.assertEqual("cannot-match", self.published_sessions(app, GH_LANE)[1])
                self.assertEqual([harness], self.read_plan(app)["unreadSessionStores"])


if __name__ == "__main__":
    unittest.main()
