// OMP main-session waits: tool approvals and the built-in ask form, read from the
// documented extension events. Passive: it returns nothing to OMP, answers no prompt,
// and forwards no tool name, input, reason or answer.
import {randomUUID} from "node:crypto";
import {constants} from "node:fs";
import {open} from "node:fs/promises";
import {request} from "node:http";
import {homedir} from "node:os";
import {join} from "node:path";

const HARNESS = "omp";
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const DEADLINE_MS = 500;
const MAX_PENDING = 32;
const isId = value => typeof value === "string" && value.length > 0;

function default_home() {
  return join(homedir(), ".compass");
}

function state_home() {
  const override = process.env.COMPASS_HOME;
  return override?.trim() ? override : default_home();
}

async function capability(port) {
  const root = state_home();
  const stateFile = join(root, `compass-${port}.json`);
  let file;
  try {
    // Nonblocking open plus a regular-file check rejects a FIFO masquerading as
    // state; a bounded read also contains concurrent growth after stat.
    file = await open(stateFile,
      constants.O_RDONLY | (constants.O_NONBLOCK || 0) | (constants.O_NOFOLLOW || 0));
    const stat = await file.stat();
    if(!stat.isFile() || stat.size > 65536) return null;
    const buffer = Buffer.alloc(65537);
    const {bytesRead} = await file.read(buffer, 0, buffer.length, 0);
    if(bytesRead > 65536) return null;
    const state = JSON.parse(buffer.subarray(0, bytesRead).toString());
    const token = state?.capabilities?.[HARNESS];
    return typeof token === "string" && /^[A-Za-z0-9_-]{1,256}$/.test(token) ? token : null;
  } catch {
    return null;
  } finally {
    if(file) await file.close().catch(() => {});
  }
}

function post(port, token, event) {
  return new Promise(resolve => {
    let timer;
    const finish = () => { clearTimeout(timer); resolve(); };
    const body = JSON.stringify(event);
    const req = request({
      hostname: "127.0.0.1", port, path: `/api/events/${HARNESS}`, method: "POST",
      agent: false,
      headers: {"Content-Type": "application/json", "Content-Length": Buffer.byteLength(body),
        "X-Compass-Capability": token},
    }, res => {
      // No redirects, retries or response-body buffering; capability rotates on
      // restart and a failed one-shot report is not rehydrated into a new run.
      res.destroy();
      finish();
    });
    timer = setTimeout(() => { req.destroy(); finish(); }, DEADLINE_MS);
    req.on("error", finish);
    req.end(body);
  });
}

// The session a wait belongs to, or null when this is not a persisted main session.
// Subagents get their own binding of this factory; their prompts are not this
// session's. An OMP without `ctx.agent` cannot tell the two apart, so it reports nothing.
function mainSession(ctx) {
  if(ctx?.agent?.kind !== "main" || !isId(ctx.sessionManager.getSessionFile())) return null;
  const sid = ctx.sessionManager.getSessionId();
  return typeof sid === "string" && UUID.test(sid) ? sid : null;
}

export default function compass(pi) {
  let rawPort = process.env.COMPASS_PORT;
  rawPort ??= "4553";
  if(!/^\d{1,5}$/.test(rawPort)) return;
  const port = Number(rawPort);
  if(port < 1 || port > 65535) return;
  const instance = randomUUID();
  let sequence = 0;
  let draining = null;
  const pending = [];

  const running = new Set(); // tool calls between execution start and end
  const asks = new Map(); // ask call id -> {sid, earlier: calls its form still waits behind}
  const waits = new Map(); // open prompt -> the session that opened it
  const blocked = new Set(); // sessions last reported as waiting

  async function drain() {
    try {
      while(pending.length) {
        const event = pending.shift();
        const token = await capability(port);
        if(token) await post(port, token, event);
      }
    } catch {
      // Reporting failure cannot reject OMP's awaited extension callback.
      pending.length = 0;
    } finally {
      draining = null;
    }
  }

  function report(sid, name) {
    // One in-flight report, at most one queued state per session: a superseded
    // state is dropped, so a quick close and reopen cannot clear the later wait.
    const prior = pending.findIndex(item => item.session_id === sid);
    if(prior >= 0) pending.splice(prior, 1);
    if(pending.length >= MAX_PENDING) pending.shift();
    pending.push({v: 1, event: name, session_id: sid,
      timestamp: new Date().toISOString(), source_instance_id: instance,
      source_sequence: ++sequence});
    draining ??= drain();
  }

  // Report edges only: the first open prompt starts the wait, the last one ends it.
  function settle() {
    for(const [id, ask] of asks) if(ask.earlier.size === 0) waits.set(`ask:${id}`, ask.sid);
    const open = new Set(waits.values());
    for(const sid of [...blocked]) {
      if(!open.has(sid)) { blocked.delete(sid); report(sid, "input_resolved"); }
    }
    for(const sid of open) {
      if(!blocked.has(sid)) { blocked.add(sid); report(sid, "input_requested"); }
    }
  }

  function closeAsk(id) {
    asks.delete(id);
    waits.delete(`ask:${id}`);
  }

  function on(name, observe) {
    pi.on(name, (event, ctx) => {
      try {
        observe(event, ctx);
        settle();
      } catch {
        // A stale extension context is an unavailable observation, not a tool error.
      }
    });
  }

  on("tool_approval_requested", (event, ctx) => {
    // Print and JSON runs refuse the call at once; ACP reports mode "rpc" and its
    // client shows the dialog even when the runner itself has no UI.
    if(!isId(event.approvalId) || (!ctx.hasUI && ctx.mode !== "rpc")) return;
    const sid = mainSession(ctx);
    if(sid) waits.set(`approval:${event.approvalId}`, sid);
  });
  on("tool_approval_resolved", event => { waits.delete(`approval:${event.approvalId}`); });

  on("tool_execution_start", (event, ctx) => {
    if(!isId(event.toolCallId)) return;
    if(event.toolName === "ask" && ctx.hasUI) {
      const sid = mainSession(ctx);
      // `ask` starts with its batch but opens its form only after every earlier
      // call has ended. Starts arrive in batch order, so those are the running ones.
      if(sid) asks.set(event.toolCallId, {sid, earlier: new Set(running)});
    }
    running.add(event.toolCallId);
  });
  on("tool_execution_end", event => {
    running.delete(event.toolCallId);
    closeAsk(event.toolCallId);
    for(const ask of asks.values()) ask.earlier.delete(event.toolCallId);
  });
  on("agent_end", event => {
    // OMP can suspend an extension mid-call, so an end may never arrive. No tool call
    // outlives its loop; an approval can (a background job's), so approvals stay.
    if(event.willContinue) return;
    running.clear();
    for(const id of [...asks.keys()]) closeAsk(id);
  });

  // A new, resumed, forked or branched session id: prompts of the previous one are gone.
  function leavePrevious(_event, ctx) {
    const sid = ctx.sessionManager.getSessionId();
    for(const [id, ask] of [...asks]) if(ask.sid !== sid) closeAsk(id);
    for(const [key, owner] of [...waits]) if(owner !== sid) waits.delete(key);
  }
  on("session_switch", leavePrevious);
  on("session_branch", leavePrevious);

  // The process may exit next. OMP waits up to two seconds for this handler, so it is
  // the one that returns the pending delivery; each report is held to DEADLINE_MS.
  pi.on("session_shutdown", () => {
    running.clear();
    asks.clear();
    waits.clear();
    settle();
    return draining ?? undefined;
  });
}
