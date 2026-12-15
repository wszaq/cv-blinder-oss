"""Stage 4b — one `BlindCV` reduced to the single slide a slide-layout template holds.

Only runs for a brand whose `layout` is `"slide"`. It exists because that template
is not a longer or shorter version of the A4 document: it is one 16:9 page with
four fixed boxes, and a six-page CV does not go into them. Something has to choose.

Two rules make that choice safe enough to ship.

**The source is the reviewed `BlindCV`, never the original PDF.** Extraction is the
one non-deterministic stage in this pipeline and it has silently lost content twice
— 22 of 23 roles once, every job title another time. Re-reading the source to build
a slide would put those facts back on the table. Condensing the stored stage-4 JSON
cannot: every fact on the slide was already in the document the desk approved, so
the model's job is selection and compression, not extraction.

**Everything left out is named.** `SlideContent.omitted` is a required field, and
the QA report prints it. A slide that quietly dropped four employers looks exactly
like a slide of a shorter career, which is the failure mode this whole project was
built to prevent — one level up, at document level, where the completeness check
cannot see it.
"""

import json
import re
from typing import Any

from pydantic import ValidationError

from . import llm
from .extract import _deref
from .llm import LLMConfig, LLMError
from .schema import (
    MAX_BACKGROUND_ROWS,
    MAX_COMPETENCIES,
    MAX_COMPETENCY_CHARS,
    MAX_LEAD_CHARS,
    MAX_PROJECT_CHARS,
    MAX_PROJECTS,
    MAX_ROW_CHARS,
    BlindCV,
    SectionType,
    SlideContent,
)

#: A four-digit year, which is the only date token precise enough to span a career.
_YEAR = re.compile(r"\b(19|20)\d{2}\b")

#: The sections whose dates are employment. A degree, a certificate and an org-history
#: table all carry years, and none of them is a job.
_EMPLOYMENT_SECTIONS = (SectionType.EXPERIENCE, SectionType.ORG_HISTORY)


def _employment_years(cv: BlindCV) -> str:
    """The role date ranges alone — the only text in which a year means a job.

    Deliberately *not* `content_text`, which flattens every string a reader would see.
    That is right for the completeness check, where any dated line is content that
    could have been lost, and wrong here: see `experience_span`.
    """
    return "\n".join(
        role.dates
        for section in cv.sections
        if section.type in _EMPLOYMENT_SECTIONS
        for role in section.roles
    )


def slide_json_schema() -> dict[str, Any]:
    """The `SlideContent` model as a schema every adapter can send unmodified."""
    raw = SlideContent.model_json_schema()
    defs = raw.pop("$defs", {})
    return _deref(raw, defs)


def experience_span(cv: BlindCV) -> str:
    """Years of experience, derived from the CV's own dates. No clock, no model.

    Read off the *span* between the earliest and latest year the document states,
    rather than from today's date, for two reasons. Rendering has been deterministic
    since the first commit — same `BlindCV` in, byte-identical HTML out — and a clock
    would end that, breaking the golden tests for no gain. And a span is the honest
    claim: a CV whose last role ended in 2019 does not accrue experience while it
    sits in a folder.

    Returns "" rather than a guess when the document carries fewer than two years,
    because "0+ years" on a staffing document is worse than an empty row.

    **Employment dates only.** This read the whole document until 2026-08-19, and so
    took its earliest year off whatever line happened to carry one — usually the start
    of a degree. One CV printed "32+ years" from a 1994–1998 BSc against a career
    beginning in 1998 and its own stated "~25 yrs": four years of undergraduate study
    counted as professional experience, on a document whose whole purpose is to be
    quoted to a client. The completeness check learned the same lesson from the other
    side — dated content is not roles — and this function had not.
    """
    years = {int(match.group(0)) for match in _YEAR.finditer(_employment_years(cv))}
    if len(years) < 2:
        return ""
    span = max(years) - min(years)
    return f"{span}+ years" if span >= 1 else ""


PROMPT = """\
Reduce one already-anonymised CV to the content of a single presentation slide.

You are choosing what fits, not writing a CV. Everything you output must already be
somewhere in the JSON below. This document has been reviewed and approved as it
stands; your only job is selection and compression.

RULES

1. Invent nothing. No employer, client, date, figure, technology, qualification or
   claim that is not in the JSON. If a slot has no source, leave it empty.
2. Never restate the candidate's name. It has been blinded and the slide takes it
   from elsewhere. If you meet a placeholder like <<EMAIL_1>> or <<NAME_1>>, do not
   copy it into your output at all — it must not reach a client-facing page.
3. `competencies` — at most {max_competencies}. These are capabilities, not jobs.
   Draw them from the CV's skills and about sections, and from what recurs across
   its roles. `lead` is the capability, {max_lead} characters at the outside and no
   trailing colon. `text` is ONE sentence, **hard limit {max_competency} characters**.
   This box is the tightest on the slide: it sits inside a fixed band, and anything
   longer runs over the heading underneath it. Count the characters.
4. `projects` — at most {max_projects}, the ones that best evidence the headline
   role. `lead` names the client, programme or employer the work was done for,
   exactly as the CV writes it, {max_lead} characters at the outside. `text` says
   what was done and what came of it, compressed from that role's own bullets, at
   most {max_project} characters. There is more room here than in the competencies.
5. `background` — at most {max_background} rows, most recent first. One row per
   employer, not per role: where a CV nests several jobs under one employer, use
   the outermost span and the most senior title. Copy dates exactly as written, but
   in the CV's own shortest form for a span — "Apr 19 – Oct 24" if it writes months
   that way, and never spelled out longer than the source has it. `employer` and
   `level` each fit {max_row} characters; shorten a long job title to its head
   ("Head of IT Change" for "Head of IT Change – Data & Reporting Services") rather
   than letting the row wrap.
6. `facts.education` is the highest qualification on one line. `facts.languages` is
   the languages, comma separated. Leave `facts.level` and `facts.experience` empty
   — both are filled outside this call.
7. `omitted` is the point of the exercise, not paperwork. List every employer, role
   and section of this CV that your slide does not carry, one short phrase each
   ("Deutsche Bank, 2004-2009, five roles"; "PUBLICATIONS section"). A reviewer
   decides from this list whether the cut was acceptable, so an incomplete `omitted`
   is worse than an incomplete slide. If the slide genuinely carries everything,
   return an empty list.
8. Keep the CV's own register. Do not add adjectives it did not use, and do not
   inflate a supporting role into a leading one.

SCHEMA

{schema}

BLIND CV

{document}

Return the JSON object only — no prose, no code fences.
"""


def build_prompt(cv: BlindCV) -> str:
    return PROMPT.format(
        max_competencies=MAX_COMPETENCIES,
        max_projects=MAX_PROJECTS,
        max_background=MAX_BACKGROUND_ROWS,
        max_lead=MAX_LEAD_CHARS,
        max_competency=MAX_COMPETENCY_CHARS,
        max_project=MAX_PROJECT_CHARS,
        max_row=MAX_ROW_CHARS,
        schema=json.dumps(slide_json_schema(), indent=2),
        document=cv.model_dump_json(indent=2),
    )


#: What to tell the model when its reply validated but carried no content.
_EMPTY_COMPLAINT = (
    "was valid JSON but carried no competencies, no background rows and no projects "
    "— an empty slide. Fill the three content boxes from the CV below."
)


def condense(cv: BlindCV, *, config: LLMConfig | None = None) -> SlideContent:
    """`BlindCV` -> the slide's content, with one repair round-trip.

    Overflow is trimmed here rather than re-asked. The model ranks well and counts
    badly, and a second call to drop one competency costs a minute to fix something
    `[:4]` fixes exactly — but the trim is recorded in `omitted`, so a slide that
    lost a competency to the cap says so in the same place as everything else.

    **An empty reply is asked again and then refused.** Empty arrays satisfy the
    schema, so `SlideContent.is_empty` is a second acceptance test alongside
    validation, and both share the one repair round-trip. The 2026-08-25 empty slide
    reprinted correctly from the same input minutes later, so the failure is transient
    and worth one more ask; what is not acceptable is returning it. Refusing costs a
    re-run, and the alternative — measured — is a blank PDF that reads as a success
    in every artifact meant to catch it.
    """
    prompt = build_prompt(cv)
    schema = slide_json_schema()

    content: SlideContent | None = None
    try:
        content = SlideContent.model_validate(llm.complete(prompt, schema, config))
    except ValidationError as first:
        complaint = f"did not match the schema:\n{_readable(first)}"
    else:
        complaint = _EMPTY_COMPLAINT if content.is_empty() else None

    if complaint is not None:
        repair = (
            f"{prompt}\n\n---\nYour previous reply {complaint}\n"
            "Return the corrected JSON object only."
        )
        try:
            content = SlideContent.model_validate(llm.complete(repair, schema, config))
        except ValidationError as second:
            raise LLMError(f"Condensing did not match the schema:\n{_readable(second)}") from second
        if content.is_empty():
            raise LLMError(
                "Condensing returned an empty slide twice: no competencies, no "
                "background rows and no projects. Re-run rather than sending a blank "
                "page — the reply is transient, the input is not at fault."
            )

    _trim(content)
    content.facts.level = ""
    content.facts.experience = experience_span(cv)
    return content


def _trim(content: SlideContent) -> None:
    """Cut to the template's boxes, and say in `omitted` what the cut removed."""
    for overflow in content.overflows():
        content.omitted.append(f"trimmed to fit the slide — {overflow}")
    content.competencies = content.competencies[:MAX_COMPETENCIES]
    content.background = content.background[:MAX_BACKGROUND_ROWS]
    content.projects = content.projects[:MAX_PROJECTS]


def _readable(error: ValidationError) -> str:
    return "\n".join(
        f"  {'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in error.errors()[:20]
    )
