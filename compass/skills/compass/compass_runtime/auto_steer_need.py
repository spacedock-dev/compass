"""Whether a session needs a word from Compass now. Only "needed" lets a note go out.

A good moment is not a need (owner, 2026-12-29: no nit-picking, speak only when the session would
otherwise leave the goal). No check has been shown to tell the two apart yet, so this answers
"can't tell" for every session and Compass sends nothing. There is no setting that changes it.
`tests/auto_steer_forced_need.py` replaces `check` to try the rest on a board of its own.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

NEEDED: Final = "needed"
NOT_NEEDED: Final = "not-needed"
CANT_TELL: Final = "cant-tell"
# Said wherever notes are switched on, so nobody waits for one that cannot come.
BUILT: Final = False


def check(
    *,
    goal: str,  # noqa: ARG001 - what the check will be given; nothing reads it yet
    lines: Sequence[str],  # noqa: ARG001
    since_person: Sequence[Mapping[str, Any]],  # noqa: ARG001
) -> str:
    return CANT_TELL
