"""What `server.py` runs: the terminal client's short operations, else the CLI.

`cli` is imported inside the function and nowhere else: it loads every collector, and a short
operation must not pay for that.
"""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

from compass_runtime import terminal_dispatch

if TYPE_CHECKING:
    from collections.abc import Sequence


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    # Packaging checks the library loaded by the frozen executable itself.
    if getattr(sys, "frozen", False) and args == ["--check-bundled-openssl"]:
        import ssl  # noqa: PLC0415

        if ssl.OPENSSL_VERSION_INFO < (3, 5, 0):
            print(f"found {ssl.OPENSSL_VERSION}; need OpenSSL 3.5.0 or newer", file=sys.stderr)
            return 1
        print(ssl.OPENSSL_VERSION)
        return 0
    if args[:1] == ["--monitor-sidecar"]:
        from compass_runtime import terminal_monitor  # noqa: PLC0415

        return terminal_monitor.sidecar(args[1], args[2]) if len(args) == 3 else 2
    if terminal_dispatch.handles(args):
        return terminal_dispatch.run(args)
    from compass_runtime import cli  # noqa: PLC0415

    return cli.main(args)
