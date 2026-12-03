"""Prior Codex parser stamps for exact, compatible source fingerprints."""

# ruff: noqa: INP001 - standalone scripts share this stamp table

# The freezer's retained-history check refuses more cases. For cases it still
# admits, the derived data is identical and revalidation runs the new check.
# Preserve the stamps from main at 652092274, which supplied the merged runtime.
# A full AST fingerprint lets later semantic changes invalidate packets as usual.
# Python 3.12, 3.13/3.14 and 3.15 render these ASTs differently.
COMPATIBLE_PARSER_STAMPS: dict[str, str] = {
    "e42c57d2b33727827d3f1cd82b42f5feaa7bbd60e356f9e798eb71d4b9c1a6b6": (
        "82e5e1c852682a7f0957918210147f6e6b2c2fa7c648f23bd76f3c76af11a43d"
    ),
    "32434bedf9e09c755d9c33ccecf33efd2914316dea4fe0a4c5a61c1007b4eb0b": (
        "e50039d9c205e31d04b8cd7ac3b5929f7fff852a263d0f3ad5af53421e04f5af"
    ),
    "0b28dfceb112fd1550ee9b78bed80321cca29ba514302cfd8f883c2b29121c71": (
        "e43eaf9791f53f9453f734b6a1167bf9b0283c1c62a887c95a237aeb0e447b46"
    ),
    # The Plan page's checkout reader in io.py changed (#1214). Only the plan session join
    # calls it, the Codex derivation reads none of it, and the frozen cases revalidate.
    "a090c4040526bb03e0e733f2f7b14309d4c249772c5a1752cfcef8adb141fd03": (
        "82e5e1c852682a7f0957918210147f6e6b2c2fa7c648f23bd76f3c76af11a43d"
    ),
    "1578b4092c1fc5a262be3572a1aafa4becd7b7f3ced0e17f6c3d23a129538997": (
        "e50039d9c205e31d04b8cd7ac3b5929f7fff852a263d0f3ad5af53421e04f5af"
    ),
    "4323f865fe92fb0dca8d6b8afe59e5108c3c118315947c4b763af35516655448": (
        "e43eaf9791f53f9453f734b6a1167bf9b0283c1c62a887c95a237aeb0e447b46"
    ),
    # The Plan page's checkout reader in io.py now reads Git config continuations (#1238). Only
    # the plan session join calls it, the Codex derivation reads none of it, and the frozen
    # cases revalidate.
    "8f2a761ca887839957d3631d89eb82cf6a27f9ca4302d85ac72b4699dda2bd3b": (
        "82e5e1c852682a7f0957918210147f6e6b2c2fa7c648f23bd76f3c76af11a43d"
    ),
    "c123d7fa0a7ca8a39cd884f37200cd24a05e479e8146a1db42d7baf60d4b5a0f": (
        "e50039d9c205e31d04b8cd7ac3b5929f7fff852a263d0f3ad5af53421e04f5af"
    ),
    "8a85da22e4dc0c56084d62a3107f81d2550e5549dada123a66731aab946bb2ed": (
        "e43eaf9791f53f9453f734b6a1167bf9b0283c1c62a887c95a237aeb0e447b46"
    ),
    # The Plan page's checkout reader in io.py now reads the config forms Git accepts and looks for
    # legacy remote files (#1241, #1242). Only the plan session join calls it, the Codex
    # derivation reads none of it, and the frozen cases revalidate.
    "7a02275a0d9cfc29c4b367cf55928c8a788ea1953b736bb5d3173d0150c08e3b": (
        "82e5e1c852682a7f0957918210147f6e6b2c2fa7c648f23bd76f3c76af11a43d"
    ),
    "738f3c9aeb2d759b2dedc440d652aebae13bdc3320cae61b25332df4e4ac2e60": (
        "e50039d9c205e31d04b8cd7ac3b5929f7fff852a263d0f3ad5af53421e04f5af"
    ),
    "a390cde325c14105b3639bd3612afdbfc130fc5b050b1fbeddeadcc9df82fe07": (
        "e43eaf9791f53f9453f734b6a1167bf9b0283c1c62a887c95a237aeb0e447b46"
    ),
}
