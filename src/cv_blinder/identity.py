"""Whether two blind CVs print as the same person.

The blinding scheme is the defect. `display_name` is *first name + surname initial*
and `ref_code` is *both initials*, so two different people who share a first name and
a surname letter become one document identity — and nothing else in this pipeline can
see it. The PII gate passes both, both QA reports are clean, and the filenames differ
because the headlines differ, so a folder listing looks like two documents for two
people.

Shipped 2026-08-14 in a five-CV batch: `Lars_Becker_CV.pdf` and
`Lars_Brandt-CV.pdf` both printed as **Lars B.**, ref **LB**, and the whole set
went to the staffing desk. The desk's two natural readings are "duplicate, ignore one"
and "same candidate, two versions". Both silently drop a real person from the bid, and
neither looks like an error from the outside. `Anna K.` and `Adam K.` collide the
same way on **AK**.

It got more expensive without the code changing. A one-slide layout has no photo, so
the template's picture frame carries the ref code at 26pt — the colliding token moved
from a 7pt line in an A4 footer to the most prominent thing on the page.

**This module detects and never resolves.** The disambiguation scheme is a staffing-desk
decision, not the tool's to invent: `LB2`, a second surname letter (`Le B.` / `Lu B.`),
or nothing in the document and a sentence in the covering mail. Renaming a candidate
automatically would also change a filename someone already holds. So the job here is to
make the collision impossible to miss and leave the choice where it belongs.

`ref_code` is the whole key. A shared `display_name` implies a shared first name and
surname initial, which implies a shared `ref_code` — so grouping on the code catches
every name collision as well, plus the `AK` case that a name comparison misses.
"""

import json
import unicodedata
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Identity:
    """How one finished document identifies its candidate."""

    ref_code: str
    display_name: str
    headline: str
    path: Path

    def __str__(self) -> str:
        return f"{self.display_name} — {self.headline} (`{self.path.name}`)"


@dataclass(frozen=True)
class Collision:
    """Two or more documents printing the same ref code."""

    ref_code: str
    identities: tuple[Identity, ...]

    @property
    def certain(self) -> bool:
        """True when the documents cannot be one person under two headlines.

        Different display names behind one ref code means different *first names* —
        `Anna K.` and `Adam K.` on `AK`. That is two people, with no benign reading.
        A shared display name is the ambiguous case: two Lars B.s, or one Lars B.
        printed twice, and only a human holding the source CVs can say which.
        """
        return len({i.display_name for i in self.identities}) > 1

    def describe(self) -> str:
        if self.certain:
            names = " and ".join(sorted({i.display_name for i in self.identities}))
            return (
                f"**`{self.ref_code}` is printed for {names} — different people sharing "
                f"one ref code.** On a one-slide layout that code is the 26pt token in the "
                f"photo frame. Disambiguate before these go anywhere near a bid."
            )
        return (
            f"**`{self.ref_code}` ({self.identities[0].display_name}) is printed by "
            f"{len(self.identities)} documents.** Either two candidates who share a first "
            f"name and a surname initial, or one candidate printed twice. The blind "
            f"documents cannot tell you which — check the source CVs. If it is two "
            f"people, disambiguate; if it is one, delete the stale document."
        )


#: The convention since 2026-08-25: a replaced blind CV moves here rather than being
#: deleted. Archived copies are not in circulation, so counting them as rival claims on a
#: ref code buries the real collisions — measured on the live corpus they were six of the
#: seven findings. Walk one directly and it is still audited; the skip is relative.
SUPERSEDED = "_superseded"


def read_identities(*paths: Path, include_superseded: bool = False) -> list[Identity]:
    """Every `*.blind.json` under `paths`, read for its identity fields alone.

    Deliberately `json.loads` rather than `BlindCV.model_validate_json`: this has to
    keep working across schema changes, because the corpus it audits is every document
    ever printed and an older file that no longer validates is exactly the one most
    worth checking. A file missing a ref code is skipped rather than fatal.
    """
    found: list[Identity] = []
    for root in paths:
        for file in sorted(root.rglob("*.blind.json")):
            if not include_superseded and SUPERSEDED in file.relative_to(root).parts:
                continue
            try:
                data = json.loads(file.read_text(encoding="utf-8"))
            except OSError, json.JSONDecodeError:
                continue
            if ref := str(data.get("ref_code") or "").strip():
                found.append(
                    Identity(
                        ref_code=ref,
                        display_name=str(data.get("display_name") or "").strip(),
                        headline=str(data.get("headline") or "").strip(),
                        path=file,
                    )
                )
    return found


def _by_code(identities: list[Identity]) -> dict[str, list[Identity]]:
    grouped: dict[str, list[Identity]] = {}
    for identity in identities:
        grouped.setdefault(identity.ref_code, []).append(identity)
    return grouped


def _candidates(group: list[Identity]) -> set[tuple[str, str]]:
    return {(i.display_name, i.headline) for i in group}


def collisions(identities: list[Identity]) -> list[Collision]:
    """Ref codes claimed by more than one *candidate*, certain ones first.

    The test is distinct name-and-headline pairs behind one code, not distinct files.
    One candidate legitimately owns several documents: a slide and an A4
    document of the same person are the standard pair, and they carry identical identity and
    identical headline. Counting files reported four such pairs as collisions on the
    live corpus and buried the one real finding underneath them — and a check that cries
    wolf six times out of seven is a check nobody reads.

    Two *different* people cannot reach an identical name and headline and still be two
    files in one folder: `filename_stem` is built from both, so they would collide on the
    filename and one would silently overwrite the other. So a collapsed group is always
    one candidate in several formats or folders. (That overwrite is a real and separate
    defect; it is in `BACKLOG.md`, not here.)
    """
    found = [
        Collision(ref_code=ref, identities=tuple(group))
        for ref, group in _by_code(identities).items()
        if len(_candidates(group)) > 1
    ]
    return sorted(found, key=lambda c: (not c.certain, c.ref_code))


def restated(identities: list[Identity]) -> dict[str, list[Identity]]:
    """One candidate holding several documents — the benign shape, reported separately.

    Not a collision, and not silence either: a reviewer who can see three files for `NH`
    should be told the tool looked at them and concluded they are one person, rather than
    left wondering whether it missed them.
    """
    return {
        ref: group
        for ref, group in _by_code(identities).items()
        if len(group) > 1 and len(_candidates(group)) == 1
    }


# --- issuing a code that stays issued ------------------------------------------


#: Stroked letters NFKD does not decompose. Polish `ł` is the one that matters here.
_STROKED = str.maketrans({"ł": "l", "Ł": "L", "ø": "o", "Ø": "O", "đ": "d", "Đ": "D"})


def _key(full_name: str) -> str:
    """Match a candidate across spellings of their own name.

    Diacritics are folded because the two places a name is read from disagree: a filename
    is transliterated and the document is not, so the same person arrives as
    `pawel_gasior_cv` and as `GĄSIOR`. Keying on the literal string would issue that person
    a second code on the run that happened to read the other spelling, which is the exact
    failure a registry exists to prevent.

    Folding only affects *matching*. The name is stored as given, so the file a human
    reads to answer "who is LB2?" still shows the real spelling.
    """
    folded = " ".join(full_name.split()).translate(_STROKED)
    folded = unicodedata.normalize("NFKD", folded)
    return "".join(c for c in folded if not unicodedata.combining(c)).casefold()


def load_registry(path: Path) -> list[dict[str, str]]:
    """The append-only issue log, oldest first. Absent file reads as empty."""
    if not path.exists():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    return list(data.get("issued", []))


def issue(path: Path, full_name: str, base: str) -> str:
    """This candidate's ref code, allocated once and never recomputed.

    The alternative — deriving a suffix from whoever else is in the folder right now —
    looks simpler and is wrong: sort two Larss alphabetically today, add a third whose
    surname sorts first tomorrow, and every code shifts under documents already sent.
    So a code is *issued* against the candidate's full name and recorded, and every
    later run of that person reads back the same code.

    Recording it costs a file that maps codes to real names, which is why it lives
    outside the repo, beside the source CVs: same sensitivity as the CVs
    it indexes. Hashing the names instead would obfuscate rather than protect — the
    candidate pool is small enough to brute-force — and the source CVs sit in the same
    tree, so it would buy nothing for the machinery it costs.
    """
    issued = load_registry(path)
    key = _key(full_name)

    for record in issued:
        if _key(record.get("name", "")) == key:
            return record["code"]

    taken = {record["code"] for record in issued}
    code = (
        base
        if base not in taken
        else next(f"{base}{n}" for n in range(2, len(taken) + 3) if f"{base}{n}" not in taken)
    )
    issued.append({"name": " ".join(full_name.split()), "code": code})
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"issued": issued}, indent=2, ensure_ascii=False), encoding="utf-8")
    return code
