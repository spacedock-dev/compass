#!/usr/bin/env python3
"""Compute the Codex parser stamp per Python AST family and add the compatible entries.

`codex_case_sources.parser_digest()` fingerprints the runtime files that derive a Codex case.
Changing one changes the stamp, and the frozen Codex packets are then refused as
`frozen-on-another-parser` unless `COMPATIBLE_PARSER_STAMPS` maps the new stamp to the one the
cases were frozen under. The AST renders differently on Python 3.12, 3.13/3.14 and 3.15, so each
family needs its own entry. This script does that arithmetic. It does not decide whether the
change is compatible: that is the author's call, under the rule in docs/abstention/README.md
("Changing a runtime file in the Codex parser fingerprint").

    python3 scripts/codex_parser_stamp.py                 # report every family
    python3 scripts/codex_parser_stamp.py --here          # this interpreter only
    python3 scripts/codex_parser_stamp.py --add "reason"  # write the missing entries

Read-only unless `--add` is given. Standard library only.
"""

from __future__ import annotations

import argparse
import ast
import json
import shutil
import subprocess
import sys
import textwrap
from dataclasses import dataclass
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
REPO = SCRIPTS.parent
COMPAT = SCRIPTS / "codex_case_source_compat.py"
FIXTURE = SCRIPTS / "tests" / "fixtures" / "codex-qualification-main-652092274.json"
TABLE = "COMPATIBLE_PARSER_STAMPS"
PROBE_SECONDS = 60

# The fixture records one frozen stamp per Python version. A family is the versions whose ASTs
# render alike, so they share a raw stamp for the same source and the same frozen value.
FAMILIES: dict[str, tuple[str, ...]] = {
    "3.12": ("3.12",),
    "3.13-3.14": ("3.13", "3.14"),
    "3.15": ("3.15",),
}
DISCOVERED = ("python3.12", "python3.13", "python3.14", "python3.15")

DOC = "docs/abstention/README.md"
HEADING = "Changing a runtime file in the Codex parser fingerprint"


class StampError(Exception):
    """A refusal the operator can act on; the message says how."""


def family_of(version: str) -> str:
    major, minor = (int(part) for part in version.split(".")[:2])
    if (major, minor) < (3, 13):
        return "3.12"
    return "3.13-3.14" if (major, minor) < (3, 15) else "3.15"


def raw_stamp() -> str:
    """This interpreter's stamp with the compatibility table ignored."""
    sys.path.insert(0, str(SCRIPTS))
    import codex_case_source_compat as compat  # noqa: PLC0415 - path set just above
    import codex_case_sources as sources  # noqa: PLC0415 - path set just above

    # `sources` holds this same dict object, so clearing it hides every mapping without
    # touching a fingerprinted file. Restore it so a caller in this process is unaffected.
    saved = dict(compat.COMPATIBLE_PARSER_STAMPS)
    compat.COMPATIBLE_PARSER_STAMPS.clear()
    try:
        return sources.parser_digest()
    finally:
        compat.COMPATIBLE_PARSER_STAMPS.update(saved)


def fingerprinted_files() -> list[str]:
    """Repository-relative files `parser_digest()` reads, in the order it reads them."""
    sys.path.insert(0, str(SCRIPTS))
    import codex_case_sources as sources  # noqa: PLC0415 - path set just above

    read_bytes = Path.read_bytes
    seen: list[str] = []

    def record(path: Path) -> bytes:
        seen.append(str(path.resolve().relative_to(REPO.resolve())))
        return read_bytes(path)

    Path.read_bytes = record  # type: ignore[method-assign,assignment]
    try:
        sources.parser_digest()
    finally:
        Path.read_bytes = read_bytes  # type: ignore[method-assign]
    return seen


def guidance() -> str:
    """What a failing stamp test tells the person who changed a fingerprinted file."""
    files = "\n".join(f"  - {name}" for name in fingerprinted_files())
    return (
        "The Codex parser stamp changed. A fingerprinted file is different, so the frozen Codex "
        "packets would be refused as frozen-on-another-parser.\n\n"
        f"Fingerprinted files:\n{files}\n\n"
        "A compatible stamp in scripts/codex_case_source_compat.py claims the frozen Codex "
        "evidence is still valid for the new code. Add one only when no Codex derivation path "
        "calls what you changed. Otherwise the packets are stale and need a re-freeze.\n\n"
        f'Procedure: {DOC}, section "{HEADING}", step 3: '
        "python3 scripts/codex_parser_stamp.py --add REASON, then run this test on Python 3.12 "
        "to 3.15."
    )


@dataclass(frozen=True)
class Probe:
    """One interpreter's answer: its version and raw stamp."""

    python: str
    version: str
    stamp: str


def probe(python: str) -> Probe:
    """Ask `python` for its version and raw stamp, in isolated mode."""
    try:
        done = subprocess.run(  # noqa: S603 - the interpreter is the operator's own argument
            [python, "-I", str(Path(__file__).resolve()), "--here", "--json"],
            capture_output=True,
            text=True,
            check=False,
            timeout=PROBE_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise StampError(f"{python}: could not run ({error})") from error
    if done.returncode != 0:
        raise StampError(f"{python}: exited {done.returncode}: {done.stderr.strip()[-300:]}")
    try:
        row = json.loads(done.stdout)
        return Probe(python, str(row["version"]), str(row["stamp"]))
    except (ValueError, KeyError, TypeError) as error:
        raise StampError(f"{python}: unreadable answer") from error


def discover() -> list[str]:
    found: list[str] = []
    for name in DISCOVERED:
        path = shutil.which(name)
        if path and path not in found:
            found.append(path)
    return found


def read_table(text: str) -> dict[str, str]:
    for node in ast.parse(text).body:
        if isinstance(node, ast.AnnAssign) and getattr(node.target, "id", "") == TABLE:
            value = ast.literal_eval(node.value) if node.value else None
            if isinstance(value, dict):
                return {str(key): str(item) for key, item in value.items()}
    raise StampError(f"{TABLE} not found in the compatibility file")


def read_frozen(fixture: Path) -> dict[str, str]:
    """Frozen stamp per family, from the fixture's per-version record."""
    recorded = json.loads(fixture.read_text())["parser_stamps"]
    frozen: dict[str, str] = {}
    for family, versions in FAMILIES.items():
        values = {recorded[v] for v in versions if v in recorded}
        if len(values) > 1:
            raise StampError(f"the fixture records different frozen stamps within {family}")
        if values:
            frozen[family] = values.pop()
    return frozen


@dataclass(frozen=True)
class Row:
    family: str
    status: str  # current, compatible, needs-entry, missing-interpreter, unrecorded
    raw: str = ""
    frozen: str = ""
    python: str = ""


def _row(
    family: str, answered: Probe | None, target: str, frozen: dict[str, str], table: dict[str, str]
) -> tuple[Row, str | None]:
    if answered is None:
        return Row(family, "missing-interpreter", frozen=target), None
    raw, python = answered.stamp, answered.python
    if raw == target:
        return Row(family, "current", raw, target, python), None
    if raw in table:
        problem = f"{family}: the table maps {raw[:12]} elsewhere" if table[raw] != target else None
        return Row(family, "compatible", raw, target, python), problem
    if raw in frozen.values():
        problem = f"{family}: {raw[:12]} is already a frozen stamp of another family"
        return Row(family, "needs-entry", raw, target, python), problem
    return Row(family, "needs-entry", raw, target, python), None


def plan(
    probes: list[Probe], frozen: dict[str, str], table: dict[str, str]
) -> tuple[list[Row], list[str]]:
    """One row per family the fixture records or an interpreter answered for, plus refusals."""
    by_family: dict[str, Probe] = {}
    problems: list[str] = []
    for item in probes:
        family = family_of(item.version)
        earlier = by_family.get(family)
        if earlier and earlier.stamp != item.stamp:
            problems.append(
                f"{earlier.python} and {item.python} are both {family} but disagree on the stamp"
            )
        by_family.setdefault(family, item)
    rows: list[Row] = []
    for family in FAMILIES:
        answered, target = by_family.get(family), frozen.get(family)
        if target is None:
            if answered:
                rows.append(Row(family, "unrecorded", answered.stamp, "", answered.python))
            continue
        row, problem = _row(family, answered, target, frozen, table)
        rows.append(row)
        if problem:
            problems.append(problem)
    return rows, problems


def add_entries(text: str, entries: list[tuple[str, str]], reason: str) -> str:
    """Insert entries, under one comment, before the closing brace of the table."""
    if not reason.strip() or "\n" in reason or "\r" in reason:
        raise StampError("--add needs a one-line reason")
    table = read_table(text)
    fresh = [(raw, frozen) for raw, frozen in entries if raw not in table]
    if not fresh:
        return text
    lines = text.splitlines(keepends=True)
    for node in ast.parse(text).body:
        if isinstance(node, ast.AnnAssign) and getattr(node.target, "id", "") == TABLE:
            close = (node.end_lineno or 0) - 1
            break
    else:
        raise StampError(f"{TABLE} not found in the compatibility file")
    if lines[close].strip() != "}":
        raise StampError("the table does not end on a line of its own")
    block = [
        f"    # {line}\n"
        for line in textwrap.wrap(reason.strip(), width=94, break_long_words=False)
    ]
    for raw, frozen in fresh:
        block += [f'    "{raw}": (\n', f'        "{frozen}"\n', "    ),\n"]
    return "".join(lines[:close] + block + lines[close:])


def report(rows: list[Row], problems: list[str]) -> list[str]:
    out = []
    for row in rows:
        detail = f"{row.python}: raw {row.raw[:12]}" if row.python else "no interpreter found"
        goal = f", frozen {row.frozen[:12]}" if row.frozen else ""
        out.append(f"{row.family:<10} {row.status:<19} {detail}{goal}")
    out.extend(f"refused: {problem}" for problem in problems)
    return out


def act(args: argparse.Namespace, rows: list[Row], problems: list[str]) -> int:
    """Print the verdict and, with `--add`, write the entries. Exit status is the verdict."""
    needed = [row for row in rows if row.status == "needs-entry"]
    missing = [row.family for row in rows if row.status == "missing-interpreter"]
    if problems:
        return 2
    if missing:
        written = "nothing written: " if args.add is not None else ""
        print(f"{written}no interpreter for {', '.join(missing)}; pass --python PATH for each")
        return 2
    if not needed:
        print("nothing to add" if args.add is not None else "no entries needed")
        return 0
    if args.add is None:
        print(f'entries needed: run again with --add "<reason>" ({DOC}, "{HEADING}")')
        return 1
    updated = add_entries(
        args.compat.read_text(), [(row.raw, row.frozen) for row in needed], args.add
    )
    args.compat.write_text(updated)
    print(f"added {len(needed)} entries to {args.compat}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0] if __doc__ else None)
    parser.add_argument("--here", action="store_true", help="print this interpreter only")
    parser.add_argument(
        "--files", action="store_true", help="print the fingerprinted files, one per line"
    )
    parser.add_argument("--json", action="store_true", help="with --here: one JSON object")
    parser.add_argument(
        "--python", action="append", default=[], metavar="PATH", help="an interpreter; repeatable"
    )
    parser.add_argument("--add", metavar="REASON", help="write the missing entries")
    parser.add_argument("--compat", type=Path, default=COMPAT, help="the compatibility file")
    parser.add_argument("--fixture", type=Path, default=FIXTURE, help="the frozen-stamp fixture")
    args = parser.parse_args(argv)

    if args.files:
        print("\n".join(fingerprinted_files()))
        return 0
    version = f"{sys.version_info.major}.{sys.version_info.minor}"
    if args.here:
        stamp = raw_stamp()
        if args.json:
            print(json.dumps({"version": version, "family": family_of(version), "stamp": stamp}))
        else:
            print(f"python {version}  family {family_of(version)}  raw stamp {stamp}")
        return 0

    try:
        pythons = args.python or [*discover(), sys.executable]
        probes = [probe(python) for python in dict.fromkeys(pythons)]
        rows, problems = plan(
            probes, read_frozen(args.fixture), read_table(args.compat.read_text())
        )
        print("\n".join(report(rows, problems)))
        return act(args, rows, problems)
    except StampError as error:
        print(f"refused: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
