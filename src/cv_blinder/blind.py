"""Stage 4 — the blinding policy, in one pure function.

`blind()` takes the extracted `CV` and returns the `BlindCV` the renderer draws.
No I/O, no model, no template. Every decision about what a client is allowed to
see lives here and nowhere else, which is why this module carries the heaviest
test coverage in the project.

Provenance for each rule — including the six sample defects it deliberately does
*not* reproduce — is in `docs/transformation-ruleset.md`.
"""

import re
from collections import Counter

from .schema import (
    CV,
    SECTION_ORDER,
    UNRANKED,
    BlindCV,
    BulletGroup,
    Candidate,
    DroppedItem,
    LabeledPair,
    Role,
    Section,
    SectionType,
)
from .sections import display_label

#: Placeholders left by `scrub`. Their presence in a line means that line existed
#: to carry contact data.
PLACEHOLDER = re.compile(r"<<(EMAIL|PHONE|LINKEDIN|URL|ADDRESS|NAME)_\d+>>")

#: Row labels that identify a person rather than describe their work.
_DEMOGRAPHIC = re.compile(
    r"^\s*(date of birth|d\.?o\.?b\.?|born|age|nationality|citizenship|marital status|"
    r"married|single|gender|sex|religion|ethnicity|place of birth|pesel|driving licence|"
    r"driver'?s? licen[sc]e|photo|photograph)\b",
    re.I,
)

#: A row labelled with where the candidate lives. `Candidate.location_*` is never
#: rendered, but a supplier profile carries the same fact as a labelled row
#: ("Location: Poznań, Poland" in a fact block), and that row reached the PDF while
#: the QA report claimed the location was dropped (a supplier profile, 2026-09-18). The label
#: must be followed by a separator, so "City & Guilds" or "Delivery locations" survive.
_LOCATION_LABEL = re.compile(
    r"^\s*(?:current\s+|home\s+)?(?:location|lokalizacja|city|miasto|miejscowo[śs][ćc]|"
    r"based\s+in|residence|place\s+of\s+residence|country\s+of\s+residence|"
    r"miejsce\s+zamieszkania|kraj\s+zamieszkania)\s*[:\-–|]",
    re.I,
)

_RATE = re.compile(
    r"\b(day ?rate|daily rate|rate expectation|salary expectation|expected salary|"
    r"remuneration|package expectation|£\s?\d[\d,]*\s*(per day|p/?d|/day)|"
    r"\d[\d,]*\s*(gbp|pln|eur|usd)\s*(per day|per annum|p\.?a\.?))",
    re.I,
)

#: The candidate's own data-processing consent clause — the last line of nearly every
#: Polish CV and many other EU ones. It is a declaration the candidate makes to a
#: *prospective employer*; on a vendor's blind CV addressed to a client it is both
#: meaningless and an unreviewed assertion about that candidate's data, so it goes.
#: Anchored on the first-person declaration, not on the words "personal data" — a
#: privacy or AI Act consultant's CV describes building consent flows for personal
#: data in almost the same vocabulary, and that is work experience, not a clause.
_CONSENT = re.compile(
    r"\bI\s+(?:hereby\s+)?(?:consent\b|agree\b|give\s+(?:my\s+)?consent\b)"
    r"[^.]{0,140}?\bpersonal\s+data\b"
    r"|\b(?:wyra[żz]am\s+zgod[ęe]|zgadzam\s+si[ęe])\b"
    r"[^.]{0,140}?\bdan\w*\s+osobow\w*",
    re.I,
)

#: Contact rows whose label survives once the value has been placeholdered away.
#: Repeating, because real rows stack label words: "Mobile Tel:", "Contact email:".
_CONTACT_LABEL = re.compile(
    r"^\s*(?:(?:mobile|mob|tel|telephone|phone|cell|e-?mail|mail|linkedin|li|web|website|"
    r"url|address|contact|skype|profile|number|no)\b[\s:.\-–|]*)+",
    re.I,
)

REFERENCES_LINE = "References available upon request"

#: A whole section that exists to carry contact details. A LinkedIn export always
#: has one, and dropping its rows one by one is not enough: what survives is an
#: empty husk under a CONTACT heading. The block goes as a block.
_CONTACT_SECTION = re.compile(
    r"^(contact|contact (details|information|info)|get in touch|kontakt|dane kontaktowe)$", re.I
)


def blind(
    cv: CV,
    *,
    headline: str | None = None,
    preserve_labels: bool = False,
) -> BlindCV:
    """Apply the blinding policy. Pure: same `CV` in, same `BlindCV` out."""
    dropped: list[DroppedItem] = []

    sections = [s for s in (_blind_section(s, dropped) for s in cv.sections) if s is not None]
    _record_candidate_drops(cv.candidate, dropped)

    sections, about_generated = _ensure_about(sections, cv.generated_about)

    return BlindCV(
        display_name=display_name(cv.candidate),
        headline=resolve_headline(cv.candidate, headline),
        ref_code=ref_code(cv.candidate),
        work_authorisation=cv.candidate.work_authorisation,
        sections=_unique_labels(order_sections([_relabel(s, preserve_labels) for s in sections])),
        dropped=dropped,
        about_generated=about_generated,
    )


def order_sections(sections: list[Section]) -> list[Section]:
    """Impose the staffing desk's document order.

    Source order decided this until the 2026-08-13 review; it now only breaks ties,
    so a section the review never named keeps its relative position among the others.
    """
    return sorted(
        sections,
        key=lambda s: SECTION_ORDER.get(s.type, UNRANKED),
    )


def _unique_labels(sections: list[Section]) -> list[Section]:
    """Give a section its source heading back when normalising made it a duplicate.

    Normalising to house vocabulary assumes one section per type. A CV with both
    "AI & Architecture Highlights" and "Core Technologies" has two, and both become
    KEY SKILLS — printing the same heading twice in a row, which reads as a rendering
    fault. The source told them apart, so the source wins in exactly this case.
    """
    seen = Counter(s.label for s in sections if s.label)
    return [
        s.model_copy(update={"label": s.source_label.strip().rstrip(":").strip().upper()})
        if s.label and seen[s.label] > 1 and s.source_label
        else s
        for s in sections
    ]


def _ensure_about(sections: list[Section], generated: str) -> tuple[list[Section], bool]:
    """The candidate's own profile prose wins; a generated one fills the gap.

    Generation is grounded by the extraction prompt, not here — this function only
    decides *whether* the generated text is used, and reports it so the QA report
    can flag the one paragraph in the document that is not verbatim.
    """
    if any(s.type is SectionType.ABOUT for s in sections):
        return sections, False
    text = generated.strip()
    if not text:
        return sections, False
    about = Section(type=SectionType.ABOUT, label="ABOUT:", text=text)
    return [*sections, about], True


# --- identity ----------------------------------------------------------------


def display_name(candidate: Candidate) -> str:
    """``Noel Hartley`` -> ``Noel H.``"""
    first = candidate.first_name.strip()
    last = candidate.last_name.strip()
    return f"{first} {last[0].upper()}." if last else first


def ref_code(candidate: Candidate) -> str:
    """Candidate initials. Collides at volume; not a v1 problem."""
    initials = candidate.first_name.strip()[:1] + candidate.last_name.strip()[:1]
    return initials.upper()


class MissingHeadline(ValueError):
    """No headline was supplied and the source offered none to fall back on."""


def resolve_headline(candidate: Candidate, override: str | None) -> str:
    """`--headline` wins; the candidate's own title line is the default.

    Never invented. One of the three samples has a headline with no textual
    counterpart anywhere in its source — that one came from a job requisition, and
    the tool has no way to guess it.
    """
    if override and override.strip():
        return override.strip()
    if candidate.source_headline and candidate.source_headline.strip():
        return candidate.source_headline.strip()
    for option in candidate.headline_options:
        if option.strip():
            return option.strip()
    raise MissingHeadline(
        "No headline in the source. Pass --headline 'Digital Transformation Leader'."
    )


# --- section policy ----------------------------------------------------------


def _blind_section(section: Section, dropped: list[DroppedItem]) -> Section | None:
    heading = (section.source_label or section.label or "").strip().rstrip(":").strip()
    if _CONTACT_SECTION.match(heading):
        dropped.append(
            DroppedItem(
                kind="contact",
                detail=heading,
                reason="the whole section exists to carry contact details",
            )
        )
        return None

    if section.type is SectionType.REFEREES:
        # Names and contacts go; the courtesy line stays, because the samples keep
        # it and it costs nothing.
        for item in section.items:
            dropped.append(DroppedItem(kind="referee", detail=item, reason="referee detail"))
        return section.model_copy(update={"items": [REFERENCES_LINE], "text": None, "pairs": []})

    cleaned = Section(
        type=section.type,
        label=section.label,
        source_label=section.source_label,
        text=_clean_text(section.text, section, dropped),
        items=_clean_items(section.items, section, dropped),
        pairs=_clean_pairs(section.pairs, section, dropped),
        roles=[_blind_role(r) for r in section.roles],
    )

    if section.type is SectionType.SKILLS_INLINE:
        cleaned.items = _dedupe_skills(cleaned.items)

    if cleaned.is_empty():
        # Only report a section that had content before the policy ran; an empty
        # section in, empty section out is not a finding.
        if not section.is_empty():
            dropped.append(
                DroppedItem(
                    kind="section",
                    detail=section.source_label or section.label,
                    reason="every line was contact detail, demographic, rate or consent data",
                )
            )
        return None
    return cleaned


def _relabel(section: Section, preserve: bool) -> Section:
    label = display_label(section.type, section.source_label, preserve_source=preserve)
    return section.model_copy(update={"label": label})


#: A sentence boundary. Crude on purpose — "Ph.D." and "e.g." split wrongly, and the
#: cost of that is one clause kept or dropped separately from its neighbour, in prose a
#: human is being asked to re-read anyway. A parser would be a dependency and a new
#: failure mode for no gain the reviewer can see.
#: A sentence does not begin with a digit or a lowercase letter, so "art. 6" and
#: "ust. 1" stay joined. Polish consent clauses cite the regulation as "zgodnie z
#: art. 6 ust. 1 lit. a ...": split naively, the declaration matched the consent
#: policy and went, while the citation tail survived to print under a GDPR CONSENT
#: heading on a client-facing CV.
_SENTENCE = re.compile(r"(?<=[.!?])\s+(?![a-z0-9])")

#: Where the candidate is. `Candidate.location` is captured and never rendered, so the
#: structured fact is already policy — but ABOUT is prose, and "Based in Dubai" walked
#: straight through it (Piotr S., 2026-08-25). On a senior profile a city plus a named
#: employer plus a rare title identifies one person in a single search.
_LOCATION = re.compile(
    r"\b(?:based (?:in|out of)|living in|located in|resident in|relocated to)\b\s+\S",
    re.I,
)


def _prose_drop_reason(sentence: str) -> str | None:
    """`_drop_reason`, plus the location phrasing that only occurs in prose."""
    if _LOCATION.search(sentence):
        return "location"
    return _drop_reason(sentence)


def _clean_text(text: str | None, section: Section, dropped: list[DroppedItem]) -> str | None:
    """ABOUT and role summaries are carried verbatim, minus removed literals.

    Whitespace is collapsed only where a placeholder left a gap — the paragraph is
    otherwise untouched, typos and all.

    **Policy is applied per sentence, not per paragraph.** Everywhere else in this file a
    "line" is a whole unit a reader sees, so an all-or-nothing verdict is right. A
    paragraph is not: judging one gives two bad answers and no good one — keep it and one
    offending clause ships, drop it and a good ABOUT is deleted over a single phrase. It
    is why "Based in Dubai" survived on a document whose every check was green, while
    `_DEMOGRAPHIC`, being `^`-anchored, could only ever have fired had the paragraph
    *begun* with it.

    A paragraph that loses every sentence is recorded once, as before. One that loses
    some is recorded per sentence and flagged in QA, because removing a sentence can
    leave the prose around it reading oddly and that is a human's to repair.
    """
    if not text:
        return None

    kept: list[str] = []
    for sentence in _SENTENCE.split(text):
        if not sentence.strip():
            continue
        reason = _prose_drop_reason(sentence)
        if reason is None:
            kept.append(sentence)
        else:
            dropped.append(
                DroppedItem(kind=reason, detail=_trim(sentence), reason=_why(sentence, section))
            )

    if not kept:
        return None
    return _strip_placeholders(" ".join(kept)) or None


def _clean_items(items: list[str], section: Section, dropped: list[DroppedItem]) -> list[str]:
    kept: list[str] = []
    for item in items:
        reason = _drop_reason(item)
        if reason is None:
            if cleaned := _strip_placeholders(item):
                kept.append(cleaned)
                continue
            reason = "contact"
        dropped.append(DroppedItem(kind=reason, detail=_trim(item), reason=_why(item, section)))
    return kept


def _clean_pairs(
    pairs: list[LabeledPair], section: Section, dropped: list[DroppedItem]
) -> list[LabeledPair]:
    kept: list[LabeledPair] = []
    for pair in pairs:
        line = f"{pair.label}: {pair.value}"
        reason = _drop_reason(line)
        if reason is None:
            if value := _strip_placeholders(pair.value):
                kept.append(LabeledPair(label=pair.label, value=value))
                continue
            reason = "contact"
        dropped.append(DroppedItem(kind=reason, detail=_trim(line), reason=_why(line, section)))
    return kept


def _blind_role(role: Role) -> Role:
    """Strip the two fields the LinkedIn genre adds and the client does not need."""
    return role.model_copy(
        update={
            "location": None,
            "duration": None,
            "summary": _strip_placeholders(role.summary or "") or None,
            "blurb": _strip_placeholders(role.blurb or "") or None,
            "meta": [
                LabeledPair(label=p.label, value=_strip_placeholders(p.value))
                for p in role.meta
                if _drop_reason(f"{p.label}: {p.value}") is None
            ],
            "bullet_groups": [
                BulletGroup(
                    label=group.label,
                    bullets=[
                        b.model_copy(
                            update={
                                "text": _strip_placeholders(b.text),
                                "children": [_strip_placeholders(c) for c in b.children],
                            }
                        )
                        for b in group.bullets
                        if _drop_reason(b.text) is None
                    ],
                )
                for group in role.bullet_groups
            ],
        }
    )


# --- line-level judgement ----------------------------------------------------


def _drop_reason(line: str) -> str | None:
    """Why this line must not reach the client, or `None` to keep it."""
    if _RATE.search(line):
        return "rate"
    if _DEMOGRAPHIC.match(line.strip()):
        return "demographic"
    if _LOCATION_LABEL.match(line):
        return "location"
    if _CONSENT.search(line):
        return "consent"
    # A line that is only a label plus removed contact data existed solely to
    # carry that data. This is the check that would have caught the leak in the
    # Noel sample, where "Mobile Tel: +44 ..." shipped to a client verbatim.
    if PLACEHOLDER.search(line) and not _label_residue(line):
        return "contact"
    return None


def _label_residue(line: str) -> str:
    """What is left of a line once the removed value and its label are gone.

    The label can trail as well as lead — a LinkedIn export writes
    ``www.linkedin.com/in/... (LinkedIn)``, which leaves "(LinkedIn)" behind and
    renders as an empty husk if only the leading form is stripped.
    """

    def drop_label_parenthetical(match: re.Match[str]) -> str:
        # "(LinkedIn)" goes; "(AI)" stays — only a bare contact label is noise.
        return "" if _CONTACT_LABEL.fullmatch(match.group(0)[1:-1]) else match.group(0)

    rest = PLACEHOLDER.sub("", line)
    rest = _CONTACT_LABEL.sub("", rest)
    rest = re.sub(r"\([^()]*\)", drop_label_parenthetical, rest)
    return rest.strip(" \t:.,;|-–—()")


def _why(line: str, section: Section) -> str:
    where = section.source_label or section.label or section.type.value
    return f"{_drop_reason(line) or 'policy'} line under {where}"


def _strip_placeholders(text: str) -> str:
    """Remove PII placeholders and close the gap they leave.

    A dot that starts a word is part of the word, not the end of a sentence:
    closing the gap in front of it turns "Guided .NET/React" into
    "Guided.NET/React", which then parses as a hostname and the exit gate
    correctly refuses the document as carrying an unreviewed profile URL. The
    damage is not limited to the gate — "Migrated to .NET Core" printed as
    "Migrated to.NET Core" in every delivered CV that mentioned the platform.
    """
    out = PLACEHOLDER.sub("", text)
    out = re.sub(r"[ \t]{2,}", " ", out)
    out = re.sub(r"\s+([,;:)]|\.(?![A-Za-z0-9]))", r"\1", out)
    return out.strip(" \t,;|-–—").strip()


def _trim(line: str, limit: int = 120) -> str:
    line = " ".join(line.split())
    return line if len(line) <= limit else line[: limit - 1] + "…"


def _normalise(text: str) -> str:
    return " ".join(text.split()).casefold()


def _dedupe_skills(items: list[str]) -> list[str]:
    """LinkedIn's Top Skills list repeats itself — "AI" alongside
    "Artificial Intelligence (AI)". Keep the longer, more informative form."""
    kept: list[str] = []
    for item in items:
        key = _skill_key(item)
        if not key:
            continue
        match = next((i for i, k in enumerate(kept) if _related(_skill_key(k), key)), None)
        if match is None:
            kept.append(item)
        elif len(item) > len(kept[match]):
            kept[match] = item
    return kept


def _skill_key(item: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", item.lower()).strip()


def _related(existing: str, incoming: str) -> bool:
    if existing == incoming:
        return True
    # "artificial intelligence ai" contains the abbreviation "ai" as a whole word.
    short, long = sorted((existing, incoming), key=len)
    if not short:
        return False
    return re.search(rf"(?<![a-z0-9]){re.escape(short)}(?![a-z0-9])", long) is not None


# --- candidate-level -----------------------------------------------------------


def _record_candidate_drops(candidate: Candidate, dropped: list[DroppedItem]) -> None:
    # Location is captured and never rendered. The staffing desk reads a city as an
    # identifier at this level of seniority, not as the logistics fact it looks like.
    location = ", ".join(
        p.strip() for p in (candidate.location_city, candidate.location_country) if p
    )
    # A labelled row already dropped from a section is the same fact; report it once.
    seen = {_normalise(d.detail.split(":", 1)[-1]) for d in dropped if d.kind == "location"}
    if location and _normalise(location) not in seen:
        dropped.append(
            DroppedItem(
                kind="location",
                detail=location,
                reason="candidate location is never rendered",
            )
        )
    if candidate.rate_expectation:
        dropped.append(
            DroppedItem(
                kind="rate",
                detail=candidate.rate_expectation,
                reason="rate expectations are never rendered",
            )
        )
    for pair in candidate.demographics:
        dropped.append(
            DroppedItem(
                kind="demographic",
                detail=f"{pair.label}: {pair.value}",
                reason="demographic detail",
            )
        )
