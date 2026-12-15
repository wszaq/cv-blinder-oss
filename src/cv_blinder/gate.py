"""Stage 7 — the check that decides whether a PDF is allowed to exist.

Two passes, and only the first can stop a run:

1. **The hard gate.** Read the text back out of the finished PDF and assert that
   none of the literals `scrub` removed survive. This is the whole reason
   scrubbing happens before extraction: the gate is not sweeping with regexes and
   hoping, it is checking against the exact strings that were taken out. A
   hand-made blind CV in this project's sample set shipped a live mobile number
   to a client; this is the check that catches that.

2. **The QA report.** Everything else worth a human's attention — duplicated
   role headings, third-person ABOUT, unrecognised sections, what the policy
   dropped. Non-blocking by design: it is a reviewer's checklist, not a verdict.
"""

import re
import shutil
import subprocess
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from .brand import DEFAULT_BRAND, Brand
from .certs import certifications, placement
from .identity import Collision
from .quality import (
    MIN_DATE_POINTS,
    RETENTION_FLOOR,
    completeness,
    identifying_claims,
    lost_titles,
    role_detail,
)
from .schema import (
    MAX_COMPETENCY_CHARS,
    MAX_FACT_CHARS,
    MAX_LEAD_CHARS,
    MAX_PROJECT_CHARS,
    BlindCV,
    PIIKind,
    SectionType,
    SlideContent,
)
from .scrub import (
    BARE_URL_RE,
    EMAIL_RE,
    LINKEDIN_RE,
    PHONE_RE,
    URL_RE,
    ScrubResult,
    _plausible_phone,
    is_initial,
    nothing_to_blind,
)

#: Belt and braces beside the literal check: a number the scrubber never saw, or
#: one a hand edit reintroduced, still has to be caught.
#:
#: The two URL sweeps are the `from_html` case above all — that path hands the gate
#: an empty `ScrubResult`, so the untargeted sweep is the only check a hand-edited
#: document gets, and a pasted-back profile link is precisely what it must catch.
#: Order is load-bearing: the stricter pattern runs first, so the schemeless sweep
#: finds a bare `credly.com/users/<slug>` inside an already-reported `https://…`
#: hit and skips it rather than reporting the same link twice.
SWEEPS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("email address", EMAIL_RE),
    ("LinkedIn URL", LINKEDIN_RE),
    ("phone number", PHONE_RE),
    ("URL", URL_RE),
    ("profile URL", BARE_URL_RE),
)

#: Placeholders must never reach a client-facing page either.
PLACEHOLDER_RE = re.compile(r"<<[A-Z]+_\d+>>")


#: Surname-shaped tokens are not swept for: too many false positives against
#: employer names. The literal check covers the surname exactly.


class GateFailed(RuntimeError):
    """The PDF contains something that must never leave the building."""


@dataclass
class Finding:
    kind: str
    detail: str


@dataclass
class GateResult:
    leaks: list[Finding] = field(default_factory=list)
    notes: list[Finding] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.leaks


def pdf_text(path: Path, *, layout: bool = True) -> str:
    """Read a PDF back as text. `pdftotext` if present, else pdfplumber.

    `layout=False` gives reading order. Use it to find a phrase that may wrap: with
    `-layout`, a wrapped line in the right column is joined to the text beside it in
    the left column.
    """
    if binary := shutil.which("pdftotext"):
        result = subprocess.run(
            [binary, *(["-layout"] if layout else []), str(path), "-"],
            capture_output=True,
            text=True,
            timeout=60,
        )
        if result.returncode == 0:
            return result.stdout

    import pdfplumber

    with pdfplumber.open(path) as pdf:
        return "\n".join(page.extract_text() or "" for page in pdf.pages)


def check(pdf: Path, scrubbed: ScrubResult, *, allowed_name: str | None = None) -> GateResult:
    """Hard gate. Raises nothing — the caller decides what a failure means."""
    text = pdf_text(pdf)
    result = GateResult()

    # Ground truth first: the exact strings that were removed. Case-insensitively,
    # because a running header uppercases the name — which is precisely how a
    # surname survived onto all four pages of one hand-made sample.
    lowered = text.lower()
    name_check_text = text
    if allowed_name:
        # PDF text extraction may insert layout whitespace between any glyphs in a
        # visually continuous heading (for example ``KATARZY NA STELMACH``). Permit
        # that only for the complete explicitly allowed name; a surname elsewhere
        # remains in ``name_check_text`` and still fails below.
        allowed_name_pattern = r"\s+".join(
            r"\s*".join(re.escape(char) for char in part) for part in allowed_name.split()
        )
        name_check_text = re.sub(
            rf"(?<![\w]){allowed_name_pattern}(?![\w])", "", name_check_text, flags=re.I
        )
    for item in scrubbed.items:
        if not item.value:
            continue
        # A name is a word, and is matched as one — the same boundary the surname
        # check below has always used. Without it a short surname fails the gate on
        # the tool's own clean output: "Lis" sits inside "Polish" and "English", so
        # every CV that names a language sank. Contact details keep the substring
        # test, because an address or URL is not a word and can arrive re-wrapped.
        if item.kind is PIIKind.NAME:
            if re.search(rf"(?<![\w]){re.escape(item.value)}(?![\w])", name_check_text, re.I):
                result.leaks.append(Finding(kind=item.kind.value, detail=item.value))
        elif item.value.lower() in lowered:
            result.leaks.append(Finding(kind=item.kind.value, detail=item.value))
    # A surname that is already an initial is not searched for: the blinded header
    # "ADAM K." contains it by construction, so the gate would fail its own output.
    if scrubbed.last_name and not is_initial(scrubbed.last_name):
        surname = re.escape(scrubbed.last_name)
        if re.search(rf"(?<![\w]){surname}(?![\w])", name_check_text, re.I):
            result.leaks.append(Finding(kind="name", detail=scrubbed.last_name))

    # Then the untargeted sweep, for anything the scrubber never saw.
    known = {item.value for item in scrubbed.items}
    for label, pattern in SWEEPS:
        for match in pattern.finditer(text):
            value = match.group(0).strip()
            if value in known or any(value in leak.detail for leak in result.leaks):
                continue
            if pattern is PHONE_RE and not _plausible_phone(value):
                continue
            result.leaks.append(Finding(kind=label, detail=value))

    for match in PLACEHOLDER_RE.finditer(text):
        result.leaks.append(Finding(kind="placeholder", detail=match.group(0)))

    return result


def enforce(
    pdf: Path,
    scrubbed: ScrubResult,
    *,
    force: bool = False,
    allowed_name: str | None = None,
) -> GateResult:
    """Delete the PDF and raise unless it is clean.

    Deleting matters: a failed run must not leave a leaking document on disk for
    someone to find later and assume it passed.
    """
    result = check(pdf, scrubbed, allowed_name=allowed_name)
    if result.passed or force:
        return result

    pdf.unlink(missing_ok=True)
    listed = "\n".join(f"  - {f.kind}: {f.detail}" for f in result.leaks)
    raise GateFailed(
        f"Identifying data survived into the PDF, which has been deleted:\n{listed}\n"
        "Fix the input or re-run with --force to keep the file anyway."
    )


# --- the QA report -----------------------------------------------------------

_THIRD_PERSON = re.compile(r"\b(he|she|they|his|her|their)\b", re.I)
_FIRST_PERSON = re.compile(r"\b(I|my|me)\b")


def qa_report(
    cv: BlindCV,
    scrubbed: ScrubResult,
    gate: GateResult,
    *,
    brand: Brand = DEFAULT_BRAND,
    slide: SlideContent | None = None,
    collisions: Sequence[Collision] = (),
    pages: int = 0,
) -> str:
    """A reviewer's checklist. Never blocks; always written.

    The brand is stated because there is more than one: a reviewer holding two
    documents for the same candidate needs to know which design system each is in.

    For a one-slide brand it also carries the two things that layout adds and no
    other output has: what did not fit, and what a human still has to fill in.
    """
    lines = [
        f"# QA — {cv.display_name} – {cv.headline}",
        "",
        f"Ref code `{cv.ref_code}`. Printed in **{brand.name}** branding"
        + (" as a one-page slide" if brand.layout == "slide" else "")
        + f". {len(cv.sections)} sections, {sum(len(s.roles) for s in cv.sections)} roles, "
        + f"{role_detail(cv)} role facts.",
        "",
        *_collision_section(cv, collisions),
        "## PII gate",
        "",
        "✅ No removed literal survives into the PDF."
        if gate.passed
        else "❌ **FAILED** — " + "; ".join(f"{f.kind}: {f.detail}" for f in gate.leaks),
        "",
        f"{len(scrubbed.items)} items were removed before extraction: "
        + (", ".join(sorted({i.kind.value for i in scrubbed.items})) or "none"),
        "",
    ]

    if slide is not None:
        lines += _certification_section(cv, slide, pages)
        lines += _slide_sections(slide)

    if flags := _content_flags(cv, scrubbed, brand):
        lines += ["## Check these", "", *(f"- {flag}" for flag in flags), ""]

    if cv.dropped:
        lines += ["## Removed by policy", "", "| what | detail | why |", "|---|---|---|"]
        lines += [f"| {d.kind} | {_cell(d.detail)} | {d.reason} |" for d in cv.dropped]
        lines.append("")

    lines += [
        "## Sections rendered",
        "",
        "| # | type | heading | source heading |",
        "|---|---|---|---|",
    ]
    for index, section in enumerate(cv.sections, start=1):
        source = section.source_label or "—"
        lines.append(f"| {index} | `{section.type.value}` | {section.label or '—'} | {source} |")
    lines.append("")

    return "\n".join(lines)


def _collision_section(cv: BlindCV, found: Sequence[Collision]) -> list[str]:
    """Other documents printing this candidate's ref code.

    Sits directly under the header rather than with the content flags, because it is
    not a property of this CV: every check in this report can be green while the
    document still cannot be told apart from someone else's. It is also the one
    finding a reviewer cannot reach by reading the document in front of them.
    """
    mine = [c for c in found if c.ref_code == cv.ref_code]
    if not mine:
        return []
    lines = ["## 🔴 This ref code is not unique", ""]
    for collision in mine:
        lines += [f"- {collision.describe()}", ""]
        lines += [f"  - {other}" for other in collision.identities]
        lines.append("")
    lines += [
        "The tool does not rename anyone: the scheme is the staffing desk's call, and "
        "a rename changes a filename someone may already hold.",
        "",
    ]
    return lines


def _certification_section(cv: BlindCV, slide: SlideContent, pages: int) -> list[str]:
    found = certifications(cv)
    box = {"competencies": "Core Competencies", "projects": "Project Experience"}
    where = box[placement(slide, found)] if found else ""
    if pages > 1:
        where = f"page 2, under Project Experience (no room in {where} on page 1)"
    lines = ["## Certifications", ""]
    if not found:
        return lines + [
            "- No certifications section in this CV. Check the source CV: a certification "
            "named only inside other text is not picked up.",
            "",
        ]
    return lines + [
        f"✅ {len(found)} printed under `Certifications:` in "
        f"{where}, and each one is checked in the PDF text.",
        "",
        *(f"- {name}" for name in found),
        "",
    ]


def _slide_sections(slide: SlideContent) -> list[str]:
    """What the one-slide layout costs, and what it leaves for a human.

    Both sections are unconditional. "Nothing was left off" is a claim a reviewer
    needs to see stated, not inferred from a missing heading — an absent section
    reads as an absent check.
    """
    lines = [
        "## 🔴 Left off the slide",
        "",
        "One slide is a fixed frame, so this document is a **selection** from the "
        "approved blind CV, not all of it. Everything the slide does not carry is "
        "listed here. Read it before sending: the cut is the tool's, the judgement "
        "is yours.",
        "",
    ]
    if slide.omitted:
        lines += [f"- {item}" for item in slide.omitted]
    elif slide.is_empty():
        # An empty slide has an empty `omitted` too, so the honesty ledger used to
        # print the sentence a complete slide produces — the failure was
        # indistinguishable from the best possible outcome in the one artifact meant
        # to catch it (2026-08-25, Piotr S.). Say what is actually on the page.
        lines += [
            "- 🔴 **Nothing is on the slide, and nothing is recorded as left off.** "
            "This is not a complete slide: the competencies, background and projects "
            "boxes are all empty. **Do not send it.** Re-print — the input is not at "
            "fault, an empty reply from the condense step is transient.",
        ]
    else:
        lines.append("- Nothing — the whole CV fitted.")
    lines.append("")

    blank = [
        label
        for label, value in (
            ("**Level** — the grade for this consultant", slide.facts.level),
            ("**Education**", slide.facts.education),
            ("**Languages**", slide.facts.languages),
        )
        if not value.strip()
    ]
    lines += [
        "## Fill before this goes in a bid",
        "",
        "The template carries bid context no CV states. These are empty by design, "
        "not by accident, and the slide prints without them:",
        "",
        *(f"- {label} — no source in this CV" for label in blank),
        "- **Capability tags** — the two magenta pills top-right "
        '(for example "Data Experience" in the source template)',
        "- **Certification badges** — the logo strip beneath the tags",
        "- **Deck section breadcrumb** — top-left, e.g. `07. Project Team CVs`",
        "- **Resource-availability disclaimer** — the italic footer line, which is a "
        "warranty only the bid owner can give",
        "",
    ]

    if long := _overlong(slide):
        lines += [
            "## Entries that may overrun their box",
            "",
            "The slide does not clip, so these will visibly run over rather than "
            "disappear. Shorten them or drop one.",
            "",
            *(f"- {item}" for item in long),
            "",
        ]
    return lines


def _overlong(slide: SlideContent) -> list[str]:
    """Entries past the length the template's boxes were measured to hold.

    Two budgets, not one: the competencies box is inside the grey band and an overrun
    there lands on the heading below it, while the projects box has the foot of the
    page under it and can breathe.
    """
    found = []
    for label, items, cap in (
        ("competency", slide.competencies, MAX_COMPETENCY_CHARS),
        ("project", slide.projects, MAX_PROJECT_CHARS),
    ):
        for item in items:
            if len(item.lead) > MAX_LEAD_CHARS:
                found.append(f"{label} lead “{item.lead[:40]}…” is {len(item.lead)} characters")
            if len(item.text) > cap:
                found.append(
                    f"{label} “{item.lead[:40]}” runs to {len(item.text)} characters "
                    f"against a budget of {cap}"
                )
    if len(slide.facts.education) > MAX_FACT_CHARS:
        found.append(
            f"education line is {len(slide.facts.education)} characters against "
            f"{MAX_FACT_CHARS} — it will wrap into the competencies column"
        )
    return found


def _content_flags(cv: BlindCV, scrubbed: ScrubResult, brand: Brand = DEFAULT_BRAND) -> list[str]:
    flags: list[str] = []

    # One-slide layouts only. On a body-leasing blind the employer names are the credibility and
    # this would fire on every good document (owner, 2026-08-28); on a bid the profiles
    # are senior and rare, which is exactly when a city plus an employer plus a
    # one-holder title stops describing a person and starts naming them.
    if brand.layout == "slide" and (claims := identifying_claims(cv)):
        flags.append(
            "**ABOUT carries "
            + f"{len(claims)} phrase{'s' if len(claims) > 1 else ''} that narrow this "
            "candidate to one person**, none of which the PII gate can see — every one "
            "is a fact the policy deliberately keeps: "
            + ", ".join(f"“{c}”" for c in claims)
            + ". Individually fine, jointly a name. Rewrite ABOUT to say what the person "
            "*does* rather than which single seat they hold, or confirm the profile is "
            "common enough that it does not matter. Not edited automatically: how rare a "
            "profile is, is not something a pattern can judge."
        )

    # Extraction is the one non-deterministic stage, and when it under-reads a CV it
    # does so silently: a document with one role is structurally valid, so nothing
    # downstream can tell. The 12.08 Jonas CV shipped with 1 of his 23 jobs.
    source_dates, kept_dates = completeness(cv, scrubbed.text)
    if source_dates >= MIN_DATE_POINTS and kept_dates < source_dates * RETENTION_FLOOR:
        flags.append(
            f"**Dated content is missing.** The source carries {source_dates} distinct "
            f"dates and only {kept_dates} reached the document. Extraction is the one "
            "stage that can be wrong, and it fails quietly — read the source against this "
            "CV before sending it, and re-run if whole jobs are absent."
        )

    # Dates can all survive while every job title is dropped, so the completeness
    # check above cannot see it. One untitled role is normal — a career break has no
    # job title — so the rule is the share, calibrated in `quality`.
    if missing_titles := lost_titles(cv):
        flags.append(
            f"**{missing_titles.capitalize()}.** The employer and dates survived and the "
            "title did not, which reads as a career of unnamed jobs. Extraction retries "
            "once on this automatically, so a run that still shows it needs a human."
        )

    if nothing_to_blind(scrubbed.last_name):
        flags.append(
            "**No candidate name was removed — this run reformatted an already-anonymised "
            "CV onto the house template.** Contact details were still scrubbed and "
            "the gate still swept the PDF, so a phone number or address the hand-"
            "anonymiser missed would have been caught. What nobody checked is the *name*: "
            "whoever anonymised this document decided what counts as identifying, and this "
            "run took that on trust."
        )

    if cv.about_generated:
        flags.append(
            "**ABOUT was written, not quoted** — the source had no profile section. Every "
            "claim in it is supposed to trace back to a line in the CV; this is the "
            "paragraph to read against the original before the CV goes out. Corrections "
            "belong in the `--about-style` file so the next one reads like your edit."
        )

    for section in cv.sections:
        if section.type is SectionType.GENERIC:
            flags.append(
                f"Unrecognised heading **{section.source_label or section.label}** was carried "
                "through as a generic section — check it rendered sensibly."
            )

        # A heading repeated inside one section is the copy-paste fault that put
        # one employer's work under another's name in the sample set.
        headings = Counter(
            f"{r.title}, {r.employer}".strip(", ") for r in section.roles if r.title or r.employer
        )
        for heading, count in headings.items():
            if count > 1:
                flags.append(
                    f"Role heading **{heading}** appears {count}× in {section.label} — "
                    "check the second one is not another employer's content."
                )

        # A generated ABOUT is third person on purpose, so the mixed-voice warning
        # would fire on every one of them and train the reader to ignore it.
        if section.type is SectionType.ABOUT and section.text and not cv.about_generated:
            third = len(_THIRD_PERSON.findall(section.text))
            first = len(_FIRST_PERSON.findall(section.text))
            if third and third > first:
                flags.append(
                    "ABOUT is written in the third person. It is carried verbatim by design — "
                    "reword the source if the set needs one voice."
                )

    if not any(s.type is SectionType.ABOUT for s in cv.sections):
        flags.append("No ABOUT section — every sample has one.")
    if not any(s.type is SectionType.EXPERIENCE for s in cv.sections):
        flags.append("No EXPERIENCE section — check the source parsed correctly.")

    return flags


def _cell(text: str) -> str:
    return text.replace("|", "\\|")
