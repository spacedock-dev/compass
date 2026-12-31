# Design: what language an adapter may be written in, and what admits it

Owner for the question "the harness has no Python hook, so how does its adapter reach the event
lane?". The module map, including which file owns the envelope and which owns identity
normalization, belongs to [design-runtime-architecture.md](design-runtime-architecture.md); the
gate's precedence rules and its evidence ranking belong to
[design-needs-input.md](design-needs-input.md). This document owns the packaging call: which
languages ship, where their files live, and which checks have to grow to see them.

It exists because the answer was unwritten while two gate builds were reading as ready to start,
which is the second time this project has queued work behind a policy nobody had recorded.

Each decision keeps a stable `A-N` anchor. Grep the identifier across `*.py`, `*.toml` and `*.md`
before renumbering anything.

---

## The problem these decisions answer

Compass's event lane was built for harnesses whose hooks are hook-shaped, which `event_hook.py`
defines in its own header as a fresh process per event, one JSON payload on stdin, and a
`hook_event_name` naming what happened. Claude Code, Codex and Gemini CLI all are. Antigravity is
not, and it already has its own adapter for that reason.

OpenCode, Pi and OMP use callbacks inside the host process. Their shipped JavaScript adapters implement
the decision below; the historical validator gaps are now covered by executed native callbacks.

## A-1: first-class JavaScript ships outside `compass_runtime/web/`

Decided 2026-09-07 by the owner, under DEC-11's sibling decision (Linear DRC-4428).

An adapter may be written in JavaScript and bundled outside `compass_runtime/web/`, which held all
non-Python runtime code when this decision was made. The four checks in A-3 now cover the shipped adapters.

**Rejected: a thin shim that spawns the Python entry point.** The alternative was a small
JavaScript file under the harness's own plugin directory that filters the harness bus and runs
`python3 event_hook.py <harness>` per event. It is genuinely cheaper in one dimension and worth
recording properly, because it will look attractive again:

- it satisfies `event_hook.py`'s hook-shaped contract literally, so the envelope, the capability
  handling and the vocabulary validation are all reused unchanged;
- it touches none of the four validator surfaces, because the only file that ships is one the
  harness loads and Compass never validates;
- the `EVENTS_BY_HARNESS` entry stays honest, so the gate-coverage oracle passes without being
  edited.

Its cost is a process spawn per event. For a permission dialog that is once per gate and once per
answer, which is nothing. The owner chose the first-class route anyway, so the shim is recorded here
as a road not taken rather than as a fallback: re-proposing it means reopening A-1, not
reinterpreting it.

**What must not be done either way** is the third option that was on the table: adding an
`EVENTS_BY_HARNESS` entry for a harness that never invokes `event_hook.py`. That satisfies the
oracle in A-2 while making its guarantee false, which is worse than the hand-set boolean the oracle
replaced. The oracle exists because a hand-set boolean beside a hand-written literal once pinned a
bug green.

## A-2: the test oracle and the server's admission gate are different tables

This is the correction that reframed the decision, and it is the most useful fact in this file.

`tests/test_harness_registry.py` derives gate coverage from two routes: a collector that names
`needs_input` in its own module, or an adapter mapping `input_requested`. Declaring
`reports_needs_input=True` for a harness with neither turns the suite red. When this was written the
adapter route read `EVENTS_BY_HARNESS` and nothing else.

But the **server** admits on neither. `events.py` refuses any harness absent from
`IDENTITY_NORMALIZERS`, and states the policy in place: one normalizer per harness whose adapter has
shipped, because the design requires the identity mapping to be established per harness before its
adapter ships. `EVENTS_BY_HARNESS` holds Claude, Codex and Gemini. `IDENTITY_NORMALIZERS` also admits
Antigravity, OpenCode, Pi and OMP; their adapters do not invoke the shared command hook.

An adapter for an unregistered harness is refused regardless of its language or oracle coverage. **Every new adapter
therefore requires a Python edit to
`events.py`**, which the original "non-Python adapter" framing obscured entirely. Measured: adding
`reports_needs_input=True` for a harness with no route fails three tests, not one, and the third is
a prose count in a docstring.

That the coverage oracle checked a different table from the one the server admits on was a defect in
its own right, tracked as Linear DRC-4440 and **fixed**. The direction that mattered is the opposite
of the one first written here, and the correction is worth keeping because the wrong one reads
plausibly: it described the oracle reporting a harness as covered while the server refused it, which
needs a harness inside `EVENTS_BY_HARNESS` and absent from `IDENTITY_NORMALIZERS`. No such harness
exists, and reaching that state means adding an `EVENTS_BY_HARNESS` row for a harness that never
invokes `event_hook.py`, which is exactly what A-1 forbids above.

The reachable direction runs the other way. Antigravity is *admitted* by the server and ships two
adapters outside `EVENTS_BY_HARNESS` (`agy_hook.py`, `statusline_hook.py`), so a truthful
`input_requested` mapping in either was refused by the **oracle** while the server would have
accepted the envelope. Measured by mutation: a truthful `"tool_use": "input_requested"` row in
`statusline_hook.AGENT_STATES` plus `reports_needs_input=True` on the Antigravity spec turned three
assertions red, one of them the derived oracle whose whole job is to *demand* the flag. With the fix
in place the same mutation leaves two red, and they are the right two: the hand-written literal set,
and the prose count in `HarnessSpec`'s docstring, which drops from "Six of the ten" to five. A real
Antigravity gate build moves both by hand, and that is what they are for.

The oracle now reads adapter source across both shapes (`EVENTS_BY_HARNESS` for the hook-shaped
adapters, a module-level `HARNESS` plus its own map for the one-harness adapters) and intersects
the result with `IDENTITY_NORMALIZERS`, which is authoritative for admission. So it now covers the
unreachable direction as well, and neither table stands alone. For JavaScript, the existing
validator executes each native callback against a recording loopback
server. The registry oracle intersects those observed gate routes with server admission. Local
runs without Node skip explicitly; the required JavaScript lint job requires and exercises Node.

## A-3: four checks are blind to a non-Python adapter, and each is blind differently

These were four separate gaps. Each now has an independent check:

1. **Runtime inventory:** `COMPASS_RUNTIME_FILES` names both JavaScript files explicitly; discovery
   parity includes top-level `.js` alongside `.py`, and installed-copy checks reject a missing file.
2. **Syntax:** each adapter is imported as an ES module under Node, outside the web bundle, by the
   `validate_plugins.py` probes and by `test_opencode_plugin` and `test_pi_extension`; a syntax error fails there.
3. **Vocabulary:** `validate_plugins.py` invokes the actual OpenCode passive event callback and Pi's
   native `ui_prompt_start` / `ui_prompt_end` handlers. It checks their registrations and emitted
   gate pair; wrong native names and a removed gate mapping fail.
4. **Harness route:** the recording loopback server captures the actual request path and compares it
   against an independent filename-to-harness contract. A correct mapping sent to the wrong harness
   fails. The coverage oracle separately intersects that emitted route with server admission.

The probes are explicit for these two host APIs. They are verification code in existing validators,
not a new adapter framework or a third transport API for the shipped files to implement.

## A-4: `EVENTS_BY_HARNESS` is a multi-file edit

`event_hook.py` ships three times: in the shared plugin root (`compass/skills/compass/event_hook.py`),
in the Gemini extension root (`compass-gemini/hooks/event_hook.py`), and in the Droid plugin root
(`compass-droid/hooks/event_hook.py`). `notify_hook.py` ships twice (in `compass/skills/compass/notify_hook.py`
and `compass-droid/hooks/notify_hook.py`). All copies are byte-identical by validator rule. Editing one
without syncing the others is a red build. Recorded here because the table reads like a single constant
and the other copies are in directories nothing else about the event lane touches.

## A-5: Droid ships in a dedicated root, not an environment discriminator

Decided 2026-09-15 under DRC-4574 (Linear DRC-4208).

Droid loads plugin hooks from `<root>/hooks/hooks.json` and parses `.claude-plugin/plugin.json`
by default. When Compass's Claude plugin was installed in a project used by Droid, Droid loaded
the Claude hooks and executed every hook command with the literal argument `claude`. This sent
Droid lifecycle events to `/api/events/claude`, where they matched no Claude session row and were
silently dropped, while `/api/events/droid` refused events because `IDENTITY_NORMALIZERS` had no
`droid` entry.

**Rejected: deriving harness identity from plugin-root environment variables.**
An alternative was to check whether a Droid plugin-root environment variable was present in
`event_hook.py` and override `argv` accordingly. Measured in real Droid 0.202.0 captures: both
`DROID_PLUGIN_ROOT` and Claude project variables were present simultaneously with unexpanded
sentinel values in noninteractive executions, meaning presence alone is not a truthful discriminator
of which harness spawned the process. Environment inheritance and dual registrations make variable
presence unsafe.

**The chosen shape: dedicated `compass-droid/` plugin root.**
Like Gemini CLI (`compass-gemini/`), Droid ships its own dedicated root with `.factory-plugin/plugin.json`,
its own `hooks/hooks.json` mapping only the measured `SessionStart` and `SessionEnd` events to
`event_hook.py` with the literal harness argument `droid`, and byte-identical copies of `event_hook.py`
and `notify_hook.py`. The repository's `.factory-plugin/marketplace.json` points to `./compass-droid`.
Droid 1.33.0 refused a direct folder install. Adding local copies named `compass` and `renamed`
gave those folder names as marketplace IDs. Both displayed `compass-droid` and installed identical
Droid hooks. See [Install or migrate Droid hooks](how-to/07-droid-hooks.md).

`events.py` registers `"droid": _whole_uuid_sid` in `IDENTITY_NORMALIZERS`, preserving the measured
full 36-character UUID identity without truncation. `collectors/droid.py` handles both the header
`session_start` ID and the filename fallback; the whole UUID matches both. Notification and permission
events are not mapped because Droid has no measured permission capture in this build; gate coverage
remains false (`reports_needs_input=False`).

---

## What this file does not decide

Whether any particular harness gets an adapter, and what its events are called. That is per-harness
build work with its own capture evidence, and it belongs to the issue for that harness. A-1 permits
JavaScript; each shipped mapping still needs its own measured native identity and wait.
