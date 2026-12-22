# Matching credentials in the text a reader pasted

[Runtime architecture](design-runtime-architecture.md) places the filter in `records`.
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
| Whole long tagged message | Prove the value extent even after a linking word, across independent cues and separators, and inside broken quoted attributes. A linear tag boundary alone proves none of these. |
