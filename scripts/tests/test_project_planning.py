"""The planning skill's checker finds what makes a project impossible to finish, passes the skill's
own template, and leaves its result where the burndown's approval reads it."""

from __future__ import annotations

import contextlib
import io
import json
import re
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest import mock

sys.path.insert(
    0, str(Path(__file__).resolve().parents[2] / ".claude/skills/project-planning/scripts")
)
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / ".claude/skills/burndown/scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import bdlib
import check_project
import validate_plugins
import yaml

if TYPE_CHECKING:
    from tests.burndown_support import TempDirTest, make_run
else:
    from burndown_support import TempDirTest, make_run

REPO = Path(__file__).resolve().parents[2]
SKILL = REPO / ".claude/skills/project-planning"
BODY = """The board drops every Gemini row when one file is cut short.

**Priority: high.** Likelihood: seen in real use. Impact: every other row vanishes.
**Size: M.**

## Rule
Any unreadable file costs only its own row.

## Where
`collectors/gemini.py`

## Bounds
The twelve cases in the kit.

## Acceptance
- The other rows stay. Verified by: a collector test
  with one cut file.
"""
README = "**Done when** ten collectors pass.\n\n## Found along the way\n\nLabel `x`."


def issue(number: int, body: str = BODY, **fields: Any) -> dict[str, Any]:
    return {"id": number, "title": "One row", "body": body, "milestone": "Build", **fields}


def plan(*issues: dict[str, Any], **fields: Any) -> dict[str, Any]:
    milestones = [
        {"title": name, "description": "Done when it holds."} for name in ("Build", "Verify")
    ]
    base = {"readme": README, "milestones": milestones, "issues": list(issues)}
    return {**base, **fields}


def gaps(draft: dict[str, Any]) -> str:
    return "\n".join(f"{f.where}: {f.text}" for f in check_project.check(draft) if f.gap)


class ReadyTest(TempDirTest):
    def test_a_project_written_to_the_contract_has_no_gaps(self) -> None:
        issues = [issue(n) for n in range(1, 6)] + [issue(6, milestone="Verify")]
        self.assertEqual(gaps(plan(*issues)), "")

    def test_each_missing_part_is_named(self) -> None:
        for cut, words in (
            ("**Priority: high.**", "Priority"),
            ("`collectors/gemini.py`", "names no file"),
            (" Verified by: a collector test\n  with one cut file.", "Verified by"),
            (
                "- The other rows stay. Verified by: a collector test\n  with one cut file.",
                "Acceptance",
            ),
            ("The twelve cases in the kit.", "promises any with no `## Bounds`"),
        ):
            with self.subTest(cut=cut):
                self.assertIn(words, gaps(plan(issue(1, BODY.replace(cut, "")))))

    def test_a_project_cannot_hold_its_own_discoveries(self) -> None:
        late = [{"title": "Late finds", "description": "Done when empty."}]
        text = gaps(plan(issue(1), issue(2), issue(3), milestones=late, readme="Done when x."))
        self.assertIn("refills itself", text)
        self.assertIn("Found along the way", text)

    def test_a_project_needs_an_end_and_proof(self) -> None:
        issues = [issue(n) for n in range(1, 7)]
        issues[0]["milestone"] = None
        text = gaps(plan(*issues, readme="No bad file."))
        for words in ("readme: does not say `Done when`", "real use", "no milestone"):
            self.assertIn(words, text)

    def test_issues_that_wait_on_each_other_are_named(self) -> None:
        issues = [issue(1, blocked_by=[2]), issue(2, blocked_by=[1]), issue(3)]
        self.assertIn("in a circle: #1, #2", gaps(plan(*issues)))

    def test_a_decision_needs_a_recommendation_and_no_file(self) -> None:
        body = "## Decide\n\nA or B.\n\n## Acceptance\n- Ruled. Verified by: the comment.\n"
        self.assertIn("Recommendation", gaps(plan(issue(1, body))))
        for settled in ("## Recommendation\n\nA.\n", "## Ruled (owner)\n\nA.\n"):
            self.assertEqual(gaps(plan(issue(1, body + settled))), "")

    def test_a_single_issue_is_not_asked_for_a_project(self) -> None:
        self.assertEqual(gaps(plan(issue(1, milestone=None), kind="issues", readme="")), "")


class CommandTest(TempDirTest):
    def run_check(self, *argv: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            return check_project.main(list(argv)), out.getvalue()

    def test_the_result_reaches_the_burndown_that_asked(self) -> None:
        run_dir = make_run(self.root)
        draft = self.root / "draft.json"
        draft.write_text(json.dumps(plan(issue(1, "nothing"))), encoding="utf-8")
        self.assertEqual(self.run_check("--draft", str(draft))[0], 1)
        with self.assertRaises(SystemExit):
            self.run_check("--draft", str(draft), "--run-dir", str(run_dir))
        with mock.patch.object(
            check_project, "load_issues", return_value=plan(issue(7, "nothing"))
        ):
            self.run_check("--issues", "o/r#7", "--run-dir", str(run_dir))
        found = bdlib.read_state(run_dir)["readiness"]
        self.assertGreater(found["errors"], 0)
        self.assertEqual(found["issues"], [7])

    def test_a_parent_issue_is_read_with_its_whole_tree(self) -> None:
        children = {1: [2], 2: [3], 3: []}

        def read(_query: str, **found: Any) -> dict[str, Any]:
            number = found["n"]
            nodes = [{"url": f"https://github.com/o/r/issues/{n}"} for n in children[number]]
            raw = {"number": number, "title": "t", "body": "", "state": "OPEN", "milestone": None}
            raw |= {"url": f"https://github.com/o/r/issues/{number}", "blockedBy": {"nodes": []}}
            raw["subIssues"] = {"totalCount": len(nodes), "nodes": nodes}
            return {"repository": {"issue": raw}}

        with mock.patch.object(check_project, "graphql", side_effect=read):
            found = check_project.load_issues(["o/r#1"])
        self.assertEqual([i["id"] for i in found["issues"]], [1, 2, 3])
        # The parents hold no work of their own; the leaf has to meet the contract.
        text = gaps(found)
        self.assertIn("#3", text)
        self.assertNotIn("#1", text)

    def test_issues_from_two_repositories_carry_their_repository(self) -> None:
        raw = [
            {"url": f"https://github.com/o/{r}/issues/12", "number": 12, "title": "t"}
            | {"state": "OPEN", "subIssues": {"nodes": []}, "blockedBy": {"nodes": []}}
            for r in "ab"
        ]
        found = check_project.from_github("issues", raw, {})
        self.assertEqual([i["id"] for i in found["issues"]], ["o/a#12", "o/b#12"])

    def test_a_board_is_read_to_its_last_page_and_open_issues_only(self) -> None:
        def page(number: int, state: str, after: str | None) -> dict[str, Any]:
            url = f"https://github.com/o/r/issues/{number}"
            content = {"number": number, "title": "t", "body": BODY, "state": state, "url": url}
            content |= {
                "milestone": None,
                "subIssues": {"nodes": []},
                "blockedBy": {"nodes": [{"url": url[:-1] + "1"}]},
            }
            info = {"hasNextPage": after is not None, "endCursor": after}
            items = {"pageInfo": info, "nodes": [{"content": content}, {"content": {}}]}
            return {"repositoryOwner": {"projectV2": {"title": "P", "readme": "", "items": items}}}

        pages = [page(1, "OPEN", "c"), page(2, "CLOSED", "d"), page(3, "OPEN", None)]
        with mock.patch.object(check_project, "graphql", side_effect=pages) as read:
            found = check_project.load_project("https://github.com/orgs/o/projects/9/views/1")
        self.assertEqual([i["id"] for i in found["issues"]], [1, 3])
        self.assertEqual(found["issues"][1]["blocked_by"], [1])
        self.assertEqual(read.call_args.kwargs, {"owner": "o", "n": 9, "after": "d"})


class SkillTest(TempDirTest):
    def test_codex_finds_the_skill_and_its_links_resolve(self) -> None:
        self.assertEqual((REPO / ".agents/skills/project-planning").resolve(), SKILL.resolve())
        validation = validate_plugins.Validation()
        validate_plugins.validate_markdown_links(SKILL / "SKILL.md", validation)
        self.assertEqual(validation.errors, [])
        front = yaml.safe_load((SKILL / "SKILL.md").read_text(encoding="utf-8").split("---", 2)[1])
        self.assertEqual(front["name"], "project-planning")
        self.assertTrue(front["description"].startswith("Use when"))

    def test_the_template_and_the_readme_section_pass_the_checker(self) -> None:
        text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        readme, body = re.findall(r"```markdown\n(.*?)```", text, re.DOTALL)
        draft = plan(
            issue(1, body.replace("<Files,", "`a/b.py`")), readme="Done when x.\n" + readme
        )
        self.assertEqual(gaps(draft), "")

    def test_the_burndown_runs_this_check_before_it_asks_for_approval(self) -> None:
        card = (REPO / ".claude/skills/burndown/cards/plan.md").read_text(encoding="utf-8")
        self.assertIn("project-planning/scripts/check_project.py --run-dir", card)
