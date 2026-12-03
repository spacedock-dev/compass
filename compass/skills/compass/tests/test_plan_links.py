"""Tracker links, branch evidence and the guarded checkout read behind the lane session join."""

from __future__ import annotations

import functools
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from compass_runtime import git_config
from compass_runtime import io as runtime_io
from compass_runtime.plan import links, model, session_join, settings, sources, tracker_refresh

from .support import make_config
from .test_history import stub_application
from .test_plan_publish import request
from .test_project_script_checks import GIT, git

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
            return session_join.named_lanes(runtime_io.PlanCheckout(branch, origin), lanes)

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
        self.policy = runtime_io.PlanPathPolicy()

    def checkout(self, path: Path) -> runtime_io.PlanCheckout | None:
        return runtime_io.plan_session_checkout(str(path), self.policy)

    def test_a_linked_worktree_reads_its_branch_and_origin_repository(self) -> None:
        worktree = self.root / "wt-1180"
        git(self.repo, "worktree", "add", "-q", "-b", "jared/1180-links", str(worktree))
        (worktree / "deep" / "er").mkdir(parents=True)
        for folder in (worktree, worktree / "deep" / "er"):
            with self.subTest(folder=folder):
                found = self.checkout(folder)
                self.assertEqual(
                    runtime_io.PlanCheckout("jared/1180-links", ("github.com", "paper-kite/atlas")),
                    found,
                )
        main = self.checkout(self.repo)
        self.assertEqual(runtime_io.PlanCheckout("main", ("github.com", "paper-kite/atlas")), main)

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
        self.assertEqual(runtime_io.PlanCheckout(None, None), self.checkout(plain))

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
        # A reftable repository's HEAD always names `.invalid`; the real branch is elsewhere.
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

    def test_a_person_in_a_reftable_checkout_keeps_its_origin_but_not_its_branch(self) -> None:
        require_reftable(self)
        table = self.root / "table"
        git(self.root, "init", "-q", "--ref-format=reftable", "-b", "1180-links", str(table))
        git(table, "remote", "add", "origin", "git@github.com:other-harbor/signal.git")
        self.assertEqual(b"ref: refs/heads/.invalid\n", (table / ".git" / "HEAD").read_bytes())
        self.assertEqual("1180-links", git_quiet(table, "branch", "--show-current"))
        self.assertEqual(
            (None, False, ("github.com", "other-harbor/signal")),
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
        policy = runtime_io.PlanPathPolicy(marked_name=lambda name: "secret" in name.casefold())
        self.assertTrue(runtime_io.plan_session_ancestry(str(public), policy))
        climb = runtime_io._checkout_root

        def racing(*args: Any) -> Any:
            # The folder moves after the privacy walk held it and before the climb.
            public.rename(secret / "sub")
            return climb(*args)

        with mock.patch.object(runtime_io, "_checkout_root", side_effect=racing):
            self.assertIsNone(runtime_io.plan_session_checkout(str(public), policy))
        self.assertIsNone(runtime_io.plan_session_checkout(str(secret / "sub"), policy))

    def test_a_private_ancestor_or_marked_git_directory_is_not_read(self) -> None:
        worktree = self.root / "wt"
        git(self.repo, "worktree", "add", "-q", "-b", "1180-links", str(worktree))
        marked = runtime_io.PlanPathPolicy(
            marked_name=sources.Privacy((sources.Marker("atlas", "component"),), ()).marked
        )
        # The worktree is public, but its Git directory sits inside a marked folder.
        self.assertIsNone(runtime_io.plan_session_checkout(str(worktree), marked))
        private = runtime_io.PlanPathPolicy(
            private_ids=runtime_io.plan_private_identities((str(self.repo),))
        )
        self.assertIsNone(runtime_io.plan_session_checkout(str(worktree), private))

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
        self.assertEqual(("main", None), (found.branch, found.origin))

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
        self.assertEqual(runtime_io.PlanCheckout("1180-links", None), self.checkout(worktree))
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
            runtime_io._config_origin(data, data)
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
        policy = runtime_io.PlanPathPolicy(marked_name=lambda name: "secret" in name.casefold())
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
                    found = runtime_io.plan_session_checkout(str(self.repo), policy)
                    assert found is not None
                    answers.append((found.origin, found.origin_absent))
            # What the private folder holds must not change the answer.
            self.assertEqual([(None, False)] * 2, answers)
            (git_dir / folder).unlink()

    def test_a_legacy_folder_the_privacy_rules_refuse_is_not_looked_into(self) -> None:
        policy = runtime_io.PlanPathPolicy(marked_name=lambda name: name == "remotes")
        remotes = self.repo / ".git" / "remotes"
        remotes.mkdir()
        answers = []
        for present in (True, False):
            if present:
                (remotes / "origin").write_text("URL: https://github.com/a/b.git\n")
            else:
                (remotes / "origin").unlink()
            found = runtime_io.plan_session_checkout(str(self.repo), policy)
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
                self.assertEqual((None, False), runtime_io._config_origin(config))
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
        return runtime_io.PlanCheckout("orc-3-fix", origin, origin_absent=absent)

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

    orc_issue = ORC_ISSUE
    # A second Linear source (a milestone of the same project) that reads the same issue.
    second_orc: model.IssueRef | None = None

    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory(dir="/tmp" if sys.platform == "darwin" else None)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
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
            )
        with mock.patch.object(app.state.plan_trackers, "observe", return_value=self.reads()):
            status, _, body = request(app)
        self.assertEqual(200, status)
        self.body = body
        payload: dict[str, Any] = json.loads(body)
        return payload

    def lanes(
        self,
        folders: tuple[tuple[str, Path], ...] | None,
        *,
        ended: frozenset[str] = frozenset(),
        git_probe_enabled: bool = True,
        **extra: Any,
    ) -> dict[str, Any]:
        return {
            row["id"]: (row["sessions"], row["sessionsReason"])
            for row in self.payload(
                folders, ended=ended, git_probe_enabled=git_probe_enabled, **extra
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
        both = self.lanes((("s2", outside), ("s3", self.repo)))
        self.assertEqual(([], session_join.NONE_FOUND), both[ORC_LANE])
        # The list stays in the process, like the branch and the remote.
        self.assertNotIn(b"synthetic-listed", self.body)

    def test_a_checkout_with_no_origin_names_no_key_when_repositories_are_listed(self) -> None:
        self.listed("paper-kite/atlas")
        bare = self.root / "bare"
        bare.mkdir()
        git(bare, "init", "-q", "-b", "ORC-3-catalogue")
        lanes = self.lanes((("s1", bare), ("s2", self.repo)))
        self.assertEqual(([], session_join.NONE_FOUND), lanes[ORC_LANE])

    def test_a_checkout_whose_repository_is_unknown_makes_a_listed_key_cant_tell(self) -> None:
        self.listed("paper-kite/atlas")
        alias = self.root / "alias"
        alias.mkdir()
        git(alias, "init", "-q", "-b", "main")
        git(alias, "remote", "add", "origin", "git@github-work:paper-kite/atlas.git")
        named = self.worktree("ORC-3-catalogue", alias)
        lanes = self.lanes((("s1", named), ("s2", self.repo)))
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[ORC_LANE])
        # A branch that names no key in that checkout changes nothing.
        quiet = self.worktree("tidy-up", alias)
        self.assertEqual(
            ([], session_join.NONE_FOUND), self.lanes((("s1", quiet), ("s2", self.repo)))[ORC_LANE]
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
        self.assertNotIn(b"jared/1180-links", self.body)
        self.assertNotIn(b"paper-kite/atlas.git", self.body)

    def test_a_branch_naming_two_lanes_or_none_joins_neither(self) -> None:
        both = self.worktree("1180-and-orc-3")
        lanes = self.lanes((("s1", both), ("s2", self.repo)))
        # That session may be working on either lane, so neither can say none was found.
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[GH_LANE])
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[ORC_LANE])
        none = self.lanes((("s2", self.repo),))
        self.assertEqual(([], session_join.NONE_FOUND), none[GH_LANE])
        self.assertEqual(([], session_join.NONE_FOUND), none[ORC_LANE])
        # A lane another session joined keeps that session.
        github = self.worktree("1180-links")
        joined = self.lanes((("s1", both), ("s3", github)))
        self.assertEqual(([key("s3")], None), joined[GH_LANE])
        self.assertEqual((None, session_join.CANNOT_MATCH), joined[ORC_LANE])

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
        git(clone, "init", "-q", "-b", "main")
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

    def test_a_dated_or_versioned_branch_names_no_issue(self) -> None:
        for branch in ("2026-12-01-1180", "release/1.180", "fix-1180", "1180.x"):
            with self.subTest(branch=branch):
                lanes = self.lanes((("s1", self.worktree(branch)),))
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

    def test_a_refused_lane_folder_never_says_none_was_found(self) -> None:
        alias = self.root / "atlas-alias"
        alias.symlink_to(self.repo, target_is_directory=True)
        # The main checkout gives branch evidence for the GitHub lane, but its refused folder
        # might hold a session Compass cannot see.
        for cwd in (self.repo, alias):
            with self.subTest(cwd=cwd):
                lanes = self.lanes((("s1", cwd),), lane_folders={GH_LANE: str(alias)})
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

    def reftable(self, name: str, origin: str | None, *settings: tuple[str, str]) -> Path:
        require_reftable(self)
        folder = self.root / name
        git(self.root, "init", "-q", "--ref-format=reftable", "-b", "1180-links", str(folder))
        if origin is not None:
            git(folder, "remote", "add", "origin", origin)
        for setting, value in settings:
            git(folder, "config", setting, value)
        return folder

    def clone(self, name: str, origin: str, branch: str, *settings: tuple[str, str]) -> Path:
        folder = self.root / name
        git(self.root, "init", "-q", "-b", branch, str(folder))
        git(folder, "commit", "-q", "--allow-empty", "-m", "Synthetic start")
        git(folder, "remote", "add", "origin", origin)
        for setting, value in settings:
            git(folder, "config", setting, value)
        return folder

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
                lanes = self.lanes((("s1", folder), ("s2", self.repo)))
                self.assertEqual((None, session_join.CANNOT_MATCH), lanes[GH_LANE])
        # A branch that names no issue is still checked evidence.
        for name, folder in (
            ("rewrite on main", self.clone("fork-main", upstream, "main", fork)),
            ("alias on main", self.clone("alias-main", "git@github-work:x/atlas.git", "main")),
        ):
            with self.subTest(name=name):
                lanes = self.lanes((("s1", folder), ("s2", self.repo)))
                self.assertEqual(([], session_join.NONE_FOUND), lanes[GH_LANE])
                self.assertEqual(([], session_join.NONE_FOUND), lanes[ORC_LANE])
        # A branch that may also name the GitHub lane may be working on either lane.
        both = self.clone("alias-both", "git@github-work:x/atlas.git", "1180-and-orc-3")
        lanes = self.lanes((("s1", both), ("s2", self.repo)))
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

    def test_a_person_in_a_reftable_checkout_with_an_unknown_origin_sees_compass_cannot_tell(
        self,
    ) -> None:
        upstream = "https://github.com/paper-kite/atlas.git"
        for name, folder in (
            ("ssh alias", self.reftable("t-alias", "git@github-work:paper-kite/atlas.git")),
            (
                "rewrite to a fork",
                self.reftable(
                    "t-fork", upstream, ("url.git@github.com:me/.insteadOf", "https://github.com/")
                ),
            ),
            ("include", self.reftable("t-include", upstream, ("include.path", "x"))),
        ):
            with self.subTest(name=name):
                lanes = self.lanes((("s1", folder), ("s2", self.repo)))
                self.assertEqual((None, session_join.CANNOT_MATCH), lanes[GH_LANE])
                self.assertEqual((None, session_join.CANNOT_MATCH), lanes[ORC_LANE])

    def test_a_person_in_another_repository_s_reftable_checkout_leaves_this_one_measured(
        self,
    ) -> None:
        signal = self.reftable("table-signal", "https://github.com/other-harbor/signal")
        lanes = self.lanes((("s1", signal), ("s2", self.repo)))
        # Its branch could name any Linear issue, but no issue of the atlas repository.
        self.assertEqual(([], session_join.NONE_FOUND), lanes[GH_LANE])
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[ORC_LANE])
        atlas = self.reftable("table-atlas", "git@github.com:paper-kite/atlas.git")
        lanes = self.lanes((("s1", atlas), ("s2", self.repo)))
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[GH_LANE])
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[ORC_LANE])

    def test_a_person_in_a_reftable_checkout_with_no_origin_remote_leaves_github_measured(
        self,
    ) -> None:
        # Without a repository its branch could never name a GitHub issue, read or not.
        nowhere = self.reftable("table-nowhere", None)
        lanes = self.lanes((("s1", nowhere), ("s2", self.repo)))
        self.assertEqual(([], session_join.NONE_FOUND), lanes[GH_LANE])
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[ORC_LANE])

    @unittest.skipIf(os.geteuid() == 0, "root reads a directory whatever its mode")
    def test_a_person_whose_session_folder_cannot_be_looked_up_sees_compass_cannot_tell(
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
        for lane in (GH_LANE, ORC_LANE, LOCAL_LANE):
            with self.subTest(lane=lane):
                self.assertEqual((None, session_join.CANNOT_MATCH), live[lane])
        # An ended session joins only by folder, so the tracker lanes stay measured.
        ended = self.lanes(folders, ended=frozenset({"s1"}), lane_folders=lane_folders)
        self.assertEqual(([key("s2")], None), ended[GH_LANE])
        self.assertEqual(([], session_join.NONE_FOUND), ended[ORC_LANE])
        self.assertEqual((None, session_join.CANNOT_MATCH), ended[LOCAL_LANE])

    def test_an_ended_session_joins_by_folder_and_never_by_branch(self) -> None:
        github = self.worktree("1180-links")
        ended = frozenset({"s1"})
        # A shared checkout's branch now says nothing about what an ended session worked on.
        lanes = self.lanes((("s1", github),), ended=ended)
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[GH_LANE])
        with mock.patch.object(
            runtime_io, "plan_session_checkout", wraps=runtime_io.plan_session_checkout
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
            runtime_io, "plan_session_checkout", wraps=runtime_io.plan_session_checkout
        ) as read:
            lanes = self.lanes((("s1", github), ("s2", self.repo)), git_probe_enabled=False)
        read.assert_not_called()
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[GH_LANE])
        self.assertEqual((None, session_join.CANNOT_MATCH), lanes[ORC_LANE])
        folder = self.lanes(
            (("s1", github),), git_probe_enabled=False, lane_folders={ORC_LANE: str(github)}
        )
        self.assertEqual(([key("s1")], None), folder[ORC_LANE])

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
        checked = self.lanes((("s1", detached), ("s2", self.repo)))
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

    def test_a_private_session_folder_is_never_read_for_its_branch(self) -> None:
        sealed = self.worktree("sealed/1180-links")
        with mock.patch.object(
            runtime_io, "plan_session_checkout", wraps=runtime_io.plan_session_checkout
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
        self.assertEqual([key("s1")], lanes[GH_LANE]["sessions"])


if __name__ == "__main__":
    unittest.main()
