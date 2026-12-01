"""Prior Codex parser stamps for exact, compatible source fingerprints."""

# ruff: noqa: INP001 - standalone scripts share this stamp table

# The freezer's retained-history check refuses more cases. For cases it still
# admits, the derived data is identical and revalidation runs the new check.
# A full AST fingerprint lets later changes invalidate packets as usual.
# Python 3.12, 3.13/3.14 and 3.15 render these ASTs differently.
COMPATIBLE_PARSER_STAMPS: dict[str, str] = {
    "6697c837c79659a30e7403ec2c9b7d70301821b4b6d567c084122442987e7f0b": (
        "847f2b394ba4996e2584022cfb02c865a597a81dfaf7915aef8b036f6347cfc4"
    ),
    "bb885ce10cd04dc142c9b615d266f4b0ad1907c88e9cbb420ffd7a79595d0c92": (
        "ef27d3caa0b64856e3f07e3f631ba9c80c01da003fd39504b307ab3ba6d0ac68"
    ),
    "b9be2ff135177fc8a70ea911d2c9f61fdd32ce01b5632cc2932a98f8cbd383de": (
        "db6359523010a6dbf71c76eadeb032f23692375a0f78d82816067021b3c49b34"
    ),
}
