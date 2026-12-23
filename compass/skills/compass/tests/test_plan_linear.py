"""Offline replays of Linear CLI 3.1.0 shapes using entirely invented records."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any, ClassVar
from unittest import mock
from uuid import UUID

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

FIXTURES = Path(__file__).with_name("fixtures") / "plan" / "linear"

PROJECT = "f9ca1a11-24e5-4892-a13e-960a48bd2223"
MILESTONE = "acb05865-94ba-4b5f-b961-6a54c71dc5c2"
NEXT_MILESTONE = "f9b39525-e6a3-4748-a274-4cc5819aef3b"
UPDATED = "2024-04-09T13:37:42.451Z"
COMPLETED = "2024-04-08T15:30:00+02:00"
VIEWER_ID = "0b786399-d93c-4d36-8c2f-e878db97c85c"
OTHER_ID = "2aeb43bf-568d-4bc2-9f87-18d847ee21ad"
VIEWER_QUERY = "query { viewer { id } }"
VIEWER_RESPONSE = {"data": {"viewer": {"id": VIEWER_ID}}}
ASK_LABEL = "needs-review"
TARGET = "2024-05-17"
DECLARATION = {
    "provider": "linear",
    "kind": "project",
    "workspace": "orchard-labs",
    "project": "Orchard Inventory",
}
PROJECT_ROW = {
    "id": PROJECT,
    "name": "Orchard Inventory",
    "slugId": "25fb972bc19d",
    "url": "https://linear.app/orchard-labs/project/orchard-inventory",
    "targetDate": TARGET,
    "updatedAt": UPDATED,
    "completedAt": None,
}
MILESTONES = [
    {
        "id": uid,
        "name": name,
        "targetDate": target,
        "sortOrder": order,
        "project": {"id": PROJECT, "name": PROJECT_ROW["name"]},
    }
    for uid, name, target, order in (
        (MILESTONE, "Spring Survey", "2024-04-30", 0),
        (NEXT_MILESTONE, "Summer Survey", None, 1),
    )
]


def issue(
    number: int = 3, *, kind: str = "unstarted", name: str = "Ready for field work"
) -> dict[str, Any]:
    return {
        "id": str(UUID(int=number)),
        "identifier": f"ORC-{number}",
        "title": f"Catalogue orchard plot {number}",
        "url": f"https://linear.app/orchard-labs/issue/orc-{number}/catalogue-plot",
        "createdAt": "2024-04-07T02:00:18Z",
        "updatedAt": UPDATED,
        "state": {
            "id": "00d56411-a8ef-4fa3-90f6-2ad81d297c53",
            "name": name,
            "type": kind,
            "color": "#54199F",
            "position": 10,
        },
        "project": {"id": PROJECT, "name": PROJECT_ROW["name"]},
        "projectMilestone": {"id": MILESTONE, "name": "Spring Survey"},
        "team": {"id": "258dd938-ad00-4a0e-acc4-d9412ad860eb", "key": "ORC", "name": "Orchard"},
        "assignee": None,
        "cycle": None,
        "estimate": 1,
        "priority": 2,
        "priorityLabel": "Sample priority",
        "labels": [],
        "inverseRelations": [],
    }


def ask_issue(
    number: int = 3,
    *,
    assignee: str | None = VIEWER_ID,
    label: str | None = ASK_LABEL,
    kind: str = "unstarted",
    name: str = "Ready for field work",
) -> dict[str, Any]:
    row = issue(number, kind=kind, name=name)
    if assignee is not None:
        row["assignee"] = {
            "id": assignee,
            "name": "Orchard Surveyor",
            "displayName": "Surveyor",
            "initials": "OS",
        }
    if label is not None:
        row["labels"] = [{"id": str(UUID(int=500)), "name": label, "color": "#54199F"}]
    return row


def milestone_descriptions(
    project_id: str, rows: list[dict[str, Any]], *, more: bool = False
) -> dict[str, object]:
    return {
        "data": {
            "project": {
                "id": project_id,
                "projectMilestones": {"nodes": rows, "pageInfo": {"hasNextPage": more}},
            }
        }
    }


class LinearTrackerTest(unittest.TestCase):
    def setUp(self) -> None:
        root = tempfile.TemporaryDirectory(dir="/tmp" if sys.platform == "darwin" else None)
        self.addCleanup(root.cleanup)
        self.root = Path(root.name).resolve()
        self.binary = self.root / ("linear.exe" if os.name == "nt" else "linear")
        self.binary.touch(mode=0o700)
        self.environ = {
            "PATH": str(self.root),
            "HOME": str(self.root),
            "linear_api_key": "synthetic-credential",
            "LINEAR_TEAM_ID": "INCIDENTAL",
            "LINEAR_WORKSPACE": "other-workspace",
        }
        self.responses: dict[tuple[str, ...], tuple[int, object, bytes]] = {
            ("project", "view"): (0, PROJECT_ROW, b""),
            ("milestone", "list"): (0, MILESTONES, b""),
            ("issue", "query"): (0, [issue()], b""),
            ("api", VIEWER_QUERY): (0, VIEWER_RESPONSE, b""),
        }
        self.runner = mock.Mock(side_effect=self.run_cli)
        self.clock = time.monotonic
        self.text_reply: tuple[int, object, bytes] = (3, b"", b"")
        self.text_calls: list[list[str]] = []
        self.milestone_details: dict[str, dict[str, Any]] = {}

    def run_cli(self, argv: list[str], **options: Any) -> subprocess.CompletedProcess[bytes]:
        command = tuple(argv[-2:] if argv[3] == "api" else argv[4:6])
        if argv[3] == "api" and "query IssueText" in argv[4]:
            self.text_calls.append(argv)
            code, payload, stderr = self.text_reply
        elif tracker_cli.LINEAR_MILESTONE_QUERY in argv:
            project_id = json.loads(argv[-1])["id"]
            rows = list(self.milestone_details.values())
            limit = tracker_cli.LINEAR_MILESTONE_LIMIT
            code, payload, stderr = (
                0,
                milestone_descriptions(project_id, rows[:limit], more=len(rows) > limit),
                b"",
            )
        else:
            code, payload, stderr = self.responses[command]
        options["stdout"].write(
            payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        )
        options["stderr"].write(stderr)
        return subprocess.CompletedProcess(argv, code)

    def load(self, declarations: list[dict[str, Any]]) -> settings.Loaded:
        path = self.root / settings.FILENAME
        path.write_text(json.dumps({"version": 1, "trackers": declarations}), encoding="utf-8")
        return settings.load(str(self.root), git_enabled=False)

    def read(self, **fields: Any) -> tracker_refresh.Observation:
        loaded = self.load([{**DECLARATION, **fields}])
        self.assertIsNotNone(loaded.settings, loaded.reason)
        assert loaded.settings is not None
        plan = loaded.settings
        refresh = tracker_refresh.TrackerRefresh(
            environ=self.environ, runner=self.runner, clock=self.clock
        )
        first = refresh.observe(plan.digest, plan.trackers, enabled=True)[0]
        self.assertEqual("refreshing", first.reason)
        (source,) = plan.trackers
        return self.settled_read(refresh, source, digest=plan.digest)

    def measurement(self, **fields: Any) -> tracker_refresh.TrackerData:
        result = self.read(**fields)
        self.assertIsNotNone(result.data, result.reason)
        assert result.data is not None
        return result.data

    def assert_unmeasured(self, reason: str, **fields: Any) -> None:
        result = self.read(**fields)
        self.assertIsNone(result.data)
        self.assertIsNone(result.observed_at)
        self.assertEqual(reason, result.reason)

    def work_map_replay(self) -> dict[str, Any]:
        fixture = json.loads((FIXTURES / "work-map-project.json").read_bytes())
        for command, field in (
            (("project", "view"), "project"),
            (("milestone", "list"), "milestones"),
            (("issue", "query"), "issues"),
        ):
            self.responses[command] = (0, fixture[field], b"")
        self.milestone_details = fixture["views"]
        return fixture  # type: ignore[no-any-return]

    def milestone_description_calls(self) -> int:
        return sum(
            tracker_cli.LINEAR_MILESTONE_QUERY in call.args[0]
            for call in self.runner.call_args_list
        )

    def work_map_payload(self, **fields: Any) -> dict[str, Any]:
        data = self.measurement(
            workspace="paper-planetarium", project="Paper planetarium", **fields
        )
        return publish._project(
            model.PlanModel(data.goals, (), (), (), (), data.lanes, (), (), None), {}
        )

    def issue_text_payload(self, **fields: Any) -> dict[str, Any]:
        data = self.measurement(**fields)
        (item,) = publish._project(
            model.PlanModel(data.goals, (), (), (), (), data.lanes, (), (), None), {}
        )["lanes"]
        return item  # type: ignore[no-any-return]

    def settled_read(
        self,
        refresh: tracker_refresh.TrackerRefresh,
        source: tracker_source.Declaration,
        *,
        digest: str = "test",
    ) -> tracker_refresh.Observation:
        deadline = time.monotonic() + 3
        while True:
            (result,) = refresh.observe(digest, (source,), enabled=True)
            with refresh._lock:
                idle = source.key not in refresh._active
            if idle and result.reason != "refreshing":
                return refresh.observe(digest, (source,), enabled=True)[0]
            self.assertLess(time.monotonic(), deadline, "Tracker worker did not finish")
            time.sleep(0.005)

    def test_a_reader_sees_linear_membership_before_text_and_all_54_items_by_next_followup(
        self,
    ) -> None:
        now = 100.0
        entered = threading.Event()
        release = threading.Event()
        project = {"id": PROJECT}
        milestones: list[dict[str, Any]] = [
            {
                "id": str(UUID(int=1000 + index)),
                "name": f"Step {index}",
                "sortOrder": index,
                "project": project,
                "targetDate": None,
                "description": "Ready.",
            }
            for index in range(8)
        ]
        rows = [
            dict(issue(i), projectMilestone={"id": milestones[i % 8]["id"]}) for i in range(1, 55)
        ]
        self.responses["issue", "query"] = (0, rows, b"")
        self.responses["milestone", "list"] = (0, milestones, b"")
        self.milestone_details = {row["id"]: row for row in milestones}
        batches: list[list[str]] = []
        deadlines = []

        def run(argv: list[str], **options: Any) -> subprocess.CompletedProcess[bytes]:
            nonlocal now
            now += 0.55
            if tracker_cli.LINEAR_ISSUE_TEXT_QUERY in argv:
                ids = json.loads(argv[-1])["ids"]
                batches.append(ids)
                deadlines.append(options["deadline"])
                if len(batches) == 1:
                    entered.set()
                    if not release.wait(3):
                        raise subprocess.TimeoutExpired(argv, options["timeout"])
                nodes = [
                    {"id": identity, "updatedAt": UPDATED, "description": "Issue summary."}
                    for identity in ids
                ]
                self.text_reply = (
                    (1, b"", b"")
                    if len(batches) == 3
                    else (
                        0,
                        {"data": {"issues": {"nodes": nodes, "pageInfo": {"hasNextPage": False}}}},
                        b"",
                    )
                )
            return self.run_cli(argv, **options)

        self.runner.side_effect = run
        source = tracker_source.declaration({**DECLARATION, "ask_labels": [ASK_LABEL]})
        refresh = tracker_refresh.TrackerRefresh(
            environ=self.environ, clock=lambda: now, runner=self.runner
        )
        refresh.observe("test", (source,), enabled=True)
        try:
            self.assertTrue(entered.wait(3))
            (membership,) = refresh.observe("test", (source,), enabled=True)
            assert membership.data is not None
            assert membership.observed_at is not None
            self.assertLess(membership.observed_at, 108)
            self.assertEqual(
                (54, 8), (len(membership.data.lanes), len(membership.data.goals[0].steps))
            )
            self.assertTrue(all(lane.issue_text is None for lane in membership.data.lanes))
            self.assertAlmostEqual(membership.observed_at + 8.0 - 0.25, deadlines[0])
        finally:
            release.set()
        first = self.settled_read(refresh, source)
        assert first.data is not None
        self.assertEqual(40, sum(lane.issue_text is not None for lane in first.data.lanes))
        self.assertEqual(membership.observed_at, first.observed_at)
        now += 20.0
        second = self.settled_read(refresh, source)
        assert second.data is not None
        self.assertEqual([20, 20, 14, 14], list(map(len, batches)))
        self.assertEqual(batches[-2], batches[-1])
        self.assertEqual(54, sum(lane.issue_text is not None for lane in second.data.lanes))

    def test_a_reader_reuses_only_current_linear_issue_revisions_and_forgets_removed_items(
        self,
    ) -> None:
        now = 100.0
        rows = [issue(3), issue(4)]
        self.responses["issue", "query"] = (0, rows, b"")
        requests: list[list[str]] = []
        revisions = {row["id"]: row["updatedAt"] for row in rows}

        def run(argv: list[str], **options: Any) -> subprocess.CompletedProcess[bytes]:
            nonlocal now
            now += 0.55
            if tracker_cli.LINEAR_ISSUE_TEXT_QUERY in argv:
                ids = json.loads(argv[-1])["ids"]
                requests.append(ids)
                nodes = [
                    {
                        "id": identity,
                        "updatedAt": revisions[identity],
                        "description": f"Issue {identity}.",
                    }
                    for identity in ids
                ]
                self.text_reply = (
                    0,
                    {
                        "data": {
                            "issues": {
                                "nodes": nodes,
                                "pageInfo": {"hasNextPage": False},
                            }
                        }
                    },
                    b"",
                )
            return self.run_cli(argv, **options)

        self.runner.side_effect = run
        source = tracker_source.declaration(DECLARATION)
        refresh = tracker_refresh.TrackerRefresh(
            environ=self.environ, clock=lambda: now, runner=self.runner
        )
        first, second = (row["id"] for row in rows)
        original = self.settled_read(refresh, source)
        assert original.data is not None
        self.assertEqual(
            [f"Issue {first}.", f"Issue {second}."],
            [lane.issue_text.summary if lane.issue_text else None for lane in original.data.lanes],
        )
        now += 20
        self.settled_read(refresh, source)
        self.assertEqual([[first, second]], requests)
        rows[0]["updatedAt"] = "2024-04-11T13:37:42.451Z"
        revisions[first] = rows[0]["updatedAt"]
        now += 20
        changed = self.settled_read(refresh, source)
        assert changed.data is not None
        self.assertEqual([[first, second], [first]], requests)
        self.assertIsNotNone(changed.data.lanes[0].issue_text)
        self.responses["issue", "query"] = (0, rows[:1], b"")
        now += 20
        self.settled_read(refresh, source)
        self.responses["issue", "query"] = (0, rows, b"")
        now += 20
        self.settled_read(refresh, source)
        self.assertEqual([[first, second], [first], [second]], requests)

    def test_a_reader_sees_two_of_three_linear_tasks_from_the_issue_description(self) -> None:
        row = issue()
        self.text_reply = (
            0,
            {
                "data": {
                    "issues": {
                        "nodes": [
                            {
                                "id": row["id"],
                                "updatedAt": UPDATED,
                                "description": "Open the garden.\n\nDone when\n---------\n"
                                "- [x] Hang the sign\n- [x] Test the latch\n- [ ] Unlock the gate",
                            }
                        ],
                        "pageInfo": {"hasNextPage": False},
                    }
                }
            },
            b"",
        )
        item = self.issue_text_payload()
        self.assertEqual("Open the garden.", item["summary"])
        self.assertEqual(
            [
                {"text": "Hang the sign", "checked": True},
                {"text": "Test the latch", "checked": True},
                {"text": "Unlock the gate", "checked": False},
            ],
            item["checklist"],
        )
        (call,) = self.text_calls
        self.assertEqual(["--workspace", "orchard-labs", "api"], call[1:4])
        self.assertEqual({"ids": [row["id"]]}, json.loads(call[6]))

    def test_a_reader_can_disable_linear_issue_text_without_losing_items(self) -> None:
        default = self.issue_text_payload()
        self.assertEqual(1, len(self.text_calls))
        self.text_calls.clear()
        self.responses["issue", "query"] = (
            0,
            [{**issue(), "description": "Incidental prose"}],
            b"",
        )
        disabled = self.issue_text_payload(issue_text=False)
        self.assertEqual([], self.text_calls)
        self.assertEqual(default, disabled)

    def test_a_reader_cannot_set_issue_text_to_a_string_or_number(self) -> None:
        for value in ("false", 0, None):
            with self.subTest(value=value):
                loaded = self.load([{**DECLARATION, "issue_text": value}])
                self.assertIsNone(loaded.settings)
                self.assertIn("invalid issue_text", loaded.detail or "")

    def test_a_reader_keeps_the_linear_item_when_its_text_read_is_incomplete(self) -> None:
        self.text_reply = (
            0,
            {
                "data": {
                    "issues": {
                        "nodes": [
                            {
                                "id": issue()["id"],
                                "updatedAt": UPDATED,
                                "description": "Partial prose.",
                            }
                        ],
                        "pageInfo": {"hasNextPage": True},
                    }
                }
            },
            b"",
        )
        incomplete = self.issue_text_payload()
        self.assertEqual("https://linear.app/orchard-labs/issue/ORC-3", incomplete["link"])
        self.assertNotIn("summary", incomplete)
        self.assertNotIn("checklist", incomplete)

    def test_a_reader_keeps_the_linear_item_without_a_stale_description(self) -> None:
        self.text_reply = (
            0,
            {
                "data": {
                    "issues": {
                        "nodes": [
                            {
                                "id": issue()["id"],
                                "updatedAt": "2024-04-08T00:00:00Z",
                                "description": "Stale prose.\n\n- [ ] Old task",
                            },
                        ],
                        "pageInfo": {"hasNextPage": False},
                    }
                }
            },
            b"",
        )
        item = self.issue_text_payload()
        self.assertEqual("https://linear.app/orchard-labs/issue/ORC-3", item["link"])
        self.assertNotIn("summary", item)
        self.assertNotIn("checklist", item)

    def test_a_reader_keeps_linear_items_when_returned_issue_ids_are_unverified(self) -> None:
        first, second, outside = (issue(i) for i in (3, 4, 5))
        self.responses["issue", "query"] = (0, [first, second], b"")
        without_text = publish._lanes(self.measurement(issue_text=False).lanes, {})
        for returned in (outside, first):
            with self.subTest(returned=returned["id"]):
                nodes = [
                    {
                        "id": row["id"],
                        "updatedAt": UPDATED,
                        "description": "Unverified prose.\n\n- [ ] Unverified task",
                    }
                    for row in (first, returned)
                ]
                self.text_reply = (
                    0,
                    {"data": {"issues": {"nodes": nodes, "pageInfo": {"hasNextPage": False}}}},
                    b"",
                )
                published = publish._lanes(self.measurement().lanes, {})
                self.assertEqual(without_text, published)
                for item in published:
                    self.assertNotIn("summary", item)
                    self.assertNotIn("checklist", item)

    def test_a_reader_keeps_every_linear_item_when_a_later_linear_text_batch_fails(self) -> None:
        self.responses["issue", "query"] = (0, [issue(i) for i in range(1, 22)], b"")

        for command_failure in (False, True):
            with self.subTest(command_failure=command_failure):

                def capped(
                    argv: list[str], command_failure: bool = command_failure, **options: Any
                ) -> subprocess.CompletedProcess[bytes]:
                    if tracker_cli.LINEAR_ISSUE_TEXT_QUERY in argv:
                        ids = json.loads(argv[-1])["ids"]
                        if self.text_calls:
                            self.text_reply = (
                                (1, b"", b"")
                                if command_failure
                                else (0, b" " * (tracker_cli.STDOUT_LIMIT + 1), b"")
                            )
                        else:
                            nodes = [
                                {
                                    "id": iid,
                                    "updatedAt": UPDATED,
                                    "description": "Normal paragraph.\n\n- [x] Normal task",
                                }
                                for iid in ids
                            ]
                            self.text_reply = (
                                0,
                                {
                                    "data": {
                                        "issues": {
                                            "nodes": nodes,
                                            "pageInfo": {"hasNextPage": False},
                                        }
                                    }
                                },
                                b"",
                            )
                    return self.run_cli(argv, **options)

                self.text_calls.clear()
                self.runner.side_effect = capped
                data = self.measurement()
                self.assertEqual(2, len(self.text_calls))
                published = publish._lanes(data.lanes, {})
                self.assertEqual(21, len(published))
                for item in published[:20]:
                    self.assertEqual("Normal paragraph.", item.pop("summary"))
                    self.assertEqual(
                        [{"text": "Normal task", "checked": True}], item.pop("checklist")
                    )
                self.assertNotIn("summary", published[20])
                self.assertNotIn("checklist", published[20])
                self.assertEqual(
                    publish._lanes(self.measurement(issue_text=False).lanes, {}), published
                )

    def test_a_reader_gets_only_complete_linear_dependency_pages(self) -> None:
        for length, kind, expected in (
            (0, "blocks", 0),
            (50, "related", 0),
            (50, "blocks", 20),
            (99, "blocks", 20),
            (100, "related", None),
            (100, "blocks", None),
            (101, "blocks", None),
            (1, "BLOCKS", None),
        ):
            with self.subTest(length=length, kind=kind):
                relations = [{"type": kind, "issue": issue(n)} for n in range(200, 200 + length)]
                self.responses["issue", "query"] = (
                    0,
                    [dict(issue(), inverseRelations=relations)],
                    b"",
                )
                (lane,) = publish._lanes(self.measurement().lanes, {})
                if expected is None:
                    self.assertNotIn("waitsOn", lane)
                    self.assertNotIn("waitsOnOmitted", lane)
                else:
                    self.assertEqual(expected, len(lane["waitsOn"]))
                    omitted = length - expected if kind == "blocks" else 0
                    self.assertEqual(omitted or None, lane.get("waitsOnOmitted"))

    def test_a_reader_gets_no_list_from_malformed_linear_relations_or_keys(self) -> None:
        malformed: tuple[object, ...] = (
            None,
            {},
            "",
            [{"type": "blocks", "issue": dict(issue(8), identifier="wrong")}],
        )
        for relations in malformed:
            with self.subTest(relations=relations):
                self.responses["issue", "query"] = (
                    0,
                    [dict(issue(), inverseRelations=relations)],
                    b"",
                )
                (lane,) = publish._lanes(self.measurement().lanes, {})
                self.assertNotIn("waitsOn", lane)
                self.assertNotIn("waitsOnOmitted", lane)

    def test_a_reader_gets_linear_dependency_cycles_without_self_edges(self) -> None:
        first, second = issue(1), issue(2)
        for blocker, valid in (
            (first, False),
            (dict(first, id=issue(30)["id"]), False),
            (dict(second, id=first["id"]), False),
            (second, True),
        ):
            with self.subTest(blocker=blocker["identifier"], identity=blocker["id"]):
                lanes = self.dependency_lanes(first, second, [blocker], self_edge=not valid)
                self.assertEqual([lanes[1]["id"]] if valid else None, lanes[0].get("waitsOn"))
                self.assertEqual([lanes[0]["id"]], lanes[1].get("waitsOn"))
                self.assertNotIn("waitsOnOmitted", lanes[0])

    def test_a_reader_gets_no_linear_list_when_blocker_uuid_or_key_disagrees(self) -> None:
        first, second, outside = issue(1), issue(2), issue(40)
        for blockers in (
            [dict(second, id=outside["id"])],
            [dict(outside, id=second["id"])],
            [outside, dict(outside, id=issue(41)["id"])],
            [outside, dict(outside, identifier="ORC-41")],
        ):
            with self.subTest(keys=[(r["identifier"], r["id"]) for r in blockers]):
                lane, _ = self.dependency_lanes(first, second, blockers)
                self.assertNotIn("waitsOn", lane)
                self.assertNotIn("waitsOnOmitted", lane)

    def dependency_lanes(
        self,
        first: dict[str, Any],
        second: dict[str, Any],
        blockers: list[dict[str, Any]],
        *,
        self_edge: bool = False,
    ) -> list[dict[str, Any]]:
        self.responses["issue", "query"] = (
            0,
            [
                dict(
                    first, inverseRelations=[{"type": "blocks", "issue": row} for row in blockers]
                ),
                dict(second, inverseRelations=[{"type": "blocks", "issue": first}]),
            ],
            b"",
        )
        data = self.measurement()
        if self_edge:
            self.assertIsNone(data.lanes[0].blockers)
        return publish._lanes(data.lanes, {})

    def test_a_reader_sees_both_linear_blockers_and_can_derive_three_reverse_edges(self) -> None:
        def relation(number: int, kind: str = "blocks") -> dict[str, Any]:
            row = issue(number)
            return {
                "id": str(UUID(int=number + 100)),
                "type": kind,
                "issue": {key: row[key] for key in ("id", "identifier", "state")},
            }

        rows = [
            issue(1),
            issue(2),
            dict(
                issue(3),
                inverseRelations=[relation(1), relation(2), relation(30, "related"), relation(40)],
            ),
            *(dict(issue(number), inverseRelations=[relation(3)]) for number in range(4, 7)),
            dict(issue(7), inverseRelations=[{"type": "blocks", "issue": None}]),
            dict(issue(8), inverseRelations=[relation(number) for number in range(100, 121)]),
        ]
        self.responses["issue", "query"] = (0, rows, b"")
        data = self.measurement()
        payload = publish._project(
            model.PlanModel(data.goals, (), (), (), (), data.lanes, (), (), None), {}
        )
        lanes = payload["lanes"]
        a, b, c, *_ = [row["id"] for row in lanes]
        self.assertEqual(
            [[], [], [a, b, "ORC-40"], [c], [c], [c]], [row.get("waitsOn") for row in lanes[:6]]
        )
        self.assertNotIn("waitsOn", lanes[6])
        self.assertEqual([f"ORC-{number}" for number in range(100, 120)], lanes[7].get("waitsOn"))
        self.assertEqual(1, lanes[7].get("waitsOnOmitted"))
        self.assertTrue(all("unblocks" not in row for row in lanes))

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
                fixture = self.work_map_replay()
                milestone = fixture["milestones"][0]
                view = fixture["views"][milestone["id"]]
                view["description"] = description
                self.milestone_details[milestone["id"]] = view
                payload = self.work_map_payload()
                step = next(
                    row for row in payload["goals"][0]["steps"] if row["name"] == "Star cards"
                )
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

    def test_a_reader_gets_all_linear_milestone_descriptions_in_one_call(self) -> None:
        fixture = self.work_map_replay()
        calls = []

        def run(argv: list[str], **options: Any) -> subprocess.CompletedProcess[bytes]:
            self.assertNotEqual(["milestone", "view"], argv[4:6])
            if argv[3] == "api" and "query ProjectMilestones" in argv[4]:
                calls.append(json.loads(argv[-1]))
                options["stdout"].write(
                    json.dumps(
                        milestone_descriptions(
                            fixture["project"]["id"], list(fixture["views"].values())
                        )
                    ).encode()
                )
                return subprocess.CompletedProcess(argv, 0)
            return self.run_cli(argv, **options)

        self.runner.side_effect = run
        steps = self.work_map_payload()["goals"][0]["steps"]
        self.assertEqual([{"id": fixture["project"]["id"]}], calls)
        self.assertEqual(
            [None, "Visitors can read planetarium.example", "Every card names a star.", None],
            [step["doneWhen"] for step in steps],
        )

    def test_a_reader_gets_linear_steps_in_manual_order_and_one_whole_goal_item(self) -> None:
        fixture = self.work_map_replay()
        chart = fixture["issues"][2]
        fixture["issues"].append(
            {
                **chart,
                "id": str(UUID(int=505)),
                "identifier": "PAP-5",
                "title": "Label the chart",
                "url": "https://linear.app/paper-planetarium/issue/pap-5/sample",
            }
        )
        payload = self.work_map_payload()
        (goal,) = payload["goals"]
        titles = {lane["id"]: lane["title"] for lane in payload["lanes"]}
        self.assertEqual(
            [
                (1, "Dome", None, ["Build the dome"]),
                (
                    2,
                    "Sky chart",
                    "Visitors can read planetarium.example",
                    ["Draw orbits", "Label the chart"],
                ),
                (3, "Star cards", "Every card names a star.", ["Make star cards"]),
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
        self.assertEqual(1, self.milestone_description_calls())

    def test_a_reader_keeps_linear_steps_when_the_description_page_is_incomplete(self) -> None:
        fixture = self.work_map_replay()
        project = {"id": fixture["project"]["id"]}
        milestones: list[dict[str, Any]] = [
            {
                "id": str(UUID(int=i + 1000)),
                "name": f"Milestone {i}",
                "project": project,
                "sortOrder": i,
                "targetDate": None,
            }
            for i in range(52)
        ]
        issues = [
            dict(
                issue(i + 1),
                url=f"https://linear.app/paper-planetarium/issue/orc-{i + 1}/sample",
                project=project,
                projectMilestone={"id": milestone["id"], "name": milestone["name"]},
            )
            for i, milestone in enumerate(milestones)
        ]
        self.responses["milestone", "list"] = (0, milestones, b"")
        self.responses["issue", "query"] = (0, issues, b"")
        self.milestone_details = {
            milestone["id"]: dict(milestone, description="Ready for visitors.")
            for milestone in milestones
        }
        payload = self.work_map_payload()
        steps = payload["goals"][0]["steps"]
        self.assertEqual(52, len(steps))
        self.assertEqual([None] * 52, [step["doneWhen"] for step in steps])
        self.assertEqual(1, self.milestone_description_calls())

    def test_a_reader_keeps_linear_steps_when_a_description_uses_the_remaining_time(self) -> None:
        self.work_map_replay()
        current_time = 100.0

        def clock() -> float:
            return current_time

        self.clock = clock

        def slow_descriptions(
            argv: list[str], **options: Any
        ) -> subprocess.CompletedProcess[bytes]:
            nonlocal current_time
            if tracker_cli.LINEAR_MILESTONE_QUERY in argv:
                current_time = options["cleanup_deadline"] + 0.01
                raise subprocess.TimeoutExpired(argv, options["timeout"])
            return self.run_cli(argv, **options)

        self.runner.side_effect = slow_descriptions
        payload = self.work_map_payload()
        steps = payload["goals"][0]["steps"]
        self.assertEqual(
            ["Dome", "Sky chart", "Star cards", "Across all steps"],
            [step["name"] for step in steps],
        )
        self.assertEqual([None] * 4, [step["doneWhen"] for step in steps])
        self.assertEqual(
            1,
            self.milestone_description_calls(),
        )

    def test_a_reader_gets_fractional_manual_order_and_stable_ties(self) -> None:
        fixture = self.work_map_replay()
        milestones = fixture["milestones"]
        milestones[0]["sortOrder"] = 10.5
        milestones[1]["sortOrder"] = 10.25
        milestones[2]["sortOrder"] = 10.5
        payload = self.work_map_payload()
        tied = sorted((milestones[0], milestones[2]), key=lambda row: row["id"])
        self.assertEqual(
            [milestones[1]["name"], *(row["name"] for row in tied), "Across all steps"],
            [step["name"] for step in payload["goals"][0]["steps"]],
        )

    def test_a_reader_gets_flat_linear_items_when_manual_order_is_boolean(self) -> None:
        fixture = self.work_map_replay()
        fixture["milestones"][0]["sortOrder"] = True
        payload = self.work_map_payload()
        self.assertEqual([], payload["goals"][0]["steps"])
        self.assertEqual(4, len(payload["lanes"]))

    def test_a_reader_keeps_linear_project_items_when_milestone_placement_is_unproved(self) -> None:
        for field in ("foreign", "missing", "order"):
            with self.subTest(field=field):
                fixture = self.work_map_replay()
                if field == "missing":
                    del fixture["issues"][0]["projectMilestone"]
                elif field == "foreign":
                    fixture["milestones"][0]["project"] = {"id": PROJECT}
                else:
                    del fixture["milestones"][0]["sortOrder"]
                payload = self.work_map_payload()
                self.assertEqual([], payload["goals"][0]["steps"])
                self.assertEqual(4, len(payload["lanes"]))

    def test_a_reader_gets_flat_items_when_linear_milestone_list_cannot_prove_placement(
        self,
    ) -> None:
        for mode in ("absent reference", "duplicate", "oversized", "nonfinite"):
            with self.subTest(mode=mode):
                fixture = self.work_map_replay()
                milestones = fixture["milestones"]
                if mode == "absent reference":
                    fixture["issues"][0]["projectMilestone"]["id"] = str(UUID(int=999))
                elif mode == "duplicate":
                    milestones.append(milestones[0].copy())
                elif mode == "oversized":
                    milestones.extend(
                        dict(milestones[0], id=str(UUID(int=1000 + i)))
                        for i in range(200 - len(milestones))
                    )
                else:
                    milestones[0]["sortOrder"] = float("inf")
                    encoded = json.dumps(milestones).replace("Infinity", "1e400").encode()
                    self.responses["milestone", "list"] = (0, encoded, b"")
                self.runner.reset_mock()
                payload = self.work_map_payload()
                self.assertEqual([], payload["goals"][0]["steps"])
                self.assertEqual(4, len(payload["lanes"]))
                self.assertFalse(self.milestone_description_calls())

    def test_a_reader_keeps_flat_linear_items_when_the_optional_list_times_out(self) -> None:
        self.work_map_replay()
        current_time = 100.0

        def clock() -> float:
            return current_time

        def slow_list(argv: list[str], **options: Any) -> subprocess.CompletedProcess[bytes]:
            nonlocal current_time
            if argv[4:6] == ["milestone", "list"]:
                current_time = options["deadline"] + 0.01
                raise subprocess.TimeoutExpired(argv, options["timeout"])
            return self.run_cli(argv, **options)

        self.clock = clock
        self.runner.side_effect = slow_list
        payload = self.work_map_payload(issue_text=False)
        self.assertEqual([], payload["goals"][0]["steps"])
        self.assertEqual(4, len(payload["lanes"]))
        self.assertEqual(3, self.runner.call_count)

    def test_a_reader_loses_only_the_linear_condition_when_a_view_is_unusable(self) -> None:
        for mode in ("foreign project", "missing description", "wrong description type"):
            with self.subTest(mode=mode):
                fixture = self.work_map_replay()
                identity = fixture["milestones"][0]["id"]
                view = fixture["views"][identity]
                if mode == "foreign project":
                    view["project"] = {"id": PROJECT}
                elif mode == "missing description":
                    del view["description"]
                else:
                    view["description"] = [view["description"]]
                self.milestone_details[identity] = view
                self.runner.reset_mock()
                payload = self.work_map_payload()
                steps = payload["goals"][0]["steps"]
                self.assertEqual(
                    ["Dome", "Sky chart", "Star cards", "Across all steps"],
                    [step["name"] for step in steps],
                )
                self.assertEqual(
                    [None, "Visitors can read planetarium.example", None, None],
                    [step["doneWhen"] for step in steps],
                )
                self.assertEqual(
                    1,
                    self.milestone_description_calls(),
                )

    def test_a_reader_keeps_linear_steps_when_the_refresh_command_or_byte_budget_is_spent(
        self,
    ) -> None:
        for call_cap, byte_cap, requests in (
            (3, tracker_cli.REFRESH_BYTES, 0),
            (tracker_cli.REFRESH_CALLS, 13_000, 1),
        ):
            with self.subTest(call_cap=call_cap, byte_cap=byte_cap):
                self.work_map_replay()
                for view in self.milestone_details.values():
                    view["description"] = "Ready. " + "D" * 5500
                self.runner.reset_mock()
                with (
                    mock.patch.object(tracker_cli, "REFRESH_CALLS", call_cap),
                    mock.patch.object(tracker_cli, "REFRESH_BYTES", byte_cap),
                ):
                    payload = self.work_map_payload()
                self.assertEqual(4, len(payload["lanes"]))
                steps = payload["goals"][0]["steps"]
                self.assertEqual(4, len(steps))
                self.assertEqual([None] * 4, [step["doneWhen"] for step in steps])
                self.assertEqual(requests, self.milestone_description_calls())

    def test_a_reader_gets_a_flat_linear_milestone_or_project_without_milestones(self) -> None:
        cases = Path(__file__).with_name("fixtures") / "work-map"
        for file in ("linear-project-milestone.json", "linear-project-without-milestones.json"):
            with self.subTest(file=file):
                case = json.loads((cases / file).read_bytes())
                fixture = self.work_map_replay()
                row = fixture["issues"][1]
                row["title"] = case["issues"][0]["id"]
                fields = {}
                if case["issues"][0]["milestone"] is None:
                    row["projectMilestone"] = None
                else:
                    name = case["source"]["milestone"]
                    fixture["milestones"][1]["name"] = name
                    row["projectMilestone"]["name"] = name
                    fields = {"kind": "milestone", "milestone": name}
                self.responses["issue", "query"] = (0, [row], b"")
                self.runner.reset_mock()
                payload = self.work_map_payload(**fields)
                self.assertEqual(case["expected"]["steps"], payload["goals"][0]["steps"])
                self.assertEqual(
                    case["expected"]["items"], [lane["title"] for lane in payload["lanes"]]
                )
                calls = [call.args[0][4:6] for call in self.runner.call_args_list]
                self.assertNotIn(["milestone", "view"], calls)
                self.assertEqual(int(bool(fields)), calls.count(["milestone", "list"]))

    def test_settings_validate_linear_selectors_and_status_word_map(self) -> None:
        self.assertIsNotNone(self.load([DECLARATION]).settings)
        self.assertIsNotNone(
            self.load(
                [
                    DECLARATION,
                    {
                        **DECLARATION,
                        "kind": "milestone",
                        "milestone": MILESTONE,
                        "words": {"On hold": "waiting"},
                    },
                ]
            ).settings
        )
        for invalid in (
            {"workspace": "--help"},
            {"workspace": "other workspace"},
            {"project": "--web"},
            {"project": "Orchard\nInventory"},
            {"kind": "milestone"},
            {"milestone": "Spring Survey"},
            {"kind": "milestone", "milestone": "--help"},
            {"words": {"Ready": "invented"}},
            {"words": {"Ready": "blocked", "ready": "done"}},
            {"argv": ["issue", "delete"]},
        ):
            with self.subTest(invalid=invalid):
                self.assertEqual(settings.MALFORMED, self.load([{**DECLARATION, **invalid}]).reason)
        self.assertEqual(settings.MALFORMED, self.load([DECLARATION, DECLARATION]).reason)
        self.runner.assert_not_called()

    def test_ask_rule_replays_project_and_milestone_with_one_fixed_viewer_read(self) -> None:
        rows = [
            ask_issue(3),
            ask_issue(4, kind="completed"),
            ask_issue(5, kind="canceled"),
            ask_issue(6, kind="duplicate"),
            ask_issue(7, assignee=OTHER_ID),
            {**ask_issue(8, assignee=None), "title": "Ask @Surveyor about the north plot"},
            ask_issue(9, label=None, name="Waiting"),
            ask_issue(10, label=ASK_LABEL.upper()),
            ask_issue(11, kind="started", name="Finished checklist"),
        ]
        self.responses["issue", "query"] = (0, rows, b"")
        viewer_argv = [str(self.binary), "--workspace", "orchard-labs", "api", VIEWER_QUERY]
        for scope in ({}, {"kind": "milestone", "milestone": MILESTONE}):
            with self.subTest(scope=scope):
                self.runner.reset_mock()
                result = self.measurement(
                    **scope,
                    ask_labels=[ASK_LABEL],
                    words={"Finished checklist": "done", "Waiting": "waiting"},
                )
                read = result.ask_read
                self.assertIsNotNone(read)
                assert read is not None
                self.assertEqual(
                    ["Catalogue orchard plot 3", "Catalogue orchard plot 11"],
                    [ask.lane.goal for ask in read.issues if ask.matches((ASK_LABEL,))],
                )
                (call,) = [
                    call for call in self.runner.call_args_list if VIEWER_QUERY in call.args[0]
                ]
                self.assertEqual(viewer_argv, call.args[0])
                self.assertEqual(b"", call.kwargs["input"])
                self.assertEqual(
                    {"LINEAR_API_KEY": "", "LINEAR_IGNORE_ENV_FILE": "1"},
                    {
                        key: value
                        for key, value in call.kwargs["env"].items()
                        if key.upper().startswith("LINEAR_")
                    },
                )

    def test_missing_malformed_or_failed_viewer_leaves_membership_but_no_ask_measurement(
        self,
    ) -> None:
        self.responses["issue", "query"] = (0, [ask_issue()], b"")
        responses: tuple[tuple[int, object, bytes], ...] = (
            (0, {"data": {}}, b""),
            (0, {"data": {"viewer": None}}, b""),
            (0, {"data": {"viewer": {"id": "bad-id"}}}, b""),
            (0, {**VIEWER_RESPONSE, "errors": [{"message": "incomplete"}]}, b""),
            (4, VIEWER_RESPONSE, b"No usable API key"),
        )
        for response in responses:
            with self.subTest(response=response):
                self.responses["api", VIEWER_QUERY] = response
                result = self.measurement(ask_labels=[ASK_LABEL])
                self.assertEqual(1, len(result.lanes))
                self.assertIsNone(result.ask_read)

    def test_viewer_timeout_keeps_completed_membership(self) -> None:
        self.responses["issue", "query"] = (0, [ask_issue()], b"")

        def check_membership(membership_at: float) -> None:
            now = 100.0
            viewer_deadlines: list[float] = []

            def run(argv: list[str], **options: Any) -> subprocess.CompletedProcess[bytes]:
                nonlocal now
                if argv[4:6] == ["issue", "query"]:
                    now = membership_at
                if argv[3] == "api":
                    now = options["deadline"]
                    viewer_deadlines.append(now)
                return self.run_cli(argv, **options)

            refresh = tracker_refresh.TrackerRefresh(
                clock=lambda: now, environ=self.environ, runner=run
            )
            source = tracker_source.declaration({**DECLARATION, "ask_labels": [ASK_LABEL]})
            result = refresh._measure(source, tracker_refresh._Flight(threading.Event()), 108.0)
            self.assertIsNotNone(result.data, result.reason)
            assert result.data is not None
            self.assertEqual(1, len(result.data.goals))
            self.assertEqual(1, len(result.data.lanes))
            self.assertIsNone(result.data.ask_read)
            if membership_at == 106.0:
                (deadline,) = viewer_deadlines
                self.assertLess(deadline, 108.0)
            else:
                self.assertEqual([], viewer_deadlines)

        for membership_at in (106.0, 107.9):
            with self.subTest(membership_at=membership_at):
                check_membership(membership_at)

    def test_a_viewer_query_refuses_a_missing_workspace(self) -> None:
        self.responses["api", VIEWER_QUERY] = (
            4,
            b"",
            b"Workspace 'orchard-labs' not found in credentials",
        )
        source = tracker_source.declaration({**DECLARATION, "ask_labels": [ASK_LABEL]})
        child = tracker_cli.TrackerCLI(
            source, deadline=time.monotonic() + 8, environ=self.environ, runner=self.runner
        )
        with self.assertRaises(tracker_cli.TrackerError) as raised:
            child.read_json(("--workspace", "orchard-labs", "api", VIEWER_QUERY))
        self.assertEqual(tracker_cli.Reason.UNKNOWN_WORKSPACE, raised.exception.reason)
        self.runner.assert_called_once()
        self.assertEqual("", self.runner.call_args.kwargs["env"]["LINEAR_API_KEY"])

    def test_malformed_issue_ask_fields_withdraw_the_whole_ask_read(self) -> None:
        for field, values in (
            ("assignee", [..., "someone", {}, {"id": "bad-id"}]),
            ("labels", [..., None, {}, [None], [{"name": " "}]]),
            ("state", [{"type": "unknown", "name": "Unfamiliar workflow state"}]),
        ):
            for value in values:
                with self.subTest(field=field, value=value):
                    row = ask_issue(4, kind="completed")
                    if value is ...:
                        del row[field]
                    else:
                        row[field] = value
                    self.responses["issue", "query"] = (0, [ask_issue(), row], b"")
                    result = self.measurement(ask_labels=[ASK_LABEL])
                    self.assertEqual(2, len(result.lanes))
                    self.assertIsNone(result.ask_read)

    def test_partial_issue_read_cannot_publish_asks(self) -> None:
        self.responses["issue", "query"] = (
            0,
            {"data": [ask_issue()], "errors": [{"message": "incomplete"}]},
            b"",
        )
        self.assert_unmeasured("partial-result", ask_labels=[ASK_LABEL])

    def test_project_membership_and_dates_replay_with_exact_read_only_argv(self) -> None:
        self.responses["project", "view"] = (0, {**PROJECT_ROW, "completedAt": COMPLETED}, b"")
        self.responses["issue", "query"] = (
            0,
            [issue(), {**issue(4, kind="completed"), "projectMilestone": None}],
            b"",
        )
        result = self.measurement()
        (goal,) = result.goals
        self.assertEqual("Orchard Inventory", goal.title)
        self.assertEqual(model.ItemDate("Target", TARGET), goal.origin.date)
        self.assertEqual(
            [("Updated", UPDATED), ("Completed", COMPLETED)],
            [(date.label, date.value) for date in goal.origin.additional_dates],
        )
        self.assertEqual(tuple(lane.slug for lane in result.lanes), goal.lanes)
        self.assertEqual(
            [("not_started", (goal.id,)), ("done", (goal.id,))],
            [(lane.state, lane.serves) for lane in result.lanes],
        )
        self.assertEqual(model.ItemDate("Updated", UPDATED), result.lanes[0].date)
        self.assertEqual((), result.lanes[1].additional_dates)
        root = [str(self.binary), "--workspace", "orchard-labs", "--no-input"]
        self.assertEqual(
            [
                [*root, "project", "view", "Orchard Inventory", "--json", "--no-pager"],
                [
                    *root,
                    "issue",
                    "query",
                    "--project",
                    PROJECT,
                    "--all-teams",
                    "--limit",
                    "201",
                    "--json",
                    "--no-pager",
                ],
                [*root, "milestone", "list", "--project", PROJECT, "--limit", "all", "--json"],
                [
                    str(self.binary),
                    "--workspace",
                    "orchard-labs",
                    "api",
                    tracker_cli.LINEAR_MILESTONE_QUERY,
                    "--variables-json",
                    json.dumps({"id": PROJECT}),
                ],
            ],
            [
                call.args[0]
                for call in self.runner.call_args_list
                if call.args[0] not in self.text_calls
            ],
        )
        for call in self.runner.call_args_list:
            env = call.kwargs["env"]
            self.assertEqual(
                {"LINEAR_API_KEY": "", "LINEAR_IGNORE_ENV_FILE": "1"},
                {key: value for key, value in env.items() if key.upper().startswith("LINEAR_")},
            )
            self.assertEqual(str(self.root), env["HOME"])
            self.assertEqual(b"", call.kwargs["input"])

    def test_milestone_membership_dates_and_lane_identity_replay(self) -> None:
        project = self.measurement()
        self.runner.reset_mock()
        self.responses["issue", "query"] = (
            0,
            [
                {
                    **issue(),
                    "title": "Renamed orchard survey",
                    "identifier": "TREES-39",
                    "dueDate": "2024-04-17",
                    "completedAt": COMPLETED,
                }
            ],
            b"",
        )
        result = self.measurement(kind="milestone", milestone="Spring Survey")
        (goal,) = result.goals
        (lane,) = result.lanes
        self.assertEqual("Spring Survey", goal.title)
        self.assertEqual(model.ItemDate("Target", "2024-04-30"), goal.origin.date)
        self.assertEqual(project.lanes[0].slug, lane.slug)
        self.assertTrue(grammar.is_safe_lane_id(lane.slug))
        self.assertEqual((lane.slug,), goal.lanes)
        self.assertEqual((goal.id,), lane.serves)
        self.assertEqual(
            (model.ItemDate("Due", "2024-04-17"), model.ItemDate("Completed", COMPLETED)),
            lane.additional_dates,
        )
        root = [str(self.binary), "--workspace", "orchard-labs", "--no-input"]
        self.assertEqual(
            [
                [*root, "project", "view", "Orchard Inventory", "--json", "--no-pager"],
                [*root, "milestone", "list", "--project", PROJECT, "--limit", "all", "--json"],
                [
                    *root,
                    "issue",
                    "query",
                    "--project",
                    PROJECT,
                    "--milestone",
                    MILESTONE,
                    "--all-teams",
                    "--limit",
                    "201",
                    "--json",
                    "--no-pager",
                ],
            ],
            [
                call.args[0]
                for call in self.runner.call_args_list
                if call.args[0] not in self.text_calls
            ],
        )
        self.assertEqual(
            goal.id, self.measurement(kind="milestone", milestone=MILESTONE).goals[0].id
        )
        self.responses["project", "view"] = (
            0,
            {**PROJECT_ROW, "url": "https://linear.app/second-orchard/project/orchard-inventory"},
            b"",
        )
        self.responses["issue", "query"] = (
            0,
            [{**issue(), "url": "https://linear.app/second-orchard/issue/orc-3/catalogue-plot"}],
            b"",
        )
        self.assertNotEqual(lane.slug, self.measurement(workspace="second-orchard").lanes[0].slug)

    def test_cli_response_shapes_replay_project_and_filtered_milestone(self) -> None:
        selector = {
            "workspace": "lantern-fieldwork",
            "project": "https://linear.app/lantern-fieldwork/project/lantern-field-guide-de70ba5e12e9/overview",
        }
        for command, filename in (
            (("project", "view"), "project.json"),
            (("milestone", "list"), "milestones.json"),
            (("issue", "query"), "issues.json"),
        ):
            self.responses[command] = (0, (FIXTURES / filename).read_bytes(), b"")

        project = self.measurement(**selector)
        self.assertEqual("Lantern Field Guide", project.goals[0].title)
        self.assertEqual(
            ["Trace the ridge path", "File the lantern map", "Index the survey notes"],
            [lane.goal for lane in project.lanes],
        )
        self.assertEqual(["running", "done", "not_started"], [lane.state for lane in project.lanes])
        self.assertEqual(
            model.ItemDate("Updated", "2024-03-22T16:52:47.128Z"), project.lanes[0].date
        )
        self.assertTrue(all(not lane.additional_dates for lane in project.lanes))

        self.responses["issue", "query"] = (
            0,
            (FIXTURES / "milestone-issues.json").read_bytes(),
            b"",
        )
        milestone = self.measurement(**selector, kind="milestone", milestone="Trail Markers")
        self.assertEqual("Trail Markers", milestone.goals[0].title)
        self.assertEqual(model.ItemDate("Target", "2024-04-11"), milestone.goals[0].origin.date)
        self.assertEqual(tuple(lane.slug for lane in project.lanes[:2]), milestone.goals[0].lanes)
        self.assertEqual(milestone.goals[0].lanes, tuple(lane.slug for lane in milestone.lanes))
        self.assertTrue(all(lane.serves == (milestone.goals[0].id,) for lane in milestone.lanes))

    def test_project_url_must_prove_workspace_before_requesting_issues(self) -> None:
        self.responses["issue", "query"] = (0, [], b"")
        for url in (
            None,
            "https://linear.app/elsewhere/project/orchard-inventory",
            "https://linear.app/orchard-labs/issue/orc-3",
            "http://linear.app/orchard-labs/project/orchard-inventory",
            "https://linear.app.example.test/orchard-labs/project/orchard-inventory",
            "https://user@linear.app/orchard-labs/project/orchard-inventory",
            "https://linear.app/orchard-labs/project/",
        ):
            with self.subTest(url=url):
                self.runner.reset_mock()
                row = {key: value for key, value in PROJECT_ROW.items() if key != "url"}
                if url is not None:
                    row["url"] = url
                self.responses["project", "view"] = (0, row, b"")
                self.assert_unmeasured("partial-result")
                self.assertEqual(1, self.runner.call_count)

    def test_project_uuid_cannot_match_a_different_projects_name(self) -> None:
        self.responses["project", "view"] = (
            0,
            {**PROJECT_ROW, "id": NEXT_MILESTONE, "name": PROJECT},
            b"",
        )
        self.responses["issue", "query"] = (0, [], b"")
        self.assert_unmeasured("partial-result", project=PROJECT)
        self.assertEqual(1, self.runner.call_count)

    def test_milestone_uuid_cannot_match_a_different_milestones_name(self) -> None:
        self.responses["milestone", "list"] = (0, [{**MILESTONES[1], "name": MILESTONE}], b"")
        self.responses["issue", "query"] = (0, [], b"")
        self.assert_unmeasured("not-found-or-inaccessible", kind="milestone", milestone=MILESTONE)
        self.assertEqual(2, self.runner.call_count)

    def test_project_url_binds_to_declared_workspace_and_returned_slug_id(self) -> None:
        prefix = "https://linear.app/orchard-labs/project/"
        slug_id = PROJECT_ROW["slugId"]
        expected = self.measurement(project=slug_id)
        self.assertEqual(
            expected, self.measurement(project=f"{prefix}orchard-inventory-{slug_id}/overview")
        )
        self.assertEqual(expected, self.measurement(project=f"{prefix}{slug_id}"))
        for selector in (
            f"https://linear.app/elsewhere/project/orchard-inventory-{slug_id}/overview",
            f"https://linear.app/orchard-labs/issue/orchard-inventory-{slug_id}",
            f"{prefix}orchard-inventory-ff00ff00ff00/overview",
        ):
            with self.subTest(selector=selector):
                self.assert_unmeasured("partial-result", project=selector)

    def test_bare_project_selector_requires_exact_name_or_slug_id(self) -> None:
        self.responses["project", "view"] = (0, {**PROJECT_ROW, "identifier": "ORCHARD-7"}, b"")
        self.assertEqual("Orchard Inventory", self.measurement().goals[0].title)
        loaded = self.load([DECLARATION, {**DECLARATION, "project": "orchard inventory"}])
        self.assertIsNotNone(loaded.settings, loaded.reason)
        for selector in ("orchard inventory", "ORCHARD-7", str(PROJECT_ROW["slugId"]).upper()):
            with self.subTest(selector=selector):
                self.assert_unmeasured("partial-result", project=selector)

    def test_every_issue_url_must_prove_workspace_membership(self) -> None:
        for url in (
            None,
            "https://linear.app/elsewhere/issue/orc-4",
            "https://linear.app/orchard-labs/project/orchard-inventory",
            "https://other.example.test/orchard-labs/issue/orc-4",
        ):
            with self.subTest(url=url):
                row = issue(4)
                del row["url"]
                if url is not None:
                    row["url"] = url
                self.responses["issue", "query"] = (0, [issue(), row], b"")
                self.assert_unmeasured("partial-result")

    def test_word_map_overrides_state_type_and_unknown_states_stay_explicit(self) -> None:
        types = ("backlog", "triage", "unstarted", "started", "completed", "canceled", "extension")
        rows = [issue(i, kind=kind) for i, kind in enumerate(types, 1)]
        rows.extend([issue(8, kind="started", name="ON HOLD"), issue(9, name="Equipment missing")])
        self.responses["issue", "query"] = (0, rows, b"")
        lanes = self.measurement(words={"On hold": "waiting", "Equipment missing": "blocked"}).lanes
        self.assertEqual(
            [
                "not_started",
                "not_started",
                "not_started",
                "running",
                "done",
                "dropped",
                "Status not recognised",
                "waiting",
                "blocked",
            ],
            [lane.state for lane in lanes],
        )

    def test_duplicate_issues_are_dropped_unless_the_word_map_overrides_them(self) -> None:
        self.responses["issue", "query"] = (0, [issue(kind="duplicate", name="Duplicate")], b"")
        self.assertEqual("dropped", self.measurement().lanes[0].state)
        self.assertEqual("waiting", self.measurement(words={"duplicate": "waiting"}).lanes[0].state)

    def test_titles_and_provenance_keep_only_admitted_text_and_link_hosts(self) -> None:
        token = "lin_api_" + "7b" * 24
        title = "Survey https://field.example.test/private/plot?token=hidden"
        self.responses["project", "view"] = (0, {**PROJECT_ROW, "name": title}, b"")
        self.responses["issue", "query"] = (
            0,
            [{**issue(), "title": f"{title} {token}"}],
            b"",
        )
        data = self.measurement(project=PROJECT)
        self.assertEqual("https://linear.app", data.goals[0].origin.source.path)
        self.assertEqual("https://linear.app", data.lanes[0].source.path)
        plan = model.PlanModel(data.goals, (), (), (), (), data.lanes, (), (), None)
        payload = publish._project(plan, {})
        self.assertIn("field.example.test", payload["goals"][0]["title"])
        self.assertIn(patterns.SECRET_MARKER, payload["lanes"][0]["title"])
        # The issue's link is rebuilt from its key: the tracker's own URL and title slug stay out.
        self.assertEqual("https://linear.app/orchard-labs/issue/ORC-3", payload["lanes"][0]["link"])
        wire = json.dumps(payload).replace(payload["lanes"][0]["link"], "")
        for private in ("/private/plot", "token=hidden", "/orchard-labs/", "catalogue-plot", token):
            self.assertNotIn(private, wire)
            self.assertNotIn(private, repr(data))

    def test_cli_failures_with_forged_complete_stdout_are_unmeasured(self) -> None:
        for code, error, reason in (
            (4, b'Workspace "another-orchard" not found in credentials', "unknown-workspace"),
            (4, b"No usable API key", "signed-out"),
            (1, b"No default team configured and no team scope provided", "missing-team-scope"),
            (3, b"Cannot find the selected item", "not-found-or-inaccessible"),
            (1, b"GraphQL returned partial data", "partial-result"),
        ):
            with self.subTest(code=code, error=error):
                self.responses["issue", "query"] = (code, [issue()], error)
                self.assert_unmeasured(reason)
        self.responses["issue", "query"] = (1, b"", b"GraphQL returned partial data")
        self.assert_unmeasured("partial-result")

    def test_missing_or_mismatched_membership_and_partial_results_are_unmeasured(self) -> None:
        no_milestone = issue()
        del no_milestone["projectMilestone"]
        for rows, stderr in (
            ([issue(), no_milestone], b""),
            ([{**issue(), "project": {"id": NEXT_MILESTONE}}], b""),
            ([{**issue(), "projectMilestone": None}], b""),
            ([issue(), issue()], b""),
            ({"data": [issue()], "errors": [{"message": "unavailable"}]}, b""),
            ([issue()], b"Partial result"),
        ):
            with self.subTest(rows=rows, stderr=stderr):
                self.responses["issue", "query"] = (0, rows, stderr)
                self.assert_unmeasured("partial-result", kind="milestone", milestone=MILESTONE)

    def test_refuses_invalid_project_id_before_reusing_it_in_argv(self) -> None:
        self.responses["project", "view"] = (0, {**PROJECT_ROW, "id": "--web"}, b"")
        self.responses["issue", "query"] = (0, [], b"")
        self.assert_unmeasured("unreadable-output")
        self.assertEqual(1, self.runner.call_count)

    def test_refuses_invalid_milestone_id_before_reusing_it_in_argv(self) -> None:
        row = {**MILESTONES[0], "id": "../bad"}
        self.responses["milestone", "list"] = (0, [row], b"")
        self.responses["issue", "query"] = (0, [], b"")
        self.assert_unmeasured("unreadable-output", kind="milestone", milestone=row["name"])
        self.assertEqual(2, self.runner.call_count)

    def test_unrelated_project_cannot_confirm_empty_membership(self) -> None:
        self.responses["issue", "query"] = (0, [], b"")
        self.assert_unmeasured("partial-result", project="Other project")
        self.assertEqual(1, self.runner.call_count)

    def test_milestones_must_belong_to_the_resolved_project(self) -> None:
        row = {**MILESTONES[0], "project": {"id": NEXT_MILESTONE}}
        self.responses["milestone", "list"] = (0, [row], b"")
        self.assert_unmeasured("partial-result", kind="milestone", milestone=MILESTONE)

    def test_duplicate_milestone_id_is_refused_even_for_unselected_rows(self) -> None:
        first, other = MILESTONES
        self.responses["milestone", "list"] = (0, [first, other, other], b"")
        self.assert_unmeasured("partial-result", kind="milestone", milestone=MILESTONE)

    def test_ambiguous_milestone_name_is_refused(self) -> None:
        first, other = MILESTONES
        self.responses["milestone", "list"] = (0, [first, {**other, "name": "SPRING SURVEY"}], b"")
        self.assert_unmeasured("partial-result", kind="milestone", milestone="Spring Survey")

    def test_project_object_with_errors_is_incomplete(self) -> None:
        self.responses["project", "view"] = (
            0,
            {**PROJECT_ROW, "errors": [{"message": "unavailable"}]},
            b"",
        )
        self.assert_unmeasured("partial-result")

    def test_calendar_dates_must_use_canonical_format(self) -> None:
        self.responses["project", "view"] = (0, {**PROJECT_ROW, "targetDate": "20240517"}, b"")
        self.assert_unmeasured("unreadable-output")

    def test_nonzero_exit_with_stdout_is_partial_without_a_provider_diagnostic(self) -> None:
        self.responses["issue", "query"] = (1, [], b"generic failure")
        self.assert_unmeasured("partial-result")

    def test_invalid_output_and_dates_are_unmeasured(self) -> None:
        malformed: tuple[object, ...] = (
            b'[{"id":',
            {},
            [None],
            [{**issue(), "updatedAt": "2024-02-30"}],
        )
        for rows in malformed:
            with self.subTest(rows=rows):
                self.responses["issue", "query"] = (0, rows, b"")
                self.assert_unmeasured("unreadable-output")

    def test_project_and_issue_require_nonblank_titles_and_valid_updated_at(self) -> None:
        for field, value in (
            ("name", "   "),
            ("updatedAt", None),
            ("updatedAt", "2024-02-30T10:00:00Z"),
        ):
            with self.subTest(project_field=field, value=value):
                self.runner.reset_mock()
                self.responses["project", "view"] = (0, {**PROJECT_ROW, field: value}, b"")
                self.assert_unmeasured("unreadable-output", project=PROJECT)
                self.assertEqual(1, self.runner.call_count)

        self.responses["project", "view"] = (0, PROJECT_ROW, b"")
        for field, value in (
            ("title", "   "),
            ("updatedAt", None),
            ("updatedAt", "2024-02-30T10:00:00Z"),
        ):
            with self.subTest(issue_field=field, value=value):
                self.responses["issue", "query"] = (0, [{**issue(), field: value}], b"")
                self.assert_unmeasured("unreadable-output")

    def test_milestone_rejects_malformed_parent_before_fetching_milestones(self) -> None:
        for field, value in (
            ("name", "  "),
            ("name", None),
            ("updatedAt", None),
            ("targetDate", "2024-02-30"),
            ("completedAt", 123),
        ):
            with self.subTest(field=field, value=value):
                self.runner.reset_mock()
                self.responses["project", "view"] = (0, {**PROJECT_ROW, field: value}, b"")
                self.assert_unmeasured(
                    "unreadable-output", project=PROJECT, kind="milestone", milestone=MILESTONE
                )
                self.assertEqual(1, self.runner.call_count)

    def test_milestone_rejects_malformed_rows_even_when_unselected(self) -> None:
        for index in (0, 1):
            for field, value in (("name", "  "), ("targetDate", "2024-02-30")):
                with self.subTest(index=index, field=field):
                    self.runner.reset_mock()
                    rows = list(MILESTONES)
                    rows[index] = {**rows[index], field: value}
                    self.responses["milestone", "list"] = (0, rows, b"")
                    self.assert_unmeasured(
                        "unreadable-output", kind="milestone", milestone=MILESTONE
                    )
                    self.assertEqual(2, self.runner.call_count)

    def test_target_and_completion_dates_can_be_null(self) -> None:
        self.responses["project", "view"] = (0, {**PROJECT_ROW, "targetDate": None}, b"")
        self.responses["issue", "query"] = (
            0,
            [{**issue(), "completedAt": None, "dueDate": None}],
            b"",
        )
        result = self.measurement()
        self.assertIsNone(result.goals[0].origin.date)
        self.assertEqual(
            (model.ItemDate("Updated", UPDATED),), result.goals[0].origin.additional_dates
        )
        self.assertEqual((), result.lanes[0].additional_dates)

        self.responses["issue", "query"] = (0, [], b"")
        milestone = self.measurement(kind="milestone", milestone=NEXT_MILESTONE).goals[0]
        self.assertIsNone(milestone.origin.date)
        self.assertEqual((), milestone.origin.additional_dates)

    def test_row_cap_keeps_only_the_first_200_verified_issues(self) -> None:
        for count in (199, 200, 201):
            with self.subTest(count=count):
                self.responses["issue", "query"] = (0, [issue(i) for i in range(1, count + 1)], b"")
                result = self.measurement()
                self.assertEqual(
                    [str(UUID(int=n)) for n in range(1, min(200, count) + 1)],
                    [lane.tracker_issue_id for lane in result.lanes],
                )
                self.assertEqual(200 if count > 200 else None, result.goals[0].item_cap)

    def test_capped_issues_leave_tracker_asks_unmeasured(self) -> None:
        rows = [ask_issue(1), *(issue(n) for n in range(2, 202))]
        self.responses["issue", "query"] = (0, rows, b"")
        data = self.measurement(ask_labels=[ASK_LABEL])
        self.assertEqual(200, data.goals[0].item_cap)
        self.assertIsNone(data.ask_read)
        self.assertFalse(any(VIEWER_QUERY in call.args[0] for call in self.runner.call_args_list))

    def test_an_invalid_overflow_witness_leaves_the_source_unmeasured(self) -> None:
        prefix = [issue(n) for n in range(1, 201)]
        for rows, reason in (
            ([None], "unreadable-output"),
            ([{}], "partial-result"),
            ([issue(1)], "partial-result"),
            ([{**issue(201), "project": {"id": str(UUID(int=999))}}], "partial-result"),
            ([{**issue(201), "projectMilestone": {"id": NEXT_MILESTONE}}], "partial-result"),
            ([issue(201), issue(202)], "limit-exceeded"),
        ):
            with self.subTest(rows=rows):
                self.responses["issue", "query"] = (0, [*prefix, *rows], b"")
                self.assert_unmeasured(reason, kind="milestone", milestone=MILESTONE)

    def test_complete_empty_membership_is_measured_and_absent_milestone_is_not(self) -> None:
        self.responses["issue", "query"] = (0, [], b"")
        result = self.measurement()
        self.assertEqual((), result.goals[0].lanes)
        self.assertEqual((), result.lanes)
        self.assert_unmeasured(
            "not-found-or-inaccessible", kind="milestone", milestone="Autumn Survey"
        )

    ADDRESS_SELECTOR: ClassVar[dict[str, str]] = {
        "workspace": "lantern-fieldwork",
        "project": "https://linear.app/lantern-fieldwork/project/lantern-field-guide-de70ba5e12e9/overview",
    }

    def replay_fixtures(self) -> None:
        for command, filename in (
            (("project", "view"), "project.json"),
            (("milestone", "list"), "milestones.json"),
            (("issue", "query"), "issues.json"),
        ):
            self.responses[command] = (0, (FIXTURES / filename).read_bytes(), b"")

    def test_captured_project_and_milestone_link_to_the_project_by_its_slug_id(self) -> None:
        self.replay_fixtures()
        project_page = model.Address(
            "linear.app", ("lantern-fieldwork", "project", "de70ba5e12e9"), ("lantern-fieldwork",)
        )
        project = self.measurement(**self.ADDRESS_SELECTOR)
        self.assertEqual(project_page, project.source_address)
        self.assertEqual(
            [
                model.IssueRef("linear", "lantern-fieldwork", key)
                for key in ("LANT-51", "LANT-52", "LANT-53")
            ],
            [lane.issue for lane in project.lanes],
        )
        self.responses["issue", "query"] = (
            0,
            (FIXTURES / "milestone-issues.json").read_bytes(),
            b"",
        )
        milestone = self.measurement(
            **self.ADDRESS_SELECTOR, kind="milestone", milestone="Trail Markers"
        )
        # A milestone has no page of its own; its source opens the project it belongs to.
        self.assertEqual(project_page, milestone.source_address)

    def test_an_issue_key_is_kept_only_when_its_address_agrees(self) -> None:
        for identifier, expected in (
            ("ORC-3", model.IssueRef("linear", "orchard-labs", "ORC-3")),
            ("ORC-4", None),
            ("orc-3", None),
            ("ORC-03", None),
            ("ORC-3/../x", None),
            (None, None),
            (3, None),
        ):
            with self.subTest(identifier=identifier):
                row = issue()
                if identifier is None:
                    del row["identifier"]
                else:
                    row["identifier"] = identifier
                self.responses["issue", "query"] = (0, [row], b"")
                data = self.measurement()
                self.assertEqual(1, len(data.lanes))
                self.assertEqual(expected, data.lanes[0].issue)

    def test_an_issue_carries_the_repositories_its_source_lists_for_branch_keys(self) -> None:
        (plain,) = self.measurement().lanes
        self.assertIsNone(plain.issue and plain.issue.branch_repos)
        (listed,) = self.measurement(branch_repos=["Paper-Kite/Atlas"]).lanes
        self.assertEqual(
            model.IssueRef("linear", "orchard-labs", "ORC-3", ("paper-kite/atlas",)), listed.issue
        )

    def test_a_project_address_needs_a_slug_id_its_own_url_ends_with(self) -> None:
        url = "https://linear.app/orchard-labs/project/orchard-inventory-25fb972bc19d"
        for slug_id, project_url, linked in (
            ("25fb972bc19d", url, True),
            ("25fb972bc19d", url + "/overview", True),
            ("25fb972bc19d", "https://linear.app/orchard-labs/project/orchard-inventory", False),
            ("orchard-inventory", url, False),
            ("25FB972BC19D", url, False),
            (None, url, False),
        ):
            with self.subTest(slug_id=slug_id, url=project_url):
                row = {**PROJECT_ROW, "url": project_url}
                if slug_id is None:
                    del row["slugId"]
                else:
                    row["slugId"] = slug_id
                self.responses["project", "view"] = (0, row, b"")
                data = self.measurement()
                self.assertEqual(
                    model.Address(
                        "linear.app", ("orchard-labs", "project", "25fb972bc19d"), ("orchard-labs",)
                    )
                    if linked
                    else None,
                    data.source_address,
                )
