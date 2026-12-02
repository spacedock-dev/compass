# Reading a session's record in pages

A week-long session can leave only one prompt inside the 400,000-byte transcript
tail because images and tool output fill that allowance. The record list needs a
reader-requested backward page, independent of the durable semantic history.
Opening the session requests its newest fifty entries. Each Show more press asks
for another page. The server retains no page or transcript bytes between requests.
The [runtime architecture](design-runtime-architecture.md#r-1-one-responsibility-per-file-and-the-launcher-owns-none)
owns module placement and dependency direction.

## Route contract

`GET /api/session-record` takes `project`, `session` (`harness:sid`), `limit`
(default 50, clamped to 1 through 50), and optional `before`. The handler applies
the project-context loopback, origin and bounded identity guards, matches exactly
one collected session in that project, and resolves its existing transcript.
It requests no model, analysis, workflow evidence or whole-message text.

The response contains `session`, `entries`, `next`, `reached_start`, `bound`,
`scanned_bytes`, `kinds`, and `state`. Entries are the existing semantic facts,
ordered by descending `at` and ascending `fact_id`, at most `limit`. They use
the same fact builders, redaction, 112-character title ceiling, copied-correction
marking and `for_page` removal of server-only fields as project context. Merge
them by `fact_id`. `kinds` is always `["user_message", "agent_message"]`:
checks and workflow facts remain in their bounded project-context sources.
Claude pages include user and top-level agent messages. Codex pages include user
messages; the existing `AGENT_MESSAGE_HARNESSES` builder does not admit Codex
assistant records. This route does not expand that builder's content contract.

Each message entry also carries `ordinal`, its fixed number: its rank among every message in the
session, oldest first. It is published only when the message index has read the transcript to its
end, and an entry the index does not hold carries none. The [fixed positions](#fixed-positions)
section owns how it is computed.

An `ok` page has a non-null `next` until it consumes the record down to byte zero.
`reached_start` is measured by consumption, including the oldest line, rather
than defaulted from an empty result. `bound` is `bytes` or `time` only when the
scan stops short of both the requested count and the start. An image-filled
page with no entries can still have a continuation. `scanned_bytes` counts the
file bytes read by the page reader, including verification reads when a Codex
rollout grows. It excludes the ordinary collection used to match session identity.

`state` is `ok`, `stale`, `unsupported`, or `unavailable`. Other harnesses are
unsupported. Unknown or ambiguous project/session matches and missing sources
are unavailable. Non-ok responses carry no entries or continuation and report
`reached_start: false`; they have established no record boundary. A client must
discard its cursor on `stale` and restart at the newest page. It must not retry
unsupported or unavailable responses as empty records.

## Byte cursors and allowances

Configuration owns `RECORD_PAGE_MAX_BYTES` (64 MiB) and
`RECORD_PAGE_MAX_SECONDS` (5 seconds). Both were 16 MiB and 2 seconds until 2026-10-13, when the
owner raised them to match the press's own 64 MiB read: a page that has to cross a screenshot-heavy
stretch to reach what a reading cites then needs fewer requests. Reads use 64 KiB chunks and stop after
finding the requested count, without scanning the rest of the file. The time
allowance is checked before each chunk and each decoded line. A blocking local
filesystem operation or a single decode must return before that check can run
again; the allowance is not an operating-system I/O cancellation deadline.

The opaque cursor is authenticated with a random key owned by this server. It
names a source identity digest, device, inode, the latest observed size and
modification time, backward offset and boundary-discard flag. Length, charset, authentication,
canonical encoding, integer range and offset range are checked before seeking.
The key carries no session information and no page cache; restarting the server
invalidates old cursors. Cursors do not contain a filesystem path or message text.
Another file, a replacement, a shorter file, or a same-size modified file answers
stale, including shrinkage after an earlier append. Append-only growth preserves
the original snapshot end and keeps new records out of older pages. When a Codex
scan has already read bytes just before the continuation offset, the cursor also
carries their length and a keyed digest. The next page checks them in its first
ordinary chunk read. A mismatch answers stale even when the file has grown.
The cursor can attest up to one chunk of overlap. Bytes outside that overlap
and cursors issued without a digest rely on the harness's append-only contract.
A retry at the same offset and with the same discard flag retains that proof
if the read already verified the overlap.

After scanning a Codex page, Compass reopens the named source under the same
admission rules. This catches a replacement behind an unchanged symbolic link.
If the file grew during the read, Compass rereads the scanned chunks without
buffering and compares their digests. A page can publish those matches once the
admitted source has the same stamp before and after the entire reread. Further
growth during verification requires another pass within the remaining byte and
time allowances. A digest mismatch or a failed source check returns `stale`.

The Codex scan normally reserves half the byte allowance (32 MiB) and the last
tenth of the clock (half a second) for verification. A long reread leaves bytes
and time for a shorter proof. When a scan reaches its decoding deadline and the
checkpoint with the newest titles covers at least half the scanned bytes or
already holds every available title after an empty prefix, verification starts
with that checkpoint. It can return the titles with `bound: time` and a
continuation. Sharing a verified empty prefix with the title checkpoint leaves
both proofs inside the remaining request clock. When a shorter checkpoint
already holds titles, a longer attempt leaves time to verify that checkpoint
from a fresh stamp.

A checkpoint can return the first group of complete entries or advance the
cursor through a stretch with no titles. The reader remembers the first
boundary that advances the scan and keeps empty checkpoints at doubling byte
counts up to the first MiB. If an append interrupts a checkpoint with titles,
it can retry within the remaining allowances before returning an empty page.
When separate rereads would put the only proof with titles over budget, the
reader verifies the empty prefix and extends that reread while the source stamp
holds. It checks the stamp again before spending the bytes for a fresh empty
read and charges each chunk read once. Every retry starts with a fresh source
stamp, including after an attempt runs out of time. An empty checkpoint carries
`bound: bytes`. If no proof fits the remaining allowances, the page is `stale`.
Claude pages use the full allowance for the scan and require an unchanged path
stamp during it.

Chunk-boundary fragments are joined before decoding. A chunk with no line boundary in it is held and
joined once with the others when a boundary or the start arrives; joining each one as it was read
re-copied the growing partial line every time, so a single 20 MiB line cost 1.8 seconds and a 65 MiB
line spent the whole 5-second clock at 33 MiB, which would have left Show more retrying the same line
without ever discarding it. The first chunk of a Codex page checks the last byte of
its captured range, including when a cursor resumes a page that ran out of time
before reading that byte. A pending discard from the cursor takes precedence. If
the last byte is anything other than a newline, the page skips the last line even
if it already parses as JSON. At a byte-bound stop,
the unconsumed boundary line is reread with the next request's fresh allowance.
A single line larger than a whole allowance is skipped through its delimiter,
across as many requests as necessary, so a large image cannot trap Show more.
When a Codex cursor already carries a discard, verified chunks inside that line
can advance the cursor with the discard still set.
When a Codex page begins by scanning a long record, it can pause early and
keep the fragments. A quiet source can use the full 64 MiB allowance to finish
the line. If the file has grown at the pause, Compass can first prove the
fragments, then finish reading under the same stamp within the remaining
byte allowance and the original scan deadline. Further growth requires a fresh
proof when it fits. If growth has already required a proof and the resumed scan
would skip the unfinished line, the page returns `stale`. A press keeps its own
16 MiB line limit. Pagination
follows file order and sorts each returned page by time; it does not sort an
unread portion of a transcript whose timestamps disagree with file order.


## What a Codex page proves

This design is for review before another paging change. The reader should see the titles and
continuation that Compass can account for, or be asked to start again when the source changes.
The proof covers one request. The cursor carries a smaller claim across requests.

### One stable source state

Call the request's starting offset `E` and its returned offset `R` (zero at the start of
the record). A page accounts for `[R, E)`. Its proof covers the full chunks used to make that
decision, including any bytes below `R` used to find a line boundary or sign the next cursor.
A checkpoint chooses a shorter initial stretch of the backward read. Its entries, offset,
discard flag and overlap all come from that same stretch. An empty checkpoint can move the
cursor past verified bytes that produced no entries. A timeout at the same offset claims zero
progress. Invalidating a candidate does not refund the reads charged to it.

A stamp records device, inode, mode, link count, owner, group, size, modification time and change
time. Compass checks the name and reopens the source through the same file-admission rules.
On a quiet read, the admitted source has the same stamp at both ends of the scan. If the same
file grows, the scan's per-chunk digests must match fresh reads under one stamp, checked before
and after the proof. A long-line extension can build on a proved prefix while that stamp holds.
If the source grows again, the proof starts over for the chosen range, including extension bytes
if the page uses them. A stamp change during a proof invalidates the attempt, even if its last
digest matched. Compass can try a shorter checkpoint under a fresh stamp. A digest mismatch in
an attempted proof returns `stale`. These are checks of file identity and observed bytes. The
source can change after the last check.

The cursor signs the source identity, device, inode, observed size and mtime, offset and discard
flag. When the last scan chunk contains bytes immediately below `R` that the page already read,
a version-2 cursor also signs their width and keyed digest. The witness is `[R - width, R)`,
at most one 64 KiB chunk. The next request checks it in its first ordinary read. Version-1
cursors can resume using identity and stamp checks. With same-inode growth, those checks and the
overlap leave the rest of the old file to Codex's append-only contract. Newly appended bytes
above `E` stay out of the older page. A fresh, coherent read of older bytes can still observe
an edit outside the witness. Its page proof alone cannot tell what those bytes used to say.

### What main returns

These synthetic probes ran on `0bedfda7a`, which includes both paging changes.
`stale` below means no titles, no cursor and no claim to have reached the start. Simulated
clocks count the read that crosses the deadline because the check runs between operations.
The earlier review rounds explain why the current choices survived.
[#1197](https://github.com/spacedock-dev/compass/pull/1197), [#1202](https://github.com/spacedock-dev/compass/pull/1202)

| Input | Main | What the result can say |
|---|---|---|
| Quiet scan or repeated quiet polls | `verification_attempts=0` across three polls | The original and final stamp match. There is no second byte read for verification. |
| Append during scan, including two appends at chunks 256 and 270 | `ok titles=['Read step 2.'] cursor=True next=['Read step 1.'] bytes=35389440` for two appends | The proof establishes the original range at a later stable stamp and keeps the fitting title on this press. |
| Append during proof with room to retry | `reverify`: `ok titles=[] cursor=True next=['Read step 2.', 'Read step 1.'] bytes=67108864` | With writes at physical reads 256, 768 and 980, a fresh shorter proof can move the cursor. The next presses recover both titles. |
| Append during the last chunk of a 32 MiB proof | `state=stale cursor=False entries=[] read=[33554432, 33554432] charged=67108864 writes=['end of scan', 'end of long reread']` | Both writes fired. A fresh proof needs more bytes than this request has left. |
| Rewrite or truncate and regrow at the byte edge, including an edit after its chunk matched | `state=stale cursor=False` for rewrite plus growth and truncate-regrow at the penultimate read. Final-read rewrites and truncate-regrow also return `stale`. | Growth and earlier digest matches leave the final stamp unresolved. W4's rejected fallback reused the earlier stamp and returned an empty cursor in both penultimate-read cases. |
| Append at the long-line pause, then quiet or another append as the extension finishes | With a 4 MiB cap, `quiet ok ['Read step 1.'] cursor=False bytes=2298714`, then `append ok ['Read step 1.'] cursor=False bytes=3548852` in the second variant. | The first append comes before prefix verification. The quiet extension shares the proved stamp. The second append comes before the final stamp check and needs a fresh proof through the extension. Both reads reach byte zero. |
| Rewrite in the prefix or after the extension has read a title, with growth | The actual long-line extension returns `stale [] cursor=False` at 2,364,250 and 3,548,852 bytes respectively. The historical `extension` schedule also returns `stale`. | The proof includes the bytes the candidate uses. The rejected #1202 extension proved its prefix only and its next press showed `Edit step 2.`. |
| Same-size edit, plain truncation, replacement, symlink swap or failed admission during a scan, proof or extension | The historical source guards pass. The actual extension returns `stale [] cursor=False` for truncation, replacement and symlink swap. | An incompatible stamp or failed reopen stops the page. Reopening also checks for replacement of a target behind an unchanged link. |
| Rewrite plus growth during proof, at a lower offset than the returned range | `reverify rewrite-grow`: `ok titles 0 offset 53084436 edit 52953374`. Both older titles still appear on subsequent presses. | The shorter checkpoint is stable over the bytes it claims. The edit is below its proof and overlap, in bytes the discarded longer candidate had read. |
| Pure append between requests, including old version-1 cursors and discard cursors | The busy walk reports `seeds=100 pages=2460 empty_pages=1694 exact_title_order=True strictly_decreasing_offsets=True byte_cap=True`. Both legacy cursor variants reach `Read step 1.`. | The signed offset holds the older page in place. The discard flag can cross chunks inside a line it was already discarding. |
| Between-request same-size edit, shrink or replacement | `stale` in source guards, including shrink after a previously observed append. | The cursor's identity and stamp rule rejects the new source. |
| Between-request rewrite plus growth inside or outside the overlap | `first 458 stale []`, `last 575 stale []`, `outside 457 ok ['Read step 1.']`. The older-title edit probe prints `ok titles=['Edit step 1.…']`. | Edits at either end of the witness get caught. Just outside it, an older page may show edited text. |
| Time stops before the first overlap read, or after it but before advancing | The zero-read test keeps the original cursor. After a read, `cursor_versions=(2, 1)`; the first result is empty and a later press returns `Edit step 1.`. The mid-line probe reports `p2_offset_eq=True`. | A retry at the same offset is honest about progress. Dropping the witness gives away a check Compass already had. |
| Partial last line, chunk boundary, long reasoning or image line | The HTTP replay has `partial_visible=False`. With an append after every scan, the 34 MiB reasoning probe reaches `Read step 1.` on press 1 at 52,428,972 bytes. Both quiet 34 MiB image pages and the growing image title pass. An unfinished 49 MiB line after growth returns `('stale', None)`. | Join a line before decoding and wait for the ending newline. An unfinished line can be retried at the boundary or deliberately discarded when it exceeds a whole allowance. A continued discard is already authorized by the cursor. Growth that takes room away from finishing a line can require a restart. |
| Proof deadline near a title | Eight scan reads and three proof reads return `['Read step 2.']` at 4.68 s. The two shared-prefix probes keep their shorter titled checkpoints at 4.89 s. The paced 280th-chunk append returns the title on the first press. | Time reserved for a shorter proof can preserve a title. An empty result can advance only through a checkpoint whose bytes were proved. |

### Where to spend another proof

Keep the final-chunk append (`DRC-5670`) stale with today's budget. At the measured
64 MiB edge, a correct recovery must take a fresh stamp after the write and reread at least the
bytes for the chosen claim. The smallest advancing checkpoint on this fixture reports
`first_checkpoint_bytes=131072` and `overlap=65536`. Those two reads cost 120 ms at the
deadline probe's injected 60 ms per read, plus the reopen, hashing and final stamp check. A
checkpoint that short can prove its own boundary but misses the final-chunk test's rewrite
three chunks from the end. To keep refusing rewrites anywhere in the interrupted proof, the
smallest change to the model is a fresh comparison over the whole observed range before
allowing a continuation. That adds 32 MiB for this fixture. Truncation, replacement and final
stamp checks still apply. The existing shorter fallback remains valid for its narrower claim
when its proof fits.

A fixed reserve can move the scan or proof boundary and defer a title that fits today. The
arbiter's two reserve sizes turned the 64 MiB first-press title in `edge_bytes` into empty pages
at 41,877,504 and 28,792,149 bytes. They also finished before the scheduled final-chunk write.
A probe must verify that the fault still fires at the end of the actual proof. Raising the byte
cap could buy a retry at the old boundary. Growth at the new cap can exhaust that allowance
again. Moving the scan deadline also risks the 34 MiB line and the titled deadline checkpoints.
The last W4 trial stopped stale on all three long-line presses and spent nine rereads on the
eight-chunk clock fixture, returning empty at 5.04 s.
The W4 fallback that published an earlier checked cursor after a later stamp change admitted a
rewrite and a truncate-regrow. Forwarding the original token when no read fits makes no new
claim about the stamp. Any advancing cursor needs a successful proof after the change.

Preserve the overlap at an unchanged offset (`DRC-5681`). If the request validated the old
witness and the successful candidate still covers it, carry that exact width and digest with the
same offset and discard flag under the checked stamp. If the first read never fit, return the
original cursor as main does. Keeping the digest costs zero extra file bytes and no reread of the
overlap. The cursor still needs its ordinary signature. Test an intervening append, a shrink
after a refreshed stamp, the zero-read stop, both legacy cursor shapes and discard progress.
Any witness on an advancing cursor comes from bytes at its new offset.

State the limit for edits outside the witness. The reader wording proposed for Activity is
"Older pages assume Codex only adds to the record. Compass can check a small stretch of bytes
it already read at the page boundary." A wider witness could carry a digest of more bytes the
first request actually read. Each extra byte it covers would have to be checked on resume, with
up to one extra chunk read per 64 KiB of added coverage plus hashing. The one-byte-outside probe edits a byte the
previous scan never read. Covering it needs read-ahead on the first request and matching reads
on resume. Arbitrarily old bytes require a trusted snapshot from the writer or a digest of the
entire older range at issuance and resume. That range can exceed 64 MiB before the page even
starts. A blanket stale response on growth would reject the ordinary append and legacy controls.

Keep the claim for the edit before the published range local to the returned checkpoint. The
empty page in the probe may continue under that claim. If the intended contract is to refuse an
edit anywhere the request already observed, require a fresh match of every scanned chunk under
the final stamp before returning any advancing cursor. This includes chunks from a candidate
the page has abandoned. That costs a reread of the whole observed range, up to 32 MiB in the
ordinary scan and more with a long-line extension, plus the reads and hashes before the clock
expires. Stay stale if that stronger proof cannot fit. Requiring it would remove shorter
checkpoints from busy walks, and can turn deadline and long-line controls stale. For changes to
unread bytes, the same between-request limit applies.

### Probes for the next paging change

Run both revisions with the same synthetic files, cursor key, limits and write schedule. Record
state, ordered titles on the first press and on follow-up presses, offset and discard flag,
source stamp, physical bytes versus `scanned_bytes`, and elapsed time. Check every scheduled
fault actually fired. An empty cursor can pass a progress check only if it advances over proved
bytes. Keep an explicit zero-progress expectation for deadline retries.

- Run W4 `late_append`, `during_extension`, `between`, and the #1202 phase fault probes.
  Place append, rewrite plus growth, truncation, truncate-regrow, replacement and symlink swap
  during scanning, across the real long-line extension, and in proof or reproof. Place edits
  ahead of and behind the verifier, including the last chunk. Run `extension`, `reverify`
  with append and rewrite-grow, `overlap-time`, `b-midline`, `outside`, and `outside-edge`.
  The same-offset probes on main lose the witness. A fix must keep the width, digest and discard
  flag at that offset and make the edited follow-up stale. An append-only follow-up must still
  work, and shrinking below the updated size must read stale.
- Run `edge`, `quiet-then-append`, `two-appends`, `long-line-growth`, `line-clock`,
  `deadline` and `deadline-real`, `deadline-growth`, `shared-clock` and `b-shared`. Keep
  the W4 clock, byte-edge, discard, and two checkpoint reproductions. Exercise the quiet and
  growing 34 MiB image, 49 MiB growing-line refusal, oversized discard continuation, zero-clock
  resume and partial tail. A fitting first-press title must stay on that press.
- Run the 27 historical source and deadline controls. Check that the deadline checkpoint test
  catches `attempt_clock`, `no_checkpoint_time_reserve` and `skip_refresh_before_on_deadline`.
  Exercise the final stamp and growing-line discard guards with injected writes.
- Replay the 17 MB HTTP fixture and the 100-seed busy walk. Require zero unexpected stale pages,
  exact titles once and strictly decreasing advancing offsets. Check both main-issued version-1
  cursors, a current version-2 cursor, all 21 Codex capture files, image, skill, fork and resume
  shapes, the 2,625-character prompt, a legacy saved revision and three quiet polls with no
  verification rereads. Compare Claude paging (8 cases) and `scan_source` (5 cases), including
  visited bytes.
- Run the Activity refresh burst (52/52 titles) and buried-title refresh (2/2). Compare empty
  older pages with and without refresh. Main rewinds 7/7 with refresh and 0/5 without it.
  W4's attempt to keep the old cursor skipped titles in both burst and buried fixtures. The
  browser's choice of continuation matters alongside the proof the server issues.

## Shared reads for Intent actions

`scan_source` shares this reader's chunks, line boundaries and regular-file
identity checks with the direction and prompt lookups. It has no cursor, retains
no page, and supplies each complete line to a private visitor inside the clock
allowance. Unlike a page cursor, an Intent read requires the exact stamp to remain
unchanged, including size. It never stops at the first match: a conflicting source
identity later in the consumed allowance must still be able to refuse the words.
The direction and opening-source allowances, reason tokens, measured costs and
limits belong to the [long-session Intent contract](design-reading-a-session.md#long-session-direction-and-prompt-reads).
A `POST /api/direction` batch feeds every requested id through one such walk,
sharing its allowance and file-stamp checks without retaining source words on the
server. Each id is checked for conflicting copies throughout the consumed range.
The linked Intent contract owns the request bounds and ordered result shapes.
Record pagination and its public response remain unchanged.

## Why semantic history could stay thin

Synthetic failing-first tests proved that age pruning and the 512-event project
cap can remove a source's facts while keeping its size/mtime scan marker. The
unchanged-source fast path then returns zero bytes indefinitely. Another
failing-first test proved that label and canonical git-key callers create
independent buckets for the same collected project. These reproduce the failure
mechanisms; no live transcript or prompt corpus was copied or used to establish
which mechanism produced the owner's particular store.

A read-only, count-only inspection on the same date found two directions for
the focused session in the git-key bucket and twenty-two in its label bucket.
Both scan markers used schema 5 and carried no coverage digest. This confirms
the split buckets and unverified markers in the live store, without proving
which earlier eviction or pruning event left the key bucket thin.

Backfill markers now bind the digest of the retained source event identities.
Lost, legacy or mismatched coverage earns a full bounded rescan, including when
the source has grown. A scan may advance an incremental marker only if the store
still holds the prior coverage it read against. Its expected coverage is checked
against the events retained after merge, eviction and age pruning. A zero-byte
skip never mints another marker; an empty forgiving scan is not proof of a read.
The backfill schema moves from 5 to 6 so old markers earn their coverage again.
Failed writes and unreadable or over-cap stores cannot authorize a skipped read.

Unambiguous display labels use the collected canonical project key, merging
legacy label events and invalidating their old scan claims. A display label used
by distinct keys cannot join them. The history's existing 24-hour and project
bounds remain. Conservative invalidation can cause repeated bounded rescans when
the requested coverage exceeds those bounds. This repair does not replace the
store's per-runtime lock with a cross-process transaction, enlarge its read cap,
or change what Analyze drift reads. Project context's history merge, workflow
joins and semantic projections still consume that bounded store; the paged list
does not depend on it.

## Reading the newest end again

The first page is a snapshot of the record's newest fifty message entries, and the board's own context
carries only what lies in the newest 400,000 bytes of the transcript, plus a bounded number of agent
messages. A page left open on a working session therefore saw a message arrive through the context and
then lose it when large tool output moved the tail past it, though the record still held it. Measured on
2026-10-14: the list rose from 66 to 74 entries and fell back to 66, eight entries lost, all of them
absent from the opening snapshot and from the context's facts and present in the record, which grew
from 96 to 105 messages.

The page now asks for the newest page again when the session's published activity changes. The route
and its cursors are unchanged and the server retains no records: the byte cursor already binds a snapshot
end, so an append never shifts an older page, and a request without `before` is the newest page. The
page merges what comes back by `fact_id` and retains the entries it holds. When the reader has
loaded titles and more than one page arrives, refresh follows older pages until it meets an entry
it already holds, up to 20 pages. An empty Codex record uses the first loaded continuation to
establish overlap once Show more starts, even if the older page has yet to arrive. The tab
compares the source, file stamp and byte boundary in successful responses because a small append
changes the signed token. Every older read still sends the intact token for server authentication.
An unchanged continuation answers no new part of the activity read. If a request fails or a
continuation stalls before the refresh establishes overlap, the tab keeps the loaded range and
allows two retries on later board revisions at the same activity stamp. New activity renews
that allowance. A refresh that reads its full page budget without finding overlap starts the
record again from the newest entries and says so.
[Reader state](design-reader-state.md#the-inventory) owns continuation selection.

## Fixed positions

The page used to number what it held, so a number moved when a check displaced another, when a check
ran again, and when Show more loaded an older page. The owner ruled on 2026-10-14 that an entry keeps
its place in the session instead. The server publishes it and the page draws it.

`entry_numbers.py` holds one `MessageIndex` per transcript: the time and fact id of every message,
kept sorted, nothing of what was said. A pass reads forward from the last consumed byte through the
last whole line, reading each line through `record_pages._fact`, the reader the record pages use, so
the index and the pages cannot disagree about what a message is. It reads in title-only mode: the
fact id hashes the 112-character title and never the full text, and masking a 256 KiB single-word
message took minutes in the first build, which hung the collection that calls the index. A transcript only gains records at
its end, so the index is extended from the bytes appended since and the pass is paid once. A shrunk
or replaced file resets it. The index can number a parseable last record before its newline and
reads it again whole on the next pass. It skips a line over 16 MiB to its delimiter. A page can parse a line up to its scan allowance,
but masking a message that size takes minutes and this pass runs on every collection of the
focused session, so a message on a line between the two is listed by a page without a number and
no other number depends on it. The pass has its own allowance
(`entry_index_max_seconds`, 5 seconds, the record page bound), and an index that has not reached the
end of the file publishes nothing, because a partial rank is a wrong number. The cache holds at most
`entry_index_limit` (16) transcripts.

A message's number is its rank by `(time, fact id)`. A check or file is `(m, k)`: the number of the
message it follows (messages at or before its first call) and its place among every check, file and
launch the transcript read holds with the same anchor, by `(first call, key)`. The tally counts
candidates whether the listing of twelve keeps them or not, so an eviction leaves a gap and moves
nothing. A failed check that a later pass covers, and a check that has only run in the background,
leave the listing and keep their place for the same reason. The first call is the earliest of a check's own runs, a file's first write, or a launch's
time, which is what keeps a re-run check at its first place. The project context publishes
`ordinal` and `ordinal_sub` for the focused session only; the record pages and the focused
context's message facts publish `ordinal`.

Measured on 2026-10-14 with a generated 62,922,526-byte transcript of 2,344 records, 781 messages
and 40,000-character tool results between them: the first request built the index in 0.18 seconds,
and the next request, over an unchanged file, in 70 microseconds. A test over a generated 60 MiB
transcript holds the first pass inside the record page bound.

Known limits. A file rewritten in place to a larger size under the same inode is not noticed as a
replacement, so its index keeps the old keys until it shrinks or is replaced; a transcript only
appends in every harness read so far. A message written late with an earlier time takes its place in the middle and moves
the ones after it. The check tally reads the newest 8 MiB of the parent and subagent transcripts, so
where an older check lies beyond it the labels of the oldest listed entries can change. A check
that came from a subagent transcript is anchored by its time among the parent's messages.

## Reading for a finished press

A reading cites what its press read, and a press reads further back than the board's tail-bound
record holds. When an analysis this page watched ends by storing a reading, the page reads older pages
for the session with the same route and cursors until every cited entry is one it holds, the record
reaches its start, or the record holds an entry from before the intent's window opened. It stops on a
page that fails or moves nothing, after 20 pages (1,000 entries), and when the reader leaves, which
aborts the page in flight. A second press while it runs shares the run. Nothing else, no poll and no
reload, asks for it. [Reader state](design-reader-state.md#the-inventory) owns the rule and its stops.
The server is unchanged: each page is an ordinary request with the ordinary allowances and retains
nothing.

## Measurements

Measured locally on 2026-10-12, with a generated 61,021,280-byte JSONL fixture:
300 synthetic user records, sixty 1,016,000-character image payloads, and 120
compact records at each end. No real prompt text was used. Measurements call the
page reader directly and exclude fixture creation and identity collection.

| Page | Entries | File bytes read | Seconds | Stop |
|---|---:|---:|---:|---|
| Newest | 50 | 65,536 | 0.003166 | Count |
| Second | 50 | 65,536 | 0.002227 | Count |
| Third, entering images | 37 | 16,777,216 | 0.085692 | Bytes |
| Fourth, deep in images | 16 | 16,777,216 | 0.085460 | Bytes |
| Fifth | 16 | 16,777,216 | 0.085906 | Bytes |
| Sixth | 50 | 12,218,209 | 0.065146 | Count |
| Seventh | 50 | 15,937 | 0.002119 | Count |
| Oldest | 31 | 6,087 | 0.001270 | Start |

The table above was taken at the earlier 16 MiB and 2-second allowances. On 2026-10-13, at 64 MiB and
5 seconds, a page over 100 synthetic 1,016,000-character image lines read its 64 MiB in 0.12 seconds and
stopped on bytes, and a single synthetic 65 MiB line reached the same stop in 0.02 seconds, where it had
spent 5.0 seconds on time before the join was made linear. A single 20 MiB line read in 0.04 seconds.

All eight pages together yielded all 300 identities, each once. The 2-second
allowance leaves headroom over the measured deep page while bounding work on a
busy machine. Byte and clock stop tests establish continuation independently of
these timings. Tests also cover chunk and page boundaries, privacy and fact
parity, copied flags, file changes, cursor authentication, both supported
harnesses and unsupported sources. Mutation checks caught a dropped boundary
join, default-true start, missing bound continuation, unmasked titles and a
removed stale-source guard.

## Rejected alternatives

- A forward cold scan of the whole file at every open spends work and reads
  information before the reader asks for it.
- Enlarging `tail_bytes` increases every ordinary collection's cost and still
  cannot make a finite tail cover a week-long session.
- Caching server pages retains information after the request and introduces
  invalidation and memory costs the list does not need. The message index is not
  this: it holds a time and a hash per message and nothing the reader wrote.
- Numbering the loaded entries on the page, one integer sequence, moves every number
  below a change: when the twelve checks reshuffle, when a check runs again and when
  an older page loads. That was the behaviour before the fixed positions.
- One integer sequence over messages and checks together cannot hold still, since
  the checks are chosen by rank and a new one can leave the listing; a check is
  numbered by the message it follows instead.
- Paging by timestamp cannot uniquely place equal-time records and cannot hold
  a stable boundary when timestamps arrive out of order. Byte offsets can.
- Putting checks in pages would mix independently bounded child and workflow
  evidence into the parent transcript's message record and broaden its contract.
