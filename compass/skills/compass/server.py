#!/usr/bin/env python3
"""Launch the Compass dashboard."""

import sys

from compass_runtime.entry import main

if __name__ == "__main__":
    # Packaging checks the library loaded by the frozen executable itself.
    if getattr(sys, "frozen", False) and sys.argv[1:] == ["--check-bundled-openssl"]:
        import ssl

        if ssl.OPENSSL_VERSION_INFO < (3, 5, 0):
            raise SystemExit(f"found {ssl.OPENSSL_VERSION}; need OpenSSL 3.5.0 or newer")
        print(ssl.OPENSSL_VERSION)
        raise SystemExit(0)
    raise SystemExit(main())
