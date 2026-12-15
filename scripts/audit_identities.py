"""Ref-code collisions across every blind CV already on disk.

The pipeline checks its own output folder on each run, which covers a batch and covers
the next document added to a set. It cannot cover the corpus that already exists: the
bid folder, the recruitment folder and the repo hold documents printed months
apart into different directories, and the two known collisions (`LB`, `MW`) were shipped
before any check existed.

So this walks whatever folders you give it, as one population:

    uv run python scripts/audit_identities.py \\
        "$DATA/bids/blind-cvs" \\
        "$DATA/candidates/blind-cvs"

Exits non-zero when a ref code is claimed by more than one document, so it can gate a
batch before it is sent. It reports and never renames: the disambiguation scheme is the
staffing desk's call, and a rename changes a filename someone may already hold.

`_superseded/` is skipped unless you pass `--include-superseded`: an archived copy is not
in circulation, and counting archived copies as rival claims was six of the seven findings
on the first run against the live corpus.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from cv_blinder.identity import collisions, read_identities, restated  # noqa: E402


def main(argv: list[str]) -> int:
    roots = [Path(a).expanduser() for a in argv if not a.startswith("--")]
    if not roots:
        print(__doc__)
        return 2

    missing = [r for r in roots if not r.exists()]
    for root in missing:
        print(f"no such folder: {root}", file=sys.stderr)
    if missing:
        return 2

    include_superseded = "--include-superseded" in argv
    identities = read_identities(*roots, include_superseded=include_superseded)
    found = collisions(identities)
    benign = restated(identities)

    codes = len({i.ref_code for i in identities})
    print(f"{len(identities)} blind CVs, {codes} distinct ref codes, {len(found)} collisions\n")

    for collision in found:
        mark = "CERTAIN " if collision.certain else "AMBIGUOUS"
        print(f"[{mark}] {collision.ref_code}")
        for identity in collision.identities:
            print(f"    {identity.display_name:<14} {identity.headline}")
            print(f"    {'':<14} {identity.path}")
        print(f"    -> {_plain(collision.describe())}\n")

    if benign:
        print("Same candidate, several documents — checked and not collisions:")
        for ref, group in sorted(benign.items()):
            where = ", ".join(sorted(i.path.parent.name for i in group))
            print(f"    {ref:<4} {group[0].display_name:<14} {len(group)} files  [{where}]")
        print()

    if not found:
        print("No ref code is claimed by more than one candidate.")
    return 1 if found else 0


def _plain(text: str) -> str:
    return text.replace("**", "").replace("`", "")


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
