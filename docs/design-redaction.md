# Matching credentials in the text a reader pasted

[Runtime architecture](design-runtime-architecture.md) maps the `redaction` package and what each of its modules owns.
[Published text](security/local-state.md#published-text-credential-redaction) lists what it
covers. A caller can receive a title, a clipped row or words to send to a model. Each needs
the answer for the complete input before taking its own excerpt.

## Matching and offsets

Supplement the original recognizers with a logical stream for cue discovery. Decode two
layers in total, mixing UTF-8 percent bytes, semicolon-terminated HTML named and numeric
references and JSON escapes. Pair UTF-16 surrogates only when both halves are valid.
Malformed units stay literal. A plus is a space only in an encoded header separator.
A decoded delimiter may introduce a value. Inside one it can be data, so retain the
escape's origin and check the complete operand before stopping there.

Read CRLF as one break and CR, LF, VT, FF, FS, GS, RS, NEL, LS and PS as breaks before
filtering controls. Keep tabs as spacing. Record breaks, removed controls, default
ignorables and transparent formatting at their source intervals. A cue can cross a
deletion. A later join rule can also use the deletion itself as evidence. Scan the
contents of attributes and comments independently of the text visible across them.

Use NFKC and case folding for cue comparisons, including the
[letter exceptions](design-credential-spellings.md#the-fold). Preserve case for shape
and example checks and remember a non-ASCII scheme letter even if it folds to ASCII.
This does not generalize to arbitrary look-alikes, nested markup parsing or unlimited
decoding.

Offsets count Python characters from zero. Each half-open body starts at the beginning
of its first source unit and ends just past its last. An expansion shares an interval.
Composition, including Hangul, and reordered combining runs take the enclosing interval.
At a deletion a start takes the right edge and an end the left. A mask therefore includes
internal gaps and leaves outside punctuation, formatting and joined emoji alone.
Render slices of the source and markers only. Apply the destination's control, whitespace
and clipping rules after resolving overlaps. Keep the source map local to the call.

## Work bounds

Use linear time and space in source length. Reuse unchanged text without an offset
allocation per letter. Store changed ranges compactly and advance through ordered cuts
once per projection. Bound escape lookahead and depth. Unicode expansion is bounded by
the tables for one scalar. Never normalize growing prefixes or insertion-sort an
unbounded combining sequence. Test doubling at two sizes with dense edits, C1, combining
marks, invalid references, overlapping cues, comments and broken tags. Budget less than
three times the smaller CPU cost plus 0.1 seconds and linear peak storage. Keep the
untraced four-second page and row checks, one-second command checks and five-second
header check. The reverse tag scan tracks the next end outside quotes and inside each
quote kind. A failed opener cannot restart a suffix search.

Assignment scans advance in windows of 512 characters. A full window can
end inside a value, even one whose next character is an encoded comma.
Check code references before walking a long bare value. Nested starts in
that run share its end. A quoted value can include the other kind of
quote and stops at the matching quote on the same line.

An assignment can consume the next authorization header when prose
joins two lines. Check the following header on the original words too.
After the header name or Basic, a login of at least four characters
with both a letter and a digit can then stay private even when argv
has already lost the line breaks.

## Evidence for replacing a pass

Start with the eight verdicts per spelling at f9f013627. Compare page, clip, row, model,
direction, output, argv and bare echo on identical inputs. Run the generated product,
its long batches and the independent reader cases. Reject every newly visible fragment.
Record each newly hidden verdict by spelling and surface. Keep the 24 ordinary-line
ceilings on the steering excerpts, sample and guides. Check neighbours and cuts as
well as marker counts.

Keep each reference pass until its replacement passes those comparisons and its own
removal test below.

| Pass | Evidence required before retirement |
|---|---|
| Raw and formatting-free scans | Simultaneous masks inside attributes and comments and across deleted runs, including a prefix starting at a cut. |
| Percent patterns and special folds | Equal admission for raw, escaped and composed cues, short examples and non-ASCII schemes. |
| Wrapped and flattened headers | Identical break, padding and sentence decisions before and after row cleanup. |
| Prefix retries and marker rescans | Retain overlapping, capped and rejected candidates and boundaries exposed by an earlier mask. |
| Flag, command, control and prose passes | One join consumes mixed separators while retaining quotes, line ends, short-option distinctions, original word indices and inner echo values. |
| Repeated caller scans | One result per input supplies all renderers. New inputs and known-value echo scrubbing still get independent checks. |

## A new mask never reveals

A cue can be the evidence another pass needs. A longer mask that covers a header name, or an
exception that moves the output cut, can put a value on the page that nobody touched. The spelling
corpus tests one cue at a time and cannot see that.

[The composition check](../compass/skills/compass/tests/redaction_compositions.py) puts two or three
cues side by side, from every recognizer family, with different text between them. Some layouts run
past the 512-character scan, the output cut or the long tagged threshold. A value that is masked
when its cue stands alone must stay masked on that surface beside another cue. Text glued to the
front of a cue spells a different word, so that rule skips it, as it skips a cut cue that is not at
the start of its label. Commands split only at whitespace.

Text is also read as a command, split into words or as one `sh -c` script, whose output repeats the
value.

The verdict of every case is recorded, and the merge base's record is read as the corpus reads its
own. No case may show a value its record hides, glued or not. A value that only came into view
because a shorter mask moved a clip does not count when no cue ever covered it. The check does not
follow ordinary words brought back before the output cut either.

A login inside another command's quoted option can also bring back a few older characters, when its
quoting is unusual. The output cut counts the values an earlier, narrower reading found, and the
text is masked with the wider one. When only the wider reading hides a value shorter than the
marker, the line grows after the cut was counted. `redis-cli -e"mysql -a 'VALUE" x`, run as one
script, shows one to three more characters for a value of four to eight. Of 20,000 generated
commands with scrambled quotes, 58 showed more than the filter before the wider reading did, 26
characters at most. In 18 the end of the output held a typed value that filter had covered or left
out, mostly where it hid the whole line.

Counting more of the values was tried. It fixed the short commands, but the cut depends on every
value counted, so in rarer ones it moved back over text that was already left out. The limit is
accepted.

Cases that revealed a value before the check existed stay in the record, counted by family and
surface under `revealed`. Once hidden, they have to leave it. A count can still rise when a cue
starts to be masked alone and its neighbours do not follow.

The record names the surfaces and shares it was made with, and the comparison reads only what both
records hold. A later change can add a surface, a cue or cases. It fails if a surface or a case the
base holds is gone, or if the record moved or was deleted.

The check trusts its own exemptions, its limits and the way it composes text. An edit to any of those
can hide a leak, so it needs the same review as a change to the filter.

Run every case before asking for a review of a redaction change:

```bash
python3 -m compass.skills.compass.tests.test_redaction_compositions --full
```

Validate runs a fixed sample on each pull request and the nightly gate runs them all. A failure
names the cues, the joins and the surface, never the value. Run `--update` to record what a change
newly hides. It refuses a newly visible value. `--list` names the revealed cases. Add cues and
joins as new entries, because an edited one no longer matches the merge base's record. The
sample can miss a case the full run finds, and a shape nobody listed is not covered. A password or
key typed as a plain sentence ("my password is ...") is an accepted limit, so no case holds one.

## Header masks go on last

Ten services send a key in a header of their own, such as `X-Auth-Key`. A header can also stand
behind a dash, or put its value on the next line. Earlier attempts taught the patterns above to
read those, and each one brought another credential into view. An older reading may use any piece of
the text as its cue, a new mask can cover that piece, and a stored row is read again later.

So those patterns are unchanged, and `redaction/header_masks.py` runs after them.

### What the module guarantees

The guarantee is about one finished answer. Given that answer and the text it was made from, the
module covers header values still in view, in the answer itself and wherever the source named a header
that an older mask took. Every mask already there stays. A page or row filter may read the covered
answer again, because the module runs that reading itself and adds what would be lost.

The module has a last step of its own, for shapes that step one leaves in view:

- a cookie with no name, as in `Cookie: <key>=`
- a key where the scheme word belongs, with a setting after it, as in `Authorization: <key> region=west`
- a field of a Digest header, or of one with no scheme word
- `X-Vault-Token`

This step reads the answer once everything above is finished, and it can only add masks. It has a
header pattern of its own, so no value the first step reads ends sooner. A new mask here can still
take a cue that a second reading of the answer needs. So the module compares that second reading with
and without the new masks, and hides the words that would be lost. It leaves header names and
existing masks alone, because a second reading can take the name of the next header for a value.
The page's reading, which keeps the lines, and a row's, which joins them, are compared one at a time.
Taken together, a word only the page's reading hid counted as hidden in the row too.

`Cookie: <key>=` followed by an ordinary line needs one more rule. Read as one line, the first word of that
line looks like the cookie's value, so a row hides it and a page shows it. The mask leaves the `=` in view,
and the module takes `Cookie: …REDACTED=` as the name it covers. A row made from the page then hides the same
word a row made from the text does, and the page can keep it. A word there that looks like a key is hidden on
the page too. After a closing quote it hides all the words up to the next one, other headers included. Letting
through any word that looks ordinary was tried first and rejected: the summary of a Codex answer then showed a
word it had hidden before.

An older mask can stand where the value ends, as in `` `Cookie: <key>=` `` with the closing backtick
masked. `Cookie: <name>=<value>` looks the same by then, so the source has to show that nothing
followed the `=`.

It says nothing about any other filter that reads the covered answer. A new mask can cover a tag, the
start of a link, or the first half of a value a command holds. The filter that needed it then leaves
the rest in view. The published functions each did this correctly, and callers that ran two of them
still showed text that `main` hides.

### What a caller that filters twice does

It covers its own finished answer, once:

1. Run the same filters `main` runs, in the same order, on the `_base_*` readings, which have no
   header masks.
2. Decide on those readings whether to withhold the text, and where to cut it.
3. Call `HEADERS.cover(answer, source)` last, with the caller's raw input as the source.
   `value_scrub.finished` does this for text that also had a command's values removed.

The two filters can be in two functions. `message_events.unfinished_words` and
`transcript_words._unfinished_goal_words` leave their words without header masks because the summary,
the goal menu and a reading's wider messages mask them once more. The last function covers them. A
name that starts with `_base_` or `unfinished_` means the header masks are still owed. The
text of a parsed transcript record owes them too: `prompt_words.redact_command_framing` is only its
first masking.

`test_filter_chains.py` lists every runtime function that uses two filters, or one unfinished
reading, with a reason. A function outside the list fails the test, and so does a listed one that
uses different filters. It reads names, so a filter reached through a table or a second function's
answer needs a reviewer. The generated comparison above reads these callers as surfaces too.

Teaching the module to imitate the tag, link and echo filters was rejected. It would have to follow
every later change to each of them.

### Details that keep the guarantee

- A stored or clipped row is filtered again, and a new mask can take the cue that reading needs. The
  module reads the answer again without the new masks and adds what would be lost.
- Values from these headers are searched for in command output after the older list, and a session
  keeps them under a bound of their own. A run of headers then never pushes an older value out.
- Values that only the last step knows are a third list, also with a bound of its own. Such a value
  can be the start of a longer one in an older list, and hiding the short one first would leave the
  rest of the long one in view. The second and third lists are each searched for in the same text,
  and what either finds is hidden.
- The same order holds wherever a caller covers its own answer twice. An output tail and a Codex answer
  finish their older masks on a copy without the last step's (`cover_older`), then join both
  (`cover_rest`). A longer value that starts with a new one is found whole only on that copy.
- A mask changes the length of a text. A title, a prompt and an output tail are cut first and covered
  afterwards, so nothing from outside the cut comes in. A folder's name cut to its last two parts
  keeps the cut `main` makes, and takes the masks of the whole name with it.

### An answer that keeps its line breaks

A Codex session's last answer is shown with its lines. Compass used to filter each line alone, so a key on
the line below its header stayed in view, and so did the body of a private key. `rows.safe_lines`
reads the answer as one text too. Neither reading is enough by itself: a mask on one line can take
the cue the next line needs. Each reading therefore starts from the answer as it was written, and
what any of them hides stays hidden.

Every value is found before the cut, which could otherwise leave the first half of one. The cut
itself stays where the lines alone put it, read without the last step. Two masks that touch become one
marker, and a new mask is shorter than its value, so measuring the finished text brought in words from
past the limit.

The filter drops some hidden characters and turns others into spaces, so its answer is lined up with
the text without either. A line that still does not line up, such as one with a tag inside a name, is
hidden whole. The other lines stay. An answer made only of these headers costs 3 to 13 times the
processor time that filtering each line once did: 0.6 to 1.5 seconds for 100,000 characters, or 3
where the headers are percent-encoded. Ordinary prose takes 0.02.

An answer with too many tags to read is withheld whole, as it is on a page.

### What it reads

A value on the next line is hidden only when it reads as a key. Words, settings, addresses, dates and
paths stay. One word with a digit counts when it stands alone on an indented line, or when a closing
quote follows it.

In a project label or a session selector only the ten service names are read, and only over a value
that is not made of words. A dash or a break there is part of a folder's name, and hiding more would
make two folders look the same. So a key of letters with digits only at its end stays there, because
it reads like `ReleaseNotes2025`: about 1 random 32-character key in 3,000. The page hides it.

### Accepted limits

A path at the start of the line after an API key stays hidden, as in `X-Api-Key: <key>` with
`src/app/report.md` below it. A wrapped piece of a key can be made of lowercase words and slashes,
and then it is the same text.

A transcript record is masked once as it is read, and its readers get those words. A header's name
that the first masking took is gone by then, as in `Authorization: Bearer X-Auth-Key: <key>`, and a
title, a whole message, the goal menu and the summary all show that key. So is the line break that set
a key of letters alone apart from the words after it. The goal menu, the summary and a wider message
show those values. A reader that still has the raw lines, such as a title, hides the second kind.

A value the last step hides must read as a key. A random value of letters with digits only at its end
can read as a word and a year, and then it stays in view, as it did before.

A page or row filter may read a covered answer again. The filter for a person's message reads headers
in its own way. A covered answer can reach it by two paths: a person can paste one, and the goal
check's note (`auto_steer_rule.note`) carries the saved goal, already filtered, into the session. If
that note is recorded as a person's message, the summary reader filters it again. A value on the line
below a cookie with no name, or in quotes after one, was already readable there, and it can stay
readable in the message.

A URL or other words after a quoted cookie with no name, on the same line, stay hidden, as in
`curl -H 'Cookie: <key>=' https://example.org`. An older reading takes the closing quote for the start
of the cookie's value.

Three smaller cases stay visible for the same reason, that the answer no longer has what sets the
value apart. A link shortened to its host can take a header's name with it, and a value made of plain
words then looks like any other word. A hidden character or a colour code can join the end of a value to
the next name once it is dropped. A cut can land inside a wrapped value and leave its first characters.

All of these values were visible before this module too.

## Nested logins have a list of their own

A login can stand inside another command's quoted option with its own quote left open, as in
`redis-cli x "redis-cli -a 'VALUE" && ls`. Compass then reads the password with everything after it,
and a command's output repeats the password alone. So the part before the option's closing quote is
searched for as well.

That shorter value is a danger to every longer one that holds it. Once the short one is masked, the
long one no longer matches and the rest of it shows. Two earlier designs put it in the older list and
in the header list, and each one showed part of a value `main` hides, as in `CREDS='S,-pVALUE'` and
`X-Honeycomb-Team: S:-pVALUE`.

- The values are a fourth list, searched for in the text the older lists have finished. A session keeps
  them under a bound of their own.
- They are searched for apart from the last header list, in the same text, and what either search finds
  is hidden. One shared list was tried. The search after `-p` takes the longest run of values and gives
  up when a word goes on after it. A login that starts with a header's key then hid neither in
  `-p<key>!<rest>-x`, where the key alone had been hidden.
- The header step finds some values by what an earlier mask leaves beside them. A key on the line after a
  covered cookie is found by the cookie's `=`, for instance, and a login that ends in that `=` hides it too.
  So the header step finishes its answer without the logins first, and keeps all of it when it adds them.
  Reading the next line both without and with the late masks was tried. It still showed the key when the
  cookie's value was one only the last header list knew, and it did nothing for a cut output.
- A cut can turn `x-Authorization:` into `Authorization:`, so a cut output is read once more, and the ledger
  that a prompt is built from reads it again. Both can need what a login's mask takes. Whatever they would
  hide in the answer without the logins stays hidden. That can be a plain word below a cookie, which the prompt
  has always taken for the cookie's value.
- The prompt's reading of a tail is one function, `rows.sent_tail`. The ledger builds its field with it, and the
  header step runs it on the tail without the logins and on the tail with them. A word that only the second one
  shows is hidden in the tail too. An earlier version copied that reader's rules. It missed two of them, so a key
  on the line after `Cookie: VALUE;` reached the model. A name the prompt joins over a hidden character is
  nowhere in the tail, and then the whole tail is hidden.
- A login can hold a shorter login. Each value is also looked for as it stands, without the passes that
  read `-p` and `@` first.
- The value is found by its place in the command, never by searching the command for it. A password typed
  twice, or typed in an earlier `echo`, would send a search to the wrong copy.
- The output is cut before these values are searched for. A cut can fall inside a password of two words,
  and the second word alone is not always searched for. So the uncut output is searched too, and what
  that hides is hidden in the cut one. The cut does not move.

A scrub stops early when none of its values, nor a word of one, is in the text, after the checks that can
withhold the text. It does so for a list of up to 64 spellings, which is about 32 plain passwords. Processor
time for one output of 800,000 characters, best of two or three runs:

| Output | Before | Now |
|---|---|---|
| Repeats no login: words, colours, JSON or log lines | 0.18 to 0.95 s | 0.10 to 0.87 s |
| Plain sentences with one nested login at the end | 0.63 s | 1.81 s |
| The same with a login whose quotes close | 1.87 s | 1.86 s |
| Log lines with one nested login at the end | 0.95 s | 2.63 s |
| One nested login on every line and nothing else | 0.19 s | 0.53 s |
| Encoded cookies on every other line that repeat the login, and one copy of it elsewhere | 7.26 s | 16.81 s |

An output that repeats a nested login costs up to about three times what it did, because the login was not
hidden then. That is what a login with closed quotes already cost. The page of cookies costs more, because the
header step reads it once without the logins and once with them.

These stay readable, and did before:

- A few logins among commands whose quotes do not pair up. Compass reads the line with the wrong ends
  there. [The composition check's section](#a-new-mask-never-reveals) says why counting more values was
  rejected.
- A password or a part of one shorter than four characters, printed by itself. No list searches for
  so short a value, because it would hide pieces of ordinary words.
- The end of a password in an output that was already cut when Compass read it. A plain login and one with
  closed quotes do the same.
- The other part of a login that holds a value from an older list. The older list takes its value first,
  and the login no longer matches. A plain login does the same.
- A flag in a shell's own argument, when that line is quoted once more, as in
  `sh -c "curl --password 'VALUE" && ls` run through `ssh`. No client takes the quoted option as its own
  there.
- A login after a line break inside the option, when another quote follows on the line, through `ssh` or
  `sh -c`: `redis-cli x "`, then `redis-cli -a 'VALUE" && echo 'hi'` on the next line. With no later quote it
  is hidden.

## Long tagged messages

Above 16,384 characters, a supported tag used to hide the entire message.
Keep the raw and joined scans over the complete input. Cutting it into
windows loses the beginning of a cue or the end of its value. Check the
decoded text both with and without the tags, so an attribute and a value
split across that same tag can each supply a mask. In the joined scan a
backslash before an opening bracket can belong to the formatting.

Check both readings before clipping or flattening lines. Paired emphasis
and backticks can frame a label. Prefer the full name in `PGPASSWORD`
and `session_id`. Follow a decoded arrow and keep encoded punctuation
inside a value. Carry a bare operand across indentation and an optional
backslash at a line break when the next piece contains digits. A cue can
itself be another cue's operand. Check it independently, but skip bare
runs already covered. Keep command arguments and their echo registrations
independent of this display rule.

When another mask overlaps a rewritten prefix or suffix, include the
disputed source interval in the mask. Copying up to the new body can put
an omitted attribute back on the page. If a mask takes the end of an
attribute, include its opener so a later cleanup sees no dangling assignment.

Keep the whole marker for empty angles, adjacent unfinished openers,
quotes or assignments in unfinished tags and markup inside attributes.
A bare mention can stay visible. Repeated key roles after a closing
angle can each reparse 16 KiB, even after a comment or an arrow. Withhold
those messages before the lookbacks.

Also withhold unresolved labels and joins, including table cells, lists,
multiple values, nested fields, qualifiers, indirect phrases, unmatched
formatting, ambiguous continuations, multiline quotes and links or comments
that obscure the value. A separate, well-formed assignment cannot clear
that decision. Loose labels such as `hash` can hide ordinary prose too.

## Flag joins

Read the next join on the mapped text and inspect the source between the
end of the flag and the start of the operand. A deleted control can be the
only separator. A space alone after `-p` supplies no such evidence. The
command and prose rules still cover a plain short option more broadly.
A complete colour reset supplies no new evidence. Earlier masks still apply,
including those on an attached word, on a filename after a header scheme
and on text following some bracketed examples.

Keep the opening quote until the matching quote or the line boundary.
A separate equals sign or comma can leave a value owing across words.
A bracketed word may be the operand itself, even before punctuation.
Register its contents for output. After an invisible join, also look through
formatting, including spaced tags and comments. Keep explicit `<your-...>`
examples out of that second reading.

A zero-width opener leaves a later cue eligible inside an earlier match.
A cursor records the end of the current bare run. For compound operands
that end together, retain one enclosing interval and use adjacent cue
offsets for the separate echoes. Otherwise a line of nested flags would
copy a suffix per flag. The reader tests double commas, tags, quotes and
nested flags and check elapsed CPU, total echo length and the final echo.

## Project labels

A saved folder path joins its parts with dashes, so a label can put a header, a Bearer value or
a flag straight after a dash. Read a dash there as a boundary in an equal-length copy, and map
the masks back to the label. Quotes, spaces, line breaks and underscores can sit between the two.

A dash also joins ordinary words, and the project page looks a project up by the label the board
shows. Two folders that share one masked label lose their page and their history. A header, Bearer
value or flag found only through these extra spellings therefore needs a value that is not made of
ordinary words. These count as words in any alphabet: names, versions, dates, ticket numbers such
as `PROJ-12345`, and short codes such as `k8s`. A short password made the same way, such as a word
and a year, stays visible there, as it did before these readings existed.

Some ordinary names are still hidden after such a cue, because nothing tells them from a value. Two
folders that differ only in one of these share a label:

- a number of five digits or more that is not a date, a version or a ticket
- a code of more than eight characters with digits in several places, or a commit hash
- a word with an `@` in it, a word of more than 40 letters, or 16 capitals in a row

A folder's short name was not filtered before. It keeps words after a dashed header, even where the
label hides them, so that two folders with one label can still be told apart. A named assignment
such as `password=` is masked in both.

A value can hold an escaped delimiter, or a dash followed by a header name. Take the rest of the
value too, unless the rest is only words. When that header has a value of its own, leave the header
in place, so the reader still sees which header it was.

One mask can be the cue for the next: a value folded onto the line after a header is found once the
header's own value is masked. A longer mask can swallow that header and leave the folded value in
view. So follow the reading without these additions to its end first, map its masks back to the
label, and add the longer masks to them. The filter's own answer can then only hide more. A label
that still changes on the third reading is withheld whole.

Older versions cut a label at its last two dashes before reading markup. The saved label can open
with the end of a comment, and the comment may have split a value or its cue. Keep only ordinary
words on that line, or on the next one when that line holds no value. A run of seven characters can
be hidden there too, unless all seven are digits, and so can two mixed codes in one unbroken run,
such as `a1b2.c3d4`. Most values that short stay visible when nothing is left of their cue, because
they read like names. Of 400 random values of seven letters and digits after `->`, 78% did, and of
400 made of two pieces of four characters, 91% did.

What is left of the cue is evidence as well. When the text before a colon or equals sign is the end
of a cue's name, as `rd=` is the end of `password=`, read the rest as if the whole cue were there.
That hides a value made of ordinary words. It also hides the words in a saved name such as
`->key=notes`, because `key` ends `x-api-key`. A value made of words, such as `hunter2`, stays
visible when nothing is left of its cue, because it looks like any other name.

These masks are wide enough to cover the name of a later header. Popups and saved history then read
the label again as one line, where that header would have hidden a value on the next line. So before
adding one, follow those readings to their end on the label as it arrived, with only the older rule
for long runs on the first line. Map every mask they reach back to the label and add it as well.
What they hide without the wider masks stays hidden with them.

A folder on disk was never cut, so a name that starts with an arrow is left alone, and the project
page accepts it while the board shows it. Saved history cannot tell the two apart and masks both.

## Unmatched session selectors

The project page and the session record repeat the selector they were asked for. When no session
matches it, it is only request text, and no project or history is looked up by it. A cookie there
can be read more widely than in a label: with no pair, over line breaks, or after an equals sign or
a comma. Read the harness and the session id with the whole selector around them, because the colon
between them can be the cookie's own. When they hide something in the whole selector that the two
halves alone do not, the session id is withheld whole. Ask that with and without the masks for an
old clipped label, because those can hide the difference.

No project name depends on a selector, so the rule for what directly follows the separator is
strict. It stays readable only as plain words of up to 15 letters, as in `Cookie: notes`, and a
capitalised word needs more words after it. A digit, mixed case or a longer word hides it. The name
of a first pair has to be such words too, or all capitals, because a padded value such as
`<value>==` reads as a pair whose name is the value. Further on, ordinary words and short codes
stay, as in a label. In a `Cookie:` or `Cookie2:` header a pair's value is always hidden, as it is
on one line. Matching a session runs before any of this and reads the selector as it was sent.

## Small words in an explanation

Owner ruling, 2026-12-28: Compass never masks a few short function words, such as "with", on their
own. The list is `with`, `from`, `this`, `that`, `have` and `into`, in lowercase or with a capital
first letter. Do not add a noun, an adjective or a verb with content: someone could pick one for a
passphrase.

`-p` is read as a password option, so `agy -p "Reply with ..."` makes the whole prompt a masked
value. A masked value is also searched for word by word, so every "with" in that session's
explanations was masked. In the sample session that was more than a third of the printed readings.

The rule covers a listed word inside a longer masked value. The longer value is still masked whole,
and so is every other word of it that is long enough to search for. The word stays masked when it
could be the credential itself:

- it is a masked value of its own;
- it is the first word of a value, because a value taken from a nested command, such as
  `ssh host 'PGPASSWORD=<password> psql'`, starts with the password and runs on;
- it follows an auth scheme Compass knows, such as `Bearer`.

It also stays masked when every other word of the value is on the list or under four characters.
Words that short are never searched for, so `this is from me` split over two lines would show whole.
And it stays masked where it is joined to the text before it, as in `-pwith`, `alice:with` or
`MODE="with"`. A prompt that opens with a listed word therefore keeps that word masked.

Leaving the word out of the search is not safe by itself. A passphrase typed without its spaces is
found as a run of its words, and the run breaks at the missing one. A cue such as `api_key=` before a
quoted `'with'` takes only that word, where it took the marker and the text joined to it. So the
explanation is scrubbed both ways, and both results go through the shape filter. The one with the
words is used only when nothing else differs. Otherwise the whole explanation keeps its masks. The
second scrub compiles its own search, 0.5 s of CPU at 4,000 masked values, and runs only when the
explanation holds one of the words.

What it gives up: someone who reads a passphrase split up in an explanation can tell that a listed
word was in it, and where. A listed word with punctuation inside the prompt, such as `with,`, is
still masked in that exact form.

Only a reading's explanation changes. The command line, the output tail and a long check's notes for
its next model call keep every mask. The explanation is stored as it is shown, and Steer back copies
it from there, so both carry the word too. Not done: an exemption for `-p`, which can hold a real
password, and skipping every lowercase word, which showed a word of all 2,000
generated passphrases.

## Which scans remain

On 2026-12-22 the full spelling product against 3cc92b197 had 1,440
changed rows out of 20,736. All eight answers now hide the value in those
rows. In 1,296 long-flag rows the changes were confined to argv and echo.
The other 144 use a spaced equals sign after `-p`, raw or encoded. No
hidden bit became visible. The 24 ordinary-line limits held. On the local
C1 row probe, 100,000 and 200,000 repetitions used 1.45 and 2.89 process
seconds. These measurements cover one machine.

Retire repeated mapped recognition for identical inputs in a request.
`Redactions` shares the mapped ranges and inner echoes. It retains row
results by policy and command masks by original word boundaries, pytest
policy and armour handling. The test counts one recognition for the same
input across eight uses and the joined title, and once from a parsed
pytest call through title publication. A different title, scrubbed
output or collapsed direction is a new input.

The spelling product uses an empty known-value set for output. Separate
tests cover joined titles, seven command-derived output cases and both
direction cleanups. Keep the earlier word masks and echo set separate.
A new alias can erase a header during scrubbing. Project both renderings
before cutting the tail, and withhold it if the projection fails. When
neither scrub changed the text and the earlier result fits, the combined
source spans already cover both readings. Reconstructing those spans from
the markers can lose the next sentence if a cue held invisible formatting.

Keep the independent raw, formatting-free, escaped, wrapped, flattened,
prefix, marker, command and prose checks. The comparison measures their
union. It does not establish parity after removing them. In particular,
a prose separator can shrink before a later cue, and an earlier word mask
can remove the only header label. Keep the source projections for both.
