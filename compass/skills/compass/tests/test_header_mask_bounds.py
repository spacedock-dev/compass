"""The limits of the header masks: what a reader sees when a mask takes more than one look.

[Header masks go on last](docs/design-redaction.md#header-masks-go-on-last). No generated paste
reaches the last pass or the bare mask, so the readings that would are stood in for.
"""

from __future__ import annotations

import itertools
import unittest
from unittest import mock

from compass_runtime import value_scrub
from compass_runtime.redaction import header_masks, rows
from compass_runtime.redaction.patterns import _SECRET_MARKER
from compass_runtime.redaction.spans import _secret_span, _SecretSpan

# Each value is found by the older readings only while the one before it is still in view, so
# every new mask costs the next value its cue. The first has a colon because a text with none holds
# no header and is never searched.
CHAIN = ("first:value", "second-value", "third-value", "fourth-value")


def cued_by_the_one_before(text: str) -> list[_SecretSpan]:
    found = []
    for before, value in itertools.pairwise(CHAIN):
        if before in text and value in text:
            at = text.index(value)
            found.append(_secret_span(at, at + len(value), _SECRET_MARKER))
    return found


class AValueThatLosesItsCueToANewMaskStaysHidden(unittest.TestCase):
    def test_the_reader_sees_none_of_three_values_that_fall_one_after_another(self) -> None:
        shown = " ".join(CHAIN)
        first = [_secret_span(0, len(CHAIN[0]), _SECRET_MARKER)]
        with (
            mock.patch.object(header_masks.HeaderMasks, "_added", return_value=first),
            mock.patch.object(header_masks, "_twice", cued_by_the_one_before),
        ):
            covered = rows.HEADERS.cover(shown, shown)
        self.assertEqual(" ".join([_SECRET_MARKER] * len(CHAIN)), covered)


class ALabelThatNeverSettlesIsHiddenWhole(unittest.TestCase):
    def test_the_reader_sees_only_the_mask_for_a_label_still_changing(self) -> None:
        # A cover that finds something more every time it looks.
        with mock.patch.object(
            rows.HEADERS, "cover_label", side_effect=lambda label: label + " more"
        ):
            self.assertEqual(_SECRET_MARKER, rows.redact_project_label("billing-service"))


class HeaderValuesAreSearchedForAfterTheOthers(unittest.TestCase):
    def test_a_password_stays_hidden_beside_a_header_value_that_is_part_of_a_longer_word(
        self,
    ) -> None:
        # One list reads the three as a single run, and the run ends inside a longer word, so
        # nothing in it is masked.
        values = value_scrub.MaskedValues(("Zq9x",), ("=/def7'",))
        shown = value_scrub.scrub("Zq9xZq9x=/def7'/", values).text
        self.assertEqual(f"{_SECRET_MARKER}{_SECRET_MARKER}=/def7'/", shown)


if __name__ == "__main__":
    unittest.main()
