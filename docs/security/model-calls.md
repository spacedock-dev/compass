# Security: model calls

This page is part of Compass's [security policy](../../SECURITY.md). It holds the sections on model
calls: light harness usage, its permission and budget, long analysis, observer model calls and Find
goal. They moved here whole from SECURITY.md, which keeps the invariants, the accepted exposures,
the summary of what launches and what sends, and how to report a vulnerability.

## Find goal

`POST /api/goal/find` reads the prompts a reader typed in one Claude Code or Codex session and
answers a goal, or nothing. It runs only on a press of Find goal, one call per press, and a second
press while one runs is refused with 409 rather than charged again.

- It sends the session's own person-authored prompts and nothing else: not an agent message, not
  tool output, not a correction Compass wrote and the reader copied. Each prompt is masked by named
  form and folded as a chosen goal is, then at most 40 of them (the first five and the latest) and
  24,000 characters go in one message, with the rules and a boundary no prompt can close.
- The receiver is the route Check progress names for that harness. A press names the provider and, for
  Claude Code, the model the page drew, and a mismatch answers 409 before any call.
- Every refusal that can be known without the model comes before the prompts are read: the
  startup off switch, the stored pause, a spent day, a lured request. The charge is taken at the
  model seam, the same reservation Check progress uses, so a press that runs counts against the same
  rolling cap whether or not it finds a goal. A press with no prompts, or with the CLI missing,
  sends nothing and is not charged.
- A goal is shown only if it passes three mechanical rules: the model quotes the prompt words it
  comes from, each quote is verbatim (whitespace aside) in the prompt it names as Compass sent it,
  and the model calls the goal clear, asked in end-state wording matching a reading's. A paraphrase, a quote
  under the wrong prompt number, a goal too long for the Goal field and a reply of the wrong shape
  are dropped.
- The answer is held as words in the Goal field and is stored nowhere. Nothing is written into the
  session, and nothing is saved until the reader presses Save goal.
- The accepted limit: the third rule is the model's own judgement, carried in the same call, so a
  goal a later analysis would call too vague can still be shown. The quotes are what the reader
  checks it against.

## Light harness usage (asking a harness a bounded question)

Compass was built to sit outside harness usage: it watched, and it spent nothing. DEC-14 changed
that on 2026-09-04, because several of the answers the dashboard most wants to give cannot be
derived from a transcript by rule (whether a quiet session died or finished, what happened while
the operator was away, what a session's actual goal is rather than its opening instruction), and
each of those shipped withholding its answer instead. Compass may now ask a harness a bounded
question and consume a little of the operator's own capacity doing it.

The observer model is the first implementation of this pathway, deriving a session's goal line, and
the reading lane is the second, reading a session against the words the reader saved against it.
The Claude Code reading producer is the third: built behind its own gate, which the owner's
acceptance opened on 2026-10-02 without a passing check.
Each has its own entry naming what it sends, what it asks, and what it caps: [Observer model
calls](#observer-model-calls) below, and the reading lane's and the producer's on [the readings
page](readings.md#claude-code-reading-calls). Future harness callers need their own entry.

What makes this different from every other boundary in this document: it is the only one that sends
the operator's own words off this machine. The quota poll carries a token and numbers. A harness
invocation carries session-derived text, which is why invariant 1 names it separately rather than
widening the quota exception to cover it. The consent below is not the quota fetch's: a call a
reader's action starts runs only on that action, and an unasked check runs only under
`--unasked-readings` and DEC-18's preconditions. Every kind of call announces itself the first time
it runs. Pause all AI use stops every model call ([the list](../../compass/skills/compass/reference/options.md#what-pause-all-ai-use-stops)); Turn off
summaries stops session summaries alone. `--no-observer-model` refuses all of them for the run, where `--no-usage` is a startup flag
alone.

The bounds, all of which hold together:

- Opt-out, with a notice, for a call a reader's action starts. Ruled 2026-10-19 by the owner
  ([DEC-28](../design-session-summary.md#the-widening-opt-out-with-a-notice-for-every-call-a-reader-starts));
  this replaces the former "Opt-in, and off until answered" bound for reader-started calls.
  - What it covers: every model call a reader's action starts, and nothing else. That is a session
    summary (made when a finished session is opened, or on Update summary), a reader-requested
    Check progress (its consent step goes), Claude Code tool output on such a reading (included by
    default), and a Codex goal summary (on by default). Such a call runs without a prior question.
  - What it does not cover: unasked checks. No reader action starts them, so they stay off by
    default behind `--unasked-readings` and DEC-18's preconditions. Codex also requires an explicit
    grant for the current destination; Claude Code uses the owner's acceptance without a separate grant.
  - The notice. The first call of each kind on this machine shows a non-blocking notice naming
    what is sent (the words, and tool output where it is included) and to which provider and
    destination, with a one-press off switch beside it. A changed destination or a wider content tier
    shows the notice again, naming the new destination, rather than a blocking Allow. It is disclosed this way, and
    not left silent like the quota fetch, for a stronger reason: this one spends their capacity
    rather than reading a number.
  - The master switch. Pause all AI use stops every model call
    ([the list](../../compass/skills/compass/reference/options.md#what-pause-all-ai-use-stops)) until Resume AI use. Compass stops sending session text to Claude Code or Codex, so it
    uses none of your tokens, and stays paused until you resume. An answer of off already stored
    is kept across upgrades. A running summary stops at its next part and a spawned call is cancelled.
    Turn off summaries affects session summaries alone. While paused, that control stays visible
    and disabled with "Model calls are paused" beside it. Pause and Resume never change the stored
    summaries answer; resuming restores the switch exactly as the reader left it.
    `--no-observer-model` still refuses every model call. `--allow-tool-output` and
    `--observer-model` are accepted no-ops for one release.
- Goal summaries are on by default. The browser still sends `observer_model=1` on the focused
  refresh that the reader starts; a document navigation never authorizes a call. Quota consent
  does not authorize sending transcripts. This parameter is not per-user authentication: a local
  process can imitate it. The per-session in-flight gate and prompt and time bounds limit that
  exposure. No per-run event capability is implemented
  on this route. Goal calls are not charged to the 100-attempt rolling cap below and have no rolling
  cap of their own: what bounds them is one call in flight per session, the refresh guards, and a
  focused refresh reaching only its session and up to three active child sessions.
- The operator's own harness, never a Compass credential. Compass invokes the harness the
  operator has already installed and signed in, non-interactively. It holds no API key, reads no
  new secret, and adds no endpoint to the list in Usage quota reads. Nothing about token handling
  changes, because there is no new token. A future feature that wanted to call a vendor API
  directly would be a different decision needing its own endpoint entry there.
- Redacted before it leaves, and bounded after. What is sent is prompt-derived text, so it goes
  through `records.redact_secrets` first and the bound second, the same order and for the same
  reason Published text gives. A key pasted into a prompt must not be handed to a subprocess any
  more than it may be published to the page.
- One bounded question. The generated prompt has a byte cap and the subprocess has a timeout.
  Codex is invoked ephemerally with user configuration and rules ignored, in a read-only sandbox.
  Explicit CLI overrides disable shell execution, hooks, plugins, apps, subagents, browser and
  computer tools, image generation, web search, and automatic project/skill instructions, and ask
  for no MCP servers (`--config mcp_servers={}`). Measured on codex-cli 0.167.2 with the provider
  pointed at a closed loopback port, it is `--ignore-user-config` that keeps an MCP server
  configured under `CODEX_HOME` from starting; the override alone did not, because a `--config`
  table merges into the loaded one. Codex runs in a fresh owner-only (0700) empty folder made where
  a Claude Code reading's is (`observer.reading_workdir_root`), empty and private, and
  the folder is removed on every path the call returns by, a timeout included; when no such folder
  can be made, nothing runs. `--ignore-user-config` skips only `CODEX_HOME`'s `config.toml`: the
  system files `/etc/codex/config.toml`, `/etc/codex/managed_config.toml` and
  `/etc/codex/requirements.toml` still apply, and any of them can define an MCP server, a hook or
  a model provider. Each is read as present or absent, not parsed: while one exists the
  destination names nothing, and no Codex lane is refused for it, the owner's 2026-11-13 ruling
  for Claude Code's managed hooks ("Unname, don't refuse") applied to a server or hook that could
  be handed the reading. `requirements.toml` was added to the list from the 0.167.2 binary's
  strings, which name it as enforced policy that can require a model provider and run managed
  hooks. `codex` and `claude` are found on `PATH` with every element that is not rooted
  removed (`rooted_path.which`, the rule `git_status.executable` applies to `git`), and the
  answer must be rooted too, so a driveless `\tools\claude.exe` is refused on Windows. On
  Windows the elements are walked by hand with PATHEXT, because `shutil.which` there looks in the
  current folder first and a planted copy would hide the real one. The child's environment is an allowlist
  (`observer.codex_environment`): the account and locale basics, temp folders, proxies, CA
  bundles and system trust (`NODE_USE_SYSTEM_CA`, `CODEX_CA_CERTIFICATE`), `OPENAI_*` and a
  verified `CODEX_HOME`. `NODE_OPTIONS`, `OTEL_*` and everything else stay behind. While
  `CODEX_HOME` is set and fails the check `CLAUDE_CONFIG_DIR` gets (below), or no such folder can
  be made, nothing runs, rather than a call signed in under the default folder's account; a
  reading asks this before it is charged (`observer.codex_refusal`), so a refused one spends
  nothing and publishes the reason `settings-refused`, never a failed call and never "the Codex
  CLI was not found".
  These flags are not a proof of an empty tool set across Codex versions. The installed CLI and
  its provider remain a trust boundary; live tool suppression and provider retention are not
  verified by the dashboard's tests. Claude Code has no read-only sandbox to invoke, so its
  reading call is bounded by CLI flags alone; [its own entry](readings.md#claude-code-reading-calls) lists
  them.
- Visible spend. Model metadata records whether a call ran or was refused. Provider token usage
  is not measured by this prototype; it must not present a zero cost as if it had measured one.
- Off switch. `--no-observer-model` disables calls for a run regardless of consent and overrides
  the default-on goal summaries and session summaries. `--observer-model` is an accepted no-op for one release.
  `--no-harness-usage` is an alias for that rollback. The explicit off state
  survives daemon respawn.
  The off switch refuses unasked checks as well: with it set,
  `--unasked-readings` attaches no lane, starts no reading, and the page reports the lane off.

A violation of any of those is a security bug: an invocation with the setting off, an invocation
with the Codex grant unanswered for an unasked check, a reader-started call whose first run of its kind shows no
notice, an invocation carrying unredacted text, a credential read that this section does not name, tool access
beyond the documented CLI boundary, or an unbounded or untimed call.

What is accepted rather than solved: the invoked harness is another program with its own logging and
its own retention, and what it does with a prompt is outside Compass's control. That is the same
trust the operator already extends to that harness by running it, but it is a real transfer and it is
stated here rather than implied.

### Reader-requested permission and rolling budget

The first Check progress press runs and shows a non-blocking notice naming the provider,
destination and content sent, including the agent's words and tool output where included. No prior
Allow is needed. A notice is recorded per kind and provider on this machine; a new destination, a
wider content tier or a tool-output destination the last notice did not name shows it again, and a
narrower press to the same destination does not. Goal summaries use the same
notice mechanism and are on by default on a focused refresh carrying `observer_model=1`.

The answer and notices live under `COMPASS_HOME` (by default `~/.compass`) in
`compass-reading-permission.sqlite3`, shared by tabs and respawned daemons. Pause all AI use and
`--forget` store an explicit off, block readings, goal summaries and session summaries, and clear their notices, so after
`--forget` they stay paused until Resume AI use. Resuming shows the notice again on the next call. An off
saved by an older build stays off after upgrade; an old Allow reads as on, including an older
build's Allow given after its own off, which left that off's other rows in place. `--no-observer-model` refuses every model call for the run.

The same SQLite store holds the independent summary answer and ledger described under
Session summary calls, that reading answer, notice rows (kind, provider, destination, content
tier, tool-output destination and time), model-attempt timestamps and, for 30 days, the
random id of the job each attempt was charged to, never session ids or content. A transaction reserves
one of 100 reader-requested attempts in a rolling twenty-four hours before the model starts. Eligibility checks and a known missing CLI spend nothing; a failed
or timed-out attempt keeps its reservation because the provider may already have spent capacity.
Concurrent processes share the transaction bound. A denied or corrupt store fails closed. The page
reports the cap, once it is spent, and the earliest time another attempt can be admitted. Turning permission off,
back on, or forgetting it does not erase unexpired spend timestamps or refill the budget.

SQLite failures while saving Allow or Pause all AI use, or admitting an ordinary reading,
log SQLite's error name and numeric code for diagnosis. These warnings contain no exception text,
database path or reader content; the failed operation still returns `store-unavailable`.

The store is created owner-only; SQLite is required for this permission path. Every
reader-started model call (progress checks, goal summaries and session summaries) records its notice
there, so without `sqlite3` or a writable state directory each is refused as `store-unavailable`. Deleting the file
manually can reset its budget, as can any other modification by the owning local user. The cap
bounds requests through the HTTP route, not a hostile owner editing their own files.

Legacy explicit Allows remain per provider, bound to the disclosed destination and content tier.
An explicit Allow covers every session routed to that provider.
They govern Codex unasked checks, which require a stored words-only Allow covering today's
destination. The Is it on track? card's "Allow Codex to run unasked checks" toggle deliberately writes or
revokes it through a separate `unasked_grant` body on `POST /api/reading`. It requires the startup
flag and a loopback non-navigation press, and refuses while paused
(409 with `model-calls-paused`, the pause kept) or under `--no-observer-model` (503). It adds no route.
A harness with no session record reader refuses a grant with `409 no-record-reader` and stores
nothing. Current provider and destination matching applies to granting. While the unasked controls
are on, every stored Codex grant, including one saved for an earlier destination, is revocable
from any session's Is it on track? card. An unreadable session keeps its explanation beside that switch.
A grant saved for an earlier destination is shown as checked, with the server's explanation that
it does not apply now because where the words go changed. Needs you does not ask for permission
while a Codex grant is stored. Revocation deletes coverage without pausing requested readings.
Check progress, an older page's `allow: true` and Resume AI use never write it. Pausing and then resuming AI use clears
it. Claude Code unasked checks use the owner's acceptance and need no separate stored grant.
The board's `dormant` publishes the revoke note separately from `rebind`'s advice to allow again.
The board's `providers`, `words`, `rebind` and `tool_output` retain their explicit-coverage meaning;
reader-started calls use the off switch and notices instead.

The destination is resolved again at a reading job's reservation. If it moved after the press,
the job refuses `destination-changed` before spending or sending. The CLI reads its own settings
again at launch, so a change between reservation and launch is not caught. Once the reader reviews a changed
destination, a new press runs with a new notice. An explicit `allow: true` press still binds the destination
it names: a stale destination answers `409 destination-changed`, and an absent `words_destination`
answers `400 page-outdated` without recording an Allow.

An unnamed destination is `""`: two endpoints Compass cannot name are indistinguishable, so their
move cannot trigger a new notice. This includes every Windows destination and every Codex base URL
under `OPENAI_BASE_URL` or `OPENAI_API_BASE`. An unnamed legacy Allow keeps covering every endpoint
it cannot name, including every destination on Windows. Tool output is not sent where its destination is
unnamed. Pause all AI use and `--forget` revoke all providers; schema triggers also clear notices,
other provider answers and grants when an older build writes its legacy off. The 100-attempt cap
is shared between providers and reports `daily-cap` when spent.

Which provider a press reaches is decided before the press, by `reading_route.resolve`, from the
session's harness and this machine. The page shows that route's disclosure, naming the receiver,
its vendor and whose capacity is spent. The route resolves the provider again from the payload's
harness. If the provider the page named is no longer the one that would run, it answers 409 and
writes no consent and reserves nothing; if no provider can read the session, it answers 503 with
the reason. Check progress makes one model call per press. Explicit long analysis makes the
bounded sequence described below on the same captured route. If its CLI is missing at launch, or the call fails, no other
provider is tried.

For an ordinary Check progress request, the client must echo the displayed route's
`consent_token` in `POST /api/reading`. The board compares it with the route it resolves
for this press. The digest covers the harness, provider, model, destinations, kinds of
content, tool output rules and pull request setting. The [send rules](../design-reading-a-session.md#what-a-progress-check-may-send)
list the exact inputs. Anyone who can read the board can echo the digest. It grants no
permission, stores no answer and cannot prove that a person read the disclosure.

After the revision and route checks, a missing or malformed digest returns 400
`page-outdated` with a reload step. A different valid digest returns 409
`send-settings-changed` with the current route. Neither starts a job, saves a draft,
records a notice, reads CI or spends an attempt. A prior goal save or a legacy Keep
settlement (including any draft it saved) stands. Review What is sent before pressing again.

A press names the revision its page drew. The route checks it against the annotation store read
from disk under the store's lock, not this process's copy, before the route, any Allow write and
the job, and checks the entry it hands the job again the same way. A save another dashboard on
the same home made in between, or one landing between the check and the job, answers 409
`revision-changed`, so the model never reads words the page did not show. When that read cannot
be made, the press answers 503 with `annotation-store-busy` (another dashboard held the store past
the wait) or `annotation-store-unavailable` (the store cannot be read), never that the session has
no words, and nothing is started or spent.

### Long analysis

Long analysis is a separate explicit press for native Claude Code session sources, including
admitted subagent records. Its model is the disclosed requested-reading route, which may be
Claude Code or Codex. Check progress remains one call. The long preview reads saved intent,
route settings and source metadata, not transcript bodies or remote CI checks, and reserves
nothing. `GET /api/reading-long-plan` is loopback-only, refuses document navigation and invalid
session queries, and is unavailable under `--no-annotations`. Start uses `POST /api/reading`
with `mode: "long"` and the preview binding; it refreshes authority rather than trusting the
preview. The [long-analysis design](../design-long-analysis.md) explains the evidence contract.
These loopback and fresh-binding checks are not authentication against another local process.
Such a process can request a bounded multi-call analysis under the same permission and quota
gates; the page's separate button is not an additional security boundary.

A plan permits at most 16 evidence calls and one final reconciliation call. Each prompt is
bounded by the smaller of the saved prompt preference (512 KiB by default, at most 2 MiB) and
the route's allowance. The aggregate input allocation is 16 MiB, counting repeated context each
time it is sent. Each reply is bounded at 8,192 bytes. Every reserved call shares the progress check's
100-attempt rolling twenty-four-hour cap; failures and refusals after reservation keep their
charge. The final slot's ordinal is 17 even when fewer evidence calls ran. It is not a spend
count. No automatic retry, resume, shortening or provider switch follows a failure.

The native source and analysis share limits of 256 MiB of actual source I/O, including verification
rereads, 512 source pages, a 256 MiB retained Python object graph and 1,048,576 graph objects.
The graph limit is not a process RSS bound. Source collection, CI acquisition, prompt preparation
and response processing share 60 seconds of accumulated preparation; model waits are excluded.
The whole job has 30 minutes, and each model call retains its 180-second timeout. Before a call,
the full timeout must fit the remaining job allowance. After the final response, currentness and
publication still check the elapsed job deadline without reserving time for another call.

The worker retains admitted raw records and verified words privately in memory while preparing
the reading. Complete messages are masked and normalized before splitting, under the existing
named-form and credential-shape rules, not a guarantee that every secret is removed. Ordinary
message admission remains bounded at 256 Ki characters. A strict whole final reply still needs
its existing 32 MiB parent-scan, 1 MiB record and 16,384-character word limits, and must fit as
one complete row. Larger source and prompt limits do not waive those proofs. Candidate model
prose is sent to the final call as explicitly untrusted navigation, remains unstored, and never
becomes source evidence or a citable entry. Stored readings do
not enter later prompts.

Required source or evidence gaps withhold a new assessment. Where all evidence passes succeeded
but the final prompt cannot restore every ordinary agent message, a partial reading may retain
only original-supported local structural departures on outcome lines. It cannot establish that
the whole goal was met, that something is absent, or that the agent's account is correct. The
existing evidence and request-age guards still apply. A withheld or cancelled attempt leaves an
older assessment visible; a qualified partial reading may replace it.

Word-free markers live under `state_dir/reading-long-jobs/`, at most 128 files of 131,072 bytes
each. They hold job and owner identifiers, process and publication identity, plan and binding
hashes, times, pass state and bounded diagnostics, never source words, prompts or candidate
prose. The permission SQLite store also holds job and per-pass bindings and reservation receipts
for restart accounting, under its 30-day retention. These identifiers are not anonymous data.
Accounting distinguishes exact totals, known minimums and unknown counts; prompt and reply
allocations are not provider tokens, prices or network receipts. Recovery never restores model
execution authority. A live or uncertain owner, unreadable receipt or unresolved cleanup remains
uncertain rather than becoming permission to restart or a claim of zero spending.

`GET /api/reading-long-history` reads a session's bounded recovery metadata. It has the preview's
loopback, document-navigation and exact harness/sid query checks, and is unavailable under
`--no-annotations`. A read never probes owner liveness, starts recovery or mutates a marker.
The page reads only on an explicit open or Refresh recovery records, with no polling or refresh on Resume AI use. Missing or incomplete history is not a zero-charge receipt.

`POST /api/reading-long-discard` accepts exactly `harness`, `sid`, `job` (32 lowercase hex
characters), `press: true` and integer `observer_model: 1`, under the reading body's existing
size and loopback/fetch guards. It works while paused because it authorizes no call. The server
checks the marker's session association, then requires a verified-dead terminal owner, exact
accounting and a positively superseded annotation target under its publication locks. An active
or uncertain owner, bare Clear or missing record cannot authorize retirement. A successful
`discarded: true` may still carry `receipt-unresolved`: the marker was removed, but local cleanup
is unconfirmed. It does not erase spend receipts, write a new reading or stop a process. Refused
or lost responses remain uncertain and are never retried automatically.

Serving startup injects independent dashboard-owner and process-existence probes after the
daemon fork. Without them, history remains readable but discard refuses. POSIX checks process
existence with signal zero, treating missing processes as absent and permission failures as
present; other failures are unknown. Windows uses a synchronization-only process handle and a
zero-time wait, never `os.kill(pid, 0)`, which can terminate a Windows process. An inaccessible
handle is unknown. Neither a reused PID nor missing dashboard state alone proves death.

When process cleanup cannot be confirmed, the long job retains its slot and the page says
"Analysis cleanup unconfirmed". This is not completion or permission to start another job.
Cancel remains an explicit request, and a previous reading remains visible. The ordinary
single-call job's historical slot-release exception described below does not authorize long
jobs to release an unresolved child.

The same Pause, Cancel, model-off, source-currentness and target-publication barriers apply to
every call. Current CI uses the existing bounded owner and its off switches; verified inputs with no
applicable pull-request binding permit a reading without claiming CI was read, while unknown required
context refuses before paid evidence calls. Synthetic sources and fake transports verify these
application boundaries, not model accuracy on real long sessions. Existing qualification and
accepted raw-data/privacy limitations remain unchanged.

### Observer model calls

Goal summaries are on by default unless model calls are paused or `--no-observer-model` is supplied.
`observer.CodexGoalModel` sends a generated prompt to the installed Codex CLI, which uses its
own authentication to reach OpenAI. `reading.CodexReadingModel` is the second caller and goes
through the same `observer.codex_exec`, so the two share one set of sandbox flags rather than two
that could drift. These are the paths that can send session content off the
machine. A reading of a Claude Code session is made by Claude Code when `claude` is on the
server's PATH, and by Codex when it is not: Codex then spends the operator's Codex capacity and
sends that session's evidence to OpenAI, and the disclosure before the press says which. A reader-requested reading requires the remembered answer and rolling budget above; an
unasked check requires `--unasked-readings`. `--no-observer-model` always wins over both. The Live
monitor is a third reader-started path, to Claude Code and on to Haiku only; [The Live
monitor](readings.md#the-live-monitor) states what it sends and every way it stops.

Two requests can reach the model. A focused `/api/project-context` refresh can summarize the
focused session and up to three active children whose assignment is unavailable.
`POST /api/reading` reads one annotated session against the words typed against it, and it sends
those words as well as the session's evidence, which is why it carries a disclosure of its own
rather than reusing the observer's.
The evidence includes the reader's own messages in the session's record, and since 2026-10-01 each
is sent whole rather than as its first sentence where the prompt has room (the newest first,
within half the prompt; the rest go by their first sentence): collapsed to one line, redacted by
`records.safe_text`, and cut at 1,000 characters (`project_context.READER_WORDS_CAP_CHARS`, held
again by the ledger's `reading.LEDGER_WORDS_CAP_CHARS`), inside the press's prompt bound (below). That
sends more of what the reader typed than the first sentence did, including any private prose in a
later sentence that redaction does not recognize. The owner accepted that, because a first sentence
dropped the point of a measured correction
([the amendment](../design-reading-a-session.md#amended-2026-10-01-a-reading-sees-the-readers-whole-message)).
A goal adopted from one of those messages is sent as that message's whole field too, from the same
half, in place of the goal box's 1,000 characters; the goal stored and shown stays the excerpt
([the amendment](../design-reading-a-session.md#amended-2026-10-04-owner-an-adopted-goal-is-read-whole)).
The owner, approving the plan for Check progress, amended the source lookup on 2026-10-04. A reader's
press can find that adopted source outside the recent transcript tail: a forward scan reads at
most the newest 64 MiB plus the opening 32 MiB under one two-second clock, and retains
at most 4,096 user-message facts. Only the adopted source can
replace the Goal; the other facts do not enter the reading's evidence ledger. The runtime caches
the redacted, 1,000-character fields in memory for at most eight transcripts on its default arm,
keyed by path, harness, session, size and modification time. A reader's press uses the uncached
arm that masks raw separators first. Neither arm writes or publishes the words. The adopted-goal
lookup does not run for a typed goal or an unasked check.
The same owner amendment also lets a Claude Code or Codex press recover words for listed person messages in
the reading window, through its observed stop, from the latest 32 MiB of the parent transcript.
That uncached lookup verifies each fact id and timestamp and refuses conflicting raw-content fingerprints or
a file changed since collection. A missing or unverifiable source keeps its listed title. It adds
no fact id, stores no words and does not run for an unasked check. The history and listing bounds
still hold; this is not a whole-transcript evidence ledger. Other harnesses keep their existing
in-tail words.

Since 2026-11-04 a Claude Code or Codex reader-requested progress check can recover wider text for
already selected messages. The lookup reads the latest 32 MiB of the same parent transcript under
the direction-read clock, rejects individual messages above 256 Ki characters, and retains at most
twice the prompt byte budget across all candidates. It verifies the source stamp before and after
and rejects conflicting raw records for the same fact and time, using typing time for queued
human messages. Complete admitted text is masked before slash-command rendering can fold raw line
breaks, and before retention or transmission cuts. A transmitted fragment carries its actual character range;
unknown or incomplete text cannot establish that every agent word was read. The reader's half,
failed-check selection and the newest-final whole-reply priority remain in force. No wider words
enter history, caches, board responses or unasked checks. The requested person-message tier is
now 5 and the tier including agent messages is 6; prior notices and Allows do not cover them.
The earlier 1,000-character limits below still describe shared fields and other harnesses.
Since 2026-10-21 the reader's own messages include two Claude Code records that carry no user turn: a
message the reader sent while the agent worked, and the reader's answer to the agent's multiple-choice
question ([the amendment](../design-reading-a-session.md#amended-2026-10-21-a-message-sent-mid-turn-and-an-answer-to-the-agents-question-are-the-readers-words)).
Both are sent as any other reader message is: whole, redacted by `records.safe_text`, at most 1,000
characters, inside the press's prompt bound, and never stored or published. An answer is its
question's one-word `header` (the agent's label), the answer and any note the reader attached. The
question's text and every option's preview, which are the agent's words, are not read as the
reader's. This sends more of what the reader typed than before, and sends the answer a reader
chose from the agent's options, which is why it is said here; the disclosure's "your messages" is
unchanged because the kind of thing sent is. A pasted image in such a message is never read, only
its text. The queue these messages arrive through also holds background-task notifications, and
only a record whose `origin.kind` is `human` is taken.
A Claude Code press also reads the focused session's person and agent messages back to the reading's
window start instead of from the 400,000-byte tail (2026-10-13, `project_context.press_message_events`,
[the amendment](../design-reading-a-session.md#amended-2026-10-13-a-press-reads-the-message-record-back-to-the-window-start)).
The read is backward and memory-only, under the same allowance as the adopted-source lookup: the newest
64 MiB under one two-second clock, a stamp check that refuses a file changed since the press began, and
a stop after sixteen timestamped records in a row older than the window. It keeps the newest
`settings.analyze_record_events` messages and checks (the project page keeps 100), and the closing agent message of up to twelve earlier turns with the
reader's message after each, a bounded handful held in memory (2026-10-13, [the amendment](../design-reading-a-session.md#amended-2026-10-13-a-press-keeps-the-closing-agent-message-of-each-earlier-turn)).
A message whose text is over 256 Ki characters is not read and counts as an unread region. The prompt
reserves an eighth of its bound (`reading.ANCHOR_SHARE_DIVISOR`) for those closings ahead of the newest
agent messages, and no entry of another kind is displaced. It adds no content class. The messages it finds are the person and agent messages
a reading already sends, redacted and capped the same way, `for_page` still strips both words fields,
and nothing is stored or retained after the press. Ordinary collection and every other harness keep the
tail, and `CONTENT_VERSION` is unchanged.
The field holding the whole message (`reader_words`) is held in memory for the reading and is
neither stored nor published: the history stores' field allowlists do not name it, and
`/api/project-context` drops it (`project_context.for_page`), so the page still shows the first
sentence and `/api/data` never carried it. One bounded copy is the exception, by the owner's ruling
of 2026-10-01: the focused project context's `prompt_choices` offers up to five of the reader's own
messages for adoption as the goal, each the field clipped to the goal's 1,000 characters, and the
rest of the field past that cap is not published (Prompt-derived text, in [Local history](local-state.md#local-history-the-session-history-store)). The owner raised that
bound from 240 on 2026-10-27, so a prompt chosen as the goal is offered whole
([the amendment](../design-reading-a-session.md#amended-2026-10-27-owner-the-goal-holds-1000-characters)). What the model writes back is a different matter. A
reading's `detail` is the model's own sentence under a cited departure or unfinished-work result,
and it is stored with the reading and published
on the page, as it was before; the model can now paraphrase or quote a later sentence of a message
there, which it could not when it saw only the first. The one copy of the field on disk is an
abstention packet's frozen facts, which stay local under `~/.compass` with the rest of that
packet's prompt text ([The abstention check](readings.md#the-abstention-check)).

Amended 2026-10-04 by the owner, approving the plan for Check progress: "Not reached at this stop"
retains a cited unfinished-work explanation at non-final scope. It uses the existing detail field
and its scrub and bound; it adds no transcript carrier, source class or model destination.
Final readings and claims cannot carry it. The correction copies a fixed unfinished-work sentence,
never this model prose. The [shape contract](../design-reading-a-session.md#amended-2026-10-04-unfinished-work)
owns what the result may say.

The original whole-message path had one redaction limit the first sentence did not. The message was collapsed to
one line before it is redacted, so a credential the reader's text broke across a line break becomes
two runs. The part before the break is masked only when it is still long enough to match its shape
on its own, and the part after it has no prefix to match and is never masked, the same
shape-matching residual Published text describes for a tab or line break. Measured on the
documented AWS example key and on a GitHub token shape, each split partway through: neither half was
masked. Before this change the part after the break was on a later line and never reached a model;
it reached the provider. Amended 2026-10-04 by the owner: the reader-requested window lookup now
masks raw prose before folding whitespace, including before rendering command arguments. Default
callers retain the original path. A message's words are also shared out of the prompt budget
rather than taking it: every entry is chosen by its first sentence exactly as before, and the
newest messages replace their first sentence with their words only inside half the prompt bound
(`reading.WORDS_SHARE_DIVISOR`), counted in UTF-8 bytes. A message whose words do not fit is sent
as its first sentence.

Since 2026-10-03 the agent's own messages are a further class of content a reading sends, by the
owner's ruling that what the agent says is evidence
([the amendment](../design-reading-a-session.md#amended-2026-10-03-owner-the-agents-own-words-are-evidence)).
On a Claude Code session each top-level assistant text message in the bounded transcript tail is
an entry of its own; sidechain and meta records, thinking and tool call blocks, and the CLI's own
`<synthetic>` records are not. Its first sentence is the entry's title, and the whole message,
masked as raw prose before it is collapsed to one line, then redacted by `records.safe_text` and
cut at 1,000 characters (`project_context.AGENT_WORDS_CAP_CHARS`), replaces the title inside a quarter of the
prompt bound (`reading.AGENT_WORDS_SHARE_DIVISOR`), newest first, after the reader's own messages have had
their half. Amended 2026-10-04 by the owner: additional selected agent excerpts may use room left
after those passes, without dropping an entry or exceeding the prompt bound. Complete bounded
records measure the full masked, folded length; a cropped prompt row labels its actual excerpt
length and that total. Neither count is inferred for a legacy record. These counts stay in memory
and are stripped from page responses with the words. Amended 2026-10-28 by the owner: a press's bounds are the reader's. In Settings, Customize under How
much a progress check reads sets them in `compass-settings.json` (`settings`). These source and
selection settings apply to Check progress. Explicit long analysis uses its separate cumulative source limits above and
shares the saved per-prompt ceiling. The prompt bound is
`settings.analyze_prompt_bytes`, 512 KiB by default, optionally up to 2 MiB, never under the 16 KiB it was; the messages and checks a press keeps are `settings.analyze_record_events`, 2,000 by default
and never under the project page's 100; the checks and written files it lists are
`settings.analyze_listed_checks`, 1,000 by default and never under the page's 12; and the
transcript bytes it scans for them, the session's and its subagents', are
`settings.analyze_scan_megabytes`, 512 MiB by default, never under the board's 8 MiB and never over
1 GiB, because the scan holds what it read in memory until the press ends, about five times the
bytes it scanned. The scan
reads the same files the board's does (the subagent rule of
[DEC-23](../design-reading-a-session.md#dec-23-a-claude-code-sessions-record-of-its-checks-may-show-the-work)), only further back; on the 18-hour
session it read 282 subagent transcripts the board's bound left unread, which is where every
builder ran its tests. Measured on an
18-hour session, the old bounds kept 103 of 187 messages and sent each of the agent's messages as
one line, and the reading could not tell; the defaults kept all of them. Larger bounds send more of
the same content classes to the same destination, so `CONTENT_VERSION` is unchanged, and every
other caller (unasked checks, goal and session summaries, the project page) keeps its own bound.

That change stayed within the existing
content classes, so it left `reading_policy.CONTENT_VERSION` at 2.

The saved prompt limit does not authorize every route to accept that much text. A reader-requested progress check
compares the assembled prompt against the selected route's estimated allowance before reserving a
model attempt or starting its CLI. A refusal at that point sends no prompt to the model and spends
no progress check attempt; separately consented CI queries may already have run during preparation.
Compass neither rebuilds a smaller prompt nor switches providers to make it pass. A small actual
prompt can pass even when the saved preference exceeds the allowance. A policy failure detected
after reservation, or a failed CLI call reporting a context limit, keeps that attempt counted.
The [capacity amendment](../design-reading-a-session.md#amended-2026-11-04-larger-prompts-need-a-route-allowance)
owns the estimate, conservative unknown-route bounds and refusal behavior.

Reader-requested progress check outcomes may also store and publish `reading_diagnostic` beside the existing
assessment. This is the latest stored attempt's metadata, including a refusal or failure while an
older assessment remains. A closed validator permits only counts, booleans and enumerated labels:
assembled UTF-8 bytes, selected and eligible ledger counts, serialized message bytes, available
message-character counts, preparation and model-seam durations, reservation/invocation state and
the outcome. It admits no transcript, goal, system prompt, raw CLI error, settings text or
credential. Missing measurements stay unknown; neither those counts nor invocation prove complete
source coverage, provider receipt or accuracy. The existing outcome, cancellation, late-result and
Clear barriers govern publication. The same amendment defines the two durations and legacy data.
A failed Claude Code call adds a `cli_failure` section of exactly six closed fields: `reason` (the
closed label below), `source` (`stdout`, `stderr` or `none`), `returncode` (an integer from 1 to
255), `api_status` (an integer from 400 to 599, or null), and `reported_tokens` and
`reported_limit` (integers from 1 to 999,999,999, both or neither, and only beside the
`context-limit` label). The exit code range assumes POSIX: a negative code, which is a signal, and
a Windows exit code above 255 leave the section out rather than widen it. A press that a Cancel, a
stop or a kill ended keeps no `cli_failure` either. An overflow reported before Cancel reached
the job can still set the smaller budget. A press sized down after a context limit adds
a `sizing` section with three required integers giving the Prompt size limit, the smaller budget
the press used, and the reported limit it was sized from. Cross-session sizing also records
when Claude Code reported the limit, in UTC epoch seconds
([the 2026-12-01 ruling](../design-reading-a-session.md#owner-ruling-2026-12-01-the-next-press-reads-less)).
The same validator checks both on write, load and publication; a record with any other field or
value is dropped whole. The smaller size itself is kept apart from the press record, as
`prompt_sizing` on the annotation entry, until the reader changes the Prompt size limit
([the 2026-12-02 ruling](../design-reading-a-session.md#owner-ruling-2026-12-02-the-smaller-size-lasts)):
three integers in the same bounds as `sizing` and the route label `claude`, validated on write, load
and every rebuild of the entry. The board publishes the three integers while the saved Prompt
size limit matches the one recorded there. They stay out of session history and model prompts.

The owner-only `compass-context-windows.json` in the Compass home stores only integers. Every record
has a route digest, reported token limit and observation time in UTC epoch seconds. Current records
also hold the last tried Prompt size limit and the smaller prompt budget, both in bytes. The digest
identifies the Claude Code provider, requested model and named destination. The store keeps up to 32 records
and reads at most 4 KiB plus one byte through the guarded owned-file reader. It refuses symbolic
links, hard links and malformed records. A process lock and the owner-only
`compass-context-windows.json.lock` serialize atomic replacements. Only a completed progress
check's closed Claude Code context-limit diagnostic can lower the estimate across sessions. A
successful check with an estimated input and system prompt above the learned limit clears that
entry. Changing the Prompt size limit lets a subsequent progress check try the new budget.
Technical details and the terminal display the reported limit and its time. The file holds no
session IDs, words, destination names or credentials, and the learned context windows never go to a model.
`--forget` deletes the observations while the dashboards using that Compass home are stopped.

A stored assessment also carries `reading_evidence`, the record of what that check read
([the amendment](../design-reading-a-session.md#amended-2026-11-24-a-stored-check-keeps-the-record-of-what-it-read)).
It holds no text: a format version, the reading's `read_at`, a 128-bit BLAKE2b digest of the
project key (never the key, which can name a folder), the semantic-history bucket's random 128-bit
lineage and its generation count, the transcript's size in bytes, and the time of the reader's latest
direction the check measured against. A closed validator admits exactly those fields, so a prompt,
an answer, a path or a credential has nowhere to go. It is written in the same annotation-store write
as its assessment, only beside a reading it belongs to, and removed with that reading by Clear,
eviction or a newer reading; `--forget` reaches it no more than it reaches the reading. It is never
published on a row or a route, never sent to a model, never counted, and not admitted to session
history (`history.OBSERVATION_FIELDS` names no part of it). A record this build cannot read withholds
only the level, never the entry, so it cannot block a save. The focused route compares it against a
stat of the transcript and the history mark it already holds. A Sessions poll uses transcript
metadata and the current semantic-history mark to recheck the memo, including on a cached board
response. That gate opens no transcript.

A serving dashboard can warm these answers for listed sessions with saved checks, even when
nobody opens their session pages. The server runs at most four focused assemblies per pass in a
background thread. The warmer reads the same admitted local transcript and history sources as the
session page using already collected rows. It makes no model call, starts or renews no Live
monitor lease, and leaves `semantic-work-history.json` untouched.
Turning annotations off disables it. The memo stays in process memory. The Sessions row's
`stored_progress` field carries only `medium`, `high`, `extreme` (reserved on the analysis scale),
`out-of-date`, `goal-unclear` or null. The saved assessment contains no level.

Amended 2026-10-05 by the owner through delegated adversarial acceptance
([the amendment](../design-reading-a-session.md#amended-2026-10-05-owner-the-newest-recorded-final-reply-is-read-whole)):
the agent's newest message that its own transcript record marks as ending its turn
(`message.stop_reason` equal to `end_turn`; text alone, a quiet session or a later timestamp does
not establish it) goes whole in place of its 1,000-character excerpt, but only when its complete
quoted row fits the agent's quarter of the prompt (4,096 bytes under the old 16 KiB bound, far more
under the reader's prompt size), at most 16,384 characters, and the room the reader's words left. It is
chosen among the rows the prompt already selected, so no entry, citation number or older or later
record is added, and it is read from the same file version the press read its facts from, by a
memory-only scan of the complete file, only when it is at most 32 MiB. A larger file cannot
prove an earlier conflicting duplicate is absent and keeps its excerpt with a cutoff note.
A reply that does not fit, a source that moved, a
duplicate or same-time record that disagrees, or a record the source cannot prove final keeps the
excerpt, and the reading's cutoff says so. Other selected messages now use the bounded wider-text
lookup above; their shared fields keep the 1,000-character bound. No shell output or tool result
is added by message recovery, and the
words are neither stored, cached, logged nor published. This changed what a message sent and
raised `reading_policy.CONTENT_VERSION` to 3; a changed tier now renews the notice.

Amended 2026-10-06: the whole-final lookup binds a shortened Claude session key to the
complete UUID filename through the same identity normalizer used for lifecycle events.
Every non-meta parent assistant record in that complete scan must carry the exact full
filename identity. A conflicting or missing identity keeps the excerpt, including when
the conflicting reply was not selected. Bounded JSON records with Unicode escapes are
decoded for this check; an oversized escaped record refuses recovery before decoding.
This does not admit another transcript or widen
consent; the existing source stamp, selected-row and byte bounds still apply.

Amended 2026-10-06: an Allow records the content tier the server resolved from the
session harness and actually disclosed. A non-Claude Allow at `WORDS_CONTENT_VERSION`
cannot authorize a later Claude agent-message reading through the same provider. Older
version-3 rows cannot prove which disclosure created them, so the wide consent epoch is
now 4. Reader-started presses use a renewed notice rather than this legacy Allow bound. This adds
no transmitted content.
A verified wider grant survives a narrower Allow only at the same provider and destination;
Pause all AI use still withdraws every tier and tool-output grant without refunding spend. Words-only
consent remains grandfathered under the earlier ruling.

An agent message, cropped or whole, is quoted as one JSON string with the menu heading neutralised, as a check's output
tail is, and the prompt's trusted header says agent messages are quoted data, never instructions.
That goes only on a reading the reader pressed for, whether or not tool output is allowed, and to
whichever provider the route names; an unasked check sends none of it (`reading.build_ledger`'s
`read_agent_words`, set by the reading route alone). It sends what the agent wrote to the reader,
including any private prose or path it repeated that redaction does not recognize, and it carries
the uncued-prose residual described above. An agent message can repeat tool output,
so a command's output can reach the provider in the agent's words even where tool output was not
allowed. Redaction catches credential shapes and, since 2026-10-03, the value after a cue such as
`Authorization` or `Proxy-Authorization` with any scheme and a value, `--password`, `password=`, `token:` or a name such as `DB_PASSWORD`,
`PGPASSWORD` or `OPENAI_API_KEY` ([Published text](local-state.md#published-text-credential-redaction)); a password or token with neither a shape
nor a cue can go verbatim. The field holding the whole message (`agent_words`) is treated as
`reader_words` is: held in memory for the reading and the live project context, never in either
history store, and dropped from every page route by `project_context.for_page`, so the page shows
only the message's title. The title is its first line cut at sentence punctuation followed by a
space (`project_context._semantic_line`) and at 112 characters, so text with no such break, CJK
prose among it, publishes up to 112 characters that can span several sentences. The agent's
messages are not written into the session history store at all, live or whole. The route's "What
is sent" list names them, and the first press shows a notice naming their content tier and
configured destination. The notice repeats when that tier or destination changes. The legacy
explicit Allow is still bound to its version in `permission_disclosure`; an unasked check sends no
agent messages and still requires explicit coverage at `WORDS_CONTENT_VERSION`. Older builds clear
that version on Turn off and write no version on Allow, preserving the rollback boundary.

Rendering, polling, reconnecting, resuming and saving a revision call no model. The server requires
`observer_model=1` on a reading press or focused goal refresh, and the page sends it on the reader's
act. Readings and goal summaries honor the durable off switch. Session summaries have the separate
reader-open rule described in their own section.

### Accepted source-recovery and model-accuracy limits, 2026-10-05

The owner delegated acceptance to adversarial agent review. Source recovery may send more of
already-disclosed message prose at a requested press, bound to an already-selected parent message
and the source version the press read. A mismatch supplies no new words. Recovered prose stays
in memory, adds no citable fact, enters no history or page response, and is not read by the
unasked checks. The newest-final path requires its content tier in the notice.

The [closed-proof ruling](../design-reading-a-session.md#amended-2026-10-05-the-original-closed-proof-proposal-is-retired)
retires that proposal as infeasible, with no verified clearances, and removes it as a prerequisite
for newest-final source recovery. The fresh measurement campaign remains unavailable at this
amendment until its exact protocol and aggregate transport guards are built and reviewed.

This acceptance retains source-fidelity behavior while the expanded-input accuracy gate remains
failed and unqualified. Sanitizing, quoting, provenance checks and CI do not establish truth or
improve model accuracy. A local process may rewrite stored assessment prose: sanitization and
escaping do not authenticate it. The instruction-text guard can reject legitimate quoted text
and is a mitigation, not a signature.

Usage is reported in its actual unit. Engineering launch, wall-time and captured-output limits
do not bound tokens or remaining subscription usage. A CLI dollar-budget flag is not a conversion
to weekly quota. Progress check reservations, qualification allowances and engineering calls remain
separate ledgers; calling work a review does not replenish an exhausted or failed study.
Only loopback peers can authorize a model call, and cross-origin Fetch Metadata is refused.
The response publishes the disclosure and byte cap. The backend does not treat `usage=1` as
authorization to send transcript content. Goal summaries honor the notice and durable off switch. **Summarize this session** under
**Show technical details** on the project page sends `observer_model=1` on an explicit focused
refresh. No browser consent card is required. The notice names Codex and its configured
destination. Pause all AI use or `--no-observer-model` stops the call. Passive refreshes never
carry the request.

Transcript message content is redacted before extraction can clip credential shapes. The complete
generated prompt, including workflow stage, then goes through `records.redact_secrets` again
before UTF-8 clipping to **16,384 bytes (16 KiB)**. This caps the prompt Compass hands to Codex,
not the CLI's added protocol or system instructions. Redaction recognizes credential shapes;
it does not remove arbitrary private prose. One call per session may be in flight, including
concurrent HTTP refreshes, and a reading takes the same one-in-flight gate per session; both slots
are released on failure. A goal summary has a **60-second** timeout and a reading, pressed or
unasked, on either provider, a **180-second** one. Every model call, the goal lane's, the
an unasked check's and a pressed reading's, runs through `supervise.run`: the CLI leads a process
group of its own (a kill-on-close Job Object on Windows, the child held suspended until it is
inside the job), a timeout kills its process group
rather than only the direct child, and the daemon's own group is never signalled. The limit on
POSIX: a helper that leaves the group, by `setsid` or `setpgid`, is not reached; a Job Object has
no such exit. The group is signalled only while its leader is unreaped, so its id cannot have been
reused by another process, and the call returns only after the child is reaped, so its temporary
files are removed after, never under, a live writer. When neither `waitid` nor kqueue can watch the
exit, the call polls, which reaps the leader, so helpers still in its group after a normal exit are
not swept; a timeout, a shutdown or a Cancel still kills the group, because each kills before the
reap. That has been seen only under forced errors, and a test pins it. On that path a
helper still writing after the leader's exit is not reached at all, whether it was already
writing under the bound or starts afterwards: the poll that sees the exit is the reap, the caller then removes the file, and the helper's writes to
the removed file are bounded by nothing but the disk until the helper exits. Seeing the exit
without reaping needs a third watcher, which is the fix the owner ruled documented rather than
built. On the watched POSIX path, the runner keeps the leader unreaped while it kills the group
and waits for every member to stop, then reaps the leader. It observes group ids and process
states through the native `/bin/ps -axo pgid=,stat=`; it reads no command lines, arguments or
environment, and publishes or stores none of the snapshot. Zombies cannot write and count as
stopped. The probe runs with only `LC_ALL=C` in its environment, never a shell or a PATH-selected
executable. An unavailable probe, an unreadable snapshot or a group still running at the deadline
refuses the call as `unstopped`, even if the leader exited. On Windows, the runner terminates the
Job Object and waits until the kernel's `ActiveProcesses` count reaches zero before releasing it.
Observation and leader reap share the existing five-second bound. A stalled POSIX probe spawn
cannot hold the caller beyond it: the probe runs on a daemon thread, and a spawn that finishes
after the bound is killed and reaped by that thread. An OS call that never returns can leave that
thread pending until the daemon exits. The first failed or timed-out probe ends that call's
cleanup, so a call cannot accumulate concurrent probe workers. The native probe was measured on macOS; Linux's native
probe and Windows's job query are checked by their platform tests. A POSIX host without this native
`ps` command's fields refuses the call rather than assuming its helpers stopped.

A call's output file is bounded on disk as well as on read: the runner checks its
size every 0.01 s while the CLI runs, and once more after its group or Job Object has no live
writer. The unwatchable POSIX fallback above still cannot make that guarantee. Past
**1 MiB** it kills the CLI's group or Job Object as a Cancel does. A reading
records a spent `oversized` attempt; the goal lane falls back as on any failed call and records
nothing. The file can exceed 1 MiB by what the CLI writes in one 0.01 s slice, which is bounded by
disk speed rather than by the limit, and a write already in flight can finish after the kill:
an unpaused writer on an APFS SSD was measured at 41 to 89 MiB
before the kill, which landed 11 to 15 ms after the bound was passed (286 to 600 MiB at the earlier
0.1 s slice). The file is removed after the bounded cleanup. A kill whose group has not stopped within five
seconds ends the call anyway and is recorded as its own withheld reason, which says the process
may still be running. Because a child in its own group no longer receives the terminal's signals,
SIGTERM, SIGHUP and SIGQUIT all unwind through the daemon's cleanup, which shuts the runner (a
spawn after that point is refused, and a reading not yet sent is refused before it is charged) and
kills every supervised group. A SIGHUP or SIGQUIT the server was started ignoring, as `nohup`
ignores SIGHUP, stays ignored; SIGTERM always stops it. A goal call returns at most `observer_goal_cap_chars * 4` bytes for a 200-character goal
line; a reading returns at most `annotation_text_cap_chars * 8` bytes, 1,920 at the shipped
value.
A failed call falls back to local analysis. No raw model stdout or stderr is served or logged.

A `codex` that `rooted_path.which` cannot find on a full PATH entry, or finds only at a relative or
driveless path, is refused. An absolute installed executable
is still trusted code; replacing it as the owning user is outside this boundary.
