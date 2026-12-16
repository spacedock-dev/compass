# Security: reaching a session and the operator

This page is part of Compass's [security policy](../../SECURITY.md). It holds the sections on
reaching a session and the operator: the focus command, off-machine nudges, the ask lane and
hand-off requests. They moved here whole from SECURITY.md, which keeps the invariants, the accepted
exposures, the summary of what launches and what sends, and how to report a vulnerability.

## Reaching a session's terminal (the focus command)

One feature asks the operating system to put a window in front of the operator. Compass already
knows where each session runs; when the reader clicks through to a session that is waiting on them,
the server runs one bounded command that raises that session's terminal, so the hunt across tabs
ends in one move.

### What runs, exactly

The command is a literal argv per named case, or there is no focus. A session matching no named case
is not focused, and the reader is told that rather than shown a control that does nothing.

Each argv is constant except for its target fields, and every one of those is substituted into a
fixed position rather than concatenated. No shell, no interpolation, and nothing from a request body
reaches any position. The tmux case carries three such fields, not one, and the grammars section
below states each one separately. Every command runs with stdin closed and under a timeout. A
failure is reported to the reader as a focus that did not happen, and never retried.

No working directory is set. The command does not run inside the user's repository, which is what
keeps Scope's repository-execution sentence meaningful rather than sidestepped.

### The named cases, and why the list is this short

Two arrangements are candidates today, because identification was measured for exactly two: a
session in a bare macOS Terminal.app tab, and a session in a tmux pane. The identifier differs by
harness even within one arrangement. A Codex hook keeps the controlling terminal and reads it
directly; a Claude hook does not, because its stdin is the payload pipe, so the device has to be
read one level up off the harness process. In a pane neither works and tmux's own client device is
what finds the window.

**One arrangement is now a named case and the other is not, and the difference is what was run.**
The socket-raise capture recorded that `switch-client` on a named socket moved the client it
was told to, with a negative control that held still recorded first. So the tmux socket case is
named, and it is what ships. The Apple Event case is not. The probe ran its arms and the one that
decides it, a daemon whose launching window has been quit, came back inconclusive: it moved a tab
but its two responsible-identity fields were null, so the record cannot say who issued the raise.
Until that is answered no Apple Event case may be named, and the paragraph below is why the bar is
set there.

This is the part most easily read too generously.
**The identification capture measured which identifier finds a terminal. It did not raise one.**
The capture says so in its own words: the lookup counts a tab and never activates one. So a raise command becomes a named
case only once it has been run and recorded, one case per platform, per multiplexer and per harness
where they differ, the way Usage quota reads requires a vendor's endpoint to be named before it
ships. A section listing commands nobody has run would repeat the failure of documenting bounds the
code will not accept.

**A tmux raise is two commands in two mechanisms, and the section admits that rather than hiding it.**
Selecting the pane is socket IPC to the tmux server; bringing the window that hosts the client to
the front is an Apple Event to the emulator. They fail independently, and the first is worth shipping
without the second: a selected pane in a client the operator then switches to by hand is the whole
value on a machine where the terminal is already visible. What the section forbids is reporting the
second as done when only the first ran.

**The two mechanisms carry very different permission costs, and the difference is measured.** The
socket path needs no operating-system permission at all. The Apple Event path is checked against the
Automation privacy permission, which macOS attributes to the *responsible* process rather than the
caller. Measured on the running daemon: after a double fork, a `setsid`, and three days re-parented
to `launchd`, its responsible process is still the Terminal window that launched it. So the sixteen
successful `osascript` calls recorded in the identification capture are that application automating
itself while its launcher is alive, which is an exemption rather than a grant.

The launcher outliving the daemon is not the shipping case; the daemon exists to outlive it. What
happens then is unmeasured, and the failure it risks is silent: an unbundled, ad-hoc-signed
interpreter carries no usage description, so a refused Apple Event returns an error the operator
never sees and cannot grant from the Automation pane. **No Apple Event case may be named until that
arm has been run**, and the socket case is not blocked behind it.

Linux and Windows are unmeasured, and the capture records them that way. Earlier desk research
suggested Wayland may not permit a background process to raise a window at all, and that Windows
Terminal has no documented way to focus a tab. That is research rather than measurement and this
document does not rely on it: both are simply not named cases, and either becomes one the same way
the macOS cases do, by being run and recorded.

**Not a named case means no target is recorded there, and that is enforced where the target is
stored rather than left to the raise to discover.** The device grammar below anchors `/dev/` and
admits no separator after it, so it refuses `/dev/pts/N`, which is the client device of every
terminal emulator, every ssh session and every mux-inside-mux client on Linux and the BSDs. A run
that recorded targets there would publish a focusable control for the ordinary Linux case and spend
two subprocesses answering false every time it was clicked, which is precisely what "A session
matching no named case is not focused, and the reader is told that rather than shown a control that
does nothing" forbids. So recording is gated on the platform the case was measured on, and
`focusable` is false on every other one. iTerm2 is unmeasured for the plainest reason, that it
is not installed on the machine that took the capture.

### The target, and what makes it safe to pass

The target is a **record shaped by its named case, not a single string**, and each field carries its
own grammar. The first draft of this document required every target to match
`^[A-Za-z0-9._-]{1,128}$`, the grammar `GET /api/observe` applies to a harness key and a session id.
That was wrong in a way that mattered: a tmux pane id is `%3`, and `%` is not in that class. The one
case needing no operating-system permission could not have shipped under it, and re-adding the `%`
in the argv builder is exactly the concatenation the previous section forbids.

So the grammars are per field, and each is as narrow as its field allows:

| Field | Grammar | Refused examples |
| -- | -- | -- |
| tmux pane id | `^%[0-9]{1,9}$` | `%3; rm -rf`, `-%3`, `%`, `%3 %4` |
| tmux socket name | `^[A-Za-z0-9_][A-Za-z0-9._-]{0,63}$`, passed as `-L`, a name and never a path | `-L`, `../x`, `/tmp/s`, `.hidden`, an empty string |
| controlling terminal device | `^/dev/[A-Za-z0-9][A-Za-z0-9._-]{0,119}$` | `--dangerously-skip-permissions`, `; rm -rf ~`, `../../etc/passwd`, `/dev/..` |
| tmux server pid | `^[0-9]{1,10}$`, compared and never passed as an argument | `-84321`, `84321;x`, `84321,0`, an empty string |

Every field is substituted into a fixed argv position and never concatenated, and a field failing
its grammar is not a raise.

**Each grammar refuses a leading dash in its own first character class rather than in a sentence
beside it, and that wording is the lesson of a reproduced command-injection defect.** An earlier
version shipped
`^[A-Za-z0-9._-]{1,64}$`, whose class contains a dash with nothing anchoring position 0, and review
reproduced a poisoned transcript filename turning a copied command into one that disables a
harness's permission checks. The first draft of this table repeated the same shape twice, and it was
caught only by running the patterns against the values the table claimed they refused. A raise puts
that class of value in an argv position rather than on a clipboard, so a prose promise that the
grammar does not keep is worse here than nowhere.

The device grammar anchors the literal `/dev/` prefix rather than allowing a path and checking it
afterwards, so traversal is refused by the shape rather than by a later resolve: no member of the
class after the prefix is a separator, and a leading dot is refused, which is what excludes
`/dev/..`.

Where a platform path builds a script rather than an argv, the field passes through the same
escaping the native notifier applies, and its grammar still runs first. **That is an escaping
precedent and not a permission one, and the difference decides what may be claimed.**
`notifications.notify_mac` runs `display notification`, a StandardAdditions command with no
`tell application` block, so it is never checked against the Automation privacy permission. A macOS
focus case would be the **first** Automation-checked call in this codebase, not the second, and
nothing about the notifier working says a raise will.

The record is derived from a session Compass observed, and reaches the runtime through an
authenticated event rather than through the focus request. That is the honest statement, and it is
narrower than the first draft's "never taken from a request body": on the only measured path the
identity arrives in a hook POST to `/api/events/<harness>`, which is a request body, from a process
Compass does not control. What bounds it is the capability on that route, which holds a forger to
the same operating-system user. The focus request itself names a session and never a target.

### The lookup is done at raise time, and an ambiguous answer is not a raise

Two measured facts make this a bound rather than an implementation note.

The device is not known to hold still. The identification capture's verdict field is named
`identifier_shape_held_still` and claims exactly that: two devices mask to the same shape, so the capture establishes that the
readings agree and deliberately leaves unmade the claim that the device itself stayed put. The case
where it demonstrably moves is tmux, where detaching and reattaching from another tab moves the
client device inside one session. So a target is resolved at the moment of the raise and never
cached across a session's life.

A device does not identify one window. macOS recycles the device, and the capture caught it: in one
arm three Terminal tabs matched a single device with one of them busy, because finished tabs still
held a device macOS had handed out again. A lookup returning more than one live candidate is
ambiguous, and an ambiguous lookup does not raise. Picking one would be the same failure as the
naive readings below, arrived at from the other direction.

A session with more than one attached client is refused. This is the third decline rule and the one
no lookup prevents: a target can be correctly resolved, unambiguous, and the only live candidate,
and raising it still takes the view away from every other client attached to that session. On a real
machine that is another person, or another agent. The rule is therefore about who else is watching
rather than about whether the target was found, which is why it sits beside the ambiguity bound and
not inside it.

Refusing is the operator's ruling of 2026-09-06, taken over the alternative of raising anyway and
disclosing it on the control. The reasoning recorded with it: a reader often cannot know who else is
attached, and a disclosure they clicked past is not consent from the person whose view moved. The
cost is that the shared-session case is not served at all, and the section says so rather than
leaving a reader to discover it.

**The rule is decided on one command and enforced by the next, and the gap between them is named
rather than narrowed.** `list-clients` answers, the count is decided, and `switch-client` is spawned
about six milliseconds later: measured at a 6.1 ms median and a 7.4 ms maximum over ten runs, that
being server-side client spawn rather than the 0.05 ms of Python between them. A client attaching
inside that window is raised anyway. tmux offers no conditional switch, and closing the gap would
mean a fourth command (a server-side `if-shell -F '#{session_attached}'`), which the "a command
other than one of the named cases" clause forbids outright. So the bound is stated the way the
`core.fsmonitor` hazard and the Apple Event arm each are, and the violation clause below measures
what the lookup reported rather than a state of the world this feature cannot hold still. The worst
outcome in that window is another attached client's view moving; nothing is escalated, disclosed or
written.

### What is never done

Nothing is typed into a terminal. No keystroke, no text, no newline, by any path. The ask lane's
direction invariant is unchanged by this feature, and any implementation reaching for `send-keys`
contradicts it outright.

No harness store is written. No file inside the user's repository is read or written. No native
permission prompt is answered, and no agent session's state is altered: the conversation is
untouched, no turn is started or stopped, and nothing is typed.

**What a socket raise does change is the multiplexer session, and an earlier draft of this document
denied it.** It read "the window moves, the session does not", which is false of the only mechanism
this feature ships. `tmux switch-client` resolves the pane to its window and moves the tmux
session's current window; every client attached to that session displays the change. The socket-raise
capture measured it in both positive arms, and reproduced it outside them by steering one client and
watching the other follow. The sentence is corrected rather than softened, because the bound below
rests on the mechanism being described accurately.

The raise reads nothing back: its standard output is discarded unread, so no pane content, no window
title and no pathname enters Compass.

**The two lookups that precede it do read, and saying so is the point.** The shared-session rule and
the ambiguity rule cannot be enforced without asking tmux which session a pane belongs to and which
clients are attached to it, so a section forbidding all reading would forbid its own bounds. What
those two commands return is bounded, held to the same grammars as any other field before it reaches
an argv position, used only to build the next command, and then dropped: none of it is stored,
published, logged or echoed to the reader. An earlier draft of this section said output was discarded
rather than parsed without qualification, which was false of the mechanism the same document
mandates.

### What the named case runs

The tmux socket case is three commands on the socket the session reported, in this order, or there is
no focus:

    tmux -L <socket> display-message -p -t <pane> '#{pid} #{session_name}'
    tmux -L <socket> list-clients -t <session> -F '#{client_tty}'
    tmux -L <socket> switch-client -c <client tty> -t <pane>

`tmux` there is the program a PATH element that is a full path holds, started by that path. When
no such element holds one, nothing runs and the button reports that no terminal was raised.

The first names the session and the server, and an earlier draft claimed less carefully that it
"proves the pane still exists". It proves that *a* pane with that id exists in whatever server holds
that socket name now, which is not the same pane. **A pane id is an ordinal on one tmux server, not
a name.** Kill the server, start another on the same socket name, and `%3` is somebody else's pane
in somebody else's session: reproduced on tmux 3.7c, where the second generation re-issued `%0`
upward and a raise on the stale target moved an attached client onto an unrelated window and
reported success. That is the misdirected raise Known and accepted names, arrived at without any
lookup failing. So the pid the server reports is compared against the pid that reported the pane,
and a mismatch is a decline. It costs no extra command, and it is also what makes a socket name that
resolves on a *different* server of the same user (the hook and the daemon need not share a
`TMUX_TMPDIR`) a decline rather than a raise on that server's pane.

The second is what the two decline rules are decided on: no client attached is nobody to raise for,
and more than one is the shared session this document refuses. **It is counted by lines, not by
values.** `list-clients` prints one line per attached client, and a control-mode client (a
`tmux -C attach`, which is what another agent driving the same session looks like) reports an empty
`#{client_tty}`. A reader that dropped empty lines would count two attached clients as one and raise,
which is the shared-session case this document refuses outright. A client the device grammar cannot
name is then a separate decline, decided after the count, so such a client is refused rather than
invisible. Only the third moves anything.

### What the command can still cause

This section does not claim the command executes nothing but itself, and the reason is recorded
rather than assumed. The git probe's contract used to carry the stronger claim, that it "neither
writes there nor executes anything the repository supplies", and DEC-11 retracted it because a
reproduction falsified both halves: hashing a tracked path whose committed attributes named a filter
driver installed four hooks inside the repository and ran the driver, through a path the probe's two
flags were never written against. A third flag now closes the write; the invocation is stated as a
residual, because no flag closes it. The general lesson is the one this feature most needs. A
bounded command can still cause a program to run through a path its bounds never contemplated.

So the honest statement is narrower. A multiplexer and a window manager are programs the operator
configured, and what they do when asked to raise a window is theirs. That is the same trust already
extended by running them, and it is the `core.fsmonitor` hazard in smaller form. Naming it is what
keeps this section from inheriting an optimism that has already been shown to be wrong once.

### Who may trigger it

The operator's own action, and nothing else. The route is a POST carrying a per-run capability, so a
document navigation cannot take this path and a local process without the token cannot either.

**The capability is minted for this feature and delivered to the page, and saying so is the point.**
The first draft said the route carries "the per-run capability `POST /api/events/<harness>` uses",
and that was unsatisfiable by the caller the same sentence names: nothing under
`compass_runtime/web/` knows about tokens, the page makes two `fetch` calls and one `EventSource`
with no header among them, and the per-run tokens live only in the state file at mode `0600`. It was
also the wrong token. The per-harness capabilities are derived per harness, so the token that would
focus a Claude session is byte-identical to the one `POST /api/events/claude` accepts, which is the
power to forge that harness's lifecycle state. Handing the browser that token to raise a window
would be a strictly worse trade than the raise is worth.

So focus gets **its own consumer key**, and it is delivered by injecting it into the served document
where the page bytes are handed to the server rather than by baking it into an asset. That seam
matters: the page's bytes are verified against `react.integrity.json` at load, and a token in an
asset would break that check and make them non-deterministic. Injecting after the load leaves the
verified bytes untouched. Only a direct loopback reader with a loopback Host and no proxy headers
receives the injected page. Non-loopback readers and readers using `--allow-host` names receive
the verified page without the focus capability.

Both halves of that matter and neither is decoration. A GET would repeat a gap this repository has
already been bitten by: an attacker page that gets the browser to open a Compass URL in a tab reads
nothing back, and the "a cross-origin document cannot be read" reasoning does not cover the side
effect. On the quota fetch that side effect was a credential read. Here it would be a window
appearing on the operator's desk.

**What the capability separates, stated exactly, because the first draft claimed more than it
buys.** Loopback is not a per-user boundary, and the token rides in the served document: any other
account on the machine can `GET /` and lift it, so against that account this route stands where
`/api/dismiss` does. What the capability actually separates is a page from a document navigation and
from a local process that never fetched the board. The absence of per-user isolation is a documented
exposure of the whole server rather than something this feature introduces or repairs, and [Known and
accepted](../../SECURITY.md#known-and-accepted) says so in the same words.

A refused focus capability answers 403 with JSON reason `stale-capability`, so the page asks for
a reload only for that refusal. POST admission refusals answer 403 with `admission-refused`
and a fixed sentence about direct loopback and same-origin access, or `tunnel-port-mismatch`
with the matching-port sentence. A request that passes admission but not a loopback-only route's
own check answers `loopback-only`, described with the loopback-only routes in [Known and accepted](../../SECURITY.md#known-and-accepted). Admission runs first; neither refusal echoes supplied headers.
Older clients still receive 403, and successful focus replies keep their single boolean.

A rate ceiling and an in-flight gate, so a repeated or looped request cannot repeat the raise. The
route's check order is deliberately **not** the one `POST /api/events/<harness>` uses, and the
difference is the security property rather than an inconsistency. That route answers an unsupported
harness with a 404 before consulting the capability, because a harness name is public. **A session id
is not.** So here the capability is checked first, then the ceiling, and the session is looked up
last: to a caller without the token a live session and one that never existed are byte-identical
403s, and the route is not an oracle for which sessions the board holds. The focus route emits no
404 on any path: an unsupported session is the same 200 `{"focused": false}` as any other
unfocusable one, and the feature being off is a 503 rather than a 404 because it is a run-wide fact
that leaks nothing about any session, where a 404 would read as a build too old to have the route.

The ceiling is claimed after the body is read rather than before it. The body read is blocking, and
a peer that sent a length and then trickled its body could keep it going for up to the 30-second
request deadline, so claiming a process-wide one-slot gate ahead of it let that peer hold focus
shut for as long as it kept sending. Nothing in the
body distinguishes one session from another, so reading it first adds no oracle, and the gate still
precedes the raise, which is what "cannot repeat the raise" asks for.

### What is published, and what is written to disk

The response is a single boolean saying whether a focus happened: true only when the raise command
itself exited zero, and false alike for a raise that was attempted and failed and for one that was
never attempted at all, so a declined lookup and an unknown session are indistinguishable from a
failed command. No target identifier, no pathname and no window title is echoed. Nothing is written to disk by this feature, and nothing
leaves the machine.

### The off switch

`--no-focus`, and one other flag turns it off as a side effect. The capability comes from the
observation coordinator, which does not exist under `--no-events`, so that flag disables focus too.
A reader of this line would not otherwise have that fact, and a feature with an undocumented second
off switch is one nobody can reason about.

The flag disables the feature for a run, and it mirrors `--no-git` at every one of that flag's sites, including the branch that forwards flags to a respawned daemon, so a restart cannot
re-enable a focus command the operator disabled. With the feature off no command runs at all and the
control does not render.

### Known and accepted

Any local process can run `--monitor`, as it can post directly to the loopback lease route. The
in-session typed-command guard is consent for the pre-approved skill command, not authentication:
an explicit `--session` sends no typed assertion, and a process able to write the transcript can
forge a typed record. Windows directory permissions are advisory as for the other private stores.


The Claude Code CLI that Compass starts for a reading, a summary or the Live monitor is told not to
persist a session, but it keeps its own local state under `~/.claude`, which Compass neither writes nor
prunes and has not measured. A press passes redacted session text through it once. The Live monitor
passes the recent window through it about once a minute while a browser or terminal holder drives
checks, so the same exposure repeats at that cadence. It is accepted rather than solved, because the
CLI's own storage is outside what Compass controls. Holder heartbeats, Stop, Pause all AI use and
caps bound the repetition; browser holders also have the 20-minute question and consent deadline. [The Live monitor](readings.md#the-live-monitor) owns the rest.

A row's attribution is unverified, as the ask lane's already is. A forged registration cannot make a
window appear, because the target comes from a collector rather than from a request, but a reader
who clicks is trusting a row Compass measured rather than one a session proved.

Raising a window is the first thing Compass does that it cannot undo and that is visible outside
Compass. A raise that lands on the wrong window puts a keyboard in front of a session the operator
did not mean to reach. The identification capture measured how that happens: for a session with no
controlling terminal at all, both obvious readings report a terminal, and it belongs to somebody else. So a
lookup that cannot identify a terminal must decline rather than fall back, and "the first ancestor
with a tty" and "an emulator variable is set" are both named here as refused readings.

### Violation

A violation of any boundary in this section is a security bug: a command other than one of the named
cases, a field reaching an argv position without passing its own grammar, any field beginning with a
dash, a target field concatenated into an argument rather than substituted into a fixed position,
an Apple Event case named before its arm has been run, a raise reported as done when only the
socket half of it ran, a keystroke sent into any terminal by any path, output read back or published, a working
directory set on the command, a focus triggered by anything but an authorized operator action, a
focus while the feature is off, a respawned daemon that re-enables it, a target resolved once and
reused rather than resolved at the raise, a raise on a lookup that returned no terminal or more than
one live candidate, a raise on a lookup that reported more than one attached client, or any read or write inside the user's repository.

## Off-machine nudges (reaching the operator away from the desk)

Every signal Compass sends today needs somebody in front of the machine: the macOS popup, the
browser notification in a tab that is open, the board itself. DEC-4 ruled on 2026-09-02 that
Compass may reach further, in one shape and no other. The operator supplies one endpoint, and
Compass posts a count to it.

This is the section to read before building that, and it grants nothing on its own. The reach endpoint
provides this capability. The outbound surface is the quota poll, the explicitly enabled observer
model, and the operator-configured reach endpoint.

Why this needs its own section rather than an entry under Usage quota reads: that section's
endpoint list is closed, and every entry on it is a vendor Compass chose and verified. Here the
endpoint is one the operator pastes in, so the list cannot be closed and there is no vendor to
vouch for. What bounds the exposure is the payload rather than the destination, which is the
opposite way round from the quota poll and is why the two are not one rule.

The bounds, all of which hold together:

- Off until a URL exists. There is no default endpoint and no provider Compass picked. With no URL
  configured nothing is posted, which is the shipped state today. DEC-4 refused a first-class push
  through a provider Compass chooses, so an endpoint the operator already uses, ntfy, Pushover or
  a Slack webhook being the common ones, is the whole mechanism.
- One destination, and it is the operator's. The webhook URL must use HTTPS: HTTP is refused
  when configured or sent, because the URL contains a credential. Compass posts to that URL and
  nowhere else, follows no redirect, and ignores proxy environment variables. Those last two are the rules the four
  forwarders and the MCP server already hold to; the loopback check beside them is the one rule
  that cannot carry over, since the whole point here is a destination that is not this machine. So
  a redirect cannot move the destination after the operator chose it, and that is what replaces the
  loopback guard rather than sitting beside it.
- Counts and states, never a session. The payload carries how many sessions need a human and how
  many finished and were never read. It carries no session name, no project, no title, no path, no
  prompt text and no request text. A person who gets a nudge opens the dashboard to find out which
  session it was, and the count is the whole message.
- Two counts, not three, and the missing one is deliberate. DEC-4's own wording offered a third,
  how many sessions went quiet, and what is missing is not the elapsed reading but the threshold.
  `last_activity` is published on every row and the board renders an idle duration from it, so
  `now - last_activity` is a reading the runtime already takes. What nothing decides is when quiet
  becomes worth a nudge: `config.py` holds no such threshold, and `events.py`'s `stale` is a
  different fact, a finish stamp contradicted by later activity rather than a session that went
  quiet. A third count would therefore have to name its own threshold, and naming one is a product
  decision this section is not the place to make. If DEC-4's third count is wanted, that threshold
  is the work, and it is smaller than it looks.
- Throttled, and a change is what triggers it. At most one post per configured interval, with a
  change in the counts as the trigger rather than a timer, so a board that is not changing sends
  nothing and a flapping one cannot turn into a stream. At most one background delivery runs at a
  time, with no queue. A slow webhook does not hold the collection lock or delay board refreshes;
  DNS, connection and response headers share one five-second deadline, so a stalled or dripping
  webhook cannot occupy the delivery worker indefinitely. The response body is not read. A later
  collection can admit changed counts after the in-flight delivery finishes. Observing
  zero attention resets the count trigger even during delivery or URL resolution. After delivery
  and the cooldown, a new attention episode with the same counts can send another nudge.
- The stored URL is read as bounded UTF-8 from a regular file. Symlinks and reparse points are
  refused. Where the operating system provides them, no-follow and nonblocking open flags also
  refuse a link or FIFO substituted after the file check. The environment URL comes from the
  runtime's captured environment, not a later read of the process environment.
- The URL is a credential. A webhook URL is a bearer token wearing a path: whoever holds it can
  post to the operator's own phone. It is never logged, never echoed, never served on the loopback
  port, and never printed by `--diagnose`, which is the handling Usage quota reads gives a vendor
  token. Redaction has to cover the whole URL and not only a query string, because these providers
  put the secret in the path.
- Off switch. The feature ships `--no-reach` with it: a flag that disables the pathway for a run
  regardless of the stored setting, mirroring `--no-usage` and `--no-history` at every one of their
  sites, including the branch that forwards flags to a respawned daemon, so a restart cannot
  re-enable what the operator disabled.

A violation of any of those is a security bug: a post with no URL configured, a post to any
destination but the configured one, a redirect followed, a payload carrying any field beyond the
counts named above, the URL reaching a log line, a `--diagnose` line or a loopback response, or a
post rate above the configured interval.

What is accepted rather than solved: the endpoint is a third party, and what it does with a count
is outside Compass's control. That is the same trust the operator extends to that provider by
using it, and it is a real transfer. A count is a small thing to leak and it is not nothing. How
many sessions on this machine need a human, and when, says that the operator is working and roughly
how hard, to anyone who can read the notification stream. That is stated here rather than implied.

## The ask lane (`ask_operator`)

Compass ships one MCP tool. A session that wants a human decision calls `ask_operator`, and the
question appears in the dashboard for the reader to answer. This is the only path by which anything
a reader does in Compass reaches a running session, and it exists because the session asked. One
other direction is written down and unbuilt: Hand-off requests (one verb into a session) below is
Compass starting the exchange rather than a reader, it carries one fixed verb and nothing a reader
typed, and no shipped feature uses it.

What it is, precisely. Compass ships a stdio MCP server beside the dashboard. It is not one of the
four forwarders and shares none of their transport. A harness spawns it, it speaks JSON-RPC on stdin
and stdout, and it holds the agent's tool call open while the question is outstanding. It registers
the question with the dashboard over loopback and polls for the answer. It reuses the runtime's
bounded loopback transport; the standalone forwarders mirror that transport's deadline socket.

The direction is the invariant for everything shipped. Compass reaches into no session today, and
the one written-down exception is the hand-off request below, which DEC-2 allowed as a single verb
into a session that consents and which nothing ships. It weakens no other sentence in this section.
A session can only ever be
waiting because it asked to be, and a session that never calls the tool is untouched by all of this.
Nothing is typed into a terminal, no harness store is written, and the tool cannot answer a native
permission prompt. That last point is not a limitation to be lifted later: answering a harness's own
gate is refused, and the four probes DEC-2 filed are research rather than a roadmap.

What the reader's click can and cannot say. The question's options are recorded when the question is
registered. An answer names the question and an option by index, and the MCP server returns its own
copy of that option to the agent. An answer cannot introduce text. The strongest thing a forged
answer can do is select the wrong one of the options the asking agent itself wrote, and it cannot put
new content into that agent's context.

What is bounded. The MCP stdin queue holds at most 64 frames and backpressures its reader when
full. At most eight tool-call workers run at once. A further call or a worker that cannot start
gets a JSON-RPC busy error; a duplicate in-flight request id is rejected without replacing the
original call's cancellation event. The 32,768-byte register body cap is checked before question
or option secret scanning and checked again before sending. Each loopback HTTP exchange has
one monotonic deadline across connect, send, headers and body, with bounded response bytes.

The question text and the option list are bounded when they arrive, and rendered as
text and never as markup: 2,000 characters for the question, 240 for an option, and at most eight
options. A cut is never silent. Cut text ends in `…` inside its cap. The MCP server sends the
question and options uncut, refusing with a sentence only past the register body cap, and the
dashboard is the one place they are cut: credentials are redacted on the whole text first, and a cut
that would split a redaction marker moves back to before it. When the question is shortened, the
card says how many characters the session sent, measured on what the dashboard received; a figure a
sender supplies is shown only when the dashboard made a cut itself and the figure is the larger. A
question posted straight to the dashboard with more than eight options shows the first eight and
says how many it did not show; the MCP server refuses more than eight instead. Options the cut would
make identical are refused, so no two buttons read the same. The MCP server cuts its own copy with
the same function, on the same text it sends, and withdraws a question whose registered card
differs from that copy, so the answer resolves to the shortened label the reader saw, by index. The
question shows whole only in a session's answer block; the Sessions row and the compact project
views show its first three lines. The number of questions outstanding at once is capped, and the honest
answer past the cap is a refusal the server turns into a decline rather than an error. A question
that is never answered expires and declines. The question is also delivered as a notification: on macOS by the server,
through the same truncation and AppleScript escaping the needs-input popup uses, and elsewhere by the page, which
passes the text to the browser's own notification API and applies neither (it is not building a
shell command, and the text is already bounded at the ingress); the notification is a pointer rather than a decision surface, and an option can
only ever be chosen back in the page.

Failure is always a decline, never a hang. If the dashboard is not running, if no reader answers, if
the deadline passes, or if the process is stopped while a question is outstanding, the tool returns a
decline and the agent proceeds as it judges best. A stopped dashboard releases every outstanding
question before it exits. A tool call that gives up for any of those reasons also withdraws its own
question on the way out, so a card nobody is waiting on leaves the board instead of staying clickable
until its deadline. A click on a question whose asker has gone is accepted and discarded either way,
which is why the withdrawal matters to the reader rather than to the agent.

The standing permission this needs, and what granting it means. At default settings every harness
gates the first call to this tool in the user's own terminal, before the call reaches Compass. The
feature is therefore useless until the user grants the tool once, which on Claude Code writes
`permissions.allow: ["mcp__plugin_compass_compass__ask_operator"]` into that project's
`.claude/settings.local.json`. Granting it means that project's sessions may pause themselves on a
Compass question without asking again. It is scoped to that directory, it is the user's to revoke by
deleting the line, and Compass never writes it.

Answering is a real decision. Every other click in the dashboard changes what you see. This one
changes what an agent does next, with your credentials, in your repository. The exposure that follows
is recorded under Known and accepted rather than solved here, because loopback is not a per-user
boundary.

## Hand-off requests (one verb into a session)

The ask lane runs one way. A session asks, a reader answers, and Compass starts nothing. DEC-2
ruled on 2026-09-02 that Compass may also start the exchange, in one shape and no other: when a
quota window is about to close on a session that is mid-task, Compass may send that session one
request for a hand-off summary, so the operator gets the state of the work written down instead of
writing it from memory before the cutoff. This is the boundary the hand-off request has
to respect, and it is written before the code exists for the same reason the quota, git-probe,
history and light-harness boundaries were.

This section grants nothing on its own. No shipped feature sends anything into a session, and the
ask lane's direction claim is amended for this section and for nothing else.

### One verb, and what makes it one

What may be sent is a request for a hand-off summary. Not a prompt the reader composed, not a line
off the board, not a retry of the operator's last instruction: one fixed request Compass authored,
in plain text, whose content does not vary with what the reader typed or with what the session
holds. That is what keeps this out of the general write path into terminals that DEC-2 refused as a
standing answer, and it is the same property the ask lane relies on in the other direction, where an
answer can only ever select one of the options the asking agent itself wrote. A reader cannot
introduce text through either.

The verb is also not a permission answer. DEC-2 confirmed the refusal of native-gate answering
rather than lifting it, so nothing here reaches a harness's own prompt, and the ask lane's sentence
on that stands unchanged.

### The session's own consent, and what is documented rather than measured

The receiving side decides whether to accept, and the mechanism is the harness's rather than
Compass's. What follows is read off Claude Code's own documentation and has not been measured on a
machine here, which is stated plainly because this repository's standing lesson is that desk
research got the field, the unit or the rendering wrong five times out of five. Four facts are
documented, not measured:

- that the inbound setting, `crossSessionInbound`, has values that refuse an inbound message or hold
  it for the session to accept;
- that a held message lapses after a `dialogExpiry` of five minutes;
- that a delivered message counts toward usage the way a prompt the operator types does;
- that the socket lives in a per-user directory under the system temporary directory, of the shape
  `/tmp/cc-socks-<uid>`.

The build that lands E7 measures all four first, records the capture under `docs/captures/` the way
every other harness vocabulary here was earned, and replaces this list with the measurement. Until
then no sentence in this section rests on any of them being exactly right. What the section does
assert is the rule Compass sets for itself: a session that refuses inbound messages is not reached,
and a request that lapses unread is a request that was not delivered.

Compass sends no authentication line, on any platform. The socket protocol documents one, and the
reason to leave it unused is not convenience. Verifying that a session is Compass's own child is
one permission class. Presenting a credential that would reach any session on the machine is
another, and sending the line asserts the second. So the verb reaches a session that already accepts
inbound messages, and it reaches nothing else.

### The token, and the path that contains it

The per-session token is never logged, never echoed, never served on the loopback port, and never
printed by `--diagnose`. Neither is any path that contains it. That second half is not a flourish:
the token is documented as part of the socket's filename rather than as a separate field, so a
redaction covering the value while printing a directory listing, an error message or the path itself
leaks the whole thing. Both the value and its containing path get the handling Usage quota reads
gives a vendor token. Published text records what redaction covers today, and a path-shaped secret
is the case it does not yet name, so E7's change adds it there in the same commit.

### The read this adds, and why `config.py` has to name it

Finding a session's socket means reading a path that is no harness store and lies under no root
`config.resolve_store_roots` returns. That function documents three Claude roots today,
`claude.projects`, `claude.tasks` and `claude.teams`, and no fourth. Scope makes a read outside the
documented store paths a security bug "however the path was derived", so this read is a security bug
until its location is documented there. Naming it belongs to E7's change rather than to this
section: the commit that opens the socket adds the directory to the documented roots, and a reviewer
who finds the open without the entry has found the bug this paragraph predicts.

### How this relates to Light harness usage, and to the outbound count

They are two pathways and not one, which is why invariant 1 names them apart. Light harness usage
starts a fresh harness process and hands it text Compass composed out of a session, so the
operator's own words leave the machine on a request Compass made. A hand-off request writes one
line to a socket on this machine, to a session the operator already started and is already paying
for. Compass makes no network request for it, and the fixed verb carries nothing derived from any
session.

What leaves the machine afterwards is what that session sends next, on its own connection and its
own credentials, exactly as everything else that session does leaves. So this pathway adds nothing
to invariant 1's count of outbound requests, and the invariant names it anyway: a reader counting
network exposures who found no mention of a verb that causes a vendor round trip would be right to
distrust the count.

It does spend the operator's capacity, and Light harness usage's rule about that holds here without
being restated. A feature that consumes capacity states what it consumed.

### Failure is a decline, never a hang

An absent socket, a stale token, a session that never answers, an inbound setting that refuses, a
message that lapses: each one ends as the board reporting that the hand-off was not delivered. None
of them holds a request open, blocks a shutdown, or leaves a session parked. This is the ask lane's
rule in the other direction and it is there for the same reason: neither end of this exchange may be
able to wedge the other.

Compass does not retry. A verb that resent itself when a session did not answer would spend the
operator's remaining window on delivery attempts at the exact moment the window is the thing running
out.

### The off switch

The feature ships `--no-handoff` with it: a flag that disables the pathway for a run regardless of
the stored setting, mirroring `--no-ask` and `--no-history` at every one of their sites, including
the branch that forwards flags to a respawned daemon, so a restart cannot re-enable what the
operator disabled. That flag does not exist yet, and this document does not claim it does. No
feature sends the verb, so there is nothing to switch off. A test holds those two statements
together: it asserts this section still says nothing is sent and that the parser still has no such
flag, so whoever adds the flag is failed here until they amend this section too.

### Violation, and what is accepted rather than solved

A violation of any boundary in this section is a security bug: text sent into a session that is not
the one fixed verb, a verb sent to a session that refuses inbound messages, an authentication line
presented, the token or its containing path reaching a log, a `--diagnose` line or a loopback
response, a retry, a socket read from a location the store roots do not document, or a request that
blocks rather than declines.

What is accepted rather than solved: as far as the harness's own documentation goes, the socket
directory is per-user, so other accounts are held out only as well as that documented shape holds,
and E7's capture is what settles it rather than this paragraph. What is certain either way is that
the directory does nothing about other processes of the same account. Anything running as the
operator can send the same verb to the same session without going through Compass at all. That stays inside the
trust boundary for the reason Known and accepted gives for the rest of this document, since such a
process can read the operator's secret material directly, and it is the same limit the ask lane
already accepts on loopback.
