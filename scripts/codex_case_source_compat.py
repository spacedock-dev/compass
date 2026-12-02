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
}
