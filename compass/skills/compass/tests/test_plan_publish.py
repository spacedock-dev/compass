"""Plan publication through the HTTP parser, with in-memory request streams."""

from __future__ import annotations

import base64
import contextlib
import errno
import io
import json
import os
import re
import subprocess
import time
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest import mock

from compass_runtime import (
    cli,
    diagnostics,
    events,
    git_status,
    held_directories,
    history,
    http_api,
    lifecycle,
    link_hosts,
    loopback_transport,
    plan_checkouts,
    plan_files,
    records,
    sessions,
    state,
)
from compass_runtime.plan import (
    markdown,
    model,
    publish,
    readers,
    settings,
    sources,
    tracker_cli,
    tracker_github,
    tracker_linear,
    tracker_refresh,
    tracker_source,
    tracker_statuses,
)
from compass_runtime.redaction import flags as redaction_flags

from . import steps
from . import test_plan_linear as linear
from .support import make_config
from .test_history import stub_application
from .test_plan_readers import LANE_TRACKER, STAND_IN, VARIANT, PlanRepoTestCase
from .test_project_script_checks import GIT, git
from .test_sessions import DECLARED_SESSION_FIELDS

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

READY_FIELDS = {
    "state",
    "goals",
    "lanes",
    "asks",
    "trackerAsks",
    "trackerAsksEnabled",
    "trackerAsksFreshForMs",
    "design",
    "tracker",
    "inventory",
    "diagrams",
    "sources",
    "logRejected",
    "trackerRead",
    "unreadSessionStores",
    "limits",
}
LIMITS = "Compass cannot detect health information or confidential text typed into these sources."


def request(
    application: Any,
    *,
    peer: str = "127.0.0.1",
    host: str = "127.0.0.1:8000",
    headers: str = "",
    path: str = "/api/plan",
) -> tuple[int, bytes, bytes]:
    handler: Any = http_api._RequestHandler.__new__(http_api._RequestHandler)
    handler.server = SimpleNamespace(
        bound_host="0.0.0.0",
        server_port=8000,
        application=application,
    )
    handler.client_address = (peer, 12345)
    handler.rfile = io.BytesIO(
        f"GET {path} HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n{headers}\r\n".encode()
    )
    handler.wfile = io.BytesIO()
    handler.connection = SimpleNamespace()
    handler.handle()
    head, body = handler.wfile.getvalue().split(b"\r\n\r\n", 1)
    return int(head.split()[1]), head, body


def word_shaped_basic_credential() -> str:
    # A real Basic credential, base64 of name:word, whose base64 has a word's letters and
    # capitals. Searched at runtime so no credential-shaped literal sits in the file.
    for name in ("anna", "mark", "bill", "judy"):
        for word in ("calm", "fast", "able"):
            value = base64.b64encode(f"{name}:{word}".encode()).decode()
            if len(value) < 16 and re.fullmatch(r"[a-z]*(?:[A-Z][a-z]{2,})*", value):
                return value
    raise AssertionError("no word-shaped Basic credential in the list")


def unpadded_basic_credential() -> str:
    # Ten characters once its two pad characters are dropped, so only restored padding decodes it.
    for name in ("anna", "bill", "finn"):
        for word in ("ok", "go", "no"):
            value = base64.b64encode(f"{name}:{word}".encode()).decode().rstrip("=")
            if len(value) == 10 and re.fullmatch(r"[a-z]*(?:[A-Z][a-z]{2,})*", value):
                return value
    raise AssertionError("no word-shaped unpadded Basic credential in the list")


def lowercase_basic_credential() -> str:
    # A one-letter name and two-letter word can encode to lowercase letters alone.
    for name in "jkl":
        for word in ("an", "as", "ar"):
            value = base64.b64encode(f"{name}:{word}".encode()).decode().rstrip("=")
            if re.fullmatch(r"[a-z]+", value):
                return value
    raise AssertionError("no lowercase Basic credential in the list")


def ordinary_cue_statuses() -> tuple[str, ...]:
    return (
        *(
            prefix + join + spelling + " " + word
            for prefix, cue, word in (
                ("Docs", "Basic", "JavaScript"),
                ("Needs", "default password", "Reset"),
            )
            for join in (" ", "-")
            for spelling in (cue, cue.upper(), cue[0].swapcase() + cue[1:])
        ),
        "Authorization pending",
        "Token review",
        "Negotiate scope",
        "Basic setup",
        "Docs Basic pending",
        "Docs Basic Migration",
        "Needs-default-password Reset",
        "Ops Bearer review",
    )


def private_cue_statuses() -> tuple[tuple[str, str], ...]:
    # Keep each label within the file's 32 characters so the length cap cannot hide a miss.
    phrase = "-".join(word.title() for word in ("red", "oak", "bay"))
    short = base64.b64encode(b":".join((b"finn", b"a"))).decode()
    assert re.fullmatch(r"[A-Z][a-z]{7}", short)
    pair = word_shaped_basic_credential()
    word = "JavaScript"
    return (
        ("Ops-DEFAULT PASSWORD ", phrase),
        ("Fix Token ", phrase),
        ("login Bot password ", "winter".title()),
        ("Docs Basic ", short),
        ("Docs-Ba\u017fic ", short),
        ("Docs-Basic ", "A".ljust(8, "b")),
        ("Ops Bearer ", pair),
        ("Basic Reset ", pair),
        ("Ops Basic Reset ", pair),
        ("Ops-Basic Reset ", short),
        ("Ops Basic ", pair),
        ("Ops default password ", short),
        ("Ops Token Basic ", word),
        ("Ops Token ", "refresh".title()),
        ("Authorization Basic ", word),
        ("Authorization, Basic ", word),
        ("Basic ", word),
        ("Ops,Basic ", word),
        ("1 Basic ", word),
        ("Ops Basic-", word),
        ("Ops Basic ", "A".ljust(17, "b")),
        ("Ops-Basic ", "A".ljust(5, "b") + "Q"),
        ("Ops Basic ", "Reset".replace("e", "3")),
        ("Ops-Basic ", phrase),
        ("Ready ", "glpat-" + "aB2cD".ljust(20, "a")),
        ("Docs Basic ", unpadded_basic_credential()),
        ("Docs Basic ", "Abcdefg"),
        ("Ops NTLM ", "winter".title()),
        ("Ops Negotiate ", "winter".title()),
        ("Ops Bearer ", "winter".title()),
        ("machine db password ", "winter"),
        ("Ops Token,", "winter"),
        ("Ops Token'", "winter"),
        ("Ops Token\u2019", "winter"),
        ("Ops DEFAULT  PASSWORD ", "-".join(word.title() for word in ("red", "oak"))),
        ("machine a default password ", "Quill"),
        ("login a default password ", "Quill"),
        ("account default password ", "Quill"),
        ("default password ", "winter"),
        ("Basic ", lowercase_basic_credential()),
        ("Ops Token ", "b" * 16),
    )


def joined_and_truncated_statuses() -> tuple[tuple[str, str], ...]:
    phrase = "-".join(word.title() for word in ("red", "oak"))
    lower = base64.b64encode(b"j:a" + b"jim" * 3).decode()
    assert lower.isalpha() and lower.islower()
    return (
        ("default-password ", "winter"),
        ("Ops-default-pa\u017fsword ", phrase),
        ("default-password-", phrase),
        ("Account-default-password ", "Quill"),
        ("default--password-", phrase),
        ("login-bot-password ", "winter"),
        ("Log\u0130n bot-name-password ", phrase),
        ("machine-a  password ", "winter"),
        ("mach\u0131ne -db-password-", phrase),
        *(
            (f"{prefix}--{flag} ", "quill")
            for prefix in ("Ops ", "Ops")
            for flag in (
                "PaSsWord",
                "Pa\u017f\u017fwd",
                "ToKen",
                "\u017feCret",
                "Ap\u0130-Key",
                "Ap\u0131Key",
            )
        ),
        ("Ops---password ", "Quill"),
        ("Docs Bas\u0131c ", "Migration"),
        ("Basic ", lower[:5]),
        ("Docs Basic ", unpadded_basic_credential()[:9]),
        ("Ops-Ba\u017fic ", lower[:13]),
    )


def quoted_or_comma_flag_statuses() -> tuple[tuple[str, str], ...]:
    # A flag before an unclosed quote, or a comma, is not a value the redactor recognises.
    return (
        ("--password '", "winter"),
        ("Ops --password ,", "winter"),
        ("Ops--password ,'", "Quill"),
        ("Ops --token ',", "winter"),
        ("Ops--passwd ''", "winter"),
        ("Ops --secret, ", "winter"),
        ("Ops --api-key' ", "winter"),
        ("Ops --apikey ,,", "winter"),
        ("Ops --password\u2019", "winter"),
        ("Ops--password-", "winter"),
        ("Ops --PaSsWord '", "winter"),
        ("Ops --Pa\u017f\u017fword ,", "winter"),
        ("Ops --\u017fecret '", "winter"),
        ("Ops --Ap\u0130-Key ,", "winter"),
        ("Ops --Ap\u0131Key '", "winter"),
        ("Ops --To\u212aen ,", "winter"),
        # A digit after the same tails: the screen reads a letter or a digit, never a letter alone.
        ("Ops --password '", "73"),
        ("Ops --password ,", "73"),
        ("Ops --password-", "73"),
        ("Ops--secret ", "73"),
    )


def session_reference_keys(references: list[Any] | None) -> list[str] | None:
    if references is None:
        return None
    return [ref["key"] if isinstance(ref, dict) else ref for ref in references]


class EndsSource:
    """An overlay source that knows one session's end, and its overlays."""

    def __init__(self, ended: float, overlays: list[events.Overlay]) -> None:
        self.ended, self.listed = ended, overlays

    def heard(self, *_: str) -> None:
        return None

    def close_question(self, *_: object) -> None:
        return None

    def overlays_for(self, *_: str) -> list[events.Overlay]:
        return self.listed

    def ended_at(self, *_: str) -> float:
        return self.ended

    def finished_at(self, *_: str) -> float:
        return 0.0

    def reread_git(self, harness: str, sid: str) -> None:
        del harness, sid

    def read_restored_end(self, *_: object) -> None:
        return

    def git_for(self, *_: str) -> None:
        return None

    def focusable(self, *_: str) -> bool:
        return False

    def note_rows(self, keys: set[tuple[str, str]]) -> None:
        del keys

    def drop_counters(self) -> dict[str, int]:
        return {}

    def command_reports(self) -> list[dict[str, Any]]:
        return []


class PlanTextProjectionTest(unittest.TestCase):
    def test_reader_never_receives_controls_in_plan_text(self) -> None:
        controls = (
            *range(0x09),
            *range(0x0B, 0x20),
            *range(0x7F, 0xA0),
            0x061C,
            0x200B,
            0x200E,
            0x200F,
            *range(0x202A, 0x202F),
            0x2060,
            *range(0x2066, 0x206A),
            0xFEFF,
        )
        for codepoint in controls:
            with self.subTest(codepoint=f"U+{codepoint:04X}"):
                self.assertEqual(
                    publish._text(f"Build{chr(codepoint)} the hull."), "Build the hull."
                )
        self.assertEqual(publish._text("Build\tthe hull."), "Build\tthe hull.")

    def test_reader_gets_no_text_only_when_the_input_is_absent(self) -> None:
        self.assertIsNone(publish._text(None))
        self.assertEqual(publish._text(""), "")
        self.assertEqual(publish._text("\x00\u200b\ufeff"), "")

    def test_reader_keeps_joiners_and_complete_subdivision_flags(self) -> None:
        for text in (
            "👩\u200d🔧",
            "می\u200cروم",
            "\U0001f3f4\U000e0067\U000e0062\U000e0077\U000e006c\U000e0073\U000e007f",
        ):
            self.assertEqual(publish._text(text), text)

    def test_reader_gets_prose_without_an_isolated_emoji_tag(self) -> None:
        self.assertEqual(
            publish._text("Inspect\U000e0067 the hull\U000e007f."), "Inspect the hull."
        )

    def test_reader_keeps_the_line_breaks_in_an_ordinary_completion_condition(self) -> None:
        sentence = "Done when the hull is sealed\nand the inspection passes."
        self.assertEqual(publish._text(sentence), sentence)
        longer = sentence + " Check the seals." * 32
        self.assertEqual(publish._text(longer), longer[:511] + "…")

    def test_reader_does_not_see_a_credential_joined_by_stripping(self) -> None:
        prefix = "gh" + "p_"
        clean = f"Use {prefix}{'A' * 36} to continue."
        split = clean.replace(prefix, prefix[:2] + "\x0b" + prefix[2:])
        expected = f"Use {prefix}…REDACTED to continue."
        self.assertTrue(publish._text(clean) == expected, "The standard mask changed.")
        self.assertTrue(publish._text(split) == expected, "The joined credential was not masked.")

    def test_reader_sees_only_the_host_of_a_link_joined_by_stripping(self) -> None:
        self.assertEqual(
            publish._text("See https://exam\u200bple.test/private?draft=42 for details."),
            "See example.test for details.",
        )

    def test_reader_does_not_see_a_link_prefix_hidden_before_stripping(self) -> None:
        self.assertEqual(
            publish._text("See private!a-localhost\u200b/x for details."),
            "See [link] for details.",
        )

    def test_reader_gets_a_neutral_title_when_only_controls_were_supplied(self) -> None:
        source = model.Source("goals", "Goals", "")
        lanes = (
            model.Lane("hull", "\u200b\ufeff", None, (), source),
            model.Lane("rigging", None, None, (), source),
        )
        plan = model.PlanModel((), (), (), (), (), lanes, (), (), None)
        rows = publish._project(plan, {})["lanes"]
        self.assertEqual(
            [(row["id"], row["title"]) for row in rows],
            [
                ("hull", "Untitled"),
                ("rigging", "rigging"),
            ],
        )


class PlanAdmissionTest(unittest.TestCase):
    def test_denied_calls_do_not_check_settings(self) -> None:
        cases = (
            {"peer": "192.0.2.10"},
            {"peer": "192.0.2.10", "host": "board.example"},
            {"host": "board.example"},
            {"headers": "Forwarded: for=192.0.2.10\r\n"},
            {"headers": "X-Forwarded-For: 192.0.2.10\r\n"},
            {"headers": "Sec-Fetch-Site: same-site\r\nSec-Fetch-Dest: empty\r\n"},
            {
                "headers": "Sec-Fetch-Site: same-origin\r\nSec-Fetch-Mode: navigate\r\nSec-Fetch-Dest: document\r\n"
            },
            {"headers": "Sec-Fetch-Site: same-origin\r\nSec-Fetch-Dest: iframe\r\n"},
            {
                "host": "board.example",
                "headers": "X-ExeDev-Email: reader@example.net\r\nSec-Fetch-Site: same-origin\r\n",
            },
        )
        for enabled in (True, False):
            application = SimpleNamespace(
                config=make_config(
                    allowed_hosts=("board.example",),
                    login_proxy="exe.dev",
                    allowed_users=("reader@example.net",),
                    plan_enabled=enabled,
                )
            )
            for case in cases:
                with (
                    self.subTest(enabled=enabled, case=case),
                    mock.patch.object(settings, "load") as load,
                ):
                    self.assertEqual(request(application, **case)[0], 403)
                    load.assert_not_called()
        application.state = state.build_runtime_state(application.config, started=0.0)
        with mock.patch.object(settings, "load") as load:
            self.assertEqual(request(application)[0], 404)
            load.assert_not_called()


WORK_MAP_FIXTURES = Path(__file__).with_name("fixtures") / "work-map"


def work_map_fixture(name: str) -> dict[str, Any]:
    return json.loads((WORK_MAP_FIXTURES / name).read_bytes())  # type: ignore[no-any-return]


class WorkMapFixtureTest(unittest.TestCase):
    def test_a_reader_can_load_every_case_named_in_the_work_map_ruling(self) -> None:
        record = Path(__file__).resolve().parents[4] / "docs/design-work-map.md"
        names = re.findall(
            r"^\| `([^ `]+\.json)` \|", record.read_text(encoding="utf-8"), re.MULTILINE
        )
        self.assertEqual(len(names), 21)
        self.assertCountEqual(names, [file.name for file in WORK_MAP_FIXTURES.glob("*.json")])
        for name in names:
            with self.subTest(fixture=name):
                case = work_map_fixture(name)
                self.assertIn("goals" if name.startswith("published-") else "expected", case)


@unittest.skipIf(GIT is None or os.name == "nt", "Needs Git and POSIX directory descriptors")
class PlanPublicationTest(PlanRepoTestCase):
    def application(self, rows: list[dict[str, Any]] | None = None, **changes: Any) -> Any:
        config = make_config(state_home=str(self.home), state_dir=self.home, **changes)
        return stub_application(config, rows or [], [])

    def payload(self, application: Any | None = None) -> tuple[dict[str, Any], bytes]:
        status, headers, body = request(application or self.application())
        self.assertEqual(status, 200)
        self.assertIn(b"Cache-Control: no-store", headers)
        self.assertIn(b"Content-Type: application/json", headers)
        return json.loads(body), body

    def file_step_settings(self, *, name_cap: int = 200) -> None:
        brief_labels = json.loads(
            (Path(__file__).parent / "fixtures/plan/stand-in.json").read_bytes()
        )["briefs"]["labels"]
        self.only_goals(
            goals={
                "step": {
                    "heading_level": 3,
                    "template": [
                        "Step: ",
                        {"name": "name", "kind": "text", "max_chars": name_cap},
                        " | Done when: ",
                        {"name": "done_when", "kind": "text", "max_chars": 300},
                    ],
                }
            },
            briefs={
                "labels": {
                    **brief_labels,
                    "step": {**brief_labels["serves"], "label": "Step", "max_chars": 200},
                }
            },
        )

    def test_a_reader_gets_file_steps_in_order_and_a_lane_serving_the_whole_goal(self) -> None:
        case = work_map_fixture("plan-file-steps.json")
        self.write_sources({"goals": case["source"]["text"]})
        self.file_step_settings()
        for brief in case["briefs"]:
            step = f"Step: {brief['step']}\n" if "step" in brief else ""
            serves = ", ".join(brief["serves"])
            (self.briefs / f"{brief['id']}.md").write_text(
                f"Goal: {brief['id']}\nServes: {serves}\n{step}"
            )
        payload, _ = self.payload()
        (goal,) = payload["goals"]
        self.assertEqual("Visitors can follow the show.", goal["doneWhen"])
        self.assertEqual(
            case["expected"]["steps"],
            [{"n": row["n"], "items": row["items"]} for row in goal["steps"]],
        )
        self.assertEqual(
            [(row["name"], row["doneWhen"]) for row in case["stepLines"]]
            + [("Across all steps", None)],
            [(row["name"], row["doneWhen"]) for row in goal["steps"]],
        )
        self.assertCountEqual(goal["lanes"], [row["id"] for row in payload["lanes"]])

    def test_a_reader_keeps_the_local_goal_and_verified_step_after_controls_are_removed(
        self,
    ) -> None:
        self.write_sources(
            {
                "goals": (
                    "## Goals\n- G1: First\u200b show\n"
                    "### Step: Sky\u200b chart | Done when: Ready\u200b to show.\n"
                )
            }
        )
        self.file_step_settings()
        (self.briefs / "hull.md").write_text(
            "Goal: Inspect\u200b the hull\nServes: G1\nStep: Sky\u200b chart\n", encoding="utf-8"
        )
        payload, _ = self.payload()
        (goal,) = payload["goals"]
        (lane,) = payload["lanes"]
        self.assertEqual(goal["title"], "First show")
        self.assertEqual(lane["title"], "Inspect the hull")
        self.assertEqual(
            goal["steps"],
            [{"n": 1, "name": "Sky chart", "doneWhen": "Ready to show.", "items": [lane["id"]]}],
        )

    def test_a_reader_keeps_the_tracker_goal_and_done_when_after_controls_are_removed(self) -> None:
        from .test_plan_github import MILESTONE, issue  # noqa: PLC0415 - GitHub tests use request.

        spec = {**MILESTONE, "done_when": "The hull is\u200b inspected."}
        self.tracker_plan(trackers=[spec])
        declaration = tracker_source.declaration(spec)
        goal = tracker_github._goal(
            "milestone", "MI_fixture", "Build\u200b the hull", done_when=declaration.done_when
        )
        item = {**issue(1, state="OPEN"), "title": "Inspect\u200b the seals"}
        data = tracker_github._rows(goal, [(item, None)])
        app = self.application()
        observed = tracker_refresh.Observation(data, observed_at=time.monotonic())
        with mock.patch.object(app.state.plan_trackers, "observe", return_value=(observed,)):
            payload, _ = self.payload(app)
        (published_goal,) = payload["goals"]
        (lane,) = payload["lanes"]
        self.assertEqual(published_goal["title"], "Build the hull")
        self.assertEqual(published_goal["doneWhen"], "The hull is inspected.")
        self.assertEqual(lane["title"], "Inspect the seals")

    def test_a_reader_gets_the_file_refusal_when_a_step_heading_is_invalid(self) -> None:
        for body in (
            "- G1: First show\n### Step: Sky\n",
            "- G1: First show\n### Step: Sky | Done when: Ready.\n### Step: Sky | Done when: Again.\n",
            "- G1: First show\n### Step: Overlong name | Done when: Ready.\n",
            "- G1: First show\n### Step:   | Done when: Ready.\n",
            "### Step: Sky | Done when: Ready.\n- G1: First show\n",
        ):
            with self.subTest(body=body):
                self.write_sources({"goals": f"## Goals\n{body}"})
                self.file_step_settings(name_cap=10)
                payload, _ = self.payload()
                self.assertEqual([], payload["goals"])
                self.assertEqual(
                    [("refused", "malformed")],
                    [
                        (row["state"], row["reason"])
                        for row in payload["sources"]
                        if row["kind"] == "goals"
                    ],
                )

    def test_a_reader_gets_a_file_refusal_for_an_empty_step_heading(self) -> None:
        for heading in ("###", "  ###   "):
            with self.subTest(heading=heading):
                self.write_sources(
                    {
                        "goals": f"## Goals\n- G1: First show\n{heading}\n### Step: Sky | Done when: Ready.\n"
                    }
                )
                self.file_step_settings()
                payload, _ = self.payload()
                self.assertEqual([], payload["goals"])
                self.assertIn(
                    "malformed",
                    [row["reason"] for row in payload["sources"] if row["kind"] == "goals"],
                )

    def test_a_reader_gets_a_settings_refusal_for_an_invalid_step_template(self) -> None:
        self.file_step_settings()
        path = self.home / settings.FILENAME
        original = path.read_bytes()
        for part, key, value in (
            (None, "heading_level", 2),
            (None, "heading_level", 4),
            (1, "max_chars", 201),
            (3, "max_chars", 301),
            (1, "name", "title"),
        ):
            with self.subTest(part=part, key=key, value=value):
                doc = json.loads(original)
                step = doc["goals"]["step"]
                target = step if part is None else step["template"][part]
                target[key] = value
                path.write_text(json.dumps(doc), encoding="utf-8")
                self.assertEqual(
                    {"state": "refused", "reason": "malformed settings"}, self.payload()[0]
                )

    def test_a_reader_gets_a_file_refusal_when_steps_exceed_the_row_cap(self) -> None:
        self.write_sources(
            {
                "goals": (
                    "## Goals\n- G1: First show\n### Step: Chart | Done when: Ready.\n"
                    "### Step: Dome | Done when: Ready.\n- G2: Second show\n"
                    "### Step: Moon | Done when: Ready.\n"
                )
            }
        )
        self.file_step_settings()
        with mock.patch("compass_runtime.plan.markdown.MAX_ROWS", 2):
            payload, _ = self.payload()
        self.assertEqual([], payload["goals"])
        self.assertIn("over the row cap", [row["reason"] for row in payload["sources"]])

    def test_a_reader_gets_a_brief_refusal_when_its_step_is_not_in_its_goal(self) -> None:
        self.write_sources(
            {
                "goals": "## Goals\n- G1: First show\n### Step: Sky | Done when: Ready.\n- G2: Second show\n"
            }
        )
        self.file_step_settings()
        for name, serves, step in (("invalid", "G1", "Unknown"), ("shared", "G1, G2", "Sky")):
            (self.briefs / f"{name}.md").write_text(
                f"Goal: A lane\nServes: {serves}\nStep: {step}\n"
            )
        payload, _ = self.payload()
        self.assertEqual([], payload["lanes"])
        self.assertEqual(["G1", "G2"], [row["id"] for row in payload["goals"]])
        self.assertCountEqual(
            [("invalid", "refused", "malformed"), ("shared", "refused", "malformed")],
            [
                (row["label"], row["state"], row["reason"])
                for row in payload["sources"]
                if row["kind"] == "lane brief"
            ],
        )

    def test_a_reader_gets_a_brief_refusal_without_serves_or_with_ambiguous_goals(self) -> None:
        self.write_sources(
            {
                "goals": "## Goals\n- G1: First show\n### Step: Sky | Done when: Ready.\n",
                "other": "## Goals\n- G1: Repeat show\n### Step: Sky | Done when: Ready.\n",
            }
        )
        self.file_step_settings()
        path = self.home / settings.FILENAME
        doc = json.loads(path.read_bytes())
        doc["repos"][0]["files"]["goals"].append("plan/other.md")
        path.write_text(json.dumps(doc), encoding="utf-8")
        (self.briefs / "unserved.md").write_text("Goal: A lane\nStep: Sky\n", encoding="utf-8")
        (self.briefs / "ambiguous.md").write_text(
            "Goal: A lane\nServes: G1\nStep: Sky\n", encoding="utf-8"
        )
        payload, _ = self.payload()
        self.assertEqual([], payload["lanes"])
        self.assertCountEqual(
            ["First show", "Repeat show"], [goal["title"] for goal in payload["goals"]]
        )
        self.assertCountEqual(
            ["ambiguous", "unserved"],
            [
                row["label"]
                for row in payload["sources"]
                if row["kind"] == "lane brief" and row["reason"] == "malformed"
            ],
        )

    def test_a_reader_keeps_goal_and_items_when_step_placements_are_invalid(self) -> None:
        source = model.Source("linear project", "Paper planetarium", "")
        lanes = tuple(model.Lane(slug, slug, None, (), source) for slug in ("chart", "cards"))
        for label, members, assignments in (
            ("dangling", ("chart", "missing"), ((1, ("chart", "missing")),)),
            ("omitted", ("chart", "cards"), ((1, ("chart",)),)),
            ("extra", ("chart", "cards"), ((1, ("chart", "cards", "extra")),)),
            ("repeated", ("chart", "cards"), ((1, ("chart", "chart", "cards")),)),
            ("conflict", ("chart", "cards"), ((2, ("chart",)), (0, ("chart", "cards")))),
            ("solo zero", ("chart", "cards"), ((0, ("chart", "cards")),)),
            ("duplicate number", ("chart", "cards"), ((1, ("chart",)), (1, ("cards",)))),
            ("negative number", ("chart", "cards"), ((-1, ("chart", "cards")),)),
            ("unsafe number", ("chart", "cards"), ((2**53, ("chart", "cards")),)),
        ):
            with self.subTest(case=label):
                steps = tuple(model.Step(n, "Sky chart", None, items) for n, items in assignments)
                goal = model.Goal("show", "First show", None, model.Origin(source), members, steps)
                plan = model.PlanModel((goal,), (), (), (), (), lanes, (), (), None)
                payload = publish._project(plan, {})
                self.assertEqual(
                    ["chart"] if label == "dangling" else ["chart", "cards"],
                    payload["goals"][0]["lanes"],
                )
                self.assertEqual([row["id"] for row in payload["lanes"]], ["chart", "cards"])
                self.assertEqual(payload["goals"][0]["steps"], [])

    def test_a_reader_gets_each_goal_item_once_in_its_original_order(self) -> None:
        source = model.Source("plan", "Paper planetarium", "")
        goal = model.Goal(
            "show", "First show", None, model.Origin(source), ("chart", "cards", "chart")
        )
        lanes = tuple(model.Lane(slug, slug, None, (), source) for slug in ("cards", "chart"))
        plan = model.PlanModel((goal,), (), (), (), (), lanes, (), (), None)
        self.only_goals()
        result = model.PlanResult(plan, model.PlanDiagnostics((), None))
        with mock.patch.object(readers, "read_plan", return_value=result):
            payload, _ = self.payload()
        self.assertEqual(["chart", "cards"], payload["goals"][0]["lanes"])
        self.assertCountEqual(payload["goals"][0]["lanes"], [row["id"] for row in payload["lanes"]])

    def test_a_reader_counts_only_available_items_and_sees_unverified_steps(self) -> None:
        source = model.Source("plan", "Paper planetarium", "")
        steps = (model.Step(1, "Sky chart", None, ("chart",)),)
        goal = model.Goal(
            "show", "First show", None, model.Origin(source), ("chart", "missing"), steps
        )
        lane = model.Lane("chart", "Sky chart", None, (), source)
        plan = model.PlanModel((goal,), (), (), (), (), (lane,), (), (), None)
        self.only_goals()
        result = model.PlanResult(plan, model.PlanDiagnostics((), None))
        with mock.patch.object(readers, "read_plan", return_value=result):
            payload, _ = self.payload()
        (row,) = payload["goals"]
        self.assertEqual(["chart"], row["lanes"])
        self.assertEqual(row["lanes"], [item["id"] for item in payload["lanes"]])
        self.assertEqual([], row["steps"])
        self.assertEqual("unverified", row["stepsReason"])

    def test_a_reader_is_not_told_a_goal_has_no_steps_when_an_item_row_is_missing(self) -> None:
        source = model.Source("plan", "Paper planetarium", "")
        lane = model.Lane("chart", "Sky chart", None, (), source)
        for label, members, measured, reason in (
            ("missing row", ("chart", "missing"), True, "unverified"),
            ("every row present", ("chart",), True, "no-steps"),
        ):
            with self.subTest(case=label):
                goal = model.Goal(
                    "show",
                    "First show",
                    None,
                    model.Origin(source),
                    members,
                    (),
                    steps_measured=measured,
                )
                plan = model.PlanModel((goal,), (), (), (), (), (lane,), (), (), None)
                payload = publish._project(plan, {})
                (row,) = payload["goals"]
                self.assertEqual(["chart"], row["lanes"])
                self.assertEqual([], row["steps"])
                self.assertEqual(reason, row["stepsReason"])

    def test_a_reader_sees_a_flat_goal_when_a_local_brief_adds_an_unplaced_item(self) -> None:
        self.tracker_plan()
        app = self.application()
        remote = self.tracker_data()
        (goal,) = remote.goals
        goal = replace(goal, steps=(model.Step(1, "Hull", None, ("hull",)),))
        brief = model.Source("lane brief", "Paper planetarium", "")
        lane = model.Lane("cards", "Make cards", None, (goal.id,), brief)
        plan = model.PlanModel((), (), (), (), (), (lane,), (), (), None)
        result = model.PlanResult(plan, model.PlanDiagnostics((), None))
        observations = (
            tracker_refresh.Observation(replace(remote, goals=(goal,)), observed_at=100.0),
        )
        with (
            mock.patch.object(readers, "read_plan", return_value=result),
            mock.patch.object(app.state.plan_trackers, "observe", return_value=observations),
            mock.patch.object(app.state.plan_trackers, "_clock", return_value=120.0),
        ):
            payload, _ = self.payload(app)
        self.assertCountEqual(payload["goals"][0]["lanes"], ["hull", "cards"])
        self.assertCountEqual([row["id"] for row in payload["lanes"]], ["hull", "cards"])
        self.assertEqual(payload["goals"][0]["steps"], [])

    def test_a_reader_gets_a_flat_goal_at_deadlines_when_a_step_loses_its_item(self) -> None:
        self.tracker_plan(count=2)
        app = self.application()
        source = model.Source("goals", "Paper planetarium", "")
        steps = (
            model.Step(1, "Sky chart", None, ("chart",)),
            model.Step(0, "Across all steps", None, ("hull",)),
        )
        goal = model.Goal(
            "show", "First show", None, model.Origin(source), ("chart", "hull"), steps
        )
        chart = model.Lane("chart", "Draw the chart", None, (), source)
        plan = model.PlanModel((goal,), (), (), (), (), (chart,), (), (), None)
        result = model.PlanResult(plan, model.PlanDiagnostics((), None))
        observations = (
            tracker_refresh.Observation(self.tracker_data("hull-goal"), observed_at=100.0),
            tracker_refresh.Observation(
                self.tracker_data("other-goal", empty=True), observed_at=110.0
            ),
        )
        with (
            mock.patch.object(readers, "read_plan", return_value=result),
            mock.patch.object(app.state.plan_trackers, "observe", return_value=observations),
            mock.patch.object(app.state.plan_trackers, "_clock", return_value=129.0),
        ):
            payload, _ = self.payload(app)
        self.assertEqual([step["n"] for step in payload["goals"][0]["steps"]], [1, 0])
        read = payload["trackerRead"]
        (update,) = read["updates"]
        self.assertEqual(update["lanes"]["remove"], ["hull"])
        self.assertEqual([row["id"] for row in read["localLanes"]], ["chart"])
        self.assertEqual(read["localGoals"][0]["steps"], [])
        self.assertEqual(update["goals"]["upsert"], read["localGoals"])

    def test_a_reader_gets_three_ordered_steps_and_a_goal_with_no_steps(self) -> None:
        expected = work_map_fixture("published-plan.json")
        source = model.Source("github project", "Paper planetarium", "")
        origin = model.Origin(source)
        goal, flat = expected["goals"]
        steps = (
            model.Step(0, "Across all steps", None, ("large-print",)),
            model.Step(2, "Rehearsal", None, ("rehearse",)),
            model.Step(
                3,
                "Star cards",
                "Read the https://planetarium.example/private guide.",
                ("make-cards",),
                due="2026-12-15",
            ),
            model.Step(
                1,
                "Sky chart",
                "Orbits are labelled.",
                ("draw-orbits", "label-orbits"),
                due="2026-12-10",
            ),
        )
        goals = (
            model.Goal(goal["id"], goal["title"], None, origin, tuple(goal["lanes"]), steps),
            model.Goal(flat["id"], flat["title"], None, origin, tuple(flat["lanes"])),
        )
        lanes = tuple(
            model.Lane(lane["id"], lane["title"], None, (), source, state=lane["state"])
            for lane in expected["lanes"]
        )
        self.only_goals()
        plan = model.PlanModel(goals, (), (), (), (), lanes, (), (), None)
        result = model.PlanResult(plan, model.PlanDiagnostics((), None))
        with mock.patch.object(readers, "read_plan", return_value=result):
            actual, _ = self.payload()
        self.assertEqual(actual, {**expected, "unreadSessionStores": []})

        case = work_map_fixture("step-done-when.json")
        descriptions = case["descriptions"]
        cap = case["expected"]["maximumCharacters"]
        steps = (
            model.Step(
                1, "Sky chart https://planetarium.example/draft", descriptions[0]["selected"], ()
            ),
            model.Step(2, "Star cards", descriptions[1]["selected"], ()),
            model.Step(3, "Rehearsal", descriptions[2]["selected"], ()),
            model.Step(4, "Review", "x" * (cap + 1), ()),
        )
        projected = publish._project(
            replace(plan, goals=(replace(goals[0], lanes=(), steps=steps),)), {}
        )["goals"][0]["steps"]
        self.assertEqual(projected[0]["name"], "Sky chart planetarium.example")
        self.assertEqual(
            [step["doneWhen"] for step in projected],
            [*(description["expected"] for description in descriptions), "x" * (cap - 1) + "…"],
        )

    def test_a_reader_sees_github_milestone_steps_in_due_date_then_number_order(self) -> None:
        case = work_map_fixture("github-milestone-order.json")
        source = model.Source("github project", "Paper planetarium", "")
        steps = tuple(
            model.Step(row["number"], "Milestone", None, (), due=row.get("due"))
            for row in case["milestones"]
        )
        goal = model.Goal("first-show", "First show", None, model.Origin(source), steps=steps)
        plan = model.PlanModel((goal,), (), (), (), (), (), (), (), None)
        published = publish._project(plan, {})["goals"][0]["steps"]
        self.assertEqual([step["n"] for step in published], case["expected"]["order"])

    def test_a_reader_counts_shared_work_once_per_goal_from_the_items_in_each_bar(self) -> None:
        source = model.Source("linear project", "Paper planetarium", "")
        origin = model.Origin(source)
        steps = (
            model.Step(0, "Across all steps", None, ("large-print",)),
            model.Step(2, "Star cards", None, ("make-cards",), due="2026-12-15"),
            model.Step(1, "Sky chart", None, ("draw-orbits",), due="2026-12-10"),
        )
        goals = (
            model.Goal(
                "first-show",
                "First show",
                None,
                origin,
                ("make-cards", "draw-orbits", "large-print"),
                steps,
            ),
            model.Goal("second-show", "Second show", None, origin, ("large-print",)),
        )
        lanes = tuple(
            model.Lane(slug, slug, None, (), source, state=status)
            for slug, status in (
                ("make-cards", "running"),
                ("draw-orbits", "done"),
                ("large-print", "done"),
            )
        )
        self.only_goals()
        plan = model.PlanModel(goals, (), (), (), (), lanes, (), (), None)
        result = model.PlanResult(plan, model.PlanDiagnostics((), None))
        with mock.patch.object(readers, "read_plan", return_value=result):
            payload, _ = self.payload()
        states = {lane["id"]: lane["state"] for lane in payload["lanes"]}
        first, second = payload["goals"]

        def bar(ids: list[str]) -> tuple[int, int]:
            return (sum(states[slug] == "done" for slug in ids), len(ids))

        self.assertEqual(bar(first["lanes"]), (2, 3))
        self.assertEqual(bar(second["lanes"]), (1, 1))
        self.assertEqual([step["n"] for step in first["steps"]], [2, 1, 0])
        *numbered, across = first["steps"]
        self.assertEqual(across["items"], ["large-print"])
        self.assertEqual([bar(step["items"]) for step in numbered], [(0, 1), (1, 1)])
        self.assertTrue(all("large-print" not in step["items"] for step in numbered))
        for goal in (first, second):
            self.assertEqual(
                set(goal),
                {
                    "id",
                    "title",
                    "doneWhen",
                    "lanes",
                    "steps",
                    "proposal",
                    "date",
                    "additionalDates",
                }
                | ({"stepsReason"} if goal is second else set()),
            )
            for step in goal["steps"]:
                self.assertEqual(set(step), {"n", "name", "doneWhen", "items"})
        self.assertCountEqual(
            [slug for step in first["steps"] for slug in step["items"]], first["lanes"]
        )

        self.assertEqual("no-steps", second["stepsReason"])

    def tracker_plan(
        self, *, mixed: bool = False, count: int = 1, asks: int = 0, **extra: Any
    ) -> None:
        file = self.home / settings.FILENAME
        if mixed:
            self.write_sources(STAND_IN)
            self.configure()
        doc = json.loads(file.read_bytes()) if mixed else {"version": 1}
        declarations: list[dict[str, Any]] = [
            {"provider": "github", "kind": "milestone", "repo": "owner/repo", "number": n}
            for n in range(1, count + 1)
        ]
        for declaration in declarations[:asks]:
            declaration["ask_labels"] = ["needs-material-review"]
        doc["trackers"] = declarations
        file.write_text(json.dumps({**doc, **extra}), encoding="utf-8")

    def tracker_data(
        self, goal_id: str = "remote", *, state: str = "done", empty: bool = False
    ) -> model.TrackerData:
        source = model.Source("github milestone", "GitHub milestone", "https://github.com")
        date = model.ItemDate("Due", "2026-12-08")
        goal = model.Goal(
            goal_id,
            "Finish the model",
            None,
            model.Origin(source, date=date),
            () if empty else ("hull",),
        )
        lane = model.Lane("hull", "Build the hull", None, (goal_id,), source, state=state)
        return model.TrackerData((goal,), () if empty else (lane,), frozenset({"hull"}))

    def test_a_reader_can_hide_issue_text_on_an_item_shared_with_an_enabled_source(self) -> None:
        project = linear.DECLARATION
        milestone = {**project, "kind": "milestone", "milestone": linear.MILESTONE}
        enabled = self.read_linear_plan(project)
        (item,) = enabled.lanes
        enabled = replace(
            enabled,
            lanes=(replace(item, issue_text=model.IssueText("An issue paragraph.")),),
        )
        other = self.read_linear_plan(milestone)
        for off in (False, True):
            with self.subTest(off=off):
                self.tracker_plan(trackers=[project, {**milestone, "issue_text": not off}])
                app = self.application()
                observations = tuple(
                    tracker_refresh.Observation(read, observed_at=100.0)
                    for read in (enabled, other)
                )
                with (
                    mock.patch.object(
                        app.state.plan_trackers, "observe", return_value=observations
                    ),
                    mock.patch.object(app.state.plan_trackers, "_clock", return_value=101.0),
                ):
                    payload, _ = self.payload(app)
                (published,) = payload["lanes"]
                self.assertEqual(item.slug, published["id"])
                if off:
                    self.assertNotIn("summary", published)
                else:
                    self.assertEqual("An issue paragraph.", published["summary"])

    def test_a_reader_gets_no_hidden_issue_text_in_the_same_reply_after_source_expiry(self) -> None:
        project = linear.DECLARATION
        milestone = {**project, "kind": "milestone", "milestone": linear.MILESTONE}
        self.tracker_plan(trackers=[project, {**milestone, "issue_text": False}])
        app = self.application()
        enabled = self.read_linear_plan(project)
        disabled = self.read_linear_plan(milestone)
        disabled = replace(disabled, lanes=(replace(disabled.lanes[0], state="running"),))
        (item,) = enabled.lanes
        summary, task = "Synthetic issue paragraph.", "Synthetic task description."
        enabled = replace(
            enabled,
            lanes=(
                replace(
                    item, issue_text=model.IssueText(summary, (model.ChecklistLine(task, True),))
                ),
            ),
        )
        observations = tuple(
            tracker_refresh.Observation(read, observed_at=at)
            for read, at in ((enabled, 105.0), (disabled, 100.0))
        )
        with (
            mock.patch.object(app.state.plan_trackers, "observe", return_value=observations),
            mock.patch.object(app.state.plan_trackers, "_clock", return_value=120.0) as clock,
        ):
            payload, body = self.payload(app)
            (current,) = payload["lanes"]
            (update,) = payload["trackerRead"]["updates"]
            (remaining,) = update["lanes"]["upsert"]
            for row in (current, remaining):
                self.assertEqual(item.slug, row["id"])
                self.assertNotIn("summary", row)
                self.assertNotIn("checklist", row)
            self.assertNotIn(summary.encode(), body)
            self.assertNotIn(task.encode(), body)
            self.assertIsNone(current["state"])
            self.assertEqual("done", remaining["state"])
            self.assertEqual([disabled.goals[0].id], update["goals"]["remove"])
            clock.return_value = 131.0
            (fresh,) = self.payload(app)[0]["lanes"]
        self.assertEqual(summary, fresh["summary"])
        self.assertEqual([{"text": task, "checked": True}], fresh["checklist"])

    def test_tracker_only_plan_publishes_due_dates_and_joins_declared_folders(self) -> None:
        self.tracker_plan(lane_folders={"hull": str(self.hull)})
        app = self.application()
        tracker = tracker_refresh.Observation(self.tracker_data(), observed_at=time.monotonic())
        with mock.patch.object(app.state.plan_trackers, "observe", return_value=(tracker,)):
            self.assertIsNone(self.payload(app)[0]["lanes"][0]["sessions"])
            app.snapshot.publish((app.config.window_hours, False), b"{}", folders=())
            self.assertEqual(self.payload(app)[0]["lanes"][0]["sessions"], [])
            app.snapshot.publish(
                (app.config.window_hours, False),
                b"{}",
                folders=(("claude", "public", str(self.hull), False),),
            )
            payload, body = self.payload(app)
        self.assertEqual(payload["goals"][0]["date"], {"label": "Due", "at": "2026-12-08"})
        self.assertEqual(
            session_reference_keys(payload["lanes"][0]["sessions"]), ['session:["claude","public"]']
        )
        self.assertEqual(payload["sources"][0]["label"], "GitHub milestone")
        self.assertEqual(payload["sources"][0]["state"], "ok")
        for key in ("goals", "lanes", "sources"):
            optional = (
                {"waitsOn", "waitsOnOmitted", "reason", "summary", "checklist"}
                if key == "lanes"
                else {"itemCap"}
            )
            self.assertEqual(set(payload[key][0]), publish.PLAN_ITEM_FIELDS[key] - optional)
        self.assertEqual(payload["goals"][0]["steps"], [])
        self.assertEqual(set(payload["trackerRead"]), publish.PLAN_ITEM_FIELDS["trackerRead"])
        self.assertNotIn(os.fsencode(self.hull), body)

    def read_linear_plan(
        self,
        declaration: dict[str, Any],
        issues: list[dict[str, Any]] | None = None,
        *,
        viewer: str = linear.VIEWER_ID,
    ) -> model.TrackerData:
        child = mock.Mock()
        workspace = declaration["workspace"]
        project_url = linear.PROJECT_ROW["url"]
        assert isinstance(project_url, str)
        project = {
            **linear.PROJECT_ROW,
            "url": project_url.replace("orchard-labs", workspace),
            "completedAt": linear.COMPLETED,
        }
        if issues is None:
            issues = [{**linear.issue(kind="completed"), "completedAt": linear.COMPLETED}]
        responses: list[object] = [project]
        if declaration["kind"] == "milestone":
            responses.append(linear.MILESTONES)
        responses.append(
            [{**issue, "url": issue["url"].replace("orchard-labs", workspace)} for issue in issues]
        )
        if declaration.get("ask_labels"):
            responses.append({"data": {"viewer": {"id": viewer}}})
        if declaration["kind"] == "project":
            responses.extend((linear.MILESTONES, {}))
        pending = iter(responses)
        child.read_json.side_effect = lambda args, **_: (
            {} if tracker_cli.LINEAR_ISSUE_TEXT_QUERY in args else next(pending)
        )
        return tracker_linear.read(tracker_source.declaration(declaration), child)

    def test_a_reader_gets_blockers_only_when_the_current_issue_copies_agree(self) -> None:
        project = linear.DECLARATION
        milestone = {**project, "kind": "milestone", "milestone": linear.MILESTONE}
        issue = linear.issue(1)
        unread = [{"type": "blocks", "issue": None}]
        waiting = [{"type": "blocks", "issue": linear.issue(2)}]
        newer = "2024-05-09T13:37:42.451Z"
        cases: tuple[
            tuple[str, list[dict[str, Any]], list[dict[str, Any]], str, list[str] | None], ...
        ] = (
            ("newer unknown", [], unread, newer, None),
            ("equal unknown", [], unread, issue["updatedAt"], None),
            ("conflicting measured", [], waiting, issue["updatedAt"], None),
            ("agreeing complete", [], [], issue["updatedAt"], []),
            ("newer measured", unread, waiting, newer, ["ORC-2"]),
        )
        for label, left, right, revision, expected in cases:
            first = self.read_linear_plan(project, [dict(issue, inverseRelations=left)])
            second = self.read_linear_plan(
                milestone, [dict(issue, inverseRelations=right, updatedAt=revision)]
            )
            for data in ((first, second), (second, first)):
                with self.subTest(case=label, reverse=data[0] is second):
                    plan = model.PlanModel((), (), (), (), (), (), (), (), None)
                    merged = publish._merge_tracker_rows(plan, data, {}, lambda _: (None, None))
                    (lane,) = publish._project(merged, {})["lanes"]
                    self.assertEqual(expected, lane.get("waitsOn"))
                    self.assertNotIn("waitsOnOmitted", lane)

    def test_a_reader_sees_each_linear_goals_own_completion_condition_in_the_plan(self) -> None:
        project = {
            **linear.DECLARATION,
            "done_when": "The orchard inventory is published.",
        }
        milestone = {
            **linear.DECLARATION,
            "kind": "milestone",
            "milestone": linear.MILESTONE,
            "done_when": "Every tree is mapped." + "🌳" * 107,
        }
        without_condition = dict(milestone)
        del without_condition["done_when"]
        for second in (milestone, without_condition):
            with self.subTest(configured="done_when" in second):
                self.tracker_plan(trackers=[project, second])
                app = self.application()
                loaded = settings.load(str(self.home))
                self.assertIsNotNone(loaded.settings, loaded.detail)
                observations = tuple(
                    tracker_refresh.Observation(
                        self.read_linear_plan(source), observed_at=time.monotonic()
                    )
                    for source in (project, second)
                )
                with mock.patch.object(
                    app.state.plan_trackers, "observe", return_value=observations
                ):
                    payload, _ = self.payload(app)
                self.assertEqual(
                    {
                        "Orchard Inventory": project["done_when"],
                        "Spring Survey": second.get("done_when"),
                    },
                    {goal["title"]: goal["doneWhen"] for goal in payload["goals"]},
                )

    def test_a_reader_sees_the_completion_condition_across_tracker_aliases(self) -> None:
        first = "The catalogue is published."
        other = "Every branch has verified its stock."
        for conditions in (
            (None, None),
            (first, None),
            (None, first),
            (first, first),
            (first, other),
        ):
            declarations = [linear.DECLARATION, {**linear.DECLARATION, "project": linear.PROJECT}]
            reads = []
            for index, (selector, condition) in enumerate(
                zip(declarations, conditions, strict=True)
            ):
                declaration = (
                    selector if condition is None else {**selector, "done_when": condition}
                )
                data = self.read_linear_plan(declaration, None if index == 0 else [])
                reads.append((declaration, data))
            for times in ((100, 110), (110, 100)):
                with self.subTest(conditions=conditions, times=times):
                    payload = self.linear_ask_payload(
                        (reads[0][0], reads[0][1], times[0]),
                        (reads[1][0], reads[1][1], times[1]),
                    )
                    newest = times.index(max(times))
                    (goal,) = payload["goals"]
                    self.assertEqual(reads[newest][1].goals[0].lanes, tuple(goal["lanes"]))
                    self.assertEqual(conditions[0] or conditions[1], goal["doneWhen"])
                    (update,) = payload["trackerRead"]["updates"]
                    self.assertEqual(
                        []
                        if goal["doneWhen"] == conditions[newest]
                        else [{**goal, "doneWhen": conditions[newest]}],
                        update["goals"]["upsert"],
                    )

    def test_a_reader_sees_the_completion_condition_when_the_tracker_link_is_private(self) -> None:
        from . import test_plan_github as github  # noqa: PLC0415

        condition = "Readers can collect their orders."
        payload, _ = self.tracker_ask_payload(
            (
                {**github.MILESTONE, "done_when": condition},
                (github.MILESTONE_INFO, github.milestone_page(github.issue(1))),
            ),
            private={"roots": [], "markers": [{"value": "paper-kite", "mode": "component"}]},
        )
        (goal,) = payload["goals"]
        (source,) = payload["sources"]
        self.assertEqual(github.MILESTONE_INFO["title"], goal["title"])
        self.assertEqual(condition, goal["doneWhen"])
        self.assertIsNone(source["link"])

    def test_a_reader_sees_a_masked_credential_in_a_tracker_completion_condition(self) -> None:
        from . import test_plan_github as github  # noqa: PLC0415

        canary = "xoxb-225556655-example-token"
        condition = f"Audit {canary} at https://audit.example.test/private/draft"
        payload, body = self.tracker_ask_payload(
            (
                {**github.MILESTONE, "done_when": condition},
                (github.MILESTONE_INFO, github.milestone_page(github.issue(1))),
            ),
        )
        (goal,) = payload["goals"]
        self.assertEqual("Audit xoxb-…REDACTED at audit.example.test", goal["doneWhen"])
        self.assertNotIn(canary.encode(), body)

    def test_a_reader_gets_not_found_for_the_retired_plan_diagnosis_url(self) -> None:
        status, _, _ = request(self.application(), path="/api/plan-diagnosis")
        self.assertEqual(404, status)

    def test_a_reader_sees_tracker_availability_without_completion_conflicts_in_diagnosis(
        self,
    ) -> None:
        first = "The catalogue is published."
        second = "Stock is verified."
        self.tracker_plan(
            trackers=[
                {**linear.DECLARATION, "done_when": first},
                {**linear.DECLARATION, "project": linear.PROJECT, "done_when": second},
            ]
        )
        app = self.application()
        args = cli.build_parser().parse_args(["--diagnose", "--port", "8000"])
        instance = {"pid": os.getpid(), "started": app.state.server_started}
        reply = json.dumps({**instance, "conflicts": [[1, 2]]}).encode()
        output = io.StringIO()
        with (
            mock.patch.object(cli, "build_application", return_value=app),
            mock.patch.object(lifecycle, "read_state", return_value=instance),
            mock.patch.object(
                loopback_transport, "exchange", return_value=(200, reply)
            ) as exchange,
            contextlib.redirect_stdout(output),
        ):
            self.assertEqual(0, cli.run_one_shot(args, app.config, app.state))
        diagnosis = output.getvalue()
        self.assertIn("Tracker 1. linear project (linear):", diagnosis)
        self.assertIn("Tracker 2. linear project (linear):", diagnosis)
        self.assertNotIn("done_when conflicts", diagnosis)
        self.assertNotIn(first, diagnosis)
        self.assertNotIn(second, diagnosis)
        exchange.assert_not_called()

    def test_a_linear_only_plan_shows_both_sources_and_joins_their_shared_lane(self) -> None:
        project = linear.DECLARATION
        milestone = {**project, "kind": "milestone", "milestone": linear.MILESTONE}
        data = (self.read_linear_plan(project), self.read_linear_plan(milestone))
        lane_id = data[0].lanes[0].slug
        self.tracker_plan(trackers=[project, milestone], lane_folders={lane_id: str(self.hull)})
        app = self.application()
        app.snapshot.publish(
            (app.config.window_hours, False),
            b"{}",
            folders=(("claude", "public", str(self.hull), False),),
        )
        observations = tuple(tracker_refresh.Observation(read, observed_at=100.0) for read in data)
        with (
            mock.patch.object(app.state.plan_trackers, "observe", return_value=observations),
            mock.patch.object(app.state.plan_trackers, "_clock", return_value=101.0),
        ):
            payload, body = self.payload(app)
        self.assertEqual(
            [
                (row["kind"], row["label"], row["state"], row["position"])
                for row in payload["sources"]
            ],
            [
                ("linear project", "Linear project", "ok", None),
                ("linear milestone", "Linear project milestone", "ok", None),
            ],
        )
        project_goal, milestone_goal = payload["goals"]
        self.assertEqual("Orchard Inventory", project_goal["title"])
        self.assertEqual("Spring Survey", milestone_goal["title"])
        self.assertEqual({"label": "Target", "at": linear.TARGET}, project_goal["date"])
        self.assertIn(
            {"label": "Completed", "at": linear.COMPLETED}, project_goal["additionalDates"]
        )
        self.assertEqual({"label": "Target", "at": "2024-04-30"}, milestone_goal["date"])
        self.assertEqual([], milestone_goal["additionalDates"])
        self.assertEqual([[lane_id], [lane_id]], [goal["lanes"] for goal in payload["goals"]])
        self.assertEqual(1, len(payload["lanes"]))
        lane = payload["lanes"][0]
        self.assertEqual("done", lane["state"])
        self.assertEqual({"label": "Updated", "at": linear.UPDATED}, lane["date"])
        self.assertEqual([{"label": "Completed", "at": linear.COMPLETED}], lane["additionalDates"])
        self.assertEqual(['session:["claude","public"]'], session_reference_keys(lane["sessions"]))
        self.assertEqual(
            {
                "freshForMs": 29_000,
                "localGoals": [],
                "localLanes": [],
                "localSources": [
                    {**source, "state": "expired", "reason": "expired"}
                    for source in payload["sources"]
                ],
                "updates": [],
            },
            payload["trackerRead"],
        )
        self.assertFalse(payload["trackerAsksEnabled"])
        self.assertIsNone(payload["trackerAsks"])
        self.assertIsNone(payload["trackerAsksFreshForMs"])
        self.assertNotIn(os.fsencode(self.hull), body)

    def test_selectors_for_the_same_project_keep_the_freshest_complete_membership(self) -> None:
        by_name = linear.DECLARATION
        by_id = {**by_name, "project": linear.PROJECT}
        older = self.read_linear_plan(by_name)
        newer = self.read_linear_plan(by_id, [])
        reads = (
            (by_name, tracker_refresh.Observation(older, observed_at=100.0)),
            (by_id, tracker_refresh.Observation(newer, observed_at=110.0)),
        )
        for order in (reads, reads[::-1]):
            with self.subTest(order=order[0][0]["project"]):
                self.tracker_plan(trackers=[declaration for declaration, _ in order])
                app = self.application()
                with (
                    mock.patch.object(
                        app.state.plan_trackers,
                        "observe",
                        return_value=tuple(observation for _, observation in order),
                    ),
                    mock.patch.object(app.state.plan_trackers, "_clock", return_value=120.0),
                ):
                    payload, _ = self.payload(app)
                self.assertEqual([[]], [goal["lanes"] for goal in payload["goals"]])
                self.assertEqual([], payload["lanes"])
                self.assertCountEqual(
                    ["ok", "empty"], [source["state"] for source in payload["sources"]]
                )
                (update,) = payload["trackerRead"]["updates"]
                self.assertEqual({"remove": [], "upsert": []}, update["lanes"])

    def test_shared_issue_dates_use_the_latest_revision_and_withhold_disputed_ties(self) -> None:
        project = linear.DECLARATION
        milestone = {**project, "kind": "milestone", "milestone": linear.MILESTONE}
        first = {
            **linear.issue(kind="completed"),
            "dueDate": "2024-04-20",
            "completedAt": linear.COMPLETED,
        }
        newer_update = "2024-04-10T10:00:00Z"
        older = self.read_linear_plan(project, [first])
        for updated, due, completed, expected in (
            (newer_update, "2024-05-04", None, [{"label": "Due", "at": "2024-05-04"}]),
            (newer_update, None, None, []),
            (
                linear.UPDATED,
                "2024-05-04",
                linear.COMPLETED,
                [{"label": "Completed", "at": linear.COMPLETED}],
            ),
            (linear.UPDATED, None, None, []),
        ):
            other = self.read_linear_plan(
                milestone,
                [
                    {
                        **linear.issue(kind="started"),
                        "updatedAt": updated,
                        "dueDate": due,
                        "completedAt": completed,
                    }
                ],
            )
            reads = (
                (project, tracker_refresh.Observation(older, observed_at=110.0)),
                (milestone, tracker_refresh.Observation(other, observed_at=100.0)),
            )
            for order in (reads, reads[::-1]):
                with self.subTest(updated=updated, due=due, order=order[0][0]["kind"]):
                    self.tracker_plan(trackers=[declaration for declaration, _ in order])
                    app = self.application()
                    with (
                        mock.patch.object(
                            app.state.plan_trackers,
                            "observe",
                            return_value=tuple(observation for _, observation in order),
                        ),
                        mock.patch.object(app.state.plan_trackers, "_clock", return_value=120.0),
                    ):
                        payload, _ = self.payload(app)
                    (lane,) = payload["lanes"]
                    self.assertEqual({"label": "Updated", "at": updated}, lane["date"])
                    self.assertEqual(expected, lane["additionalDates"])
                    self.assertIsNone(lane["state"])

    def test_a_mixed_tracker_plan_expires_linear_rows_without_affecting_github_asks(self) -> None:
        github = {
            "provider": "github",
            "kind": "project",
            "owner": "owner",
            "number": 1,
            "status_field": "PVT_status",
            "words": {"Planned": "not_started"},
            "ask_labels": ["needs-material-review"],
        }
        linear_data = self.read_linear_plan(linear.DECLARATION)
        self.tracker_plan(
            trackers=[linear.DECLARATION, github],
            lane_folders={linear_data.lanes[0].slug: str(self.hull)},
        )
        app = self.application()
        app.snapshot.publish(
            (app.config.window_hours, False),
            b"{}",
            folders=(("claude", "public", str(self.hull), False),),
        )
        github_data = self.measured_tracker_data()
        observations = (
            tracker_refresh.Observation(linear_data, observed_at=100.0),
            tracker_refresh.Observation(github_data, observed_at=110.0),
        )
        with (
            mock.patch.object(app.state.plan_trackers, "observe", return_value=observations),
            mock.patch.object(app.state.plan_trackers, "_clock", return_value=129.0) as clock,
        ):
            fresh, _ = self.payload(app)
            clock.return_value = 130.0
            expired, _ = self.payload(app)
        self.assertEqual(
            [("Linear project", None, "ok"), ("GitHub project", None, "ok")],
            [(row["label"], row["position"], row["state"]) for row in fresh["sources"]],
        )
        self.assertEqual(
            ["Orchard Inventory", "Finish the model"], [g["title"] for g in fresh["goals"]]
        )
        self.assertEqual(
            ['session:["claude","public"]'], session_reference_keys(fresh["lanes"][0]["sessions"])
        )
        self.assertEqual(1_000, fresh["trackerRead"]["freshForMs"])
        (update,) = fresh["trackerRead"]["updates"]
        self.assertEqual(set(update), publish.PLAN_ITEM_FIELDS["trackerRead.update"])
        for key in ("goals", "lanes"):
            self.assertEqual(set(update[key]), publish.PLAN_ITEM_FIELDS["trackerRead.changes"])
        self.assertEqual(11_000, update["freshForMs"])
        self.assertEqual([fresh["goals"][0]["id"]], update["goals"]["remove"])
        self.assertEqual([fresh["lanes"][0]["id"]], update["lanes"]["remove"])
        self.assertEqual(["expired", "ok"], [row["state"] for row in update["sources"]])
        self.assertEqual(11_000, fresh["trackerAsksFreshForMs"])
        self.assertEqual(["Build the hull"], [ask["title"] for ask in fresh["trackerAsks"]])
        self.assertEqual(
            [("Linear project", "expired"), ("GitHub project", "ok")],
            [(row["label"], row["state"]) for row in expired["sources"]],
        )
        self.assertEqual(["Finish the model"], [g["title"] for g in expired["goals"]])
        self.assertEqual(["hull"], [lane["id"] for lane in expired["lanes"]])
        self.assertEqual(10_000, expired["trackerRead"]["freshForMs"])
        self.assertEqual(fresh["trackerAsks"], expired["trackerAsks"])
        self.assertEqual(10_000, expired["trackerAsksFreshForMs"])

    def test_expiring_one_github_read_recomputes_the_shared_lane(self) -> None:
        self.tracker_plan(count=2)
        app = self.application()
        observations = (
            tracker_refresh.Observation(self.tracker_data("remote-a"), observed_at=100.0),
            tracker_refresh.Observation(
                self.tracker_data("remote-b", state="running"), observed_at=110.0
            ),
        )
        with (
            mock.patch.object(app.state.plan_trackers, "observe", return_value=observations),
            mock.patch.object(app.state.plan_trackers, "_clock", return_value=129.0),
        ):
            payload, _ = self.payload(app)
        self.assertIsNone(payload["lanes"][0]["state"])
        (update,) = payload["trackerRead"]["updates"]
        self.assertEqual({"remove": ["remote-a"], "upsert": []}, update["goals"])
        self.assertEqual([], update["lanes"]["remove"])
        self.assertEqual(
            [("hull", "running")], [(row["id"], row["state"]) for row in update["lanes"]["upsert"]]
        )

    def test_missing_tracker_lane_folder_is_reported_without_a_path_or_a_diagnostic_read(
        self,
    ) -> None:
        missing = self.hull / "missing"
        self.tracker_plan(asks=1, lane_folders={"hull": str(missing)})
        app = self.application()
        tracker = tracker_refresh.Observation(
            self.measured_tracker_data(), observed_at=time.monotonic()
        )
        with mock.patch.object(app.state.plan_trackers, "observe", return_value=(tracker,)) as read:
            payload, body = self.payload(app)
            read.reset_mock()
            report = diagnostics._plan_report(app.state)
            read.assert_not_called()
        self.assertIsNone(payload["lanes"][0]["sessions"])
        self.assertEqual("Build the hull", payload["trackerAsks"][0]["title"])
        self.assertNotIn(os.fsencode(missing), body)
        self.assertNotIn(str(missing), json.dumps(report))
        self.assertIn(
            {
                "kind": "lane folder",
                "label": "hull",
                "fileLabel": None,
                "position": None,
                "state": "refused",
                "reason": "missing",
                "link": None,
            },
            payload["sources"],
        )
        self.assertIn({"kind": "lane folder", "reason": "missing"}, report["sources"])

    def test_mixed_goals_share_one_lane_and_conflicting_explicit_states_are_unmeasured(
        self,
    ) -> None:
        self.tracker_plan(mixed=True, count=2)
        (self.briefs / "hull.md").write_text("## Goal\nLocal brief\n\n*Serves*: G1\n")
        self.log.write_text("2026-01-02T03:04:05Z note hull:1 Started\n", encoding="utf-8")
        app = self.application()
        now = time.monotonic()
        results = (
            tracker_refresh.Observation(self.tracker_data("remote-a"), observed_at=now),
            tracker_refresh.Observation(
                self.tracker_data("remote-b", state="running"), observed_at=now
            ),
        )
        with mock.patch.object(app.state.plan_trackers, "observe", return_value=results):
            payload, _ = self.payload(app)
        self.assertEqual(len([lane for lane in payload["lanes"] if lane["id"] == "hull"]), 1)
        self.assertIsNone(next(lane for lane in payload["lanes"] if lane["id"] == "hull")["state"])
        self.assertEqual([goal["lanes"] for goal in payload["goals"][-2:]], [["hull"], ["hull"]])
        fallback = payload["trackerRead"]
        self.assertEqual(fallback["localLanes"][0]["title"], "Local brief")
        self.assertIsNotNone(fallback["localLanes"][0]["date"])
        for key, rows in (("goals", fallback["localGoals"]), ("lanes", fallback["localLanes"])):
            with self.subTest(fallback=key):
                self.assertTrue(rows)
                for row in rows:
                    optional = (
                        {"waitsOn", "waitsOnOmitted", "reason", "summary", "checklist"}
                        if key == "lanes"
                        else {"itemCap"}
                    )
                    self.assertEqual(set(row), publish.PLAN_ITEM_FIELDS[key] - optional)
                    if row["date"] is not None:
                        self.assertEqual(set(row["date"]), publish.PLAN_ITEM_FIELDS["date"])

    def test_file_and_project_conflict_is_unmeasured_with_or_without_a_brief(self) -> None:
        from .test_plan_github import PROJECT, issue  # noqa: PLC0415

        self.tracker_plan(mixed=True, trackers=[PROJECT])
        config_file = self.home / settings.FILENAME
        document = json.loads(config_file.read_bytes())
        document["tracker"]["lane_column"] = "Lane"
        config_file.write_text(json.dumps(document), encoding="utf-8")
        goal = tracker_github._goal("project", "PVT_example_board", "Project goal")
        project = tracker_github._rows(goal, [(issue(1), ("done", None))])
        slug = project.lanes[0].slug
        table = f"| Item | Lane | Status |\n| --- | --- | --- |\n| Prepare | {slug} | driving |\n"
        self.write_sources({"tracker": table})
        app = self.application()
        observation = tracker_refresh.Observation(project, observed_at=time.monotonic())
        brief = self.briefs / f"{slug}.md"
        with mock.patch.object(app.state.plan_trackers, "observe", return_value=(observation,)):
            brief.write_text("## Goal\nLocal work\n", encoding="utf-8")
            with self.subTest(brief=True):
                self.assertIsNone(self.payload(app)[0]["lanes"][0]["state"])
            brief.unlink()
            with self.subTest(brief=False):
                self.assertIsNone(self.payload(app)[0]["lanes"][0]["state"])

    def test_ambiguous_file_rows_do_not_take_the_ordinary_tracker_state(self) -> None:
        from .test_plan_github import MILESTONE, issue  # noqa: PLC0415

        self.write_sources(STAND_IN)
        self.configure(tracker={"lane_column": "Lane"})
        config_file = self.home / settings.FILENAME
        document = json.loads(config_file.read_bytes())
        document["trackers"] = [MILESTONE]
        config_file.write_text(json.dumps(document), encoding="utf-8")
        goal = tracker_github._goal("milestone", "MI_example_7", "Milestone goal")
        milestone = tracker_github._rows(
            goal,
            [(issue(1, state="CLOSED", reason="COMPLETED"), None)],
        )
        slug = milestone.lanes[0].slug
        table = f"| Item | Lane | Status |\n| --- | --- | --- |\n| Prepare | {slug} | driving |\n"
        self.write_sources({"tracker": table})
        (self.briefs / f"{slug}.md").write_text("## Goal\nLocal work\n", encoding="utf-8")
        app = self.application()
        observation = tracker_refresh.Observation(milestone, observed_at=time.monotonic())
        with mock.patch.object(app.state.plan_trackers, "observe", return_value=(observation,)):
            self.assertEqual(self.payload(app)[0]["lanes"][0]["state"], "running")
            self.write_sources({"tracker": table + f"| Recheck | {slug} | open |\n"})
            self.assertIsNone(self.payload(app)[0]["lanes"][0]["state"])

    def test_ordinary_reads_that_disagree_leave_a_shared_lane_unmeasured(self) -> None:
        from .test_plan_github import MILESTONE, PARENT, issue  # noqa: PLC0415

        self.tracker_plan(trackers=[MILESTONE, PARENT])
        app = self.application()
        closed = tracker_github._rows(
            tracker_github._goal("milestone", "MI_example_7", "Milestone goal"),
            [(issue(1, state="CLOSED"), None)],
        )
        opened = tracker_github._rows(
            tracker_github._goal("parent-issue", "I_example_parent", "Parent goal"),
            [(issue(1), None)],
        )
        now = time.monotonic()
        observations = tuple(
            tracker_refresh.Observation(data, observed_at=now) for data in (closed, opened)
        )
        with mock.patch.object(app.state.plan_trackers, "observe", return_value=observations):
            payload, _ = self.payload(app)
        self.assertIsNone(payload["lanes"][0]["state"])

    def test_incomplete_tracker_reads_withdraw_rows_and_complete_empty_reads_are_distinct(
        self,
    ) -> None:
        self.tracker_plan(asks=1)
        app = self.application()
        now = time.monotonic()
        for result, status, reason in (
            (
                tracker_refresh.Observation(reason=tracker_cli.Reason.SIGNED_OUT),
                "refused",
                "signed-out",
            ),
            (
                tracker_refresh.Observation(reason=tracker_cli.Reason.SIGNED_OUT, retrying=True),
                "retrying",
                "signed-out",
            ),
            (
                tracker_refresh.Observation(reason=tracker_cli.Reason.PARTIAL),
                "refused",
                "partial-result",
            ),
            (
                tracker_refresh.Observation(reason=tracker_cli.Reason.REFRESHING),
                "refreshing",
                "refreshing",
            ),
            (
                tracker_refresh.Observation(reason=tracker_cli.Reason.REFRESHING, retrying=True),
                "refreshing",
                "refreshing",
            ),
            (tracker_refresh.Observation(retrying=True), "refused", "cli-failed"),
            (
                tracker_refresh.Observation(self.tracker_data(), observed_at=now - 31),
                "expired",
                "expired",
            ),
            (
                tracker_refresh.Observation(self.tracker_data(empty=True), observed_at=now),
                "empty",
                None,
            ),
        ):
            with (
                self.subTest(status=status, reason=reason),
                mock.patch.object(app.state.plan_trackers, "observe", return_value=(result,)),
            ):
                payload, _ = self.payload(app)
                self.assertEqual(payload["sources"][0]["state"], status)
                self.assertEqual(payload["sources"][0]["reason"], reason)
                self.assertEqual(payload["lanes"], [])
                self.assertEqual(len(payload["goals"]), int(status == "empty"))
                if status != "empty":
                    self.assertIsNone(payload["trackerRead"])
                    self.assertTrue(payload["trackerAsksEnabled"])
                    self.assertIsNone(payload["trackerAsks"])
                    self.assertIsNone(payload["trackerAsksFreshForMs"])

    def measured_tracker_data(
        self, goal_id: str = "remote", *, matches: bool = True
    ) -> model.TrackerData:
        data = self.tracker_data(goal_id, state="not_started")
        issue = model.TrackerAskIssue(data.lanes[0], matches, frozenset({"needs-material-review"}))
        return replace(data, ask_read=model.TrackerAskRead("reader", (issue,)))

    def tracker_ask_payload(
        self,
        *reads: tuple[dict[str, Any], tuple[dict[str, Any], ...]],
        private: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any], bytes]:
        from . import test_plan_github as github  # noqa: PLC0415

        document: dict[str, Any] = {
            "version": 1,
            "trackers": [declaration for declaration, _ in reads],
        }
        if private is not None:
            document["private"] = private
        (self.home / settings.FILENAME).write_text(json.dumps(document), encoding="utf-8")
        app = self.application()
        results = []
        for declaration, responses in reads:
            child = mock.Mock()
            child.read_json.side_effect = github.AskReplay().child_reply(responses)
            data = tracker_github.read(tracker_source.declaration(declaration), child)
            results.append(tracker_refresh.Observation(data, observed_at=time.monotonic()))
        with mock.patch.object(app.state.plan_trackers, "observe", return_value=tuple(results)):
            return self.payload(app)

    def linear_ask_payload(
        self, *reads: tuple[dict[str, Any], model.TrackerData, float]
    ) -> dict[str, Any]:
        self.tracker_plan(trackers=[declaration for declaration, _, _ in reads])
        app = self.application()
        observations = tuple(
            tracker_refresh.Observation(data, observed_at=at) for _, data, at in reads
        )
        with (
            mock.patch.object(app.state.plan_trackers, "observe", return_value=observations),
            mock.patch.object(app.state.plan_trackers, "_clock", return_value=120),
        ):
            return self.payload(app)[0]

    def work_map_reads(
        self,
        *reads: model.TrackerData,
        trackers: list[dict[str, Any]] | None = None,
        wait: bool = False,
    ) -> dict[str, Any]:
        options: dict[str, Any] = {"trackers": trackers} if trackers is not None else {}
        if wait:
            options["lane_folders"] = {reads[0].lanes[0].slug: str(self.hull)}
        self.tracker_plan(count=len(reads), asks=len(reads), **options)
        app = self.application()
        if wait:
            app.snapshot.publish(
                (app.config.window_hours, False),
                b"{}",
                now=app.clock(),
                folders=(("claude", "one", str(self.hull), False),),
                waiting=(("claude", "one", "Claude"),),
            )
        observations = tuple(
            tracker_refresh.Observation(data, observed_at=time.monotonic()) for data in reads
        )
        with mock.patch.object(app.state.plan_trackers, "observe", return_value=observations):
            return self.payload(app)[0]

    def test_a_reader_keeps_unresolved_tracker_states_unmeasured_beside_an_ask(self) -> None:
        ask = self.measured_tracker_data()
        for source_state, other in (
            (None, None),
            ("Status not recognised", None),
            ("done", "dropped"),
            ("done", "running"),
        ):
            for live_signals in (False, True):
                with self.subTest(state=source_state, other=other, live_signals=live_signals):
                    lane = replace(
                        ask.lanes[0],
                        state=source_state,
                        issue=model.IssueRef("github", "owner/repo", "7"),
                        blocked_labels=model.BlockedLabels(frozenset({"Hold"}))
                        if live_signals
                        else None,
                    )
                    copies = [replace(ask, lanes=(lane,))]
                    if other is not None:
                        copies.append(
                            replace(
                                self.measured_tracker_data("other"),
                                lanes=(replace(lane, state=other),),
                            )
                        )
                    payload = self.work_map_reads(*copies, wait=live_signals)
                    (row,) = payload["lanes"]
                    self.assertEqual(
                        "Status not recognised"
                        if source_state == "Status not recognised"
                        else None,
                        row["state"],
                    )
                    self.assertNotIn("reason", row)
                    self.assertEqual(row["id"], payload["trackerAsks"][0]["itemId"])
                    if live_signals:
                        self.assertEqual(1, len(row["sessions"]))

    def test_a_reader_keeps_done_or_dropped_when_the_item_has_an_ask_and_a_session_wait(
        self,
    ) -> None:
        ask = self.measured_tracker_data()
        for source_state in ("done", "dropped"):
            with self.subTest(state=source_state):
                lane = replace(ask.lanes[0], state=source_state)
                payload = self.work_map_reads(replace(ask, lanes=(lane,)), wait=True)
                (row,) = payload["lanes"]
                self.assertEqual(source_state, row["state"])
                self.assertEqual(row["id"], payload["trackerAsks"][0]["itemId"])
                self.assertEqual(
                    ['session:["claude","one"]'], session_reference_keys(row["sessions"])
                )

    def test_a_reader_sees_an_assignment_only_while_current_shared_evidence_supports_it(
        self,
    ) -> None:
        label = linear.ASK_LABEL
        project = {**linear.DECLARATION, "ask_labels": [label]}
        milestone = {**project, "kind": "milestone", "milestone": linear.MILESTONE}
        positive = linear.ask_issue(kind="started")
        first = self.read_linear_plan(project, [positive])
        membership_only = {key: value for key, value in milestone.items() if key != "ask_labels"}
        over_cap = [*positive["labels"], *({"name": f"label-{n}"} for n in range(49))]
        for kind, declaration, row, viewer in (
            (
                "newer without a rule",
                membership_only,
                {**linear.issue(kind="started"), "updatedAt": "2024-05-09T13:37:42.451Z"},
                linear.VIEWER_ID,
            ),
            ("viewer changed", milestone, positive, linear.OTHER_ID),
            (
                "viewers each see their own assignment",
                milestone,
                linear.ask_issue(kind="started", assignee=linear.OTHER_ID),
                linear.OTHER_ID,
            ),
            ("labels unavailable", milestone, {**positive, "labels": None}, linear.VIEWER_ID),
            ("labels capped", milestone, {**positive, "labels": over_cap}, linear.VIEWER_ID),
            (
                "issue identity conflicts",
                milestone,
                {**positive, "identifier": "ORC-4", "url": linear.issue(4)["url"]},
                linear.VIEWER_ID,
            ),
        ):
            second = self.read_linear_plan(declaration, [row], viewer=viewer)
            reads = ((project, first, 110), (declaration, second, 120))
            for order in (reads, reads[::-1]):
                with self.subTest(kind=kind, first=order[0][0]["kind"]):
                    (item,) = self.linear_ask_payload(*order)["lanes"]
                    self.assertEqual(first.lanes[0].slug, item["id"])
                    self.assertEqual(("running", None), (item["state"], item.get("reason")))

        absent_ask = replace(first, ask_read=model.TrackerAskRead(linear.VIEWER_ID, ()))
        copies = (
            (project, first, 110),
            (
                milestone,
                replace(self.read_linear_plan(milestone, [positive]), ask_read=absent_ask.ask_read),
                120,
            ),
        )
        for order in (copies, copies[::-1]):
            (item,) = self.linear_ask_payload(*order)["lanes"]
            self.assertEqual(("running", None), (item["state"], item.get("reason")))

        unrelated = self.read_linear_plan(milestone, [{**linear.ask_issue(4), "labels": None}])
        for order in (
            ((project, first, 110), (milestone, unrelated, 120)),
            ((milestone, unrelated, 120), (project, first, 110)),
        ):
            payload = self.linear_ask_payload(*order)
            item = next(row for row in payload["lanes"] if row["id"] == first.lanes[0].slug)
            self.assertEqual(
                ("waiting", f"Labelled {label} and assigned to you."),
                (item["state"], item.get("reason")),
            )
            self.assertIsNone(payload["trackerAsks"])

    def test_a_reader_sees_an_assigned_ask_when_copies_match_different_allowed_labels(self) -> None:
        labels = [linear.ASK_LABEL, "needs-choice"]
        project = {**linear.DECLARATION, "ask_labels": labels}
        milestone = {**project, "kind": "milestone", "milestone": linear.MILESTONE}
        first = self.read_linear_plan(project, [linear.ask_issue(kind="started")])
        second = self.read_linear_plan(
            milestone, [linear.ask_issue(kind="started", label="needs-choice")]
        )
        reads = ((project, first, 110), (milestone, second, 120))
        for order in (reads, reads[::-1]):
            with self.subTest(first=order[0][0]["kind"]):
                payload = self.linear_ask_payload(*order)
                (row,) = payload["lanes"]
                (ask,) = payload["trackerAsks"]
                self.assertEqual(
                    ("waiting", "An open tracker ask is assigned to you.", row["id"]),
                    (row["state"], row.get("reason"), ask["itemId"]),
                )

    def test_a_reader_keeps_an_item_state_when_shared_blocked_label_evidence_disagrees(
        self,
    ) -> None:
        label = "Equipment hold"
        project = {**linear.DECLARATION, "blocked_labels": [label]}
        milestone = {**project, "kind": "milestone", "milestone": linear.MILESTONE}
        positive_row = linear.ask_issue(kind="started", label=label)
        first = self.read_linear_plan(project, [positive_row])
        slug = first.lanes[0].slug
        capped = [*positive_row["labels"], *({"name": f"label-{i}"} for i in range(49))]
        for declaration, row, expected in (
            (milestone, {**positive_row, "labels": []}, "running"),
            (milestone, {**positive_row, "labels": None}, "running"),
            (milestone, {**positive_row, "labels": capped}, "running"),
            (milestone, linear.ask_issue(kind="started", label=label.upper()), "running"),
            (
                milestone,
                {**positive_row, "identifier": "ORC-4", "url": linear.issue(4)["url"]},
                "running",
            ),
            (milestone, positive_row, "blocked"),
            (
                {key: value for key, value in milestone.items() if key != "blocked_labels"},
                positive_row,
                "blocked",
            ),
        ):
            second = self.read_linear_plan(declaration, [row])
            copies = ((project, first, 110), (declaration, second, 120))
            for order in (copies, copies[::-1]):
                with self.subTest(
                    expected=expected, labels=row["labels"], first=order[0][0]["kind"]
                ):
                    (item,) = self.linear_ask_payload(*order)["lanes"]
                    self.assertEqual((slug, expected), (item["id"], item["state"]))
                    self.assertEqual(
                        f"Labelled {label}." if expected == "blocked" else None, item.get("reason")
                    )

    def test_a_reader_keeps_the_state_when_two_current_selectors_disagree_on_a_blocked_label(
        self,
    ) -> None:
        project = {**linear.DECLARATION, "blocked_labels": ["Equipment hold"]}
        alias = {**project, "project": linear.PROJECT}
        first = self.read_linear_plan(project, [linear.issue(kind="started")])
        second = self.read_linear_plan(
            alias, [linear.ask_issue(kind="started", label="Equipment hold")]
        )
        copies = ((project, first, 110), (alias, second, 120))
        for order in (copies, copies[::-1]):
            with self.subTest(first=order[0][0]["project"]):
                payload = self.linear_ask_payload(*order)
                (item,) = payload["lanes"]
                self.assertEqual(1, len(payload["goals"]))
                self.assertEqual(
                    (first.lanes[0].slug, "running", None),
                    (item["id"], item["state"], item.get("reason")),
                )

    def test_a_reader_keeps_the_item_when_github_labels_name_a_different_node(self) -> None:
        payload, measured = self.assert_planetarium_state("blocked")
        self.assertEqual("ok", payload["sources"][0]["state"])
        for label_node in (
            {"id": "I_other"},
            {"url": "https://github.com/paper-kite/atlas/issues/99", "number": 99},
        ):
            with self.subTest(label_node=label_node):
                payload, row = self.assert_planetarium_state(
                    "blocked",
                    label_node=label_node,
                    expected="waiting",
                    reason="Labelled needs-me and assigned to you.",
                )
                self.assertEqual(measured["id"], row["id"])
                self.assertEqual("ok", payload["sources"][0]["state"])

    def planetarium_state(self, name: str, **changes: Any) -> dict[str, Any]:
        from . import test_plan_github as github  # noqa: PLC0415

        fixture = work_map_fixture(f"state-{name}.json") | changes
        row = fixture["issue"]
        labels = [fixture[key] for key in ("label", "blocked") if key in fixture]
        declaration = {
            **github.PROJECT,
            "words": {fixture["status"]: fixture["group"]}
            if fixture["group"]
            else {"Other": "running"},
        }
        if "label" in fixture:
            declaration["ask_labels"] = [fixture["label"]]
        if "blocked" in fixture:
            declaration["blocked_labels"] = [fixture["blocked"]]
        details = {
            **row,
            "labels": fixture.get(
                "label_page", github.connection(*({"name": label} for label in labels))
            ),
            "assignees": github.connection({"login": fixture.get("assignee", github.VIEWER)}),
            "blockedBy": github.connection(*fixture.get("dependencies", [])),
        }
        child = mock.Mock()

        def reply(args: tuple[str, ...], *, optional: bool = False) -> Any:
            query = " ".join(args)
            if "query ProjectFields" in query:
                return github.project_fields(github.STATUS_FIELD)
            if not optional:
                self.assertNotIn("labels(", query)
                self.assertNotIn("assignees(", query)
                return github.project_page(github.project_item(row, fixture["status"]))
            if fixture.get("fail_optional"):
                raise tracker_cli.TrackerError(tracker_cli.Reason.PARTIAL)
            if "query ProjectPlacement" in query:
                return {}
            detail = dict(details)
            if "query IssueLabels" in query:
                detail.update(fixture.get("label_node", {}))
            if fixture.get("returned_labels") is not None:
                detail["labels"] = github.connection(
                    *({"name": name} for name in fixture["returned_labels"])
                )
            return {"data": {"viewer": {"login": github.VIEWER}, "nodes": [detail]}}

        child.read_json.side_effect = reply
        data = tracker_github.read(tracker_source.declaration(declaration), child)
        return self.work_map_reads(data, trackers=[declaration], wait=bool(fixture.get("wait")))

    def assert_planetarium_state(
        self, name: str, **changes: Any
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        case = work_map_fixture(f"state-{name}.json") | changes
        payload = self.planetarium_state(name, **changes)
        (row,) = payload["lanes"]
        self.assertEqual(case["expected"], row["state"])
        self.assertEqual(case.get("reason"), row.get("reason"))
        return payload, row

    def test_a_reader_sees_the_strongest_measured_reason_and_no_disputed_explanation(self) -> None:
        self.assert_planetarium_state(
            "blocked",
            status="Equipment unavailable",
            group="blocked",
            reason="The tracker's status is Equipment unavailable.",
            wait=True,
        )
        _, item = self.assert_planetarium_state("waiting", wait=True)
        self.assertEqual(1, len(item["sessions"]))
        _, item = self.assert_planetarium_state(
            "waiting",
            status="Waiting for lens",
            group="waiting",
            wait=True,
            reason="The tracker's status is Waiting for lens.",
        )
        self.assertEqual(1, len(item["sessions"]))

        project = {**linear.DECLARATION, "words": {"Equipment unavailable": "blocked"}}
        milestone = {
            **project,
            "kind": "milestone",
            "milestone": linear.MILESTONE,
            "words": {"Needs new lens": "blocked"},
        }
        first = self.read_linear_plan(project, [linear.issue(name="Equipment unavailable")])
        second = self.read_linear_plan(milestone, [linear.issue(name="Needs new lens")])
        for order in (
            ((project, first, 110), (milestone, second, 120)),
            ((milestone, second, 120), (project, first, 110)),
        ):
            (item,) = self.linear_ask_payload(*order)["lanes"]
            self.assertEqual("blocked", item["state"])
            self.assertNotIn("reason", item)

    def test_a_reader_gets_a_bounded_reason_after_publication_adds_punctuation(self) -> None:
        data = self.tracker_data(state="blocked")
        lane = replace(data.lanes[0], state_reason="The status is " + "x" * 520 + ".")
        (published,) = self.work_map_reads(replace(data, lanes=(lane,)))["lanes"]
        self.assertEqual("blocked", published["state"])
        self.assertEqual(512, len(published["reason"]))
        self.assertTrue(published["reason"].endswith(records.CUT_MARK))

    def test_a_reader_sees_closed_duplicate_and_canceled_reasons_from_structured_states(
        self,
    ) -> None:
        row = work_map_fixture("state-dropped.json")["issue"]
        self.assert_planetarium_state(
            "dropped",
            issue={**row, "stateReason": "DUPLICATE", "comments": "Tracker comment canary"},
            reason="Closed as a duplicate.",
        )
        for kind, reason in (
            ("duplicate", "Marked as a duplicate."),
            ("canceled", "Canceled in the tracker."),
        ):
            with self.subTest(kind=kind):
                row = linear.issue(kind=kind, name="Tracker status canary")
                row.update(title="Tracker title canary", description="Tracker description canary")
                data = self.read_linear_plan(linear.DECLARATION, [row])
                (item,) = self.linear_ask_payload((linear.DECLARATION, data, 110))["lanes"]
                self.assertEqual(("dropped", reason), (item["state"], item.get("reason")))

    def test_a_reader_counts_built_work_as_done_when_their_mapping_says_so(self) -> None:
        self.assert_planetarium_state("done")
        self.assert_planetarium_state("done", group=None, expected="Status not recognised")

    def test_a_reader_sees_their_in_progress_mapping(self) -> None:
        self.assert_planetarium_state("in-progress")

    def test_a_reader_sees_an_open_assigned_ask_override_in_progress(self) -> None:
        payload, row = self.assert_planetarium_state("waiting")
        self.assertEqual(payload["trackerAsks"][0]["itemId"], row["id"])
        self.assert_planetarium_state(
            "waiting", assignee="someone-else", expected="running", reason=None
        )

    def test_a_reader_sees_blocked_and_can_still_find_the_ask(self) -> None:
        payload, row = self.assert_planetarium_state("blocked")
        self.assertEqual(payload["trackerAsks"][0]["itemId"], row["id"])
        self.assert_planetarium_state(
            "blocked",
            returned_labels=["equipment hold", "needs-me"],
            expected="waiting",
            reason="Labelled needs-me and assigned to you.",
        )

    def test_a_reader_keeps_planned_state_when_an_open_issue_blocks_it(self) -> None:
        from . import test_plan_github as github  # noqa: PLC0415

        _, row = self.assert_planetarium_state(
            "planned", dependencies=[github.dependency(github.issue(7))]
        )
        self.assertEqual(1, len(row["waitsOn"]))

    def test_a_reader_sees_why_an_issue_was_dropped_without_its_free_text(self) -> None:
        _, row = self.assert_planetarium_state("dropped")
        self.assertTrue(row["link"].endswith("/issues/26"))
        self.assertNotIn("canary", row["reason"])

    def test_a_reader_keeps_unknown_state_when_the_close_reason_is_unavailable(self) -> None:
        fixture = work_map_fixture("state-dropped.json")
        self.assert_planetarium_state(
            "dropped", issue={**fixture["issue"], "stateReason": None}, expected=None, reason=None
        )

    def test_a_reader_keeps_the_item_when_optional_labels_fail_or_reach_the_cap(self) -> None:
        from . import test_plan_github as github  # noqa: PLC0415

        _, measured = self.assert_planetarium_state("blocked")
        over_cap = [{"name": "Equipment hold"}, *({"name": f"label-{i}"} for i in range(20))]
        for options in (
            {"fail_optional": True},
            {"label_page": github.connection(*over_cap)},
        ):
            with self.subTest(options=options):
                payload, row = self.assert_planetarium_state(
                    "blocked", expected="running", reason=None, **options
                )
                self.assertEqual("ok", payload["sources"][0]["state"])
                self.assertEqual(measured["id"], row["id"])

    def test_a_reader_sees_linear_mapped_reasons_and_a_bounded_label_read(self) -> None:
        project = {
            **linear.DECLARATION,
            "kind": "milestone",
            "milestone": linear.MILESTONE,
            "words": {"Hold at https://d.test/private": "waiting"},
            "blocked_labels": ["Equipment hold"],
        }
        row = linear.issue(kind="started", name="Hold at https://d.test/private")
        for labels, expected in (
            ([{"name": "Equipment hold"}], ("blocked", "Labelled Equipment hold.")),
            (
                [{"name": "Equipment hold"}] * 50,
                ("waiting", "The tracker's status is Hold at d.test."),
            ),
        ):
            with self.subTest(labels=len(labels)):
                data = self.read_linear_plan(project, [{**row, "labels": labels}])
                (lane,) = self.linear_ask_payload((project, data, 110))["lanes"]
                self.assertEqual(expected, (lane["state"], lane.get("reason")))

    def test_a_reader_sees_a_plan_file_state_and_its_reason(self) -> None:
        self.write_sources({"tracker": LANE_TRACKER.replace("fixed", "HOLD")})
        self.configure(tracker={"lane_column": "Lane", "words": {"HOLD": "blocked"}})
        (self.briefs / "hull.md").write_text("## Goal\nBuild the star dome.\n", encoding="utf-8")
        (row,) = self.payload()[0]["lanes"]
        self.assertEqual(
            ("blocked", "The plan file maps this item to Blocked."),
            (row["state"], row.get("reason")),
        )

    def test_a_reader_sees_the_plan_file_folder_and_the_board_wait_on_the_item(self) -> None:
        self.write_sources(STAND_IN)
        self.configure()
        (self.briefs / "hull.md").write_text("## Goal\nFold the dome.\n", encoding="utf-8")
        app = self.application([{"sid": "one", "state": "needs_input", "last_activity": 4_900.0}])
        collect = app.collect

        def collect_with_folder(*, show_all: bool) -> Any:
            board = collect(show_all=show_all)
            sessions.apply_project_identity(app.config, board["sessions"][0], str(self.hull))
            return board

        with mock.patch.object(app, "collect", side_effect=collect_with_folder):
            app.collect_json(show_all=False)
        (row,) = self.payload(app)[0]["lanes"]
        self.assertEqual("waiting", row["state"])
        self.assertTrue(row["reason"].endswith(" session is waiting on you."))
        self.assertEqual(
            [
                {
                    "key": 'session:["claude","one"]',
                    "linkedBy": f"Its folder matches the plan file folder {self.hull.name}.",
                }
            ],
            row["sessions"],
        )

    def test_a_reader_reopening_only_work_map_loses_an_expired_or_invalidated_wait(self) -> None:
        self.tracker_plan(lane_folders={"hull": str(self.hull)})
        app = self.application(collect_memo_sec=10.0)
        clock = mock.Mock(return_value=5_000.0)
        monotonic = mock.Mock(return_value=40.0)
        app.clock, app.monotonic = clock, monotonic
        observation = tracker_refresh.Observation(
            self.tracker_data(state="running"), observed_at=time.monotonic()
        )
        folders = (("claude", "one", str(self.hull), False),)
        waiting = (("claude", "one", "Claude"),)

        def board(show_all: bool, *, wait: bool, valid: bool = True) -> None:
            app.snapshot.publish(
                (app.config.window_hours, show_all),
                b"{}",
                now=clock(),
                monotonic_now=monotonic(),
                validate=lambda: valid,
                folders=folders,
                waiting=waiting if wait else (),
            )

        with mock.patch.object(app.state.plan_trackers, "observe", return_value=(observation,)):
            for show_all in (False, True):
                with self.subTest(show_all=show_all):
                    board(not show_all, wait=False)
                    board(show_all, wait=True)
                    self.assertEqual("waiting", self.payload(app)[0]["lanes"][0]["state"])
                    board(not show_all, wait=False)
                    self.assertEqual("running", self.payload(app)[0]["lanes"][0]["state"])
                    board(show_all, wait=True)
                    clock.return_value += 10
                    (stale,) = self.payload(app)[0]["lanes"]
                    self.assertEqual(("running", None), (stale["state"], stale.get("reason")))
                    self.assertEqual(
                        ['session:["claude","one"]'], session_reference_keys(stale["sessions"])
                    )

                    board(show_all, wait=True)
                    monotonic.return_value += 10
                    self.assertEqual("running", self.payload(app)[0]["lanes"][0]["state"])
                    board(not show_all, wait=True)
                    board(show_all, wait=True, valid=False)
                    self.assertEqual("running", self.payload(app)[0]["lanes"][0]["state"])

                    def publish_without_wait(show_all: bool = show_all) -> bool:
                        board(not show_all, wait=False)
                        return True

                    app.snapshot.publish(
                        (app.config.window_hours, show_all),
                        b"{}",
                        now=clock(),
                        monotonic_now=monotonic(),
                        validate=publish_without_wait,
                        folders=folders,
                        waiting=waiting,
                    )
                    self.assertEqual("running", self.payload(app)[0]["lanes"][0]["state"])
                    app.snapshot.clear()
                    self.assertEqual("running", self.payload(app)[0]["lanes"][0]["state"])

    def test_a_reader_sees_a_board_request_as_waiting_until_the_session_ends(self) -> None:
        self.configure()
        (self.briefs / "hull.md").write_text("## Goal\nFit the projector.\n", encoding="utf-8")
        app = self.application([{"sid": "one", "state": "working", "last_activity": 4_900.0}])
        collect = app.collect
        for ended, question in ((False, "Choose a lens."), (True, "Choose a lens."), (False, " ")):
            with self.subTest(ended=ended, question=question):

                def collect_with_request(
                    *, show_all: bool, ended: bool = ended, question: str = question
                ) -> Any:
                    board = collect(show_all=show_all)
                    row = board["sessions"][0]
                    sessions.apply_project_identity(app.config, row, str(self.hull))
                    if ended:
                        row["ended_at"] = 4_950.0
                    board.update(ask=True, asks=[{"session_id": "one", "question": question}])
                    return board

                app.snapshot.clear()
                with mock.patch.object(app, "collect", side_effect=collect_with_request):
                    app.collect_json(show_all=False)
                (row,) = self.payload(app)[0]["lanes"]
                self.assertEqual(
                    "waiting" if not ended and question.strip() else None, row["state"]
                )
                self.assertEqual(
                    ["session:" + json.dumps(["claude", "one"], separators=(",", ":"))],
                    session_reference_keys(row["sessions"]),
                )
                self.assertNotIn("Choose a lens.", row.get("reason", ""))

    def test_a_reader_sees_the_lane_folder_before_a_matching_branch(self) -> None:
        self.tracker_plan(lane_folders={"hull": str(self.hull)})
        app = self.application()
        data = self.tracker_data()
        lane = replace(data.lanes[0], issue=model.IssueRef("github", "owner/repo", "7"))
        observation = tracker_refresh.Observation(
            replace(data, lanes=(lane,)), observed_at=time.monotonic()
        )
        app.snapshot.publish(
            (app.config.window_hours, False),
            b"{}",
            folders=(("claude", "one", str(self.hull), False),),
        )
        with (
            mock.patch.object(app.state.plan_trackers, "observe", return_value=(observation,)),
            mock.patch.object(
                plan_checkouts,
                "plan_session_checkout",
                return_value=plan_checkouts.PlanCheckout(
                    "7-fold-the-dome", ("github.com", "owner/repo")
                ),
            ) as checkout,
        ):
            (row,) = self.payload(app)[0]["lanes"]
        self.assertEqual(
            [
                {
                    "key": 'session:["claude","one"]',
                    "linkedBy": f"Its folder matches the lane_folders entry hull ({self.hull.name}).",
                }
            ],
            row["sessions"],
        )
        checkout.assert_not_called()

    def test_a_reader_can_see_states_and_joins_without_private_paths_in_explanations(self) -> None:
        path = "/Users/mock/Private/work"
        for changes in (
            {"status": f"Hold {path}", "group": "blocked"},
            {"blocked": f"Hold {path}"},
            {"blocked": f"Hold:{path}"},
            {"blocked": r"Hold C:\Users\mock\Private"},
        ):
            with self.subTest(changes=changes):
                (row,) = self.planetarium_state("blocked", **changes)["lanes"]
                self.assertEqual("blocked", row["state"])
                self.assertNotIn("reason", row)

        data = self.tracker_data(state="running")
        lane = replace(data.lanes[0], issue=model.IssueRef("github", "owner/repo", "7"))
        self.tracker_plan()
        app = self.application()
        key = 'session:["claude","one"]'
        app.snapshot.publish(
            (app.config.window_hours, False),
            b"{}",
            folders=(("claude", "one", str(self.hull), False),),
        )
        observation = tracker_refresh.Observation(
            replace(data, lanes=(lane,)), observed_at=time.monotonic()
        )
        for branch, expected in (
            (f"7{path}", key),
            (
                "feature/7-fold-the-dome",
                {"key": key, "linkedBy": "Its branch feature/7-fold-the-dome names this issue."},
            ),
        ):
            with (
                self.subTest(branch=branch),
                mock.patch.object(app.state.plan_trackers, "observe", return_value=(observation,)),
                mock.patch.object(
                    plan_checkouts,
                    "plan_session_checkout",
                    return_value=plan_checkouts.PlanCheckout(branch, ("github.com", "owner/repo")),
                ),
            ):
                (row,) = self.payload(app)[0]["lanes"]
                self.assertEqual("running", row["state"])
                self.assertEqual([expected], row["sessions"])
                self.assertIsNone(row["sessionsReason"])

    def test_a_reader_sees_the_matched_branch_with_its_text_bounded_and_masked(self) -> None:
        data = self.tracker_data(state="running")
        data = replace(
            data, lanes=(replace(data.lanes[0], issue=model.IssueRef("github", "owner/repo", "7")),)
        )
        self.tracker_plan()
        app = self.application()
        app.snapshot.publish(
            (app.config.window_hours, False),
            b"{}",
            folders=(("claude", "one", str(self.hull), False),),
        )
        observation = tracker_refresh.Observation(data, observed_at=time.monotonic())
        with mock.patch.object(app.state.plan_trackers, "observe", return_value=(observation,)):
            for branch in (
                "7-fold-the-dome",
                "7-fold/xoxb-123456789012-secret/" + "x" * 20,
                "7-fold/" + "x" * 550,
            ):
                with (
                    self.subTest(branch=branch[:30]),
                    mock.patch.object(
                        plan_checkouts,
                        "plan_session_checkout",
                        return_value=plan_checkouts.PlanCheckout(
                            branch, ("github.com", "owner/repo")
                        ),
                    ),
                ):
                    (row,) = self.payload(app)[0]["lanes"]
                    (reference,) = row["sessions"]
                    self.assertIsInstance(reference, dict)
                    self.assertEqual('session:["claude","one"]', reference["key"])
                    self.assertLessEqual(len(reference["linkedBy"]), 512)
                    self.assertNotIn("123456789012", reference["linkedBy"])
                    if branch == "7-fold-the-dome":
                        self.assertEqual(
                            "Its branch 7-fold-the-dome names this issue.", reference["linkedBy"]
                        )
                    self.assertIsNone(row["sessionsReason"])

    def test_saturated_label_pages_abstain_with_or_without_visible_match(self) -> None:
        project = {**linear.DECLARATION, "ask_labels": [linear.ASK_LABEL]}
        for matching in (False, True):
            with self.subTest(matching=matching):
                row = linear.ask_issue(label=linear.ASK_LABEL if matching else "other-0")
                row["labels"].extend({"name": f"other-{i}"} for i in range(1, 50))
                payload = self.linear_ask_payload(
                    (project, self.read_linear_plan(project, [row]), 110)
                )
                self.assertEqual(1, len(payload["goals"]))
                self.assertEqual(1, len(payload["lanes"]))
                self.assertIsNone(payload["trackerAsks"])
                self.assertIsNone(payload["trackerAsksFreshForMs"])

    def test_superseding_closed_alias_withdraws_ask(self) -> None:
        project = {**linear.DECLARATION, "ask_labels": [linear.ASK_LABEL]}
        older = (project, self.read_linear_plan(project, [linear.ask_issue()]), 100)
        for labels in ([], [linear.ASK_LABEL]):
            alias = {**project, "project": linear.PROJECT, "ask_labels": labels}
            if not labels:
                del alias["ask_labels"]
            newer = (
                alias,
                self.read_linear_plan(alias, [linear.ask_issue(kind="completed")]),
                110,
            )
            for reads in ((older, newer), (newer, older)):
                with self.subTest(labels=labels, first=reads[0][0]["project"]):
                    payload = self.linear_ask_payload(*reads)
                    self.assertEqual("done", payload["lanes"][0]["state"])
                    self.assertIsNone(payload["trackerAsks"])
                    self.assertIsNone(payload["trackerAsksFreshForMs"])

    def test_new_alias_member_is_not_a_measured_absence(self) -> None:
        project = {**linear.DECLARATION, "ask_labels": [linear.ASK_LABEL]}
        alias = {**project, "project": linear.PROJECT, "ask_labels": ["unrelated"]}
        older = (project, self.read_linear_plan(project, []), 100)
        newer = (alias, self.read_linear_plan(alias, [linear.ask_issue()]), 110)
        for reads in ((older, newer), (newer, older)):
            with self.subTest(first=reads[0][0]["project"]):
                payload = self.linear_ask_payload(*reads)
                self.assertEqual(1, len(payload["goals"]))
                self.assertEqual(1, len(payload["lanes"]))
                (ask,) = payload["trackerAsks"]
                self.assertEqual(payload["lanes"][0]["id"], ask["lane"])
                self.assertEqual(10_000, payload["trackerAsksFreshForMs"])

    def test_tracker_ask_carries_declared_source_label(self) -> None:
        project = {**linear.DECLARATION, "ask_labels": [linear.ASK_LABEL]}
        milestone = {**project, "kind": "milestone", "milestone": linear.MILESTONE}
        for source in (project, milestone):
            with self.subTest(kind=source["kind"]):
                payload = self.linear_ask_payload(
                    (source, self.read_linear_plan(source, [linear.ask_issue()]), 110)
                )
                self.assertEqual(
                    payload["sources"][0]["label"], payload["trackerAsks"][0]["source"]
                )

    def test_a_reader_gets_no_tracker_asks_when_review_labels_disagree(self) -> None:
        project = {
            **linear.DECLARATION,
            "ask_labels": [linear.ASK_LABEL, "needs-decision"],
            "review_labels": [linear.ASK_LABEL],
        }
        milestone = {
            **linear.DECLARATION,
            "kind": "milestone",
            "milestone": linear.MILESTONE,
            "ask_labels": [linear.ASK_LABEL, "needs-decision"],
        }
        first = (project, self.read_linear_plan(project, [linear.ask_issue()]), 110.0)
        second = (
            milestone,
            self.read_linear_plan(milestone, [linear.ask_issue(label="needs-decision")]),
            120.0,
        )
        for reads in ((first, second), (second, first)):
            with self.subTest(reverse=reads[0] is second):
                result = self.linear_ask_payload(*reads)
                self.assertEqual(1, len(result["lanes"]))
                self.assertIsNone(result["trackerAsks"])
                self.assertIsNone(result["trackerAsksFreshForMs"])

    def test_a_reader_sees_the_current_title_even_when_the_older_source_marks_a_review(
        self,
    ) -> None:
        project = {**linear.DECLARATION, "ask_labels": [linear.ASK_LABEL]}
        milestone = {**project, "kind": "milestone", "milestone": linear.MILESTONE}
        review = {**project, "review_labels": [linear.ASK_LABEL]}
        older = dict(linear.ask_issue(), title="Old title")
        newer = dict(older, title="Current title", updatedAt="2024-05-09T13:37:42.451Z")
        first = (review, self.read_linear_plan(review, [older]), 110.0)
        second = (milestone, self.read_linear_plan(milestone, [newer]), 120.0)
        for reads in ((first, second), (second, first)):
            with self.subTest(reverse=reads[0] is second):
                result = self.linear_ask_payload(*reads)
                (ask,) = result["trackerAsks"]
                self.assertEqual(
                    (
                        "review",
                        "Current title",
                        "Linear project milestone",
                        result["lanes"][0]["id"],
                    ),
                    (ask["kind"], ask["title"], ask["source"], ask["itemId"]),
                )

    def test_a_reader_sees_the_current_ask_source_when_revisions_are_one_nanosecond_apart(
        self,
    ) -> None:
        project = {**linear.DECLARATION, "ask_labels": [linear.ASK_LABEL]}
        milestone = {**project, "kind": "milestone", "milestone": linear.MILESTONE}
        earlier = dict(linear.ask_issue(), title="Z earlier title")
        later = dict(earlier, title="A current title", updatedAt="2024-04-09T13:37:42.451000001Z")
        first = (project, self.read_linear_plan(project, [earlier]), 115.0)
        second = (milestone, self.read_linear_plan(milestone, [later]), 110.0)
        for order in ((first, second), (second, first)):
            with self.subTest(first=order[0][0]["kind"]):
                (ask,) = self.linear_ask_payload(*order)["trackerAsks"]
                self.assertEqual(
                    ("Linear project milestone", "A current title"),
                    (ask["source"], ask["title"]),
                )

    def assert_a_reader_loses_a_superseded_ask(self, *, milestone_asks: bool) -> None:
        project = {**linear.DECLARATION, "ask_labels": [linear.ASK_LABEL]}
        milestone: dict[str, Any] = {
            **linear.DECLARATION,
            "kind": "milestone",
            "milestone": linear.MILESTONE,
        }
        if milestone_asks:
            milestone["ask_labels"] = [linear.ASK_LABEL]
        older = (project, self.read_linear_plan(project, [linear.ask_issue()]), 115.0)
        changes = [
            ("label", linear.ask_issue(label=None)),
            ("assignment", linear.ask_issue(assignee=linear.OTHER_ID)),
        ]
        if not milestone_asks:
            changes.append(("title", dict(linear.ask_issue(), title="Current title")))
        for change, issue in changes:
            issue["updatedAt"] = "2024-04-09T13:37:42.451000001Z"
            newer = (milestone, self.read_linear_plan(milestone, [issue]), 110.0)
            for reads in ((older, newer), (newer, older)):
                with self.subTest(change=change, first=reads[0][0]["kind"]):
                    payload = self.linear_ask_payload(*reads)
                    (lane,) = payload["lanes"]
                    self.assertEqual("not_started", lane["state"])
                    self.assertNotIn("reason", lane)
                    if milestone_asks:
                        self.assertEqual([], payload["trackerAsks"])
                        self.assertEqual(20_000, payload["trackerAsksFreshForMs"])
                    else:
                        self.assertIsNone(payload["trackerAsks"])
                        self.assertIsNone(payload["trackerAsksFreshForMs"])
                        self.assertEqual(20_000, payload["trackerRead"]["freshForMs"])
                        (update,) = payload["trackerRead"]["updates"]
                        self.assertEqual("waiting", update["lanes"]["upsert"][0]["state"])

    def test_a_reader_sees_asks_are_unmeasured_when_only_the_old_source_checks_asks(self) -> None:
        self.assert_a_reader_loses_a_superseded_ask(milestone_asks=False)

    def test_a_reader_gets_a_measured_empty_list_when_a_new_ask_read_withdraws_it(self) -> None:
        self.assert_a_reader_loses_a_superseded_ask(milestone_asks=True)

    def test_a_reader_sees_a_current_review_and_waiting_item_under_the_older_sources_rule(
        self,
    ) -> None:
        project = {
            **linear.DECLARATION,
            "ask_labels": [linear.ASK_LABEL],
            "review_labels": [linear.ASK_LABEL],
        }
        milestone = {
            **linear.DECLARATION,
            "kind": "milestone",
            "milestone": linear.MILESTONE,
            "ask_labels": ["unrelated"],
        }
        newer = dict(
            linear.ask_issue(), title="Current title", updatedAt="2024-05-09T13:37:42.451Z"
        )
        current = (milestone, self.read_linear_plan(milestone, [newer]), 120.0)
        for previous_label in (None, linear.ASK_LABEL):
            older = dict(linear.ask_issue(label=previous_label), title="Old title")
            previous = (project, self.read_linear_plan(project, [older]), 110.0)
            for order in ((previous, current), (current, previous)):
                with self.subTest(previous_label=previous_label, first=order[0][0]["kind"]):
                    payload = self.linear_ask_payload(*order)
                    (item,) = payload["lanes"]
                    (ask,) = payload["trackerAsks"]
                    self.assertEqual(
                        ("review", "Current title", "Linear project", item["id"]),
                        (ask["kind"], ask["title"], ask["source"], ask["itemId"]),
                    )
                    self.assertEqual("waiting", item["state"])
                    self.assertEqual(
                        f"Labelled {linear.ASK_LABEL} and assigned to you.", item["reason"]
                    )

    def test_a_reader_can_tell_a_tracker_review_from_a_decision_and_find_both_items(self) -> None:
        source = {
            **linear.DECLARATION,
            "ask_labels": [linear.ASK_LABEL, "needs-decision"],
            "review_labels": [linear.ASK_LABEL],
        }
        rows = [linear.ask_issue(3), linear.ask_issue(4, label="needs-decision")]
        payload = self.linear_ask_payload((source, self.read_linear_plan(source, rows), 110))
        self.assertEqual(
            {
                lane["id"]: kind
                for lane, kind in zip(payload["lanes"], ("review", "decision"), strict=True)
            },
            {ask.get("itemId"): ask.get("kind") for ask in payload["trackerAsks"]},
        )

    def test_a_github_ask_links_the_issue_its_lane_links(self) -> None:
        from . import test_plan_github as github  # noqa: PLC0415

        payload, _ = self.tracker_ask_payload(
            (
                {**github.MILESTONE, "ask_labels": [github.ASK_LABEL]},
                (
                    github.MILESTONE_INFO,
                    github.with_viewer(github.milestone_page(github.ask_issue())),
                ),
            )
        )
        (ask,) = payload["trackerAsks"]
        (lane,) = (row for row in payload["lanes"] if row["id"] == ask["lane"])
        self.assertEqual("https://github.com/paper-kite/atlas/issues/21", ask["link"])
        self.assertEqual(lane["link"], ask["link"])
        self.assertEqual("github.com", ask["linkHost"])

    def test_a_linear_ask_links_the_issue_its_lane_links(self) -> None:
        project = {**linear.DECLARATION, "ask_labels": [linear.ASK_LABEL]}
        payload = self.linear_ask_payload(
            (project, self.read_linear_plan(project, [linear.ask_issue()]), 110)
        )
        (ask,) = payload["trackerAsks"]
        self.assertEqual("https://linear.app/orchard-labs/issue/ORC-3", ask["link"])
        self.assertEqual(payload["lanes"][0]["link"], ask["link"])
        self.assertEqual("linear.app", ask["linkHost"])

    def test_a_marked_owner_keeps_the_ask_but_drops_its_address(self) -> None:
        from . import test_plan_github as github  # noqa: PLC0415

        payload, _ = self.tracker_ask_payload(
            (
                {**github.MILESTONE, "ask_labels": [github.ASK_LABEL]},
                (
                    github.MILESTONE_INFO,
                    github.with_viewer(github.milestone_page(github.ask_issue())),
                ),
            ),
            private={
                "roots": [],
                "markers": [{"value": "paper-kite", "mode": "component"}],
                "marker_files": [],
            },
        )
        (ask,) = payload["trackerAsks"]
        self.assertIsNone(ask["link"])
        self.assertEqual("github.com", ask["linkHost"])
        (lane,) = [lane for lane in payload["lanes"] if lane["id"] == ask["lane"]]
        self.assertIsNone(lane["link"])

    def test_an_ask_whose_lane_has_no_issue_address_has_no_link(self) -> None:
        data = self.measured_tracker_data()
        lane = replace(data.lanes[0], issue=None)
        asks = publish._tracker_ask_rows(
            {lane.slug: publish._IssueAsk(lane, "Source", "decision", "Assigned to you.")},
            (lane,),
            "github.com",
            None,
        )
        (ask,) = asks
        self.assertIsNone(ask["link"])
        self.assertEqual("github.com", ask["linkHost"])

    def test_triage_and_backlog_issues_can_be_asks(self) -> None:
        project = {**linear.DECLARATION, "ask_labels": [linear.ASK_LABEL]}
        rows = [
            linear.ask_issue(3, kind="triage", name="Triage"),
            linear.ask_issue(4, kind="backlog", name="Backlog"),
        ]
        payload = self.linear_ask_payload((project, self.read_linear_plan(project, rows), 110))
        self.assertEqual(
            ["Catalogue orchard plot 3", "Catalogue orchard plot 4"],
            [ask["title"] for ask in payload["trackerAsks"]],
        )

    def test_different_workspace_viewers_leave_tracker_asks_unmeasured_even_without_issues(
        self,
    ) -> None:
        first = {**linear.DECLARATION, "ask_labels": [linear.ASK_LABEL]}
        second = {**first, "workspace": "other-orchard"}
        for left, right in (
            ([linear.ask_issue()], [linear.ask_issue(assignee=linear.OTHER_ID)]),
            ([linear.ask_issue()], []),
            ([], []),
        ):
            older = (first, self.read_linear_plan(first, left), 100)
            newer = (second, self.read_linear_plan(second, right, viewer=linear.OTHER_ID), 110)
            for reads in ((older, newer), (newer, older)):
                with self.subTest(left=len(left), right=len(right), first=reads[0][0]["workspace"]):
                    payload = self.linear_ask_payload(*reads)
                    self.assertTrue(payload["trackerAsksEnabled"])
                    self.assertEqual(2, len(payload["goals"]))
                    self.assertEqual(len(left) + len(right), len(payload["lanes"]))
                    self.assertIsNone(payload["trackerAsks"])
                    self.assertIsNone(payload["trackerAsksFreshForMs"])

    def test_linear_asks_dedupe_expire_and_withdraw_on_conflicting_or_removed_labels(self) -> None:
        project = {**linear.DECLARATION, "ask_labels": [linear.ASK_LABEL]}
        milestone = {**project, "kind": "milestone", "milestone": linear.MILESTONE}
        matching = linear.ask_issue()
        removed = linear.ask_issue(label=None)
        self.tracker_plan(trackers=[project, milestone])
        app = self.application()
        for left, right, now, count in (
            (matching, matching, 129.0, 1),
            (matching, matching, 130.0, None),
            (matching, removed, 129.0, None),
            (removed, removed, 129.0, 0),
        ):
            reads = (
                tracker_refresh.Observation(
                    self.read_linear_plan(project, [left]), observed_at=100
                ),
                tracker_refresh.Observation(
                    self.read_linear_plan(milestone, [right]), observed_at=110
                ),
            )
            with (
                self.subTest(now=now, count=count),
                mock.patch.object(app.state.plan_trackers, "observe", return_value=reads),
                mock.patch.object(app.state.plan_trackers, "_clock", return_value=now),
            ):
                payload, body = self.payload(app)
                self.assertTrue(payload["trackerAsksEnabled"])
                self.assertNotIn(linear.VIEWER_ID.encode(), body)
                (item,) = payload["lanes"]
                if right is matching and (left is right or now >= 130.0):
                    self.assertEqual("waiting", item["state"])
                    self.assertEqual(
                        f"Labelled {linear.ASK_LABEL} and assigned to you.", item["reason"]
                    )
                else:
                    self.assertEqual("not_started", item["state"])
                    self.assertNotIn("reason", item)
                self.assertNotIn(linear.ASK_LABEL, json.dumps(payload["trackerAsks"]))
                # The one Linear path published is the issue link rebuilt from its key.
                self.assertNotIn(
                    b"/orchard-labs/",
                    body.replace(b"https://linear.app/orchard-labs/issue/ORC-3", b""),
                )
                self.assertNotIn(b"catalogue-plot", body)
                if count is None:
                    self.assertIsNone(payload["trackerAsks"])
                    self.assertIsNone(payload["trackerAsksFreshForMs"])
                    continue
                self.assertEqual(1_000, payload["trackerAsksFreshForMs"])
                self.assertEqual(count, len(payload["trackerAsks"]))
                if count:
                    (ask,) = payload["trackerAsks"]
                    self.assertEqual("Catalogue orchard plot 3", ask["title"])
                    self.assertEqual("linear.app", ask["linkHost"])
                    self.assertEqual(payload["lanes"][0]["id"], ask["lane"])
                    self.assertCountEqual([goal["id"] for goal in payload["goals"]], ask["goals"])

    def test_mixed_opted_in_providers_cannot_establish_account_agreement(self) -> None:
        from . import test_plan_github as github  # noqa: PLC0415

        github_source = {**github.MILESTONE, "ask_labels": [github.ASK_LABEL]}
        linear_source = {**linear.DECLARATION, "ask_labels": [linear.ASK_LABEL]}
        self.tracker_plan(mixed=True, trackers=[github_source, linear_source])
        self.log.write_text("ask hull:1 Check the test hull?\n", encoding="utf-8")
        app = self.application()
        child = mock.Mock()
        child.read_json.side_effect = github.AskReplay().child_reply(
            (
                github.MILESTONE_INFO,
                github.with_viewer(
                    github.milestone_page(github.ask_issue(assignee=linear.VIEWER_ID)),
                    linear.VIEWER_ID,
                ),
            )
        )
        github_data = tracker_github.read(tracker_source.declaration(github_source), child)
        linear_data = self.read_linear_plan(linear_source, [linear.ask_issue()])
        for data in (github_data, linear_data):
            read = data.ask_read
            self.assertIsNotNone(read)
            assert read is not None
            self.assertEqual(linear.VIEWER_ID, read.viewer)
            self.assertTrue(read.issues[0].open_and_assigned)
        now = time.monotonic()
        observations = tuple(
            tracker_refresh.Observation(data, observed_at=now)
            for data in (github_data, linear_data)
        )
        with mock.patch.object(app.state.plan_trackers, "observe", return_value=observations):
            payload, _ = self.payload(app)
        self.assertTrue(payload["trackerAsksEnabled"])
        self.assertIsNone(payload["trackerAsks"])
        self.assertIsNone(payload["trackerAsksFreshForMs"])
        self.assertEqual(
            ["ok", "ok"],
            [
                source["state"]
                for source in payload["sources"]
                if source["kind"].startswith(("github", "linear"))
            ],
        )
        self.assertEqual(["Check the test hull?"], [ask["text"] for ask in payload["asks"]])

    def test_capped_tracker_read_publishes_the_limit_on_its_source_and_goal(self) -> None:
        from . import test_plan_github as github  # noqa: PLC0415

        pages = tuple(
            github.milestone_page(
                *(github.issue(n) for n in range(start, start + 50)),
                total=201,
                next_cursor=f"page-{start}",
            )
            for start in range(1, 201, 50)
        )
        payload, _ = self.tracker_ask_payload((github.MILESTONE, (github.MILESTONE_INFO, *pages)))
        (source,) = (row for row in payload["sources"] if row["kind"] == "github milestone")
        (goal,) = (row for row in payload["goals"] if row["id"].startswith("github-"))
        self.assertEqual(("ok", 200), (source["state"], source["itemCap"]))
        self.assertEqual(200, goal["itemCap"])
        self.assertEqual(200, len(goal["lanes"]))
        (expired,) = (
            row for row in payload["trackerRead"]["localSources"] if row["kind"] == source["kind"]
        )
        self.assertEqual("expired", expired["state"])
        self.assertNotIn("itemCap", expired)

    def test_different_signed_in_accounts_leave_tracker_asks_unmeasured(self) -> None:
        from . import test_plan_github as github  # noqa: PLC0415

        other = "another-cartographer"
        for empty in (True, False):
            first = () if empty else (github.ask_issue(),)
            second = () if empty else ({**github.ask_issue(assignee=other), **github.issue(22)},)
            with self.subTest(empty=empty):
                payload, body = self.tracker_ask_payload(
                    (
                        {**github.MILESTONE, "ask_labels": [github.ASK_LABEL]},
                        (github.MILESTONE_INFO, github.with_viewer(github.milestone_page(*first))),
                    ),
                    (
                        {**github.PARENT, "ask_labels": [github.ASK_LABEL]},
                        (github.with_viewer(github.parent_page(*second), other),),
                    ),
                )
                self.assertTrue(payload["trackerAsksEnabled"])
                self.assertNotIn(github.VIEWER.encode(), body)
                self.assertNotIn(other.encode(), body)
                self.assertIsNone(payload["trackerAsks"])

    def test_a_reader_gets_no_ask_measurement_after_a_github_revision_race(self) -> None:
        from . import test_plan_github as github  # noqa: PLC0415

        earlier = dict(github.ask_issue(), updatedAt="2026-11-25T19:26:10Z")
        later = dict(earlier, updatedAt="2026-11-25T19:26:20Z")
        response = github.AskReplay.response

        def ask_after_membership(replay: github.AskReplay, args: tuple[str, ...]) -> dict[str, Any]:
            result = response(replay, args)
            for row in result["data"]["nodes"]:
                if row["updatedAt"] == earlier["updatedAt"]:
                    row.update(labels=github.connection(), updatedAt="2026-11-25T19:26:30Z")
            return result

        with mock.patch.object(github.AskReplay, "response", ask_after_membership):
            payload, _ = self.tracker_ask_payload(
                (
                    {**github.MILESTONE, "ask_labels": [github.ASK_LABEL]},
                    (github.MILESTONE_INFO, github.with_viewer(github.milestone_page(earlier))),
                ),
                (
                    {**github.PARENT, "ask_labels": [github.ASK_LABEL]},
                    (github.with_viewer(github.parent_page(later)),),
                ),
            )
        (item,) = payload["lanes"]
        self.assertEqual(2, len(payload["goals"]))
        self.assertTrue(all(goal["lanes"] == [item["id"]] for goal in payload["goals"]))
        self.assertIsNone(payload["trackerAsks"])
        self.assertIsNone(payload["trackerAsksFreshForMs"])

    def test_conflicting_issue_observations_leave_tracker_asks_unmeasured(self) -> None:
        from . import test_plan_github as github  # noqa: PLC0415

        issue = github.ask_issue()
        first = (
            {**github.MILESTONE, "ask_labels": [github.ASK_LABEL]},
            (github.MILESTONE_INFO, github.with_viewer(github.milestone_page(issue))),
        )
        for change in (
            {"state": "CLOSED", "stateReason": "COMPLETED"},
            {"labels": github.connection()},
            {"assignees": github.connection({"login": "another-cartographer"})},
        ):
            revised = {**issue, **change}
            second = (
                {**github.PARENT, "ask_labels": [github.ASK_LABEL]},
                (github.with_viewer(github.parent_page(revised)),),
            )
            for reads in ((first, second), (second, first)):
                with self.subTest(change=change, first=reads[0][0]["kind"]):
                    payload, _ = self.tracker_ask_payload(*reads)
                    self.assertIsNone(payload["trackerAsks"])

    def test_an_ask_shows_the_newest_title_in_either_source_order(self) -> None:
        from . import test_plan_github as github  # noqa: PLC0415

        old = github.ask_issue()
        new = {**old, "title": "Approve the revised map", "updatedAt": "2026-11-25T14:26:20-05:00"}
        first = (
            {**github.MILESTONE, "ask_labels": [github.ASK_LABEL]},
            (github.MILESTONE_INFO, github.with_viewer(github.milestone_page(old))),
        )
        second = (
            {**github.PARENT, "ask_labels": [github.ASK_LABEL]},
            (github.with_viewer(github.parent_page(new)),),
        )
        for reads in ((first, second), (second, first)):
            with self.subTest(first=reads[0][0]["kind"]):
                payload, _ = self.tracker_ask_payload(*reads)
                self.assertEqual(
                    ["Approve the revised map"], [a["title"] for a in payload["trackerAsks"]]
                )

    def test_different_label_rules_can_agree_on_the_same_issue_evidence(self) -> None:
        from . import test_plan_github as github  # noqa: PLC0415

        issue = github.ask_issue()
        payload, _ = self.tracker_ask_payload(
            (
                {**github.MILESTONE, "ask_labels": [github.ASK_LABEL]},
                (github.MILESTONE_INFO, github.with_viewer(github.milestone_page(issue))),
            ),
            (
                {**github.PARENT, "ask_labels": ["unrelated-label"]},
                (github.with_viewer(github.parent_page(issue), github.VIEWER.upper()),),
            ),
        )
        self.assertEqual(1, len(payload["trackerAsks"]))
        self.assertEqual(2, len(payload["trackerAsks"][0]["goals"]))

    def test_contradictory_issue_states_leave_tracker_asks_unmeasured(self) -> None:
        from . import test_plan_github as github  # noqa: PLC0415

        for issue_state, reason, count in (
            ("OPEN", "COMPLETED", None),
            ("CLOSED", "REOPENED", None),
            ("OPEN", "REOPENED", 1),
            ("CLOSED", None, 0),
        ):
            with self.subTest(state=issue_state, reason=reason):
                issue = {**github.ask_issue(state=issue_state), "stateReason": reason}
                payload, _ = self.tracker_ask_payload(
                    (
                        {**github.MILESTONE, "ask_labels": [github.ASK_LABEL]},
                        (github.MILESTONE_INFO, github.with_viewer(github.milestone_page(issue))),
                    )
                )
                self.assertEqual("ok", payload["sources"][0]["state"])
                asks = payload["trackerAsks"]
                self.assertEqual(count, len(asks) if asks is not None else None)

    def test_a_parent_issue_ask_uses_the_same_label_as_sources(self) -> None:
        from . import test_plan_github as github  # noqa: PLC0415

        payload, _ = self.tracker_ask_payload(
            (
                {**github.PARENT, "ask_labels": [github.ASK_LABEL]},
                (github.with_viewer(github.parent_page(github.ask_issue())),),
            )
        )
        self.assertEqual("GitHub parent issue", payload["sources"][0]["label"])
        self.assertEqual(payload["sources"][0]["label"], payload["trackerAsks"][0]["source"])

    def test_an_issue_in_two_tracker_sources_is_one_ask_with_both_goals(self) -> None:
        self.tracker_plan(count=2, asks=2)
        app = self.application()
        observations = tuple(
            tracker_refresh.Observation(
                self.measured_tracker_data(goal),
                observed_at=time.monotonic(),
            )
            for goal in ("remote-a", "remote-b")
        )
        with mock.patch.object(app.state.plan_trackers, "observe", return_value=observations):
            payload, _ = self.payload(app)
        self.assertTrue(payload["trackerAsksEnabled"])
        self.assertEqual(
            payload["trackerAsks"],
            [
                {
                    "title": "Build the hull",
                    "linkHost": "github.com",
                    "source": "GitHub milestone",
                    "lane": "hull",
                    "itemId": "hull",
                    "kind": "decision",
                    "goals": ["remote-a", "remote-b"],
                    "link": None,
                }
            ],
        )
        self.assertEqual(set(payload["trackerAsks"][0]), publish.PLAN_ITEM_FIELDS["trackerAsks"])

    def test_an_incomplete_enabled_source_withdraws_tracker_asks_and_keeps_log_asks(self) -> None:
        self.tracker_plan(mixed=True, count=2, asks=2)
        self.log.write_text("ask hull:1 Check the test hull?\n", encoding="utf-8")
        app = self.application()
        now = time.monotonic()
        measured = tracker_refresh.Observation(
            self.measured_tracker_data("remote-a"), observed_at=now
        )
        for missing in (
            tracker_refresh.Observation(self.tracker_data("remote-b"), observed_at=now),
            tracker_refresh.Observation(reason=tracker_cli.Reason.SIGNED_OUT),
            tracker_refresh.Observation(reason=tracker_cli.Reason.DISABLED),
            replace(measured, observed_at=now - 31),
        ):
            with (
                self.subTest(missing=missing),
                mock.patch.object(
                    app.state.plan_trackers, "observe", return_value=(measured, missing)
                ),
            ):
                payload, _ = self.payload(app)
                self.assertTrue(payload["trackerAsksEnabled"])
                self.assertIsNone(payload["trackerAsks"])
                self.assertEqual(["Check the test hull?"], [ask["text"] for ask in payload["asks"]])

    def test_a_source_without_ask_labels_does_not_affect_the_ask_measurement(self) -> None:
        self.tracker_plan(count=2, asks=1)
        app = self.application()
        results = (
            tracker_refresh.Observation(
                self.measured_tracker_data(matches=False), observed_at=time.monotonic()
            ),
            tracker_refresh.Observation(reason=tracker_cli.Reason.SIGNED_OUT),
        )
        with mock.patch.object(app.state.plan_trackers, "observe", return_value=results):
            payload, _ = self.payload(app)
        self.assertTrue(payload["trackerAsksEnabled"])
        self.assertEqual([], payload["trackerAsks"])

    def test_ask_freshness_uses_only_enabled_sources_even_when_the_measurement_is_zero(
        self,
    ) -> None:
        self.tracker_plan(count=3, asks=2)
        app = self.application()
        refresh = app.state.plan_trackers
        for matches in (True, False):
            with self.subTest(matches=matches):
                results = (
                    tracker_refresh.Observation(
                        self.measured_tracker_data("remote-a", matches=matches), observed_at=100
                    ),
                    tracker_refresh.Observation(
                        self.measured_tracker_data("remote-b", matches=matches), observed_at=105
                    ),
                    tracker_refresh.Observation(self.tracker_data("remote-c"), observed_at=90),
                )
                with (
                    mock.patch.object(refresh, "_clock", return_value=105),
                    mock.patch.object(refresh, "observe", return_value=results),
                ):
                    payload, _ = self.payload(app)
                self.assertEqual(int(matches), len(payload["trackerAsks"]))
                self.assertEqual(15_000, payload["trackerRead"]["freshForMs"])
                self.assertEqual(25_000, payload.get("trackerAsksFreshForMs"))

    def test_tracker_asks_are_off_without_labels(self) -> None:
        self.tracker_plan()
        payload, _ = self.payload(self.application(plan_trackers_enabled=False))
        self.assertFalse(payload["trackerAsksEnabled"])
        self.assertIsNone(payload["trackerAsks"])

    def test_missing_and_refused_settings_have_no_partial_data(self) -> None:
        self.assertEqual(self.payload()[0], {"state": "not-configured"})
        self.configure()
        config_file = self.home / settings.FILENAME
        configured = json.loads(config_file.read_bytes())
        configured["repos"][0]["label"] = "CANARY_BAD_SETTINGS"
        configured["log"]["unknown"] = "unexpected"
        config_file.write_text(json.dumps(configured), encoding="utf-8")
        self.assertEqual(self.payload()[0], {"state": "refused", "reason": "malformed settings"})

    def test_native_windows_without_settings_is_the_platform_refusal_not_setup(self) -> None:
        # Windows cannot read guarded plan files, so offering setup there would send the reader to
        # write a file Compass then refuses. The refusal must win before the missing-file check.
        self.assertFalse((self.home / settings.FILENAME).exists())
        with mock.patch.object(os, "name", "nt"):
            payload, _ = self.payload()
        self.assertEqual(
            payload,
            {"state": "refused", "reason": "guarded plan reads are unavailable on this platform"},
        )

    def test_projection_fields_match_the_closed_inventory(self) -> None:
        from compass_runtime.plan.publish import PLAN_FIELDS  # noqa: PLC0415

        self.assertEqual(set(PLAN_FIELDS), READY_FIELDS)
        self.assertEqual(len(PLAN_FIELDS), len(READY_FIELDS))
        self.write_sources(STAND_IN)
        self.configure()
        payload, _ = self.payload()
        self.assertEqual(set(payload), set(PLAN_FIELDS))

    def test_every_configured_fixture_publishes_the_same_fields(self) -> None:
        from compass_runtime.plan.publish import PLAN_FIELDS  # noqa: PLC0415

        for fixture, files in (("stand-in", STAND_IN), ("variant", VARIANT)):
            with self.subTest(fixture=fixture):
                self.configure(fixture)
                self.write_sources(files)
                payload, body = self.payload()
                self.assertEqual(set(payload), set(PLAN_FIELDS))
                self.assertEqual(payload["state"], "ready")
                self.assertTrue(payload["goals"], payload["sources"])
                for goal in payload["goals"]:
                    self.assertEqual(goal["steps"], [])
                self.assertEqual(payload["limits"], LIMITS)
                self.assertTrue(
                    all(
                        set(source)
                        == {"label", "kind", "fileLabel", "position", "state", "reason", "link"}
                        and source["link"] is None
                        for source in payload["sources"]
                    )
                )
                self.assertNotIn(os.fsencode(self.root), body)
                self.assertNotIn(b"unusual seabird", body)
                self.assertNotIn(b"hidden tail", body)
                if fixture == "stand-in":
                    self.assertIn(
                        "Status not recognised", [row["group"] for row in payload["tracker"]]
                    )
                    self.assertEqual(payload["goals"][0]["doneWhen"], "The model floats.")
                    self.assertEqual(
                        payload["design"][0]["date"], {"label": "Changed", "at": "2026-09-01"}
                    )

    def test_every_published_row_has_exactly_its_documented_keys(self) -> None:
        expected = {
            "goals": {
                "id",
                "title",
                "doneWhen",
                "lanes",
                "steps",
                "proposal",
                "date",
                "additionalDates",
                "itemCap",
                "stepsReason",
            },
            "goals.steps": {"n", "name", "doneWhen", "items"},
            "lanes": {
                "id",
                "title",
                "doneWhen",
                "state",
                "reason",
                "date",
                "additionalDates",
                "sessions",
                "sessionsReason",
                "link",
                "waitsOn",
                "waitsOnOmitted",
                "summary",
                "checklist",
            },
            "lanes.checklist": {"text", "checked"},
            "lanes.sessions": {"key", "linkedBy"},
            "asks": {"id", "text", "at", "timeLabel", "source", "lane"},
            "asks.lane": {"id", "title"},
            "trackerAsks": {
                "title",
                "linkHost",
                "source",
                "lane",
                "goals",
                "link",
                "kind",
                "itemId",
            },
            "design": {"title", "summary", "decided", "source", "date"},
            "tracker": {"title", "group", "source", "date"},
            "inventory": {"title", "group", "source", "date"},
            "diagrams": {"title", "caption", "kind", "source", "date", "linkHosts", "body"},
            "date": {"label", "at"},
            "trackerRead": {"freshForMs", "localGoals", "localLanes", "localSources", "updates"},
            "trackerRead.update": {"freshForMs", "goals", "lanes", "sources"},
            "trackerRead.changes": {"remove", "upsert"},
            "sources": {
                "label",
                "kind",
                "fileLabel",
                "position",
                "state",
                "reason",
                "link",
                "itemCap",
            },
        }
        self.assertEqual(publish.PLAN_ITEM_FIELDS, expected)
        for fixture, files, brief, brief_text, log in (
            ("stand-in", STAND_IN, "hull.md", "## Goal\nBuild it.\n", "ask hull:1 Sample?\n"),
            (
                "variant",
                VARIANT,
                "hull.brief.md",
                "**Objective:** Build it.\n",
                "2026-01-02T03:04:05Z ASK hull a1 Sample?\n",
            ),
        ):
            with self.subTest(fixture=fixture):
                self.write_sources(files)
                self.configure(fixture)
                (self.briefs / brief).write_text(brief_text, encoding="utf-8")
                self.log.write_text(log, encoding="utf-8")
                plan, _ = self.payload()
                rows = {
                    name: plan[name]
                    for name in expected.keys()
                    - {
                        "goals.steps",
                        "lanes.checklist",
                        "lanes.sessions",
                        "asks.lane",
                        "date",
                        "trackerRead.update",
                        "trackerRead.changes",
                    }
                }
                rows["asks.lane"] = [ask["lane"] for ask in plan["asks"]]
                rows["date"] = [
                    row["date"]
                    for name in ("lanes", "design", "tracker", "inventory", "diagrams")
                    for row in plan[name]
                    if row["date"] is not None
                ]
                for name, fields in expected.items():
                    with self.subTest(row=name):
                        if name == "goals.steps":
                            self.assertTrue(all(goal["steps"] == [] for goal in plan["goals"]))
                            continue
                        if name in (
                            "lanes.checklist",
                            "lanes.sessions",
                            "trackerRead.update",
                            "trackerRead.changes",
                        ):
                            continue
                        if name in ("trackerRead", "trackerAsks"):
                            self.assertIsNone(rows[name])
                            continue
                        self.assertTrue(rows[name])
                        for row in rows[name]:
                            optional = (
                                {"waitsOn", "waitsOnOmitted", "reason", "summary", "checklist"}
                                if name == "lanes"
                                else {"itemCap"}
                                if name in ("goals", "sources")
                                else set()
                            )
                            self.assertEqual(set(row), fields - optional)

    def test_tracker_goal_and_lane_dates_publish_only_the_documented_keys(self) -> None:
        project = linear.DECLARATION
        milestone = {**project, "kind": "milestone", "milestone": linear.MILESTONE}
        issue = {
            **linear.issue(kind="completed"),
            "dueDate": "2024-05-04",
            "completedAt": linear.COMPLETED,
        }
        reads = (
            tracker_refresh.Observation(self.read_linear_plan(project, [issue]), observed_at=100.0),
            tracker_refresh.Observation(
                self.read_linear_plan(milestone, [issue]), observed_at=110.0
            ),
        )
        self.tracker_plan(trackers=[project, milestone])
        app = self.application()
        with (
            mock.patch.object(app.state.plan_trackers, "observe", return_value=reads),
            mock.patch.object(app.state.plan_trackers, "_clock", return_value=129.0),
        ):
            payload, _ = self.payload(app)
        for kind, primary, extra in (
            ("goals", ["Target", "Target"], ["Updated", "Completed"]),
            ("lanes", ["Updated"], ["Due", "Completed"]),
        ):
            with self.subTest(kind=kind):
                rows = payload[kind]
                dates = [row["date"] for row in rows if row["date"] is not None]
                additional = [date for row in rows for date in row["additionalDates"]]
                self.assertCountEqual(primary, [date["label"] for date in dates])
                self.assertCountEqual(extra, [date["label"] for date in additional])
                for date in [*dates, *additional]:
                    self.assertEqual({"label", "at"}, set(date))

    def test_a_path_shaped_repository_label_stays_out_of_published_sources(self) -> None:
        self.configure()
        file = self.home / settings.FILENAME
        doc = json.loads(file.read_bytes())
        doc["repos"][0]["label"] = "/tmp/work-map-label-canary"
        doc["repos"].append({**doc["repos"][0], "label": "Repository 1"})
        file.write_text(json.dumps(doc), encoding="utf-8")
        plan, body = self.payload(self.application(git_probe_enabled=False))
        self.assertEqual("ready", plan["state"])
        self.assertNotIn(b"work-map-label-canary", body)
        files = [row for row in plan["sources"] if row["kind"] in ("goals", "inventory")]
        self.assertEqual({"goals", "inventory"}, {row["kind"] for row in files})
        self.assertEqual({"Repository 1", "Repository 1 (2)"}, {row["label"] for row in files})

    def test_sources_tell_files_of_one_kind_apart_without_paths(self) -> None:
        self.write_sources(STAND_IN)
        (self.repo / "plan" / "parts.md").write_text(STAND_IN["built"], encoding="utf-8")
        git(self.repo, "add", "plan")
        git(self.repo, "commit", "-qm", "Synthetic parts")
        self.configure()
        file = self.home / settings.FILENAME
        doc = json.loads(file.read_bytes())
        # The second file is not committed, and the draft branch the fixture names does not exist.
        doc["repos"][0]["files"]["inventory"] = [
            "plan/built.md",
            "plan/uncommitted-canary.md",
            {"path": "plan/parts.md", "label": "Spare parts"},
        ]
        file.write_text(json.dumps(doc), encoding="utf-8")
        plan, body = self.payload()
        rows = [
            (s["kind"], s["fileLabel"], s["position"], s["state"], s["reason"])
            for s in plan["sources"]
            if s["kind"].endswith("inventory") or s["kind"].endswith("goals")
        ]
        self.assertEqual(
            rows,
            [
                ("goals", None, None, "ok", None),
                ("inventory", None, 1, "ok", None),
                ("inventory", None, 2, "refused", "not in branch"),
                ("inventory", "Spare parts", 3, "ok", None),
                ("draft goals", None, None, "refused", "branch missing"),
                ("draft inventory", None, 1, "refused", "branch missing"),
                ("draft inventory", None, 2, "refused", "branch missing"),
                ("draft inventory", "Spare parts", 3, "refused", "branch missing"),
            ],
        )
        self.assertTrue(
            all(
                set(s) == publish.PLAN_ITEM_FIELDS["sources"] - {"itemCap"} for s in plan["sources"]
            )
        )
        self.assertEqual({s["fileLabel"] for s in plan["sources"]}, {None, "Spare parts"})
        self.assertNotIn(b"uncommitted-canary", body)
        self.assertNotIn(b"parts.md", body)
        self.assertNotIn(os.fsencode(self.root), body)

    def test_lane_state_is_a_closed_group_or_null(self) -> None:
        self.assertEqual(
            publish.LANE_STATES,
            (
                "not_started",
                "running",
                "waiting",
                "blocked",
                "done",
                "dropped",
                "Status not recognised",
            ),
        )
        self.write_sources({"tracker": LANE_TRACKER})
        for slug in ("hull", "paint", "mast", "keel"):
            (self.briefs / f"{slug}.md").write_text("## Goal\nSample lane\n", encoding="utf-8")
        self.configure(tracker={"lane_column": "Lane"})
        plan, body = self.payload()
        self.assertEqual(
            {lane["id"]: lane["state"] for lane in plan["lanes"]},
            {"hull": "done", "paint": "Status not recognised", "mast": None, "keel": None},
        )
        self.assertNotIn(b"unusual seabird", body)
        self.assertTrue(
            all(set(row) == publish.PLAN_ITEM_FIELDS["tracker"] for row in plan["tracker"])
        )

        unmeasured, _ = self.payload(self.application(git_probe_enabled=False))
        self.assertEqual({lane["state"] for lane in unmeasured["lanes"]}, {None})

    def test_projection_publishes_only_closed_lane_states(self) -> None:
        source = model.Source("lane brief", "hull", "")
        lanes = tuple(
            model.Lane(f"lane-{n}", "Sample", None, (), source, state=state)
            for n, state in enumerate(("done", "Status not recognised", None, "seabird", "Done"))
        )
        plan = model.PlanModel((), (), (), (), (), lanes, (), (), None)
        self.assertEqual(
            [lane["state"] for lane in publish._project(plan, {})["lanes"]],
            ["done", "Status not recognised", None, None, None],
        )

    def test_no_git_refuses_git_sources_and_keeps_the_log(self) -> None:
        self.write_sources(STAND_IN)
        self.configure()
        self.log.write_text("ask hull:1 Is the model ready?\n", encoding="utf-8")
        with mock.patch.object(git_status, "plan_reader") as git:
            payload, _ = self.payload(self.application(git_probe_enabled=False))
        git.assert_not_called()
        self.assertEqual(payload["goals"], [])
        self.assertEqual(payload["asks"][0]["text"], "Is the model ready?")
        git_sources = [s for s in payload["sources"] if s["kind"] in sources.FILE_KINDS]
        self.assertEqual(len(git_sources), 5)
        self.assertTrue(
            all(s["state"] == "refused" and s["reason"] == "git reads are off" for s in git_sources)
        )

    def test_canary_link_forms_publish_only_hosts_in_every_source_kind(self) -> None:
        credential = "xoxb-225556655-example-token"
        links = (
            ("https://key.example.test/p?key=CANARY_KEY", "key.example.test"),
            ("https://code.example.test/p?code=CANARY_CODE", "code.example.test"),
            ("https://hook.example.test/webhooks/CANARY_HOOK", "hook.example.test"),
            ("https://magic.example.test/magic/CANARY_MAGIC", "magic.example.test"),
            ("https://share.example.test/share/CANARY_SHARE", "share.example.test"),
            ("bare.example.test/share/CANARY_BARE", "bare.example.test"),
            ("bare.example.test?code=CANARY_BARE_QUERY", "bare.example.test"),
            ("_docs.example.test/d/CANARY_ITALIC/edit_", "docs.example.test"),
            ("-docs.example.test/d/CANARY_DASH/edit", "docs.example.test"),
            ("参考docs.example.test/d/CANARY_CJK/edit", "docs.example.test"),
            ("参考www.example.test/d/CANARY_CJK_WWW/edit", "www.example.test"),
            ("参考https://example.test/p/CANARY_CJK_SCHEME", "example.test"),
            ("@docs.example.test/d/CANARY_AT/edit", "docs.example.test"),
            ("a@docs.example.test/d/CANARY_EMAIL/edit", "docs.example.test"),
            ("docs.example.test:8443/d/CANARY_PORT", "docs.example.test"),
            ("staging.example.test:8443/invite?key=CANARY_PORT_QUERY", "staging.example.test"),
            ("docs.example.test#code=CANARY_FRAGMENT", "docs.example.test"),
            ("localhost:3000/reset?code=CANARY_LOCALHOST", "localhost"),
            ("192.168.1.1/hooks/CANARY_IPV4", "192.168.1.1"),
            ("192.168.1.10:8080/share/CANARY_IP_PORT", "192.168.1.10"),
            ("example.xn--p1ai/reset?code=CANARY_PUNY", "example.xn--p1ai"),
            ("user:CANARY_PASS@example.test/CANARY_PATH", "example.test"),
            ("exämple.test/share/CANARY_IDN", "[link]"),
            ("!www.prefix.example.test/CANARY_PUNCT", "www.prefix.example.test"),
            ("_www.prefix.example.test/CANARY_UNDERSCORE", "www.prefix.example.test"),
            ("-www.prefix.example.test/CANARY_HYPHEN", "www.prefix.example.test"),
            ("!mailto:CANARY_OPAQUE@example.test", "[link]"),
            ("slack:channel?code=CANARY_CUSTOM_OPAQUE", "[link]"),
            ("_tel:CANARY_OPAQUE_UNDERSCORE", "[link]"),
            ("-data:CANARY_OPAQUE_HYPHEN", "[link]"),
            ("https://quote.example.test/?q='CANARY_QUOTED TAIL'", "quote.example.test"),
            ("https://quote.example.test/?q=`CANARY_BACKTICK TAIL`", "quote.example.test"),
            ("https://quote.example.test/?q=value'_CANARY_SUFFIX'", "quote.example.test"),
            ("https://example.test/share/a' 'b/CANARY_PATH_QUOTE", "example.test"),
            ("www.example.test/share/a' 'b/CANARY_WWW_QUOTE", "www.example.test"),
            ("'https://example.test/p?q=foo' ,bar&key=CANARY_SINGLE'", "example.test"),
            ('"https://example.test/p?q=a",b&key=CANARY_DOUBLE"', "example.test"),
            ("`https://example.test/p?q=a`;key=CANARY_TICK`", "example.test"),
            ("https://example.test/a?x=1>2&key=CANARY_GT", "example.test"),
            ("[guide](https://md.example.test/p(CANARY_NESTED)tail)", "md.example.test"),
            ('[x](https://example.test/p?a=")"&key=CANARY_MD_QUOTE)', "example.test"),
            ("[x](https://example.test/r?mood=:)&key=CANARY_MD_PAREN)", "example.test"),
            ('[x](https://example.test/p?a=") CANARY_MD_QUOTED_SPACE"&key=Z)', "example.test"),
            ('[x](https://example.test/p(v) "title ) CANARY_MD_QUOTED_TITLE")', "example.test"),
            ("[x](https://example.test/c?f=sum(a)&key=CANARY_MD_NESTED)", "example.test"),
            ("[x](https://example.test/p)?code=CANARY_MD_TAIL", "example.test"),
            ("[x](<https://example.test/p>)?code=CANARY_MD_ANGLE_TAIL", "example.test"),
            ('[x](https://example.test/p "t")&key=CANARY_MD_TITLE_TAIL', "example.test"),
            ("[guide](../guide(CANARY_RELATIVE).md)", "[guide]"),
            ("[guide] (./secret/CANARY_SPACE_PAREN.md)", "[guide]"),
            ("[ref]: ./CANARY_REFERENCE.md", "[ref]"),
            (r"[a\]]: ./secret/CANARY_ESCAPED_REF.md", r"[a\]]"),
            (f"Authorization: Bearer {credential}", "REDACTED"),
            # A backslash after a host is a path separator to WHATWG, so the link is unnamed.
            ("example.test\\CANARY_BACKSLASH", "[link]"),
            ("localhost:3000\\CANARY_BACKSLASH_LOCAL", "[link]"),
            ("example.рф/r?c=CANARY_IDN_TLD", "[link]"),
            ("пример.рф/r?c=CANARY_IDN_HOST", "[link]"),
            ("sub.пример.рф/r?c=CANARY_IDN_SUB", "[link]"),
            ("example。test/CANARY_IDEOGRAPHIC_DOT", "[link]"),
            ("example\uff0etest/CANARY_FULLWIDTH_DOT", "[link]"),
            ("example｡test/CANARY_HALFWIDTH_DOT", "[link]"),
            ("example.test./CANARY_TRAILING_DOT", "example.test"),
            ("a-localhost:3000/reset/CANARY_GLUED_LOCAL", "localhost"),
            ("1localhost:3000/reset/CANARY_DIGIT_LOCAL", "localhost"),
            ("a.192.168.1.10/admin/CANARY_DOT_IP", "192.168.1.10"),
            ("a-10.0.0.5:8080/CANARY_DASH_IP", "10.0.0.5"),
            ("1192.168.1.10/admin/CANARY_DIGIT_IP", "192.168.1.10"),
            ("a-data:text/plain,CANARY_DASH_DATA", "[link]"),
            ("1data:text/plain,CANARY_DIGIT_DATA", "[link]"),
            ("adata:text/plain;base64,CANARY_LETTER_DATA", "[link]"),
            ("git@host:CANARY_ORG/CANARY_REPO.git", "host"),
            ("git@github.com:CANARY_ORG/repo.git", "github.com"),
            ("git@[::1]:CANARY_ORG/repo.git", "[::1]"),
            ("git@host:CANARY_REPO_ONLY.git", "host"),
            ("_git@host:CANARY_EMPHASIS.git_", "host"),
            ("CANARY_REMOTE_USER:CANARY_REMOTE_PASS@host:CANARY_ORG/repo.git", "host"),
            ("CANARY_IP_USER:CANARY_IP_PASS@1192.168.1.10/admin/CANARY_IP_PATH", "192.168.1.10"),
            ("CANARY_LOCAL_USER@a-localhost:3000/CANARY_LOCAL_PATH", "localhost"),
            ("CANARY_IDN_USER@пример.рф/CANARY_IDN_PATH", "[link]"),
            ("webcal:feed?c=CANARY_WEBCAL", "[link]"),
            ("web+example:opaque-CANARY_WEB_PLUS", "[link]"),
            ("1webcal:CANARY_GLUED_WEBCAL", "[link]"),
            # A known link later in the token keeps its own span; the added form masks the rest.
            ("CANARY_U1:CANARY_P1@1192.168.1.10/admin?r=//x", "192.168.1.10"),
            ("git@host:CANARY_ORG/repo.git#readme", "host"),
            ("example.рф/CANARY_NEXT?next=https://other.test/", "[link]"),
            ("webcal:CANARY_WEBCAL_NEXT?next=https://x.test/", "[link]"),
            ("a-localhost\\CANARY_GLUED_BACKSLASH", "[link]"),
            ("example.xn--p1ai\\CANARY_PUNY_BACKSLASH", "[link]"),
            ("x@webcal:org/CANARY_OPAQUE_REMOTE.git", "[link]"),
            ("参考docs.example.test\\CANARY_CJK_BACKSLASH", "参考[link]"),
            ("CANARY_U2:CANARY_P2%3A@host:org/repo.git", "host"),
            ("CANARY_U3:CANARY_P3!@host:org/repo.git", "host"),
            ("CANARY_U4:CANARY_P4@host:/srv/CANARY_SLASH.git", "[link]"),
            ("CANARY_U5:CANARY_P5@CANARY_P6@1192.168.1.10/CANARY_AT", "192.168.1.10"),
            ("adata:;base64,CANARY_DATA_PARAMS", "[link]"),
            ("उदाहरण.भारत/CANARY_DEVANAGARI", "[link]"),
            ("ตัวอย่าง.ไทย/CANARY_THAI", "[link]"),
            ("cafe\u0301.test/CANARY_COMBINING", "[link]"),
            ("пример1.рф/CANARY_MIXED_LABEL", "[link]"),  # noqa: RUF001 - a digit inside an IDN label
            ("git@host:CANARY_ORG\\repo.git", "[link]"),
            ("git@host:/srv/CANARY_ABSOLUTE.git", "[link]"),
            ("[repo](git@host:CANARY_ORG/repo.git)", "[repo]"),
            # A bracketed IPv6 address before a path, a query or a fragment.
            ("[::1]/CANARY_IPV6", "[::1]"),
            ("[2001:db8::1]/r?c=CANARY_IPV6_LONG", "[2001:db8::1]"),
            ("参考[::1]?code=CANARY_IPV6_QUERY", "[::1]"),
            ("CANARY_V6_USER@[::1]#CANARY_IPV6_FRAGMENT", "[::1]"),
            ("_[::1]/CANARY_IPV6_EMPHASIS_", "[::1]"),
            ("[fe80::1%25CANARY_ZONE]/CANARY_IPV6_ZONE", "[link]"),
            # Userinfo before a bare `www.` host with nothing after it.
            ("CANARY_W_USER:CANARY_W_PASS@www.example.test", "www.example.test"),
            # A full-width solidus or a zero-width character between a host and its path.
            ("example.test\uff0fCANARY_FULLWIDTH_SOLIDUS", "[link]"),
            (
                "\uff45\uff58\uff41\uff4d\uff50\uff4c\uff45\uff0e\uff43\uff4f\uff4d\uff0fCANARY_WIDE",
                "[link]",
            ),
            ("example.test\u200b/CANARY_ZERO_WIDTH", "[link]"),
            ("example.test\u200b:8443/CANARY_ZERO_WIDTH_PORT", "[link]"),
            ("localhost\uff0fCANARY_LOCAL_SOLIDUS", "[link]"),
            # Masked from the token's start, so a later link's userinfo is still covered.
            ("CANARY_PRE!example.test\uff0fx@host:org/r.git", "[link]"),
            (":/CANARY_SCHEME:WWW.a.bc\uff0f:pw@blob:x", "[link]"),
            ("example.test\u2060\u00ad?code=CANARY_WORD_JOINER", "[link]"),
            # A git remote whose path holds a colon: what follows the colon may be another link
            # form, so no host is named.
            ("git@host:CANARY_ORG:CANARY_COLON.git", "[link]"),
            ("git@host:22:CANARY_PORT_PATH/r.git", "[link]"),
            # A slash, a query mark or a hash inside a password.
            ("CANARY_S_USER:CANARY_S1/CANARY_S2@host:org/r.git", "host"),
            ("CANARY_T_USER:CANARY_T1/CANARY_T2@example.test/x", "example.test"),
            ("CANARY_Q_USER:CANARY_Q1?CANARY_Q2#CANARY_Q3@1192.168.1.10/x", "192.168.1.10"),
            ("CANARY_B64/CANARY_B64+x@www.example.test/x", "www.example.test"),
            ("CANARY_X/CANARY_Y@www.example.test", "www.example.test"),
            ("x.рф\u200b/CANARY_ZW_IDN", "[link]"),
            ("例子。com\u200b/CANARY_ZW_WIDE", "[link]"),
            ("CANARY_V6_PREFIX![::1]/x", "[::1]"),
            ("CANARY_GZ!a-localhost\u200b/x", "[link]"),
            # An `@` after a remote's colon may be a password's: the host after it is named, or
            # none is.
            ("CANARY_R1@CANARY_R2:CANARY_R3@host:org/r.git", "host"),
            ("CANARY_R4@CANARY_R5:CANARY_R6/x@host:org/r.git", "[link]"),
        )
        self.write_sources(
            {
                "goals": "## Goals\n"
                + "".join(f"- G{i}: {link}\n" for i, (link, _) in enumerate(links, 1)),
                "design": "".join(f"### Decision: {link}\n" for link, _ in links),
                "tracker": "| Item | Status |\n| --- | --- |\n"
                + "".join(f"| {link} | fixed |\n" for link, _ in links),
                "diagrams": "## Sample\n```mermaid\nflowchart LR\n"
                + "\n".join(link for link, _ in links)
                + "\n```\n",
            }
        )
        self.configure()
        self.log.write_text(
            "".join(f"ask hull:{i} {link}\n" for i, (link, _) in enumerate(links)), encoding="utf-8"
        )
        payload, body = self.payload()
        diagram = payload["diagrams"][0]["body"].splitlines()[1:]
        joined_hosts = {
            "example.test\u200b/CANARY_ZERO_WIDTH": "example.test",
            "example.test\u200b:8443/CANARY_ZERO_WIDTH_PORT": "example.test",
            "example.test\u2060\u00ad?code=CANARY_WORD_JOINER": "example.test",
        }
        for index, (link, diagram_expected) in enumerate(links):
            with self.subTest(link=link):
                self.assertIn(diagram_expected, diagram[index])
                expected = joined_hosts.get(link, diagram_expected)
                for actual in (
                    payload["goals"][index]["title"],
                    payload["design"][index]["title"],
                    payload["tracker"][index]["title"],
                    payload["asks"][index]["text"],
                ):
                    self.assertIn(expected, actual)
                    self.assertNotIn("CANARY_", actual)
                    self.assertNotIn(credential, actual)
        self.assertNotIn(b"CANARY_", body)
        self.assertNotIn(b"https://", body)
        self.assertNotIn(credential.encode(), body)
        hosts = payload["diagrams"][0]["linkHosts"]
        self.assertNotIn("-docs.example.test", hosts)
        self.assertTrue({"host", "github.com", "[::1]", "localhost", "10.0.0.5"} <= set(hosts))
        self.assertFalse([host for host in hosts if not host.isascii() or "\\" in host])

    def test_multiline_diagram_link_destinations_are_stripped(self) -> None:
        long_label = "[" + "a" * 1000 + "]"
        self.write_sources(
            {
                "diagrams": "```\n[guide](\n./secret/CANARY_REL.md)\n"
                "[guide](  \n  ./secret/CANARY_INDENTED.md)\n"
                "[guide](\nhttps://example.test/p?code=CANARY_URL)\n"
                "[ref]:\n  ./secret/CANARY_REF.md\n"
                "[x](./guide.md\n)?code=CANARY_TAIL\n"
                "[outer]([inner](\n./secret/CANARY_NESTED_LEGACY.md))\n"
                '[x](https://example.test/p "title\nCANARY_INLINE_TITLE")\n'
                '[reference]: ./guide.md\n  "title\nCANARY_REFERENCE_TITLE"\n'
                f"{long_label}: ./secret/CANARY_LONG_LABEL.md\n"
                "Keep this line\n"
                "[mailto:CANARY_REFERENCE_LABEL<]:\n  ./guide.md\n```\n",
            }
        )
        self.configure()
        plan, body = self.payload()
        self.assertNotIn(b"CANARY_", body)
        self.assertEqual(
            plan["diagrams"][0]["body"],
            "[guide]\n[guide]\n[guide] (example.test)\n[ref]\n[x]\n[outer]\n"
            f"[x] (example.test)\n[reference]\n{long_label}\nKeep this line\n[[link]",
        )

    def test_common_markdown_destinations_are_stripped(self) -> None:
        self.write_sources(
            {
                "goals": "## Goals\n- G1: [Guide](./guide(v2).md) followed by words\n",
                "diagrams": "## Sample\n```\n[guide]: ./offline-guide.md\n```\n",
            }
        )
        self.configure()
        plan, _ = self.payload()
        self.assertEqual(plan["goals"][0]["title"], "[Guide] followed by words")
        self.assertNotIn("./offline-guide.md", plan["diagrams"][0]["body"])

    def test_lane_ids_follow_the_same_credential_redaction_as_text(self) -> None:
        credential = "xoxb-225556655-example-token"
        self.write_sources({"goals": f"## Goals\n- G1: Sample\n**Lanes:** {credential}, hull\n"})
        (self.briefs / f"{credential}.md").write_text("*Serves*: G1\n")
        (self.briefs / "hull.md").write_text("## Goal\nBuild the hull\n\n*Serves*: G1\n")
        self.log.write_text(f"ask {credential}:1 Sample question\n")
        self.only_goals()
        plan, body = self.payload()
        self.assertEqual([lane["id"] for lane in plan["lanes"]], ["hull"])
        self.assertEqual(plan["goals"][0]["lanes"], ["hull"])
        self.assertIsNone(plan["asks"][0]["lane"])
        self.assertNotIn(credential.encode(), body)

    def test_log_lane_and_projection_refuse_credential_shaped_lane_ids(self) -> None:
        credential = "xoxb-225556655-example-token"
        self.write_sources({"goals": "## Goals\n- G1: Sample\n**Lanes:** hull\n"})
        (self.briefs / "hull.md").write_text("## Goal\nBuild the hull\n", encoding="utf-8")
        self.log.write_text(f"ask {credential}:1 Sample question\n", encoding="utf-8")
        plan = readers.read_plan(self.only_goals()).model
        self.assertIsNone(plan.asks[0].lane)

        unsafe = replace(
            plan,
            goals=(replace(plan.goals[0], lanes=(credential, "hull")),),
            lanes=(*plan.lanes, model.Lane(credential, None, None, (), plan.lanes[0].source)),
            asks=(replace(plan.asks[0], lane=credential),),
        )
        projected = publish._project(
            unsafe, {credential: publish._Join(["Synthetic session"], None)}
        )
        self.assertEqual([lane["id"] for lane in projected["lanes"]], ["hull"])
        self.assertEqual(projected["goals"][0]["lanes"], ["hull"])
        self.assertIsNone(projected["asks"][0]["lane"])

        config_file = self.home / settings.FILENAME
        doc = json.loads(config_file.read_bytes())
        doc["briefs"]["lane_folders"][credential] = str(self.hull)
        config_file.write_text(json.dumps(doc), encoding="utf-8")
        self.assertEqual(settings.load(str(self.home)).reason, settings.MALFORMED)

    def test_caps_keep_redaction_markers_whole(self) -> None:
        from compass_runtime.redaction import patterns  # noqa: PLC0415

        for limit in (512, 8192):
            with self.subTest(limit=limit):
                marker = patterns.SECRET_MARKER
                for remaining in range(1, len(marker)):
                    text = "x" * (limit - 1 - remaining) + marker + " suffix"
                    capped = publish._cap(text, limit)
                    self.assertLessEqual(len(capped), limit)
                    self.assertNotIn(marker[:2], capped.removesuffix(marker))

    def test_private_child_session_never_joins_public_parent(self) -> None:
        child = self.hull / "sealed"
        child.mkdir()
        alias = self.root / "alias"
        alias.symlink_to(child, target_is_directory=True)
        (self.briefs / "hull.md").write_text("## Goal\nBuild the hull\n")
        for private in (
            {"roots": [str(alias)]},
            {"markers": [{"value": "sealed", "mode": "component"}]},
            {"marker_files": [".restricted"]},
        ):
            with self.subTest(private=private):
                if "marker_files" in private:
                    (child / ".restricted").touch()
                self.configure(private=private)
                app = self.application()
                app.snapshot.publish(
                    (app.config.window_hours, False),
                    b"{}",
                    folders=(
                        ("claude", "private", str(child), False),
                        ("claude", "alias", str(alias), False),
                        ("claude", "public", str(self.hull), False),
                    ),
                )
                self.assertEqual(
                    session_reference_keys(self.payload(app)[0]["lanes"][0]["sessions"]),
                    ['session:["claude","public"]'],
                )

    def test_unmeasured_join_differs_from_warm_zero(self) -> None:
        for slug in ("hull", "none", "refused"):
            (self.briefs / f"{slug}.md").write_text("## Goal\nSample lane\n")
        refused = self.root / "refused"
        refused.mkdir()
        (refused / ".restricted").touch()
        self.configure(briefs={"lane_folders": {"hull": str(self.hull), "refused": str(refused)}})
        app = self.application()
        cold_rows = self.payload(app)[0]["lanes"]
        app.snapshot.publish((app.config.window_hours, False), b"{}", folders=())
        warm_rows = self.payload(app)[0]["lanes"]
        cold = {row["id"]: row["sessions"] for row in cold_rows}
        warm = {row["id"]: row["sessions"] for row in warm_rows}
        self.assertEqual(cold, {"hull": None, "none": None, "refused": None})
        self.assertEqual(warm, {"hull": [], "none": None, "refused": None})
        # Each absence says which one it is; a lane with nothing to match on never waits.
        self.assertEqual(
            {"hull": "not-checked", "none": "cannot-match", "refused": "cannot-match"},
            {row["id"]: row["sessionsReason"] for row in cold_rows},
        )
        self.assertEqual(
            {"hull": "none-found", "none": "cannot-match", "refused": "cannot-match"},
            {row["id"]: row["sessionsReason"] for row in warm_rows},
        )

    def unlistable_session_folders(self) -> tuple[Path, Path]:
        if os.name != "posix" or os.geteuid() == 0:
            self.skipTest("Needs a POSIX user who cannot read a mode 000 folder")
        (self.briefs / "hull.md").write_text("## Goal\nBuild the hull\n")
        (self.briefs / "sail.md").write_text("## Goal\nRaise the sail\n")
        sail = self.root / "sail"
        sail.mkdir()
        locked = self.hull / "locked"
        marked = locked / "deeper" / f"{self.root.name}-marked" / "inner"
        self.configure(
            briefs={"lane_folders": {"hull": str(self.hull), "sail": str(sail)}},
            private={"markers": [{"value": marked.parent.name, "mode": "component"}]},
        )
        marked.mkdir(parents=True)
        (locked / "deeper" / "public" / "inner").mkdir(parents=True)
        (locked / "hidden-link").symlink_to(marked.relative_to(locked), target_is_directory=True)
        self.addCleanup(locked.chmod, locked.stat().st_mode & 0o777)
        locked.chmod(0)
        return locked, marked

    def lanes_with_session_folder(self, folder: Path | None = None) -> list[dict[str, Any]]:
        app = self.application()
        app.snapshot.publish(
            (app.config.window_hours, False),
            b"{}",
            folders=(("claude", "unlisted", str(folder), False),) if folder is not None else (),
        )
        lanes: list[dict[str, Any]] = self.payload(app)[0]["lanes"]
        return lanes

    def assert_session_folder_unexamined(self, folder: Path) -> None:
        lanes = self.lanes_with_session_folder(folder)
        self.assertEqual(
            [(lane["id"], lane["sessions"], lane["sessionsReason"]) for lane in lanes],
            [("hull", None, "cannot-match"), ("sail", None, "cannot-match")],
        )

    @contextlib.contextmanager
    def session_lookup_error(self, folder: Path, error: OSError) -> Iterator[None]:
        realpath = os.path.realpath

        def resolve(path: str | os.PathLike[str], *, strict: bool = False) -> str:
            if strict and os.fspath(path) == str(folder):
                raise error
            return realpath(path, strict=strict)

        with mock.patch.object(os.path, "realpath", side_effect=resolve):
            yield

    def test_a_reader_sees_no_change_from_a_session_whose_folder_fails_the_ownership_rule(
        self,
    ) -> None:
        locked, _ = self.unlistable_session_folders()
        folder = locked / "deeper" / "public" / "inner"
        empty = self.lanes_with_session_folder()
        directory_fd = held_directories._directory_fd

        def check_owner(path: str, **options: Any) -> int:
            if path == str(folder):
                raise held_directories.NotOwnedError(errno.EPERM, "Synthetic ownership refusal")
            return directory_fd(path, **options)

        with mock.patch.object(held_directories, "_directory_fd", side_effect=check_owner):
            self.assertEqual(self.lanes_with_session_folder(folder), empty)

    def test_a_reader_sees_no_change_from_a_private_session_behind_a_link(self) -> None:
        locked, marked = self.unlistable_session_folders()
        alias = self.root / "alias"
        alias.symlink_to(marked, target_is_directory=True)

        empty = self.lanes_with_session_folder()
        self.assertEqual(
            [(lane["id"], lane["sessions"], lane["sessionsReason"]) for lane in empty],
            [("hull", [], "none-found"), ("sail", [], "none-found")],
        )
        self.assertEqual(self.lanes_with_session_folder(alias), empty)
        locked.chmod(0o111)
        self.assertEqual(self.lanes_with_session_folder(alias), empty)

    def test_a_reader_sees_no_change_from_a_private_session_behind_nested_links(self) -> None:
        _, marked = self.unlistable_session_folders()
        bridge = self.hull / "bridge"
        bridge.mkdir()
        target = f"./../{marked.relative_to(self.hull)}"
        (bridge / "link").symlink_to(target, target_is_directory=True)
        alias = self.root / "alias"
        alias.symlink_to("work/hull/bridge/link", target_is_directory=True)

        empty = self.lanes_with_session_folder()
        with self.subTest(lookup="ordinary"):
            self.assertEqual(self.lanes_with_session_folder(alias), empty)

        lstat = os.lstat

        def lookup(path: str | os.PathLike[str], **options: Any) -> os.stat_result:
            if path == str(bridge / ".."):
                raise OSError(errno.EIO, "Synthetic parent metadata failure")
            return lstat(path, **options)

        with (
            self.subTest(lookup="parent metadata failure"),
            mock.patch.object(os, "lstat", side_effect=lookup),
        ):
            self.assertEqual(self.lanes_with_session_folder(alias), empty)

    def test_a_reader_cannot_place_a_session_when_its_link_reveals_no_private_name(self) -> None:
        locked, _ = self.unlistable_session_folders()
        for target in (locked / "deeper" / "public" / "inner", locked / "hidden-link"):
            with self.subTest(target=target):
                alias = self.root / target.name
                alias.symlink_to(target, target_is_directory=True)
                lanes = self.lanes_with_session_folder(alias)
                self.assertEqual(
                    [(lane["id"], lane["sessions"], lane["sessionsReason"]) for lane in lanes],
                    [("hull", None, "cannot-match"), ("sail", None, "cannot-match")],
                )

    def test_a_reader_cannot_place_a_session_when_its_link_text_is_unreadable(self) -> None:
        _, marked = self.unlistable_session_folders()
        alias = self.root / "alias"
        alias.symlink_to(marked, target_is_directory=True)
        readlink = os.readlink

        def denied(path: str, *, dir_fd: int | None = None) -> str:
            if path in (str(alias), alias.name):
                raise PermissionError(errno.EACCES, "Link text refused")
            return readlink(path, dir_fd=dir_fd)

        with mock.patch.object(os, "readlink", side_effect=denied):
            lanes = self.lanes_with_session_folder(alias)
        self.assertEqual(
            [(lane["id"], lane["sessions"], lane["sessionsReason"]) for lane in lanes],
            [("hull", None, "cannot-match"), ("sail", None, "cannot-match")],
        )

    def test_a_reader_cannot_place_a_session_beyond_the_link_limit(self) -> None:
        _, target = self.unlistable_session_folders()
        for index in range(40):
            link = self.root / f"link-{index}"
            link.symlink_to(target, target_is_directory=True)
            target = link
        self.assertEqual(self.lanes_with_session_folder(target), self.lanes_with_session_folder())

        outer = self.root / "outer"
        outer.symlink_to(target, target_is_directory=True)
        self.assert_session_folder_unexamined(outer)

    def test_a_reader_cannot_place_a_session_when_its_first_lookup_fails_with_io_error(
        self,
    ) -> None:
        _, marked = self.unlistable_session_folders()
        alias = self.root / "alias"
        alias.symlink_to(marked, target_is_directory=True)

        for code in (errno.EIO, errno.EMFILE):
            with (
                self.subTest(error=errno.errorcode[code]),
                self.session_lookup_error(alias, OSError(code, "Synthetic first lookup failure")),
            ):
                self.assert_session_folder_unexamined(alias)

    def test_a_reader_cannot_place_a_session_when_the_fallback_metadata_read_fails(self) -> None:
        _, marked = self.unlistable_session_folders()
        alias = self.root / "alias"
        alias.symlink_to(marked, target_is_directory=True)
        lstat = os.lstat

        def lookup(path: str | os.PathLike[str], **options: Any) -> os.stat_result:
            if path == str(alias):
                raise OSError(errno.EIO, "Synthetic fallback metadata failure")
            return lstat(path, **options)

        with (
            self.session_lookup_error(alias, PermissionError(errno.EACCES, "Lookup refused")),
            mock.patch.object(os, "lstat", side_effect=lookup),
        ):
            self.assert_session_folder_unexamined(alias)

    def test_a_reader_cannot_place_a_session_when_a_regular_file_has_the_marked_name(
        self,
    ) -> None:
        locked, marked = self.unlistable_session_folders()
        locked.chmod(0o700)
        file = locked / marked.parent.name
        file.touch()
        alias = self.root / "alias"
        alias.symlink_to(file)
        locked.chmod(0o111)

        self.assert_session_folder_unexamined(alias)

    def test_a_reader_sees_no_change_from_a_direct_private_path_below_a_denied_parent(self) -> None:
        _, marked = self.unlistable_session_folders()

        self.assertEqual(
            self.lanes_with_session_folder(marked),
            self.lanes_with_session_folder(),
        )

    @unittest.skipIf(os.geteuid() == 0, "root reads a directory whatever its mode")
    def test_a_reader_keeps_the_known_session_when_a_folder_cannot_be_examined(self) -> None:
        (self.briefs / "hull.md").write_text("## Goal\nBuild the hull\n")
        locked = self.root / "locked"
        (locked / "inner").mkdir(parents=True)
        sealed = self.root / "sealed"
        (sealed / "inner").mkdir(parents=True)
        policy = self.configure(private={"roots": [str(sealed)]}).sources.policy
        app = self.application()

        reasons: list[str | None] = []

        def lanes(*folders: Path) -> Any:
            app.snapshot.publish(
                (app.config.window_hours, False),
                b"{}",
                folders=(
                    ("claude", "public", str(self.hull), False),
                    *(
                        ("claude", f"s{index}", str(path), False)
                        for index, path in enumerate(folders)
                    ),
                ),
            )
            row = self.payload(app)[0]["lanes"][0]
            reasons.append(row["sessionsReason"])
            return session_reference_keys(row["sessions"])

        public = ['session:["claude","public"]']
        self.assertEqual(lanes(locked / "inner", self.root / "gone"), public)
        locked.chmod(0)
        self.addCleanup(locked.chmod, 0o700)
        # The locked folder might sit below the lane folder. The reader sees the known session
        # and is told the list may be incomplete.
        self.assertEqual(lanes(locked / "inner"), public)
        self.assertEqual("cannot-match", reasons[-1])
        self.assertIsNone(plan_files.plan_session_ancestry(str(locked / "inner"), policy))
        # A private folder is excluded rather than unexamined, even when it cannot be listed.
        sealed.chmod(0o111)
        self.addCleanup(sealed.chmod, 0o700)
        self.assertEqual(lanes(sealed / "inner"), public)
        self.assertEqual(
            plan_files.plan_session_ancestry(str(sealed / "inner"), policy), frozenset()
        )
        # A folder that can be entered but not listed cannot be cleared of marker files, so it
        # is not examined, unless an exact marker name or a private identity settles it.
        listed_only = self.hull / "exec"
        (listed_only / "inner").mkdir(parents=True)
        listed_only.chmod(0o111)
        self.addCleanup(listed_only.chmod, 0o700)
        self.assertEqual(lanes(listed_only / "inner"), public)
        self.assertEqual("cannot-match", reasons[-1])
        self.assertIsNone(plan_files.plan_session_ancestry(str(listed_only / "inner"), policy))
        listed_only.chmod(0o700)
        (listed_only / ".restricted").touch()
        listed_only.chmod(0o111)
        self.assertEqual(lanes(listed_only / "inner"), public)
        # Even one that cannot be entered at all is identified by its metadata.
        sealed.chmod(0)
        self.assertEqual(lanes(sealed, sealed / "inner"), public)
        for folder in (sealed, sealed / "inner"):
            self.assertEqual(plan_files.plan_session_ancestry(str(folder), policy), frozenset())

    def test_root_owned_and_crowded_ancestors_keep_the_join_measured(self) -> None:
        (self.briefs / "hull.md").write_text("## Goal\nBuild the hull\n")
        crowded = self.root / "crowded"
        (crowded / "inner").mkdir(parents=True)
        for index in range(4100):
            (crowded / f"entry-{index}").touch()
        policy = self.configure().sources.policy
        app = self.application()
        app.snapshot.publish(
            (app.config.window_hours, False),
            b"{}",
            folders=(
                ("claude", "public", str(self.hull), False),
                ("claude", "root", "/", False),
                ("claude", "tmp", "/tmp", False),
                ("claude", "crowded", str(crowded / "inner"), False),
            ),
        )
        lanes = self.payload(app)[0]["lanes"]
        self.assertEqual(
            session_reference_keys(lanes[0]["sessions"]), ['session:["claude","public"]']
        )
        for folder in ("/", "/tmp"):
            self.assertIsNotNone(plan_files.plan_session_ancestry(folder, policy))
        # The root folder is examined, not merely excluded.
        self.assertTrue(plan_files.plan_session_ancestry("/", policy))
        # Only a lookup the system refuses leaves the join unmeasured.
        for error, expected in (
            (errno.EMFILE, None),
            (errno.EIO, None),
            (errno.ENOENT, frozenset()),
            (errno.ENOTDIR, frozenset()),
            (errno.ELOOP, frozenset()),
        ):
            with (
                self.subTest(errno=errno.errorcode[error]),
                mock.patch.object(
                    plan_files, "_session_identities", side_effect=OSError(error, "probe")
                ),
            ):
                self.assertEqual(plan_files.plan_session_ancestry("/", policy), expected)
        # A marker scan over the cap cannot clear the folder, so it joins no lane.
        self.assertEqual(
            plan_files.plan_session_ancestry(str(crowded / "inner"), policy), frozenset()
        )

    def test_refused_lane_folder_has_a_path_free_reason(self) -> None:
        (self.briefs / "hull.md").write_text("## Goal\nBuild the hull\n")
        (self.hull / ".restricted").touch()
        self.configure()
        app = self.application()
        plan, body = self.payload(app)
        self.assertIn(
            {
                "kind": "lane folder",
                "label": "hull",
                "fileLabel": None,
                "position": None,
                "state": "refused",
                "reason": "private",
                "link": None,
            },
            plan["sources"],
        )
        self.assertNotIn(os.fsencode(self.hull), body)
        report = diagnostics._plan_report(app.state)
        self.assertIn({"kind": "lane folder", "reason": "private"}, report["sources"])
        self.assertNotIn(str(self.hull), json.dumps(report))

    def test_draft_unavailable_differs_from_measured_no_proposals(self) -> None:
        self.write_sources({"goals": "## Goals\n- G1: Primary goal\n"})
        self.only_goals()
        git(self.repo, "branch", "draft/plan")
        measured, _ = self.payload()
        git(self.repo, "branch", "-D", "draft/plan")
        unavailable, body = self.payload()
        self.assertIn(
            {
                "kind": "draft goals",
                "label": "Example",
                "fileLabel": None,
                "position": None,
                "state": "ok",
                "reason": None,
                "link": None,
            },
            measured["sources"],
        )
        self.assertIn(
            {
                "kind": "draft goals",
                "label": "Example",
                "fileLabel": None,
                "position": None,
                "state": "refused",
                "reason": "branch missing",
                "link": None,
            },
            unavailable["sources"],
        )
        self.assertEqual(unavailable["goals"], measured["goals"])
        self.assertNotIn(b"draft/plan", body)

    def test_target_ref_marker_matches_case_and_nfd_variants_before_blob(self) -> None:
        git(self.repo, "config", "core.precomposeunicode", "false")
        self.write_sources({"anchor": "Keep the parent in the checkout"})
        run = git_status.PlanTreeReader._run
        for name, marker_file in (
            (".RESTRICTED", ".restricted"),
            (".re\u0301stricted", ".réstricted"),
        ):
            git(self.repo, "switch", "-qc", "target")
            (self.repo / "plan" / name).touch()
            self.write_sources({"goals": "## Goals\n- G1: CANARY_REF_MARKER\n"})
            git(self.repo, "switch", "main")
            git(self.repo, "branch", "-f", "draft/plan", "target")
            self.assertFalse((self.repo / "plan" / name).exists())
            self.only_goals(private={"marker_files": [marker_file]})
            path = self.home / settings.FILENAME
            doc = json.loads(path.read_bytes())
            doc["repos"][0]["files"]["goals"].append("plan/second.md")
            for primary in (True, False):
                with self.subTest(name=name, primary=primary):
                    doc["repos"][0]["ref"] = "target" if primary else "main"
                    path.write_text(json.dumps(doc), encoding="utf-8")
                    with mock.patch.object(
                        git_status.PlanTreeReader, "_run", autospec=True, side_effect=run
                    ) as observed:
                        plan, body = self.payload()
                    kind = "goals" if primary else "draft goals"
                    self.assertEqual(
                        next(row["reason"] for row in plan["sources"] if row["kind"] == kind),
                        "private",
                    )
                    self.assertNotIn(b"CANARY_REF_MARKER", body)
                    self.assertTrue(
                        all(call.args[1][0] != "cat-file" for call in observed.call_args_list)
                    )
                    listings = [
                        call.args[1]
                        for call in observed.call_args_list
                        if call.args[1][:2] == ("ls-tree", "-z")
                    ]
                    with self.subTest(listings=listings):
                        self.assertEqual(len(listings), 2 if primary else 4)
                        self.assertEqual(len(set(listings)), len(listings))
            git(self.repo, "branch", "-D", "target")

    def test_target_ref_marker_listing_fails_closed_before_blob(self) -> None:
        self.write_sources({"goals": "## Goals\n- G1: CANARY_LISTING\n"})
        self.only_goals()
        run = git_status.PlanTreeReader._run
        oid = b"a" * 40
        over_cap = b"".join(
            b"100644 blob " + oid + b"\tplan/entry-" + str(index).encode() + b"\0"
            for index in range(4097)
        )
        for listing in (None, over_cap):
            with self.subTest(over_cap=listing is not None):

                def broken_listing(
                    tree: git_status.PlanTreeReader,
                    args: tuple[str, ...],
                    deadline: float,
                    listing: bytes | None = listing,
                    **kwargs: Any,
                ) -> bytes:
                    if args[:2] == ("ls-tree", "-z") and args[-1] == "plan/":
                        if listing is None:
                            raise git_status.PlanGitError("unreadable")
                        return listing
                    return run(tree, args, deadline, **kwargs)

                with mock.patch.object(
                    git_status.PlanTreeReader, "_run", autospec=True, side_effect=broken_listing
                ) as observed:
                    plan, body = self.payload()
                self.assertEqual(plan["sources"][0]["state"], "refused")
                self.assertNotIn(b"CANARY_LISTING", body)
                self.assertTrue(
                    all(call.args[1][0] != "cat-file" for call in observed.call_args_list)
                )

    def test_draft_goal_has_proposal_status_without_progress_date(self) -> None:
        self.write_sources({"goals": "## Goals\n- G1: Primary goal\n"})
        git(self.repo, "switch", "-qc", "draft/plan")
        self.write_sources({"goals": "## Goals\n- G1: Primary goal\n- G2: Draft goal\n"})
        git(self.repo, "switch", "main")
        self.only_goals()
        goals = self.payload()[0]["goals"]
        self.assertEqual([g["proposal"] for g in goals], [None, "Proposed, not merged"])
        self.assertTrue(all(goal["date"] is None and "at" not in goal for goal in goals))

    def test_untimestamped_ask_has_no_time_label(self) -> None:
        self.configure()
        self.log.write_text("ask hull:one Question\n")
        ask = self.payload()[0]["asks"][0]
        self.assertIsNone(ask["at"])
        self.assertIsNone(ask["timeLabel"])

    def plan_file_reports(self, words: tuple[str, ...]) -> tuple[str, str]:
        rows = "".join(f"| Item {line} | {word} |\n" for line, word in enumerate(words, 3))
        self.write_sources({"tracker": "| Item | Status |\n| --- | --- |\n" + rows})
        self.configure(tracker={"tail_separators": []})
        app = self.application()
        outputs: list[str] = []
        for flags in (["--diagnose"], ["--diagnose", "--json"]):
            args = cli.build_parser().parse_args(flags)
            output = io.StringIO()
            with (
                mock.patch.object(cli, "build_application", return_value=app),
                contextlib.redirect_stdout(output),
            ):
                self.assertEqual(0, cli.run_one_shot(args, app.config, app.state))
            outputs.append(output.getvalue())
        return outputs[0], outputs[1]

    def diagnose_plan_file_statuses(self, words: tuple[str, ...]) -> tuple[str, list[str]]:
        text, output = self.plan_file_reports(words)
        return text, [row["word"] for row in json.loads(output)["plan"]["unknown_statuses"]]

    def test_a_reader_sees_plan_file_names_with_a_lone_cue_after_a_space_or_hyphen(self) -> None:
        names = ordinary_cue_statuses()
        text, output = self.plan_file_reports(names)
        plan = json.loads(output)["plan"]
        for line, name in enumerate(names, 3):
            with self.subTest(name=name):
                self.assertIn(f"Status not recognised (source 4, line {line}): {name}\n", text)
                self.assertEqual(name, plan["unknown_statuses"][line - 3]["word"])
        self.assertNotIn("status_help", plan)

    def test_a_reader_cannot_publish_a_private_key_flag_as_a_status(self) -> None:
        for flag in (
            "service-auth-key",
            "service-key-password",
            "remote-pass-key",
            "service-key-secret",
        ):
            with self.subTest(flag=flag):
                label = "Ops --" + flag
                value = "Orchid" + str(29)
                self.assertTrue(tracker_statuses.status_word(label) == label)
                self.assertTrue(
                    tracker_statuses.status_word(label + " " + value) == markdown.STATUS_UNKNOWN
                )

        marker = "Orchid" + str(29)
        self.assertTrue(
            tracker_statuses.status_word("Ops --private-key," + marker) == markdown.STATUS_UNKNOWN
        )
        self.assertTrue(
            tracker_statuses.status_word("Waiting--auth review") == "Waiting--auth review"
        )

    def test_a_reader_can_share_diagnostics_for_every_redactor_flag(self) -> None:
        flags = redaction_flags.MASK_FLAGS.union(
            redaction_flags._MASK_COOKIE_FLAGS,
            *redaction_flags._MASK_COMMAND_FLAGS.values(),
            redaction_flags._MASK_USER_FLAGS,
            redaction_flags._MASK_GH_SECRET_FLAGS,
            redaction_flags._MASK_AWS_VALUE_FLAGS,
            redaction_flags._MASK_PASS_FLAGS,
            redaction_flags._MASK_PAIR_FLAGS,
        )
        self.assert_private_plan_statuses(
            tuple((f"Ops {flag} ", f"synthetic{i}") for i, flag in enumerate(sorted(flags)))
        )
        # The label grammar alone rejects underscores, even if their flags go missing.
        self.assertEqual(
            flags | {"--passwd", "--client-secret", "--access-token", "--bearer"},
            tracker_statuses._STATUS_FLAGS,
        )

    def test_a_reader_can_share_diagnostics_for_values_joined_to_short_flags(self) -> None:
        self.assert_private_plan_statuses(
            (
                ("Ops -p", "synthetic0"),
                ("-P", "synthetic1"),
                ("Ops,-a", "synthetic2"),
                ("Ops'-N", "synthetic3"),
                ("Ops -w", "synthetic4"),
                ("Ops -b", "synthetic5"),
            )
        )

    def test_a_reader_can_share_diagnostics_when_a_flag_value_starts_with_a_mark(self) -> None:
        self.assert_private_plan_statuses(
            (
                ("Ops --pass ", "\u0301syntheticone"),
                ("Ops -p", "\u0301synthetictwo"),
                ("Ops --pass -", "\u0301syntheticthree"),
            )
        )

    def test_a_reader_can_share_diagnostics_for_additional_credential_flags(self) -> None:
        self.assert_private_plan_statuses(
            (
                ("Ops--passwd,", "synthetic0"),
                ("Ops--client-secret\u2019", "synthetic1"),
                ("Ops--access-token ", "synthetictwo"),
                ("Ops--bearer ", "syntheticthree"),
                ("Ops--pa\u017f\u017fphrase-", "synthetic4"),
            )
        )

    def test_a_reader_still_sees_flags_without_values_and_ordinary_status_words(self) -> None:
        names = (
            "Ops --passphrase",
            "--passenger review",
            "Phase-P review",
            "Re-plan",
            "Ops -p",
            "Café-P review",
            "Cafe\u0301-P review",
            "हिंदी-P review",
        )
        text, words = self.diagnose_plan_file_statuses(names)
        self.assertEqual(list(names), words)
        for name in names:
            self.assertIn(name, text)

    def test_a_reader_knows_why_a_status_may_be_hidden(self) -> None:
        help_text = (
            "Compass hides some status labels for privacy or because of their characters. "
            "Check the status in the listed tracker or plan file. "
            "Try a short name using letters, digits and spaces. Leave out private information."
        )
        for label in ("Ready/QA", "Ops --password synthetic"):
            with self.subTest(label=label):
                text, output = self.plan_file_reports((label,))
                self.assertIn(help_text, text)
                self.assertEqual(help_text, json.loads(output)["plan"]["status_help"])

    def test_a_reader_can_locate_a_withheld_plan_file_status_without_seeing_its_value(self) -> None:
        self.assert_private_plan_statuses(private_cue_statuses())

    def test_a_reader_sees_file_lines_in_place_of_joined_or_truncated_credentials(self) -> None:
        self.assert_private_plan_statuses(joined_and_truncated_statuses())

    def test_a_reader_sees_file_lines_in_place_of_a_flag_with_an_unclosed_quote_or_comma(
        self,
    ) -> None:
        self.assert_private_plan_statuses(quoted_or_comma_flag_statuses())

    def assert_private_plan_statuses(self, cases: tuple[tuple[str, str], ...]) -> None:
        self.assertTrue(all(len(label + value) <= 32 for label, value in cases))
        text, output = self.plan_file_reports(tuple(label + value for label, value in cases))
        plan = json.loads(output)["plan"]
        for line, (_, value) in enumerate(cases, 3):
            with self.subTest(line=line, format="text"):
                expected = f"  Status not recognised (source 4, line {line}): Status not recognised"
                self.assertTrue(expected in text.splitlines(), "expected a generic status")
                self.assertFalse(value in text, "text displayed the screened value")
            with self.subTest(line=line, format="json"):
                row = plan["unknown_statuses"][line - 3]
                self.assertTrue(row["word"] == "Status not recognised", "expected a generic status")
                self.assertFalse(value in output, "JSON displayed the screened value")
        self.assertTrue("Check the status in the listed tracker or plan file" in text)
        self.assertIn("Check the status in the listed tracker or plan file", plan["status_help"])

    def test_a_reader_sees_unmapped_plan_file_status_names_in_diagnosis(self) -> None:
        names = ("Built, not shown", "QA 2", "Won't fix")
        text, words = self.diagnose_plan_file_statuses(names)
        for line, (name, word) in enumerate(zip(names, words, strict=True), 3):
            with self.subTest(name=name, format="text"):
                self.assertIn(f"Status not recognised (source 4, line {line}): {name}\n", text)
            with self.subTest(name=name, format="json"):
                self.assertEqual(name, word)

    def test_a_reader_sees_generic_plan_file_statuses_for_screened_values(self) -> None:
        cases = (
            ("token", "ghp_" + "z" * 24),
            ("credential", "Bearer " + "z" * 24),
            ("URL", "https://example.test/private"),
            ("formatting", "Build\u200bqueue"),
            ("invisible mark", "Build\u034fqueue"),
        )
        text, words = self.diagnose_plan_file_statuses(tuple(word for _, word in cases))
        lines = text.splitlines()
        for line, ((kind, raw), word) in enumerate(zip(cases, words, strict=True), 3):
            with self.subTest(kind=kind, format="text"):
                expected = f"  Status not recognised (source 4, line {line}): Status not recognised"
                self.assertTrue(expected in lines, "expected a generic status")
                self.assertFalse(raw in text, "diagnosis displayed the screened value")
            with self.subTest(kind=kind, format="json"):
                self.assertTrue(word == "Status not recognised", "expected a generic status")

    def test_a_reader_sees_a_generic_status_if_a_control_reaches_diagnosis(self) -> None:
        # The file decoder normally rejects the whole source. Exercise the status screen
        # with a control past that first check.
        raw = "Build\tqueue"
        with mock.patch.object(markdown, "decode", side_effect=bytes.decode):
            text, words = self.diagnose_plan_file_statuses((raw,))
        with self.subTest(format="text"):
            self.assertIn("Status not recognised (source 4, line 3): Status not recognised", text)
            self.assertNotIn(raw, text)
        with self.subTest(format="json"):
            self.assertEqual(["Status not recognised"], words)

    def test_a_reader_sees_a_generic_plan_file_status_for_a_token_after_a_hyphen(self) -> None:
        token = "glpat-" + "aB2cD" * 4
        text, words = self.diagnose_plan_file_statuses(("Done-" + token,))
        with self.subTest(format="text"):
            expected = "  Status not recognised (source 4, line 3): Status not recognised"
            self.assertTrue(expected in text.splitlines(), "expected a generic status")
            self.assertFalse(token in text, "diagnosis displayed the screened value")
        with self.subTest(format="json"):
            self.assertEqual(1, len(words))
            self.assertTrue(words[0] == "Status not recognised", "expected a generic status")

    def test_a_reader_sees_hyphenated_plan_file_statuses_whose_second_half_holds_a_cue_word(
        self,
    ) -> None:
        named = (
            "Docs-Basic JavaScript",
            "Needs-default password Reset",
            "Needs-Default - Password Reset",
            "Ops--dry-run",
            "Ops --password",
            "Ops --secretary review",
        )
        # Built at runtime so no credential-shaped literal sits in the file.
        joins = (
            ("Done-", "glpat-" + "aB2cD" * 4),
            ("Done-Basic ", "dXNl" + "cjpw" + "YXNz"),
            ("Fix-default password ", "Re" + "s3t"),
            # A passphrase under the 32-character cap, so the line could otherwise name it.
            ("Fix-default password ", "Red-" + "Oak-" + "Bay"),
            ("Ops-Basic ", word_shaped_basic_credential()),
        )
        text, words = self.diagnose_plan_file_statuses(
            (*named, *(label + value for label, value in joins))
        )
        for line, name in enumerate(named, 3):
            with self.subTest(name=name, format="text"):
                self.assertIn(f"Status not recognised (source 4, line {line}): {name}\n", text)
        with self.subTest(format="json"):
            self.assertEqual([*named, *["Status not recognised"] * len(joins)], words)
        for line, (_, value) in enumerate(joins, 3 + len(named)):
            with self.subTest(line=line, format="text"):
                expected = f"  Status not recognised (source 4, line {line}): Status not recognised"
                self.assertTrue(expected in text.splitlines(), "expected a generic status")
                self.assertFalse(value in text, "diagnosis displayed the screened value")

    def test_disabled_payload_opens_nothing(self) -> None:
        self.configure()
        app = self.application(plan_enabled=False)
        with mock.patch.object(
            plan_files, "read_plan_settings", wraps=plan_files.read_plan_settings
        ) as read:
            self.assertEqual(
                publish.payload(app.config, app.state),
                {"state": "refused", "reason": "plan is off"},
            )
        read.assert_not_called()

    def test_a_person_s_prompts_reach_the_lane_join_only_while_the_plan_is_on(self) -> None:
        row = {
            "sid": "one",
            "state": "working",
            "last_activity": 4_900.0,
            "first_prompt": "Pick up paper-kite/atlas#1180",
            "last_prompt": "Keep going",
        }

        def captured(enabled: bool) -> Any:
            app = self.application([dict(row)], plan_enabled=enabled)
            app.collect_json(show_all=False)
            found = app.snapshot.plan_sessions(
                app.config.window_hours, now=0.0, max_age=1.0, monotonic_now=0.0
            )
            return None if found is None else found.prompts

        self.assertEqual(captured(False), ())
        self.assertEqual(
            captured(True), (("claude", "one", "Pick up paper-kite/atlas#1180", "Keep going"),)
        )

    def test_a_running_session_s_edited_folders_reach_the_lane_join_only_while_the_plan_is_on(
        self,
    ) -> None:
        from compass_runtime import harness_registry  # noqa: PLC0415

        def collect(*_: Any) -> list[dict[str, Any]]:
            rows = []
            for sid, ended in (("live", None), ("done", 4_950.0)):
                row = sessions.base_session("claude", sid, "recce/compass")
                row.update({"state": "idle", "last_activity": 4_900.0, "ended_at": ended})
                sessions.record_edits(row, [(4_900.0, "/w/wt-2-lint/a.ts")])
                rows.append(row)
            return rows

        def captured(enabled: bool) -> Any:
            app = self.application(plan_enabled=enabled)
            app.harnesses = (
                harness_registry.HarnessSpec(
                    key="claude", label="Claude", discover=lambda *_: True, collect=collect
                ),
            )
            app.collect_json(show_all=False)
            found = app.snapshot.plan_sessions(
                app.config.window_hours, now=0.0, max_age=1.0, monotonic_now=0.0
            )
            return None if found is None else found.edits

        self.assertEqual(captured(False), ())
        # An ended session's edits say nothing about what it works on now.
        self.assertEqual(captured(True), (("claude", "live", ("/w/wt-2-lint",)),))

    def test_disabled_collection_captures_no_folders(self) -> None:
        def captured_folders(enabled: bool, ended_at: float | None = None) -> Any:
            app = self.application(
                [{"sid": "one", "state": "working", "last_activity": 4_900.0}],
                plan_enabled=enabled,
            )
            board = app.collect(show_all=False)

            def collect(*, show_all: bool) -> Any:
                self.assertFalse(show_all)
                sessions.apply_project_identity(app.config, board["sessions"][0], str(self.hull))
                board["sessions"][0]["ended_at"] = ended_at
                return board

            with mock.patch.object(app, "collect", side_effect=collect):
                app.collect_json(show_all=False)
            return app.snapshot.session_folders((app.config.window_hours, False))

        self.assertEqual(captured_folders(False), ())
        self.assertEqual(captured_folders(True), (("claude", "one", str(self.hull), False),))
        # The lane join keeps an ended session off its checkout's current branch.
        self.assertEqual(
            captured_folders(True, ended_at=4_950.0), (("claude", "one", str(self.hull), True),)
        )

    def test_a_person_s_ended_session_is_marked_ended_from_what_only_the_overlay_pass_knows(
        self,
    ) -> None:
        from compass_runtime import harness_registry  # noqa: PLC0415

        hull = str(self.hull)

        def collect(config: Any, *_: Any) -> list[dict[str, Any]]:
            # No collector writes `ended_at`: only `_apply_overlays` does (AGENTS.md
            # "Measured Invariants").
            row = sessions.base_session("claude", "one", "recce/compass")
            row.update({"state": "idle", "last_activity": 4_900.0})
            sessions.apply_project_identity(config, row, hull)
            return [row]

        def captured(source: EndsSource | None) -> Any:
            app = self.application(plan_enabled=True)
            app.harnesses = (
                harness_registry.HarnessSpec(
                    key="claude", label="Claude", discover=lambda *_: True, collect=collect
                ),
            )
            app.overlays = source
            app.collect_json(show_all=False)
            return app.snapshot.session_folders((app.config.window_hours, False))

        self.assertEqual(captured(EndsSource(4_950.0, [])), (("claude", "one", hull, True),))
        # Working again after the end: the overlay pass clears the end, and so does the join.
        working = events.Overlay("claude", "one", 1, events.OVERLAY_WORKING, 4_990.0)
        self.assertEqual(
            captured(EndsSource(4_950.0, [working])), (("claude", "one", hull, False),)
        )
        self.assertEqual(captured(EndsSource(0.0, [])), (("claude", "one", hull, False),))
        # With no event ledger (`--no-events`) no end is known, so the session counts as live.
        self.assertEqual(captured(None), (("claude", "one", hull, False),))

    def test_diagram_body_source_labels_and_links_are_filtered_before_the_cap(self) -> None:
        from compass_runtime import link_hosts  # noqa: PLC0415

        self.write_sources(
            {
                "diagrams": "## Model assembly\n```mermaid\nflowchart LR\n"
                '  A["https://login:password@diagram.example.test:8443/path?key=CANARY_DIAGRAM"] --> B\n'
                "```\n"
            }
        )
        self.configure(log={"label": "https://log.example.test/path?code=CANARY_SOURCE"})
        payload, body = self.payload()
        diagram = payload["diagrams"][0]
        self.assertEqual(diagram["body"], 'flowchart LR\n  A["diagram.example.test --> B')
        self.assertEqual(diagram["linkHosts"], ["diagram.example.test"])
        self.assertTrue(any(row["label"] == "log.example.test" for row in payload["sources"]))
        self.assertNotIn(b"CANARY_", body)
        self.assertNotIn(b"password", body)
        self.assertNotIn(b":8443", body)
        text, hosts = link_hosts.hosts_only(
            "See [the note](<https://note.example.test/path?key=CANARY_NOTE>) "
            "and <//team.example.test/share/CANARY_TEAM>. "
            "Also [a file](../CANARY_LOCAL)."
        )
        self.assertEqual(hosts, ("note.example.test", "team.example.test"))
        self.assertNotIn("CANARY_", text)

    def test_diagram_cap_applies_after_redaction_and_host_replacement(self) -> None:
        lines = (
            'flowchart LR\n  A["'
            + "x " * 4050
            + "https://bounded.example.test/"
            + "CANARY_LONG_URL_" * 250
            + '"] --> B\n'
            + '  B["Authorization: Bearer xoxb-225556655-example-token"]\n'
            + '  C["'
            + "X " * 180
            + '"]'
        )
        self.write_sources({"diagrams": f"## Assembly\n```mermaid\n{lines}\n```\n"})
        self.configure()
        payload, body = self.payload()
        diagram = payload["diagrams"][0]
        self.assertEqual(len(diagram["body"]), 8192)
        self.assertTrue(diagram["body"].endswith("…"))
        self.assertIn("bounded.example.test --> B", diagram["body"])
        self.assertNotIn(b"CANARY_LONG_URL_", body)
        self.assertNotIn(b"xoxb-22555", body)
        self.assertIn("REDACTED", diagram["body"])

    def test_lane_sessions_match_one_folder_identity_and_asks_keep_lane_ids(self) -> None:
        self.write_sources(STAND_IN)
        other = self.root / "work" / "other"
        nested = self.hull / "nested"
        child = self.hull / "child"
        for folder in (other, nested, child):
            folder.mkdir()
        alias = self.root / "alias"
        alias.symlink_to(self.hull, target_is_directory=True)
        for slug in ("hull", "paint", "nested", "empty"):
            (self.briefs / f"{slug}.md").write_text(
                "## Goal\nSame lane title\n\n*Serves*: G1\n", encoding="utf-8"
            )
        self.configure(
            briefs={
                "lane_folders": {
                    "hull": str(self.hull),
                    "paint": str(other),
                    "nested": str(nested),
                }
            }
        )
        self.log.write_text(
            "ask paint:1 Choose a color\n"
            "2026-01-02T03:04:05Z ask hull:2 Pick a material\n"
            "ask unknown:3 No admitted lane\n",
            encoding="utf-8",
        )
        folders = {"one": alias / "child", "two": nested, "three": other, "four": self.root}
        app = self.application(
            [{"sid": sid, "state": "working", "last_activity": 4_900.0} for sid in folders]
        )
        collect = app.collect

        def collect_with_folders(*, show_all: bool) -> Any:
            # Feed the same metadata hook the real collectors use, before the
            # collection becomes a snapshot. Goose has no transcript resolver.
            board = collect(show_all=show_all)
            for row in board["sessions"]:
                if row["sid"] == "three":
                    row["harness"] = "goose"
                sessions.apply_project_identity(app.config, row, str(folders[row["sid"]]))
            return board

        with mock.patch.object(app, "collect", side_effect=collect_with_folders):
            _, before = app.collect_json(show_all=False)
        payload, body = self.payload(app)
        lanes = {row["id"]: row for row in payload["lanes"]}
        self.assertEqual(set(payload["goals"][0]["lanes"]), set(lanes))
        self.assertEqual(
            session_reference_keys(lanes["hull"]["sessions"]), ['session:["claude","one"]']
        )
        self.assertEqual(
            session_reference_keys(lanes["paint"]["sessions"]), ['session:["goose","three"]']
        )
        # Session two sits in both the hull and nested folders, so it may be working on
        # either: hull keeps session one, and nested cannot say none was found.
        self.assertIsNone(lanes["nested"]["sessions"])
        self.assertEqual(lanes["nested"]["sessionsReason"], "cannot-match")
        self.assertIsNone(lanes["empty"]["sessions"])
        self.assertEqual(lanes["hull"]["title"], lanes["paint"]["title"])
        self.assertEqual(
            [(row["source"], row["lane"], row["timeLabel"], row["at"]) for row in payload["asks"]],
            [
                ("Coordination", {"id": "paint", "title": "Same lane title"}, None, None),
                (
                    "Coordination",
                    {"id": "hull", "title": "Same lane title"},
                    "from the log",
                    "2026-01-02T03:04:05Z",
                ),
                ("Coordination", None, None, None),
            ],
        )
        self.assertNotIn(os.fsencode(self.root), body)
        self.assertEqual(app.snapshot.current((app.config.window_hours, False))[1], before)
        for row in json.loads(before)["sessions"]:
            self.assertLessEqual(set(row), DECLARED_SESSION_FIELDS)
        self.assertLessEqual(set(events.PATCHABLE), DECLARED_SESSION_FIELDS)
        self.assertEqual(
            set(sessions.base_session("claude", "one", "demo")), DECLARED_SESSION_FIELDS
        )

    def test_plan_canary_stays_out_of_collection_and_saved_history(self) -> None:
        canary = "CANARY_PLAN_ONLY_q917"
        self.write_sources({"goals": f"## Goals\n- G1: {canary}\n"})
        self.configure()
        app = self.application([{"sid": "one", "state": "working", "last_activity": 4_900.0}])
        self.assertIn(canary.encode(), self.payload(app)[1])
        _, board = app.collect_json(show_all=False)
        self.assertNotIn(canary.encode(), board)
        saved = Path(history.store_path(app.config)).read_bytes()
        self.assertNotIn(canary.encode(), saved)
        entries, _ = history.load(app.config)
        self.assertTrue(entries)
        self.assertEqual(set(entries[0]), set(history.OBSERVATION_FIELDS))

    def test_slow_git_shares_the_request_deadline_across_commands_and_repos(self) -> None:
        self.write_sources(STAND_IN)
        self.configure()
        config_file = self.home / settings.FILENAME
        config = json.loads(config_file.read_bytes())
        config["repos"].append({**config["repos"][0], "label": "Second repository"})
        config_file.write_text(json.dumps(config), encoding="utf-8")

        now = 100.0
        timeouts: list[float] = []

        def runner(argv: tuple[str, ...], *, timeout: float, **_: Any) -> Any:
            nonlocal now
            timeouts.append(timeout)
            if len(timeouts) == 1:
                now += 0.75
                return subprocess.CompletedProcess(argv, 0, b"\n", b"")
            now += timeout
            raise subprocess.TimeoutExpired(argv, timeout)

        factory = git_status.plan_reader
        app = self.application(git_probe_timeout_sec=1.0)
        with (
            mock.patch.object(time, "monotonic", side_effect=lambda: now),
            mock.patch.object(
                git_status,
                "plan_reader",
                side_effect=lambda *a, **kw: factory(*a, **kw, runner=runner),
            ),
        ):
            payload, _ = self.payload(app)
        self.assertEqual(timeouts, [1.0, 0.25])
        self.assertEqual(now, 101.0)
        self.assertEqual(payload["goals"], [])
        refused = [source for source in payload["sources"] if source["reason"] == "git timed out"]
        self.assertEqual(len(refused), 10)


class DependencyProjectionTest(unittest.TestCase):
    def test_a_reader_gets_only_unambiguous_published_blocker_ids(self) -> None:
        source = model.Source("linear project", "Linear project", "")
        ref = model.IssueRef("linear", "orchard-labs", "ORC-8")
        blocker = model.Blocker(ref, "tracker-eight")
        dependent = model.Lane(
            "dependent",
            "Prepare the chart",
            None,
            (),
            source,
            blockers=model.Blockers((blocker,), 1),
        )
        target = model.Lane("tracker-eight", "Calibrate the chart", None, (), source, issue=ref)
        for label, available, expected in (
            ("unpublished", (replace(target, slug="Unsafe Lane"),), ["ORC-8"]),
            ("known", (target,), ["tracker-eight"]),
            ("ambiguous", (target, replace(target, slug="also-eight")), None),
            ("wrong UUID", (replace(target, slug="wrong-eight"),), None),
            ("wrong key", (replace(target, issue=replace(ref, key="ORC-9")),), None),
            ("unknown target identity", (replace(target, issue=None, issue_conflict=True),), None),
        ):
            with self.subTest(label=label):
                lane, *_ = publish._lanes((dependent, *available), {})
                self.assertEqual(expected, lane.get("waitsOn"))
                self.assertEqual(1 if expected is not None else None, lane.get("waitsOnOmitted"))

    def test_a_reader_gets_no_dependency_measurement_when_a_reference_contains_a_credential(
        self,
    ) -> None:
        synthetic = "ghp_" + "A" * 36
        private = model.Blocker(
            model.IssueRef("github", f"orchard/{synthetic}", "8"), "tracker-eight", True
        )
        source = model.Source("github milestone", "GitHub milestone", "")
        dependent = model.Lane(
            "dependent",
            "Prepare the chart",
            None,
            (),
            source,
            blockers=model.Blockers((private,), 1),
        )
        (lane,) = publish._lanes((dependent,), {})
        self.assertNotIn("waitsOn", lane)
        self.assertNotIn("waitsOnOmitted", lane)
        self.assertNotIn(synthetic, json.dumps(lane))

    def test_a_reader_gets_no_dependencies_for_merged_issue_identity_conflicts(self) -> None:
        source = model.Source("linear project", "Linear project", "")
        ref = model.IssueRef("linear", "orchard-labs", "ORC-8")
        lane = model.Lane(
            "tracker-eight",
            "Calibrate the chart",
            None,
            (),
            source,
            issue=ref,
            blockers=model.Blockers(()),
        )
        plan = model.PlanModel((), (), (), (), (), (), (), (), None)
        one = model.TrackerData((), (lane,))
        two = model.TrackerData((), (replace(lane, issue=replace(ref, key="ORC-9")),))
        merged = publish._merge_tracker_rows(plan, (one, two), {}, lambda _: (None, None))
        (row,) = publish._project(merged, {})["lanes"]
        self.assertIsNone(row["link"])
        self.assertNotIn("waitsOn", row)
        self.assertNotIn("waitsOnOmitted", row)


class TrackerAskLaneTest(unittest.TestCase):
    def test_a_reader_can_see_an_ask_whose_item_is_absent_from_the_map(self) -> None:
        source = model.Source("github milestone", "GitHub milestone", "")
        lane = model.Lane("hull", "Approve the hull", None, ("old-goal",), source)
        asks = publish._tracker_ask_rows(
            {"hull": publish._IssueAsk(lane, "GitHub milestone", "decision", "Assigned to you.")},
            (),
            "github.com",
            None,
        )
        (ask,) = asks
        self.assertEqual("Approve the hull", ask["title"])
        self.assertEqual("decision", ask.get("kind"))
        self.assertNotIn("itemId", ask)

    def test_a_tracker_ask_is_never_published_for_a_lane_the_page_did_not_receive(self) -> None:
        source = model.Source("github milestone", "GitHub milestone", "https://example.invalid")

        def lane(slug: str) -> model.Lane:
            return model.Lane(slug, f"Title {slug}", None, ("goal",), source)

        safe, unsafe = lane("lane-ok"), lane("Not A Slug!")
        issues = {
            slug.slug: model.TrackerAskIssue(slug, True, frozenset({"needs-me"}))
            for slug in (safe, unsafe)
        }
        rule: tuple[str, ...] = ("needs-me",)
        candidates: dict[str, list[publish._AskCandidate]] = {
            slug: [publish._AskCandidate(issue, rule, (), "GitHub milestone", "reader")]
            for slug, issue in issues.items()
        }
        evidence = {slug: [("reader", issue)] for slug, issue in issues.items()}
        rows = publish._lanes((safe, unsafe), {})
        decisions, complete = publish._issue_ask_decisions(candidates, evidence, {}, set(), {})
        self.assertTrue(complete)
        asks = publish._tracker_ask_rows(decisions, (safe, unsafe), "github.com", None)
        self.assertEqual(["lane-ok"], [row["id"] for row in rows])
        self.assertEqual(["lane-ok"], [ask["lane"] for ask in asks])


class LinkProjectionTest(unittest.TestCase):
    def test_prose_that_only_resembles_a_link_is_kept(self) -> None:
        for text in (
            "metadata: foo, bar",
            "ping alice@corp: hello",
            "image@sha256:abcdef01",
            "release v1.2.3.4 shipped",
            "i.e.: see below",
            "notes on records.md",
            "a@b and c@d",
            "今日はリリース作業を行いました。次は?明日、レビューをお願いします。",
            "実験を行った．結果はA/Bの両方で改善した．詳細は付録を参照．",  # noqa: RUF001 - CJK prose
            "我们完成了迁移。下一步:更新文档，然后发布。",  # noqa: RUF001 - CJK prose
            "好的。为什么?",
            "完了。テスト:確認",
            "xwebcal:x",
            "git@host:x.gitx",
            "see webcal: later",
            "1tel: call me",
            "ping @team:design/ux",
            "arr[::2]/n",
            "[1:2]/3",
            "完了しました。詳細\uff0f補足は後で",
            "A\uff0fB testing",
            "see plan.md\u200b: notes",
            "ping alice@corp: 12:30/45",
        ):
            with self.subTest(text=text):
                self.assertEqual(link_hosts.hosts_only(text), (text, ()))

    def test_text_glued_to_a_link_stays_beside_its_host(self) -> None:
        for text, expected, host in (
            ("完了。https://example.test/p/CANARY", "完了。example.test", "example.test"),
            ("完了。example.test/p/CANARY", "完了。example.test", "example.test"),
            ("参考docs.example.test/d/CANARY", "参考docs.example.test", "docs.example.test"),
            ("a-localhost:3000/CANARY", "a-localhost", "localhost"),
            ("user:CANARY@host:org/repo.git", "host", "host"),
            ("参考docs.example.test\\CANARY", "参考[link]", None),
            ("ü-app.рф/CANARY", "[link]", None),
            ("例子。中国/CANARY，然后", "[link]，然后", None),  # noqa: RUF001 - CJK prose
            ("完了。example。test/CANARY", "完了。[link]", None),
            ("mail a@b then пример.рф/CANARY", "mail a@b then [link]", None),
            ("foo..example.рф/CANARY", "foo..[link]", None),
            ("u:p@secret-host:/srv/r.git", "[link][link]", None),
            ("webcal:CANARY@example.test/x", "example.test", "example.test"),
        ):
            with self.subTest(text=text):
                hosts = () if host is None else (host,)
                self.assertEqual(link_hosts.hosts_only(text), (expected, hosts))

    def test_a_form_found_here_first_never_cuts_a_later_link_short(self) -> None:
        # A form the board did not mask before can start ahead of one it did, whose own end
        # reaches further: to the line's end after an unmatched quote.
        for text in (
            "<example.test\u200b/x@host:org/r.git< CANARY_TAIL",
            "'a.bc\u200b/x@host:org/r.git' CANARY_TAIL",
            "'[::1]/webcal:x' CANARY_TAIL",
            '"[::1]/x-localhost:80/" CANARY_TAIL',
            "a.bc\uff0f'x@host:org/r.git' CANARY_TAIL 'tail",
            "'git@host:a:b.git`x-localhost/' CANARY_TAIL",
            "'git@host:a:b/c@d:e.git' CANARY_TAIL",
        ):
            with self.subTest(text=text):
                self.assertNotIn("CANARY", link_hosts.hosts_only(text)[0])

    def test_a_host_before_a_backslash_in_userinfo_is_not_named(self) -> None:
        # Userinfo read back past a backslash would leave a host before it named, where the
        # board left it unnamed.
        for text, host in (
            ("CANARY_USER:CANARY.secret\u3002/]\\@www.example.test", "www.example.test"),
            ("x-localhost/]\\@k.test/x", "k.test"),
            ("a.test\u3002/}\\x@www.example.test", "www.example.test"),
        ):
            with self.subTest(text=text):
                self.assertEqual(link_hosts.hosts_only(text)[1], (host,))

    def test_forms_found_here_first_keep_their_masks(self) -> None:
        for text, expected, hosts in (
            # A glued host before a colon is named, as before a path.
            ("a-localhost:CANARY", "a-localhost", ("localhost",)),
            ("example.test\ufeff/CANARY", "[link]", ()),
        ):
            with self.subTest(text=text):
                self.assertEqual(link_hosts.hosts_only(text), (expected, hosts))

    def test_prose_a_link_could_spell_stays_masked(self) -> None:
        # Each is prose here and a link elsewhere: `.md` is a country's top-level domain, git
        # reads `name@host:path` as a remote, and a word glued to a dotted quad is masked like
        # the hosts glued to one. Unmasking any of them would show what such a link carries.
        for text, expected, hosts in (
            ("README.md\\CANARY", "[link]", ()),
            ("v1.2.3.4/CANARY", "v1.2.3.4", ("1.2.3.4",)),
            ("docker image@sha256:abc/CANARY", "docker sha256", ("sha256",)),
            ("pkg@1.2.3:src/CANARY.js", "[link]", ()),
            ("完了。中国/CANARY", "[link]", ()),
        ):
            with self.subTest(text=text):
                self.assertEqual(link_hosts.hosts_only(text), (expected, hosts))


class KnownLinkOffsetsTest(unittest.TestCase):
    def test_linear_finder_matches_the_regex_search_at_every_offset(self) -> None:
        labels = [
            "a+b://x",
            "1+b://x y",
            "x.\u017f.com/",
            "\u017f" + "a" * 62 + ".com/",
            "a" * 63 + ".com/",
            "a" * 64 + ".com/",
            ".".join(["a"] * 126) + ".com/",
            ".".join(["a"] * 127) + ".com/",
            "\u0131example.com/ \u212a.test:80",
            "-a.com/ --.com/ a..b.com/",
            "a\u00e4.test/ \u017f-a.com/",
            "w\u0131ww.a/ localhost:3/",
        ]
        for text in labels:
            with self.subTest(text=text[:40]):
                known = link_hosts._KnownLinks(text)
                for offset in range(len(text) + 1):
                    found = known.match(offset)
                    expected = link_hosts._URL_START.search(text, offset)
                    self.assertEqual(
                        None if found is None else found.span(),
                        None if expected is None else expected.span(),
                    )


# Their steps do not grow with the input (measured 2027-01-02), so a rescan gets less room.
FLAT_LINKS = frozenset(
    {
        "scheme characters after plus signs",
        "ideographic dots",
        "full-width dotted labels",
        "non-ascii labels",
        "dashes",
        "userinfo",
        "cyrillic",
        "digits and dots",
        "backslashes",
        "brackets",
        "long s labels",
        "kelvin labels",
        "bracketed zones",
        "full-width solidi after labels",
        "zero-width characters after labels",
        "a zero-width run before a path",
    }
)


class LinkProjectionTimingTest(unittest.TestCase):
    # Steps and characters searched on every run; elapsed time nightly, to keep matchers linear.
    REAL_TIME_TESTS = steps.TIMED

    def projected(
        self,
        head: str,
        unit: str,
        tail: str,
        *,
        big: int | None = None,
        seconds: float | None = None,
        growth: float = steps.GROWTH,
    ) -> None:
        steps.linear(
            self,
            lambda size: steps.Scanned(head + unit * ((size - len(head)) // len(unit)) + tail),
            link_hosts.hosts_only,
            small=4_000,
            big=big,
            seconds=seconds,
            growth=growth,
        )

    def timed_at_250_kb(self, make: Callable[[int], str]) -> None:
        # Linear time quadruples from 250 KB to 1 MB; a rescan to the line end for each added
        # link grows sixteenfold.
        took = []
        for size in (250_000, 1_000_000):
            text = make(size)
            started = time.monotonic()
            link_hosts.hosts_only(text)
            took.append(time.monotonic() - started)
        self.assertLess(took[0], 5.0)
        self.assertLess(took[1], 8 * took[0])

    def test_adversarial_text_is_projected_in_linear_time(self) -> None:
        for name, head, unit, tail in (
            ("ascii and non-ascii letters", "", "aä", "!"),
            ("non-ascii letters and hyphens", "", "ä-a", "!"),
            ("scheme characters after plus signs", "", "a+", "!"),
            ("ideographic dots", "", "a。", "!"),
            ("full-width dotted labels", "", "ab\uff0e", "!"),
            ("non-ascii labels", "", "äb.", "!"),
            ("dashes", "", "-", "!"),
            ("scp-like remotes", "", "a@b:", "!"),
            ("userinfo", "", "a@", "!"),
            ("cyrillic", "", "п", "!"),
            ("digits and dots", "", "1.", "!"),
            ("glued data", "", "adata:", "!"),
            ("backslashes", "", "a.bc\\", "!"),
            ("brackets", "", "[", "!"),
            ("markdown destination", "[x](", "aä", ")"),
            ("markdown glued hosts", "", "[x](a-localhost/ ", "!"),
            ("userinfo before many glued hosts", "@", " x-localhost/", "!"),
            ("long s labels", "", "\u017f" * 63 + ".", "!"),
            ("kelvin labels", "", "\u212a" * 63 + ".", "!"),
            ("long s labels before a path", "", "\u017f" * 63 + ".", "com/"),
            ("overlong long s labels before a path", "", "\u017f" * 64 + ".", "com/"),
            ("repeated known links", "", "https://a.test/x ", "!"),
            ("repeated added links", "", "a.рф/x ", "!"),
            ("known links with no added form ahead", "", "//x ", "!"),
            ("bracketed addresses", "", "[::1]/ ", "!"),
            ("unclosed brackets of colons", "", "[1:", "!"),
            ("bracketed zones", "", "[::1%", "!"),
            ("full-width solidi after labels", "", "a.bc\uff0f", "!"),
            ("wide labels before solidi", "", "ab\uff0e\uff0f", "!"),
            ("zero-width characters after labels", "", "a.bc\u200b", "!"),
            ("a zero-width run before a path", "a.bc", "\u200b", "/"),
            ("scp-like remotes with colons", "", "a@b:c:", "!"),
            ("scp-like remotes before a far slash", "", "a@b:", "/x.git"),
            ("scp-like remotes with at signs", "", "a@b:c@", "/"),
            ("slashes, queries and hashes in userinfo", "", "a/?#", "@b.test/"),
            ("userinfo before www hosts", "", "a:b@www.", "!"),
            ("full-width solidi before quotes", "", "a.bc\uff0f'", "!"),
            ("quotes after a known link", "https://a.test/", "x'", "!"),
            ("quoted addresses before an opaque link", "", "'[::1]/webcal:x' ", "!"),
        ):
            with self.subTest(name=name):
                # The slow shapes took 90 to 105 s before; linear projection takes under 0.4 s
                # here and up to 1.1 s on CI's 3.12 runner (measured 2026-11-27), so 5 s separates
                # them without failing on a slow runner.
                # The direct link-start search (`_URL_START` from each position) stays inside C
                # and no count sees it: only the nightly timed run catches that one.
                self.projected(
                    head,
                    unit,
                    tail,
                    big=125_000,
                    seconds=5.0,
                    growth=steps.FLAT if name in FLAT_LINKS else steps.GROWTH,
                )

    def test_an_added_link_before_a_known_one_scans_in_linear_time(self) -> None:
        for head, unit, tail in (
            ("", "a.рф/< //x ", "!"),
            ("", "x-localhost/< https://k.test/ ", ">"),
            ("", "[::1]/< www.k.test/ ", ">"),
            ("", "a.bc\uff0f< u:p@www.k.test ", ">"),
            # Each known link read the text back to an added link far after it: 4 s at 250 KB.
            ("", "//x ", "a.рф/x"),
            # Each quote searched for the line's end again.
            ("", "a.bc\uff0f'", "!"),
            ("https://a.test/", "x'", "!"),
            ("", "'[::1]/webcal:x' ", "!"),
        ):
            with self.subTest(unit=unit):
                self.projected(head, unit, tail)
                if steps.TIMED:
                    self.timed_at_250_kb(steps.repeat(unit, head, tail))

    def test_a_long_userinfo_after_many_added_links_is_read_once(self) -> None:
        # Reading the userinfo back again for each added link before it was quadratic: 20 KB
        # of added links before a 20 KB token took 3.3 s (measured 2026-11-27).
        # Many known links before one added link read the text between them back once each:
        # 50 KB took 11.6 s.
        for links, link, token, tail in (
            ("a.рф/x ", 14, "a", "@b.test/"),
            ("//x ", 8, "!", "a.bc\uff0f"),
        ):
            with self.subTest(links=links):

                def make(size: int) -> str:
                    return links * (size // link) + token * (size // 2) + tail  # noqa: B023

                steps.linear(
                    self,
                    lambda size: steps.Scanned(make(size)),
                    link_hosts.hosts_only,
                    small=4_000,
                )
                if steps.TIMED:
                    self.timed_at_250_kb(make)
