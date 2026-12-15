"""Certifications on the one-slide layout: chosen in code, never by the model.

Rule from the staffing desk (2026-12-14): every certification in the
source CV must be printed, under the explicit label `Certifications:`, in Core
Competencies or Project Experience, whichever has more free space. No new section,
and no existing content may be removed to make room.

The condense step is a model call that chooses what fits one slide, and it dropped
certifications as low-value text. So the certifications are taken from the approved
`BlindCV` here, after the model, and added to the slide as one more lead paragraph.
If the chosen box has no room, the slide template moves the paragraph to a second page
under the Project Experience heading (owner decision, 2026-12-15: "1 page, overflow to 2").

The free space used to choose the box is an estimate in lines, from the same measures as the caps in
`schema.py`: about 118 characters per line at 10pt across the 20.955cm column.
"""

import math
import re

from .schema import BlindCV, LeadPara, SectionType, SlideContent

LABEL = "Certifications"
CHARS_PER_LINE = 118
#: Lines each box holds. Measured: competencies 3.313cm at a 12pt line (7.8 lines),
#: projects 7.14cm at a 12.5pt line (16.2 lines). One line kept in reserve in each,
#: because the estimate cannot see where a word wraps.
COMPETENCY_LINES = 7.0
PROJECT_LINES = 15.0
#: The gap between two list items, as a part of one line (3pt of a 12.5pt line).
ITEM_GAP = 0.25

COMPETENCIES = "competencies"
PROJECTS = "projects"


def certifications(cv: BlindCV) -> list[str]:
    """Every certification the blind CV holds, in source order, without duplicates."""
    found: list[str] = []
    for section in cv.sections:
        if section.type is not SectionType.CERTIFICATIONS:
            continue
        found += section.items
        found += [f"{p.label}: {p.value}" if p.label else p.value for p in section.pairs]
        if section.text:
            found += [part for part in re.split(r"[\n;•]+", section.text)]
    seen: set[str] = set()
    result = []
    for name in (" ".join(n.split()).strip(" ,.-–") for n in found):
        if name and name.lower() not in seen:
            seen.add(name.lower())
            result.append(name)
    return result


def paragraph(certs: list[str]) -> LeadPara | None:
    return LeadPara(lead=LABEL, text="; ".join(certs)) if certs else None


def _lines(items: list[LeadPara]) -> float:
    if not items:
        return 0.0
    body = sum(math.ceil((len(i.lead) + 2 + len(i.text)) / CHARS_PER_LINE) for i in items)
    return body + ITEM_GAP * (len(items) - 1)


def placement(slide: SlideContent, certs: list[str]) -> str:
    """The box with more free space: competencies or projects.

    Empty string when there is nothing to place. Only the box is chosen here; the
    slide template measures the real layout in the browser and moves the paragraph to
    page two if it does not fit, so the PDF is the record of where it ended up.
    """
    if not certs:
        return ""
    free = {
        COMPETENCIES: COMPETENCY_LINES - _lines(slide.competencies),
        PROJECTS: PROJECT_LINES - _lines(slide.projects),
    }
    return max(free, key=free.get)


def missing(certs: list[str], *pdf_texts: str) -> list[str]:
    """Certifications that appear in none of the given extractions of the PDF text.

    Pass both `pdf_text(...)` and `pdf_text(..., layout=False)`. Each one fails on a
    different wrap: `-layout` joins a wrapped right-column line to the left column
    beside it, and reading order drops a hyphen at the end of a line. Only letters
    and digits are compared, so a wrap or a dropped hyphen does not count as a miss.
    """
    if not certs:
        return []
    key = lambda text: re.sub(r"[\W_]+", "", text).lower()
    flats = [key(text) for text in pdf_texts]
    absent = lambda s: all(key(s) not in flat for flat in flats)
    return ([f"the label '{LABEL}:'"] if absent(LABEL + ":") else []) + [c for c in certs if absent(c)]
