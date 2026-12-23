"""Landing: what `land` refuses, and that nothing ends its watch without a word."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from typing import TYPE_CHECKING

sys.path.insert(0, str(Path(__file__).resolve().parent))

if TYPE_CHECKING:
    from tests.burndown_support import REPO_ROOT, git
    from tests.test_arc_support import (
        LINES,
        SealedTest,
        edited,
    )  # fmt: skip
else:
    from burndown_support import REPO_ROOT, git
    from test_arc_support import (
        LINES,
        SealedTest,
        edited,
    )  # fmt: skip

import contextlib
import io
import json
import os
import signal
import subprocess
from typing import Any
from unittest import mock

import arc
import arc_git
import arc_land

GREEN = [{"name": n, "bucket": "pass"} for n in ("validate", "version-guard", "quality-gate")]
RULES = [
    {"type": "deletion"},
    {
        "type": "required_status_checks",
        "parameters": {"required_status_checks": [{"context": c["name"]} for c in GREEN]},
    },
]
LOST = "THE WATCHER IS LOST"
OTHER = "d" * 40


class LandTest(SealedTest):
    def setUp(self) -> None:
        super().setUp()
        self.head = self.rev("land/demo/a")
        self.tree = self.rev("land/demo/a^{tree}")
        self.decide()
        self.plan()
        # A watcher that misses its cue would poll the stub for ever.
        endless = [None] * 100 + [AssertionError("the watcher did not stop")]
        self.enterContext(mock.patch.object(arc_land, "pause", side_effect=endless))

    def decide(self, **cells: str) -> None:
        said = {
            "path": "a simple pull request",
            "check": f"{self.name}: focused tests, passed",
            "decision": f'{self.name}: land "land it" Sam, 2026-12-23',
        }
        self.record(self.row("a", **{**said, **cells}))

    def pr(self, tree: str = "", base: str = "", **facts: Any) -> dict[str, Any]:
        """GitHub's answer; with a tree or `queued=True`, the queue holds the pull request."""
        built = {
            "oid": "c" * 40,
            "tree": {"oid": tree},
            "parents": {"nodes": [{"oid": base or self.main}]},
        }
        entry = {"state": "QUEUED", "headCommit": built if tree else None}
        queued = tree or facts.pop("queued", False)
        merged = facts.get("state") == "MERGED"
        return {
            "id": "PR_1", "state": "OPEN", "isDraft": False, "headRefOid": self.head,
            "headRefName": "land/demo/a", "baseRefName": "main", "mergeStateStatus": "CLEAN",
            "autoMergeRequest": None, "reviewThreads": {"totalCount": 0, "nodes": []},
            "mergeCommit": built if merged else None,
            "mergeQueueEntry": entry if queued and not merged else None,
            **facts,
        }  # fmt: skip

    def plan(self, *prs: dict[str, Any] | str | None, **more: Any) -> None:
        plan = {"prs": list(prs) or [self.pr()], "queue": [], "required": GREEN, "checks": GREEN,
                "open": [], "rules": RULES, **more}  # fmt: skip
        (self.stub / "plan.json").write_text(json.dumps(plan), encoding="utf-8")

    def land(self) -> tuple[int, str]:
        for name in ("calls", "out"):
            (self.stub / name).unlink(missing_ok=True)
        return self.arc("land", "demo", "7", "--interval", "0")

    @property
    def calls(self) -> str:
        path = self.stub / "calls"
        return path.read_text(encoding="utf-8") if path.exists() else ""


class GuardTest(LandTest):
    def refused(self, words: str, code: int = 1) -> None:
        found, text = self.land()
        self.assertEqual(found, code, text)
        self.assertIn("NOT LANDED: #7", text)
        self.assertIn(words, text)
        self.assertNotIn("pr merge", self.calls)

    def test_it_refuses_without_a_good_check_on_this_candidate(self) -> None:
        tree, _, base = self.name.partition(" on ")
        cases = {
            "not run": "a has no check on candidate",
            f"{self.name}: not run": "a has no check on candidate",
            "no tree: all good": "a has no check on candidate",
            f"{'0' * 12} on {base}: tests, passed": "a has no check on candidate",
            f"{tree} on {'0' * 12}: tests, passed": "a has no check on candidate",
            f"{self.name}: lens a No-Go, one finding": "a's check says NO-GO or FAILED",
            f"{self.name}: storybook failed, 4 red": "a's check says NO-GO or FAILED",
        }
        for cell, words in cases.items():
            with self.subTest(cell):
                self.decide(check=cell)
                self.refused(words)

    def test_it_refuses_without_a_yes_on_this_candidate(self) -> None:
        tree, _, base = self.name.partition(" on ")
        said = '"land it" Sam, 2026-12-23'
        cases = {
            "none": "a has no person's decision on candidate",
            f'{self.name}: no "not yet" Sam, 2026-12-23': "a: the owner said no",
            f"{'0' * 12} on {base}: land {said}": "does not carry over",
            f"{tree} on {'0' * 12}: land {said}": "does not carry over",
            f"{'0' * 12} on {base}: land {said} carried to {self.name}": "does not carry over",
        }
        for cell, words in cases.items():
            with self.subTest(cell):
                self.decide(decision=cell)
                self.refused(words)
        self.decide(decision=f"no tree: {said}")
        self.refused("only for a kept, dropped or finding intent", 2)

    def test_it_refuses_an_intent_that_may_not_land(self) -> None:
        self.decide(path="not chosen")
        self.refused("a has no path to land by")
        cells = {
            "path": "a simple pull request",
            "check": f"{self.name}: passed",
            "decision": f'{self.name}: land "yes" Sam, 2026-12-23',
        }
        for state in ("kept", "dropped"):
            self.record(self.row("a", state=state, **cells))
            self.refused("a is not an open intent in the record")
        self.record(self.row("n", range="none yet"), self.row("a", "n", **cells))
        self.refused("a needs n, which is neither landed nor in it")
        self.record(self.row("a", **cells), Hold="paused by Sam until Friday")
        self.refused("the arc is held: paused by Sam until Friday")
        self.decide()
        self.intent("a", **{"src/n.txt": "2\n"})
        self.refused("a changed since this candidate was sealed")

    def test_it_refuses_when_main_moved(self) -> None:
        self.advance("other.txt", "x\n")
        self.refused("main moved by 1 commit, so this is an earlier candidate")

    def test_it_refuses_when_main_moves_during_the_last_reads(self) -> None:
        real, reads = arc_git.Repo.fetch_main, []

        def fetch(repo: arc_git.Repo, *, needed: bool = True) -> str:
            reads.append(needed)
            return OTHER if len(reads) > 1 else real(repo, needed=needed)

        with mock.patch.object(arc_git.Repo, "fetch_main", fetch):
            self.refused("main moved while it was being checked")

    def test_it_refuses_when_main_cannot_be_read(self) -> None:
        git(self.repo, "remote", "set-url", "origin", str(self.root / "nowhere"))
        self.refused("origin/main could not be read", 2)

    def test_it_refuses_a_head_that_is_not_the_sealed_candidate(self) -> None:
        self.plan(self.pr(headRefOid=self.rev("arc/demo/a")))
        self.refused("is not a sealed candidate of demo")

    def test_it_refuses_what_github_says(self) -> None:
        def required(name: str, bucket: str) -> dict[str, Any]:
            rest = [c for c in GREEN if c["name"] != name]
            return {"required": [*rest, {"name": name, "bucket": bucket}]}

        thread = {"totalCount": 1, "nodes": [{"isResolved": False}]}
        many = {"totalCount": 101, "nodes": [{"isResolved": True}] * 100}
        pending = required("quality-gate", "pending")
        cases: list[tuple[str, dict[str, Any], dict[str, Any]]] = [
            ("required checks are not green: quality-gate (pending)", {}, pending),
            ("not green: validate (skipping)", {}, required("validate", "skipping")),
            ("have not reported: validate, version-guard", {}, {"required": GREEN[2:]}),
            ("the queue is not empty: #8", {}, {"queue": [8]}),
            ("the merge queue could not be read", {}, {"queue": None}),
            ("a review thread is not resolved", {"reviewThreads": thread}, {}),
            ("a review thread is not resolved", {"reviewThreads": many}, {}),
            ("not an open, ready pull request", {"isDraft": True}, {}),
            ("not an open, ready pull request", {"state": "CLOSED"}, {}),
            ("not an open, ready pull request on main", {"baseRefName": "dev"}, {}),
            ("auto-merge is on", {"autoMergeRequest": {"enabledAt": "x"}}, {}),
            ("does not say it can merge: BLOCKED", {"mergeStateStatus": "BLOCKED"}, {}),
            ("does not say it can merge: UNKNOWN", {"mergeStateStatus": "UNKNOWN"}, {}),
            ("does not say it can merge: no state", {"mergeStateStatus": ""}, {}),
        ]
        for words, facts, more in cases:
            with self.subTest(words):
                self.plan(self.pr(**facts), **more)
                self.refused(words)

    def test_a_read_that_failed_is_never_a_yes(self) -> None:
        down = [1, "error connecting to api.github.com"]
        cases: list[tuple[str, dict[str, Any]]] = [
            ("gh pr checks 7 --required gave no check at all", {"required": []}),
            ("gh pr checks 7 gave no check at all", {"fail": {"pr checks 7 --json": down}}),
            ("7 --required gave no check at all", {"fail": {"pr checks 7 --required": down}}),
            ("names no required check", {"rules": [{"type": "deletion"}]}),
            ("the ruleset of main could not be read", {"rules": {"message": "Not Found"}}),
            ("gh api repos/{owner}/{repo}/rules", {"fail": {"api repos": down}}),
            ("gh pr list failed: error connecting", {"fail": {"pr list": down}}),
            ("gh api graphql failed: error connecting", {"fail": {"api graphql": down}}),
        ]
        for words, more in cases:
            with self.subTest(words):
                self.plan(**more)
                self.refused(words, 2)
        self.plan(None)
        self.refused("GitHub gave no answer about pull request #7", 2)

    def test_an_error_from_gh_does_not_repeat_the_query(self) -> None:
        noisy = [1, f"{arc_land.PR_QUERY}\nHTTP 502: bad gateway"]
        self.plan(fail={"api graphql": noisy})
        text = self.land()[1]
        self.assertIn("gh api graphql failed: <query>\nHTTP 502: bad gateway", text)
        self.assertNotIn("totalCount", text)

    def test_a_carried_decision_is_worked_out_again_and_the_check_is_not_carried(self) -> None:
        self.advance("other.txt", "x\n")
        old, cell = self.name, f'{self.name}: land "land it" Sam, 2026-12-23'
        new = self.sealed("a")
        self.head, self.tree = self.rev("land/demo/a"), self.rev("land/demo/a^{tree}")
        self.main = self.rev("main")
        self.plan(self.pr(), self.pr(self.tree, state="MERGED"))
        self.decide(check=f"{old}: tests, passed", decision=cell)
        self.refused(f"a has no check on candidate {new}")
        self.plan(self.pr(), self.pr(self.tree, state="MERGED"))
        # The cell may still lack the carried text: `land` does not read it either way.
        self.decide(check=f"{new}: tests, passed", decision=cell)
        code, text = self.land()
        self.assertEqual(code, 0, text)
        self.assertIn("a: decision carries over: main moved by 1 commit", text)
        self.assertIn("LANDED SAME", text)

    def test_text_that_claims_a_decision_was_carried_is_not_trusted(self) -> None:
        cell = f'{self.name}: land "land it" Sam, 2026-12-23'
        self.advance("app.txt", edited(LINES, l25="main"))
        new = self.sealed("a")
        self.head, self.main = self.rev("land/demo/a"), self.rev("main")
        self.plan()
        self.decide(check=f"{new}: tests, passed", decision=f"{cell} carried to {new}")
        self.refused("does not carry over: main changed files this candidate changes: app.txt")


class WatchTest(LandTest):
    def test_compare_says_same_only_for_the_tree_on_its_base(self) -> None:
        landed = {"state": "MERGED"}
        cases = [
            ("SAME", 0, self.pr(self.tree)),
            ("DIFFERENT", 1, self.pr(OTHER)),
            ("DIFFERENT", 1, self.pr(self.tree, OTHER)),
            ("NOT BUILT YET", 4, self.pr(queued=True)),
            ("NOT QUEUED", 4, self.pr()),
            ("LANDED SAME", 0, self.pr(self.tree, **landed)),
            ("LANDED DIFFERENT", 1, self.pr(OTHER, **landed)),
            ("LANDED DIFFERENT", 1, self.pr(self.tree, OTHER, **landed)),
        ]
        ask = ("compare", "7", "--tree", self.tree, "--base", self.main)
        for answer, wanted, facts in cases:
            with self.subTest(answer):
                self.plan(facts)
                code, text = self.arc(*ask)
                self.assertEqual((code, text.split(":")[0]), (wanted, answer))
        self.assertEqual(self.arc("compare", "7", "--tree", "", "--base", self.main)[0], 2)
        no_tree = self.pr(self.tree)
        no_tree["mergeQueueEntry"]["headCommit"]["tree"] = None
        no_commit = self.pr(self.tree, **landed)
        no_commit["mergeCommit"] = None
        silent: list[tuple[dict[str, Any] | None, str]] = [
            (no_tree, "GitHub gave no tree or parent"),
            (no_commit, "GitHub did not give the merge commit"),
            (None, "GitHub gave no answer about pull request #7"),
        ]
        for nothing, words in silent:
            with self.subTest(words):
                self.plan(nothing)
                code, text = self.arc(*ask)
                self.assertEqual(code, 2)
                self.assertIn(words, text)

    def test_a_decided_candidate_is_queued_once_compared_and_followed_to_main(self) -> None:
        same = self.pr(self.tree)
        self.plan(self.pr(), self.pr(queued=True), same, same, self.pr(self.tree, state="MERGED"),
                  checks=[*GREEN, {"name": "macos", "bucket": "cancel"}],
                  open=[{"number": 9, "autoMergeRequest": {"enabledAt": "x"}}])  # fmt: skip
        code, text = self.land()
        self.assertEqual(code, 0, text)
        self.assertEqual(self.calls.count("pr merge"), 1)
        self.assertIn(f"pr merge 7 --squash --match-head-commit {self.head}", self.calls)
        self.assertIn("LANDED SAME", text)
        self.assertIn("Checks cancelled, so they say nothing about this candidate: macos", text)
        self.assertIn("join the queue by themselves: #9", text)
        self.assertNotIn("dequeue", self.calls)
        before = text[: text.index("Queueing #7")]
        for words in ("a: path a simple pull request", f"check: {self.name}: focused tests, passed",
                      f'decision: {self.name}: land "land it" Sam', "does not read verdicts"):  # fmt: skip
            self.assertIn(words, before)

    def test_a_different_queue_commit_is_taken_out(self) -> None:
        self.plan(self.pr(), self.pr(self.tree), self.pr(self.tree, OTHER), after=[self.pr()])
        code, text = self.land()
        self.assertEqual(code, 1, text)
        self.assertIn("dequeuePullRequest", self.calls)
        self.assertIn("-f id=PR_1", self.calls)
        self.assertIn("Neither the tree nor main changed, so the decision still stands", text)

    def test_a_dequeue_that_did_not_work_is_tried_again_and_never_called_done(self) -> None:
        self.plan(self.pr(), self.pr(OTHER), fail={"dequeue": [1, "no"]})
        code, text = self.land()
        self.assertEqual(code, 5, text)
        self.assertGreater(self.calls.count("dequeuePullRequest"), 1)
        self.assertIn("IS NOT OUT OF THE QUEUE", text)
        self.assertIn(LOST, text)

    def test_a_queue_that_builds_again_after_a_failed_dequeue_is_still_asked(self) -> None:
        self.plan(self.pr(), self.pr(OTHER), self.pr(queued=True), fail={"dequeue": [1, "no"]})
        code, text = self.land()
        self.assertEqual(code, 5, text)
        self.assertGreater(self.calls.count("dequeuePullRequest"), 1)
        self.assertIn("IS NOT OUT OF THE QUEUE", text)

    def test_a_read_that_fails_after_the_dequeue_is_asked_again(self) -> None:
        self.plan(self.pr(), self.pr(OTHER), after=["FAIL", self.pr()])
        code, text = self.land()
        self.assertEqual(code, 1, text)
        self.assertIn("Taken out of the queue", text)

    def test_what_lands_while_it_is_taken_out_is_said_as_a_landing(self) -> None:
        self.plan(self.pr(), self.pr(OTHER), after=[self.pr(OTHER, state="MERGED")])
        code, text = self.land()
        self.assertEqual(code, 1, text)
        self.assertIn("WHAT ENTERED IS NOT THE CANDIDATE", text)
        self.assertNotIn("IS NOT OUT OF THE QUEUE", text)

    def test_a_requeue_by_the_bot_is_compared_again(self) -> None:
        self.plan(self.pr(), self.pr(self.tree), self.pr(), self.pr(self.tree, OTHER),
                  after=[self.pr()])  # fmt: skip
        code, text = self.land()
        self.assertEqual(code, 1)
        self.assertIn("It left the queue. A failed queue check is a new fact", text)
        self.assertIn("write it in the Check cell", text)
        self.assertIn("the decision still stands", text)
        self.assertIn("dequeuePullRequest", self.calls)

    def test_giving_up_after_an_ejection_says_the_bot_may_still_act(self) -> None:
        self.plan(self.pr(), self.pr(self.tree), self.pr())
        code, text = self.land()
        self.assertEqual(code, 5, text)
        self.assertIn("the bot may still put it back", text)
        self.assertIn(LOST, text)

    def test_a_decision_is_spent_when_main_moved(self) -> None:
        self.plan(self.pr(), self.pr(self.tree), self.pr(self.tree, OTHER), after=[self.pr()])
        real, reads = arc_git.Repo.fetch_main, []

        def fetch(repo: arc_git.Repo, *, needed: bool = True) -> str:
            reads.append(needed)
            if len(reads) == 3:
                self.advance("other.txt", "x\n")
            return real(repo, needed=needed)

        with mock.patch.object(arc_git.Repo, "fetch_main", fetch):
            text = self.land()[1]
        self.assertIn("main moved by 1 commit, so the decision on this candidate is spent", text)

    def test_what_landed_different_is_said_out_loud(self) -> None:
        self.plan(self.pr(), self.pr(OTHER, state="MERGED"))
        code, text = self.land()
        self.assertEqual(code, 1)
        self.assertIn("WHAT ENTERED IS NOT THE CANDIDATE", text)

    def test_a_closed_pull_request_and_one_that_never_joined_end_with_a_verdict(self) -> None:
        self.plan(self.pr(), self.pr(state="CLOSED"))
        self.assertIn("was closed and did not land", self.land()[1])
        self.plan(self.pr(), self.pr())
        code, text = self.land()
        self.assertEqual(code, 1)
        self.assertIn("It never joined the queue", text)

    def test_a_lost_watcher_says_so(self) -> None:
        self.plan(self.pr(), "FAIL")
        code, text = self.land()
        self.assertEqual(code, 5, text)
        self.assertIn(LOST, text)
        self.assertIn(f"compare 7 --tree {self.tree} --base {self.main}", text)
        surprise = self.pr(OTHER)
        del surprise["id"]
        self.plan(self.pr(), surprise)
        code, text = self.land()
        self.assertEqual(code, 5, text)
        self.assertIn(LOST, text)

    def test_an_enqueue_call_that_failed_may_have_worked(self) -> None:
        self.plan(self.pr(), self.pr(OTHER), after=[self.pr()],
                  fail={"pr merge": [1, "HTTP 502"]})  # fmt: skip
        code, text = self.land()
        self.assertEqual(code, 1, text)
        self.assertIn("GitHub may have taken it all the same", text)
        self.assertIn("dequeuePullRequest", self.calls)

    def test_auto_merge_armed_in_place_of_queueing_is_turned_off(self) -> None:
        armed = self.pr(autoMergeRequest={"enabledAt": "x"})
        self.plan(self.pr(), armed, self.pr())
        code, text = self.land()
        self.assertEqual(code, 1, text)
        self.assertIn("--disable-auto", self.calls)
        self.assertIn("that is off again", text)
        # It joined the queue before auto-merge was off, so the call fails and the watch goes on.
        self.plan(self.pr(), armed, self.pr(OTHER), after=[self.pr()],
                  fail={"pr merge 7 --disable-auto": [1, "already queued to merge"]})  # fmt: skip
        code, text = self.land()
        self.assertEqual(code, 1, text)
        self.assertIn("Turning auto-merge off failed", text)
        self.assertIn("dequeuePullRequest", self.calls)

    def test_a_closed_output_does_not_end_the_watch(self) -> None:
        class Closed(io.StringIO):
            """Closed by its reader once the pull request is queued."""

            shut = False

            def write(self, text: str) -> int:
                self.shut = self.shut or "Queueing" in text
                if self.shut and "Queueing" not in text and text != "\n":
                    raise BrokenPipeError
                return len(text)

        self.plan(self.pr(), self.pr(OTHER), after=[self.pr()])
        errors = io.StringIO()
        with contextlib.redirect_stdout(Closed()), contextlib.redirect_stderr(errors):
            code = arc.main(["--repo-dir", str(self.repo), "land", "demo", "7", "--interval", "0"])
        self.assertEqual(code, 1, errors.getvalue())
        self.assertIn("Taken out of the queue", errors.getvalue())

    def test_text_the_output_cannot_encode_is_not_taken_for_a_closed_output(self) -> None:
        raw = io.BytesIO()
        with contextlib.redirect_stdout(io.TextIOWrapper(raw, "ascii")):
            arc_land.tell("caf\u00e9")
            arc_land.tell("next")
            self.assertEqual(raw.getvalue(), b"caf?\nnext\n")

    def test_a_signal_cannot_cut_the_lost_watcher_message_short(self) -> None:
        self.plan(self.pr(), "FAIL")
        real = arc_land.tell

        def tell(text: str) -> None:
            if LOST in text:
                signal.raise_signal(signal.SIGTERM)
            real(text)

        with mock.patch.object(arc_land, "tell", tell):
            code, text = self.land()
        self.assertEqual(code, 5, text)
        self.assertIn(LOST, text)


class SignalTest(LandTest):
    def test_everything_after_a_closed_pipe_reaches_stderr(self) -> None:
        script = REPO_ROOT / ".claude/skills/arc/scripts/arc.py"
        merged = self.pr(OTHER, state="MERGED")
        cases: list[tuple[str, int, list[Any]]] = [
            ("WHAT ENTERED IS NOT THE CANDIDATE", 1, [self.pr(queued=True), merged]),
            (LOST, 5, [self.pr(queued=True), "FAIL"]),
        ]
        for words, wanted, answers in cases:
            with self.subTest(words):
                self.plan(self.pr(), *answers, merge_takes=1)
                watcher = subprocess.Popen(
                    [sys.executable, "-B", str(script), "--repo-dir", str(self.repo),
                     "land", "demo", "7", "--interval", "0"],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=os.environ,
                )  # fmt: skip
                self.addCleanup(watcher.kill)
                assert watcher.stdout
                assert watcher.stderr
                while "Queueing" not in (line := watcher.stdout.readline()):
                    self.assertTrue(line, "it ended before the enqueue")
                watcher.stdout.close()
                errors = watcher.stderr.read()
                watcher.stderr.close()
                self.assertEqual(watcher.wait(timeout=30), wanted, errors)
                self.assertIn(words, errors)

    def test_every_signal_leaves_the_lost_watcher_message(self) -> None:
        script = REPO_ROOT / ".claude/skills/arc/scripts/arc.py"
        cases: list[tuple[str, dict[str, int]]] = [
            ("SIGTERM", {}),
            ("SIGHUP", {}),
            ("SIGINT", {}),
            ("SIGQUIT", {}),
            ("SIGTERM", {"merge_takes": 30}),
        ]
        for name, more in cases:
            with self.subTest(name, more=more):
                (self.stub / "calls").unlink(missing_ok=True)
                self.plan(self.pr(), self.pr(queued=True), **more)
                wanted = "pr merge" if more else "NOT BUILT YET"
                watcher = subprocess.Popen(
                    [sys.executable, "-B", str(script), "--repo-dir", str(self.repo),
                     "land", "demo", "7", "--interval", "30"],
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=os.environ,
                )  # fmt: skip
                self.addCleanup(watcher.kill)
                assert watcher.stdout
                said = ""
                while wanted not in (self.calls if more else said):
                    self.assertIsNone(watcher.poll(), said)
                    if not more:
                        said += watcher.stdout.readline()
                watcher.send_signal(signal.Signals[name])
                rest, _ = watcher.communicate(timeout=30)
                self.assertEqual(watcher.returncode, 5, said + rest)
                self.assertIn(f"{LOST}. It was stopped by {name}.", rest)
                self.assertIn(f"arc.py compare 7 --tree {self.tree}", rest)


if __name__ == "__main__":
    unittest.main()
