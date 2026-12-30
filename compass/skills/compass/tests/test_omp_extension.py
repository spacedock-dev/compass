"""Execute the shipped OMP subscriber against a loopback event endpoint."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from typing import Any

from compass_runtime import events, observation, sessions

from . import SKILL_DIR, support

SESSION = "abcdef12-3456-7890-abcd-ef1234567890"
OTHER = "abcdef12-3456-7890-abcd-ef1234567891"
REQUESTED, RESOLVED = "input_requested", "input_resolved"

HARNESS_JS = """
import {createServer} from 'node:http';
import {writeFile} from 'node:fs/promises';
import {pathToFileURL} from 'node:url';
const messages=[], callbacks={}, log=[], held=[];
let hold=false;
const server=createServer((req,res)=>{
  let raw=''; req.on('data',chunk=>raw+=chunk);
  req.on('end',()=>{
    messages.push({path:req.url, token:req.headers['x-compass-capability'], body:JSON.parse(raw)});
    const reply=()=>res.end('{}');
    if(hold) held.push(reply); else reply();
  });
});
await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
process.env.COMPASS_PORT=String(server.address().port);
const state=process.env.COMPASS_HOME+'/compass-'+process.env.COMPASS_PORT+'.json';
await writeFile(state,JSON.stringify({capabilities:{omp:'a'.repeat(64)}}));
const adapter=await import(pathToFileURL(process.argv[1]));
adapter.default({on:(name,fn)=>callbacks[name]=fn});
let sid='abcdef12-3456-7890-abcd-ef1234567890', file='/private/session.jsonl';
const other='abcdef12-3456-7890-abcd-ef1234567891';
const ctx={hasUI:true, mode:'tui', agent:{kind:'main'},
  sessionManager:{getSessionId:()=>sid, getSessionFile:()=>file}};
const pause=ms=>new Promise(resolve=>setTimeout(resolve,ms));
const until=async ready=>{const end=Date.now()+2000;
  while(!ready()) { if(Date.now()>end) throw Error('timed out: '+JSON.stringify(messages));
    await pause(2); }};
const sent=count=>until(()=>messages.length>=count);
const emit=(type,fields={})=>callbacks[type]({type,...fields},ctx);
const secret={toolName:'bash', input:{command:'private command'}, reason:'private reason',
  prompt:{full:'private prompt',compact:'private prompt'}, answerable:true};
const request=(id,extra={})=>emit('tool_approval_requested',
  {...secret, approvalId:id, toolCallId:'shared', sessionId:sid, ...extra});
const resolve_=(id,extra={})=>emit('tool_approval_resolved',
  {...secret, approvalId:id, toolCallId:'shared', sessionId:sid, approved:true, by:'local', ...extra});
const start=(id,toolName='ask')=>emit('tool_execution_start',
  {toolCallId:id, toolName, args:{html:'<form>private question</form>'}});
const end=(id,toolName='ask')=>emit('tool_execution_end',
  {toolCallId:id, toolName, result:{content:'private answer'}, isError:false});
"""


@unittest.skipUnless(shutil.which("node"), "node not available")
class OmpExtensionTest(unittest.TestCase):
    def run_adapter(self, action: str) -> list[dict[str, Any]]:
        with tempfile.TemporaryDirectory() as directory:
            code = (
                HARNESS_JS
                + action
                + """
await pause(100);
console.log(JSON.stringify(messages));
server.closeAllConnections(); await new Promise(resolve=>server.close(resolve));
"""
            )
            result = subprocess.run(
                [
                    str(shutil.which("node")),
                    "--input-type=module",
                    "-e",
                    code,
                    str(SKILL_DIR / "omp_extension.js"),
                ],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
                env={**os.environ, "COMPASS_HOME": directory},
            )
            self.assertEqual(0, result.returncode, result.stderr)
            return json.loads(result.stdout)  # type: ignore[no-any-return]

    def edges(self, action: str) -> list[tuple[str, str]]:
        return [
            (item["body"]["session_id"], item["body"]["event"]) for item in self.run_adapter(action)
        ]

    def test_an_approval_and_an_ask_each_report_a_wait_without_native_content(self) -> None:
        messages = self.run_adapter("""
if(request('a') !== undefined) throw Error('approval handler returned a value');
await sent(1); resolve_('a'); await sent(2);
if(start('q') !== undefined) throw Error('tool handler returned a value');
await sent(3); end('q'); await sent(4);
""")
        self.assertEqual(
            [REQUESTED, RESOLVED, REQUESTED, RESOLVED], [item["body"]["event"] for item in messages]
        )
        for index, item in enumerate(messages, start=1):
            self.assertEqual("/api/events/omp", item["path"])
            self.assertEqual("a" * 64, item["token"])
            body = item["body"]
            self.assertEqual(
                {"v", "event", "session_id", "timestamp", "source_instance_id", "source_sequence"},
                set(body),
            )
            self.assertEqual(index, body["source_sequence"])
            self.assertNotIn("private", json.dumps(item))
            parsed = events.parse(
                "omp",
                body,
                arrival_seq=index,
                config=support.make_config(),
                now=support.SERVER_STARTED,
            )
            assert isinstance(parsed, events.Event)
            self.assertEqual(SESSION, parsed.sid)

    def test_overlapping_waits_end_only_with_the_last_one(self) -> None:
        # Both approvals reuse one tool call id: only `approvalId` tells them apart.
        edges = self.edges("""
request('a'); await sent(1);
request('b'); start('q');
resolve_('a'); resolve_('b'); await pause(50);
if(messages.length !== 1) throw Error('the wait ended while the form was open');
end('q'); await sent(2);
""")
        self.assertEqual([(SESSION, REQUESTED), (SESSION, RESOLVED)], edges)

    def test_an_ask_waits_only_once_earlier_calls_of_its_batch_have_ended(self) -> None:
        edges = self.edges("""
start('b','bash'); start('q'); start('r','read'); await pause(50);
if(messages.length !== 0) throw Error('reported a form that is not open yet');
end('b','bash'); await sent(1);
end('r','read'); end('q'); await sent(2);
""")
        self.assertEqual([(SESSION, REQUESTED), (SESSION, RESOLVED)], edges)

    def test_two_asks_of_one_batch_are_one_continuous_wait(self) -> None:
        edges = self.edges("""
start('q1'); start('q2'); await sent(1);
end('q1'); await pause(50);
if(messages.length !== 1) throw Error('the wait broke between two forms');
end('q2'); await sent(2);
""")
        self.assertEqual([(SESSION, REQUESTED), (SESSION, RESOLVED)], edges)

    def test_other_tools_never_report_a_wait(self) -> None:
        self.assertEqual([], self.edges("start('b','bash'); end('b','bash');"))

    def test_only_a_persisted_main_session_with_a_reachable_prompt_reports(self) -> None:
        self.assertEqual(
            [],
            self.edges("""
const both=()=>{ request('a'); start('q'); end('q'); resolve_('a'); };
ctx.agent={kind:'sub'}; both();
delete ctx.agent; both();
ctx.agent={kind:'main'};
file=undefined; both(); file='/private/session.jsonl';
for(const id of ['', '../../private', '-'.repeat(36), null]) { sid=id; both(); }
sid='abcdef12-3456-7890-abcd-ef1234567890';
for(const mode of ['print','json']) { ctx.hasUI=false; ctx.mode=mode; both(); }
ctx.hasUI=true; ctx.mode='tui';
request(undefined); resolve_(undefined);
ctx.sessionManager.getSessionId=()=>{throw Error('stale context');}; both();
"""),
        )

    def test_an_acp_approval_reports_although_the_runner_has_no_ui(self) -> None:
        edges = self.edges("""
ctx.hasUI=false; ctx.mode='rpc';
request('a',{answerable:false}); await sent(1); resolve_('a'); await sent(2);
""")
        self.assertEqual([(SESSION, REQUESTED), (SESSION, RESOLVED)], edges)

    def test_leaving_a_session_ends_its_wait_and_not_the_next_ones(self) -> None:
        for name in ("session_switch", "session_branch"):
            with self.subTest(name):
                edges = self.edges(f"""
request('a'); await sent(1);
sid=other; emit('{name}'); await sent(2);
request('b'); await sent(3);
resolve_('a'); emit('{name}'); await pause(50);
if(messages.length !== 3) throw Error('a late or repeated event moved the new wait');
resolve_('b'); await sent(4);
""")
                self.assertEqual(
                    [
                        (SESSION, REQUESTED),
                        (SESSION, RESOLVED),
                        (OTHER, REQUESTED),
                        (OTHER, RESOLVED),
                    ],
                    edges,
                )

    def test_a_finished_loop_drops_a_lost_ask_but_keeps_an_approval(self) -> None:
        edges = self.edges("""
start('lost'); await sent(1);
emit('agent_end',{messages:[],willContinue:true}); await pause(30);
if(messages.length !== 1) throw Error('a paused loop ended the wait');
emit('agent_end',{messages:[]}); await sent(2);
start('b','bash'); emit('agent_end',{messages:[]});
start('q'); await sent(3); end('q'); await sent(4);
request('a'); await sent(5); emit('agent_end',{messages:[]}); await pause(50);
if(messages.length !== 5) throw Error('an open approval was dropped');
""")
        self.assertEqual(
            [REQUESTED, RESOLVED, REQUESTED, RESOLVED, REQUESTED], [e for _, e in edges]
        )

    def test_shutdown_delivers_the_end_before_its_handler_settles(self) -> None:
        edges = self.edges("""
request('a'); start('q'); await sent(1);
await emit('session_shutdown',{reason:'shutdown'});
if(messages.length !== 2) throw Error('shutdown returned before delivery');
await emit('session_shutdown',{reason:'shutdown'});
""")
        self.assertEqual([(SESSION, REQUESTED), (SESSION, RESOLVED)], edges)

    def test_shutdown_stays_inside_omps_two_second_budget_when_the_board_hangs(self) -> None:
        edges = self.edges("""
hold=true; request('a'); await sent(1);
const began=Date.now(); await emit('session_shutdown',{reason:'shutdown'});
if(Date.now()-began > 1900) throw Error('shutdown outlived its budget');
""")
        self.assertEqual([(SESSION, REQUESTED), (SESSION, RESOLVED)], edges)

    def test_a_reopened_wait_supersedes_a_queued_end(self) -> None:
        messages = self.run_adapter("""
hold=true; request('a'); await sent(1);
resolve_('a'); request('b'); hold=false; held[0](); await sent(2);
""")
        self.assertEqual([REQUESTED, REQUESTED], [item["body"]["event"] for item in messages])
        self.assertEqual([1, 3], [item["body"]["source_sequence"] for item in messages])

    def test_another_harness_capability_or_no_state_file_sends_nothing(self) -> None:
        self.assertEqual(
            [],
            self.edges("""
const {unlink}=await import('node:fs/promises');
await writeFile(state,JSON.stringify({capabilities:{pi:'a'.repeat(64)}}));
request('a'); await pause(40); resolve_('a'); await pause(40);
await unlink(state); request('b'); await pause(40);
"""),
        )


class OmpPublicationTest(support.RuntimeTestCase):
    def test_a_wait_is_published_and_block_state_is_known_only_after_an_event(self) -> None:
        app = support.build_app()
        now = support.SERVER_STARTED
        app.overlays = coordinator = observation.Observation(app, clock=lambda: now)

        def published() -> dict[str, Any]:
            row = sessions.base_session("omp", SESSION, "controlled")
            app._apply_overlays([row], now=now)
            return row

        self.assertIn("block state", published()["source_gaps"])
        for name, state in ((REQUESTED, "needs_input"), (RESOLVED, "working")):
            with self.subTest(name):
                outcome = coordinator.submit("omp", {"v": 1, "event": name, "session_id": SESSION})
                self.assertEqual("accepted", outcome)
                row = published()
                self.assertEqual(state, row["state"])
                self.assertNotIn("block state", row["source_gaps"])
                if state == "needs_input":
                    self.assertIn("Waiting for input", row["state_detail"])
