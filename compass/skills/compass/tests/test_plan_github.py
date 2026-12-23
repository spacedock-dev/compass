"""Replay synthetic GitHub CLI responses through the production adapter and worker."""

from __future__ import annotations

import json
import re
import subprocess
import time
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING, Any

from compass_runtime.plan import (
    grammar,
    model,
    publish,
    settings,
    tracker_cli,
    tracker_refresh,
    tracker_source,
)
from compass_runtime.redaction import patterns

from .test_plan_trackers import TrackerTestCase

if TYPE_CHECKING:
    from collections.abc import Callable

REPLAY = Path(__file__).parent / "fixtures" / "plan" / "github"

MILESTONE = {"provider": "github", "kind": "milestone", "repo": "paper-kite/atlas", "number": 7}
PARENT = {**MILESTONE, "kind": "parent-issue", "number": 18}
PROJECT = {
    "provider": "github",
    "kind": "project",
    "owner": "Paper-Kite",
    "number": 12,
    "status_field": "PVTSSF_example_progress",
    "words": {"In Workshop": "running", "Parked": "waiting"},
}
MILESTONE_INFO = {
    "node_id": "MI_example_7",
    "number": 7,
    "title": "Map the estuary",
    "description": "Body kept out of the plan",
    "html_url": "https://github.com/paper-kite/atlas/milestone/7",
    "due_on": "2026-12-06T08:00:00Z",
    "open_issues": 2,
    "closed_issues": 3,
}
PARENT_INFO = {
    "id": "I_example_parent",
    "number": 18,
    "title": "Prepare the observatory",
    "url": "https://github.com/paper-kite/atlas/issues/18",
}
PROJECT_INFO = {
    "id": "PVT_example_board",
    "number": 12,
    "title": "Expedition planning",
    "url": "https://github.com/orgs/paper-kite/projects/12",
}
STATUS_FIELD = {
    "type": "ProjectV2SingleSelectField",
    "id": PROJECT["status_field"],
    "name": "Workshop Stage",
}
ASK_LABEL = "needs-map-review"
VIEWER = "chart-reader"


def ask_lanes(data: model.TrackerData) -> frozenset[str] | None:
    if data.ask_read is None:
        return None
    return frozenset(row.lane.slug for row in data.ask_read.issues if row.matches((ASK_LABEL,)))


def issue(
    number: int,
    *,
    repo: str = "paper-kite/atlas",
    state: str | None = "OPEN",
    reason: str | None = None,
    title: str = "Survey the salt flats",
) -> dict[str, Any]:
    return {
        "id": f"I_synthetic_{repo.split('/')[1]}_{number}",
        "number": number,
        "title": title,
        "url": f"https://github.com/{repo}/issues/{number}",
        "state": state,
        "stateReason": reason,
        "updatedAt": "2026-11-25T19:26:00Z",
    }


def dependency(row: dict[str, Any], repo: str = "paper-kite/atlas") -> dict[str, Any]:
    return {**row, "repository": {"nameWithOwner": repo, "visibility": "PUBLIC"}}


def connection(
    *items: object, total: int | None = None, next_cursor: str | None = None
) -> dict[str, Any]:
    return {
        "totalCount": len(items) if total is None else total,
        "nodes": list(items),
        "pageInfo": {"hasNextPage": next_cursor is not None, "endCursor": next_cursor},
    }


def ask_issue(
    *, state: str = "OPEN", labels: tuple[str, ...] = (ASK_LABEL,), assignee: str = VIEWER
) -> dict[str, Any]:
    return {
        **issue(21, state=state, title="Approve the estuary map"),
        "labels": connection(*({"name": name} for name in labels)),
        "assignees": connection({"login": assignee}),
    }


def with_viewer(page: dict[str, Any], login: str = VIEWER) -> dict[str, Any]:
    return {"data": {**page["data"], "viewer": {"login": login}}}


def milestone_page(*items: object, **page: Any) -> dict[str, Any]:
    return {
        "data": {
            "node": {
                "id": MILESTONE_INFO["node_id"],
                "number": 7,
                "url": MILESTONE_INFO["html_url"],
                "issues": connection(*items, **page),
            }
        }
    }


def parent_page(*items: object, **page: Any) -> dict[str, Any]:
    return {
        "data": {"repository": {"issue": {**PARENT_INFO, "subIssues": connection(*items, **page)}}}
    }


def project_fields(*fields: object, **page: Any) -> dict[str, Any]:
    return {
        "data": {
            "repositoryOwner": {
                "projectV2": {**PROJECT_INFO, "fields": connection(*fields, **page)}
            }
        }
    }


def project_page(*items: object, **page: Any) -> dict[str, Any]:
    return {
        "data": {
            "node": {
                "id": PROJECT_INFO["id"],
                "statusField": {"id": PROJECT["status_field"]},
                "items": connection(*items, **page),
            }
        }
    }


def project_item(content: dict[str, Any], status: str | None = None) -> dict[str, Any]:
    return {
        "id": f"PVTI_{content['id']}",
        "content": {"__typename": "Issue", **content},
        "status": (
            {
                "__typename": "ProjectV2ItemFieldSingleSelectValue",
                "field": {"id": PROJECT["status_field"]},
                "name": status,
            }
            if status is not None
            else None
        ),
    }


def optional_field_replay(args: tuple[str, ...], mode: str, sizes: list[int], large: str) -> Any:
    query = " ".join(args)
    url = "https://github.com/paper-kite/atlas/milestone/2"
    if "query ProjectFields" in query:
        return project_fields(STATUS_FIELD)
    if "/milestones/2" in args[-1]:
        return {"number": 2, "html_url": url, "description": "Done when: Ready.\n" + large * 5}
    if "query SubIssues" in query:
        fields: dict[str, object] = {"body": large} if " body " in query else {}
        reply = parent_page(*(dict(issue(i), **fields) for i in range(1, 6)))
    else:
        milestone = {"number": 2, "title": "Survey", "dueOn": None, "url": url}
        if "description" in query:
            milestone["description"] = large
        fields = {"milestone": milestone} if "milestone {" in query else {}
        count = 1 if mode == "forbidden placement" else 5
        reply = project_page(*(project_item(dict(issue(i), **fields)) for i in range(1, count + 1)))
        if fields and mode == "forbidden placement":
            return 1, {**reply, "errors": [{"type": "FORBIDDEN"}]}, b""
    if "query ProjectIssues" in query or "query SubIssues" in query:
        sizes.append(len(json.dumps(reply).encode()))
    return reply


class AskReplay:
    """Record the ask fields from synthetic issue fixtures and serve them on optional reads."""

    def __init__(self) -> None:
        self.viewers: dict[str, dict[str, str]] = {}
        self.rows: dict[str, dict[str, Any]] = {}

    def capture(self, response: Any) -> None:
        if not isinstance(response, dict) or "data" not in response:
            return
        data = response["data"]
        if not isinstance(data, dict) or not (viewer := data.get("viewer")):
            return
        self.viewers[viewer["login"].lower()] = viewer
        pending: list[object] = [data]
        while pending:
            current = pending.pop()
            if isinstance(current, dict):
                if {"id", "number", "url", "state"} <= current.keys():
                    self.rows[current["id"]] = current
                pending.extend(current.values())
            elif isinstance(current, list):
                pending.extend(current)

    def response(self, args: tuple[str, ...]) -> dict[str, Any]:
        ids = [
            operand.partition("=")[2] for operand in args if operand.startswith("variables[ids][]=")
        ]
        viewer = next(iter(self.viewers.values())) if len(self.viewers) == 1 else None
        return {"data": {"viewer": viewer, "nodes": [self.rows.get(identity) for identity in ids]}}

    def child_reply(self, responses: tuple[Any, ...]) -> Callable[..., Any]:
        pending = iter(responses)

        def reply(args: tuple[str, ...], *, optional: bool = False) -> Any:
            query = " ".join(args)
            if "query IssueAsks" in query:
                return self.response(args)
            if optional:
                return {}
            response = next(pending)
            self.capture(response)
            return response

        return reply


def missing_graphql_variable(argv: list[str]) -> dict[str, Any] | None:
    if argv[1:3] != ["api", "https://api.github.com/graphql"]:
        return None
    signature = argv[6].partition("{")[0]
    fields = {operand.partition("=")[0] for operand in argv[8::2]}
    for name, type_name in re.findall(r"\$(\w+):\s*([\w\[\]!]+!)", signature):
        if not {f"variables[{name}]", f"variables[{name}][]"} & fields:
            # GitHub rejected omitted non-null variables even with a query default.
            return {
                "errors": [
                    {
                        "extensions": {
                            "value": None,
                            "problems": [
                                {"path": [], "explanation": "Expected value to not be null"}
                            ],
                        },
                        "message": f"Variable ${name} of type {type_name} was provided invalid value",
                    }
                ]
            }
    return None


class GitHubAdapterTest(TrackerTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.environ.update({"GH_HOST": "wrong-host.invalid", "GITHUB_TOKEN": "synthetic override"})
        self.refresh = tracker_refresh.TrackerRefresh(
            environ=self.environ, clock=self.clock, runner=self.runner
        )
        self.calls: list[tuple[str, ...]] = []
        self.enrichment_calls: list[tuple[str, ...]] = []
        self.fact_calls: list[tuple[str, ...]] = []
        self.text_calls: list[tuple[str, ...]] = []
        self.attempt = 0

    def read(
        self,
        source: dict[str, Any],
        *responses: Any,
        same_settings: bool = False,
        wire: Callable[[tuple[str, ...], dict[str, Any]], Any] | None = None,
        enrich: Callable[[tuple[str, ...]], Any] | None = None,
        issue_text: Callable[[tuple[str, ...]], Any] | None = None,
    ) -> tracker_refresh.Observation:
        if not same_settings:
            self.attempt += 1
        declaration = tracker_source.declaration(source)
        self.calls.clear()
        self.enrichment_calls.clear()
        self.fact_calls.clear()
        self.text_calls.clear()
        pending = iter(responses)
        asks = AskReplay()

        def replay(argv: list[str], **options: Any) -> subprocess.CompletedProcess[bytes]:
            self.assertEqual(str(self.binary), argv[0])
            self.assertNotIn("GH_HOST", options["env"])
            self.assertNotIn("GITHUB_TOKEN", options["env"])
            args = tuple(argv[1:])
            enrichment = options.get(
                "cleanup_deadline"
            ) is not None and "query StepChildren" not in " ".join(args)
            ask_query = "query IssueAsks" in " ".join(args)
            blockers_query = "query IssueBlockers" in " ".join(args)
            text_query = "query IssueText" in " ".join(args)
            facts = ask_query or blockers_query
            calls = (
                self.text_calls
                if text_query
                else self.fact_calls
                if facts
                else self.enrichment_calls
                if enrichment
                else self.calls
            )
            calls.append(args)
            missing = missing_graphql_variable(argv)
            response: Any
            if missing is not None:
                response = 1, missing, b""
            elif text_query:
                self.assertTrue(enrichment)
                response = issue_text(args) if issue_text is not None else (1, b"", b"not found")
            elif facts:
                self.assertTrue(enrichment)
                if enrich is not None:
                    response = enrich(args)
                else:
                    response = asks.response(args) if ask_query else (1, b"", b"not found")
            elif wire is not None:
                response = wire(args, options)
            elif enrichment:
                response = enrich(args) if enrich is not None else (1, b"", b"not found")
            else:
                response = next(pending)
            if not enrichment:
                asks.capture(response)
            code, output, error = response if isinstance(response, tuple) else (0, response, b"")
            options["stdout"].write(
                output if isinstance(output, bytes) else json.dumps(output).encode()
            )
            options["stderr"].write(error)
            return subprocess.CompletedProcess(argv, code)

        self.runner.side_effect = replay
        return self.settled_read(declaration)

    def settled_read(self, declaration: tracker_source.Declaration) -> tracker_refresh.Observation:
        def observe() -> tracker_refresh.Observation:
            return self.snapshot(str(self.attempt), sources=(declaration,))[0]

        observed = self.result(observe)
        stop = time.monotonic() + 3
        while observed.data is not None:
            with self.refresh._lock:
                idle = declaration.key not in self.refresh._active
            if idle:
                return observe()
            self.assertLess(time.monotonic(), stop, "GitHub text worker did not finish")
            time.sleep(0.005)
        return observed

    def measured(self, observation: tracker_refresh.Observation) -> tracker_refresh.TrackerData:
        self.assertIsNone(observation.reason)
        self.assertIsNotNone(observation.observed_at)
        assert observation.data is not None
        return observation.data

    def abstains(self, expected: str, observation: tracker_refresh.Observation) -> None:
        self.assertEqual(expected, observation.reason)
        self.assertIsNone(observation.data)
        self.assertIsNone(observation.observed_at)

    def work_map_payload(self, data: model.TrackerData) -> dict[str, Any]:
        return publish._project(
            model.PlanModel(data.goals, (), (), (), (), data.lanes, (), (), None), {}
        )

    def item_with_text(self, body: str) -> dict[str, Any]:
        row = issue(3)
        read = self.read(
            MILESTONE,
            MILESTONE_INFO,
            milestone_page(row),
            issue_text=lambda _: {"data": {"nodes": [{**row, "body": body}]}},
        )
        (item,) = self.work_map_payload(self.measured(read))["lanes"]
        self.assertTrue(all(" body " not in " ".join(args) for args in self.calls))
        return item  # type: ignore[no-any-return]

    def test_a_reader_sees_two_of_three_github_tasks_under_done_when(self) -> None:
        item = self.item_with_text(
            "---\ntitle: Template instructions\n---\n"
            "<!-- Tell us what happened\n- [x] hidden task -->\n"
            "![Template screenshot](https://example.org/image.png)\n"
            "<details>\n<summary>Template help</summary>\nDescribe the problem here.\n</details>\n"
            "## Description\n_No response_\n\n"
            "A new map covers the whole estuary.\nIt shows the ferry stops.\n\n"
            "### Notes\n- [x] Ignore this list\n"
            "## dOnE WhEn the map is ready\n### Field work\n"
            "- [x] Survey the flats\n  Start at the north end.\n\n"
            "- [ ] Print the map\n- [x] Label ferry stops\n"
            "## Other work\n- [x] Also ignore this list"
        )
        self.assertEqual(
            "A new map covers the whole estuary. It shows the ferry stops.", item["summary"]
        )
        self.assertEqual(
            [
                {"text": "Survey the flats", "checked": True},
                {"text": "Print the map", "checked": False},
                {"text": "Label ferry stops", "checked": True},
            ],
            item["checklist"],
        )

    def test_a_reader_gets_the_first_actual_task_list_when_there_is_no_done_when(self) -> None:
        item = self.item_with_text(
            "Template title\n==============\n\n"
            "```md\n- [x] Code example\n```\n"
            "- A note from the template\n  More boilerplate in the same list item.\n\n"
            "Build a paper globe.\n\n"
            "* [x] Different syntax\n+ [ ] Also different\n- [X] Uppercase\n"
            "- [x] Cut the globe\n- [ ] Hang the globe\n\n"
            "* A different loose list\n\n- [x] A later list"
        )
        self.assertEqual("Build a paper globe.", item["summary"])
        self.assertEqual(
            [
                {"text": "Cut the globe", "checked": True},
                {"text": "Hang the globe", "checked": False},
            ],
            item["checklist"],
        )
        self.assertEqual(
            [{"text": "First task", "checked": True}],
            self.item_with_text("- [x] First task\n\n```\nexample\n```\n\n- [ ] Later task")[
                "checklist"
            ],
        )

    def test_a_reader_gets_prose_and_tasks_between_dividers_or_after_metadata(self) -> None:
        prose = "Fix the login timeout.\n\n## Done when\n- [x] Retry once\n- [ ] Add test"
        for start in (
            "---\n\n",
            "<!-- Template banner -->\n---\n\n",
            "\ufeff---\ntitle: Template directions\nowner: Example team\n---\n\n",
            "---\ntitle: Template directions\nowner: Example team\n...\n\n",
        ):
            with self.subTest(start=start):
                item = self.item_with_text(start + prose + "\n\n---\n*Filed via template*")
                self.assertEqual("Fix the login timeout.", item["summary"])
                self.assertEqual(
                    [
                        {"text": "Retry once", "checked": True},
                        {"text": "Add test", "checked": False},
                    ],
                    item["checklist"],
                )

    def test_a_reader_gets_the_paragraph_after_the_whole_setext_heading(self) -> None:
        item = self.item_with_text(
            "Deployment complete\n(archived target)\n=================\n\n"
            "Deployment is still blocked.\nThe staging report is pending."
        )
        self.assertEqual(
            "Deployment is still blocked. The staging report is pending.", item["summary"]
        )

    def test_a_reader_keeps_literal_comment_markers_in_code_and_the_following_tasks(self) -> None:
        tasks = "\n\n## Done when\n- [x] Task 1\n- [ ] Task 2"
        summary = "Strip `<!--` through `-->` comments before parsing."
        for start, expected in (
            (summary, summary),
            ("Fix parser.\n\n```html\n<!-- Unclosed example\n```", "Fix parser."),
            ("Handle `<!--` comments in templates.", "Handle `<!--` comments in templates."),
        ):
            with self.subTest(start=start):
                item = self.item_with_text(start + tasks)
                self.assertEqual(expected, item["summary"])
                self.assertEqual(
                    [{"text": "Task 1", "checked": True}, {"text": "Task 2", "checked": False}],
                    item["checklist"],
                )
        item = self.item_with_text("Summary.\n\n- [x] Keep `<!--`\n- [ ] Check the next row")
        self.assertEqual(
            [
                {"text": "Keep `<!--`", "checked": True},
                {"text": "Check the next row", "checked": False},
            ],
            item["checklist"],
        )

    def test_a_reader_gets_prose_after_tables_and_disclosures_and_keeps_bracketed_tags(
        self,
    ) -> None:
        for body, expected in (
            (
                "|Key|Value|\n|---|---|\n|Env|Prod|\n\nReal summary after table.",
                "Real summary after table.",
            ),
            (
                "[API] [v2]: Fix crash on empty response.",
                "[API] [v2]: Fix crash on empty response.",
            ),
            (
                (
                    "<details>\n<summary>Outer</summary>\n<details><summary>Inner</summary>inner</details>"
                    "\nStill inside outer!\n</details>\n\nReal summary."
                ),
                "Real summary.",
            ),
        ):
            with self.subTest(body=body):
                self.assertEqual(expected, self.item_with_text(body)["summary"])

    def test_a_reader_counts_every_nested_checkbox_in_the_selected_list(self) -> None:
        for nested in ("  * Check GitHub", "  + Check Linear", "  1. Check deployment"):
            with self.subTest(nested=nested):
                item = self.item_with_text(
                    f"## Done when\n- [x] Verify API\n{nested}\n- [ ] Verify UI"
                )
                self.assertEqual(
                    [
                        {"text": "Verify API", "checked": True},
                        {"text": "Verify UI", "checked": False},
                    ],
                    item["checklist"],
                )
        item = self.item_with_text(
            "## Done when\n- [x] Parent 1\n  - [x] Two-space sub\n    - [ ] Four-space sub\n"
            "    ```md\n    - [x] Example only\n    ```\n- [ ] Parent 2"
        )
        self.assertEqual(
            [
                {"text": "Parent 1", "checked": True},
                {"text": "Two-space sub", "checked": True},
                {"text": "Four-space sub", "checked": False},
                {"text": "Parent 2", "checked": False},
            ],
            item["checklist"],
        )

    def test_a_reader_counts_only_visible_checklist_rows_before_the_cap(self) -> None:
        blank = "- [ ] \u200b\n"
        tasks = "".join(f"- [x] Task {i}\n" for i in range(20))
        capped = self.item_with_text("Summary.\n\n" + tasks + blank)
        self.assertEqual("Summary.", capped["summary"])
        self.assertEqual(20, len(capped["checklist"]))
        for length in (1, 20):
            with self.subTest(length=length):
                item = self.item_with_text(blank * length + "- [ ] Real task")
                self.assertIsNone(item["summary"])
                self.assertEqual([{"text": "Real task", "checked": False}], item["checklist"])

    def test_a_reader_gets_wrapped_quotes_and_checklists_outside_code(self) -> None:
        tasks = "\n\n## Done when\n- [x] Parser\n- [ ] Tests"
        for body, expected in (
            (
                'Owner ruling: "Publish the first paragraph\nas the summary."' + tasks,
                'Owner ruling: "Publish the first paragraph as the summary."',
            ),
            (
                "Fix the deploy script." + tasks + '\n\n```bash\nMSG="line one\nline two"\n```',
                "Fix the deploy script.",
            ),
        ):
            with self.subTest(body=body):
                item = self.item_with_text(body)
                self.assertEqual(expected, item["summary"])
                self.assertEqual(
                    [{"text": "Parser", "checked": True}, {"text": "Tests", "checked": False}],
                    item["checklist"],
                )

    def test_a_reader_gets_no_fields_when_a_multiline_value_is_withheld(self) -> None:
        for cue in ("password:", "FIXTURE="):
            with self.subTest(cue=cue):
                item = self.item_with_text(
                    f'{cue} "invented first fragment\ninvented second fragment."\n\n'
                    "- [x] Follow-up task"
                )
                self.assertNotIn("summary", item)
                self.assertNotIn("checklist", item)
                self.assertNotIn("invented", json.dumps(item))
        empty = self.item_with_text("")
        self.assertIsNone(empty["summary"])
        self.assertNotIn("checklist", empty)

    def test_a_reader_keeps_words_separated_by_tabs_before_links_are_masked(self) -> None:
        item = self.item_with_text(
            "See\thttps://example.org/private/path here.\n\n"
            "- [ ] Check\thttps://example.net/private/path again."
        )
        self.assertEqual("See example.org here.", item["summary"])
        self.assertEqual(
            [{"text": "Check example.net again.", "checked": False}], item["checklist"]
        )

    def test_a_reader_gets_hostnames_and_redacted_credentials_in_issue_text(self) -> None:
        fake = "ghp_" + "0123456789abcdefghij" * 2
        item = self.item_with_text(
            f"See [the map](https://example.org/private?key=hidden) with {fake}.\n\n"
            f"- [ ] Check https://example.net/private/receipt and {fake}"
        )
        self.assertEqual(
            f"See [the map] (example.org) with ghp_{patterns.SECRET_MARKER}.", item["summary"]
        )
        self.assertEqual(
            [{"text": f"Check example.net and ghp_{patterns.SECRET_MARKER}", "checked": False}],
            item["checklist"],
        )

    def test_a_reader_gets_rtl_words_without_direction_overrides_or_controls(self) -> None:
        item = self.item_with_text(
            "A\u202e\u2067\x07\x85\tB שלום.\n\n- [x] F\u2069\x7f\u202aIRST שלום"
        )
        self.assertEqual("A B שלום.", item["summary"])
        self.assertEqual([{"text": "FIRST שלום", "checked": True}], item["checklist"])

    def test_a_reader_sees_an_ellipsis_when_the_summary_hits_its_cap(self) -> None:
        item = self.item_with_text("S" * 281 + "\n\n- [x] Sized normally")
        self.assertEqual("S" * 279 + "…", item["summary"])
        self.assertEqual("S" * 280, self.item_with_text("S" * 280)["summary"])

    def test_a_reader_sees_an_ellipsis_when_a_checklist_line_hits_its_cap(self) -> None:
        item = self.item_with_text(
            "Short paragraph.\n\n- [x] " + "T" * 201 + "\n- [ ] " + "U" * 200
        )
        self.assertEqual(
            [{"text": "T" * 199 + "…", "checked": True}, {"text": "U" * 200, "checked": False}],
            item["checklist"],
        )

    def test_a_reader_sees_the_checklist_limit_without_a_partial_total(self) -> None:
        tasks = "\n".join(f"- [x] Map fixture {i}" for i in range(20))
        self.assertEqual(20, len(self.item_with_text(tasks)["checklist"]))
        item = self.item_with_text("S" * 300 + "\n\n" + tasks + "\n- [ ] Map another fixture")
        self.assertNotIn("checklist", item)
        self.assertLessEqual(len(item["summary"]), 280)
        self.assertTrue(item["summary"].endswith("… Checklist exceeds 20 lines."))
        without_prose = self.item_with_text(tasks + "\n- [ ] Map another fixture")
        self.assertEqual("Checklist exceeds 20 lines.", without_prose["summary"])
        self.assertNotIn("checklist", without_prose)

    def test_a_reader_can_distinguish_an_unread_body_from_one_with_no_checklist(self) -> None:
        row = issue(3)
        missing = self.measured(self.read(MILESTONE, MILESTONE_INFO, milestone_page(row)))
        (unread,) = self.work_map_payload(missing)["lanes"]
        measured = self.item_with_text("<!-- Nothing filled in yet. -->")
        self.assertEqual(unread["id"], measured["id"])
        self.assertNotIn("summary", unread)
        self.assertIsNone(measured["summary"])
        for item in (unread, measured, self.item_with_text("Just some prose.")):
            self.assertNotIn("checklist", item)

    def test_a_reader_can_disable_github_issue_text_without_losing_items(self) -> None:
        row = issue(3)
        data = self.measured(
            self.read({**MILESTONE, "issue_text": False}, MILESTONE_INFO, milestone_page(row))
        )
        (item,) = self.work_map_payload(data)["lanes"]
        self.assertEqual([], self.text_calls)
        self.assertNotIn("summary", item)
        self.assertNotIn("checklist", item)
        self.assertEqual(self.item_with_text("Prose.")["id"], item["id"])

    def test_a_reader_keeps_every_item_when_a_later_github_body_batch_fails(self) -> None:
        rows = [issue(i) for i in range(1, 22)]
        expected = {row["id"]: row for row in rows}

        for command_failure in (False, True):
            with self.subTest(command_failure=command_failure):

                def reply(args: tuple[str, ...], command_failure: bool = command_failure) -> Any:
                    nodes = [
                        {
                            **expected[arg.partition("=")[2]],
                            "body": "Normal paragraph.\n\n- [x] Normal task",
                        }
                        for arg in args
                        if arg.startswith("variables[ids][]=")
                    ]
                    if len(nodes) == 1:
                        if command_failure:
                            return 1, b"", b""
                        nodes[0]["body"] = "B" * tracker_cli.STDOUT_LIMIT
                    return {"data": {"nodes": nodes}}

                first = self.measured(
                    self.read(MILESTONE, MILESTONE_INFO, milestone_page(*rows), issue_text=reply)
                )
                capped = self.work_map_payload(first)["lanes"]
                self.assertEqual(2, len(self.text_calls))
                self.assertEqual(21, len(capped))
                for item in capped[:20]:
                    self.assertEqual("Normal paragraph.", item.pop("summary"))
                    self.assertEqual(
                        [{"text": "Normal task", "checked": True}], item.pop("checklist")
                    )
                self.assertNotIn("summary", capped[20])
                self.assertNotIn("checklist", capped[20])
                no_text = self.measured(self.read(MILESTONE, MILESTONE_INFO, milestone_page(*rows)))
                self.assertEqual(capped, self.work_map_payload(no_text)["lanes"])

    def test_a_reader_never_sees_text_returned_for_the_wrong_github_issue(self) -> None:
        original = issue(3)
        for row in (
            {**original, "id": issue(4)["id"]},
            {**issue(3, repo="paper-kite/other"), "id": original["id"]},
            {**issue(4), "id": original["id"]},
            {**original, "updatedAt": "2026-12-06T08:00:00Z"},
        ):
            with self.subTest(row=row):

                def reply(_: tuple[str, ...], row: dict[str, Any] = row) -> object:
                    return {"data": {"nodes": [{**row, "body": "Wrong text."}]}}

                data = self.measured(
                    self.read(
                        MILESTONE,
                        MILESTONE_INFO,
                        milestone_page(original),
                        issue_text=reply,
                    )
                )
                (item,) = self.work_map_payload(data)["lanes"]
                self.assertEqual(original["url"], item["link"])
                self.assertNotIn("summary", item)
                self.assertNotIn("checklist", item)

    def test_a_reader_can_enable_or_disable_issue_text_for_a_github_project(self) -> None:
        row = issue(3)
        enabled_id = None
        for enabled in (True, False):
            with self.subTest(enabled=enabled):
                data = self.measured(
                    self.read(
                        {**PROJECT, "issue_text": enabled},
                        project_fields(STATUS_FIELD),
                        project_page(project_item(row)),
                        issue_text=lambda _: {
                            "data": {
                                "nodes": [{**row, "body": "Project issue.\n\n- [ ] Verify it"}]
                            }
                        },
                    )
                )
                (item,) = self.work_map_payload(data)["lanes"]
                self.assertEqual(row["url"], item["link"])
                self.assertEqual(int(enabled), len(self.text_calls))
                if enabled:
                    enabled_id = item["id"]
                    self.assertEqual("Project issue.", item["summary"])
                    self.assertEqual([{"text": "Verify it", "checked": False}], item["checklist"])
                else:
                    self.assertEqual(enabled_id, item["id"])
                    self.assertNotIn("summary", item)
                    self.assertNotIn("checklist", item)

    def test_a_reader_sees_both_github_blockers_and_can_derive_three_reverse_edges(self) -> None:
        rows = [issue(number) for number in range(1, 7)]
        by_number = {3: (1, 2), 4: (3,), 5: (3,), 6: (3,)}

        def enrich(args: tuple[str, ...]) -> Any:
            self.assertEqual(
                ("api", "https://api.github.com/graphql", "--hostname", "github.com"), args[:4]
            )
            self.assertIn("blockedBy(first: 20)", args[5])
            self.assertNotIn("blocking(", args[5])
            return {
                "data": {
                    "nodes": [
                        {
                            **row,
                            "blockedBy": connection(
                                *(
                                    {
                                        **rows[number - 1],
                                        "repository": {"nameWithOwner": "paper-kite/atlas"},
                                    }
                                    for number in by_number.get(row["number"], ())
                                )
                            ),
                        }
                        for row in rows
                    ]
                }
            }

        payload = self.work_map_payload(
            self.measured(
                self.read(MILESTONE, MILESTONE_INFO, milestone_page(*rows), enrich=enrich)
            )
        )
        lanes = payload["lanes"]
        a, b, c, *_ = [row["id"] for row in lanes]
        self.assertEqual([[], [], [a, b], [c], [c], [c]], [row.get("waitsOn") for row in lanes])
        self.assertTrue(all("unblocks" not in row for row in lanes))

    def test_a_reader_sees_outside_github_blockers_as_words_with_a_bounded_list(self) -> None:
        row = issue(1)
        peer = issue(2)
        blockers = [
            {
                **issue(number, repo="other-harbor/signal"),
                "repository": {"nameWithOwner": "Other-Harbor/Signal", "visibility": "PUBLIC"},
            }
            for number in range(1, 22)
        ]

        def enrich(_: tuple[str, ...]) -> Any:
            return {
                "data": {
                    "nodes": [
                        {**row, "blockedBy": connection(*blockers[:20], total=21)},
                        {**peer, "blockedBy": connection()},
                    ]
                }
            }

        data = self.measured(
            self.read(MILESTONE, MILESTONE_INFO, milestone_page(row, peer), enrich=enrich)
        )
        lane, _ = self.work_map_payload(data)["lanes"]
        self.assertEqual(
            [f"other-harbor/signal#{n}" for n in range(1, 21)],
            lane.get("waitsOn"),
        )
        self.assertEqual(1, lane.get("waitsOnOmitted"))
        masked, _ = publish._lanes(data.lanes, {}, marked=lambda scope: scope == "other-harbor")
        self.assertNotIn("waitsOn", masked)
        self.assertNotIn("other-harbor", json.dumps(masked))

    def test_a_reader_sees_only_public_unprotected_outside_github_references(self) -> None:
        first = issue(1)
        second = issue(9, repo="other-harbor/signal")
        for visibility, on_map, protected, expected in (
            ("PUBLIC", False, False, ["other-harbor/signal#9"]),
            ("PUBLIC", False, True, None),
            ("PRIVATE", False, False, None),
            ("INTERNAL", False, False, None),
            (None, False, False, None),
            ("FUTURE", False, False, None),
            ("PRIVATE", True, False, "on map"),
            (None, True, False, "on map"),
        ):
            with self.subTest(visibility=visibility, on_map=on_map, protected=protected):
                peer = issue(9) if on_map else second
                repo = "paper-kite/atlas" if on_map else "other-harbor/signal"
                published = (first, peer) if on_map else (first,)
                blocker = {
                    **peer,
                    "repository": {
                        "nameWithOwner": repo,
                        "visibility": visibility,
                    },
                }
                reply = {
                    "data": {
                        "nodes": [
                            {**first, "blockedBy": connection(blocker)},
                            *([{**peer, "blockedBy": connection()}] if on_map else []),
                        ]
                    }
                }

                def enrich(_: tuple[str, ...], answer: Any = reply) -> Any:
                    return answer

                data = self.measured(
                    self.read(
                        MILESTONE,
                        MILESTONE_INFO,
                        milestone_page(*published),
                        enrich=enrich,
                    )
                )

                def marked(name: str, enabled: bool = protected) -> bool:
                    return enabled and name == "other-harbor"

                lanes = publish._lanes(data.lanes, {}, marked=marked)
                wanted = [lanes[1]["id"]] if expected == "on map" else expected
                self.assertEqual(wanted, lanes[0].get("waitsOn"))
                self.assertNotIn("waitsOnOmitted", lanes[0])
                self.assertIn("visibility", self.fact_calls[0][5])

    def test_a_reader_gets_github_dependency_cycles_without_self_edges(self) -> None:
        first, second = issue(1), issue(2)
        for blocked_by, valid in (
            (dependency(first), False),
            (dependency(dict(first, id="I_wrong_self_id")), False),
            (dependency(dict(second, id=first["id"])), False),
            (
                dependency(dict(first, url="https://wrong-host.invalid/paper-kite/atlas/issues/1")),
                False,
            ),
            (dependency(second), True),
        ):
            with self.subTest(blocker=blocked_by["id"], url=blocked_by["url"]):
                lanes = self.dependency_lanes(first, second, blocked_by, self_edge=not valid)
                self.assertEqual([lanes[1]["id"]] if valid else None, lanes[0].get("waitsOn"))
                self.assertEqual([lanes[0]["id"]], lanes[1].get("waitsOn"))
                self.assertNotIn("waitsOnOmitted", lanes[0])

    def test_a_reader_gets_no_github_list_when_blocker_id_or_address_disagrees(self) -> None:
        first, second = issue(1), issue(2)
        for broken in (
            dependency(second, "unrelated/atlas"),
            dependency(dict(second, url=first["url"])),
            dependency(dict(second, url="https://wrong-host.invalid/paper-kite/atlas/issues/2")),
            dependency(dict(second, id="I_wrong_node")),
            dependency(issue(5, repo="other/signal"), "other/signal") | {"id": second["id"]},
        ):
            with self.subTest(blocker=broken):
                lane, _ = self.dependency_lanes(first, second, broken)
                self.assertNotIn("waitsOn", lane)
                self.assertNotIn("waitsOnOmitted", lane)

    def dependency_lanes(
        self,
        first: dict[str, Any],
        second: dict[str, Any],
        blocked_by: dict[str, Any],
        *,
        self_edge: bool = False,
    ) -> list[dict[str, Any]]:
        def enrich(_: tuple[str, ...]) -> Any:
            return {
                "data": {
                    "nodes": [
                        {**first, "blockedBy": connection(blocked_by)},
                        {**second, "blockedBy": connection(dependency(first))},
                    ]
                }
            }

        data = self.measured(
            self.read(MILESTONE, MILESTONE_INFO, milestone_page(first, second), enrich=enrich)
        )
        if self_edge:
            self.assertIsNone(data.lanes[0].blockers)
        lanes: list[dict[str, Any]] = self.work_map_payload(data)["lanes"]
        return lanes

    def test_a_reader_keeps_github_asks_when_step_prose_runs_out_of_budget(self) -> None:
        for parent, count, step_count, digest in (
            (False, 30, 29, "27a85821ee36521c135778c252da53304a6e92ece502b89006d8f5669a154c4b"),
            (True, 16, 16, "2666c69287451707fbcfcd41cb3d690c813064429c49bbb65aa8b5536c6b0dd3"),
        ):
            with self.subTest(parent=parent):
                self.assert_asks_and_steps_fit_before_prose(parent, count, step_count, digest)

    def assert_asks_and_steps_fit_before_prose(
        self, parent: bool, count: int, step_count: int, digest: str
    ) -> None:
        rows = [
            {**ask_issue(labels=(ASK_LABEL,) if index == 0 else ()), **issue(number)}
            for index, number in enumerate(
                range(130 if parent else 1, (130 if parent else 1) + count)
            )
        ]
        children = (
            {
                branch["id"]: child
                for branch, child in zip((issue(i) for i in range(30, 46)), rows, strict=False)
            }
            if parent
            else {}
        )
        by_id = {row["id"]: row for row in rows}
        placed = [
            project_item(
                dict(
                    row,
                    milestone={
                        "number": min(index, 29),
                        "title": f"Step {min(index, 29)}",
                        "dueOn": None,
                        "url": f"https://github.com/paper-kite/atlas/milestone/{min(index, 29)}",
                    },
                )
            )
            for index, row in enumerate(rows, 1)
        ]
        primary_pages = {
            "ProjectFields": project_fields(STATUS_FIELD),
            "ProjectIssues": project_page(*(project_item(row) for row in rows)),
            "ProjectPlacement": project_page(*placed),
            "SubIssues": parent_page(
                *(dict(issue(i), subIssues={"totalCount": 1}) for i in range(30, 46))
            ),
        }
        operations: list[str] = []

        def respond(args: tuple[str, ...], _options: dict[str, Any] | None = None) -> Any:
            match = re.search(r"query (\w+)\(", " ".join(args))
            operation = match.group(1) if match else "MilestoneDescription"
            operations.append(operation)
            ids = [
                arg.partition("=")[2]
                for arg in args
                if arg.startswith(("variables[id]=", "variables[ids][]="))
            ]
            if operation in primary_pages:
                return primary_pages[operation]
            if operation == "StepChildren":
                return {"data": {"node": {"id": ids[0], "subIssues": connection(children[ids[0]])}}}
            if operation == "IssueAsks":
                return with_viewer({"data": {"nodes": [by_id[identity] for identity in ids]}})
            if operation == "IssueBlockers":
                return {
                    "data": {
                        "nodes": [dict(by_id[identity], blockedBy=connection()) for identity in ids]
                    }
                }
            if operation == "IssueCompletion":
                native = next(row for row in range(30, 46) if issue(row)["id"] == ids[0])
                return {"data": {"node": dict(issue(native), body="Done when: Reviewed.")}}
            number = int(args[-1].rsplit("/", 1)[1])
            return {
                "number": number,
                "html_url": f"https://github.com/paper-kite/atlas/milestone/{number}",
                "description": "Done when: Reviewed.",
            }

        data = self.measured(
            self.read(
                {**(PARENT if parent else PROJECT), "ask_labels": [ASK_LABEL]},
                wire=respond,
                enrich=respond,
            )
        )
        payload = self.work_map_payload(data)
        ids = [lane["id"] for lane in payload["lanes"]]
        self.assertEqual(count, len(ids))
        self.assertEqual(digest, sha256("\n".join(ids).encode()).hexdigest())
        self.assertEqual(
            list(range(1, step_count + 1)), [step["n"] for step in payload["goals"][0]["steps"]]
        )
        self.assertEqual(
            ids, [item for step in payload["goals"][0]["steps"] for item in step["items"]]
        )
        self.assertEqual({ids[0]}, ask_lanes(data))
        self.assertTrue(all(lane.get("waitsOn") == [] for lane in payload["lanes"]))
        prose = "IssueCompletion" if parent else "MilestoneDescription"
        self.assertEqual(32, len(operations))
        self.assertLess(operations.index("IssueAsks"), operations.index("IssueBlockers"))
        self.assertLess(operations.index("IssueBlockers"), operations.index(prose))

    def test_a_reader_gets_github_facts_from_two_verified_batches(self) -> None:
        for glitch in (
            "none",
            "ask ID",
            "ask coordinate",
            "viewer",
            "closed",
            "unknown state",
            "blocker ID",
            "blocker coordinate",
        ):
            with self.subTest(glitch=glitch):
                self.assert_github_facts_across_batches(glitch)

    def assert_github_facts_across_batches(self, glitch: str) -> None:
        rows = [
            {**ask_issue(labels=(ASK_LABEL,) if number == 21 else ()), **issue(number)}
            for number in range(1, 22)
        ]
        by_id = {row["id"]: row for row in rows}
        batches: list[tuple[str, int]] = []
        change = {
            "ID": {"id": "I_a_different_issue"},
            "coordinate": {"number": 22, "url": issue(22)["url"]},
            "closed": {"state": "CLOSED"},
            "unknown state": {"state": "INDETERMINATE"},
        }

        def enrich(args: tuple[str, ...]) -> Any:
            ids = [arg.partition("=")[2] for arg in args if arg.startswith("variables[ids][]=")]
            asks = "query IssueAsks" in args[5]
            operation = "ask" if asks else "blocker"
            batches.append((operation, len(ids)))
            reply = [dict(by_id[identity]) for identity in ids]
            last = ids == [rows[-1]["id"]]
            if last and (
                glitch.startswith(operation + " ")
                or (asks and glitch in ("closed", "unknown state"))
            ):
                reply[0].update(change[glitch.removeprefix(operation + " ")])
            if asks:
                login = "other-cartographer" if last and glitch == "viewer" else VIEWER
                return with_viewer({"data": {"nodes": reply}}, login)
            for row in reply:
                row["blockedBy"] = connection(dependency(rows[0])) if last else connection()
            return {"data": {"nodes": reply}}

        config = {**MILESTONE, "ask_labels": [ASK_LABEL]}
        data = self.measured(
            self.read(config, MILESTONE_INFO, milestone_page(*rows), enrich=enrich)
        )
        self.assertEqual([("ask", 20), ("ask", 1), ("blocker", 20), ("blocker", 1)], batches)
        payload = self.work_map_payload(data)
        lane_ids = [lane["id"] for lane in payload["lanes"]]
        self.assertEqual(
            [f"github-issue-{sha256(row['id'].encode()).hexdigest()[:32]}" for row in rows],
            lane_ids,
        )
        reads = {0: publish._FreshTrackerRead(data, 0, 30_000)}
        freshest = publish._freshest_goals(reads)
        decisions = publish._tracker_asks(
            (tracker_source.declaration(config),),
            reads,
            freshest,
            publish._current_item_copies(reads, freshest),
            [{"label": "GitHub milestone"}],
            data.lanes,
        )
        if glitch in ("ask ID", "ask coordinate", "viewer", "unknown state"):
            self.assertFalse(decisions.complete)
        else:
            self.assertTrue(decisions.complete)
            asks = publish._tracker_ask_rows(
                decisions.issues, data.lanes, decisions.link_host, None
            )
            self.assertEqual(
                [] if glitch == "closed" else [lane_ids[-1]], [row["itemId"] for row in asks]
            )
        self.assertTrue(all(lane.get("waitsOn") == [] for lane in payload["lanes"][:-1]))
        self.assertEqual(
            None if glitch.startswith("blocker ") else [lane_ids[0]],
            payload["lanes"][-1].get("waitsOn"),
        )

    def test_a_reader_gets_no_github_list_for_invalid_blocker_numbers_totals_or_duplicates(
        self,
    ) -> None:
        first = issue(25)
        other = dependency(issue(2))
        for name, edges, total in (
            ("boolean number", [dict(dependency(issue(1)), number=True)], 1),
            ("zero number", [dict(other, number=0, url=issue(0)["url"])], 1),
            ("overlarge number", [dependency(issue(2**31))], 1),
            ("boolean total", [other], True),
            ("negative total", [], -1),
            ("overlarge total", [dependency(issue(i)) for i in range(2, 22)], 2**31),
            ("duplicate node", [other, other], 2),
            ("duplicate coordinate", [other, dict(other, id="I_distinct_node")], 2),
            ("duplicate ID", [other, dict(dependency(issue(3)), id=other["id"])], 2),
        ):
            with self.subTest(name=name):

                def enrich(
                    _: tuple[str, ...],
                    nodes: list[dict[str, Any]] = edges,
                    count: int = total,
                ) -> Any:
                    return {
                        "data": {"nodes": [dict(first, blockedBy=connection(*nodes, total=count))]}
                    }

                data = self.measured(
                    self.read(
                        MILESTONE,
                        MILESTONE_INFO,
                        milestone_page(first),
                        enrich=enrich,
                    )
                )
                (lane,) = self.work_map_payload(data)["lanes"]
                self.assertNotIn("waitsOn", lane)
                self.assertNotIn("waitsOnOmitted", lane)

    def test_a_reader_can_distinguish_unread_github_blockers_from_no_blockers(self) -> None:
        first, second = issue(1), issue(2)
        primary = milestone_page(first, second)
        baseline = self.work_map_payload(
            self.measured(self.read(MILESTONE, MILESTONE_INFO, primary))
        )
        good = {**first, "blockedBy": connection()}
        bad = {**second, "blockedBy": connection(total=1)}
        for label, response, measured in (
            ("missing row", {"data": {"nodes": [good]}}, False),
            ("partial connection", {"data": {"nodes": [good, bad]}}, True),
            (
                "GraphQL errors",
                {"data": {"nodes": [good, bad]}, "errors": [{"type": "FORBIDDEN"}]},
                False,
            ),
            ("command failure", (1, b"", b"forbidden"), False),
            ("byte cap", {"large": "x" * 262_144}, False),
        ):
            with self.subTest(label=label):

                def enrich(_: tuple[str, ...], answer: Any = response) -> Any:
                    return answer

                lanes = self.work_map_payload(
                    self.measured(
                        self.read(
                            MILESTONE,
                            MILESTONE_INFO,
                            primary,
                            enrich=enrich,
                        )
                    )
                )["lanes"]
                self.assertEqual(
                    [row["id"] for row in baseline["lanes"]], [row["id"] for row in lanes]
                )
                self.assertNotIn("waitsOn", lanes[1])
                if measured:
                    self.assertEqual([], lanes[0].get("waitsOn"))
                else:
                    self.assertNotIn("waitsOn", lanes[0])

    def test_a_reader_keeps_github_items_when_optional_ask_labels_exceed_the_budget(self) -> None:
        candidate = ask_issue()
        primary = milestone_page(issue(21, title=candidate["title"]))
        data = self.measured(
            self.read(
                {**MILESTONE, "ask_labels": [ASK_LABEL]},
                MILESTONE_INFO,
                primary,
                enrich=lambda _: {"large": "x" * 262_144},
            )
        )
        payload = self.work_map_payload(data)
        self.assertEqual(1, len(payload["lanes"]))
        self.assertIsNone(payload["trackerAsks"])
        self.assertIn("query IssueAsks", self.fact_calls[0][5])
        self.assertIsNone(data.ask_read)
        for args in self.calls:
            self.assertNotIn("labels(", " ".join(args))
            self.assertNotIn("blockedBy(", " ".join(args))

    def work_map_project(self) -> dict[str, Any]:
        return json.loads((REPLAY / "work-map-project.json").read_bytes())  # type: ignore[no-any-return]

    def read_project_replay(
        self,
        fixture: dict[str, Any],
        alter_placement: Callable[[dict[str, Any]], None] | None = None,
    ) -> model.TrackerData:
        primary = json.loads(json.dumps(fixture["items"]))
        placement = json.loads(json.dumps(fixture["items"]))
        details = {}
        for row in primary["data"]["node"]["items"]["nodes"]:
            row["content"].pop("milestone", None)
        for row in placement["data"]["node"]["items"]["nodes"]:
            milestone = row["content"].get("milestone")
            if milestone is not None:
                description = milestone.pop("description", None)
                url = milestone.get("url", "")
                if url.startswith("https://github.com/"):
                    endpoint = url.replace(
                        "https://github.com/", "https://api.github.com/repos/", 1
                    )
                    details[endpoint.replace("/milestone/", "/milestones/")] = {
                        "number": milestone["number"],
                        "html_url": url,
                        "description": description,
                    }

        if alter_placement is not None:
            alter_placement(placement["data"]["node"]["items"])

        def enrich(args: tuple[str, ...]) -> Any:
            if "query ProjectPlacement" in " ".join(args):
                return placement
            return details.get(args[-1], (1, b"", b"not found"))

        return self.measured(
            self.read({**PROJECT, "owner": "example"}, fixture["project"], primary, enrich=enrich)
        )

    def test_a_reader_keeps_base_github_items_when_optional_fields_are_large_or_forbidden(
        self,
    ) -> None:
        identifiers = [
            "github-issue-64fd16b81d5fbdb662aa1518972ea934",
            "github-issue-8697ed1f535cf60ca1569c520ae5d19d",
            "github-issue-51865bb31965c1143f6dd5ceb6c467e8",
            "github-issue-e58c197180b03fbbaeafaba2baa6ec63",
            "github-issue-6902d8d06970aeb3d50696518ad404df",
        ]
        large = "D" * 60_000
        for mode in ("oversized milestones", "forbidden placement", "oversized leaf bodies"):
            with self.subTest(mode=mode):
                seen: list[int] = []

                def provider(
                    args: tuple[str, ...],
                    _: dict[str, Any],
                    mode: str = mode,
                    seen: list[int] = seen,
                ) -> Any:
                    return optional_field_replay(args, mode, seen, large)

                parent = mode == "oversized leaf bodies"
                payload = self.work_map_payload(
                    self.measured(self.read(PARENT if parent else PROJECT, wire=provider))
                )
                count = 1 if mode == "forbidden placement" else 5
                self.assertEqual(identifiers[:count], [lane["id"] for lane in payload["lanes"]])
                self.assertEqual([1307 if parent else (485 if count == 1 else 1661)], seen)
                steps = payload["goals"][0]["steps"]
                if mode == "oversized milestones":
                    self.assertEqual(
                        [(2, None, identifiers)],
                        [(step["n"], step["doneWhen"], step["items"]) for step in steps],
                    )
                else:
                    self.assertEqual([], steps)
                if parent:
                    self.assertEqual([], self.enrichment_calls)

    def test_a_reader_gets_safe_completion_text_without_losing_tracker_steps(self) -> None:
        cases = (
            (
                '[Guide](./private/guide.md "A title\nDone when: CANARY_LINK_TITLE.\nMore words.")',
                "[Guide]",
            ),
            ('password="CANARY. Quoted remainder" ready. Next sentence.', "redacted"),
            ('Done when: password="CANARY\nquoted remainder" ready.', None),
            ('Done when: password="CANARY\n' + "Q" * 600 + '" ready.', None),
            ("Done when: Unsafe \x1b control", None),
            ("Done when: Unsafe \x1f control", None),
            ("Unsafe \x80 control. Next sentence.", None),
            ("Done when: Unsafe \u202e control", None),
            ("Done when: " + "A" * 600, "capped"),
            ("Done when: " + "A" * 4100, None),
        )
        for index, (description, expected) in enumerate(cases):
            with self.subTest(case=index):
                fixture = self.work_map_project()
                items = fixture["items"]
                milestone = items["data"]["node"]["items"]["nodes"][0]["content"]["milestone"]
                milestone["description"] = description
                payload = self.work_map_payload(self.read_project_replay(fixture))
                step = next(row for row in payload["goals"][0]["steps"] if row["n"] == 2)
                self.assertEqual(4, len(payload["goals"][0]["lanes"]))
                self.assertCountEqual(
                    payload["goals"][0]["lanes"],
                    [item for row in payload["goals"][0]["steps"] for item in row["items"]],
                )
                self.assertEqual(1, len(step["items"]))
                if expected == "redacted":
                    self.assertFalse("CANARY" in (step["doneWhen"] or ""))
                    self.assertTrue((step["doneWhen"] or "").endswith(" ready."))
                elif expected == "capped":
                    self.assertEqual(512, len(step["doneWhen"]))
                else:
                    self.assertEqual(expected, step["doneWhen"])

    def test_a_reader_gets_github_project_steps_in_due_order_and_one_whole_goal_item(self) -> None:
        fixture = self.work_map_project()
        payload = self.work_map_payload(self.read_project_replay(fixture))
        (goal,) = payload["goals"]
        self.assertEqual("Paper planetarium", goal["title"])
        titles = {lane["id"]: lane["title"] for lane in payload["lanes"]}
        self.assertEqual(
            [
                (7, "Sky chart", "Visitors can read planetarium.example", ["Draw orbits"]),
                (8, "Dome", None, ["Build the dome"]),
                (2, "Star cards", "Every card names a star.", ["Make star cards"]),
                (0, "Across all steps", None, ["Print large text"]),
            ],
            [
                (
                    step["n"],
                    step["name"],
                    step["doneWhen"],
                    [titles[item] for item in step["items"]],
                )
                for step in goal["steps"]
            ],
        )
        self.assertCountEqual(goal["lanes"], titles.keys())
        self.assertIn(
            "milestone { number title url dueOn }",
            " ".join(self.enrichment_calls[0]).replace("\n", " "),
        )
        recorded = Path(__file__).with_name("fixtures") / "work-map/published-github-steps.json"
        self.assertEqual(json.loads(recorded.read_bytes()), payload)

    def test_a_reader_gets_github_due_order_at_the_admitted_fraction_precision(self) -> None:
        def row(number: int, due: str, repo: str = "example/paper-planetarium") -> dict[str, Any]:
            return project_item(
                dict(
                    issue(number, repo=repo),
                    milestone={
                        "number": number,
                        "title": f"Milestone {number}",
                        "dueOn": due,
                        "url": f"https://github.com/{repo}/milestone/{number}",
                    },
                )
            )

        for rows, expected in (
            (
                (
                    row(2, "2026-12-10T00:00:00.000000002Z"),
                    row(3, "2026-12-10T00:00:00.000000001Z"),
                ),
                [3, 2],
            ),
            (
                (
                    row(3, "2026-12-10T00:00:00.000000001Z"),
                    row(2, "2026-12-10T02:00:00.000000001+02:00", "example/a-travelling-show"),
                    row(2, "2026-12-09T19:00:00.000000001-05:00", "example/z-travelling-show"),
                ),
                [2, 4, 3],
            ),
        ):
            with self.subTest(expected=expected):
                fixture = self.work_map_project()
                fixture["items"] = project_page(*rows)
                payload = self.work_map_payload(self.read_project_replay(fixture))
                self.assertEqual(expected, [step["n"] for step in payload["goals"][0]["steps"]])

    def test_a_reader_gets_distinct_steps_when_repositories_reuse_milestone_numbers(self) -> None:
        fixture = self.work_map_project()
        membership = fixture["items"]["data"]["node"]["items"]
        repo = "example/travelling-planetarium"
        first = membership["nodes"][0]["content"]["milestone"]
        membership["nodes"].append(
            project_item(
                dict(
                    issue(5, repo=repo),
                    milestone={
                        **first,
                        "title": "Travel cards",
                        "url": f"https://github.com/{repo}/milestone/2",
                    },
                )
            )
        )
        membership["totalCount"] += 1
        payload = self.work_map_payload(self.read_project_replay(fixture))
        self.assertEqual(
            [
                (7, "Sky chart"),
                (8, "Dome"),
                (2, "Star cards"),
                (9, "Travel cards"),
                (0, "Across all steps"),
            ],
            [(step["n"], step["name"]) for step in payload["goals"][0]["steps"]],
        )

    def test_a_reader_sees_capped_step_text_with_links_reduced_to_hosts(self) -> None:
        fixture = self.work_map_project()
        milestone = fixture["items"]["data"]["node"]["items"]["nodes"][0]["content"]["milestone"]
        contract = Path(__file__).with_name("fixtures") / "work-map/step-done-when.json"
        cap = json.loads(contract.read_bytes())["expected"]["maximumCharacters"]
        milestone["title"] = "https://planetarium.example/private " + "T" * (cap + 25)
        milestone["description"] = "Done when: https://planetarium.example/private " + "D" * (
            cap + 25
        )
        payload = self.work_map_payload(self.read_project_replay(fixture))
        step = next(row for row in payload["goals"][0]["steps"] if row["n"] == 2)
        for key in ("name", "doneWhen"):
            self.assertEqual(cap, len(step[key]))
            self.assertTrue(step[key].startswith("planetarium.example "))
            self.assertNotIn("private", step[key])

    def test_a_reader_gets_flat_items_when_optional_github_placement_changes_issue_identity(
        self,
    ) -> None:
        fixture = self.work_map_project()
        measured_ids = [lane.slug for lane in self.read_project_replay(fixture).lanes]
        for kind in ("issue", "project item", "omitted"):
            with self.subTest(kind=kind):

                def alter(membership: dict[str, Any], kind: str = kind) -> None:
                    row = membership["nodes"][0]
                    if kind == "issue":
                        row["content"]["id"] = "I_different"
                    elif kind == "project item":
                        row["id"] = "PVTI_different"
                    else:
                        membership["nodes"].pop(0)
                        membership["totalCount"] -= 1

                payload = self.work_map_payload(self.read_project_replay(fixture, alter))
                self.assertEqual(measured_ids, payload["goals"][0]["lanes"])
                self.assertEqual([], payload["goals"][0]["steps"])
                self.assertEqual(1, len(self.enrichment_calls))

    def test_a_reader_keeps_github_project_items_when_milestone_placement_is_unproved(self) -> None:
        for field, value in (
            ("milestone", None),
            ("url", "https://github.com/example/elsewhere/milestone/2"),
            ("url", "https://elsewhere.test/example/paper-planetarium/milestone/2"),
            ("dueOn", "later"),
            ("dueOn", "2026-12-10"),
            ("dueOn", "2026-12-10T00:00:00"),
            ("title", "Conflicting title"),
        ):
            with self.subTest(field=field, value=value):
                fixture = self.work_map_project()
                membership = fixture["items"]["data"]["node"]["items"]
                item = membership["nodes"][0]["content"]
                if field == "milestone":
                    del item["milestone"]
                elif field == "title":
                    milestone = {**item["milestone"], "title": value}
                    membership["nodes"].append(
                        project_item(
                            dict(issue(5, repo="example/paper-planetarium"), milestone=milestone)
                        )
                    )
                    membership["totalCount"] += 1
                else:
                    item["milestone"][field] = value
                payload = self.work_map_payload(self.read_project_replay(fixture))
                self.assertEqual([], payload["goals"][0]["steps"])
                self.assertEqual(membership["totalCount"], len(payload["lanes"]))

    def test_a_reader_gets_sub_issue_steps_and_one_direct_leaf(self) -> None:
        branch = dict(
            issue(10, title="Sky chart"),
            body="Draft.\nDone when: Orbits are labelled.",
            subIssues={"totalCount": 2},
        )
        other = dict(issue(11, title="Star cards"), body="", subIssues={"totalCount": 1})
        leaf = dict(issue(12, title="Large print"), subIssues={"totalCount": 0})
        orbit = dict(
            issue(20, title="Draw orbits"), subIssues=connection(issue(80, title="Deeper issue"))
        )
        label = issue(21, title="Label orbits")
        cards = issue(22, title="Make cards")

        def page(parent: dict[str, Any], members: dict[str, Any]) -> dict[str, Any]:
            return {"data": {"node": {**parent, "subIssues": members}}}

        responses = (
            parent_page(branch, other, leaf),
            page(branch, connection(orbit, total=2, next_cursor="more")),
            page(branch, connection(label, total=2)),
            page(other, connection(cards)),
        )

        def enrich(args: tuple[str, ...]) -> Any:
            row = branch if f"variables[id]={branch['id']}" in args else other
            return {"data": {"node": row}}

        payload = self.work_map_payload(self.measured(self.read(PARENT, *responses, enrich=enrich)))
        titles = {lane["id"]: lane["title"] for lane in payload["lanes"]}
        self.assertEqual(
            [
                (1, "Sky chart", "Orbits are labelled.", ["Draw orbits", "Label orbits"]),
                (2, "Star cards", None, ["Make cards"]),
                (0, "Across all steps", None, ["Large print"]),
            ],
            [
                (
                    step["n"],
                    step["name"],
                    step["doneWhen"],
                    [titles[item] for item in step["items"]],
                )
                for step in payload["goals"][0]["steps"]
            ],
        )
        self.assertCountEqual(payload["goals"][0]["lanes"], titles.keys())
        self.assertEqual(4, len(titles))
        self.assertIn("variables[cursor]=more", self.calls[2])
        self.assertTrue(
            all(
                call[:4] == ("api", "https://api.github.com/graphql", "--hostname", "github.com")
                for call in self.calls
            )
        )

    def test_a_reader_refuses_a_parent_that_appears_in_its_own_membership(self) -> None:
        for echo in ({**issue(12), "id": PARENT_INFO["id"]}, issue(18)):
            for capped in (False, True):
                with self.subTest(echo=echo["number"], capped=capped):
                    members = [echo, *(issue(n) for n in range(101, 300 if capped else 102))]
                    pages = [
                        parent_page(
                            *members[start : start + 50],
                            total=201 if capped else len(members),
                            next_cursor=f"page-{start}" if capped else None,
                        )
                        for start in range(0, len(members), 50)
                    ]
                    self.abstains("partial-result", self.read(PARENT, *pages))
                    self.assertEqual([], self.enrichment_calls)

    def test_a_reader_keeps_direct_items_when_optional_child_read_runs_out_of_time(self) -> None:
        branch = dict(issue(10), subIssues={"totalCount": 1})
        leaf = dict(issue(12), subIssues={"totalCount": 0})
        flat = self.measured(self.read(PARENT, parent_page(issue(10), issue(12))))

        def provider(args: tuple[str, ...], options: dict[str, Any]) -> Any:
            if "query StepChildren" in " ".join(args):
                self.clock.now = options["cleanup_deadline"] + 0.01
                raise subprocess.TimeoutExpired(args, options["timeout"])
            return parent_page(branch, leaf)

        payload = self.work_map_payload(self.measured(self.read(PARENT, wire=provider)))
        self.assertEqual([lane.slug for lane in flat.lanes], payload["goals"][0]["lanes"])
        self.assertEqual([], payload["goals"][0]["steps"])
        self.assertEqual(2, len(self.calls))

    def test_a_reader_keeps_parent_steps_when_the_optional_body_exceeds_the_byte_cap(self) -> None:
        branch = dict(issue(10), subIssues={"totalCount": 1})
        leaf = dict(issue(12), subIssues={"totalCount": 0})
        child = {"data": {"node": {**branch, "subIssues": connection(issue(20))}}}

        def enrich(_: tuple[str, ...]) -> Any:
            return {"data": {"node": {**branch, "body": "Done when: Ready.\n" + "D" * 262_144}}}

        data = self.measured(self.read(PARENT, parent_page(branch, leaf), child, enrich=enrich))
        payload = self.work_map_payload(data)
        self.assertEqual([1, 0], [step["n"] for step in payload["goals"][0]["steps"]])
        self.assertEqual([None, None], [step["doneWhen"] for step in payload["goals"][0]["steps"]])
        self.assertEqual(1, len(self.enrichment_calls))

    def test_a_reader_keeps_direct_sub_issues_when_child_membership_cannot_be_proved(self) -> None:
        for declared, children in (
            (None, connection()),
            (True, connection()),
            (-1, connection()),
            (1, connection(dict(issue(20), id=PARENT_INFO["id"]))),
            (1, connection(issue(18))),
            (200, connection(issue(20), total=200)),
            (2, connection(issue(20))),
            (1, connection(issue(12))),
            (1, connection(dict(issue(20), id=issue(10)["id"]))),
            (1, connection(dict(issue(10), id="I_other_node_same_issue"))),
        ):
            with self.subTest(declared=declared):
                branch = dict(issue(10, title="Sky chart"), subIssues={"totalCount": declared})
                leaf = dict(issue(12, title="Large print"), subIssues={"totalCount": 0})
                reply = {"data": {"node": {**branch, "subIssues": children}}}
                payload = self.work_map_payload(
                    self.measured(self.read(PARENT, parent_page(branch, leaf), reply))
                )
                self.assertEqual([], payload["goals"][0]["steps"])
                self.assertEqual("unverified", payload["goals"][0]["stepsReason"])
                self.assertCountEqual(
                    ["Sky chart", "Large print"], [item["title"] for item in payload["lanes"]]
                )
                self.assertEqual(
                    1 if declared is None or declared is True or declared in (-1, 200) else 2,
                    len(self.calls),
                )

    def test_a_reader_gets_a_flat_github_milestone_or_project_without_milestones(self) -> None:
        cases = Path(__file__).with_name("fixtures") / "work-map"
        milestone = json.loads((cases / "github-milestone.json").read_bytes())
        project = json.loads((cases / "github-project-without-milestones.json").read_bytes())
        milestone_row = dict(
            issue(1, title=milestone["issues"][0]["id"]),
            milestone={
                "number": 7,
                "title": "First show",
                "dueOn": None,
                "description": "Ready.",
                "url": MILESTONE_INFO["html_url"],
            },
        )
        project_row = dict(
            issue(1, title=project["issues"][0]["id"]), milestone=project["issues"][0]["milestone"]
        )
        for case, observation in (
            (milestone, self.read(MILESTONE, MILESTONE_INFO, milestone_page(milestone_row))),
            (
                project,
                self.read(
                    PROJECT,
                    project_fields(STATUS_FIELD),
                    project_page(project_item(project_row)),
                    enrich=lambda _: project_page(project_item(project_row)),
                ),
            ),
        ):
            payload = self.work_map_payload(self.measured(observation))
            self.assertEqual(case["expected"]["steps"], payload["goals"][0]["steps"])
            self.assertEqual("no-steps", payload["goals"][0]["stepsReason"])
            self.assertEqual(
                case["expected"]["items"], [lane["title"] for lane in payload["lanes"]]
            )

    def read_asks(self, page: dict[str, Any], *, same_settings: bool = False) -> model.TrackerData:
        return self.measured(
            self.read(
                {**MILESTONE, "ask_labels": [ASK_LABEL]},
                MILESTONE_INFO,
                page,
                same_settings=same_settings,
            )
        )

    def test_an_open_labelled_issue_assigned_to_the_viewer_is_an_ask(self) -> None:
        data = self.read_asks(with_viewer(milestone_page(ask_issue())))
        self.assertEqual({data.lanes[0].slug}, ask_lanes(data))
        membership = self.assert_graphql(1, "MilestoneIssues", ("-f", "variables[id]=MI_example_7"))
        self.assertNotIn("labels(", membership)
        self.assertNotIn("assignees(", membership)
        self.assertNotIn("viewer", membership)
        query = self.fact_calls[0][5]
        self.assertIn("query IssueAsks", query)
        self.assertEqual(("-f", "variables[ids][]=I_synthetic_atlas_21"), self.fact_calls[0][6:])
        for field in (
            "viewer",
            "updatedAt",
            "labels(first: 21)",
            "assignees(first: 21)",
            "nodes { login }",
        ):
            self.assertIn(field, query)

    def test_a_reader_keeps_membership_when_ask_details_have_a_different_revision(self) -> None:
        issue_row = ask_issue()
        for stamp, measured in (
            ("2026-11-25T19:26:30Z", False),
            (None, False),
            (issue_row["updatedAt"], True),
        ):
            with self.subTest(stamp=stamp):
                detail = {**issue_row, "updatedAt": stamp}

                def enrich(_: tuple[str, ...], detail: dict[str, Any] = detail) -> dict[str, Any]:
                    return with_viewer({"data": {"nodes": [detail]}})

                data = self.measured(
                    self.read(
                        {**MILESTONE, "ask_labels": [ASK_LABEL]},
                        MILESTONE_INFO,
                        milestone_page(issue_row),
                        enrich=enrich,
                    )
                )
                (lane,) = data.lanes
                self.assertEqual((lane.slug,), data.goals[0].lanes)
                self.assertEqual({lane.slug} if measured else None, ask_lanes(data))

    def test_a_login_matches_across_pages_and_assignees_regardless_of_case(self) -> None:
        data = self.measured(
            self.read(
                {**MILESTONE, "ask_labels": [ASK_LABEL]},
                MILESTONE_INFO,
                with_viewer(
                    milestone_page(ask_issue(), total=2, next_cursor="more"), VIEWER.upper()
                ),
                with_viewer(
                    milestone_page({**ask_issue(labels=()), **issue(22)}, total=2),
                ),
            )
        )
        self.assertEqual({data.lanes[0].slug}, ask_lanes(data))
        data = self.read_asks(with_viewer(milestone_page(ask_issue()), VIEWER.upper()))
        self.assertEqual({data.lanes[0].slug}, ask_lanes(data))

    def test_two_spellings_of_one_assignee_leave_asks_unmeasured(self) -> None:
        candidate = ask_issue()
        candidate["assignees"] = connection({"login": VIEWER}, {"login": VIEWER.upper()})
        data = self.read_asks(with_viewer(milestone_page(candidate)))
        self.assertIsNone(ask_lanes(data))

    def test_a_closed_issue_is_not_an_ask_even_in_the_waiting_group(self) -> None:
        data = self.measured(
            self.read(
                {**PROJECT, "ask_labels": [ASK_LABEL]},
                project_fields(STATUS_FIELD),
                with_viewer(project_page(project_item(ask_issue(state="CLOSED"), "Parked"))),
            )
        )
        self.assertEqual("waiting", data.lanes[0].state)
        self.assertEqual(frozenset(), ask_lanes(data))

    def test_a_labelled_issue_assigned_to_someone_else_is_not_an_ask(self) -> None:
        data = self.measured(
            self.read(
                {**PARENT, "ask_labels": [ASK_LABEL]},
                with_viewer(parent_page(ask_issue(assignee="another-cartographer"))),
            )
        )
        self.assertEqual(frozenset(), ask_lanes(data))

    def test_an_unlabelled_waiting_issue_assigned_to_the_viewer_is_not_an_ask(self) -> None:
        data = self.measured(
            self.read(
                {**PROJECT, "ask_labels": [ASK_LABEL]},
                project_fields(STATUS_FIELD),
                with_viewer(project_page(project_item(ask_issue(labels=()), "Parked"))),
            )
        )
        self.assertEqual("waiting", data.lanes[0].state)
        self.assertEqual(frozenset(), ask_lanes(data))

    def test_removing_the_label_withdraws_the_ask_on_the_next_read(self) -> None:
        previous = self.read_asks(with_viewer(milestone_page(ask_issue())))
        self.assertTrue(ask_lanes(previous))
        self.clock.now += tracker_refresh.FRESH_SECONDS
        data = self.read_asks(with_viewer(milestone_page(ask_issue(labels=()))), same_settings=True)
        self.assertEqual(frozenset(), ask_lanes(data))

    def test_missing_or_bounded_ask_fields_leave_asks_unmeasured(self) -> None:
        for field in ("labels", "assignees"):
            for truncated in (False, True):
                candidate = ask_issue()
                if truncated:
                    candidate[field]["totalCount"] = 21
                    candidate[field]["pageInfo"] = {"hasNextPage": True, "endCursor": "more-nodes"}
                else:
                    del candidate[field]
                with self.subTest(field=field, truncated=truncated):
                    data = self.read_asks(with_viewer(milestone_page(candidate)))
                    self.assertIsNone(ask_lanes(data))
                    self.assertEqual(1, len(data.lanes))

    def test_exact_member_bounds_and_no_visible_holes_are_required_to_measure_asks(self) -> None:
        for field, key, first in (("labels", "name", ASK_LABEL), ("assignees", "login", VIEWER)):
            candidate = ask_issue()
            members = [{key: first}, *({key: f"review-{n}"} for n in range(20))]
            for coverage, nested in (
                ("exact cap", connection(*members[:20])),
                ("over cap", connection(*members)),
                ("misreported total", connection(*members, total=20)),
                ("null member", connection(*members[:1], None)),
            ):
                with self.subTest(field=field, coverage=coverage):
                    data = self.read_asks(with_viewer(milestone_page({**candidate, field: nested})))
                    expected = {data.lanes[0].slug} if coverage == "exact cap" else None
                    self.assertEqual(expected, ask_lanes(data))

    def test_missing_or_inconsistent_viewer_leaves_asks_unmeasured(self) -> None:
        data = self.read_asks(milestone_page())
        self.assertIsNone(ask_lanes(data))
        data = self.measured(
            self.read(
                {**MILESTONE, "ask_labels": [ASK_LABEL]},
                MILESTONE_INFO,
                with_viewer(milestone_page(ask_issue(), total=2, next_cursor="more-issues")),
                with_viewer(
                    milestone_page(
                        {**issue(22), "labels": connection(), "assignees": connection()}, total=2
                    ),
                    login="another-cartographer",
                ),
            )
        )
        self.assertIsNone(ask_lanes(data))
        self.assert_graphql(
            2,
            "MilestoneIssues",
            (
                "-f",
                "variables[id]=MI_example_7",
                "-f",
                "variables[cursor]=more-issues",
            ),
        )

    def test_complete_empty_membership_with_a_viewer_measures_zero(self) -> None:
        self.assertEqual(frozenset(), ask_lanes(self.read_asks(with_viewer(milestone_page()))))

    def test_settings_validate_parent_and_project_selectors(self) -> None:
        self.assertEqual(
            ("github", "parent-issue", "paper-kite/atlas", 18),
            tracker_source.declaration(PARENT).key,
        )
        self.assertEqual(
            ("github", "project", "paper-kite", 12), tracker_source.declaration(PROJECT).key
        )
        for invalid in (
            {**PARENT, "repo": "github.example/paper-kite/atlas"},
            {**PROJECT, "owner": "--hostname"},
            {**PROJECT, "status_field": "@/tmp/secret"},
            {**PROJECT, "words": {"Parked": "guess"}},
            {**PROJECT, "words": {"PARKED": "done", "Parked": "waiting"}},
            {**PROJECT, "repo": "paper-kite/atlas"},
            {key: value for key, value in PROJECT.items() if key != "status_field"},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(grammar.SettingsError):
                tracker_source.declaration(invalid)
        with self.assertRaises(grammar.SettingsError):
            tracker_source.declarations([PROJECT, {**PROJECT, "owner": "paper-kite"}])

    def test_a_reader_sees_the_declared_completion_condition_for_any_github_goal(self) -> None:
        condition = "The charts at https://maps.example.org/private/draft are ready."
        for source, responses in (
            (MILESTONE, (MILESTONE_INFO, milestone_page(issue(1)))),
            (PARENT, (parent_page(issue(1)),)),
            (PROJECT, (project_fields(STATUS_FIELD), project_page(project_item(issue(1))))),
        ):
            with self.subTest(kind=source["kind"]):
                before = self.measured(self.read(source, *responses))
                self.assertIsNone(
                    publish._goals(before.goals, publish._lanes(before.lanes, {}))[0]["doneWhen"]
                )
                configured = {**source, "done_when": condition}
                (self.root / settings.FILENAME).write_text(
                    json.dumps({"version": 1, "trackers": [configured]}), encoding="utf-8"
                )
                loaded = settings.load(str(self.root), git_enabled=False)
                self.assertIsNotNone(loaded.settings, loaded.detail)
                after = self.measured(self.read(configured, *responses))
                self.assertEqual(
                    "The charts at maps.example.org are ready.",
                    publish._goals(after.goals, publish._lanes(after.lanes, {}))[0]["doneWhen"],
                )

    def test_milestone_reads_all_issues_and_dates_with_exact_read_only_argv(self) -> None:
        data = self.measured(
            self.read(
                MILESTONE,
                MILESTONE_INFO,
                milestone_page(
                    issue(1),
                    issue(2, state="CLOSED", reason="COMPLETED"),
                    issue(3, state="CLOSED", reason="NOT_PLANNED"),
                    issue(4, state="CLOSED", reason="DUPLICATE"),
                    issue(5, state="OPEN", reason="REOPENED"),
                ),
            )
        )
        (goal,) = data.goals
        self.assertEqual("Map the estuary", goal.title)
        self.assertEqual(model.ItemDate("Due", "2026-12-06T08:00:00Z"), goal.origin.date)
        self.assertIsNone(goal.done)
        self.assertEqual(tuple(lane.slug for lane in data.lanes), goal.lanes)
        self.assertTrue(all(lane.serves == (goal.id,) for lane in data.lanes))
        self.assertEqual(
            ["not_started", "done", "dropped", "dropped", "not_started"],
            [lane.state for lane in data.lanes],
        )
        self.assertEqual(model.ItemDate("Updated", "2026-11-25T19:26:00Z"), data.lanes[0].date)
        self.assertEqual(
            (
                "api",
                "--hostname",
                "github.com",
                "--method",
                "GET",
                "https://api.github.com/repos/paper-kite/atlas/milestones/7",
            ),
            self.calls[0],
        )
        self.assertEqual(2, len(self.calls))
        self.assert_graphql(
            1,
            "MilestoneIssues",
            ("-f", "variables[id]=MI_example_7"),
        )

    def assert_graphql(self, index: int, operation: str, operands: tuple[str, ...]) -> str:
        call = self.calls[index]
        self.assertEqual(
            ("api", "https://api.github.com/graphql", "--hostname", "github.com", "-f"), call[:5]
        )
        self.assertTrue(call[5].startswith(f"query=\nquery {operation}("))
        self.assertNotIn("mutation", call[5])
        self.assertEqual(operands, call[6:])
        return call[5]

    def test_parent_paginates_and_uses_provider_identity_across_sources_and_renames(self) -> None:
        original = self.measured(self.read(MILESTONE, MILESTONE_INFO, milestone_page(issue(1))))
        first = issue(1, title="Revised survey description")
        child = issue(1, repo="other-harbor/signal", state="CLOSED", reason="COMPLETED")
        data = self.measured(
            self.read(
                PARENT,
                parent_page(first, total=2, next_cursor="@opaque=child"),
                parent_page(child, total=2),
            )
        )
        (goal,) = data.goals
        self.assertEqual("Prepare the observatory", goal.title)
        self.assertIsNone(goal.origin.date)
        self.assertEqual(original.lanes[0].slug, data.lanes[0].slug)
        self.assertEqual(first["title"], data.lanes[0].goal)
        self.assertEqual(2, len(set(goal.lanes)))
        self.assertTrue(all(grammar.is_safe_lane_id(slug) for slug in goal.lanes))
        self.assertEqual("done", data.lanes[1].state)
        operands = (
            "-f",
            "variables[owner]=paper-kite",
            "-f",
            "variables[repo]=atlas",
            "-F",
            "variables[number]=18",
        )
        self.assertEqual(
            self.assert_graphql(0, "SubIssues", operands),
            self.assert_graphql(
                1, "SubIssues", (*operands, "-f", "variables[cursor]=@opaque=child")
            ),
        )

    def test_project_status_precedes_issue_state_and_explicit_non_issues_are_skipped(self) -> None:
        items = [
            project_item(issue(1, state="CLOSED", reason="COMPLETED"), "in WORKSHOP"),
            project_item(issue(1, repo="other-harbor/signal", state="CLOSED", reason="DUPLICATE")),
            project_item(issue(2), "On Watch"),
            project_item(issue(3, state="CLOSED")),
            project_item(issue(4, state="OPEN", reason="COMPLETED")),
            project_item(issue(5, state="CLOSED", reason="NEW_REASON")),
            {"id": "PVTI_synthetic_draft", "content": {"__typename": "DraftIssue"}},
            {"id": "PVTI_synthetic_pr", "content": {"__typename": "PullRequest"}},
        ]
        data = self.measured(
            self.read(
                PROJECT,
                project_fields(STATUS_FIELD),
                project_page(*items),
            )
        )
        self.assertEqual("Expedition planning", data.goals[0].title)
        self.assertEqual(
            ["running", "dropped", "Status not recognised", None, None, "Status not recognised"],
            [lane.state for lane in data.lanes],
        )
        self.assertEqual(
            frozenset({data.lanes[0].slug, data.lanes[2].slug}), data.project_status_lanes
        )
        self.assertEqual(6, len(set(data.goals[0].lanes)))
        self.assert_graphql(
            0, "ProjectFields", ("-f", "variables[owner]=paper-kite", "-F", "variables[number]=12")
        )
        query = self.assert_graphql(
            1,
            "ProjectIssues",
            (
                "-f",
                "variables[id]=PVT_example_board",
                "-f",
                "variables[status]=Workshop Stage",
            ),
        )
        self.assertIn("archivedStates: [ARCHIVED, NOT_ARCHIVED]", query)

    def test_project_pages_and_milestones_preserve_calendar_due_dates(self) -> None:
        data = self.measured(
            self.read(
                PROJECT,
                project_fields(STATUS_FIELD),
                project_page(project_item(issue(1)), total=2, next_cursor="board/next=="),
                project_page(project_item(issue(2), "Parked"), total=2),
            )
        )
        self.assertEqual(["not_started", "waiting"], [lane.state for lane in data.lanes])
        self.assert_graphql(
            2,
            "ProjectIssues",
            (
                "-f",
                "variables[id]=PVT_example_board",
                "-f",
                "variables[status]=Workshop Stage",
                "-f",
                "variables[cursor]=board/next==",
            ),
        )
        data = self.measured(
            self.read(
                MILESTONE,
                {**MILESTONE_INFO, "due_on": "2026-12-06"},
                milestone_page(),
            )
        )
        self.assertEqual(model.ItemDate("Due", "2026-12-06"), data.goals[0].origin.date)
        self.abstains(
            "unreadable-output",
            self.read(
                MILESTONE,
                {**MILESTONE_INFO, "due_on": "2026-02-29"},
                milestone_page(),
            ),
        )

    def test_null_project_status_name_falls_back_to_issue_state_after_field_validation(
        self,
    ) -> None:
        first = project_item(issue(1, state="CLOSED", reason="COMPLETED"), "In Workshop")
        first["status"]["name"] = None
        second = project_item(issue(2), "Parked")
        fields = project_fields(STATUS_FIELD)
        with self.subTest(status="explicit null"):
            data = self.measured(self.read(PROJECT, fields, project_page(first, second)))
            self.assertEqual(["done", "waiting"], [lane.state for lane in data.lanes])
            self.assertEqual(frozenset({data.lanes[1].slug}), data.project_status_lanes)
        with self.subTest(status="wrong field"):
            wrong = {**first["status"], "field": {"id": "PVTSSF_synthetic_wrong"}}
            self.abstains(
                "partial-result",
                self.read(PROJECT, fields, project_page({**first, "status": wrong}, second)),
            )
        with self.subTest(status="missing name"):
            del first["status"]["name"]
            self.abstains(
                "unreadable-output", self.read(PROJECT, fields, project_page(first, second))
            )

    def test_project_field_must_be_unique_single_select_and_item_value_must_match_its_id(
        self,
    ) -> None:
        for fields in (
            connection(),
            connection({**STATUS_FIELD, "type": "ProjectV2Field"}),
            connection(
                STATUS_FIELD,
                {**STATUS_FIELD, "id": "PVTF_example_collision", "name": "workshop STAGE"},
            ),
        ):
            response = {
                "data": {"repositoryOwner": {"projectV2": {**PROJECT_INFO, "fields": fields}}}
            }
            with self.subTest(fields=fields):
                self.abstains("unreadable-output", self.read(PROJECT, response))
                self.assertEqual(1, len(self.calls))
        item = project_item(issue(1), "Parked")
        item["status"]["field"]["id"] = "PVTSSF_other"
        self.abstains(
            "partial-result", self.read(PROJECT, project_fields(STATUS_FIELD), project_page(item))
        )

    def test_project_field_removed_between_pages_is_partial(self) -> None:
        field_removed = project_page(project_item(issue(2)), total=2)
        field_removed["data"]["node"]["statusField"] = None
        self.abstains(
            "partial-result",
            self.read(
                PROJECT,
                project_fields(STATUS_FIELD),
                project_page(project_item(issue(1)), total=2, next_cursor="first"),
                field_removed,
            ),
        )

    def test_milestone_graphql_id_can_differ_from_rest_node_id(self) -> None:
        first = milestone_page(issue(1), total=2, next_cursor="first")
        final = milestone_page(issue(2), total=2)
        for page in (first, final):
            page["data"]["node"]["id"] = "MI_current_identity"
        data = self.measured(self.read(MILESTONE, MILESTONE_INFO, first, final))
        self.assertEqual(2, len(data.lanes))

    def test_missing_rows_cursor_errors_shifting_counts_and_duplicates_are_unmeasured(self) -> None:
        first = parent_page(issue(1), total=2, next_cursor="cursor-a")
        for pages in (
            (parent_page(issue(1), total=2),),
            (first, parent_page(issue(1), total=2)),
            (first, parent_page(issue(2), total=3)),
            (first, parent_page(issue(2), total=2, next_cursor="cursor-a")),
            (parent_page(None),),
            (parent_page(total=2, next_cursor="cursor-a"),),
        ):
            with self.subTest(pages=pages):
                self.abstains("partial-result", self.read(PARENT, *pages))
        self.abstains(
            "partial-result",
            self.read(
                PROJECT,
                project_fields(STATUS_FIELD),
                project_page({"id": "PVTI_hidden", "content": None}),
            ),
        )
        self.abstains(
            "partial-result",
            self.read(
                MILESTONE,
                MILESTONE_INFO,
                milestone_page(issue(1), total=2),
            ),
        )

    def test_a_capped_milestone_publishes_its_verified_prefix(self) -> None:
        pages = [
            milestone_page(
                *(issue(n) for n in range(start, start + 50)),
                total=201,
                next_cursor=f"page-{start}",
            )
            for start in range(1, 201, 50)
        ]
        result = self.read(MILESTONE, MILESTONE_INFO, *pages).data
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(200, result.goals[0].item_cap)
        self.assertEqual(
            [str(n) for n in range(1, 201)], [lane.issue.key for lane in result.lanes if lane.issue]
        )
        self.assertEqual(5, len(self.calls))

    def test_a_capped_parent_keeps_direct_items_and_leaves_asks_unmeasured(self) -> None:
        branch = {**ask_issue(), "subIssues": {"totalCount": 1}}
        members = [branch, *(dict(issue(n), subIssues={"totalCount": 0}) for n in range(101, 300))]
        pages = [
            with_viewer(
                parent_page(*members[start : start + 50], total=201, next_cursor=f"page-{start}")
            )
            for start in range(0, 200, 50)
        ]
        child = {"data": {"node": {**branch, "subIssues": connection(issue(20))}}}
        data = self.measured(self.read({**PARENT, "ask_labels": [ASK_LABEL]}, *pages, child))
        self.assertEqual(200, data.goals[0].item_cap)
        self.assertEqual((), data.goals[0].steps)
        self.assertEqual(200, len(data.lanes))
        self.assertEqual(4, len(self.calls))
        self.assertIsNone(data.ask_read)
        self.assertFalse(any("query IssueAsks" in " ".join(call) for call in self.fact_calls))

    def test_provider_totals_and_page_limits_are_closed_overflow(self) -> None:
        pages = [parent_page(issue(i), total=9, next_cursor=f"page-{i}") for i in range(1, 9)]
        self.abstains("limit-exceeded", self.read(PARENT, *pages))
        self.assertEqual(8, len(self.calls))
        self.abstains("partial-result", self.read(PARENT, parent_page(total=201)))
        self.abstains(
            "partial-result",
            self.read(
                PROJECT,
                project_fields(STATUS_FIELD),
                project_page(total=201),
            ),
        )
        self.abstains(
            "partial-result", self.read(MILESTONE, MILESTONE_INFO, milestone_page(total=201))
        )
        self.abstains("limit-exceeded", self.read(PROJECT, project_fields(total=101)))

    def test_captured_query_shapes_preserve_complete_membership(self) -> None:
        # gh 2.105.0 returned these shapes for the four queries. All values are synthetic.
        def replay(name: str) -> bytes:
            return (REPLAY / f"{name}.json").read_bytes()

        milestone = self.measured(self.read(MILESTONE, MILESTONE_INFO, replay("milestone")))
        parent = self.measured(self.read(PARENT, replay("parent")))
        project = self.measured(
            self.read(PROJECT, replay("project-fields"), replay("project-items"))
        )
        self.assertEqual(["done", "not_started"], [lane.state for lane in milestone.lanes])
        self.assertEqual(["done", "dropped", "not_started"], [lane.state for lane in parent.lanes])
        self.assertEqual(
            ["running", "waiting", "Status not recognised"],
            [lane.state for lane in project.lanes],
        )
        self.assertEqual(parent.lanes[1].slug, project.lanes[1].slug)
        self.assertEqual("Calibrate the fog bell", project.lanes[1].goal)
        self.assertEqual(tuple(lane.slug for lane in project.lanes), project.goals[0].lanes)

    def test_graphql_error_envelopes_use_target_data_at_either_exit_status(self) -> None:
        missing = (REPLAY / "not-found.json").read_bytes()
        stderr = (REPLAY / "not-found.err").read_bytes()
        for code in (0, 1):
            with self.subTest(code=code, fixture="not-found"):
                self.abstains(
                    "not-found-or-inaccessible", self.read(PARENT, (code, missing, stderr))
                )
            for source, before, data in (
                (PARENT, (), {"repository": {"issue": None}}),
                (PROJECT, (), {"repositoryOwner": {"projectV2": None}}),
                (PROJECT, (project_fields(STATUS_FIELD),), {"node": None}),
                (MILESTONE, (MILESTONE_INFO,), {"node": None}),
                (PARENT, (), None),
            ):
                for kind, reason in (
                    ("NOT_FOUND", "not-found-or-inaccessible"),
                    ("FORBIDDEN", "not-found-or-inaccessible"),
                    ("INSUFFICIENT_SCOPES", "not-found-or-inaccessible"),
                    ("RATE_LIMITED", "rate-limited"),
                    ("UNKNOWN", "cli-failed"),
                ):
                    with self.subTest(code=code, target=data, kind=kind):
                        envelope = {"data": data, "errors": [{"type": kind, "message": "Fixture"}]}
                        result = self.read(source, *before, (code, envelope, b"gh: Fixture"))
                        self.abstains(reason, result)
            partial = {
                **parent_page(issue(1)),
                "errors": [{"type": "RATE_LIMITED", "message": "Fixture"}],
            }
            self.abstains("partial-result", self.read(PARENT, (code, partial, b"gh: Fixture")))
        self.abstains("signed-out", self.read(PARENT, (4, missing, stderr)))

    def test_graphql_viewer_does_not_count_as_collection_data_in_error_replies(self) -> None:
        source = {**PARENT, "ask_labels": [ASK_LABEL]}
        for code in (0, 1):
            for kind, reason in (
                ("NOT_FOUND", "not-found-or-inaccessible"),
                ("FORBIDDEN", "not-found-or-inaccessible"),
                ("INSUFFICIENT_SCOPES", "not-found-or-inaccessible"),
                ("RATE_LIMITED", "rate-limited"),
            ):
                with self.subTest(code=code, kind=kind):
                    envelope = {
                        **with_viewer({"data": {"repository": {"issue": None}}}),
                        "errors": [{"type": kind, "message": "Fixture"}],
                    }
                    self.abstains(reason, self.read(source, (code, envelope, b"gh: Fixture")))

    def test_graphql_partial_data_and_cli_failures_are_unmeasured(self) -> None:
        partial = {
            **parent_page(issue(1)),
            "errors": [{"type": "NOT_FOUND", "message": "synthetic details"}],
        }
        for source, response, reason in (
            (PARENT, partial, "partial-result"),
            (PARENT, (1, partial, b"some referenced issue was not found"), "partial-result"),
            (
                PARENT,
                (
                    4,
                    b"",
                    (
                        b"To get started with GitHub CLI, please run:  gh auth login\n"
                        b"Alternatively, populate the GH_TOKEN environment variable with a GitHub API authentication token.\n"
                    ),
                ),
                "signed-out",
            ),
            (
                PARENT,
                (
                    1,
                    b"",
                    b"GraphQL: Could not resolve to a Repository with the name 'paper-kite/missing'. (repository)",
                ),
                "not-found-or-inaccessible",
            ),
            (
                PROJECT,
                {"data": {"repositoryOwner": {"projectV2": None}}},
                "not-found-or-inaccessible",
            ),
            (PARENT, b'{"data":{"repository":{"issue":null, "issue":{}}}}', "unreadable-output"),
            (PARENT, {"data": []}, "unreadable-output"),
            (
                PARENT,
                parent_page(
                    {**issue(1), "url": "https://github.com.evil.invalid/paper-kite/atlas/issues/1"}
                ),
                "unreadable-output",
            ),
        ):
            with self.subTest(reason=reason, response=response):
                self.abstains(reason, self.read(source, response))

    def test_complete_empty_membership_is_measured_and_missing_dates_are_null(self) -> None:
        data = self.measured(
            self.read(MILESTONE, {**MILESTONE_INFO, "due_on": None}, milestone_page())
        )
        self.assertEqual((), data.goals[0].lanes)
        self.assertEqual((), data.lanes)
        self.assertIsNone(data.goals[0].origin.date)
        data = self.measured(self.read(PARENT, parent_page({**issue(1), "updatedAt": None})))
        self.assertIsNone(data.lanes[0].date)

    def test_existing_projection_redacts_titles_and_keeps_only_link_hosts(self) -> None:
        secret = "ghp_" + "0" * 36
        title = f"Sky chart {secret} https://github.com/paper-kite/hidden/issues/17 " + "z" * 600
        data = self.measured(
            self.read(
                PARENT,
                parent_page(
                    {
                        **issue(1, title=title),
                        "body": "Synthetic private body",
                        "assignees": [{"login": "fictional-watchkeeper"}],
                    }
                ),
            )
        )
        plan = model.PlanModel(data.goals, (), (), (), (), data.lanes, (), (), None)
        projected = publish._project(plan, {})
        wire = json.dumps(projected)
        self.assertNotIn(secret, wire)
        self.assertNotIn("/paper-kite/hidden", wire)
        self.assertNotIn("Synthetic private body", wire)
        self.assertNotIn("fictional-watchkeeper", wire)
        self.assertIn("github.com", projected["lanes"][0]["title"])
        self.assertLessEqual(len(projected["lanes"][0]["title"]), 512)
        self.assertIsNone(projected["lanes"][0]["sessions"])

    def test_captured_shapes_carry_validated_addresses_for_sources_and_issues(self) -> None:
        def replay(name: str) -> bytes:
            return (REPLAY / f"{name}.json").read_bytes()

        milestone = self.measured(self.read(MILESTONE, MILESTONE_INFO, replay("milestone")))
        parent = self.measured(self.read(PARENT, replay("parent")))
        project = self.measured(
            self.read(PROJECT, replay("project-fields"), replay("project-items"))
        )
        self.assertEqual(
            model.Address(
                "github.com",
                ("paper-kite", "atlas", "milestone", "7"),
                ("paper-kite", "atlas", "paper-kite/atlas"),
            ),
            milestone.source_address,
        )
        self.assertEqual(
            model.Address(
                "github.com",
                ("paper-kite", "atlas", "issues", "18"),
                ("paper-kite", "atlas", "paper-kite/atlas"),
            ),
            parent.source_address,
        )
        self.assertEqual(
            model.Address("github.com", ("orgs", "paper-kite", "projects", "12"), ("paper-kite",)),
            project.source_address,
        )
        # A parent issue's members can live in another repository; each keeps its own.
        self.assertEqual(
            [
                model.IssueRef("github", "paper-kite/atlas", "31"),
                model.IssueRef("github", "other-harbor/signal", "81"),
                model.IssueRef("github", "paper-kite/atlas", "32"),
            ],
            [lane.issue for lane in parent.lanes],
        )
        self.assertTrue(all(lane.issue is not None for lane in milestone.lanes + project.lanes))

    def test_a_user_project_keeps_the_users_form_of_its_address(self) -> None:
        fields = project_fields(STATUS_FIELD)
        fields["data"]["repositoryOwner"]["projectV2"]["url"] = (
            "https://github.com/users/Paper-Kite/projects/12"
        )
        data = self.measured(self.read(PROJECT, fields, project_page()))
        self.assertEqual(
            model.Address("github.com", ("users", "paper-kite", "projects", "12"), ("paper-kite",)),
            data.source_address,
        )
