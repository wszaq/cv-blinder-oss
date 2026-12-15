"""The contract every stage codes against.

`CV` is what the LLM produces from scrubbed text (stage 3).
`BlindCV` is what the pure `blind()` policy function produces from it (stage 4),
and the only thing the renderer ever sees.
"""

import re
from enum import StrEnum

from pydantic import BaseModel, Field, field_validator

#: Characters that cannot go in a filename. A headline is prose the CV wrote itself —
#: "AI Executive | AI/ML Solution Architecture" is a real one — and a `/` in the stem
#: makes the writer look for a directory that does not exist, which killed a run
#: after its model call, in the middle of a batch. Only the filename is normalised;
#: the document still states the headline as written.
_STEM_UNSAFE = re.compile(r"[/:\\\x00]+")

#: Legal in a filename, fatal in a Markdown wiki. `|` is the wikilink alias
#: separator, so `[[Adam K. - AI Specialist | Solution Architect]]` resolves to the
#: text before the pipe and the link is **permanently broken** — it cannot be escaped,
#: only renamed. Filed twice on the same candidate, once in `originals/` and once in a
#: slide set, because the headline that produced it reads "AI Specialist | Solution
#: Architect | Technical Lead". `#` and `^` are the heading and block-ref anchors,
#: `[]` break the link syntax itself.
_STEM_UNLINKABLE = re.compile(r"[|#^\[\]]+")

#: A separator run left behind once the above are replaced: "A  -  B" -> "A - B".
#: Only separators *preceded by whitespace* collapse, so "AI-enabled" and "low-code"
#: survive intact. `·` is here because a normalised headline uses it and a filename
#: should not.
_STEM_SEPARATOR_RUN = re.compile(r"\s+[-·][-·\s]*")

#: What a CV writes between the roles in its headline. `|` is the LinkedIn convention and
#: `;` the other common one; both arrive verbatim and read as scraped text on a slide.
_HEADLINE_SEPARATOR = re.compile(r"\s*[|;]\s*")


def normalise_headline(headline: str) -> str:
    """One separator, no double spaces.

    Three of the nine slide CVs carried their subject's **LinkedIn headline** onto a bid
    slide verbatim — `AI Specialist  |  Solution Architect  |  Technical Lead`, pipes and
    doubled spaces intact. A headline written for a recruiter's search box is not wrong,
    but its punctuation belongs to that context and reads as a paste on a proposal.

    Only the separator and the spacing change. `AI/ML` keeps its slash and
    `Strategy & Implementation` its ampersand, because those are inside a role, not between
    two of them.
    """
    return re.sub(r"\s+", " ", _HEADLINE_SEPARATOR.sub(" · ", headline)).strip(" ·")


class SectionType(StrEnum):
    """Canonical section types. `GENERIC` is the passthrough that guarantees no
    input section is ever silently dropped."""

    SKILLS_INLINE = "skills_inline"
    FACT_BLOCK = "fact_block"
    EDUCATION = "education"
    LANGUAGES = "languages"
    TRAINING = "training"
    AWARDS = "awards"
    CERTIFICATIONS = "certifications"
    ABOUT = "about"
    SKILLS_DETAILED = "skills_detailed"
    EXPERIENCE = "experience"
    ORG_HISTORY = "org_history"
    PUBLICATIONS = "publications"
    METHODOLOGIES = "methodologies"
    PERSONAL = "personal"
    REFEREES = "referees"
    GENERIC = "generic"


#: Short list-type sections eligible to sit in the right column beside EDUCATION.
BAND_PARTNERS = (
    SectionType.LANGUAGES,
    SectionType.TRAINING,
    SectionType.AWARDS,
    SectionType.CERTIFICATIONS,
)

#: Document order, fixed by the staffing desk (review, 2026-08-13). Source
#: order used to decide this; it no longer does, because a set of CVs going to one
#: client has to open the same way every time. Lower sorts first, ties keep source
#: order, and anything the review did not name keeps source order after EXPERIENCE.
#: Spaced by tens so a type can be slotted between two others without renumbering.
SECTION_ORDER: dict[SectionType, int] = {
    SectionType.SKILLS_INLINE: 10,
    SectionType.SKILLS_DETAILED: 10,
    # "At a glance" / "Career scope" is front matter, and reads as nonsense after a
    # career it was written to introduce. It keeps its position above the fold.
    SectionType.FACT_BLOCK: 20,
    # Adjacent *and in this order*: the two-column band is planned as
    # EDUCATION-then-partner, so a source that lists languages first would
    # otherwise print two full-width sections instead of the band.
    SectionType.EDUCATION: 30,
    SectionType.LANGUAGES: 31,
    SectionType.ABOUT: 40,
    SectionType.PERSONAL: 50,
    SectionType.EXPERIENCE: 60,
    SectionType.REFEREES: 90,
}
#: Everything the review did not name trails EXPERIENCE in source order.
UNRANKED = 70


class PIIKind(StrEnum):
    EMAIL = "email"
    PHONE = "phone"
    LINKEDIN = "linkedin"
    URL = "url"
    ADDRESS = "address"
    NAME = "name"


class PIIItem(BaseModel):
    """One thing pulled out of the source before the LLM saw it. The exit gate
    checks the rendered PDF against these literals — that is why it has ground
    truth instead of guessing with regex."""

    kind: PIIKind
    value: str
    placeholder: str


class Bullet(BaseModel):
    text: str
    children: list[str] = Field(default_factory=list)


class BulletGroup(BaseModel):
    #: e.g. "Accomplishments", "Key accountabilities & responsibilities", or None.
    label: str | None = None
    bullets: list[Bullet] = Field(default_factory=list)


class LabeledPair(BaseModel):
    """A bold-label + value row. Used by FACT_BLOCK and SKILLS_DETAILED."""

    label: str
    value: str


class Role(BaseModel):
    """Descriptions here are not decoration: they are the only guidance the model
    gets about these fields, because they are what pydantic puts in the JSON
    schema. Without them a model will happily file a job title under
    `employer_note` and leave `title` empty."""

    title: str = Field(
        default="",
        description="The person's job title only, e.g. 'Staffing Manager'. Never the company.",
    )
    employer: str = Field(
        default="", description="The company or organisation name only. Never the job title."
    )
    employer_note: str | None = Field(
        default=None,
        description=(
            "A parenthetical qualifier on the company itself, e.g. '(Camelot Acquisition)'. "
            "Almost always null. Never a job title."
        ),
    )
    start: str = Field(default="", description="Start date as written, e.g. 'Aug 2016', '9.2022'.")
    end: str = Field(
        default="", description="End date as written, e.g. 'Oct 2017', 'Present', 'obecnie'."
    )
    location: str | None = Field(
        default=None, description="Per-role city, if the entry names one. A later stage drops it."
    )
    duration: str | None = Field(
        default=None,
        description="A LinkedIn-style elapsed-time parenthetical, '(4 months)'. Dropped later.",
    )
    blurb: str | None = Field(
        default=None,
        description="A sentence describing the employer's business, not the person's work.",
    )
    meta: list[LabeledPair] = Field(
        default_factory=list,
        description="Label/value rows on this role: 'Reporting to', 'Team Size', 'Budget'.",
    )
    summary: str | None = Field(
        default=None, description="Prose describing the person's work in this role, verbatim."
    )
    bullet_groups: list[BulletGroup] = Field(
        default_factory=list, description="The role's bullet points, grouped under any label."
    )

    @property
    def dates(self) -> str:
        if self.start and self.end:
            return f"{self.start} – {self.end}"
        return self.start or self.end


class Section(BaseModel):
    """One section of the document.

    Which payload field is populated depends on `type`:

    - ``ABOUT``                          -> ``text``
    - ``EXPERIENCE``                     -> ``roles``
    - ``FACT_BLOCK`` / ``SKILLS_DETAILED`` -> ``pairs``
    - everything else                    -> ``items``
    """

    type: SectionType
    label: str = Field(description="Heading as it should be displayed, e.g. 'CAREER SUMMARY'.")
    source_label: str | None = Field(
        default=None, description="The heading exactly as it appeared in the source document."
    )
    text: str | None = Field(
        default=None, description="Prose payload, verbatim. Used by ABOUT and generic sections."
    )
    items: list[str] = Field(
        default_factory=list, description="List payload: skills, languages, education lines."
    )
    pairs: list[LabeledPair] = Field(
        default_factory=list, description="Label/value payload for fact_block and skills_detailed."
    )
    roles: list[Role] = Field(
        default_factory=list, description="Role entries. Used by experience sections."
    )

    def is_empty(self) -> bool:
        return not (self.text or self.items or self.pairs or self.roles)


class Candidate(BaseModel):
    first_name: str
    last_name: str = ""
    #: The candidate's own headline/title line, if the source had one. Strongest
    #: default for the document headline (Hugo's blind title came from here).
    source_headline: str | None = None
    #: Two or three candidate headlines, `source_headline` first when it exists.
    #: Only consulted when the run supplied no `--headline`.
    headline_options: list[str] = Field(default_factory=list)
    location_city: str | None = None
    location_country: str | None = None
    work_authorisation: str | None = None
    #: Captured so it is never lost, never rendered.
    rate_expectation: str | None = None
    #: Demographic fields, captured only so the QA report can say what was stripped.
    demographics: list[LabeledPair] = Field(default_factory=list)


class CV(BaseModel):
    """Stage 3 output: the source CV, structured. Still contains everything."""

    candidate: Candidate
    sections: list[Section] = Field(default_factory=list)
    generated_about: str = Field(
        default="",
        description=(
            "A 2-4 sentence third-person ABOUT written ONLY from facts stated elsewhere in "
            "this CV — used when the source has no profile/summary of its own. Every claim "
            "must be traceable to a line in the CV: no employer, date, figure, seniority or "
            "qualification that is not already there. Empty string if the CV carries its own "
            "about/summary/profile section, since that one is used verbatim instead."
        ),
    )
    #: "cv" or "linkedin_export" — recorded so the QA report can explain choices.
    genre: str = "cv"


class DroppedItem(BaseModel):
    """Audit trail. Proves the policy ran, and feeds the QA report."""

    kind: str
    detail: str
    reason: str


class BlindCV(BaseModel):
    """Stage 4 output. The only thing the renderer sees."""

    #: "Noel H."
    display_name: str
    #: "Digital Transformation Leader"
    headline: str
    #: "NH"
    ref_code: str
    #: "Right to work in the UK" — kept because it is a hiring fact, not an identity.
    work_authorisation: str | None = None
    sections: list[Section] = Field(default_factory=list)
    dropped: list[DroppedItem] = Field(default_factory=list)
    #: True when ABOUT was written from the CV rather than lifted out of it. The QA
    #: report has to say so — it is the one block of prose that is not verbatim.
    about_generated: bool = False

    @field_validator("headline")
    @classmethod
    def _tidy_headline(cls, value: str) -> str:
        return normalise_headline(value)

    @property
    def header(self) -> str:
        return f"{self.display_name} – {self.headline}"

    @property
    def filename_stem(self) -> str:
        """A name the filesystem accepts *and* a wiki can link to.

        These files land in a Markdown wiki beside the project they belong to, so a
        stem that cannot be wikilinked is broken output, not untidy output.
        """
        stem = f"{self.display_name} - {self.headline}"
        stem = _STEM_UNSAFE.sub("-", stem)
        stem = _STEM_UNLINKABLE.sub("-", stem)
        return _STEM_SEPARATOR_RUN.sub(" - ", stem).strip(" -")


# --- the one-slide layout ----------------------------------------------------
#
# A slide-layout CV is a single 16:9 slide in a proposal deck, not a multi-page A4
# document. That is a hard budget, and the budget is the whole design problem: a
# six-page blind CV does not fit on one slide, so something has to choose what goes
# on it. `condense.py` makes that choice with a model call and records every role it
# left behind in `omitted`, because the failure this repo exists to prevent is
# content disappearing without anyone noticing.
#
# The caps below are measured off the template's own boxes at 10pt, not guessed, and
# the two prose budgets are deliberately different because the two boxes are:
#
#   competencies  20.955 x 3.313cm, and it sits INSIDE the grey band, so an overrun
#                 does not just look loose — it collides with the "Project experience"
#                 heading below. ~8 lines total across 4 items.
#   projects      20.955 x 7.14cm, with the foot of the page beneath it. ~16 lines
#                 across 5 items.
#
# At 10pt across 20.955cm a line holds roughly 118 characters, which is where these
# numbers come from. The first pass used one budget for both and the competencies ran
# over the band on the very first real CV.

#: Slots in the template, and what overflows them. A cap here is a layout fact.
MAX_COMPETENCIES = 4
MAX_PROJECTS = 5
MAX_BACKGROUND_ROWS = 6
MAX_LEAD_CHARS = 60
MAX_COMPETENCY_CHARS = 150
MAX_PROJECT_CHARS = 300
#: The facts column is 4.1cm wide. Longer than this wraps to a third line and pushes
#: the list into the competencies column beside it.
MAX_FACT_CHARS = 46
#: The background table's right column is 6.09cm — about 38 characters at 10pt. A
#: longer employer or job title wraps to a third line, and six three-line rows run
#: the table off the bottom of its column and into the footer.
MAX_ROW_CHARS = 38


class LeadPara(BaseModel):
    """A bold lead-in and its prose — the shape of both right-hand columns.

    The template writes every competency and every project this way
    ("Project Management: Managed end-to-end lifecycles…"), so the split is
    structural rather than cosmetic: the lead is what a skim reads.
    """

    lead: str = Field(
        description=(
            "The bold lead-in: a capability or an engagement, 2-6 words, no trailing "
            "colon. For a project this is the client or programme it was done for, "
            "exactly as the CV names it."
        )
    )
    text: str = Field(
        description=(
            "One or two sentences of prose after the lead, drawn only from what the "
            "CV already says. No new employer, figure, date or qualification."
        )
    )


def en_dash_ranges(span: str) -> str:
    """Normalise ` - ` to ` – ` in a date span.

    The model copies each span as its CV writes it, so one table ends up mixing
    `Apr 19 – Oct 24` with `Apr 18 - Mar 19` — invisible in JSON, obvious when the rows
    are stacked in one column. Only a spaced hyphen is touched, which is unambiguously a
    range separator; `2024-01` and `Jan-Mar` keep their hyphen because rewriting those
    would change what the date says.
    """
    return re.sub(r"(?<=\w) +- +(?=\w)", " – ", span)


class BackgroundRow(BaseModel):
    """One row of the professional-background table: when, where, as what."""

    dates: str = Field(description="The span as the CV writes it, e.g. '05/2021 – Present'.")
    employer: str = Field(description="The employer, exactly as the CV names it.")
    level: str = Field(
        default="", description="The job title held there. Empty if the CV gives none."
    )

    @field_validator("dates")
    @classmethod
    def _consistent_dash(cls, value: str) -> str:
        return en_dash_ranges(value)


class SlideFacts(BaseModel):
    """The label/value list beside the photo slot."""

    level: str = Field(
        default="",
        description=(
            "ALWAYS EMPTY. This is an internal grade for the consultant and no "
            "CV states it — a human fills it per bid."
        ),
    )
    education: str = Field(
        default="",
        description=(
            f"Highest qualification, at most {MAX_FACT_CHARS} characters — it has to fit "
            "one narrow column. Give the award and the institution, not the full title of "
            "the programme: 'MSc Management, Monash', not 'Master of Management – "
            "Organisational Systems, Monash University'. Empty if the CV names none."
        ),
    )
    languages: str = Field(
        default="", description="Languages, comma separated, from the CV. Empty if it names none."
    )
    experience: str = Field(
        default="",
        description=(
            "ALWAYS EMPTY. Derived in code from the role dates so it cannot be over-claimed."
        ),
    )


class SlideContent(BaseModel):
    """Stage 4b output: one `BlindCV` reduced to what a single slide holds.

    Deliberately *not* the whole document. Identity — name, headline, ref code —
    is never restated here; the renderer takes it from the `BlindCV` so the two
    cannot drift and so the model has no opportunity to rewrite a blinded name.
    """

    facts: SlideFacts
    competencies: list[LeadPara] = Field(
        default_factory=list, description=f"At most {MAX_COMPETENCIES}, strongest first."
    )
    background: list[BackgroundRow] = Field(
        default_factory=list,
        description=f"At most {MAX_BACKGROUND_ROWS}, most recent first.",
    )
    projects: list[LeadPara] = Field(
        default_factory=list, description=f"At most {MAX_PROJECTS}, most relevant first."
    )
    omitted: list[str] = Field(
        default_factory=list,
        description=(
            "Every role, employer and section of the source CV that this slide does "
            "NOT carry, one short phrase each. This is an honesty ledger, not a "
            "formality: a reviewer uses it to decide whether the cut was acceptable."
        ),
    )

    def is_empty(self) -> bool:
        """No competencies, no background and no projects: a slide with nothing on it.

        Empty arrays satisfy this schema, so a transient empty model reply validates
        and renders. `omitted` is empty too in that case, which makes the QA report's
        honesty ledger print "Nothing — the whole CV fitted" — the sentence a *good*
        slide produces. Hit on 2026-08-25 (Piotr S.): a 232-byte `.slide.json` printed a
        405-character PDF and every check called it a success, from the same 15.8 KB
        `BlindCV` that reprinted correctly at 3633 bytes minutes later.

        `facts` is deliberately not part of this. Education and languages survive a
        collapse that took the three content boxes, so a slide holding only those is
        still empty in every sense a reviewer means.
        """
        return not (self.competencies or self.background or self.projects)

    def overflows(self) -> list[str]:
        """Where the model exceeded the template's boxes. Trimming is the caller's job."""
        limits = (
            ("competencies", len(self.competencies), MAX_COMPETENCIES),
            ("background rows", len(self.background), MAX_BACKGROUND_ROWS),
            ("projects", len(self.projects), MAX_PROJECTS),
        )
        return [f"{n}: {got} where the slide holds {cap}" for n, got, cap in limits if got > cap]
