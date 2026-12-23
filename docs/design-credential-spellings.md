# Credential spellings

Compass masks a credential whose cue word is spelled with letters that Python's case-insensitive
matching treats as ASCII. This record says which letters, where the fold applies, and what it
leaves alone. [The security page](security/local-state.md#published-text-credential-redaction) says
what a reader can rely on, and the [runtime architecture](design-runtime-architecture.md) owns the
module map.

[Matching and offsets](design-redaction.md#matching-and-offsets) extends cue discovery to nested
escapes and compatibility forms. [Flag joins](design-redaction.md#flag-joins) use the same
offsets. The original admission rules below remain independent.

## The fold

| Letter | Reads as |
|---|---|
| Long s, U+017F | `s` |
| Dotted capital I, U+0130 | `i` |
| Dotless small i, U+0131 | `i` |
| Kelvin sign, U+212A | `k` |

`(?i:...)` in a pattern already matches these four. Lowercasing a string does not: it handles the
Kelvin sign and misses the other three. `redaction.headers._credential_name_lower` applies all four before a
comparison, and a pattern that names letters must use `(?i:[a-z]...)` and never a bare `[A-Za-z]`.

## Where it applies

- **Assignment names.** `ſecret=staging` is judged as `secret=staging`. In model-bound prose the
  page's spelling still decides the exemption that keeps an ordinary word after `secret=`, so the
  summary prompt never shows a value the page withheld. `mask_prose` masks every `NAME=value`
  assignment, and a name that is not ASCII is handled in the same pass.
- **Scheme words in headers.** Plain, quoted, shell-escaped and percent-encoded headers read the
  scheme through the fold. Short Basic values, quoted values and escaped spaces mask like the ASCII
  spelling.
- **Split commands and wrapped prose.** `mask_words` compares the word after a header name through
  the fold, so a header given to curl as separate arguments masks the value and puts it in the list
  used to scrub command output. The `mask_prose` word loop reads a quoted header name joined to a
  scheme the same way.
- In plain and URL-encoded headers, a known scheme can start with a percent escape or have one
  inside it. `%42asic` and `Ba%73ic` take the same value rules as `Basic`, including
  before prose or a curl URL. The four letters above use UTF-8 escapes (`%C5%BF`, `%C4%B0`,
  `%C4%B1`, `%E2%84%AA`). The pattern needs the spelling before it picks a grammar for Basic,
  Digest or AWS parameters. The additional decoded view maps those boundaries back to the original.
  Quotes written as `%22` or `%27` around a short Basic value are stripped after decoding the value.
- A line break between the two `%3D` padding marks of a Basic value stays inside the mask.
  `safe_text` checks the original break because it has already turned it into a space.
- **Status labels.** The Work map screen reads credential flags through the same fold. See
  [the status label screen](design-work-map.md#status-label-screen).

## When a scheme is enough

In Authorization and Proxy-Authorization headers Compass checks the scheme after one percent
decode, before folding. Any non-ASCII letter is enough to mask the following value. This covers
Greek Beta, Cyrillic dze and fullwidth B without a list of look-alikes. It also hides
`Authentication` in `Authorization: Baſic Authentication`. The owner accepted that cost on
2026-12-19. Standalone prose still uses the fold and the usual value rules.

A line break after such a scheme can start a new sentence. Keep a short word in lowercase
or with one initial capital, including "Don't", when a space or tab and another letter
follow on that line. This includes "A" and "I". An instruction such as "Read 2 files"
can also start with a verb followed by a count and a noun. Existing credential evidence
still wins. A row can mask the unfinished scheme before folding the break. Command
arguments have lost that break and can hide both words. A wrapped Basic login that
decodes to a username and password separated by a colon stays hidden even before more words.

An unfamiliar ASCII scheme can also be an instruction or a status word. In a wrapped
header or a split command, check the surrounding words before treating a digit or internal
capital as evidence. This keeps "Read GitHub documentation" and "pending" followed by
"2026-12-20 review". A long token still takes the existing mask. Flattening a row can
also trigger the same-line mask on a number. A period after a wrapped value stays outside
the mask, including when a second pass reads the flattened text.

Header breaks include vertical tab, form feed, U+001C through U+001E, next line (NEL)
and the Unicode line and paragraph separators.
On those breaks a non-ASCII scheme still hides the first word of a two-word
fragment without punctuation. Rows previously folded these breaks into spaces
and hid that word. A sentence ending or another word gives more context.
Split arguments lose the break in a sentence such as "see Authorization: Basic".
Outside a header option, check the following value as if it started a line. Keep
the following words for context so a tutorial can still name JavaScript. A period
on either side of the closing quote can be absent from the echoed value.

In split Digest commands the field name can stay visible while its value is masked.
Compass applies its ordinary assignment rules to echoes of `realm`, `uri`, other public
fields and `username`. A nonce, response or unknown extension also loses its bare value
in output, even when the command enclosed it in quotes.

Single or double quotes can enclose just the scheme, even as `%22` or `%27` in an encoded header.
The value follows the same rules as after an unquoted scheme. A second scan keeps both
readings when the scheme itself could be a bare credential. A split command can likewise
hide both words.

## What it leaves alone

- A space between padding marks without a line break leaves the second mark separate.

## Measured limits

A guard in this area is held by a mutation: break the fold at one site and a named test fails.
The previous-word comparison in `mask_prose` once decided whether a quoted `"Baſic"` hid
its value. The shared header scan now masks it first. Folding that comparison and admitting
the other token schemes changed no answer in the authorization tests. The `isascii` condition
on the non-ASCII assignment pass also changed nothing over 12,600 generated assignments,
and stays as a saving of work.
