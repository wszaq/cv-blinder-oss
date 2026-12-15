"""Section catalogue: input heading -> canonical type.

This is the adaptive core. Recognised headings get a purpose-built renderer;
anything unrecognised still resolves to ``GENERIC`` and is rendered, because the
alternative is the failure that lost Hugo's Certifications from his blind CV.
"""

import re

from .schema import SectionType

#: Ordered longest-first at match time so "education & professional qualifications"
#: wins over a bare "education".
SYNONYMS: dict[SectionType, tuple[str, ...]] = {
    SectionType.ABOUT: (
        "about",
        "about me",
        "summary",
        "profile",
        "personal profile",
        "professional profile",
        "executive summary",
        "career profile",
        "personal statement",
        "objective",
    ),
    SectionType.SKILLS_INLINE: (
        "skills",
        "top skills",
        "core skills",
        "main skills",
        "key skills areas",
        "key competencies",
        "core competencies",
        "areas of expertise",
        "areas of experience",
        "experience areas",
        "expertise",
        "specialisations",
        "specializations",
        "technical skills",
    ),
    SectionType.SKILLS_DETAILED: (
        "key skills",
        "skills & competencies",
        "competencies",
        "capabilities",
    ),
    SectionType.EXPERIENCE: (
        "experience",
        "career summary",
        "work experience",
        "professional experience",
        "employment history",
        "employment",
        "career history",
        "relevant experience",
    ),
    SectionType.EDUCATION: (
        "education",
        "education & professional qualifications",
        "education and qualifications",
        "academic background",
        "qualifications",
    ),
    SectionType.LANGUAGES: ("languages", "language skills"),
    SectionType.TRAINING: ("training", "courses", "professional development", "training & courses"),
    SectionType.AWARDS: (
        "awards",
        "awards & nominations",
        "honors",
        "honours",
        "honors-awards",
        "achievements & awards",
        "recognition",
    ),
    SectionType.CERTIFICATIONS: (
        "certifications",
        "certificates",
        "licenses & certifications",
        "accreditations",
    ),
    SectionType.ORG_HISTORY: (
        "organisation history",
        "organization history",
        "career timeline",
        "employment summary",
    ),
    SectionType.PUBLICATIONS: (
        "publications",
        "publications & speakerships",
        "speaking",
        "speaking engagements",
        "papers",
        "talks",
    ),
    SectionType.METHODOLOGIES: (
        "methodologies",
        "methodologies / concepts / tools",
        "tools",
        "technologies",
        "tools & technologies",
        "concepts",
    ),
    SectionType.PERSONAL: (
        "personal information",
        "personal details",
        "interests",
        "hobbies",
        "interests & activities",
        "volunteering",
        "additional information",
    ),
    SectionType.REFEREES: ("referees", "references", "reference"),
    SectionType.FACT_BLOCK: (
        "profile facts",
        "at a glance",
        "scope",
        "career scope",
    ),
}

#: Flattened, longest phrase first, so specific headings beat generic ones.
_FLAT: list[tuple[str, SectionType]] = sorted(
    ((phrase, stype) for stype, phrases in SYNONYMS.items() for phrase in phrases),
    key=lambda pair: len(pair[0]),
    reverse=True,
)

_NORMALISE = re.compile(r"[^a-z0-9&/ ]+")


def normalise_heading(raw: str) -> str:
    """Lowercase, strip punctuation and trailing colons, collapse whitespace."""
    text = raw.strip().lower().rstrip(":").strip()
    text = _NORMALISE.sub(" ", text)
    return " ".join(text.split())


def classify(raw_heading: str) -> SectionType:
    """Map a source heading to a canonical section type.

    Exact match first, then containment, then ``GENERIC``.
    """
    heading = normalise_heading(raw_heading)
    if not heading:
        return SectionType.GENERIC

    for phrase, stype in _FLAT:
        if heading == phrase:
            return stype

    for phrase, stype in _FLAT:
        # Word-boundary containment: "professional experience 2010-2020" -> EXPERIENCE,
        # but "experienced" must not match "experience".
        if re.search(rf"(?<![a-z]){re.escape(phrase)}(?![a-z])", heading):
            return stype

    return SectionType.GENERIC


#: Display labels. A recognised section renders under its house label unless the
#: source used a variant we want to preserve (EXPERIENCE vs CAREER SUMMARY both
#: appear in the samples, and both are fine).
DEFAULT_LABELS: dict[SectionType, str] = {
    SectionType.SKILLS_INLINE: "SKILLS",
    SectionType.SKILLS_DETAILED: "KEY SKILLS",
    SectionType.FACT_BLOCK: "",
    SectionType.EDUCATION: "EDUCATION",
    SectionType.LANGUAGES: "LANGUAGES",
    SectionType.TRAINING: "TRAINING",
    SectionType.AWARDS: "AWARDS & NOMINATIONS",
    SectionType.CERTIFICATIONS: "CERTIFICATIONS",
    SectionType.ABOUT: "ABOUT:",
    SectionType.EXPERIENCE: "EXPERIENCE",
    SectionType.ORG_HISTORY: "ORGANISATION HISTORY",
    SectionType.PUBLICATIONS: "PUBLICATIONS & SPEAKERSHIPS",
    SectionType.METHODOLOGIES: "METHODOLOGIES / CONCEPTS / TOOLS",
    SectionType.PERSONAL: "PERSONAL INFORMATION",
    SectionType.REFEREES: "REFERENCES",
    SectionType.GENERIC: "",
}


def display_label(
    stype: SectionType, source_label: str | None, *, preserve_source: bool = False
) -> str:
    """Canonical house label by default; the source's own wording with
    ``preserve_source``.

    The samples disagree with themselves here — Jonas's "Career History" was
    normalised to EXPERIENCE while Noel's "Career Summary" was left alone, and
    Jonas's "Education & Professional Development" was shortened while Noel's
    near-identical heading was not. A set of CVs going to one client should use
    one vocabulary, so normalising is the default and preserving is opt-in.
    """
    if preserve_source and source_label:
        cleaned = source_label.strip().rstrip(":").strip()
        if cleaned:
            return cleaned.upper() + (":" if stype is SectionType.ABOUT else "")

    canonical = DEFAULT_LABELS.get(stype)
    if canonical is not None and canonical != "":
        return canonical
    if canonical == "":
        # Types that render without a heading (FACT_BLOCK), unless the source named it.
        if stype is SectionType.GENERIC and source_label:
            return source_label.strip().rstrip(":").strip().upper()
        return ""
    return stype.value.replace("_", " ").upper()
