# Credential spellings

Compass masks a credential whose cue word is spelled with letters that Python's case-insensitive
matching treats as ASCII. This record says which letters, where the fold applies, and what it
leaves alone. [The security page](security/local-state.md#published-text-credential-redaction) says
what a reader can rely on, and the [runtime architecture](design-runtime-architecture.md) owns the
module map.

## The fold

| Letter | Reads as |
|---|---|
| Long s, U+017F | `s` |
| Dotted capital I, U+0130 | `i` |
| Dotless small i, U+0131 | `i` |
| Kelvin sign, U+212A | `k` |

`(?i:...)` in a pattern already matches these four. Lowercasing a string does not: it handles the
Kelvin sign and misses the other three. `records._credential_name_lower` applies all four before a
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
- **Percent-escaped letters.** An encoded header's scheme can carry the four letters as UTF-8
  escapes (`%C5%BF`, `%C4%B0`, `%C4%B1`, `%E2%84%AA`), and a plain header's scheme is decoded before
  the comparison. Quotes written as `%22` or `%27` around a short Basic value are stripped after the
  value is decoded.
- **Status labels.** The Work map screen reads credential flags through the same fold. See
  [the status label screen](design-work-map.md#status-label-screen).

## What it leaves alone

- A letter that is not a case-fold equivalent: a Greek capital Beta, a Cyrillic dze or a fullwidth B
  in `Basic` is not the scheme, so a header spelled that way is not read as one and its value can
  stay visible.
- A percent-escaped ASCII letter in an encoded scheme name.
- An escaped scheme in a plain header, when more than the value follows. The scheme is decoded and
  its value masked only when the value ends the text, a quote or the header. When more words or a
  URL follow, or the first letter of the scheme is itself escaped, the value can show. The
  ASCII-escaped spelling (`Ba%73ic`) behaves the same.

## Measured limits

A guard in this area is held by a mutation: break the fold at one site and a named test fails.
Two sites are deliberately not folded, because folding them changed no output. The `basic` and
`bearer` comparisons on the previous word in the `mask_prose` word loop gave identical output on
14,308 generated headers with and without the fold, because the header patterns mask those values
first, and `bearer` has no letter that folds. One case does change output: when the scheme word
is quoted on its own, as in `Authorization: "Baſic" <value>`, the `basic` comparison in
`mask_prose` differs with and without the fold. That case is left for later. The `isascii` condition on the non-ASCII assignment
pass also changed nothing over 12,600 generated assignments, and stays as a saving of work.
