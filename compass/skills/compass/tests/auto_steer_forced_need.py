"""TEST ONLY: a board on which every good moment counts as a need, so notes really go out.

The shipped check answers "can't tell" and sends nothing. This replaces it in one process, for a
trial or a walk, and refuses the everyday Compass folder: a session reads its permission from its
own `COMPASS_HOME`, so no session outside the trial can receive a note from here.

    COMPASS_HOME=<a folder of its own> python3 <this file> --port 4812 --no-update-check
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from compass_runtime import auto_steer_need, cli


def main(argv: list[str]) -> int:
    home = os.environ.get("COMPASS_HOME", "").strip()
    if not home or Path(home).resolve() == (Path.home() / ".compass").resolve():
        print("Set COMPASS_HOME to a folder of its own first.", file=sys.stderr)
        return 2
    if "--daemon" in argv:
        print("Run this in the foreground: a daemon would start without it.", file=sys.stderr)
        return 2
    auto_steer_need.check = lambda **_: auto_steer_need.NEEDED
    return cli.main(argv)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
