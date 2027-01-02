# Burndown history

Why the rules in this skill exist. Each entry links to the rule it justifies. This file is never
loaded during a run: read it when changing a rule, and add the incident here when a run earns a new
one. Times are UTC.

## Rebuild, 2026-12-04

The skill had grown to 122 KB across nine references; a full run loaded about 90 KB of it on top of
AGENTS.md and memory, and about 17% of it was incident narrative or repetition. Seven of its rules
conflicted with newer rules that lived only in memory. A burndown of a private GitHub project board
(2026-12-01 to 2026-12-04, 80 hours from first invocation to last merge, about 30 hours of active
coordination, 28 PRs) exposed the costs below. The skill was rebuilt as a state machine, stage
cards, adapters, a profile, templates and scripts. The entries under each card heading follow.

## [Stages](SKILL.md#stages) and [run state](SKILL.md#start-or-resume)

- Seven automatic compactions in runs 2 and 3, each about a minute, lost no work because the
  coordinator kept a hand-written HANDOFF log, a ledger and a job table. Each resume still re-read
  about 27 KB. The run directory now holds every ledger and state file, and HANDOFF.md is generated.
- After compaction 5 the coordinator had to `find` the agent rules file again. Templates are now
  copied into the run directory at init.

## [Invariants: frozen scope](SKILL.md#invariants) and [discoveries](cards/reconcile.md#discoveries)

- 2026-11-08: a run shipped all eleven planned issues of a Linear milestone and reported it burned
  down while five follow-ups it had filed into that milestone were still open. The owner corrected
  the claim. Hence the [burned-down definition](SKILL.md#burned-down).
- That board's run 2 started with 4 open issues and grew to 22. Over runs 2 and 3 the burndown filed 28
  issues and closed 31. Adversarial lenses on unbounded surfaces (Git parsing, ten harness stores)
  found two to four pre-existing cases per round, and the old rule put every discovery into scope
  (+86%). Six of run 3's 13 built issues were found by run 3's own reviews.
- 2026-12-04 09:13: the owner asked why the project kept growing instead of finishing, and chose
  "Freeze and finish". Four issues moved off, one review round per PR, introduced findings only.
  Everything then landed in two hours. The scope alarm exists to raise that question with numbers
  before the owner has to.
- Slice 1 of the redesign: 46 pre-existing findings pulled attention into fix rounds.

## [One lens round per PR](cards/review.md#lenses)

- Run 3: 16 lens rounds and 32 reports; 6 rounds were second passes after a fix round judged to add
  "a new mechanism". Second-pass lenses took 1.54 hours of wall clock. A 2026-11-16 second pass did
  find a blocker that a fix had moved rather than closed, which is why the coordinator now reruns
  every lens probe on the base and the fix head after a fix round (positive controls).
- Measured across one five-PR run (AGENTS.md "Calibrating Effort"): adversarial review cost 4h27m
  and 6.9M tokens across 35 agents, 3.5 agents per blocking finding.

## [Arbitrate](cards/review.md#arbitrate)

- Run 3: the Codex lens returned NO-GO in 10 of the 13 rounds it finished; the AGY lens in 3 of 16.
  One NO-GO rested on pre-existing findings only (g1r2), one on a stale base (g7r2), one included a
  finding the coordinator refuted (g4 F1). Lens precision per model is now recorded and shown.
- The separate standard arbiter refuted one of 22 and zero of 17 findings on two redesign layers,
  costing 12 to 15 minutes per layer; it was removed then. Now an arbiter job runs only to reproduce
  blocking findings, and always for full adversarial.
- W2, run 3: the G6 review worktrees were force-removed before the arbiter ran. Lens B's probe
  hard-coded the removed worktree path, so finding 1 went to the builder unreproduced, and the fix
  round fixed a different case. `wt.py remove` now refuses a lens worktree while its group is in
  REVIEW or FIX.

## [Fix rounds](cards/review.md#fix-rounds)

- K8, run 3: the G4 fix round added an out-of-scope `/api/plan-diagnosis` route; a second fix round
  (18 minutes) removed it. The fix-round template now forbids anything a finding does not require.
- Run 3's fix rounds took 8.21 hours of wall clock against 5.60 hours of builds. Fix rounds started
  cold and re-read the branch; they now resume the builder's Codex session.
- 2026-11-06: an inline fix took about 5 minutes against 20 to 45 for a fresh builder round, most of
  it the full suite. Hence small fixes inline.
- Fix rounds produced about one new defect per four fixes on the redesign.

## [Lenses: fresh base](cards/review.md#lenses)

- K5, run 3: the g4r2 lenses launched on a branch two commits behind `main`, because the up-to-date
  check and the launch ran in one command with no gate. Both were killed; an AGY process survived
  TERM and needed a process-group kill. `dispatch.py` now refuses a lens on a head without
  `origin/main` unless `--stale-ok` is passed.
- K6: the G7 second-pass lens said NO-GO on an artifact of a stale base.
- W5, run 2: a lens ran mutation tests inside a builder's worktree until it was stood down. Lenses
  get their own detached worktrees.

## [Freeze while reviewing](cards/review.md#lenses) and [can-stack](cards/land.md#before-opening)

- K7, run 3: G10 was stacked on G8 while G8 was still in fix rounds that changed the same files. The
  rebase conflicted in four files, a builder rebase took 46 minutes, and six WAL subtests then failed
  on the combined tree, costing two more rounds. `surface_lock.py can-stack` refuses a parent in
  REVIEW or FIX.
- The coordinator once rewrote a branch while a builder's suite ran on it; the verdict described a
  tree that no longer existed.

## [Serial surfaces](cards/plan.md#arrange) and [the fingerprint](../../../docs/abstention/README.md#changing-a-runtime-file-in-the-codex-parser-fingerprint)

- Run 3: every branch touching a file in the Codex parser fingerprint had to land alone, with a
  rebase, a dropped stamps commit, a re-stamp and case-source tests on 3.12 to 3.15. After #1281
  merged, #1284, #1285 and #1286 landed strictly in series: 2.5 hours for three PRs. About ten
  re-stamps ran. The plan now maps serial surfaces before grouping, and stamps are regenerated once
  per landing order.
- 2026-11-06: four layers each paid a submit, a CI run and a review, and two pairs merged together
  anyway. Hence one PR per conflict surface.
- 2026-11-12 (#903 to #905): queueing the bottom PR alone and restacking each layer after it landed
  cost a CI cycle per layer that one stack merge avoids.

## [Tag each issue: reachable layer and real payloads](cards/plan.md#tag-each-issue)

- 2026-11-06: the layer that made earlier code reachable without a prompt had its full adversarial
  review find four defects in that code which the earlier layer's two-lens review had missed.
- 2026-11-06: the run's two most expensive defects (a full session UUID looked up against the
  board's 8-character key, and a citation lost outside the context window) passed about 9,000 tests
  and 19 review agents, because every fixture was written by the same hand as the code. Both surfaced
  only in the final walk, costing a fix PR, a CI cycle and about 40 minutes. The same check took
  minutes once `scripts/session_smoke.py` existed. Hence real-payload fixtures and the
  [real-session check](cards/build.md#the-coordinators-part).

## [Admission control](cards/delegate.md#dispatch) and [one full suite at a time](SKILL.md#invariants)

- 2026-12-03 OOM freeze: three Opus agents often ran at once, each running full suites with four
  workers, plus fuzz tests calling real Git, and a fix round's mutant that removed a size bound tried
  to hold about 700 GB before the OS killed it. The machine froze. The suite lock, memory checks
  before dispatch and the mutation rule followed.
- Run 3: load reached 122.53 right after ten worktrees were removed at once (about 35
  SetStoreUpdateService and 32 Spotlight workers), and 139.85 when another session's `go test -race`
  ran beside the owner's dashboard. Only the coordinator's own `sysctl` checks saw it. The supervisor
  now samples load, swap, compressed memory and the top foreign processes every tick, and `wt.py
  remove` pauses between removals.
- On the redesign machine at a five-minute load of about 20 on ten cores, a fourth builder waited
  for a slot; three heavy jobs is the cap. Weighted with an AGY lens as half, run 3 peaked at 3.
- The old delivery card told builders to run the full suite with "no lock", contradicting the rule
  above.

## [The supervisor](cards/delegate.md#supervisor-events)

- Run 3 tracked jobs with a shell monitor under a tool that expires every 30 minutes; it was armed
  24 times in 12 hours. M1: a re-arm pre-seeded "seen" with every job already dead, so a fix round
  that exited between arms was never reported. M2: reports were keyed by label, so a relaunch reusing
  its label would have gone unreported. M3: a rewrite marked a live rebase as reported. Jobs are now
  keyed by pid and start time, and the watcher resumes from a byte cursor.
- M4: nothing read the typical or maximum times; 21 of 56 run-3 jobs overran their typical time
  unnoticed (a build took 90 minutes against 40). The supervisor reports overrun and hang.
- M5: an AGY lens writes its report to stdout, so a truncated file looked complete.
- 2026-11-15: a probe left by the old exec-and-alarm wrapper ran for 3h13m, drove load to 23, and was
  followed by closed-browser and Vite-readiness failures. `capped.sh` kills the process group and
  writes an exit record.
- A Storybook dev server changed process groups, survived a cap and held its port for 74 minutes;
  hence the sweep and the port check in [cleanup](cards/cleanup.md#tear-down-this-run).

## [Content-filter reroute](cards/delegate.md#supervisor-events)

- K1 to K4, run 3: the Codex content filter stopped four jobs (two lenses, a fix round, a second-pass
  lens). The Claude reruns took 18, 69, 9.5 and 26 minutes; one hand-back was truncated, and for the
  69-minute fix round the coordinator committed the fixes. The supervisor now detects the filter
  string and `dispatch.py reroute` relaunches the same prompt on Claude.

## [Delegate sandbox](profile/compass.md#delegate-sandbox)

- The old skill gave Codex `--sandbox danger-full-access` because `workspace-write` refused loopback
  binds. Delegates read pasted issue text, which can carry injected instructions, and full access
  keeps host credentials reachable. The recce-dev copy moved to sandboxed runs with stripped tokens.
- 2026-12-04 smoke on Codex CLI 0.173: plain `workspace-write` refused both `git commit` (the git
  common directory is outside the worktree, and Codex keeps `.git` paths read-only even with
  `--add-dir`) and the loopback bind (`EPERM`). `--approve-for-me` with network on let the bind run
  inside the sandbox and the commit run after automatic review. Codex also ran the user's commit
  guard hook, which failed until `node_modules` was installed; hence `wt.py new` installs it.

## [Check the hand-back](cards/build.md#check-the-hand-back) and [watch the PR](cards/land.md#watch-and-land)

- #1286, 2026-12-04: the G9 builder saw declared checks go missing in `test_summary_source` and
  recorded it as a local-load flake; the coordinator accepted that. Auto-merge was armed in the same
  command that created the PR. The first Quality Gate attempt failed on macOS 3.12 in ten tests; a
  `--failed` re-run passed with four tests passing only on retry, which counted as green; the merge
  queue runs no macOS leg; the PR merged. Every later macOS 3.12 run of that code needed retries
  (#1287). `check_handback.py` now blocks a load explanation in a touched module, and `watch_pr.py`
  arms only on a complete green head with no retry-pass in touched modules and a macOS pass when
  `ci_scope.py` says the change is macOS-sensitive.
- 2026-12-02: with focused modules only, CI found tests nobody had run three times in one run (a fake
  route object, tests sized at the edge of the prompt's room, 23 incomplete fixtures). Hence the full
  dashboard suite once before hand-back.

## [Worktree](cards/build.md#worktree) and [cleanup](cards/cleanup.md#tear-down-this-run)

- W1, run 3: a review worktree was force-removed while its AGY lens was still alive.
- W3: four merged builder worktrees were force-removed in one loop after checking only that the
  analysis copies existed; nothing was lost, by luck.
- W6: ten worktrees removed at once preceded the load spike to 122.
- 2026-11-17: 78 clean worktrees from three earlier runs sat under `.claude/worktrees/` holding 21
  merged branches, and a 20-day-old orphaned `python3` held a full core (load 12 to 4.4 once stopped).
  Every one had been reported at some stop and none removed. Hence the ledger and the census.
- One force-removal pass swept seven worktrees' untracked installs and probes with them; hence
  `--salvage`.
- Builders wrote `HANDOFF-analysis.md` at the worktree root, which made every worktree look dirty or
  needed a copy before removal. Hand-backs now go to the run directory.

## [Stacks](cards/land.md#stacks) and [fix a lower layer](cards/land.md#fix-a-lower-layer)

- Two or three layers per slice: restack work grew with the square of the layer count.
- Six agent restacks in slice 1 prompted `restack.sh`; its first live run kept the fix without a new
  bundle commit. Three restacks on 2026-12-02 left trees byte-identical to verified heads.
- One delegated rebase truncated three files; one failed rebase went through a pipeline that masked
  its exit and opened a PR on the old base.
- A queued layer refused the next link. The sixth queued entry failed `merge_conflict` outside the
  queue's build window and ejected everything above it; five of twelve merged.
- #251 and #252 closed when their feature-branch base was deleted.
- `gh stack sync` printed `Sync aborted` and exited 0 having pushed nothing.
- A nonexistent GraphQL field hid a queue ejection for hours. A single transient `DIRTY` once stopped
  a waiter; two in a row on one head rule that out.
- A `gh pr create` stderr hint once replaced the URL passed to `gh stack link`.
- A standalone terminal fix once rebuilt the page.
- An independent PR touching shared story files sat dirty for an hour after a stack landed.
- `restack.sh` used to commit with the commit hook skipped; it now commits through the hook.

## [Keep the wall clock down](cards/delegate.md#keep-the-wall-clock-down)

- 2026-11-16, a two-layer stack: overlapping review, fix rounds and CI cut the remaining estimate
  from about 2.5 hours to about 1.25.
- A chain script once died before its trigger and left the next layer unstarted; the supervisor's
  events now trigger the next stage.
- Starting a docs layer when only about 17 lines depended on an open slice saved about 90 minutes.
- 2026-11-16: the coordinator found that Claude Code exports `CLAUDE_CODE_SESSION_ID` and Codex
  `CODEX_THREAD_ID` to their shell commands, replacing a lookup procedure.
- Overlapping polling loops exhausted the 5,000-per-hour API limit and blocked a closeout for an
  hour; one watcher per PR.
- Named agents could not acknowledge a shutdown request and piled up; one-shot agents are stopped
  once they deliver.
- One dependency blocked seven of eleven next-slice issues; starting early saved about two hours for
  about 45 minutes of conflict resolution.

## [Models](cards/delegate.md#models)

- 2026-11-15: an owner-named model slug did not exist in the catalog; a run launched with it sat idle
  for twenty minutes. Read the live catalogs.
- 2026-11-14: one milestone with Claude subagents at every stage spent about 1.5M Claude tokens; the
  delegated run that followed kept the session's spend to coordination.

## [Build: probes and stories](cards/build.md#what-the-builder-does)

- A probe under `frontend/` raced the package test's directory copy and ejected #1035 with `ENOENT`.
- A withdrawn reading shown as current led a round with 17 confirmed findings; one story per answer
  state followed. A literal matcher and its old-word test escaped one layer after a sentence rename.
- Three stories failed on transitional geometry in two days; read positions after layout settles.
  Chromium closed around story 842 of 846 until three browser shards fixed it.
- A malformed status cell broke the flaky-ledger parser.
- A newly landed Settings test pinned a sentence in `MANUAL.md` and caught a docs rewrite in CI.
- Four builders stopped on later-layer dependencies before the `Deferred to <issue>` convention.

## [Reconcile](cards/reconcile.md#after-each-landing)

- One Sonnet pass reconciled 17 issues of a slice in dependency order with no rework.
- Slice 1 needed 106 dispatches and 45 worktrees; a round-trip tally showed which round trips
  recurred. The tally is now computed from events.
- Roadmap work repeatedly desynced when closing an issue felt like finishing: a milestone still
  claiming nothing shipped, an item held behind a resolved decision. The receipt makes an
  interrupted reconcile visible ([Linear](adapters/linear.md#reconcile)).

## [Design reference](cards/understand.md#design-reference)

- A refusal found while understanding an issue wastes a deep dive; found while building, a layer.
  Authorization is usually a slash command a dispatched agent cannot run.
- An implementer who skips the named files ships a surface that looks finished and matches nothing.

## [Checkpoints](cards/reconcile.md#closeout)

- Run 3's time went to the shape of the work (fix rounds, serial landings), not coordinator idle
  time: under 11 minutes had nothing running and nothing in flight. Nobody stepped back to look at
  the shape until the owner asked. Fresh-subagent checkpoints read the state, not the transcript.

## [Rebuild review](SKILL.md#start-or-resume), 2026-12-04

Two review lenses read the rebuilt skill before its PR and both said NO-GO. Every finding was in
code the rebuild introduced, and one fix round took them all:

- Dispatch admitted a job and registered it in two steps, with a network call between, so jobs
  started together could all pass the cap. Admission now reserves a `starting` slot under the run
  lock. Duplicate labels raced the same way.
- The supervisor could pause a reused pid's process group and never resume it, treated an unreadable
  memory reading as healthy, and rerouted any job whose log quoted the content-filter text. Each now
  refuses or waits, and a test fails when its guard is removed. Seven of the first tests stayed green
  with their guard deleted; mutants against every guard now turn a test red.
- `watch_pr.py` read only the logs of jobs named like tests, so a retry-pass in the runtime-floor job
  went unread, and a failed download read as clean.
- The suite lock lived in the git common directory. Measured with `codex sandbox` in workspace-write
  mode, that open fails with `EPERM` and a lock in a writable root works. A real `codex exec` run
  also showed that a Codex config with `shell_environment_policy.inherit = "core"` drops custom
  variables, so the delegate's lock path is passed with `--lock`, not only in the environment. A
  lens cannot run `git worktree add` in the sandbox either, so the coordinator makes its base
  checkout.
- Run state had no command that wrote a group's branch, PR, head or next action, nor owner waits and
  corrections, so a resumed coordinator saw empty columns and wall-clock time counted overnight
  waits against the estimate.

## [Re-arm the watcher](SKILL.md#start-or-resume), 2026-12-05

- The watcher exited at 12:52 and was not re-armed. fix-g2 and build-g3 hit their caps at 13:12 and
  13:41 and nobody saw it: about 19.5 hours idle in a run estimated at 5. The rule now says to
  re-arm in the same turn, before replying. The watcher prints a re-arm line as it exits, and
  touches its cursor every poll, so `checkpoint.py status` prints `WATCHER NOT ARMED` when jobs are
  live and no watcher has polled for 30 minutes.

## [Checkpoint keys](cards/reconcile.md#closeout), 2026-12-05

- `checkpoint.py render --key owner-correction:c1` stored the key without its `event:` prefix, so
  the announced `event:owner-correction:c1` stayed due and was rendered a second time to clear it.
  `render` now accepts either form and stores the announced one, and older records still match.

## [Watch the PR: required checks](cards/land.md#watch-and-land), 2026-12-05

- On #1295 a non-required `Audit npm dependencies` job failed on a pre-existing advisory, and a
  relaunched `watch_pr.py` read that one run a second time. The CI-red-twice stop fired while every
  required check was green, and the coordinator had to log it as a correction. Only a check the
  branch rules require now goes red, each failing run counts once per head, and any other failure
  is a `nonblocking_failed` note that never holds the merge. Unreadable rules count every failure.

## [Dispatch paths](cards/delegate.md#dispatch), 2026-12-05

- `dispatch.py` defaulted Codex's `-o` to `out/<label>.md`, the hand-back path the prompts named,
  and the final message overwrote three builders' hand-backs at exit. The CLI's own output is now
  `out/<label>.final.md`, and the builder and fix-round templates name `out/<label>.handback.md`.
- fix-g4a's relative worktree path, typed in a shell sitting in `/tmp/...`, resolved against the
  physical `/private/tmp/...` to `/private/Users/...`, and the launch failed with `ENOENT` after
  taking a slot. Relative paths are now read from the shell's `$PWD`, and a worktree that is not a
  directory is refused before admission.

## [Closeout fixes](cards/reconcile.md#closeout), 2026-12-09

- `watch_pr.py` held #1372 and #1380 for two hours each because `Frontend (macos-latest)` was
  skipped by its lane on a Python-only change, while every macOS test leg passed. A lane-skipped
  macOS job no longer holds a branch; one macOS job must still have run and passed.
- Three Codex launches went out without `--effort`, passed an empty `model_reasoning_effort`, and
  exited at config load after taking a slot. `dispatch.py` now refuses a Codex or Claude launch
  without an effort before admission.
- `wt.py remove` refused 17 clean review checkouts after their groups landed: each held the
  pre-rebase head, and the squash merge left those commits on no remote. A detached checkout a
  finished job of a LANDED or RECONCILED group used now goes.
- #1377 went red in CI on `YourDataCard.test.tsx`, a contract test the builder never ran because it
  ran only the component's story. Builders now run Vitest on each touched component directory.

## [Code repository](adapters/github.md#prerequisites), 2026-12-12

- The Compass for Paseo board tracks every issue in spacedock-dev/compass, while its plugin code
  lands in spacedock-dev/paseo-plugins. The adapter refused any issue outside the checkout's
  repository, and the profile, the landing card and "burned down" all assumed Compass's
  `origin/main` and merge queue. A group now binds a code repository and runs its scripts under
  that repository's profile. A profile `extends` Compass's, so the machine limits and delegate
  arguments stay in one place.
- A profile with no Codex parser fingerprint would have run `surface_lock.py`'s stamp command as a
  bare interpreter waiting on stdin. An empty command now lists no files and runs nothing.

## [Native issue Status](adapters/github.md#understand), 2026-12-14

- A run burned down five GitHub issues (#1410 to #1414) with no Projects board. Work start set the
  assignee and a status comment and skipped the board edit, which was the adapter's only state
  step, so #1410 sat at Todo through build and review until the owner caught it. GitHub issues in
  this organization carry a native Status apart from any board. Measured that day: a PR whose body
  says `Closes #N` moved it to In review, closing moved it to Done, and only a hand-set write moved
  it to In progress. Work start now sets it, and reconcile reads Done back.
- A status comment still said "in review" through a whole fix round, because the adapter said to
  update it only when a PR opened, landed or stopped. It is now updated at every stage change.

## [Parallel stack layers](cards/plan.md#arrange), 2026-12-14

- The same run built its three web-surface layers (#1411, #1410, #1413) strictly one after another.
  #1413 waited about four hours, and by the time it built, the layers below had merged, so it built
  on `main` anyway. The single line of history exists for landing and for the built page, which
  `restack.sh` rebuilds from source. A layer whose source files overlap no lower layer's now builds
  and is reviewed in parallel and is restacked before it lands; landing stays serial.

## [Admission load](cards/delegate.md#dispatch) and [quiet suites](cards/delegate.md#supervisor-events), 2026-12-14

- `dispatch.py` refused a lens at load 16.9 against a limit of 15.0 (1.5 per core on ten cores)
  while swap was 0 MB and 89% of memory was free; the load came from Spotlight's `mds_stores` and
  Chrome. Load alone now refuses only above a hard ceiling of 3 per core; the old limit refuses only
  while memory is short or swap grows. The supervisor's `load_high` event uses the same rule.
- The supervisor flagged `hang` at 20 minutes of silence and near-zero CPU on builders running the
  full suite through `suite_lock.py`: the work runs in child processes and the agent writes nothing
  until it ends, and one sat at 0% CPU waiting on the lock. While a job's process tree holds a live
  `suite_lock.py` or `run_tests.py`, the supervisor now reports `suite_running` once, with the
  silence, tree CPU, process count and suite processes it measured, instead of a hang. The cap
  still bounds the job.

## [Reproduce before dispatch, stop and relaunch](cards/build.md#the-coordinators-part) and [the fix list](cards/review.md#arbitrate), 2026-12-17

- The project 7 burndown dispatched #1685 with two causes, E and F. F had been read from the
  frontend code and never reproduced; rendering the board later refuted it. By then the builder was
  well into F's remedy, publishing the server's step to the board, and both review lenses found it
  regressed records with zero checks and records whose checks appear only in the scan counts.
  Undoing it cost a fix round of about 35 minutes. Every finding handed to a builder or fix round
  now carries a reproduction the coordinator ran, recorded in its task.
- `dispatch.py` could not stop a job or amend its task: the coordinator could wait, or kill the
  process group by hand and leave state saying it still ran. `dispatch.py stop` now ends the job's
  process tree, marks it exited with reason `stopped` and logs the coordinator's reason as an event
  the watcher prints, before the supervisor can read it as a failed exit. `dispatch.py relaunch`
  starts it again as `<job>-r1` on a corrected prompt in the same worktree, so the builder's commits
  and uncommitted work survive. Neither removes a worktree; that stays with `wt.py remove`.

## [Owner rulings](SKILL.md#start-or-resume), 2026-12-17

- `run_state.py correction` was the only way to record an owner decision, so the same run filed
  rulings as corrections twice. The report then counted them as corrections, and each correction
  announces an `owner-correction` event checkpoint. `run_state.py ruling` records a decision under
  `rulings` with an `owner_ruling` event and no checkpoint, and HANDOFF.md and `status.html` count
  rulings and corrections apart.

## [Verify task](templates/verify.md), 2026-12-17

- The same run's real-session verification agent had its task widened three times mid-run, each by
  a new message: first identity binding, then the artifacts it created, then rendering the board.
  The verify template fixes at dispatch what to record for each session (level, reason sentence,
  next step, staleness, withheld reason, evidence time, model calls spent) and how to render each
  surface, and sends anything outside that list to the hand-back.

## [Status comment on a refuted premise](adapters/github.md#understand), 2026-12-17

- Status comments followed the stage, not the state of the work: when a premise was refuted
  mid-build, the issue's comment still described the old remedy until the next stage change. It is
  now updated when the premise falls.

## [Zero-call replay](cards/land.md#before-opening) and [the final check](cards/reconcile.md#verification-issues), 2026-12-17

- The 2026-12-16 burndown of project 7 put its real-session check (#1630) last. It found three
  problems after the work had landed: #1680 (a finished session's own transcript went unread),
  #1685 and #1681. Each cost a full cycle of build, review, fix round, local suites, CI, merge
  queue and another real check: several hours in all.
- Most of that check needs no model call. During the run the coordinator improvised the tooling by
  hand. Replaying real sessions on copies of the Compass home with the model stubbed caught the
  identity-binding and created-artifact questions before any real call. Capturing the board's GET
  answers and rendering its own progress card under jsdom, with every POST refused, rendered four
  cards in about 7 seconds and showed that one finding read from the code was wrong. `replay.py`
  is that tooling, maintained and tested. On 2026-12-17 it reproduced that run's board and server
  lines for its four sessions on 48569dbfc line for line, with 0 model calls, in about 85 seconds
  including the archive's install; with the paseo-plugins panel it reproduced the whole summary.
- The replay's output is what the board says about real sessions, so it stays on the machine and
  the coordinator runs it: delegates run on other providers.
- To fit the card's budget, the land card now points to `watch_pr.py`'s docstring for when a head
  is green instead of restating the conditions.

## [Queue independent groups together](cards/land.md#watch-and-land), 2026-12-17

- The last 60 quality-gate runs (read 2026-12-17) held 18 merge-queue runs, all green, averaging
  11 minutes (14 at most); the push to `main` after each landing ran the portability legs again,
  averaging 18 minutes when green. Project 7's burndown landed eight Compass PRs in four slices
  over two days, and each slice and each later fix paid its own pull request CI, queue run and
  push run. A queue run turns on every lane of every PR ahead of it, so independent groups queued
  together cost one run, not one each. The queue's own settings and push-run coalescing are the
  rest of #1697, outside the skill.

## [Suites sized by lane](cards/review.md#lenses) and [affected modules in fix rounds](cards/review.md#fix-rounds), 2026-12-17

- Project 7's burndown (issue #1692; ten cores, `-j 3`) spent about 25 minutes on each coordinator
  suite run: the dashboard suite (616 s), the scripts suite (702 s) and Vitest, serially through the
  lock. The scripts suite ran on every group. The #1680 fix round ran only the modules it edited,
  and failures in four others (`test_ci_read`, `test_footer_lines`, `test_contracts`,
  `test_terminal_goal`) surfaced only at the coordinator's suite, which cost another round and
  another suite. The #1685 suite ran while lenses read, which is now the rule, restarted at each
  fix round's hand-back rather than once the round is over.
- `sized_suites.py` takes its lanes from `scripts/ci_scope.py`, as `scripts/pre_pr.py` does, and
  fails open. Lanes alone would have skipped nothing on the twelve merges from `b32216009` to
  `efa449f1b`: each turned `python_suites` on, and `frontend` or `contract`. They save on docs-only, Python-only and
  scripts-only changes. The scripts suite also needs a changed path under `scripts/`, `.github/` or
  `.claude/`, or a scripts test that reaches the change. On #1685's diff (`efa449f1b`), 45 of the 75
  scripts test modules reach it (32 through its three runtime Python files alone), so that suite
  would still have run: by this measure it was not wasted. Every file `codex_parser_stamp.py
  --files` lists reaches `test_codex_case_sources` and `test_codex_parser_stamp` by import, so the
  reach check covers the fingerprint rule without naming the surface. Seeds for a skipped suite's
  saving are the 616 s and 702 s above; Vitest has no seed until a run measures it.
- `affected_tests.py`, measured on #1680's change (`a550aedc0`, against its parent; the brief named
  `efa449f1b`, which is #1685's): its 21 non-test files reach 325 of 375 test modules (285 of 300
  dashboard, 40 of 75 scripts) in about 6 s, and the list includes all four modules above. Each of
  those imports `http_api`, `reading` or `project_context` directly, and any one of the six changed
  runtime modules alone reaches all four. The first version followed every import and listed 353:
  the dashboard `tests/__init__.py` imports `support.py`, which imports nearly the whole runtime, and
  a string such as `"reading.py"` matched a module by prefix. It now follows a test's own imports and
  then only non-test modules, and takes a dotted string as an import only when two or more of its
  parts name a module. Direct imports alone list 219 and also catch the four. The runtime is dense:
  `reading.py` alone reaches 316 modules, a leaf such as `footer_lines.py` 88. A fixture
  directory's name counts only under a test directory: `frontend/src/drift/` made every test that
  says "drift" match.

## [Draft PR at hand-back](cards/review.md), 2026-12-17

- Owner ruling on #1693: a burndown opens a draft PR as soon as a group's build hands back, so CI
  runs while the lenses read, and marks it ready after review and any fix round. The order it
  replaced ran the slow checks in series, twice per group: the coordinator's local suite (about 25
  minutes on project 7), review, a fix round, the local suite again, then pull request CI (23
  minutes on average over 60 runs) and the queue. A finding found on a draft costs a second CI run
  in runner minutes rather than wall clock. AGENTS.md "Calibrating Effort" carries the exception.

## [Supervisor events](cards/delegate.md#supervisor-events): `git_config_changed`, 2026-12-17

- The digest hashed the whole shared `.git/config`. The coordinator's own `wt.py new`, `git push -u`
  and `git branch -D` write branch-tracking entries there while delegates run, so on project 7 it
  flagged a docs job and a build that had changed nothing, twice. It now hashes the hooks and the
  whole config except branch tracking: `branch.*.merge`, and `branch.*.remote` when it names a
  configured remote. A first version hashed an allowlist of risky keys instead; review showed it
  missed `diff.external`, `pager.*`, `branch.*.pushRemote`, `remote.pushDefault` and others that
  run code on a plain `git diff` or send a plain `git push` elsewhere, and a URL in
  `branch.*.remote` does the same.


## [Draft PRs that wait](cards/land.md#before-opening), [the replay owner](templates/verify.md) and [a relaunch](cards/build.md#the-coordinators-part), 2026-12-17

- Review of PR #1706 found the cards disagreeing after drafts moved to hand-back. The land card
  still held a group waiting on a serial surface unopened; it now opens its draft like any group
  and waits before `gh pr ready` or queueing, and the review card names the replay gate beside
  `gh pr ready`. The verify template handed a delegate the replay command, which the land card and
  `replay.py` keep with the coordinator; the delegate now gets only its result without session
  content. A stopped job's relaunch skipped the sweep the cleanup card requires after a capped
  kill, so a stale process could hold its worktree.
- The same review measured four script gaps: `watch_pr.py --arm` called `gh pr merge` on a draft,
  which GitHub refuses, so it now waits for the PR to be ready; `sized_suites.py` read a lane the
  profile did not know as off and skipped every suite, where `pre_pr.py` runs the whole list, so
  it now fails open on one (`suites.known_lanes` lists the rest); the paseo-plugins install suite
  skipped every plugin on a `.github/` change, which CI tests on every plugin (`every_dir`); and a
  SIGTERM to `replay.py` left the board holding its port, since it runs in its own session, so a
  stop signal now raises and the board is stopped. The replay now also passes `--no-usage` and
  refuses output inside the panel repository.
- To fit the total load, the cleanup card dropped what `wt.py` enforces itself (the sweep's
  ownership limits, the pid reuse check, the pause between removals) and the review card its
  reason for opening a draft early.

## [Builder rules](templates/builder.md), 2026-12-18

Measured on the open-issues burndown of 2026-12-18, each a recurring cost:

- A page change that grew `react.html` past the bound recorded in the Sample session design record
  failed the gate's build tests on CI. Builders did not know the bound existed, so the coordinator
  raised it after a CI cycle. Builder rule 5 now says to record the growth and raise the figure.
- Builds hit their caps while the hand-back waited on the suite lock; one waited 31 minutes for it,
  another reached its 80-minute cap in the suite. The hand-back is now written before the suites.
- A fix round told no full suite was needed started one anyway and sat 35 minutes on the lock.
- Twice a builder put a failure in a touched module down to load without rerunning it alone, and
  the hand-back checker refused; the coordinator reran it. The agent rules now require it.
- The Codex sandbox denies writes to `~/.npm`, so in paseo-plugins `npm pack` and the install test
  failed with `EPERM` and two builds spent their last minutes retrying. The profile now points
  npm's cache into the run directory.


## [Caps end the whole process tree](cards/delegate.md#dispatch), 2026-12-18

- On the open-issues burndown of 2026-12-18, two AGY lenses (lens-f4-b-r1, lens-w2-b-r1) reached
  their caps and left `unittest` grandchildren running. `capped.sh` killed only its command's
  process group, and a test that starts its child in a new session takes that child out of the
  group. At the cap or on a stop it now also walks the parent links `ps` prints from the command,
  freezes what it finds, and signals each process and each group one of them leads. Where setpgid
  is refused the walk alone does it. `dispatch.py stop` already walked the tree; its test now
  proves a grandchild in another session goes too.

## [Page conflicts](profile/compass.md#restack-values) and [fix a lower layer](cards/land.md#fix-a-lower-layer), 2026-12-18

- The open-issues burndown of 2026-12-18 landed several groups that each grew `react.html`, so
  rebasing one onto a moved `main` conflicted in the built page, its integrity file and the growth
  sentences in `docs/design-sample-session.md`. The coordinator wrote a helper during the run that
  took upstream's built files, rebuilt, kept every sentence `main` had and gave the branch one
  sentence with its net growth against `main`. A branch whose later commit reworded its own
  sentence otherwise kept both after the rebase. `resolve_page.py` is that helper, tested against a
  temporary repository with the build stubbed.
- The page bound is one sentence in the design record now, and the page-size test refuses two.
  `restack.sh` still resolves the record by keeping both sides, which leaves two bounds and a stop
  to re-measure; `resolve_page.py --base <parent>` settles that stop too.
- To fit the full-run load, the build card points to the agent rules for the mutant limit, and the
  cleanup card drops a sentence restating why the ledger exists.

## [Lens b on Compass Python](cards/review.md#lenses) and [the full-adversarial fix round](cards/review.md#lenses), 2026-12-18

- On the open-issues burndown of 2026-12-18, 4 of 4 AGY lenses on Compass Python groups reached
  their caps with no report. AGY's sandbox refuses `setpgid`, so every test that starts a child in
  its own session waited out its full timeout: single-module runs took 15 to 20 minutes and more
  (lens-f4-b, lens-w2-b and both of their relaunches). It was not a deadlock; the main thread sat in
  a `time.sleep` poll. Two AGY lenses on paseo-plugins npm work finished in about 8 minutes. Lens
  b on Compass Python is now Claude, and the delegate card's table says so.
- Every full-adversarial group in that run drew a blocker from a lens and needed a fix round: k3,
  f4, w2, i5 and f11. The plan's estimate now carries one fix round for that tier from the start.
- To fit the full-run load, the review card's note on runs without Codex or AGY moved into the
  delegate card's section on them, and the delegate card drops a reminder to stop one-shot agents
  that the same section and the cleanup card already give.

## [Agent rules](templates/agent-rules.md), [builder checks](templates/builder.md) and [fix-round checks](templates/fix-round.md), 2026-12-18

From the open-issues burndown of 2026-12-18, whose working copies of the templates ran ahead of the
skill's:

- The relaunch prompts for lens-f4-b and lens-w2-b forbade `scripts/run_tests.py -p` for one module
  because its worker pool seemed to deadlock in AGY's sandbox. The later diagnosis found no
  deadlock: the sandbox refuses `setpgid`, so session tests waited out their timeouts while the
  main thread polled. The run's agent rules gained both rules: `python3 -m unittest` for one
  module, and `timeout 600` around each single-module command in such a sandbox, never around a
  full suite.
- fix-f4 ran only the Vitest files it touched and missed `result.differential.test.ts`, a retired
  page's recorded answer, failing on its own change. CI caught it after the PR was queued. Builders
  and fix rounds now run every Vitest file in each frontend directory they touch.
- fix-i5 set `TMPDIR` to the run's scratch directory for its suites. On macOS the runtime refuses
  work directories that share an ancestor under `/private/tmp`, and its locked suites reported 133
  false failures. Lens-w2-a and the w2 arbiter saw the `test_session_outline` cached-native-EOF
  fixture fail under a long `TMPDIR` too. The agent rules now forbid setting it for a suite run.
- i6 rebased a branch that carried compatible parser stamps onto a `main` that had changed
  fingerprinted files, which left its stamps stale. The agent rules now say to take `main`'s copies
  and recompute after such a rebase. The coordinator then applied `--add` to f4 and f8 too, whose
  builds had refreshed only the fixture because the Codex derivation reaches their change, and
  #1733 merged a compatible claim the owner's rule forbids. The rule now redoes the branch's own
  decision instead of always adding entries.
- The builder rule for page growth now gives the sentence's wording, which `resolve_page.py`
  needs to find the branch's sentence.

## [Build](cards/build.md) and [land](cards/land.md) open issues, 2026-12-20

- All 28 reviewed groups needed fixes. The median fix round took 50 minutes against 30 for
  the build. The [builder](templates/builder.md#check-against-the-base) and
  [fixer](templates/fix-round.md#check-against-the-base) now check the five things lenses kept
  finding before handing back, including guards a reviewer could remove with every test green.
- [Fix rounds](cards/review.md#fix-rounds) ran about 320 of 330 modules from the affected list,
  then ran them again in the dashboard suite. They now run edited modules while working.
  The [scripts suite](profile/compass.md#checks) cost another ten minutes on fingerprint edits.
  The case-source module checks the frozen packet against the current stamp. Run it and the
  stamp helper's tests for fingerprint edits. Run the full suite for a change under `scripts/`.
- Each fingerprinted branch collided with the last one's fixture and lost its stamp commit on
  rebase. The [coordinator](cards/land.md#final-heads) now stamps after the final rebase, using
  the builder's caller trace. Two independent edits in one [merge group](cards/land.md#watch-and-land)
  would match neither stamp, so they queue separately unless they land as one stack.
- Twice the coordinator overrode the [surface lock](scripts/surface_lock.py) because the fixture
  alone put a ready PR behind a stack still in review. The [profile](profile/compass.md#surfaces)
  keeps shared source files in plan order and lets branches pass when only the stamp overlaps.
- The shared `/private/tmp` ancestor cost this branch 243 false failures on macOS. The
  [build card](cards/build.md#what-the-builder-does) now repeats the suite workdir warning.

## [Supervisor events](cards/delegate.md#supervisor-events), [the hand-back check](cards/build.md#check-the-hand-back) and [worktrees](cards/build.md#worktree), 2026-12-23

- Fix rounds running mutation tests in child processes read 0% CPU across 15 processes and were
  reported as hung. A finished child takes its CPU time out of a sum, which can hide the next one's.
  CPU is now counted per process, and worktree writes count as work. A busy builder was also reported as spinning. The CLI is itself
  a child of the cap wrapper, so "a child is busy" proves nothing; a busy job that keeps starting
  processes raises no `spin`, and one whose processes never change still does.
- A merge job reached its cap with its commits made and no hand-back, and looked like a crash. The
  exit event and HANDOFF.md now list what a capped job committed since it started.
- Two hand-backs with no failures were refused because a module they listed as rerun alone is called
  `test_harness_contention`. Test and file names are no longer read as blame, and the line must
  report a failure too.
- `wt.py new`, run from inside a worktree, nested the new worktrees in it. It now resolves the main
  checkout through the git common directory.
- `run_state.py group` stored `issues=1,2` as text, and `report` crashed on a single number.

## [Scope by number](SKILL.md#invariants), [landing reviews](cards/reconcile.md#after-each-landing) and [finish](cards/reconcile.md#closeout), 2026-12-23

A redaction board went from 12 issues to 32 and took 42.5 hours. The first 12 were done in 22.

- 18 of the 20 added issues were older gaps the run's own reviews found. The coordinator planned the
  backlog onto the board being burned down, then took a standing "take your recommendations" as
  leave to build it. `admit` now needs the owner's words about the issues by number.
- Scope was typed in once. The run ended with 32 closed and a recorded count of 0, so `scope_alarm`
  had nothing to compare. Counts now come from the groups.
- The one midpoint review ran five hours late, and nothing was scheduled for the last 21 hours, while
  the same defect (a longer mask removing the evidence a later step needed) came back in at least
  five groups. A review is now owed every third landing, and a build waits for its answer.
- Raising the estimate from 16 to 28 hours moved the overrun stop with it. It is now held to the
  first approved estimate plus hours the owner agreed to.
- AGY caught 1 of 7 confirmed blockers there and 3 of 11 in the run before. The drop rule, replayed on both
  runs, stops it early and keeps Codex and Opus in the redaction run. It requires more misses than
  catches because two misses alone would have dropped Opus, which had caught six.
- Three "why is this taking so long" messages were logged as rulings, which raise no checkpoint.
- The run was reported finished with the closeout review and the docs marker both skipped.
- [Planning](cards/plan.md#load-the-scope): the board had no milestones and a goal with no end.
  Of six boards, the one planned with a finish line, milestones and discoveries kept out (30 issues,
  user docs) gained no issue and closed the same day.
- The supervisor reported an arbiter as exited one second after it was dispatched, because its process
  list was read before the job started. It now asks about that one process before reporting an exit.
- The closeout review, run late, found what nobody had read: four pushes to `main` with real test
  failures while landings continued, one issue closed with a named case not delivered, and the last
  change merged after its second reviewer timed out.

## [Two lenses](cards/review.md#lenses), [five-layer slices](cards/land.md#stacks) and [no wait for macOS](profile/compass.md), 2026-12-24

A 24-issue board of module splits took 17.2 hours against an estimate of 27.

- About 5 hours went to finished work waiting to land, much of it for macOS runners. macOS jobs are now
  optional, and `watch_pr.py` no longer waits for one. It still holds a merge for one that ran and failed.
- Four third lenses took 147 minutes and blocked nothing. On both groups where the arbiter confirmed a
  blocker, one of the first two lenses had caught it and the third said GO. All four ran on the same
  model as lens a, so a third model family is still untested.
- Ten of 16 groups touched fingerprinted files. They were planned to land one at a time, and were
  restacked nine hours in. Stacks of five landed in 27 minutes, so a slice may hold five.
- Of 15 fix rounds, 14 were never dispatched as jobs, so they had no cap and no recorded time.
- At closeout `wt.py teardown` refused 41 finished review checkouts. It knew a landed group only as
  LANDED or RECONCILED, and closeout had moved every group on to CLOSEOUT. It now goes by
  `landed_at`, for every job that used the checkout: groups can share one, and one can be reopened.
  Eight were base checkouts in a lens's probe directory, which no job named as its worktree.

## [Worktree](cards/build.md#worktree) and [dispatch](cards/delegate.md#dispatch): what the board showed, 2026-12-24

After the module split run, Compass's Needs you page listed 17 of its workers. None needed anyone.

- Six said "Ended with uncommitted work". The coordinator had copied a checking script from an unlanded
  pull request into each worktree and told the builder never to commit it, so no hand-back could be
  clean. `dispatch.py` now refuses a group's first builder beside untracked files.
- None was linked to the session that launched it, though Compass reads `COMPASS_PARENT_SESSION`.
  `dispatch.py` now sets it. It names no parent when both harnesses' session variables are present.

## [Fix rounds](cards/review.md#fix-rounds) and [redesigns](cards/understand.md), 2026-12-29

A 30-issue run took 19.8 hours of work against an estimate of 9. It closed 29 issues, and its two
redaction groups used 53% of the delegate minutes.

- Both redaction groups replaced their design after review. The first reached a last step that can only
  mask after a 200-minute build, two reviews and an arbiter. That step now comes before the build.
- The second group used the same last step and still leaked: a login nested in a header key, hidden on
  `main` in 100 of 100 tries, was readable in all 100. Thousands of random comparisons had passed,
  because no generator put one kind of hidden value inside another. The templates now ask for that.
- The templates already asked for the reverse regression, and rules that caught too much came back in
  four groups. A table row for each rule replaces the general instruction.
- The card forbade a second lens pass. A fresh lens after each redesign was run anyway, and found three
  reproduced blockers on one group and that leak on the other.
- One group had two fix rounds and `fix_rounds` read 1, so the stop on a second round never ran. Only a
  move to FIX counts a round.
- A redesign removed one group's reason to wait for another. It started 178 minutes later, with
  delegate slots free for about 83 of them.
- One change made a nightly-only check 2.2 times slower. It passed its limit on the first nightly after
  the merge, because no pull request or queue run includes that check.

## [Stops](SKILL.md#stop-and-ask) and [model text](templates/builder.md), 2026-12-30

A 15-issue run closed 13 issues in 8.8 hours of work against an estimate of 7.

- An arbiter said NO-GO on both full-adversarial groups and neither stop showed. `checkpoint.py` looked
  for the tier `full`, the run recorded `full-adversarial`, and the test used the same wrong name as
  the code. Both names count now.
- A second fix round, 42 minutes, went to a key that `main` hides and the branch sent to a model, in 88
  of 588 shapes. Every comparison had stopped at the board's answers, and the prompt filters those once
  more. The templates already asked that model text agree; they now say to search for later filters.
- The profile said a missing parser stamp turns only merge groups red. The pull request was red too, and
  that hid whether the same run had other failures.

## [Prompts](templates/builder.md) and the [hand-back check](scripts/check_handback.py), 2026-12-31

A nine-issue run took 9.5 hours of work against an estimate of 7.5 and closed all nine.

- A rule for hooks that arrive late was tested for some orders and missed others, which cost a second
  fix round. The templates asked for "the late arrival"; they now ask for every pair.
- A fix round touched only `compass/`, skipped the scripts suite as told, and turned CI red on a script
  test that guards the shipped folder. That took about 9 minutes and a CI cycle; the two modules take
  47 seconds.
- A reviewer removed the check that ends a loop, and the run reached 18 GB before it was killed after
  20 minutes. The rule named only caps. `ulimit -v`, the usual guard, is refused on macOS.
- The hand-back check refused "Nothing passed only on retry" as a flake, and the coordinator deleted the
  sentence to pass. The check now reads it as no flake, unless an exception follows.

## [Running jobs](cards/delegate.md#supervisor-events) and [refusals](templates/agent-rules.md), 2027-01-02

A run that halved test times had jobs of an hour or more, and the owner asked for checks while they ran.

- Waiting for a hand-back hid problems for up to 75 minutes. The watcher slept 28 minutes when nothing
  happened, and a Claude job's log is empty until it ends, so there was nothing to read. It now wakes
  every 20 minutes, and the card says where the commands are.
- A safety guard refused commands that named a test file. One job dropped those files and said so,
  which is what the rule now asks of every job.
- Tests that patched a small limit passed with the shipped limit broken. The testing guide now asks for
  one test on each side of the real value.
